"""F12・Escape・対象喪失の停止が、GameSessionController経路で効くことを確かめる。"""

import threading
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_game_player import app as app_module
from ai_game_player.app import Application
from ai_game_player.config import AppConfig
from ai_game_player.game_session import (
    GameSessionController,
    LoopObservation,
    SessionStatus,
)
from ai_game_player.models import ScreenObservation
from ai_game_player.ui.shell import ShellState


# {
#   "責務": "FakeScheduler: loopの予約と取消を記録する",
#   "フィールド": "pending: 予約tokenごとのcallback"
# }
class FakeScheduler:
    # {
    #   "責務": "__init__: 空の予約表を作る",
    #   "処理": "予約表と連番を初期化する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self):
        self.pending = {}
        self._next = 0

    # {
    #   "責務": "schedule: callbackを予約する",
    #   "処理": "連番tokenへcallbackを登録する",
    #   "引数": "delay_ms: 待ち時間, callback: 実行する処理",
    #   "戻り値": "int: 予約token"
    # }
    def schedule(self, delay_ms, callback):
        self._next += 1
        self.pending[self._next] = callback
        return self._next

    # {
    #   "責務": "cancel: 予約を取り消す",
    #   "処理": "tokenを予約表から除く",
    #   "引数": "token: 予約token",
    #   "戻り値": []
    # }
    def cancel(self, token):
        self.pending.pop(token, None)

    # {
    #   "責務": "run_pending: 予約済みのcallbackを実行する",
    #   "処理": "現在の予約を取り出して順に呼ぶ",
    #   "引数": [],
    #   "戻り値": []
    # }
    def run_pending(self):
        pending, self.pending = self.pending, {}
        for callback in pending.values():
            callback()


# {
#   "責務": "FakeVariable: Tkのvariableの代わりに値だけを保持する",
#   "フィールド": "value: 保持している値"
# }
class FakeVariable:
    # {
    #   "責務": "__init__: 初期値を保持する",
    #   "処理": "valueを保存する",
    #   "引数": "value: 初期値",
    #   "戻り値": []
    # }
    def __init__(self, value=None):
        self.value = value

    # {
    #   "責務": "get: 保持している値を返す",
    #   "処理": "valueをそのまま返す",
    #   "引数": [],
    #   "戻り値": "Any: 保持している値"
    # }
    def get(self):
        return self.value

    # {
    #   "責務": "set: 値を書き換える",
    #   "処理": "valueへ新しい値を保存する",
    #   "引数": "value: 新しい値",
    #   "戻り値": []
    # }
    def set(self, value):
        self.value = value

    # {
    #   "責務": "trace_add: 変数監視の登録を受け付ける（表示なし環境では何もしない）",
    #   "処理": "空の登録名を返す",
    #   "引数": "*_args: Tkと同じ引数（未使用）",
    #   "戻り値": "str: 空の登録名"
    # }
    def trace_add(self, *_args):
        return ""


# {
#   "責務": "_make_looping_application: 実Controllerで連続実行中のApplicationを組み立てる",
#   "処理": "UIを作らずにControllerとApplicationの停止・step処理を接続し、実入力modeで連続実行を始める",
#   "引数": [],
#   "戻り値": "tuple: ApplicationとFakeScheduler"
# }
def _make_looping_application():
    app = Application.__new__(Application)
    scheduler = FakeScheduler()
    app.session_controller = GameSessionController(
        runtime_factory=Mock,
        step_handler=app._perform_session_step,
        scheduler=scheduler,
        loop_observer=lambda: LoopObservation(ScreenObservation("title", 640, 480)),
    )
    app.controller = app.session_controller.run_control
    app._session_dry_run = False
    app._execution_in_progress = False
    app.runtime_log = Mock()
    app._set_status = lambda _message: None
    app._start_pipeline_worker = Mock(return_value=True)
    app.session_controller.start_loop("execute", 1)
    return app, scheduler


# {
#   "責務": "ApplicationStopPathTests: F12・Escape・対象喪失の停止がController経路で効くことを検証する",
#   "フィールド": []
# }
class ApplicationStopPathTests(unittest.TestCase):
    def test_f12_stops_the_controller_loop_and_cancels_the_timer(self):
        app, scheduler = _make_looping_application()
        app.root = SimpleNamespace(after=lambda *_args: None)
        app._automated_cursor_position_lock = threading.Lock()
        app._cursor_position = lambda: None
        user32 = SimpleNamespace(GetAsyncKeyState=lambda _key: 1)

        with (
            patch.object(app_module, "os", SimpleNamespace(name="nt")),
            patch.object(
                app_module,
                "ctypes",
                SimpleNamespace(windll=SimpleNamespace(user32=user32)),
            ),
        ):
            app._poll_global_stop()

        self.assertIs(app.session_controller.status, SessionStatus.STOPPED)
        self.assertEqual(app.session_controller.snapshot.stop_reason, "F12")
        self.assertEqual(scheduler.pending, {})

    def test_target_loss_ends_the_loop_before_another_input(self):
        app, scheduler = _make_looping_application()
        app.live_execution = SimpleNamespace(get=lambda: True)
        app.input_mode = SimpleNamespace(get=lambda: "window_message")
        app.selected_window_display_name_var = SimpleNamespace(get=lambda: "Game")
        app.window_handles = {}
        app.window_process_ids = {}

        scheduler.run_pending()

        self.assertIs(app.session_controller.status, SessionStatus.COMPLETED)
        self.assertEqual(
            app.session_controller.snapshot.stop_reason,
            "live execution permission revoked",
        )
        app._start_pipeline_worker.assert_not_called()
        self.assertEqual(scheduler.pending, {})

    def test_escape_binding_requests_stop_from_the_controller(self):
        # Tkの表示を作らず、Mockのrootと偽のvariableでApplicationの初期化を行い、Escape bindを取り出す。
        root = Mock(name="root")

        with (
            patch("ai_game_player.app.ConfigStore.load", return_value=AppConfig()),
            patch("ai_game_player.app.ShellStateStore.load", return_value=ShellState()),
            patch("ai_game_player.app.RuntimeLog"),
            patch("ai_game_player.app.ApplicationShell"),
            patch("ai_game_player.app.apply_misk_theme"),
            patch("ai_game_player.app.ttk"),
            patch("ai_game_player.app.ToolTip"),
            patch("ai_game_player.app.StopHelpHint"),
            patch.multiple(tk, StringVar=FakeVariable, BooleanVar=FakeVariable),
            patch.object(Application, "refresh_windows"),
            patch.object(Application, "_poll_global_stop"),
            patch.object(Application, "_poll_background_results"),
        ):
            application = Application(root, observation_service=SimpleNamespace())

        escape = next(
            call.args[1]
            for call in root.bind.call_args_list
            if call.args[0] == "<Escape>"
        )
        application.session_controller = Mock()

        escape(None)

        application.session_controller.stop.assert_called_once_with("ユーザー停止")


if __name__ == "__main__":
    unittest.main()
