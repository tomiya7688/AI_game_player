from __future__ import annotations

import ctypes
import os
import time
from contextlib import nullcontext
from ctypes import wintypes
from dataclasses import replace
from typing import Any, Callable, ContextManager, TYPE_CHECKING

if TYPE_CHECKING:
    from ai_game_player.action_executor import ExecutionResult

from ai_game_player.cursor_trajectory import cursor_matches, trajectory_points
from ai_game_player.fail_safe_runtime import InputLedger, _note_suppressed
from ai_game_player.input_modes import validate_input_mode
from ai_game_player.input_origin import SELF_INPUT_MARKER, SENT_KEYS
from ai_game_player.input_motion_profile import (
    InputMotionProfile,
    InputStep,
    StepKind,
    expand_action,
)
from ai_game_player.key_timing import KeyPlan, KeyTimingProfile, plan_key_action
from ai_game_player.manual_mouse_diagnostics import (
    CursorSendRecord,
    ManualMouseDetected,
    build_diagnostics,
    try_read_cursor,
)
from ai_game_player.models import ActionCandidate
from ai_game_player.windows_abi import configure_user32_prototypes


SPECIAL_KEYS = {
    "ENTER": 0x0D,
    "SPACE": 0x20,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "TAB": 0x09,
    "BACKSPACE": 0x08,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "SHIFT": 0x10,
    "CTRL": 0x11,
    "ALT": 0x12,
    "F12": 0x7B,
}

# release_allでの解放順。小さいほど先に解放する（主キーは0）。
MODIFIER_RELEASE_RANK = {
    SPECIAL_KEYS["ALT"]: 1,
    SPECIAL_KEYS["SHIFT"]: 2,
    SPECIAL_KEYS["CTRL"]: 3,
}

WINDOW_MESSAGE_MOUSE_UP_FAILURE_MESSAGE = (
    "対象ウィンドウへのマウス解放送信に失敗しました。"
    "ボタンが押されたままの可能性があります。Sessionを停止し、対象ウィンドウの状態を確認してください。"
)


# GetAncestorで最上位ウィンドウを得る指定値（GA_ROOT）。
_GA_ROOT = 2


# {
#   責務: [_user32_with_prototypes: 入力送信に使うuser32関数を取得し、Windows ABIの型を設定する]
#   処理: [ctypes.windllからuser32を取得し、HWND・座標・message引数と戻り値のprototypeを宣言する]
#   引数: []
#   戻り値: [Any: prototype設定後のuser32ライブラリまたはtest double]
# }
def _user32_with_prototypes() -> Any:
    user32 = getattr(ctypes, "windll").user32
    configure_user32_prototypes(user32)
    return user32


# {
#   "責務": ["WindowsInputExecutor: HWND・PIDが一致した対象へWindows入力を送る"],
#   "フィールド": ["window_handle: 選択済みウィンドウハンドル", "window_process_id: ウィンドウ選択時の所有PID", "input_mode: window_messageまたはグローバルmouse方式", "automated_cursor_position_callback: 自動カーソル移動の進行状態を通知する関数", "key_timing: キー操作の時間の設定と上限", "motion_profile: マウス移動とクリックの時間・経路の設定", "last_key_trace: 直前のキー操作の(事象, 仮想キー, 時刻)"],
#   "処理": ["1: 入力対象の現行PIDを実行直前に検証する", "2: 選択された入力方式に限定して操作する", "3: held状態をfail-safe ledgerと同期する"]
# }
class WindowsInputExecutor:
    """Executes already-guarded Windows input and mirrors held state to the fail-safe ledger."""

    # {
    #   "責務": ["__init__: 対象ウィンドウの識別情報と停止・ledger設定を保持する"],
    #   "処理": ["1: HWND・入力方式・期待PIDを保存する", "2: stop checker・ledger・カーソル移動通知関数を保持する", "3: 不正な入力方式とhold TTLを拒否する"],
    #   "引数": ["window_handle: 選択対象のHWND", "input_mode: 入力方式", "window_process_id: 選択時の対象プロセスID", "stop_checker: 緊急停止状態を確認する関数", "input_admission: 実OS押下/カーソルAPI直前のI/O無し一手検査。解放APIは対象外", "input_ledger: held入力状態の記録先", "automated_cursor_position_callback: 自動クリックの開始・完了を停止監視へ通知する関数", "key_timing: キー操作の時間の設定（省略時は既定のProfile）", "clock: 単調時計（試験用の注入。省略時はtime.monotonic）", "sleep: 待ち関数（試験用の注入。省略時はtime.sleep）", "motion_profile: mouse方式の移動とクリックの設定（省略時は既定のProfile）"],
    #   "戻り値": [],
    #   "エラー": ["未対応入力方式または非正数hold TTLでValueError"]
    # }
    def __init__(
        self,
        window_handle: int | None = None,
        input_mode: str = "mouse",
        window_process_id: int | None = None,
        *,
        stop_checker: Callable[[], bool] | None = None,
        input_admission: Callable[[], None] | None = None,
        input_ledger: InputLedger | None = None,
        hold_ttl_seconds: float | None = None,
        automated_cursor_position_callback: Callable[
            [tuple[int, int] | None, bool], None
        ]
        | None = None,
        key_timing: KeyTimingProfile | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        motion_profile: InputMotionProfile | None = None,
    ) -> None:
        self.window_handle = window_handle
        self.input_mode = validate_input_mode(input_mode)
        self.window_process_id = window_process_id
        self.stop_checker = stop_checker or (lambda: False)
        self.input_admission = input_admission
        self.input_ledger = input_ledger
        self.automated_cursor_position_callback = automated_cursor_position_callback
        self.hold_ttl_seconds = (
            1.0 if hold_ttl_seconds is None else float(hold_ttl_seconds)
        )
        if self.hold_ttl_seconds <= 0:
            raise ValueError("hold TTL must be positive")
        self.key_timing = key_timing or KeyTimingProfile()
        self.motion_profile = motion_profile or InputMotionProfile()
        self._clock = clock
        self._sleep = sleep
        self._last_key_release_at: float | None = None
        self.last_key_trace: list[tuple[str, int, float]] = []
        self._cursor_sends = CursorSendRecord()
        self.input_dispatch_started = False
        self.input_dispatch_started_at_ns: int | None = None
        self._held_keys: set[int] = set()
        self._held_mouse: set[str] = set()
        self._held_mouse_lparams: dict[str, int] = {}

    # {
    #   責務: [_admit_input: 実OS押下/カーソルAPI直前に期限と停止を照合する]
    #   処理: [前処理中の失効を拒否し、held解放APIは妨げない]
    #   引数: [なし] 戻り値: [なし] エラー: [RuntimeError: 停止, Exception: 明示admission拒否]
    # }
    def _admit_input(self) -> None:
        if self.stop_checker():
            raise RuntimeError("emergency stop: input stopped before OS dispatch")
        if self.input_admission is not None:
            self.input_admission()

    # {
    #   責務: [_mark_dispatch_started: 最初の実OS API呼出し境界の時刻を監査用に保存する]
    #   処理: [API成功・ゲーム処理完了の証明とはせず、既存dispatch flagの意味を維持する]
    #   引数: [なし] 戻り値: [なし]
    # }
    def _mark_dispatch_started(self) -> None:
        if not self.input_dispatch_started:
            self.input_dispatch_started_at_ns = time.monotonic_ns()
        self.input_dispatch_started = True

    # {
    #   責務: [has_held_inputs: このExecutorが所有する押下状態をI/Oなしで確認する]
    #   処理: [owned key/mouseの集合だけを調べ、実ユーザー入力やledger fileを読まない]
    #   引数: [self: 所有状態を確認するExecutor]
    #   戻り値: [bool: 未解放のowned入力がある場合True。実行中かどうかは別の境界で検査する]
    # }
    @property
    def has_held_inputs(self) -> bool:
        return bool(self._held_keys or self._held_mouse)

    # {
    #   責務: [
    #     execute: 停止・対象同一性を確認して候補操作を実行する
    #   ]
    #   処理: [
    #     1: dispatch状態を未送信へ戻し、Windows実行環境と停止状態を確認する
    #     2: 入力操作ならHWNDとPIDが選択時のままか確認する
    #     3: click/key/wait候補を処理し、前処理後の最初の入力API呼出しでdispatch境界到達を記録する
    #   ]
    #   引数: [
    #     candidate: 安全評価済みの操作候補
    #   ]
    #   戻り値: [
    #     ExecutionResult: 実行結果
    #   ]
    #   エラー: [
    #     Windows以外・停止中・対象不一致・未対応候補でRuntimeErrorまたはValueError
    #   ]
    # }
    def execute(self, candidate: ActionCandidate) -> ExecutionResult:
        from ai_game_player.action_executor import ExecutionResult

        self.input_dispatch_started = False
        self.input_dispatch_started_at_ns = None
        if os.name != "nt":
            raise RuntimeError("WindowsInputExecutor requires Windows")
        if self.stop_checker():
            raise RuntimeError("emergency stop is active")
        if candidate.kind in {"click", "double_click", "key"}:
            self._verify_target_identity()
        if candidate.kind in {"click", "double_click"}:
            self._execute_click(candidate)
            detail = (
                "Windows target message sent"
                if self.input_mode == "window_message"
                else "Windows mouse input sent"
            )
            return ExecutionResult(candidate.action_id, True, "live", detail)
        if candidate.kind == "key":
            self._execute_key(candidate)
            return ExecutionResult(
                candidate.action_id, True, "live", "Windows key input sent"
            )
        if candidate.kind == "wait":
            try:
                duration = float(candidate.label or "0.5")
            except ValueError:
                duration = 0.5
            self._interruptible_sleep(duration)
            return ExecutionResult(candidate.action_id, True, "live", "Wait completed")
        raise ValueError(f"unsupported live action kind: {candidate.kind}")

    # {
    #   責務: [
    #     _verify_target_identity: 入力直前にHWNDが列挙時のPIDの所有物か検証する
    #   ]
    #   処理: [
    #     1: HWNDと期待PIDの存在を確認する
    #     2: IsWindowでハンドルの有効性を確認する
    #     3: GetWindowThreadProcessIdの結果を期待PIDと比較する
    #   ]
    #   引数: []
    #   戻り値: []
    #   エラー: [
    #     対象未選択・失効・PID変更でRuntimeError
    #   ]
    # }
    def _verify_target_identity(self) -> None:
        if self.window_handle is None or not self.window_process_id:
            raise RuntimeError(
                "live Windows input requires a selected window and its process identity"
            )

        user32 = _user32_with_prototypes()
        if not user32.IsWindow(self.window_handle):
            raise RuntimeError("selected target window is no longer available")

        process_id = ctypes.c_ulong()
        if not user32.GetWindowThreadProcessId(
            self.window_handle, ctypes.byref(process_id)
        ):
            raise RuntimeError("selected target process identity is unavailable")
        if int(process_id.value) != self.window_process_id:
            raise RuntimeError(
                "selected target window now belongs to a different process"
            )

    # {
    #   "責務": "このExecutorが保持する入力をすべて解放する",
    #   "処理": "修飾キーを最後にする順で、1件が失敗しても全件のOS解放を先に送り、解放できた分の台帳記録を後で1回の排他区間で消す。排他区間に入れなければ記録を残し、待ちは1回にする",
    #   "引数": "なし",
    #   "戻り値": "なし",
    #   "エラー": "OS解放の失敗は全件を送った後に最初の例外を送出し、解放できていない記録は保持状態と台帳に残す。各失敗はWARNING logに残す"
    # }
    def release_all(self) -> None:
        if os.name != "nt":
            self._held_keys.clear()
            self._held_mouse.clear()
            if self.input_ledger is not None:
                try:
                    self.input_ledger.clear()
                except Exception:
                    pass
            return
        # 台帳の排他待ちで後続の解放が遅れないよう、OSへの解放をすべて送ってから記録を消す。
        keys: list[int] = []
        buttons: list[str] = []
        first_error: Exception | None = None
        try:
            # 修飾キーは主キーの後に、押した順の逆（ALT、SHIFT、CTRL）で解放する。
            for virtual_key in sorted(
                self._held_keys, key=lambda code: MODIFIER_RELEASE_RANK.get(code, 0)
            ):
                try:
                    self._key_up(virtual_key, record=False)
                except Exception as error:
                    _note_suppressed("release_all_os", error)
                    first_error = first_error or error
                else:
                    keys.append(virtual_key)
            for button in tuple(self._held_mouse):
                try:
                    self._mouse_up(button, record=False)
                except Exception as error:
                    _note_suppressed("release_all_os", error)
                    first_error = first_error or error
                else:
                    buttons.append(button)
        finally:
            try:
                # 外側で1回だけ排他を取る。内側の消去は入れ子になり、再び待たない。
                with self._ledger_transaction():
                    for virtual_key in keys:
                        self._ledger_release_key(virtual_key)
                    for button in buttons:
                        self._ledger_release_mouse(button)
            except Exception as error:
                # 区間に入れない場合は記録を残し、watchdogの解放に任せる。
                _note_suppressed("release_all_ledger", error)
        if first_error is not None:
            raise first_error

    # {
    #   "責務": ["_execute_click: 対象ウィンドウの座標を指定方式でクリックする"],
    #   "処理": ["window_message方式では対象へmessageを送る。mouse方式では連続移動してから安全確認付きでクリックする"],
    #   "引数": ["candidate: 安全評価済みクリック候補とウィンドウ内座標"],
    #   "戻り値": [],
    #   "エラー": ["座標欠落でValueError。停止・対象変化・手動操作・Win32入力API失敗時はRuntimeError"]
    # }
    def _execute_click(self, candidate: ActionCandidate) -> None:
        if candidate.x is None or candidate.y is None:
            raise ValueError("click action requires coordinates")
        user32 = _user32_with_prototypes()
        if self.input_mode == "window_message":
            if self.window_handle is None:
                raise RuntimeError("window_message requires a selected window")
            rect = (ctypes.c_long * 4)()
            if not user32.GetWindowRect(self.window_handle, ctypes.byref(rect)):
                raise RuntimeError("GetWindowRect failed")
            point = (ctypes.c_long * 2)(
                int(rect[0]) + candidate.x, int(rect[1]) + candidate.y
            )
            if not user32.ScreenToClient(self.window_handle, ctypes.byref(point)):
                raise RuntimeError("ScreenToClient failed")
            lparam = (int(point[1]) << 16) | (int(point[0]) & 0xFFFF)
            self._post_click(lparam)
            if candidate.kind == "double_click":
                self._interruptible_sleep(0.05)
                self._post_click(lparam)
            return

        self._execute_mouse_click(candidate, user32)

    # {
    #   "責務": ["_execute_mouse_click: 連続移動の後、対象と座標を再検証してクリックする"],
    #   "処理": ["開始時の矩形・前面ウィンドウ・カーソル位置を基準にInput Planへ展開し、移動・押下・待ちを順に実行する。押下は必ず解放する"],
    #   "引数": ["candidate: 座標を持つクリック候補, user32: prototype設定後のuser32"],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 停止・対象変化・手動操作・API失敗。ValueError: 時間設定が上限に反する"]
    # }
    def _execute_mouse_click(self, candidate: ActionCandidate, user32: Any) -> None:
        assert candidate.x is not None and candidate.y is not None
        rect: tuple[int, int, int, int] | None = None
        foreground = 0
        x, y = candidate.x, candidate.y
        if self.window_handle is not None:
            rect = self._window_rect(user32)
            foreground = int(user32.GetForegroundWindow() or 0)
            x, y = x + rect[0], y + rect[1]
        start = self._read_cursor(user32)
        # 直前のクリックのボタン送信時刻は、次のクリックの診断へ引き継ぐ。
        button_at = self._cursor_sends.button_at
        self._cursor_sends = CursorSendRecord()
        self._cursor_sends.button_at = button_at
        # 対象の矩形も x・y と同じ座標系へ移す（Fitts則の有効幅は矩形から求めるため）。
        bbox = candidate.bbox
        if bbox is not None and self.window_handle is not None:
            assert rect is not None
            bbox = (bbox[0] + rect[0], bbox[1] + rect[1], bbox[2], bbox[3])
        plan = expand_action(
            replace(candidate, x=x, y=y, bbox=bbox),
            start,
            self.motion_profile,
            hold_ttl_seconds=self.hold_ttl_seconds,
            known_keys=frozenset(SPECIAL_KEYS),
        )

        # {
        #   "責務": ["verify_click: 押下の直前に対象と目標座標を再検証する"],
        #   "処理": ["停止・対象・カーソル位置・目標の最前面ウィンドウを確認する"],
        #   "引数": [],
        #   "戻り値": [],
        #   "エラー": ["RuntimeError: いずれかが一致しない"]
        # }
        def verify_click() -> None:
            self._verify_unchanged(user32, rect, foreground, (x, y), "pre_click")
            if self.window_handle is not None:
                hit = user32.WindowFromPoint(wintypes.POINT(x, y))
                root = user32.GetAncestor(hit, _GA_ROOT) if hit else None
                if int(root or 0) != self.window_handle:
                    raise RuntimeError(
                        "目標座標に対象以外のウィンドウがあるためクリックを送信しませんでした。"
                    )
            # 確認の間に入った停止要求も反映する。
            self._admit_input()

        for step in plan.steps:
            if step.kind is StepKind.MOVE_CURSOR:
                self._move_cursor(user32, step, rect, foreground)
            elif step.kind is StepKind.WAIT:
                self._interruptible_sleep(step.duration_seconds)
            elif step.kind is StepKind.MOUSE_DOWN:
                self._mouse_down("left", verify=verify_click)
                try:
                    self._interruptible_sleep(
                        self.motion_profile.mouse.click_down_seconds
                    )
                finally:
                    # 送信時刻は _mouse_up が送信成功の直後に記録する。
                    self._release_click()

    # {
    #   "責務": ["_move_cursor: カーソルを経路に沿って連続移動し、停止監視へ通知する"],
    #   "処理": ["単調時計の時刻まで停止を確認しながら待ち、各点の前に対象と手動操作を確認して送る。中断時は最後に送れた点を完了として通知する"],
    #   "引数": ["user32: prototype設定後のuser32, step: 画面座標の移動段階, rect: 開始時の矩形, foreground: 開始時の前面ウィンドウ"],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 停止・対象変化・手動操作・SetCursorPos失敗"]
    # }
    def _move_cursor(
        self,
        user32: Any,
        step: InputStep,
        rect: tuple[int, int, int, int] | None,
        foreground: int,
    ) -> None:
        assert step.from_xy is not None and step.to_xy is not None
        bounds = None
        if rect is not None:
            # 始点と目標がウィンドウ外でも、途中の点が端へ飛ばないように含める。
            xs, ys = zip(step.from_xy, step.to_xy)
            bounds = (
                min(rect[0], *xs),
                min(rect[1], *ys),
                max(rect[2], *(value + 1 for value in xs)),
                max(rect[3], *(value + 1 for value in ys)),
            )
        notify = self.automated_cursor_position_callback or (lambda *_args: None)
        last = step.from_xy
        sent: tuple[int, int] | None = None
        completed = False
        origin = self._now()
        try:
            points = trajectory_points(step, bounds)
            self._cursor_sends.planned_count = len(points)
            for offset, point in points:
                self._interruptible_sleep(max(0.0, origin + offset - self._now()))
                self._verify_unchanged(user32, rect, foreground, last, "move")
                notify(point, True)
                self._admit_input()
                self._mark_dispatch_started()
                if not user32.SetCursorPos(*point):
                    raise RuntimeError(
                        "SetCursorPos に失敗したためクリックを送信しませんでした。"
                        "対象ウィンドウが有効か確認し、必要ならウィンドウを再選択してから再試行してください。"
                    )
                # 直後の読み値は診断用。判定は次の点の前の照合が行う。
                self._cursor_sends.record(
                    last, point, self._now(), try_read_cursor(user32)
                )
                last = sent = point
            completed = True
        finally:
            notify(step.to_xy if completed else sent, False)

    # {
    #   "責務": ["_verify_unchanged: 対象ウィンドウとカーソルが移動開始時の想定どおりかを確認する"],
    #   "処理": ["HWNDとPID、矩形、前面ウィンドウを照合し、カーソルが直前の位置にあるかを確認する"],
    #   "引数": ["user32: user32, rect: 開始時の矩形, foreground: 開始時の前面ウィンドウ, expected: カーソルがあるべき画面座標, stage: 診断に残す段階（moveまたはpre_click）"],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 対象の喪失・移動・前面の変化・手動のカーソル移動"]
    # }
    def _verify_unchanged(
        self,
        user32: Any,
        rect: tuple[int, int, int, int] | None,
        foreground: int,
        expected: tuple[int, int],
        stage: str,
    ) -> None:
        if self.window_handle is not None:
            if self.window_process_id is not None:
                self._verify_target_identity()
            if self._window_rect(user32) != rect:
                raise RuntimeError(
                    "対象ウィンドウが移動したためクリックを送信しませんでした。"
                )
            if int(user32.GetForegroundWindow() or 0) != foreground:
                raise RuntimeError(
                    "前面ウィンドウが変わったためクリックを送信しませんでした。"
                )
        actual = self._read_cursor(user32)
        if not cursor_matches(actual, expected):
            raise ManualMouseDetected(
                build_diagnostics(
                    user32,
                    self._cursor_sends,
                    stage=stage,
                    expected=expected,
                    actual=actual,
                    rect=rect,
                    now=self._now(),
                )
            )

    # {
    #   "責務": ["_window_rect: 対象ウィンドウの画面上の矩形を読む"],
    #   "処理": ["GetWindowRectの結果をtupleにする"],
    #   "引数": ["user32: user32"],
    #   "戻り値": ["tuple: (左, 上, 右, 下)"],
    #   "エラー": ["RuntimeError: GetWindowRectの失敗"]
    # }
    def _window_rect(self, user32: Any) -> tuple[int, int, int, int]:
        rect = (ctypes.c_long * 4)()
        if not user32.GetWindowRect(self.window_handle, ctypes.byref(rect)):
            raise RuntimeError("GetWindowRect failed")
        return int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])

    # {
    #   "責務": ["_read_cursor: 現在のカーソル位置を読む"],
    #   "処理": ["GetCursorPosの結果をtupleにする"],
    #   "引数": ["user32: user32"],
    #   "戻り値": ["tuple: (x, y) 画面座標"],
    #   "エラー": ["RuntimeError: 位置を読めない"]
    # }
    def _read_cursor(self, user32: Any) -> tuple[int, int]:
        point = (ctypes.c_long * 2)()
        if not user32.GetCursorPos(ctypes.byref(point)):
            raise RuntimeError(
                "カーソル位置を取得できないためクリックを送信しませんでした。"
            )
        return int(point[0]), int(point[1])

    # {
    #   "責務": ["_release_click: 押下中の左ボタンを解放する"],
    #   "処理": ["停止側で解放済みなら何もしない。解放に失敗したら1回だけ再送して例外を返す"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["Exception: 解放APIの失敗"]
    # }
    def _release_click(self) -> None:
        if "left" not in self._held_mouse:
            return
        try:
            self._mouse_up("left")
        except Exception:
            self._mouse_up("left")
            raise

    # {
    #   責務: [_post_click: window_message方式で対象ウィンドウへマウス押下・解放messageを送る]
    #   処理: [記録と押下を台帳の排他区間で行う。PostMessageWの戻り値を各送信で確認し、解放失敗時はheld状態を保持して再試行可能にする]
    #   引数: [lparam: クリック位置を対象client座標としてpackした値]
    #   戻り値: []
    #   エラー: [HWND欠落または送信失敗でRuntimeError。失敗した操作と利用者の確認手順を示す]
    # }
    def _post_click(self, lparam: int) -> None:
        user32 = _user32_with_prototypes()
        if self.window_handle is None:
            raise RuntimeError("window_message requires a selected window")
        down_sent = False
        up_sent = False
        try:
            # 記録と押下の間にwatchdogの解放が入らないよう1区間にする。
            with self._ledger_transaction():
                self._ledger_hold_mouse("left")
                self._admit_input()
                self._mark_dispatch_started()
                if not user32.PostMessageW(self.window_handle, 0x0201, 0x0001, lparam):
                    raise RuntimeError(
                        "対象ウィンドウへのマウス押下送信に失敗しました。"
                        "対象ウィンドウが応答しているか、window_message方式の入力を受け付けるか確認して再試行してください。"
                    )
                down_sent = True
                self._held_mouse.add("left")
                self._held_mouse_lparams["left"] = lparam
            if not user32.PostMessageW(self.window_handle, 0x0202, 0, lparam):
                raise RuntimeError(WINDOW_MESSAGE_MOUSE_UP_FAILURE_MESSAGE)
            up_sent = True
        finally:
            if not down_sent or up_sent:
                self._held_mouse.discard("left")
                self._held_mouse_lparams.pop("left", None)
                self._ledger_release_mouse("left")

    # {
    #   "責務": ["_execute_key: key Actionを上限内の時間計画にして実行する"],
    #   "処理": ["labelのchordと押下時間を検査して計画を作り、_run_key_planへ渡す。検査に失敗した場合は何も送らない"],
    #   "引数": ["candidate: key labelとhold_secondsを持つ安全評価済みAction"],
    #   "戻り値": [],
    #   "エラー": ["ValueError: 未対応label・禁止chord・上限超過。RuntimeError: 停止や入力APIの失敗"]
    # }
    def _execute_key(self, candidate: ActionCandidate) -> None:
        self._run_key_plan(
            plan_key_action(
                candidate.label,
                candidate.hold_seconds,
                self.key_timing,
                hold_ttl_seconds=self.hold_ttl_seconds,
                known_keys=frozenset(SPECIAL_KEYS),
            )
        )

    # {
    #   "責務": ["_run_key_plan: 検査済みの時間計画を、停止可能な押下・解放の列として実行する"],
    #   "処理": ["1: 全キーを仮想キーへ解決してから、直前のキー操作との間隔とrepeat間隔を待つ", "2: 待った後と2打目以降は対象の同一性を確認し直し、修飾キー、主キーの順に押して待つ", "3: 成否にかかわらず押した逆順で解放し、停止中なら残りもrelease_allする"],
    #   "引数": ["plan: plan_key_actionが作った計画"],
    #   "戻り値": [],
    #   "エラー": ["ValueError: 仮想キーを解決できない。RuntimeError: 停止・対象変化・入力APIの失敗"]
    # }
    def _run_key_plan(self, plan: KeyPlan) -> None:
        keys = [self._virtual_key(name) for name in (*plan.modifiers, plan.key)]
        self.last_key_trace = []
        for index in range(plan.repeat_count):
            gap = (
                plan.repeat_interval_seconds
                if index
                else self.key_timing.inter_key_seconds
            )
            waited = False
            if self._last_key_release_at is not None:
                remaining = self._last_key_release_at + gap - self._now()
                if remaining > 0:
                    self._interruptible_sleep(remaining)
                    waited = True
            # 2打目以降は、待ち時間が無くても前の打鍵の間に対象が変わり得る。
            if (index or waited) and self.window_process_id is not None:
                self._verify_target_identity()
            self._press_and_release(keys, plan.press_seconds)

    # {
    #   "責務": ["_press_and_release: 1打分の押下と、必ず行う逆順の解放"],
    #   "処理": ["1: 押下を順に送り、押下時間を待つ", "2: finallyで押せたキーを逆順に解放し、1件の失敗で残りを止めない", "3: 解放失敗は保持状態と台帳に残す。先に停止などの例外があれば、それを保ち解放失敗を原因に連結する"],
    #   "引数": ["keys: 押す順の仮想キー, seconds: 押下時間"],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 停止・admission拒否・入力APIの失敗"]
    # }
    def _press_and_release(self, keys: list[int], seconds: float) -> None:
        pressed: list[int] = []
        release_error: Exception | None = None
        primary: BaseException | None = None
        try:
            for virtual_key in keys:
                self._key_down(virtual_key)
                pressed.append(virtual_key)
                self.last_key_trace.append(("down", virtual_key, self._now()))
            self._interruptible_sleep(seconds)
        except BaseException as error:
            primary = error
            raise
        finally:
            for virtual_key in reversed(pressed):
                # Stop側のrelease_allが先に解放したキーは、二重に解放しない。
                if virtual_key not in self._held_keys:
                    continue
                try:
                    self._key_up(virtual_key)
                except Exception as error:
                    _note_suppressed("key_plan_release", error)
                    release_error = release_error or error
                else:
                    self.last_key_trace.append(("up", virtual_key, self._now()))
            if pressed:
                self._last_key_release_at = self._now()
            if release_error is not None:
                if primary is None:
                    raise release_error
                if primary.__cause__ is None:
                    raise primary from release_error

    # {
    #   "責務": ["_virtual_key: キー名または1文字を仮想キーへ解決する"],
    #   "処理": ["定義済みkey名を優先し、それ以外は先頭のWCHARをVkKeyScanWへ渡す"],
    #   "引数": ["name: キー名またはlabel"],
    #   "戻り値": ["int: 仮想キーコード"],
    #   "エラー": ["ValueError: 解決できない"]
    # }
    def _virtual_key(self, name: str) -> int:
        key_code = SPECIAL_KEYS.get(name.strip().upper())
        if key_code is None:
            key_code = _user32_with_prototypes().VkKeyScanW(name[0]) if name else -1
        if key_code < 0:
            raise ValueError("key action requires a supported key label")
        return key_code & 0xFF

    # {
    #   "責務": ["_now: 注入された時計、なければtime.monotonicで現在時刻を返す"],
    #   "処理": ["呼出し時に解決する"],
    #   "引数": [],
    #   "戻り値": ["float: 単調秒"]
    # }
    def _now(self) -> float:
        return self._clock() if self._clock is not None else time.monotonic()

    # {
    #   責務: [_key_down: 選択した入力方式でキー押下を送り、成功したheld状態を記録する]
    #   処理: [記録と押下を台帳の排他区間で行う。window_message方式ではPostMessageWの戻り値を検査し、失敗時はledgerを解放する。それ以外は自己入力の印と送信記録を付けてkeybd_eventで送る]
    #   引数: [virtual_key: Windowsが定義する押下対象の仮想キーコード]
    #   戻り値: []
    #   エラー: [対象HWND欠落またはwindow_message送信失敗でRuntimeError。対象の応答状態と入力方式の確認を促す]
    # }
    def _key_down(self, virtual_key: int) -> None:
        user32 = _user32_with_prototypes()
        with self._ledger_transaction():
            self._ledger_hold_key(virtual_key)
            try:
                if self.input_mode == "window_message":
                    if self.window_handle is None:
                        raise RuntimeError("window_message requires a selected window")
                    self._admit_input()
                    self._mark_dispatch_started()
                    if not user32.PostMessageW(
                        self.window_handle, 0x0100, virtual_key, 0
                    ):
                        raise RuntimeError(
                            "対象ウィンドウへのキー押下送信に失敗しました。"
                            "対象ウィンドウが応答しているか、window_message方式の入力を受け付けるか確認して再試行してください。"
                        )
                else:
                    self._admit_input()
                    self._mark_dispatch_started()
                    SENT_KEYS.note(virtual_key)
                    user32.keybd_event(virtual_key, 0, 0, SELF_INPUT_MARKER)
            except Exception:
                self._ledger_release_key(virtual_key)
                raise
            self._held_keys.add(virtual_key)

    # {
    #   "責務": "選択した入力方式でキー解放を送り、成功後にheld状態を消す",
    #   "処理": "window_message方式ではPostMessageWの戻り値を検査し、失敗時はheld状態とledgerを維持する。それ以外は自己入力の印と送信記録を付けてkeybd_eventで送る",
    #   "引数": [
    #     "virtual_key: Windowsが定義する解放対象の仮想キーコード",
    #     "record: 解放後に台帳記録を消すか"
    #   ],
    #   "戻り値": [],
    #   "エラー": "対象HWND欠落またはwindow_message送信失敗でRuntimeError。キー残留の可能性とSession停止を示す"
    # }
    def _key_up(self, virtual_key: int, *, record: bool = True) -> None:
        user32 = _user32_with_prototypes()
        released = False
        try:
            if self.input_mode == "window_message":
                if self.window_handle is None:
                    raise RuntimeError("window_message requires a selected window")
                if not user32.PostMessageW(self.window_handle, 0x0101, virtual_key, 0):
                    raise RuntimeError(
                        "対象ウィンドウへのキー解放送信に失敗しました。"
                        "キーが押されたままの可能性があります。Sessionを停止し、対象ウィンドウの状態を確認してください。"
                    )
            else:
                SENT_KEYS.note(virtual_key)
                user32.keybd_event(virtual_key, 0, 2, SELF_INPUT_MARKER)
            released = True
        finally:
            if released:
                self._held_keys.discard(virtual_key)
                if record:
                    self._ledger_release_key(virtual_key)

    # {
    #   "責務": ["_mouse_down: owned ledgerを登録してからマウス押下APIを呼ぶ"],
    #   "処理": ["記録と押下を台帳の排他区間で行う。前処理後にdispatch信号を立て、自己入力の印を付けて送り、API完了後にheld状態を保存する"],
    #   "引数": ["button: 押下対象。現在はleftのみ, verify: 排他区間内で押下の直前に行う再検証"],
    #   "戻り値": ["なし"],
    #   "エラー": ["ValueError: 非対応button, Exception: ledgerまたは入力APIの失敗"]
    # }
    def _mouse_down(
        self, button: str, *, verify: Callable[[], None] | None = None
    ) -> None:
        if button != "left":
            raise ValueError(f"unsupported mouse button: {button}")
        with self._ledger_transaction():
            self._ledger_hold_mouse(button)
            try:
                self._admit_input()
                if verify is not None:
                    verify()
                self._mark_dispatch_started()
                _user32_with_prototypes().mouse_event(
                    0x0002, 0, 0, 0, SELF_INPUT_MARKER
                )
            except Exception:
                self._ledger_release_mouse(button)
                raise
            self._held_mouse.add(button)

    # {
    #   "責務": "選択した入力方式でマウスボタンを解放し、成功後にheld状態を消す",
    #   "処理": "window_message方式ではPostMessageWの戻り値を検査し、失敗時はheld状態とledgerを維持する。それ以外は自己入力の印を付けて送る。送信成功の直後に送信時刻を記録し、台帳更新はその後に行う",
    #   "引数": [
    #     "button: held状態に記録した解放対象のマウスボタン名",
    #     "record: 解放後に台帳記録を消すか"
    #   ],
    #   "戻り値": [],
    #   "エラー": "対象HWND欠落またはwindow_message送信失敗でRuntimeError。解放失敗時はSession停止を促す"
    # }
    def _mouse_up(self, button: str, *, record: bool = True) -> None:
        released = False
        try:
            if self.input_mode == "window_message":
                if self.window_handle is None:
                    raise RuntimeError("window_message requires a selected window")
                lparam = self._held_mouse_lparams.get(button, 0)
                if not _user32_with_prototypes().PostMessageW(
                    self.window_handle, 0x0202, 0, lparam
                ):
                    raise RuntimeError(WINDOW_MESSAGE_MOUSE_UP_FAILURE_MESSAGE)
            elif button == "left":
                _user32_with_prototypes().mouse_event(
                    0x0004, 0, 0, 0, SELF_INPUT_MARKER
                )
            released = True
            # 送信成功の直後・台帳更新より前に時刻を残す。台帳の待ちを送信時刻に含めないため。
            self._cursor_sends.button_at = self._now()
        finally:
            if released:
                self._held_mouse.discard(button)
                self._held_mouse_lparams.pop(button, None)
                if record:
                    self._ledger_release_mouse(button)

    # {
    #   "責務": "押下の記録とOS押下を、watchdogの解放が割り込めない区間にする",
    #   "処理": "台帳のtransactionを返す。台帳が無いか代役でtransactionを持たない場合は何もしない区間を返す",
    #   "引数": "なし",
    #   "戻り値": "context manager: 排他区間",
    #   "エラー": "TimeoutError: 区間に入れない場合は押下しない"
    # }
    def _ledger_transaction(self) -> ContextManager[None]:
        factory = getattr(self.input_ledger, "transaction", None)
        return factory() if factory is not None else nullcontext()

    def _ledger_hold_key(self, virtual_key: int) -> None:
        if self.input_ledger is not None:
            self.input_ledger.hold_key(virtual_key, self.hold_ttl_seconds)

    def _ledger_release_key(self, virtual_key: int) -> None:
        if self.input_ledger is not None:
            try:
                self.input_ledger.release_key(virtual_key)
            except Exception:
                pass

    def _ledger_hold_mouse(self, button: str) -> None:
        if self.input_ledger is not None:
            self.input_ledger.hold_mouse(button, self.hold_ttl_seconds)

    def _ledger_release_mouse(self, button: str) -> None:
        if self.input_ledger is not None:
            try:
                self.input_ledger.release_mouse(button)
            except Exception:
                pass

    # {
    #   "責務": ["_interruptible_sleep: 停止を確認しながら指定秒を待つ"],
    #   "処理": ["0.02秒以下に区切り、停止なら保持入力を解放して例外にする。解放失敗は停止例外の原因に連結する。時計とsleepは注入可能"],
    #   "引数": ["duration: 待つ秒数"],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 停止"]
    # }
    def _interruptible_sleep(self, duration: float) -> None:
        deadline = self._now() + duration
        while True:
            if self.stop_checker():
                stopped = RuntimeError("emergency stop interrupted Windows input")
                try:
                    self.release_all()
                except Exception as error:
                    raise stopped from error
                raise stopped
            remaining = deadline - self._now()
            if remaining <= 0:
                return
            (self._sleep or time.sleep)(min(remaining, 0.02))
