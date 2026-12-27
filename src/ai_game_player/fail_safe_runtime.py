from __future__ import annotations

import ctypes
import json
import logging
import math
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterator, cast
from uuid import uuid4

from ai_game_player.cross_process_lock import cross_process_file_lock
from ai_game_player.heartbeat_diagnostic import HeartbeatDiagnostics
from ai_game_player.input_origin import SELF_INPUT_MARKER, SENT_KEYS

# heartbeat周期の予定専用。lease期限の判定はauthority時計（FailSafeRuntime.clock）だけを使う。
_schedule_clock: Callable[[], float] = time.monotonic
_LOGGER = logging.getLogger(__name__)
# 台帳の排他区間を取る待ちの上限秒。超えたら取得失敗にして停止処理を待たせない。
_LEDGER_LOCK_TIMEOUT_SECONDS = 0.5
# 停止後の解放再試行の上限秒、間隔秒、台帳が空のまま続けば終了する静穏秒。
_RELEASE_RETRY_LIMIT_SECONDS = 30.0
_RELEASE_RETRY_INTERVAL_SECONDS = 0.05
_RELEASE_SETTLE_SECONDS = 1.0
# 期限の時計基準を表す形式名。壁時計基準だったv1は停止側に倒す（Issue #1159）。
_LEASE_SCHEMA = "kadoka-control-lease/v2"
_LEDGER_SCHEMA = "kadoka-input-ledger/v2"


# 期限の記録と判定に使う時計は、全processで基準が同じOS起動起点の秒にする。壁時計の変更を受けず、
# 休止中の時間を含む。再起動をまたぐ値は比較できないため、updated_atが現在より未来のleaseは停止する。
if sys.platform == "win32":
    # 理由: 試験がctypes.windllを差し替えても時計が変わらないよう、import時に専用の関数を得る。
    _get_tick_count = ctypes.WinDLL("kernel32").GetTickCount64
    _get_tick_count.argtypes = []
    _get_tick_count.restype = ctypes.c_ulonglong

    # {
    #   "責務": "共有できる期限用の時刻を返す（Windows）",
    #   "処理": "GetTickCount64のミリ秒を秒にする",
    #   "引数": "なし",
    #   "戻り値": "float: OS起動からの秒"
    # }
    def fail_safe_clock() -> float:
        return float(_get_tick_count()) / 1000.0

else:
    # {
    #   "責務": "共有できる期限用の時刻を返す（Windows以外）",
    #   "処理": "休止中も進むCLOCK_BOOTTIMEを読み、無ければCLOCK_MONOTONICを読む",
    #   "引数": "なし",
    #   "戻り値": "float: OS起動からの秒"
    # }
    def fail_safe_clock() -> float:
        return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


# {
#   "責務": "停止・復旧処理で握りつぶした失敗の痕跡をWARNING logへ1行残す",
#   "処理": "例外型名を必ず記録し、文言の先頭200文字は別のtryで取得する。文言の取得に失敗したら固定文言『<メッセージ取得失敗>』を使う。記録自体が失敗しても呼出元へ例外を返さない",
#   "引数": "site: 握りつぶし箇所の識別名, error: 握りつぶした例外",
#   "戻り値": "なし",
#   "副作用": "loggingへ1行出力。file I/Oとcross-process lockは使わない"
# }
def _note_suppressed(site: str, error: BaseException) -> None:
    """停止処理を失敗させず、握りつぶした例外を診断logに残す。"""
    # 理由: __str__が例外を投げる例外型があるため、型名と文言の取得を分けて保護する。
    error_type = type(error).__name__
    try:
        message = str(error)[:200]
    except Exception:
        message = "<メッセージ取得失敗>"
    try:
        _LOGGER.warning(
            "fail-safe suppressed failure site=%s error=%s message=%s",
            site,
            error_type,
            message,
        )
    except Exception:
        # 理由: 診断記録の失敗で停止・入力解放の処理を中断させないため、ここでは何もしない。
        return


# {
#   責務: [_finite_time: 外部数値を比較する前に有限の実数へ限定する]
#   処理: [bool/文字列/任意objectを拒否し、巨大整数のfloat変換もValueErrorへ統一する]
#   引数: [value: 秒単位の時刻または時間上限] 戻り値: [float: 有限値。正数条件は呼出元が持つ]
#   エラー: [ValueError: 非数値またはNaN/Infinity/表現不能値]
# }
def _finite_time(value: object) -> float:
    if type(value) not in (int, float):
        raise ValueError("fail-safe times must be finite numeric values")
    try:
        result = float(cast(int | float, value))
    except OverflowError as error:
        raise ValueError("fail-safe times must be finite numeric values") from error
    if not math.isfinite(result):
        raise ValueError("fail-safe times must be finite numeric values")
    return result


class FailSafeState(str, Enum):
    SAFE_IDLE = "safe_idle"
    ACTIVE = "active"
    EMERGENCY_STOP = "emergency_stop"
    RECOVERY_REQUIRED = "recovery_required"


@dataclass(frozen=True)
class FailSafeConfig:
    lease_timeout_seconds: float = 0.75
    observation_timeout_seconds: float = 2.0
    max_command_age_seconds: float = 0.5
    max_queue_depth: int = 32
    hold_ttl_seconds: float = 1.0
    watchdog_poll_seconds: float = 0.05

    # {
    #   責務: [__post_init__: 有限正数の時間上限と正整数のqueue上限だけを受け付ける]
    #   処理: [型・非有限値を大小比較の前に拒否し、既存poll/lease大小条件を維持する]
    #   引数: [self: 構築中の設定] 戻り値: [なし] エラー: [ValueError: 不正な数値境界]
    # }
    def __post_init__(self) -> None:
        times = (
            self.lease_timeout_seconds,
            self.observation_timeout_seconds,
            self.max_command_age_seconds,
            self.hold_ttl_seconds,
            self.watchdog_poll_seconds,
        )
        if any(_finite_time(value) <= 0 for value in times):
            raise ValueError("fail-safe time limits must be positive")
        if type(self.max_queue_depth) is not int or self.max_queue_depth < 1:
            raise ValueError("fail-safe queue depth must be positive")
        if self.watchdog_poll_seconds >= self.lease_timeout_seconds:
            raise ValueError(
                "watchdog poll interval must be shorter than lease timeout"
            )


@dataclass(frozen=True)
class FailSafeCommand:
    action_id: str
    sequence: int
    epoch: str
    issued_at: float
    observation_at: float
    target_pid: int
    target_handle: int
    session_id: str

    def to_dict(self) -> dict[str, object]:
        return self.__dict__.copy()

    # {
    #   責務: [from_dict: 復号commandの2時刻を有限数値として検証する]
    #   処理: [文字列/boolの暗黙変換をせず、不正時刻をRuntimeへ渡さない。他ID契約は維持する]
    #   引数: [value: 外部commandのJSON object] 戻り値: [FailSafeCommand: 数値時刻を持つcommand]
    #   エラー: [ValueError: 時刻または既存ID復号に失敗]
    # }
    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "FailSafeCommand":
        return cls(
            action_id=str(value.get("action_id", "")),
            sequence=int(value.get("sequence", 0)),
            epoch=str(value.get("epoch", "")),
            issued_at=_finite_time(value.get("issued_at", 0.0)),
            observation_at=_finite_time(value.get("observation_at", 0.0)),
            target_pid=int(value.get("target_pid", 0)),
            target_handle=int(value.get("target_handle", 0)),
            session_id=str(value.get("session_id", "")),
        )


@dataclass(frozen=True)
class FailSafeDecision:
    allowed: bool
    code: str
    reason: str
    state: FailSafeState


class AtomicJsonStore:
    """Crash-consistent JSON store with cross-process read/write serialization."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock_path = path.with_name(f".{path.name}.lock")

    def read(self) -> dict[str, object]:
        with cross_process_file_lock(self.lock_path):
            return self._read_unlocked()

    # {
    #   責務: [_read_unlocked: lock保持中に現在値を読み、不在・破損・非objectを空dictへ統一する]
    #   処理: [不在判定は読取のFileNotFoundErrorで行い、事前のstat呼出しを持たない（Issue #794）]
    #   引数: [なし] 戻り値: [dict: 現在値または空dict]
    # }
    def _read_unlocked(self) -> dict[str, object]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def write(self, value: dict[str, object]) -> None:
        with cross_process_file_lock(self.lock_path):
            self._write_unlocked(value)

    # {
    #   責務: [replace_unless: 1回のcross-process lock内で現在値を判定し、拒否されなければatomic置換する]
    #   処理: [読取と書込の間に他processが書いた停止状態を上書きしない（lost update防止、Issue #794）]
    #   引数: [value: 書込値、または判定後に呼ぶ書込値の生成関数（Noneを返せば書込中止）,
    #     reject: (現在値, file存在)を受けTrueなら書込を中止する判定]
    #   戻り値: [dictまたはNone: 拒否・中止時は読んだ現在値、書込時はNone]
    #   エラー: [lock timeout・書込失敗・判定内例外は呼出元へ送出する]
    # }
    def replace_unless(
        self,
        value: dict[str, object] | Callable[[], dict[str, object] | None],
        reject: Callable[[dict[str, object], bool], bool],
    ) -> dict[str, object] | None:
        with cross_process_file_lock(self.lock_path):
            current = self._read_unlocked()
            exists = bool(current) or self.path.exists()
            if reject(current, exists):
                return current
            # 呼出可能値は読取・判定の後に書込値を作る（更新時刻を書込直前に取る）。Noneは書込中止。
            payload = value() if callable(value) else value
            if payload is None:
                return current
            self._write_unlocked(payload)
            return None

    # {
    #   責務: [_write_unlocked: lock保持中に一時fileへfsync後atomic置換する]
    #   処理: [directory作成は一時file作成が不在で失敗した時だけ、Windowsで必ず失敗するdirectory fsyncは試みない、
    #     置換成功後の一時file削除は省く。fsync・置換・再試行の意味は不変（Issue #794のsyscall削減）]
    #   引数: [value: JSON object] 戻り値: [なし] エラー: [OSError: 書込・置換失敗]
    # }
    def _write_unlocked(self, value: dict[str, object]) -> None:
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        data = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        replaced = False
        try:
            try:
                stream = temporary.open("w", encoding="utf-8", newline="\n")
            except FileNotFoundError:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                stream = temporary.open("w", encoding="utf-8", newline="\n")
            with stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            for attempt in range(8):
                try:
                    os.replace(temporary, self.path)
                    replaced = True
                    break
                except PermissionError:
                    if attempt == 7:
                        raise
                    time.sleep(0.005 * (attempt + 1))
            if os.name != "nt":
                try:
                    directory_fd = os.open(str(self.path.parent), os.O_RDONLY)
                except (AttributeError, OSError):
                    directory_fd = None
                if directory_fd is not None:
                    try:
                        os.fsync(directory_fd)
                    finally:
                        os.close(directory_fd)
        finally:
            if not replaced:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass  # 一意名の残骸で、元の保存例外を優先する


class FailSafeJournal:
    def __init__(self, path: Path, store: AtomicJsonStore | None = None) -> None:
        self.path = path
        self.store = store or AtomicJsonStore(path)

    def read(self) -> dict[str, object]:
        return self.store.read()

    def record(
        self,
        state: FailSafeState,
        reason: str,
        epoch: str,
        *,
        details: dict[str, object] | None = None,
        timestamp: float | None = None,
    ) -> None:
        self.store.write(
            {
                "schema": "kadoka-failsafe-journal/v1",
                "state": state.value,
                "reason": reason,
                "epoch": epoch,
                "timestamp": time.time() if timestamp is None else timestamp,
                "details": dict(details or {}),
            }
        )


class InputLedger:
    """Cross-process ledger for keys/buttons that must be releasable after parent loss."""

    # {
    #   "責務": "台帳の保存先と期限用の時計を準備する",
    #   "処理": "時計の指定が無ければprocess間で共有できるfail_safe_clockを使う",
    #   "引数": "path: 台帳file, store: 保存部品, clock: 保持期限の時計",
    #   "戻り値": "なし"
    # }
    def __init__(
        self,
        path: Path,
        store: AtomicJsonStore | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.path = path
        self.store = store or AtomicJsonStore(path)
        self.clock = clock or fail_safe_clock
        self._lock = threading.RLock()
        self._depth = 0

    # {
    #   "責務": "台帳の読取から書込までと、記録とOS押下・解放を、threadとprocessをまたいで排他する",
    #   "処理": "thread lockを期限つきで取り、最初の段だけ専用lock fileを取る。同じthreadの入れ子は取り直さない。実fileを持たない代役storeではthread lockだけを使う",
    #   "引数": "なし",
    #   "戻り値": "排他区間のcontext manager",
    #   "エラー": "TimeoutError: 上限内に取得できない。OSError: lock fileを開けない"
    # }
    @contextmanager
    def transaction(self) -> Iterator[None]:
        if not self._lock.acquire(timeout=_LEDGER_LOCK_TIMEOUT_SECONDS):
            raise TimeoutError("input ledger thread lock timed out")
        try:
            guard = (
                cross_process_file_lock(
                    self.path.with_name(f".{self.path.name}.txn.lock"),
                    timeout_seconds=_LEDGER_LOCK_TIMEOUT_SECONDS,
                )
                if self._depth == 0 and isinstance(self.store, AtomicJsonStore)
                else nullcontext()
            )
            with guard:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
        finally:
            self._lock.release()

    # {
    #   "責務": "解放先のwindowと入力方式を台帳へ保存する",
    #   "処理": "排他区間内で読んで2項目を置き換えて書く",
    #   "引数": "target_handle: 対象HWND, input_mode: 入力方式",
    #   "戻り値": "なし",
    #   "エラー": "TimeoutError/OSError: 排他または保存の失敗"
    # }
    def configure(self, *, target_handle: int, input_mode: str) -> None:
        with self.transaction():
            current = self._read()
            current["target_handle"] = int(target_handle)
            current["input_mode"] = str(input_mode)
            current["updated_at"] = self.clock()
            self.store.write(current)

    # {
    #   "責務": "キーの押下を台帳へ記録する",
    #   "処理": "排他区間内で読んで対象だけを追加して書く",
    #   "引数": "virtual_key: 対象のキー, ttl_seconds: 自動解放までの秒",
    #   "戻り値": "なし",
    #   "エラー": "TimeoutError/OSError: 排他または保存の失敗"
    # }
    def hold_key(self, virtual_key: int, ttl_seconds: float) -> None:
        with self.transaction():
            current = self._read()
            keys = self._entries(current, "held_keys", integer_keys=True)
            keys[str(int(virtual_key))] = self.clock() + float(ttl_seconds)
            current["held_keys"] = keys
            current["updated_at"] = self.clock()
            self.store.write(current)

    # {
    #   "責務": "キーの記録を台帳から消す",
    #   "処理": "排他区間内で読んで対象だけを削除して書く",
    #   "引数": "virtual_key: 対象のキー",
    #   "戻り値": "なし",
    #   "エラー": "TimeoutError/OSError: 排他または保存の失敗"
    # }
    def release_key(self, virtual_key: int) -> None:
        with self.transaction():
            current = self._read()
            keys = self._entries(current, "held_keys", integer_keys=True)
            keys.pop(str(int(virtual_key)), None)
            current["held_keys"] = keys
            current["updated_at"] = self.clock()
            self.store.write(current)

    # {
    #   "責務": "マウスボタンの押下を台帳へ記録する",
    #   "処理": "排他区間内で読んで対象だけを追加して書く",
    #   "引数": "button: 対象のマウスボタン, ttl_seconds: 自動解放までの秒",
    #   "戻り値": "なし",
    #   "エラー": "TimeoutError/OSError: 排他または保存の失敗"
    # }
    def hold_mouse(self, button: str, ttl_seconds: float) -> None:
        with self.transaction():
            current = self._read()
            buttons = self._entries(current, "held_mouse", integer_keys=False)
            buttons[str(button)] = self.clock() + float(ttl_seconds)
            current["held_mouse"] = buttons
            current["updated_at"] = self.clock()
            self.store.write(current)

    # {
    #   "責務": "マウスボタンの記録を台帳から消す",
    #   "処理": "排他区間内で読んで対象だけを削除して書く",
    #   "引数": "button: 対象のマウスボタン",
    #   "戻り値": "なし",
    #   "エラー": "TimeoutError/OSError: 排他または保存の失敗"
    # }
    def release_mouse(self, button: str) -> None:
        with self.transaction():
            current = self._read()
            buttons = self._entries(current, "held_mouse", integer_keys=False)
            buttons.pop(str(button), None)
            current["held_mouse"] = buttons
            current["updated_at"] = self.clock()
            self.store.write(current)

    # {
    #   "責務": "現在の台帳を読み取る",
    #   "処理": "1回のatomicな読取なので排他区間を取らない",
    #   "引数": "なし",
    #   "戻り値": "dict: 正規化した台帳",
    #   "エラー": "TimeoutError/OSError: 読取の失敗"
    # }
    def snapshot(self) -> dict[str, object]:
        return self._read()

    # {
    #   "責務": "保持中の記録をすべて消す",
    #   "処理": "排他区間内で読んでheld項目を空にして書く",
    #   "引数": "なし",
    #   "戻り値": "なし",
    #   "エラー": "TimeoutError/OSError: 排他または保存の失敗"
    # }
    def clear(self) -> None:
        with self.transaction():
            current = self._read()
            current["held_keys"] = {}
            current["held_mouse"] = {}
            current["updated_at"] = self.clock()
            self.store.write(current)

    # {
    #   "責務": "保存済み台帳を現行形式へ正規化する",
    #   "処理": "形式名が現行でない台帳は時計基準が違うため、全エントリの期限を0（期限切れ）にする",
    #   "引数": "なし",
    #   "戻り値": "dict: 正規化した台帳"
    # }
    def _read(self) -> dict[str, object]:
        value = self.store.read()
        keys = self._entries(value, "held_keys", integer_keys=True)
        buttons = self._entries(value, "held_mouse", integer_keys=False)
        if value.get("schema") != _LEDGER_SCHEMA:
            keys = dict.fromkeys(keys, 0.0)
            buttons = dict.fromkeys(buttons, 0.0)
        return {
            "schema": _LEDGER_SCHEMA,
            "target_handle": int(value.get("target_handle", 0)),
            "input_mode": str(value.get("input_mode", "mouse")),
            "held_keys": keys,
            "held_mouse": buttons,
            "updated_at": float(value.get("updated_at", 0.0)),
        }

    @staticmethod
    def _entries(
        value: dict[str, object], name: str, *, integer_keys: bool
    ) -> dict[str, float]:
        raw = value.get(name, {})
        if not isinstance(raw, dict):
            return {}
        result: dict[str, float] = {}
        for key, expiry in raw.items():
            try:
                normalized = str(int(key)) if integer_keys else str(key)
                result[normalized] = float(expiry)
            except (TypeError, ValueError):
                continue
        return result


class ExternalWatchdogProcess:
    """Detached watcher that survives parent loss and has no AI/model dependency."""

    def __init__(self, state_directory: Path) -> None:
        self.state_directory = state_directory
        self.process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        if self.process is not None and self.process.poll() is None:
            return
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--failsafe-watchdog", str(self.state_directory)]
        else:
            command = [
                sys.executable,
                "-m",
                "ai_game_player",
                "--failsafe-watchdog",
                str(self.state_directory),
            ]
        kwargs: dict[str, object] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "cwd": str(Path.cwd()),
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200
        else:
            kwargs["start_new_session"] = True
        self.process = subprocess.Popen(command, **kwargs)  # type: ignore[arg-type]

    def stop(self) -> None:
        process = self.process
        self.process = None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2.0)


# {
#   責務: [FailSafeRuntime: 期限付きの入力lease・対象・保持入力を管理し、停止と保存障害では実行を拒否する]
#   フィールド: [state_directory/config: 保存先と秒単位予算, _lock: Runtime状態の同期,
#     journal/lease_store/ledger: 状態と入力所有権の永続化, _state/_reason/_epoch/_session_id: 実行状態と世代,
#     _initial_lease_available: constructor後の一度だけ初期待機を開始できる権利,
#     _target_pid/_target_handle: 許可対象, _last_observation_at/_lease_expires_at/_observation_expires_at: 期限,
#     _last_sequence/_next_sequence/_inflight: 操作連番と処理数, _watchdog/_heartbeat_thread: 有限leaseの監視,
#     _arm_lock: initialize/rearm/closeの監視操作の直列化, _arming: 外部監視の起動完了まで入力を拒否する印,
#     _stop_generation: 明示停止の回数。待たされたrearmが後着の停止を打ち消さないための世代,
#     _heartbeat_diagnostics: 明示検証時だけのmemory recorder。通常はNone]
# }
class FailSafeRuntime:
    """Short-lease fail-closed gate between SafetyGuard and OS input."""

    # {
    #   責務: [__init__: 保存済み復旧状態を読み、Runtime・入力所有権・監視の寿命を準備する]
    #   引数: [state_directory/config: 保存先と予算, clock: 期限判定の秒時計（省略時は起動起点のfail_safe_clock）,
    #     journal/lease_store/ledger: 既存永続化部品, release_callback/external_watchdog: 入力解放と外部監視]
    #   戻り値: [なし] 処理: [診断は未有効のNoneとし、既存の復旧・保存失敗処理を維持]
    # }
    def __init__(
        self,
        state_directory: Path,
        config: FailSafeConfig | None = None,
        *,
        clock: Callable[[], float] | None = None,
        journal: FailSafeJournal | None = None,
        lease_store: AtomicJsonStore | None = None,
        ledger: InputLedger | None = None,
        release_callback: Callable[[], None] | None = None,
        external_watchdog: bool = True,
    ) -> None:
        self.state_directory = Path(state_directory)
        self.config = config or FailSafeConfig()
        self.clock = clock or fail_safe_clock
        self.journal = journal or FailSafeJournal(self.state_directory / "journal.json")
        self.lease_store = lease_store or AtomicJsonStore(
            self.state_directory / "lease.json"
        )
        self.ledger = ledger or InputLedger(
            self.state_directory / "input_ledger.json", clock=self.clock
        )
        self.release_callback = release_callback
        self._lock = threading.RLock()
        self._arm_lock = threading.RLock()
        self._arming = False
        self._stop_generation = 0
        self._heartbeat_diagnostics: HeartbeatDiagnostics | None = None
        self._state = FailSafeState.SAFE_IDLE
        self._initial_lease_available = True
        self._reason = "startup_safe_idle"
        self._epoch = ""
        self._session_id = ""
        self._target_pid = 0
        self._target_handle = 0
        self._last_observation_at = 0.0
        self._lease_expires_at = 0.0
        self._observation_expires_at = 0.0
        self._last_sequence = 0
        self._next_sequence = 0
        self._inflight = 0
        self._heartbeat_shutdown = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._watchdog = (
            ExternalWatchdogProcess(self.state_directory) if external_watchdog else None
        )

        previous = self.journal.read()
        previous_state = str(previous.get("state", ""))
        if previous_state in {
            FailSafeState.ACTIVE.value,
            FailSafeState.EMERGENCY_STOP.value,
            FailSafeState.RECOVERY_REQUIRED.value,
        }:
            self._state = FailSafeState.RECOVERY_REQUIRED
            self._reason = "unclean_previous_runtime_state"
        _release_ledger(self.ledger, release_all=True, now=self.clock())
        self._persist_or_fail(self._reason)

    @property
    def state(self) -> FailSafeState:
        with self._lock:
            return self._state

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    @property
    def epoch(self) -> str:
        with self._lock:
            return self._epoch

    @property
    def session_id(self) -> str:
        with self._lock:
            return self._session_id

    # {
    #   責務: [initialize: 停止を解除せず新しいSAFE_IDLE Runtimeの初期leaseだけを開始する]
    #   処理: [Runtime lock内で初期待機と保存状態を照合し、停止・復旧・既存実行からは開始しない。
    #     leaseを公開した後はRuntime lockを解放して外部監視を起動し、heartbeatを止めない（Issue #794）]
    #   引数: [target_pid/target_handle: 所有確認済み対象, session_id: 任意のSession識別子]
    #   戻り値: [str: 開始したleaseのepoch]
    #   エラー: [RuntimeError/OSError: 初期待機でない、状態不明、保存・初期化に失敗した]
    # }
    def initialize(
        self, *, target_pid: int, target_handle: int, session_id: str | None = None
    ) -> str:
        with self._arm_lock:
            with self._lock:
                self._require_initial_idle_locked()
                epoch = self._arm_locked(
                    target_pid, target_handle, session_id, initial_only=True
                )
            self._finish_arming(epoch)
            return epoch

    # {
    #   責務: [rearm: 利用者が明示的に再開したRuntimeを新しいleaseへ切り替える]
    #   処理: [既存の明示再開契約を保ち、保持入力を解放して対象と期限を再設定する。外部監視の起動はinitializeと同じ。
    #     呼出し後に停止・closeが来た場合は、先行armの終了を待った後でも再開しない]
    #   引数: [target_pid/target_handle: 所有確認済み対象, session_id: 任意のSession識別子]
    #   戻り値: [str: 再開したleaseのepoch]
    #   エラー: [RuntimeError: 対象または保存に失敗した、呼出し後に停止された]
    # }
    def rearm(
        self, *, target_pid: int, target_handle: int, session_id: str | None = None
    ) -> str:
        # 理由: _arm_lockを待つ間に届いた停止を、後から実行する再開で打ち消さない（fail-closed）。
        requested_generation = self._stop_generation
        with self._arm_lock:
            with self._lock:
                if requested_generation != self._stop_generation:
                    raise RuntimeError("safety lease was stopped before re-arm")
                epoch = self._arm_locked(
                    target_pid, target_handle, session_id, initial_only=False
                )
            self._finish_arming(epoch)
            return epoch

    # {
    #   責務: [_require_initial_idle_locked: 初期化が停止や保存済みの復旧状態を上書きしないことを確認する]
    #   処理: [呼出側がRuntime lockを保持し、memoryと最新leaseのSAFE_IDLE/epochを照合する]
    #   引数: [なし] 戻り値: [なし]
    #   エラー: [RuntimeError/OSError: 初期待機以外、保存状態不一致、読込失敗]
    # }
    def _require_initial_idle_locked(self) -> None:
        persisted = self.lease_store.read()
        if (
            not self._initial_lease_available
            or self._state != FailSafeState.SAFE_IDLE
            or persisted.get("state") != FailSafeState.SAFE_IDLE.value
            or str(persisted.get("epoch", "")) != self._epoch
            or str(persisted.get("reason", "")) != self._reason
        ):
            raise RuntimeError(
                "initial safety lease requires unchanged SAFE_IDLE state"
            )

    # {
    #   責務: [_arm_locked: Runtime lock内で対象・保持入力・永続lease・heartbeatを準備する]
    #   処理: [初期化はI/Oの後にもSAFE_IDLEを照合し、明示再開だけが既存の停止状態から再開できる。
    #     lease期限はjournal保存の後、lease書込の直前に決める。成功時は_armingを立て、呼出元が_finish_armingを呼ぶ]
    #   引数: [target_pid/target_handle: 対象, session_id: 任意識別子, initial_only: 初期待機のみを許す場合True]
    #   戻り値: [str: 新しいlease epoch]
    #   エラー: [RuntimeError/OSError: 対象・状態・保存・起動の失敗]
    # }
    def _arm_locked(
        self,
        target_pid: int,
        target_handle: int,
        session_id: str | None,
        *,
        initial_only: bool,
    ) -> str:
        if target_pid <= 0 or target_handle <= 0:
            self._transition(FailSafeState.RECOVERY_REQUIRED, "invalid_target_on_rearm")
            raise RuntimeError("fail-safe re-arm requires a valid target PID/HWND")
        if self._watchdog is not None:
            self._watchdog.stop()
        if initial_only:
            self._require_initial_idle_locked()
        _release_ledger(self.ledger, release_all=True, now=self.clock())
        self._release_inputs()
        if initial_only:
            self._require_initial_idle_locked()
        self._initial_lease_available = False
        self._epoch = uuid4().hex
        self._session_id = session_id or uuid4().hex
        self._target_pid = int(target_pid)
        self._target_handle = int(target_handle)
        self._last_observation_at = 0.0
        self._observation_expires_at = (
            self.clock() + self.config.observation_timeout_seconds
        )
        self._last_sequence = 0
        self._next_sequence = 0
        self._inflight = 0
        self._state = FailSafeState.ACTIVE
        self._reason = "initial_lease" if initial_only else "explicit_rearm"
        if not self._persist_or_fail(
            self._reason, before_lease_write=self._renew_lease_locked
        ):
            raise RuntimeError("fail-safe re-arm could not persist critical state")
        try:
            self._start_heartbeat_locked()
        except BaseException:
            self._transition(FailSafeState.RECOVERY_REQUIRED, "heartbeat_start_failed")
            raise
        self._arming = True
        return self._epoch

    # {
    #   "責務": "Runtime lockを持たずに外部監視を起動し、停止が無いことを確認して入力の受付を始める",
    #   "処理": "process起動は0.75秒を超え得るためlock外で行い、heartbeatの更新を妨げない（Issue #794）。起動中はcheck_commandが拒否する。停止確認と受付開始は同じlock内で行う。起動や確認の失敗はRecoveryへ移してheartbeatを止め、起動中のStop・closeは上書きしない",
    #   "引数": "epoch: 公開済みleaseのepoch。呼出元は_arm_lockを保持",
    #   "戻り値": "なし",
    #   "エラー": "RuntimeError: 起動中に停止した。OSError/TimeoutError等: watchdogを起動できない、停止状態を確認できない"
    # }
    def _finish_arming(self, epoch: str) -> None:
        failure = "watchdog_start_failed"
        try:
            if self._watchdog is not None:
                self._watchdog.start()
            failure = "arming_check_failed"
            with self._lock:
                if (
                    self._state != FailSafeState.ACTIVE
                    or self._epoch != epoch
                    or not self._honor_persisted_stop_locked()
                ):
                    raise RuntimeError("safety lease was stopped while arming")
                self._arming = False
        except BaseException:
            with self._lock:
                if self._state == FailSafeState.ACTIVE and self._epoch == epoch:
                    self._transition(FailSafeState.RECOVERY_REQUIRED, failure)
                self._arming = False
            raise

    # {
    #   責務: [configure_heartbeat_diagnostics: 明示検証flagでmemory診断だけを切り替える]
    #   引数: [enabled: bool必須] 戻り値: [なし]
    #   処理: [確保失敗は診断OFFへ戻し、authority時計・lease・世代・Stopを変更しない]
    # }
    def configure_heartbeat_diagnostics(self, *, enabled: bool) -> None:
        """明示検証flagだけで有効化。通常はrecorder/clock/file I/O無し。"""
        if type(enabled) is not bool:
            raise ValueError("heartbeat diagnostics require an explicit boolean")
        try:
            self._heartbeat_diagnostics = HeartbeatDiagnostics() if enabled else None
        except Exception:
            # 理由: 診断用recorderの確保失敗は診断だけOFFにし、停止・lease処理へ影響させない。
            self._heartbeat_diagnostics = None

    # {
    #   責務: [heartbeat_diagnostic_snapshot: close前の固定metadataを非blockingで複製する]
    #   引数: [なし] 戻り値: [dictまたはNone: OFF・診断失敗なら欠落を返す]
    #   処理: [Runtime lock・file I/O・追加clock取得をせず、元例外やStopへ干渉しない]
    # }
    def heartbeat_diagnostic_snapshot(self) -> dict[str, object] | None:
        """元例外/closeを変更せず、Runtime lockを取らずに固定metadataを返す。"""
        try:
            recorder = self._heartbeat_diagnostics
            return (
                None
                if type(recorder) is not HeartbeatDiagnostics
                else recorder.snapshot()
            )
        except Exception:
            return None

    # {
    #   責務: [heartbeat: 未失効の制御leaseだけを延長し、永続Stop確認と書込を1回のlock内で行う]
    #   引数: [なし] 戻り値: [bool: 延長を保存したか。失効・永続Stop・保存失敗はFalse]
    #   処理: [失効済みleaseはRecoveryへ遷移して延長しない。永続Stopは条件付き書込で採用（Issue #794）。
    #     明示診断ON時だけphaseを記録し、通常は診断clock/I/Oを追加しない]
    # }
    def heartbeat(self) -> bool:
        recorder = self._heartbeat_diagnostics
        if type(recorder) is HeartbeatDiagnostics:
            return self._traced_heartbeat(recorder)
        with self._lock:
            if self._state != FailSafeState.ACTIVE:
                return False
            return self._write_lease_or_fail(
                "heartbeat_storage_failure", extend_at_commit=True
            )

    # {
    #   責務: [_traced_heartbeat: 元heartbeatと同じlock・条件付き書込・失効確認へ診断を添える]
    #   引数: [recorder: 有効化済みmemory recorder] 戻り値: [bool: 元の更新結果]
    #   処理: [処理区間はmonotonic、authority時計の値は既存延長の値だけ複製。persisted_readは条件付き書込lock内の読取で、
    #     更新はその後・書込直前に行う]
    # }
    def _traced_heartbeat(self, recorder: HeartbeatDiagnostics) -> bool:
        row = recorder.begin()
        try:
            with self._lock:
                recorder.mark(row, "lock_acquired_mono_ns")
                if self._state != FailSafeState.ACTIVE:
                    recorder.finish(row, "not_active")
                    return False
                recorder.mark(row, "persisted_read_started_mono_ns")
                stage: list[str] = []

                def observed(event: str, renewed: float | None) -> None:
                    if event == "read":
                        recorder.mark(row, "persisted_read_finished_mono_ns")
                    elif event == "renewing":
                        recorder.mark(row, "renewal_mono_ns")
                    elif event == "renewed" and renewed is not None:
                        recorder.renewal(row, renewed, self._lease_expires_at)
                        recorder.mark(row, "lease_write_started_mono_ns")
                    stage.append(event)

                try:
                    allowed = self._write_lease_or_fail(
                        "heartbeat_storage_failure",
                        extend_at_commit=True,
                        observer=observed,
                    )
                finally:
                    if "renewed" in stage:
                        recorder.mark(row, "lease_write_finished_mono_ns")
                if allowed:
                    result = "renewed"
                elif "expired" in stage:
                    result = "lease_expired"
                elif "blocked" in stage:
                    result = "persisted_stop"
                else:
                    result = "storage_failure"
                recorder.finish(row, result)
                return allowed
        except BaseException:
            recorder.finish(row, "raised")
            raise

    # {
    #   責務: [record_observation: 有限正数で未来許容内の観測時刻だけを受理する]
    #   処理: [不正値は受理済み時刻を変更せずRecoveryへ移し、leaseへNaN等を書かない]
    #   引数: [observed_at: clockと同じ秒基準の観測時刻。Noneは現在時刻]
    #   戻り値: [bool: 観測を受理・保存したか。既存Stop latchは解除しない]
    # }
    def record_observation(self, observed_at: float | None = None) -> bool:
        with self._lock:
            if (
                self._state != FailSafeState.ACTIVE
                or not self._honor_persisted_stop_locked()
            ):
                return False
            now = self.clock()
            try:
                timestamp = _finite_time(now if observed_at is None else observed_at)
            except ValueError:
                self._transition(
                    FailSafeState.RECOVERY_REQUIRED, "invalid_observation_timestamp"
                )
                return False
            if timestamp <= 0 or timestamp > now + 1.0:
                self._transition(
                    FailSafeState.RECOVERY_REQUIRED, "invalid_observation_timestamp"
                )
                return False
            if not self._extend_lease_locked(now):
                return False
            self._last_observation_at = timestamp
            self._observation_expires_at = (
                timestamp + self.config.observation_timeout_seconds
            )
            return self._write_lease_or_fail("observation_storage_failure")

    def make_command(
        self,
        action_id: str,
        *,
        target_pid: int,
        target_handle: int,
        session_id: str | None = None,
    ) -> FailSafeCommand:
        with self._lock:
            self._next_sequence += 1
            return FailSafeCommand(
                action_id=str(action_id),
                sequence=self._next_sequence,
                epoch=self._epoch,
                issued_at=self.clock(),
                observation_at=self._last_observation_at,
                target_pid=int(target_pid),
                target_handle=int(target_handle),
                session_id=self._session_id if session_id is None else str(session_id),
            )

    # {
    #   責務: [check_command: finite時刻を含む既存lease/観測/世代/対象の全条件で入力をgateする]
    #   処理: [直接typed commandも時刻を検査し、不正commandではsequence/inflightを前進しない]
    #   引数: [command: 復号済み、または直接作成したcommand] 戻り値: [FailSafeDecision: 許可または固定拒否code]
    # }
    def check_command(self, command: FailSafeCommand) -> FailSafeDecision:
        with self._lock:
            if self._state != FailSafeState.ACTIVE:
                return self._block(
                    "runtime_not_active", f"fail-safe runtime is {self._state.value}"
                )
            if not self._honor_persisted_stop_locked():
                return self._block(
                    "runtime_not_active", f"fail-safe runtime is {self._state.value}"
                )
            if self._arming:
                return self._block("runtime_not_active", "fail-safe runtime is arming")
            # 永続読取のI/Oが長引いても期限判定が古い時刻にならないよう、読取の後で時刻を取る（Issue #794）。
            now = self.clock()
            if now > self._lease_expires_at:
                self._transition(FailSafeState.RECOVERY_REQUIRED, "lease_expired")
                return self._block("lease_expired", "control lease expired")
            if self._last_observation_at <= 0 or now > self._observation_expires_at:
                self._transition(FailSafeState.RECOVERY_REQUIRED, "observation_stale")
                return self._block("observation_stale", "fresh observation is required")
            if command.epoch != self._epoch:
                return self._block(
                    "stale_epoch", "command epoch does not match active control epoch"
                )
            try:
                _finite_time(command.issued_at)
                _finite_time(command.observation_at)
            except ValueError:
                return self._block(
                    "invalid_command_timestamp",
                    "command timestamps must be finite numeric values",
                )
            age = now - command.issued_at
            if age < -0.05 or age > self.config.max_command_age_seconds:
                return self._block(
                    "stale_command", "command age exceeds fail-safe limit"
                )
            if command.observation_at != self._last_observation_at:
                return self._block(
                    "stale_observation",
                    "command was not created from the latest observation",
                )
            if command.sequence <= self._last_sequence:
                return self._block(
                    "stale_sequence", "command sequence is stale or duplicated"
                )
            if (
                command.target_pid != self._target_pid
                or command.target_handle != self._target_handle
            ):
                self._transition(FailSafeState.RECOVERY_REQUIRED, "target_changed")
                return self._block(
                    "target_changed", "command target differs from the re-armed target"
                )
            if command.session_id != self._session_id:
                return self._block(
                    "stale_session", "command session does not match active session"
                )
            if self._inflight >= self.config.max_queue_depth:
                return self._block(
                    "queue_full", "fail-safe command queue depth exceeded"
                )

            # 受理の延長も失効確認つき。判定後に期限を過ぎていたら延長せず拒否する。
            if not self._extend_lease_locked(self.clock()):
                return self._block("lease_expired", "control lease expired")
            self._last_sequence = command.sequence
            self._inflight += 1
            if not self._write_lease_or_fail("command_accept_storage_failure"):
                self._inflight = max(0, self._inflight - 1)
                if self._reason != "command_accept_storage_failure":
                    # 条件付き書込が直前に書かれた永続Stopを採用した（Issue #794）。
                    return self._block(
                        "runtime_not_active",
                        f"fail-safe runtime is {self._state.value}",
                    )
                return self._block(
                    "storage_failure", "critical fail-safe state could not be persisted"
                )
            return FailSafeDecision(
                True, "allowed", "fresh lease/observation/target/command", self._state
            )

    # {
    #   責務: [complete_command: 処理中数を戻し、未失効leaseだけを延長して保存する]
    #   処理: [失効済みならRecoveryへ遷移し延長しない。永続Stopは条件付き書込で採用（Issue #794）]
    #   引数: [command: 完了したcommand] 戻り値: [なし]
    # }
    def complete_command(self, command: FailSafeCommand) -> None:
        del command
        with self._lock:
            self._inflight = max(0, self._inflight - 1)
            if (
                self._state == FailSafeState.ACTIVE
                and self._honor_persisted_stop_locked()
            ):
                if self._extend_lease_locked(self.clock()):
                    self._write_lease_or_fail("command_complete_storage_failure")

    # {
    #   "責務": "緊急停止へ遷移し、先に呼ばれて待機中のrearmも無効にする",
    #   "処理": "停止世代を進めてから遷移する",
    #   "引数": "reason: 停止理由",
    #   "戻り値": "なし"
    # }
    def emergency_stop(self, reason: str = "emergency stop requested") -> None:
        with self._lock:
            self._stop_generation += 1
            self._transition(FailSafeState.EMERGENCY_STOP, reason)

    # {
    #   "責務": "復旧必須へ遷移し、待機中のrearmを無効にする",
    #   "処理": "停止世代を進めてから遷移する",
    #   "引数": "reason: 停止理由",
    #   "戻り値": "なし"
    # }
    def recovery_required(self, reason: str) -> None:
        with self._lock:
            self._stop_generation += 1
            self._transition(FailSafeState.RECOVERY_REQUIRED, reason)

    # {
    #   "責務": "安全な待機へ遷移し、待機中のrearmを無効にする",
    #   "処理": "停止世代を進めてから遷移する",
    #   "引数": "reason: 停止理由",
    #   "戻り値": "なし"
    # }
    def safe_idle(self, reason: str = "safe idle requested") -> None:
        with self._lock:
            self._stop_generation += 1
            self._transition(FailSafeState.SAFE_IDLE, reason)

    # {
    #   責務: [close: SAFE_IDLEへ遷移し外部監視を止める]
    #   処理: [遷移前の状態・理由をjournal detailsへ残し、失効等の原因をcloseで失わない（Issue #794）。
    #     台帳に残件があれば外部監視を強制終了せず、上限つきの解放再試行を続けさせる（Issue #1092）。
    #     遷移は即時に行い、監視の停止は進行中のarmの終了を待って行う。起動中のprocessを取り逃がさず、
    #     その後に再開したleaseの監視は止めない（Issue #794）]
    #   引数: [なし] 戻り値: [なし]
    # }
    def close(self) -> None:
        with self._lock:
            self._stop_generation += 1
            # 2回目以降のcloseで、最初のcloseが残したprevious_*（失効理由など）を上書きしない。
            already_closed = (
                self._state == FailSafeState.SAFE_IDLE
                and self._reason == "runtime closed"
            )
            if not already_closed:
                self._transition(
                    FailSafeState.SAFE_IDLE,
                    "runtime closed",
                    details={
                        "previous_state": self._state.value,
                        "previous_reason": self._reason,
                    },
                )
        if self._watchdog is None:
            return
        with self._arm_lock:
            if self.state != FailSafeState.ACTIVE and not _ledger_has_held(self.ledger):
                self._watchdog.stop()

    def _start_heartbeat_locked(self) -> None:
        self._heartbeat_shutdown.clear()
        if self._heartbeat_thread is not None and self._heartbeat_thread.is_alive():
            return
        interval = min(self.config.lease_timeout_seconds / 3.0, 0.25)
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            args=(interval,),
            name="kadoka-failsafe-heartbeat",
            daemon=True,
        )
        self._heartbeat_thread.start()

    # {
    #   責務: [_heartbeat_loop: 開始時刻基準の期限でheartbeatを周期実行する]
    #   処理: [次周回を「今回開始+間隔」に置き、処理が間隔を超えたら待たない。完了後に間隔を足す固定遅延では
    #     更新間隔が書込+間隔+次の読取となりTTLを超えたため（Issue #794）。判定にはauthority時計を使い、
    #     予定には同一processのmonotonic時計だけを使う]
    #   引数: [interval: 周期秒] 戻り値: [なし]
    # }
    def _heartbeat_loop(self, interval: float) -> None:
        next_due = _schedule_clock() + interval
        while not self._heartbeat_shutdown.wait(max(0.0, next_due - _schedule_clock())):
            started = _schedule_clock()
            if not self.heartbeat() and self.state != FailSafeState.ACTIVE:
                return
            next_due = started + interval

    # {
    #   責務: [_renew_lease_locked: Runtime lock内で既存時計から制御lease期限を更新する]
    #   引数: [なし。呼出元がRuntime lockを保持] 戻り値: [float: 既に取得したauthority時計の秒]
    #   処理: [clock呼出しは従来どおり1回。初回lease・明示rearm・許可済みcommandだけが使う]
    # }
    def _renew_lease_locked(self) -> float:
        renewed = self.clock()
        self._lease_expires_at = renewed + self.config.lease_timeout_seconds
        return renewed

    # {
    #   責務: [_extend_lease_locked: 未失効の制御leaseだけを呼出元のauthority時刻から延長する]
    #   処理: [既に期限を過ぎていればRecovery/lease_expiredへ遷移し延長しない。watchdog・check_commandと
    #     同じ失効の意味にし、失効後の暗黙rearmを防ぐ（Issue #794）]
    #   引数: [now: 呼出元が取得済みのauthority時計の秒] 戻り値: [bool: 延長したか]
    # }
    def _extend_lease_locked(self, now: float) -> bool:
        if now > self._lease_expires_at:
            self._transition(FailSafeState.RECOVERY_REQUIRED, "lease_expired")
            return False
        self._lease_expires_at = now + self.config.lease_timeout_seconds
        return True

    # {
    #   責務: [_persisted_blocks_write: 永続leaseがこのRuntimeの書込を禁じる停止状態かを判定する]
    #   引数: [persisted: lock内で読んだ値, exists: fileの存在] 戻り値: [bool: 書込を中止すべきか]
    #   処理: [読めない既存file、または同一epochのactive以外の状態を停止とみなす。別epochは明示rearmの上書き対象]
    # }
    def _persisted_blocks_write(
        self, persisted: dict[str, object], exists: bool
    ) -> bool:
        if not persisted:
            return exists
        if str(persisted.get("epoch", "")) != self._epoch:
            return False
        # 同一epochで`state`が空・欠落した不完全なleaseも停止として扱う（fail-closed）。
        return str(persisted.get("state", "")) != FailSafeState.ACTIVE.value

    def _honor_persisted_stop_locked(self) -> bool:
        persisted = self.lease_store.read()
        exists = bool(persisted) or self.lease_store.path.exists()
        return self._adopt_persisted_locked(persisted, exists)

    # {
    #   責務: [_adopt_persisted_locked: 読取済みの永続停止状態をRuntimeへ採用する]
    #   処理: [従来の永続Stop確認と同じく、読めない既存fileはRecovery、同一epochの停止はその状態へ移し
    #     heartbeat停止と入力解放を行う]
    #   引数: [persisted: 読取値, exists: fileの存在] 戻り値: [bool: 実行を続けてよいか]
    # }
    def _adopt_persisted_locked(
        self, persisted: dict[str, object], exists: bool
    ) -> bool:
        if not persisted:
            if not exists:
                return True
            self._state = FailSafeState.RECOVERY_REQUIRED
            self._reason = "lease_unreadable"
            self._heartbeat_shutdown.set()
            self._release_inputs()
            try:
                self.journal.record(self._state, self._reason, self._epoch)
            except Exception as error:
                _note_suppressed("adopt_lease_unreadable_journal", error)
            return False
        if str(persisted.get("epoch", "")) != self._epoch:
            return True
        persisted_state = str(persisted.get("state", ""))
        if persisted_state == FailSafeState.ACTIVE.value:
            return True
        try:
            adopted = FailSafeState(persisted_state)
        except ValueError:
            adopted = FailSafeState.RECOVERY_REQUIRED
        self._state = (
            adopted
            if adopted != FailSafeState.ACTIVE
            else FailSafeState.RECOVERY_REQUIRED
        )
        self._reason = str(persisted.get("reason", "external_watchdog_stop"))
        self._heartbeat_shutdown.set()
        self._release_inputs()
        return False

    # {
    #   責務: [_transition: 停止・復旧・closeへの遷移を保存し保持入力を解放する]
    #   処理: [初回lease権利を失効しheartbeatを止め、journalとleaseへ状態を反映する]
    #   引数: [state: 遷移先, reason: 停止理由, details: journalへ追加する診断値] 戻り値: [なし]
    #   エラー: [保存失敗は既存fail-closed処理で監査する]
    # }
    def _transition(
        self,
        state: FailSafeState,
        reason: str,
        *,
        details: dict[str, object] | None = None,
    ) -> None:
        self._initial_lease_available = False
        self._state = state
        self._reason = reason
        self._heartbeat_shutdown.set()
        if state != FailSafeState.ACTIVE:
            self._lease_expires_at = 0.0
        self._release_inputs()
        self._persist_or_fail(reason, allow_state_change=False, details=details)

    # {
    #   "責務": "保持中の入力を解放callbackで戻す",
    #   "処理": "callbackがあれば実行する。失敗は診断logへ残し、停止処理そのものは続行する",
    #   "引数": "なし",
    #   "戻り値": "なし",
    #   "エラー": "callbackの例外は再送出しない（停止処理を失敗させないため）"
    # }
    def _release_inputs(self) -> None:
        if self.release_callback is not None:
            try:
                self.release_callback()
            except Exception as error:
                _note_suppressed("release_callback", error)

    # {
    #   "責務": "現在の状態をjournalとleaseへ無条件に保存する",
    #   "処理": "journal保存の後、指定があれば期限を更新してからleaseを書く。保存失敗は許可時だけRecoveryへ移す",
    #   "引数": "reason: 記録理由、allow_state_change: 失敗時の遷移可否、details: 追加の診断値、before_lease_write: lease書込の直前に呼ぶ期限更新",
    #   "戻り値": "bool: 両方を保存したか"
    # }
    def _persist_or_fail(
        self,
        reason: str,
        *,
        allow_state_change: bool = True,
        details: dict[str, object] | None = None,
        before_lease_write: Callable[[], object] | None = None,
    ) -> bool:
        try:
            self.journal.record(
                self._state,
                reason,
                self._epoch,
                details={
                    **(details or {}),
                    "owner_pid": os.getpid(),
                    "target_pid": self._target_pid,
                    "target_handle": self._target_handle,
                    "session_id": self._session_id,
                },
            )
            if before_lease_write is not None:
                before_lease_write()
            self.lease_store.write(self._lease_payload())
            return True
        except Exception:
            if allow_state_change:
                self._state = FailSafeState.RECOVERY_REQUIRED
                self._reason = "critical_storage_failure"
                self._heartbeat_shutdown.set()
                self._release_inputs()
            return False

    # {
    #   責務: [_write_lease_or_fail: 永続Stopを上書きしない条件付き書込でleaseを保存する]
    #   処理: [1回のcross-process lock内で読取→停止判定→書込。停止なら読んだ値を採用してFalse（lost update防止、
    #     Issue #794）。保存例外は従来どおりRecoveryへ遷移しFalse]
    #   引数: [reason: 保存失敗時の理由, extend_at_commit: lock内の読取・停止判定の後、書込直前に
    #     `_extend_lease_locked`相当の失効確認と延長を行う（heartbeat用。更新から保存完了までを書込だけにする）,
    #     observer: 診断用callback（"read"/"blocked"/"expired"/"renewed"と更新時刻の秒）]
    #   戻り値: [bool: 保存したか]
    # }
    def _write_lease_or_fail(
        self,
        reason: str,
        *,
        extend_at_commit: bool = False,
        observer: Callable[[str, float | None], None] | None = None,
    ) -> bool:
        expired: list[float] = []

        def notify(event: str, renewed: float | None = None) -> None:
            if observer is not None:
                try:
                    observer(event, renewed)
                except Exception:
                    pass  # 診断callbackの失敗でlease処理の結果を変えない（observer自体が診断）

        def reject(persisted: dict[str, object], exists: bool) -> bool:
            notify("read")
            blocked = self._persisted_blocks_write(persisted, exists)
            if blocked:
                notify("blocked")
            return blocked

        def payload() -> dict[str, object] | None:
            if extend_at_commit:
                # 診断のmonotonic起点は時刻採取より前に置き、採取前後の停止も余裕の下限に含める。
                notify("renewing")
                now = self.clock()
                if now > self._lease_expires_at:
                    # cross-process lock保持中は遷移の保存をせず、lock解放後に行う。
                    expired.append(now)
                    notify("expired")
                    return None
                self._lease_expires_at = now + self.config.lease_timeout_seconds
                notify("renewed", now)
            return self._lease_payload()

        try:
            blocked = self.lease_store.replace_unless(payload, reject)
        except Exception:
            self._state = FailSafeState.RECOVERY_REQUIRED
            self._reason = reason
            self._heartbeat_shutdown.set()
            self._release_inputs()
            try:
                self.journal.record(self._state, reason, self._epoch)
            except Exception as error:
                _note_suppressed("lease_failure_journal", error)
            return False
        if blocked is None:
            return True
        if expired:
            self._transition(FailSafeState.RECOVERY_REQUIRED, "lease_expired")
            return False
        return self._adopt_persisted_locked(blocked, True)

    def _lease_payload(self) -> dict[str, object]:
        return {
            "schema": _LEASE_SCHEMA,
            "state": self._state.value,
            "reason": self._reason,
            "epoch": self._epoch,
            "session_id": self._session_id,
            "owner_pid": os.getpid(),
            "target_pid": self._target_pid,
            "target_handle": self._target_handle,
            "lease_expires_at": self._lease_expires_at,
            "observation_at": self._last_observation_at,
            "observation_expires_at": self._observation_expires_at,
            "last_sequence": self._last_sequence,
            "inflight": self._inflight,
            "ledger_path": str(self.ledger.path),
            "journal_path": str(self.journal.path),
            "watchdog_poll_seconds": self.config.watchdog_poll_seconds,
            "updated_at": self.clock(),
        }

    def _block(self, code: str, reason: str) -> FailSafeDecision:
        return FailSafeDecision(False, code, reason, self._state)


# {
#   責務: [run_external_watchdog: 親から独立してlease・観測期限を監視し保持入力を解放する]
#   処理: [外部leaseの期限・観測時刻も有限数値に限定し、不正時は期限を失効してRecoveryへ移す]
#   引数: [state_directory: 所有状態directory, max_runtime_seconds: 開発時の実行上限, clock: 期限判定の時計]
#   戻り値: [int: 監視の終了code。通常期限・既存Stopの意味を変更しない]
# }
# {
#   "責務": "別プロセスでleaseを監視し、期限切れや異常時に入力を解放して停止状態を残す",
#   "処理": "leaseを周期的に読み、失効・不正・読取不能・旧形式・時計不一致なら台帳の入力を解放してleaseとjournalをRecoveryへ更新する。停止後は残件を上限つきで再試行する",
#   "引数": "state_directory: 状態ディレクトリ, max_runtime_seconds: テスト用の最大実行秒（Noneは無期限）, clock: 期限判定の秒時計（Noneはfail_safe_clock）",
#   "戻り値": "int: 0は通常終了または停止処理済み、2は読取不能lease由来のRecovery",
#   "副作用": "lease.json・journal.json・input_ledger.jsonを更新し、OS入力を解放する",
#   "エラー": "journalとleaseの保存失敗は握りつぶし、終了コードで結果を返す（痕跡は未解決事項）"
# }
def run_external_watchdog(
    state_directory: Path,
    *,
    max_runtime_seconds: float | None = None,
    clock: Callable[[], float] | None = None,
) -> int:
    """Run the dependency-minimal watchdog in a separate process."""

    state_directory = Path(state_directory)
    lease_store = AtomicJsonStore(state_directory / "lease.json")
    journal = FailSafeJournal(state_directory / "journal.json")
    clock = clock or fail_safe_clock
    ledger = InputLedger(state_directory / "input_ledger.json", clock=clock)
    started = clock()

    while True:
        try:
            lease = lease_store.read()
        except TimeoutError:
            # 書込側が長くlockを保持した場合に監視を終了しない。解放後の次回読取で期限を判定する。
            if (
                max_runtime_seconds is not None
                and clock() - started >= max_runtime_seconds
            ):
                return 0
            time.sleep(0.05)
            continue
        if not lease:
            if lease_store.path.exists():
                _release_ledger(ledger, release_all=True, now=clock())
                try:
                    journal.record(
                        FailSafeState.RECOVERY_REQUIRED, "lease_unreadable", ""
                    )
                except Exception:
                    # 理由: 終了コード2で結果を返すため、journal失敗で監視結果を変えない。痕跡はstderrがDEVNULLのため残らない（設計書の未解決事項）。
                    pass
                _drain_ledger(
                    ledger, lease_store, "", started, max_runtime_seconds, clock
                )
                return 2
            if (
                max_runtime_seconds is not None
                and clock() - started >= max_runtime_seconds
            ):
                return 0
            time.sleep(0.05)
            continue

        now = clock()
        owner_pid = int(lease.get("owner_pid", 0))
        target_pid = int(lease.get("target_pid", 0))
        target_handle = int(lease.get("target_handle", 0))
        state = str(lease.get("state", FailSafeState.SAFE_IDLE.value))
        epoch = str(lease.get("epoch", ""))

        if state != FailSafeState.ACTIVE.value:
            _release_ledger(ledger, release_all=True, now=now)
            _drain_ledger(
                ledger, lease_store, epoch, started, max_runtime_seconds, clock
            )
            return 0

        reason = ""
        if owner_pid <= 0 or not _process_alive(owner_pid):
            reason = "owner_process_lost"
        elif target_pid > 0 and not _process_alive(target_pid):
            reason = "target_process_lost"
        elif (
            os.name == "nt"
            and target_handle > 0
            and not _windows_target_matches(target_handle, target_pid)
        ):
            reason = "target_window_lost"
        elif lease.get("schema") != _LEASE_SCHEMA:
            # 旧形式の期限は時計基準が違い比較できないため、停止側に倒す。
            reason = "unsupported_lease_schema"
        else:
            try:
                updated_at = _finite_time(lease.get("updated_at"))
                lease_expires = _finite_time(lease.get("lease_expires_at", 0.0))
                observation_expires = _finite_time(
                    lease.get("observation_expires_at", 0.0)
                )
                _finite_time(lease.get("observation_at", 0.0))
            except ValueError:
                reason = "invalid_lease_timestamp"
            else:
                if updated_at > now:
                    # 再起動前などの未来の書込みは、この起動の時計では判定できない。
                    reason = "lease_clock_mismatch"
                elif now > lease_expires:
                    reason = "lease_expired"
                elif observation_expires <= 0 or now > observation_expires:
                    reason = "observation_stale"

        if reason:
            _release_ledger(ledger, release_all=True, now=now)
            updated = dict(lease)
            updated["state"] = FailSafeState.RECOVERY_REQUIRED.value
            updated["reason"] = reason
            updated["lease_expires_at"] = 0.0
            if reason == "invalid_lease_timestamp":
                updated["observation_at"] = 0.0
                updated["observation_expires_at"] = 0.0
            updated["updated_at"] = now
            try:
                lease_store.write(updated)
                journal.record(
                    FailSafeState.RECOVERY_REQUIRED,
                    reason,
                    epoch,
                    details={
                        "owner_pid": owner_pid,
                        "target_pid": target_pid,
                        "target_handle": target_handle,
                    },
                )
            except Exception:
                # 理由: 独立プロセスには診断の送り先が無く、stderrもDEVNULLのため痕跡は残らない（設計書の未解決事項）。終了コード0で従来どおり返す。
                pass
            # 停止状態を保存してから再試行し、本体が押下を続ける時間を作らない。
            _drain_ledger(
                ledger, lease_store, epoch, started, max_runtime_seconds, clock
            )
            return 0

        _release_ledger(ledger, release_all=False, now=now)
        if max_runtime_seconds is not None and now - started >= max_runtime_seconds:
            return 0
        poll = float(lease.get("watchdog_poll_seconds", 0.05))
        time.sleep(max(0.01, min(poll, 0.25)))


# {
#   "責務": "台帳に解放待ちの入力が残っているかを返す",
#   "処理": "台帳を読みheld項目の有無を見る。読めない場合は残っている扱いにする",
#   "引数": "ledger: 入力台帳",
#   "戻り値": "bool: 残件があるか不明ならTrue"
# }
def _ledger_has_held(ledger: InputLedger) -> bool:
    try:
        snapshot = ledger.snapshot()
        return bool(snapshot.get("held_keys") or snapshot.get("held_mouse"))
    except Exception as error:
        _note_suppressed("release_ledger_read", error)
        return True


# {
#   "責務": "停止後に残った入力の解放を上限つきで再試行する",
#   "処理": "台帳が静穏秒のあいだ空なら終了し、残件があれば全件解放を繰り返す。別世代のactive leaseが現れたら任せて終了する。上限秒で打ち切る",
#   "引数": "ledger: 入力台帳, lease_store: lease保存先, stopped_epoch: 停止した世代, started: 監視開始時のclockの秒, max_runtime_seconds: 監視の実行上限（Noneは無し）, clock: 監視の時計",
#   "戻り値": "なし",
#   "エラー": "例外は出さず、打切りは診断に残す"
# }
def _drain_ledger(
    ledger: InputLedger,
    lease_store: AtomicJsonStore,
    stopped_epoch: str,
    started: float,
    max_runtime_seconds: float | None,
    clock: Callable[[], float],
) -> None:
    deadline = _schedule_clock() + _RELEASE_RETRY_LIMIT_SECONDS
    empty_since: float | None = None
    while True:
        try:
            lease = lease_store.read()
        except Exception as error:
            _note_suppressed("release_retry_lease_read", error)
            lease = {}
        if (
            lease.get("state") == FailSafeState.ACTIVE.value
            and str(lease.get("epoch", "")) != stopped_epoch
        ):
            return
        now = _schedule_clock()
        if _ledger_has_held(ledger):
            empty_since = None
            _release_ledger(ledger, release_all=True, now=clock())
        elif empty_since is None:
            empty_since = now
        elif now - empty_since >= _RELEASE_SETTLE_SECONDS:
            return
        expired = (
            max_runtime_seconds is not None and clock() - started >= max_runtime_seconds
        )
        if now >= deadline or expired:
            if _ledger_has_held(ledger):
                _note_suppressed(
                    "release_retry_exhausted", TimeoutError("inputs remain held")
                )
            return
        time.sleep(_RELEASE_RETRY_INTERVAL_SECONDS)


# {
#   "責務": "解放処理が使う台帳の排他区間を取り、取れたかを知らせる",
#   "処理": "台帳のtransactionに入る。取得に失敗しても解放は止めず、Falseを渡して台帳の書換えだけを禁じる。transactionを持たない代役は排他なしで扱う",
#   "引数": "ledger: 入力台帳",
#   "戻り値": "bool: 台帳を書き換えてよいか"
# }
@contextmanager
def _release_guard(ledger: InputLedger) -> Iterator[bool]:
    factory = getattr(ledger, "transaction", None)
    guard = factory() if factory is not None else nullcontext()
    try:
        guard.__enter__()
    except Exception as error:
        _note_suppressed("release_ledger_lock", error)
        yield False
        return
    try:
        yield True
    finally:
        guard.__exit__(None, None, None)


# {
#   "責務": "台帳の排他区間内で解放し、区間を取れなければOSの解放だけを行う",
#   "処理": "排他区間を取って_release_held_entriesへ委譲する",
#   "引数": "ledger: 入力台帳, release_all: 全件解放するか, now: 判定時刻",
#   "戻り値": "なし",
#   "エラー": "例外は呼出元へ返さない"
# }
def _release_ledger(ledger: InputLedger, *, release_all: bool, now: float) -> None:
    with _release_guard(ledger) as commit:
        _release_held_entries(ledger, release_all=release_all, now=now, commit=commit)


# {
#   "責務": "台帳に残る入力のうち対象を解放し、解放済みの台帳を保存する。例外は外へ出さない",
#   "処理": "台帳を読み、dictでなければ何もせず戻る。target_handleが不正なら0で続け、不正なheldエントリは診断に残して除く。release_allまたは期限切れの入力をOS側で解放し、解放が失敗したエントリは台帳に残して次へ進み、変更があり書換えが許されれば台帳を書き直す",
#   "引数": "ledger: 入力台帳, release_all: 全件解放するか, now: 判定時刻, commit: 台帳を書き換えてよいか",
#   "戻り値": "なし",
#   "エラー": "台帳の読取失敗・形式不正は診断を残して解放せず戻る。値の不正・解放失敗・保存失敗は診断を残して続行し、呼出元へ例外を返さない"
# }
def _release_held_entries(
    ledger: InputLedger, *, release_all: bool, now: float, commit: bool
) -> None:
    try:
        snapshot = ledger.snapshot()
    except Exception as error:
        # 理由: 台帳が読めない場合は解放対象を特定できないため、この周期は何もしない。
        _note_suppressed("release_ledger_read", error)
        return
    if not isinstance(snapshot, dict):
        # 理由: 台帳の形式が不正で解放対象を特定できないため、この周期は何もしない。
        _note_suppressed(
            "release_ledger_shape",
            TypeError(f"snapshot is {type(snapshot).__name__}, expected dict"),
        )
        return
    mode = str(snapshot.get("input_mode", "mouse"))
    try:
        target_handle = int(snapshot.get("target_handle", 0))
    except Exception as error:
        # 理由: 変換できないhandleは既定値0として扱い、解放処理は続ける。
        _note_suppressed("release_ledger_target_handle", error)
        target_handle = 0
    raw_keys = snapshot.get("held_keys", {})
    raw_buttons = snapshot.get("held_mouse", {})
    keys = dict(raw_keys) if isinstance(raw_keys, dict) else {}
    buttons = dict(raw_buttons) if isinstance(raw_buttons, dict) else {}
    changed = False

    for raw_key, raw_expiry in list(keys.items()):
        try:
            key = int(raw_key)
            expiry = float(raw_expiry)
        except Exception as error:
            # 理由: 不正なエントリは解放できないため台帳から除くが、黙って捨てず診断に残す。
            _note_suppressed("release_ledger_entry", error)
            keys.pop(raw_key, None)
            changed = True
            continue
        if release_all or expiry <= now:
            try:
                _release_key_os(key, mode, target_handle)
            except Exception as error:
                # 理由: 失敗したエントリは台帳に残し、次のエントリの解放を続ける。
                _note_suppressed("release_ledger_release", error)
                continue
            keys.pop(raw_key, None)
            changed = True

    for button, raw_expiry in list(buttons.items()):
        try:
            expiry = float(raw_expiry)
        except Exception as error:
            # 理由: 不正なエントリは解放できないため台帳から除くが、黙って捨てず診断に残す。
            _note_suppressed("release_ledger_entry", error)
            buttons.pop(button, None)
            changed = True
            continue
        if release_all or expiry <= now:
            try:
                _release_mouse_os(str(button), mode, target_handle)
            except Exception as error:
                # 理由: 失敗したエントリは台帳に残し、次のエントリの解放を続ける。
                _note_suppressed("release_ledger_release", error)
                continue
            buttons.pop(button, None)
            changed = True

    if changed and commit:
        try:
            ledger.store.write(
                {
                    "schema": _LEDGER_SCHEMA,
                    "target_handle": target_handle,
                    "input_mode": mode,
                    "held_keys": keys,
                    "held_mouse": buttons,
                    "updated_at": now,
                }
            )
        except Exception as error:
            # 理由: 保存失敗でも、release_all=Falseの次周期で期限判定から解放が再試行される。
            _note_suppressed("release_ledger_save", error)


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return int(exit_code.value) == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _windows_target_matches(handle: int, pid: int) -> bool:
    if os.name != "nt":
        return True
    user32 = ctypes.windll.user32
    if not user32.IsWindow(int(handle)):
        return False
    actual_pid = ctypes.c_ulong()
    user32.GetWindowThreadProcessId(int(handle), ctypes.byref(actual_pid))
    return int(actual_pid.value) == int(pid)


# {
#   "責務": "キー解放をOSへ送る",
#   "処理": "有効な対象windowがあればPostMessageWで送り戻り値を確認する。それ以外は自己入力の印と送信記録を付けてkeybd_event（戻り値なし）で送る",
#   "引数": "virtual_key: 仮想キー, input_mode: 入力方式, target_handle: 対象HWND",
#   "戻り値": "なし",
#   "エラー": "OSError: PostMessageWの失敗。呼出元は台帳に残す"
# }
def _release_key_os(virtual_key: int, input_mode: str, target_handle: int) -> None:
    if os.name != "nt":
        return
    user32 = ctypes.windll.user32
    if (
        input_mode == "window_message"
        and target_handle > 0
        and user32.IsWindow(target_handle)
    ):
        if not user32.PostMessageW(target_handle, 0x0101, int(virtual_key), 0):
            raise OSError("PostMessageW key release failed")
    else:
        SENT_KEYS.note(virtual_key)
        # prototype未設定のuser32でもULONG_PTR幅で渡るよう、型を明示する。
        user32.keybd_event(
            int(virtual_key), 0, 0x0002, ctypes.c_size_t(SELF_INPUT_MARKER)
        )


# {
#   "責務": "左ボタン解放をOSへ送る",
#   "処理": "left以外は解放方法が無いので例外にする。有効な対象windowがあればPostMessageWで送り戻り値を確認し、それ以外は自己入力の印を付けてmouse_event（戻り値なし）で送る",
#   "引数": "button: ボタン名, input_mode: 入力方式, target_handle: 対象HWND",
#   "戻り値": "なし",
#   "エラー": "ValueError: left以外のbutton。OSError: PostMessageWの失敗。呼出元は台帳に残す"
# }
def _release_mouse_os(button: str, input_mode: str, target_handle: int) -> None:
    if os.name != "nt":
        return
    if button != "left":
        raise ValueError(f"unsupported mouse button: {button}")
    user32 = ctypes.windll.user32
    if (
        input_mode == "window_message"
        and target_handle > 0
        and user32.IsWindow(target_handle)
    ):
        if not user32.PostMessageW(target_handle, 0x0202, 0, 0):
            raise OSError("PostMessageW mouse release failed")
    else:
        user32.mouse_event(0x0004, 0, 0, 0, ctypes.c_size_t(SELF_INPUT_MARKER))
