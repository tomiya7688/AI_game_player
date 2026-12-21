"""外部CLI（Claude CLI・Codex CLIなど）を1回だけ安全に起動し、JSONの結果を受け取る部品。

設計書: doc/design/issue-569-external-agent-runner.md
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time

from ai_game_player import spd_host_process

IS_WINDOWS = os.name == "nt"
# 子の生成直後に通常の標準入出力以外を使わないための固定値
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
POLL_INTERVAL_S = 0.02
EXCERPT_CHARS = 2000
READ_CHUNK = 65536
JOIN_TIMEOUT_S = 2.0
KILL_CONFIRM_S = 3.0
# 親が終了した後、WindowsのJob内の生存数が0になるまで待つ上限秒。
# Jobの集計は親の終了より遅れることがあり、負荷時は0.3秒を超えた（#1029で計測: 6並行負荷でp95 283ms、最大318ms）。
# 遅れを「生き残り」と誤判定して強制終了し cleanup=killed にしないよう、余裕を持たせる。
# 本当に残った子孫は、この上限の後に強制終了して killed になる。
JOB_SETTLE_S = 2.0
SECRET_MARKERS = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "EMAIL",
    "CREDENTIAL",
    "ANTHROPIC_",
    "OPENAI_",
)
REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
STATUSES = (
    "ok",
    "timeout",
    "cancelled",
    "nonzero_exit",
    "invalid_output",
    "output_too_large",
    "stdin_too_large",
    "spawn_failed",
)

Validator = Callable[[object], "str | None"]


# {
#   "責務": "秘密に当たる名前かを判定する（大文字小文字を区別しない）。登録側（external_agent_registration）とも共有する",
#   "処理": ["名前を大文字にする", "秘密を示す語を含むか調べる"],
#   "引数": {"name": "環境変数の名前"},
#   "戻り値": {"secret": "秘密に当たるならTrue"}
# }
def is_secret_name(name: str) -> bool:
    upper = name.upper()
    return any(marker in upper for marker in SECRET_MARKERS)


# {
#   "責務": "呼び出し側が決める起動の制限（不変）。不正な値は構築時にValueErrorにする",
#   "フィールド": {
#     "argv": "1個目は実行ファイルの絶対パス。シェルを経由しない",
#     "cwd": "この呼出し専用の実在ディレクトリ",
#     "env_allowlist": "子へ渡す環境変数の名前（値はos.environから読む）",
#     "timeout_s": "0より大きく600以下",
#     "grace_s": "停止要求から強制終了までの猶予。0以上5以下",
#     "max_stdin_bytes": "標準入力の上限バイト数",
#     "max_stdout_bytes": "標準出力の上限バイト数。超えたら停止する",
#     "max_stderr_bytes": "標準エラーの保持上限。超えた分は捨てる"
#   }
# }
@dataclass(frozen=True)
class RunnerPolicy:
    argv: tuple[str, ...]
    cwd: Path
    env_allowlist: tuple[str, ...] = ()
    timeout_s: float = 30.0
    grace_s: float = 0.5
    max_stdin_bytes: int = 65536
    max_stdout_bytes: int = 262144
    max_stderr_bytes: int = 16384

    # {
    #   "責務": "制限値を検査し、不正ならValueErrorを投げる",
    #   "処理": ["argvの形と実行ファイルを調べる", "cwdを調べる", "環境変数名を調べる", "数値の範囲を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not self.argv or any(not isinstance(a, str) or a == "" for a in self.argv):
            raise ValueError("argvは空でない文字列の1個以上の並びにしてください")
        exe = Path(self.argv[0])
        if not exe.is_absolute() or not exe.is_file():
            raise ValueError("argv[0]は実在する実行ファイルの絶対パスにしてください")
        if not Path(self.cwd).is_dir():
            raise ValueError("cwdは実在するディレクトリにしてください")
        for name in self.env_allowlist:
            if not isinstance(name, str) or name == "":
                raise ValueError("env_allowlistに空の名前があります")
            if is_secret_name(name):
                raise ValueError("秘密に当たる環境変数名は許可リストに入れられません")
        if not 0 < self.timeout_s <= 600:
            raise ValueError("timeout_sは0より大きく600以下にしてください")
        if not 0 <= self.grace_s <= 5:
            raise ValueError("grace_sは0以上5以下にしてください")
        for limit in (
            self.max_stdin_bytes,
            self.max_stdout_bytes,
            self.max_stderr_bytes,
        ):
            if limit < 0:
                raise ValueError("バイト数の上限は0以上にしてください")


# {
#   "責務": "1回の起動要求。識別子・標準入力の内容・出力の検査関数を持つ",
#   "フィールド": {
#     "request_id": "1〜64文字の英数字・ハイフン・アンダースコア",
#     "stdin_payload": "標準入力へ渡す文字列（UTF-8で上限以下）",
#     "validator": "標準出力のJSONを受け取り、不正ならエラーコードを返す。Noneならオブジェクトなら通す"
#   }
# }
@dataclass(frozen=True)
class RunnerRequest:
    request_id: str
    stdin_payload: str = ""
    validator: Validator | None = None

    # {
    #   "責務": "request_idの形を検査する",
    #   "処理": ["正規表現で全体一致を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not REQUEST_ID_PATTERN.fullmatch(self.request_id):
            raise ValueError("request_idは1〜64文字の英数字・-・_にしてください")


# {
#   "責務": "1回の起動の結果（不変）。失敗は例外ではなくstatusで表す",
#   "フィールド": {
#     "request_id": "要求のまま",
#     "status": "ok/timeout/cancelled/nonzero_exit/invalid_output/output_too_large/stdin_too_large/spawn_failed",
#     "exit_code": "終了コード。起動不可・強制終了ではNone",
#     "value": "okのときだけ、検査を通したJSONオブジェクト",
#     "error_code": "失敗の固定コード。okではNone",
#     "stdout_excerpt": "標準出力の先頭2000文字まで",
#     "stderr_excerpt": "標準エラーの先頭2000文字まで",
#     "elapsed_ms": "起動から結果までのミリ秒",
#     "cleanup": "clean/killed/failed。failedは消えたと確認できない状態"
#   }
# }
@dataclass(frozen=True)
class RunnerResult:
    request_id: str
    status: str
    exit_code: int | None
    value: dict | None
    error_code: str | None
    stdout_excerpt: str
    stderr_excerpt: str
    elapsed_ms: float
    cleanup: str


# {
#   "責務": "許可リストの名前だけを親の環境変数から値つきで取り出す",
#   "処理": ["名前ごとにos.environを引く", "存在する名前だけ辞書へ入れる"],
#   "引数": {"allowlist": "許可する環境変数名の並び"},
#   "戻り値": {"env": "子へ渡す環境変数の辞書"}
# }
def _build_env(allowlist: tuple[str, ...]) -> dict[str, str]:
    env: dict[str, str] = {}
    for name in allowlist:
        value = os.environ.get(name)
        if value is not None:
            env[name] = value
    return env


# {
#   "責務": "バイト列の先頭を診断用の文字列にする（内容はログへ出さない）",
#   "処理": ["置換つきでUTF-8として読む", "先頭2000文字へ切る"],
#   "引数": {"data": "出力のバイト列"},
#   "戻り値": {"excerpt": "先頭2000文字まで"}
# }
def _excerpt(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")[:EXCERPT_CHARS]


# {
#   "責務": "子の出力パイプを上限つきで読み集める（別スレッドで動かす）",
#   "フィールド": {
#     "data": "保持したバイト列",
#     "exceeded": "上限を超えたかのイベント",
#     "stop_on_exceed": "超えたら読むのをやめるか（標準出力はTrue、標準エラーはFalse）"
#   }
# }
class _BoundedReader(threading.Thread):
    # {
    #   "責務": "読み取りスレッドを作る",
    #   "処理": ["パイプと上限を保持する"],
    #   "引数": {"stream": "読み取るパイプ", "limit": "保持する最大バイト数", "stop_on_exceed": "超過で読み取りを止めるか"},
    #   "戻り値": []
    # }
    def __init__(self, stream, limit: int, stop_on_exceed: bool) -> None:
        super().__init__(daemon=True)
        self._stream = stream
        self._limit = limit
        self._stop_on_exceed = stop_on_exceed
        self.data = bytearray()
        self.exceeded = threading.Event()

    # {
    #   "責務": "EOFか超過まで読み続ける",
    #   "処理": ["チャンクを読む", "上限まで保持し、超えた分は捨てる", "標準出力は超過で読み取りを終える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def run(self) -> None:
        try:
            while True:
                chunk = self._stream.read1(READ_CHUNK)
                if not chunk:
                    return
                room = self._limit - len(self.data)
                if room > 0:
                    self.data.extend(chunk[:room])
                if len(chunk) > room:
                    self.exceeded.set()
                    if self._stop_on_exceed:
                        return
        except (OSError, ValueError):
            return  # パイプが閉じられた


# {
#   "責務": "JSONのNaN・Infinity・-Infinityを不正として弾く",
#   "処理": ["ValueErrorを投げてinvalid_jsonの経路へ送る"],
#   "引数": {"name": "検出した定数名"},
#   "戻り値": []
# }
def _reject_constant(name: str) -> None:
    raise ValueError(f"非有限数は使えません: {name}")


# {
#   "責務": "標準入力へ書き込んで閉じる（別スレッドで呼ぶ）",
#   "処理": ["全体を書く", "例外は握りつぶして必ず閉じる"],
#   "引数": {"stream": "子の標準入力パイプ", "payload": "書き込むバイト列"},
#   "戻り値": []
# }
def _write_stdin(stream, payload: bytes) -> None:
    try:
        if payload:
            stream.write(payload)
            stream.flush()
    except (OSError, ValueError):
        pass  # 子が先に終わった場合の壊れたパイプ
    finally:
        try:
            stream.close()
        except (OSError, ValueError):
            pass


# {
#   "責務": "Windowsのkernel32をctypesで呼び、Job Objectを扱う（子孫ごと止めるため）",
#   "フィールド": {"handle": "Job Objectのハンドル。閉じたらNone"}
# }
class _WindowsJob:
    _api = None

    # {
    #   "責務": "kernel32の関数と構造体を型つきで1回だけ用意する",
    #   "処理": ["構造体を定義する", "argtypesとrestypeを明示する"],
    #   "引数": [],
    #   "戻り値": {"api": "関数と構造体を持つ名前空間"}
    # }
    @classmethod
    def api(cls):
        if cls._api is not None:
            return cls._api
        import ctypes
        from ctypes import wintypes

        class BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]

        class ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimit),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        class Accounting(ctypes.Structure):
            _fields_ = [
                ("TotalUserTime", ctypes.c_int64),
                ("TotalKernelTime", ctypes.c_int64),
                ("ThisPeriodTotalUserTime", ctypes.c_int64),
                ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                ("TotalPageFaultCount", wintypes.DWORD),
                ("TotalProcesses", wintypes.DWORD),
                ("ActiveProcesses", wintypes.DWORD),
                ("TotalTerminatedProcesses", wintypes.DWORD),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        k32.QueryInformationJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateJobObject.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        class Api:
            pass

        api = Api()
        api.ctypes = ctypes
        api.k32 = k32
        api.ExtendedLimit = ExtendedLimit
        api.Accounting = Accounting
        cls._api = api
        return api

    # {
    #   "責務": "KILL_ON_JOB_CLOSE つきのJob Objectを作る",
    #   "処理": ["Job Objectを作る", "閉じたら全員終了の制限を設定する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        api = self.api()
        self.handle = api.k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(api.ctypes.get_last_error(), "CreateJobObjectW failed")
        info = api.ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = (
            0x2000  # 閉じたら全員終了する制限（KILL_ON_JOB_CLOSE）
        )
        ok = api.k32.SetInformationJobObject(
            self.handle, 9, api.ctypes.byref(info), api.ctypes.sizeof(info)
        )
        if not ok:
            error = api.ctypes.get_last_error()
            self.close()
            raise OSError(error, "SetInformationJobObject failed")

    # {
    #   "責務": "起動済みの子をJob Objectへ入れる",
    #   "処理": ["Popenのハンドルを渡して割り当てる"],
    #   "引数": {"process": "起動直後のPopen"},
    #   "戻り値": []
    # }
    def assign(self, process: subprocess.Popen) -> None:
        api = self.api()
        if not api.k32.AssignProcessToJobObject(self.handle, int(process._handle)):  # type: ignore[attr-defined]
            raise OSError(
                api.ctypes.get_last_error(), "AssignProcessToJobObject failed"
            )

    # {
    #   "責務": "Job内の生存プロセス数を返す",
    #   "処理": ["基本の集計情報を問い合わせる"],
    #   "引数": [],
    #   "戻り値": {"count": "生存プロセス数。取得できなければ-1"}
    # }
    def active_count(self) -> int:
        if not self.handle:
            return 0
        api = self.api()
        info = api.Accounting()
        ok = api.k32.QueryInformationJobObject(
            self.handle, 1, api.ctypes.byref(info), api.ctypes.sizeof(info), None
        )
        return int(info.ActiveProcesses) if ok else -1

    # {
    #   "責務": "Job内の全員を強制終了する",
    #   "処理": ["TerminateJobObjectを呼ぶ"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def terminate(self) -> None:
        if self.handle:
            self.api().k32.TerminateJobObject(self.handle, 1)

    # {
    #   "責務": "ハンドルを閉じる（KILL_ON_JOB_CLOSEにより残りも終了する）",
    #   "処理": ["未クローズならCloseHandleする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        if self.handle:
            self.api().k32.CloseHandle(self.handle)
            self.handle = None


# {
#   "責務": "プロセスと子孫を止めて、後始末の結果（clean/killed/failed）を決める",
#   "処理": ["走っていれば穏やかな停止を送り猶予を待つ", "親が終わってもJobの生存数が0になるまでJOB_SETTLE_S秒まで待つ（遅れを生存と誤認しない）", "子孫が残れば強制終了する", "消えたことを確認する"],
#   "引数": {"process": "子のPopen", "job": "WindowsのJob。POSIXではNone", "grace_s": "猶予秒"},
#   "戻り値": {"cleanup": "clean / killed / failed"}
# }
def _stop_tree(
    process: subprocess.Popen, job: _WindowsJob | None, grace_s: float
) -> str:
    if job is None:
        return _stop_tree_posix(process, grace_s)
    forced = False
    if process.poll() is None:
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
        except (OSError, ValueError):
            pass  # 送れなくても猶予後に強制終了する
        try:
            process.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            forced = True
    # 親が終わっても孫が残りうるので、Job内の生存数で判断する
    if not forced:
        # 親の終了直後は集計が遅れることがあるので、短く待ってから残りを判断する
        settle = time.monotonic() + JOB_SETTLE_S
        while job.active_count() != 0 and time.monotonic() < settle:
            time.sleep(POLL_INTERVAL_S)
    if forced or job.active_count() != 0:
        forced = True
        job.terminate()
    deadline = time.monotonic() + KILL_CONFIRM_S
    while time.monotonic() < deadline:
        if process.poll() is not None and job.active_count() == 0:
            return "killed" if forced else "clean"
        time.sleep(POLL_INTERVAL_S)
    return "failed"


# {
#   "責務": "POSIXでプロセスグループごと止めて、後始末の結果を決める",
#   "処理": ["親が終了済みでグループに生存者がなければclean", "それ以外はspd_host_processの停止を再利用する"],
#   "引数": {"process": "子のPopen", "grace_s": "猶予秒"},
#   "戻り値": {"cleanup": "clean / killed / failed"}
# }
def _stop_tree_posix(process: subprocess.Popen, grace_s: float) -> str:
    if process.poll() is not None and not spd_host_process.group_has_live_members(
        process.pid
    ):
        return "clean"
    stopped = spd_host_process.stop_process_group(process, grace_s)
    return "killed" if stopped else "failed"


# {
#   "責務": "外部CLIを1回だけ、期限・取消・出力上限つきで起動し、JSONの結果を返す",
#   "フィールド": {}
# }
class ExternalAgentRunner:
    # {
    #   "責務": "1回起動して結果を返す。実行時の失敗は例外にせずstatusで返す",
    #   "処理": ["標準入力の上限を調べる", "起動してJobへ入れる", "別スレッドで入出力する", "終了・期限・取消・超過を待つ", "finallyで子孫ごと止める", "結果を組み立てる"],
    #   "引数": {"policy": "起動の制限", "request": "識別子・入力・検査関数", "cancel_event": "立てると取り消すイベント。省略可"},
    #   "戻り値": {"result": "RunnerResult"}
    # }
    def run(
        self,
        policy: RunnerPolicy,
        request: RunnerRequest,
        cancel_event: threading.Event | None = None,
    ) -> RunnerResult:
        started = time.monotonic()
        payload = request.stdin_payload.encode("utf-8")
        if len(payload) > policy.max_stdin_bytes:
            return self._result(
                request, "stdin_too_large", started, error="stdin_too_large"
            )

        job: _WindowsJob | None = None
        process: subprocess.Popen | None = None
        out_reader: _BoundedReader | None = None
        err_reader: _BoundedReader | None = None
        writer: threading.Thread | None = None
        cleanup = "clean"
        status = "ok"
        started_threads: list[threading.Thread] = []  # start()に成功したものだけ
        try:
            try:
                process, job = self._spawn(policy)
            except Exception as exc:  # noqa: BLE001 起動時の失敗はすべてspawn_failedにする
                return self._result(
                    request,
                    "spawn_failed",
                    started,
                    error="spawn_failed",
                    cleanup=getattr(exc, "cleanup", "clean"),
                )
            assert process.stdin and process.stdout and process.stderr
            out_reader = _BoundedReader(process.stdout, policy.max_stdout_bytes, True)
            err_reader = _BoundedReader(process.stderr, policy.max_stderr_bytes, False)
            writer = threading.Thread(
                target=_write_stdin, args=(process.stdin, payload), daemon=True
            )
            try:
                for thread in (out_reader, err_reader, writer):
                    thread.start()
                    started_threads.append(thread)
            except Exception:  # noqa: BLE001 資源不足などでスレッドを開始できない
                status = "spawn_failed"

            deadline = started + policy.timeout_s
            while status != "spawn_failed":
                if process.poll() is not None:
                    break
                if out_reader.exceeded.is_set():
                    status = "output_too_large"
                    break
                if cancel_event is not None and cancel_event.is_set():
                    status = "cancelled"
                    break
                if time.monotonic() >= deadline:
                    status = "timeout"
                    break
                time.sleep(POLL_INTERVAL_S)
        finally:
            if process is not None:
                cleanup = _stop_tree(process, job, policy.grace_s)
            if job is not None:
                job.close()
            for thread in started_threads:
                thread.join(JOIN_TIMEOUT_S)
            # 生きている読み書きスレッドのパイプは、閉じるとロック待ちで戻れないので閉じない
            stuck = {id(t) for t in started_threads if t.is_alive()}
            if stuck:
                cleanup = "failed"
            if process is not None:
                owners = (
                    (process.stdin, writer),
                    (process.stdout, out_reader),
                    (process.stderr, err_reader),
                )
                for stream, owner in owners:
                    if owner is not None and id(owner) in stuck:
                        continue
                    try:
                        if stream is not None:
                            stream.close()
                    except (OSError, ValueError):
                        pass

        assert process is not None and out_reader is not None and err_reader is not None
        if status == "spawn_failed":
            return self._result(
                request,
                "spawn_failed",
                started,
                error="thread_start_failed",
                cleanup=cleanup,
            )
        stdout = bytes(out_reader.data)
        stderr = bytes(err_reader.data)
        exit_code = process.returncode if status == "ok" else None
        if status == "ok" and out_reader.exceeded.is_set():
            status = "output_too_large"
            exit_code = None
        if status == "ok" and exit_code != 0:
            status = "nonzero_exit"
        if status != "ok":
            return self._result(
                request,
                status,
                started,
                exit_code=exit_code,
                error="stdout_too_large" if status == "output_too_large" else status,
                stdout=stdout,
                stderr=stderr,
                cleanup=cleanup,
            )
        value, error = self._parse(stdout, request.validator)
        if error is not None:
            return self._result(
                request,
                "invalid_output",
                started,
                exit_code=exit_code,
                error=error,
                stdout=stdout,
                stderr=stderr,
                cleanup=cleanup,
            )
        return self._result(
            request,
            "ok",
            started,
            exit_code=exit_code,
            value=value,
            stdout=stdout,
            stderr=stderr,
            cleanup=cleanup,
        )

    # {
    #   "責務": "子プロセスを環境ごとの方式で起動する",
    #   "処理": ["環境変数を許可リストで作る", "Windowsは新グループで起動してJobへ入れる", "POSIXは新セッションで起動する"],
    #   "引数": {"policy": "起動の制限"},
    #   "戻り値": {"pair": "(Popen, Job。POSIXではNone)"}
    # }
    def _spawn(
        self, policy: RunnerPolicy
    ) -> tuple[subprocess.Popen, _WindowsJob | None]:
        kwargs: dict = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(
            list(policy.argv),
            cwd=str(policy.cwd),
            env=_build_env(policy.env_allowlist),
            shell=False,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **kwargs,
        )
        if not IS_WINDOWS:
            return process, None
        job: _WindowsJob | None = None
        try:
            job = _WindowsJob()
            job.assign(process)
        except Exception as exc:
            # Jobに入れられなければ子孫を止められないので、止めて起動失敗にする
            process.kill()
            process.wait()
            if job is not None:
                job.close()
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
            raise exc
        return process, job

    # {
    #   "責務": "標準出力のバイト列をJSONオブジェクトとして検査する",
    #   "処理": ["UTF-8として読む", "空・JSON不正・非オブジェクトを弾く", "validatorを呼ぶ"],
    #   "引数": {"stdout": "標準出力のバイト列", "validator": "検査関数またはNone"},
    #   "戻り値": {"pair": "(値, エラーコード)。正常ならエラーコードはNone"}
    # }
    def _parse(
        self, stdout: bytes, validator: Validator | None
    ) -> tuple[dict | None, str | None]:
        try:
            text = stdout.decode("utf-8")
        except UnicodeDecodeError:
            return None, "invalid_utf8"
        if not text.strip():
            return None, "empty_output"
        try:
            data = json.loads(text, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            return None, "invalid_json"
        if not isinstance(data, dict):
            return None, "not_object"
        if validator is not None:
            try:
                code = validator(data)
            except Exception:  # noqa: BLE001 呼び出し側の検査関数の失敗は不正出力として扱う
                return None, "validator_error"
            if code is not None:
                return None, str(code)
        return data, None

    # {
    #   "責務": "RunnerResultを組み立てる（経過時間を測り、内容はログへ出さない）",
    #   "処理": ["経過ミリ秒を求める", "診断用の抜粋を作る"],
    #   "引数": {"request": "要求", "status": "状態", "started": "開始のmonotonic時刻", "そのほか": "結果の各項目"},
    #   "戻り値": {"result": "RunnerResult"}
    # }
    def _result(
        self,
        request: RunnerRequest,
        status: str,
        started: float,
        exit_code: int | None = None,
        value: dict | None = None,
        error: str | None = None,
        stdout: bytes = b"",
        stderr: bytes = b"",
        cleanup: str = "clean",
    ) -> RunnerResult:
        return RunnerResult(
            request_id=request.request_id,
            status=status,
            exit_code=exit_code,
            value=value if status == "ok" else None,
            error_code=None if status == "ok" else error,
            stdout_excerpt=_excerpt(stdout),
            stderr_excerpt=_excerpt(stderr),
            elapsed_ms=(time.monotonic() - started) * 1000.0,
            cleanup=cleanup,
        )
