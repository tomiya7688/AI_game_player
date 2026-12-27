import ctypes
import os
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player import windows_input
from ai_game_player.action_executor import ActionExecutor
from ai_game_player.fail_safe_runtime import InputLedger
from ai_game_player.models import ActionCandidate
from ai_game_player.run_control import RunController
from ai_game_player.windows_input import SPECIAL_KEYS, WindowsInputExecutor


# {
#   責務: [FakeUser32: Windows APIの入力・ウィンドウ操作を記録する]
#   フィールド: [messages: ウィンドウメッセージ, mouse_events: マウス入力, key_events: キー入力]
# }
class FakeUser32:
    def __init__(self):
        self.cursor_positions = []
        self.cursor_position_result = 1
        self.mouse_events = []
        self.key_events = []
        self.messages = []
        self.failed_messages = set()
        self.failed_mouse_flags = set()
        self.failed_key_flags = set()
        self.cursor = (0, 0)
        self.foreground = 123
        self.hit_window = 123

    # {
    #   "責務": ["GetCursorPos: fakeのカーソル位置を返す"],
    #   "処理": ["保持する座標を出力領域へ書く"],
    #   "引数": ["point_pointer: 座標の出力先"],
    #   "戻り値": ["int: 成功値"]
    # }
    def GetCursorPos(self, point_pointer):
        point = ctypes.cast(point_pointer, ctypes.POINTER(ctypes.c_long * 2)).contents
        point[:] = self.cursor
        return 1

    # {
    #   "責務": ["GetForegroundWindow: fakeの前面ウィンドウを返す"],
    #   "処理": ["保持する値を返す"],
    #   "引数": [],
    #   "戻り値": ["int: HWND"]
    # }
    def GetForegroundWindow(self):
        return self.foreground

    # {
    #   "責務": ["WindowFromPoint: fakeの座標直下のウィンドウを返す"],
    #   "処理": ["保持する値を返す"],
    #   "引数": ["_point: 画面座標"],
    #   "戻り値": ["int: HWND"]
    # }
    def WindowFromPoint(self, _point):
        return self.hit_window

    # {
    #   "責務": ["GetAncestor: fakeでは指定ウィンドウを最上位として返す"],
    #   "処理": ["引数をそのまま返す"],
    #   "引数": ["handle: HWND, _flag: 取得方法"],
    #   "戻り値": ["int: HWND"]
    # }
    def GetAncestor(self, handle, _flag):
        return handle

    def GetWindowRect(self, _handle, rect_pointer):
        rect = ctypes.cast(rect_pointer, ctypes.POINTER(ctypes.c_long * 4)).contents
        rect[:] = (100, 200, 900, 800)
        return 1

    # {
    #   責務: [IsWindow: fake HWNDを有効として報告する]
    #   処理: [Win32の成功値を返す]
    #   引数: [_handle: 検証対象HWND]
    #   戻り値: [int: 成功値]
    # }
    def IsWindow(self, _handle):
        return 1

    # {
    #   責務: [GetWindowThreadProcessId: fake HWNDの所有PIDを返す]
    #   処理: [期待とは異なるPIDを出力領域に設定する]
    #   引数: [_handle: 対象HWND, process_id_pointer: PID出力先]
    #   戻り値: [int: 有効なスレッドID]
    # }
    def GetWindowThreadProcessId(self, _handle, process_id_pointer):
        ctypes.cast(
            process_id_pointer, ctypes.POINTER(ctypes.c_ulong)
        ).contents.value = 999
        return 1

    def ScreenToClient(self, _handle, point_pointer):
        point = ctypes.cast(point_pointer, ctypes.POINTER(ctypes.c_long * 2)).contents
        point[0] -= 108
        point[1] -= 230
        return 1

    def SetCursorPos(self, x, y):
        self.cursor_positions.append((x, y))
        if self.cursor_position_result:
            self.cursor = (x, y)
        return self.cursor_position_result

    def mouse_event(self, flags, _x, _y, _data, _extra):
        self.mouse_events.append((flags, _x, _y))
        if flags in self.failed_mouse_flags:
            raise RuntimeError("fake mouse event failed")

    def keybd_event(self, virtual_key, _scan_code, flags, _extra):
        self.key_events.append((virtual_key, flags))
        if flags in self.failed_key_flags:
            raise RuntimeError("fake key event failed")

    def PostMessageW(self, handle, message, wparam, lparam):
        self.messages.append((handle, message, wparam, lparam))
        return int(message not in self.failed_messages)


class MemoryLedgerStore:
    def __init__(self):
        self.data = {}

    def read(self):
        return self.data.copy()

    def write(self, value):
        self.data = value.copy()


# {
#   責務: [WindowsInputTest: Windows入力の対象検証と送信動作を検証する]
#   フィールド: [各testがfake user32とActionCandidateを使う]
# }
class WindowsInputTest(unittest.TestCase):
    def test_dispatch_flag_resets_before_target_validation(self):
        executor = WindowsInputExecutor(window_handle=123, window_process_id=456)
        executor.input_dispatch_started = True
        executor.input_dispatch_started_at_ns = 123
        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(
                executor,
                "_verify_target_identity",
                side_effect=RuntimeError("target lost"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "target lost"):
                executor.execute(ActionCandidate("key", "key", "LEFT"))
        self.assertFalse(executor.input_dispatch_started)
        self.assertIsNone(executor.input_dispatch_started_at_ns)

    def test_coordinate_conversion_failure_is_not_dispatch(self):
        user32 = FakeUser32()
        user32.ScreenToClient = lambda *args: 0
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", window_process_id=456
        )
        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
            patch.object(executor, "_verify_target_identity"),
        ):
            with self.assertRaisesRegex(RuntimeError, "ScreenToClient"):
                executor.execute(ActionCandidate("click", "click", "click", 10, 20))
        self.assertFalse(executor.input_dispatch_started)
        self.assertEqual(user32.messages, [])

    def test_ledger_failure_is_not_dispatch_and_api_error_is_dispatch_unknown(self):
        user32 = FakeUser32()
        executor = WindowsInputExecutor(window_handle=123, window_process_id=456)
        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
            patch.object(executor, "_verify_target_identity"),
        ):
            with patch.object(
                executor, "_ledger_hold_key", side_effect=RuntimeError("ledger failed")
            ):
                with self.assertRaisesRegex(RuntimeError, "ledger failed"):
                    executor.execute(ActionCandidate("key", "key", "LEFT"))
            self.assertFalse(executor.input_dispatch_started)
            with patch.object(
                user32, "keybd_event", side_effect=RuntimeError("API result unknown")
            ):
                with self.assertRaisesRegex(RuntimeError, "API result unknown"):
                    executor.execute(ActionCandidate("key", "key", "LEFT"))
            self.assertTrue(executor.input_dispatch_started)
            self.assertIsNotNone(executor.input_dispatch_started_at_ns)

    def test_successful_key_dispatch_and_wait_are_distinct(self):
        user32 = FakeUser32()
        executor = WindowsInputExecutor(window_handle=123, window_process_id=456)
        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
            patch.object(executor, "_verify_target_identity"),
        ):
            self.assertTrue(
                executor.execute(ActionCandidate("key", "key", "LEFT")).executed
            )
            self.assertTrue(executor.input_dispatch_started)
            self.assertTrue(
                executor.execute(ActionCandidate("wait", "wait", "0")).executed
            )
            self.assertFalse(executor.input_dispatch_started)
            self.assertIsNone(executor.input_dispatch_started_at_ns)

    def test_key_label_is_passed_to_vk_key_scan_as_wchar(self):
        class RecordingUser32(FakeUser32):
            def VkKeyScanW(self, character):
                self.scanned_character = character
                return ord(character)

        user32 = RecordingUser32()
        executor = WindowsInputExecutor()
        candidate = ActionCandidate("press-a", "key", "A")

        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            executor._execute_key(candidate)

        self.assertEqual(user32.scanned_character, "A")
        self.assertEqual(user32.key_events, [(ord("A"), 0), (ord("A"), 2)])

    def test_controller_stop_releases_key_during_live_hold(self):
        controller = RunController()
        key_pressed = threading.Event()

        class TargetUser32(FakeUser32):
            def GetWindowThreadProcessId(self, _handle, process_id_pointer):
                ctypes.cast(
                    process_id_pointer, ctypes.POINTER(ctypes.c_ulong)
                ).contents.value = 456
                return 1

            def VkKeyScanW(self, character):
                return ord(character)

            def keybd_event(self, virtual_key, scan_code, flags, extra_info):
                super().keybd_event(virtual_key, scan_code, flags, extra_info)
                if flags == 0:
                    key_pressed.set()

        user32 = TargetUser32()
        executor = WindowsInputExecutor(
            window_handle=123,
            window_process_id=456,
            stop_checker=lambda: not controller.is_running,
        )
        candidate = ActionCandidate("hold-a", "key", "A", hold_seconds=1.0)
        execution_errors = []

        def execute_key_hold():
            try:
                executor.execute(candidate)
            except RuntimeError as exc:
                execution_errors.append(exc)

        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            worker = threading.Thread(target=execute_key_hold)
            worker.start()
            self.assertTrue(key_pressed.wait(timeout=1))
            controller.stop("Stop button")
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(len(execution_errors), 1)
        self.assertIn(
            "emergency stop interrupted Windows input", str(execution_errors[0])
        )
        self.assertIn((0x41, 2), user32.key_events)

    def test_unsupported_input_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "unsupported Windows input mode"):
            WindowsInputExecutor(input_mode="unknown")

    def test_window_message_click_without_target_never_sends_global_mouse_input(self):
        user32 = FakeUser32()
        executor = WindowsInputExecutor(input_mode="window_message")
        candidate = ActionCandidate("click", "click", "Play", 30, 45)

        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            with self.assertRaisesRegex(RuntimeError, "requires a selected window"):
                executor.execute(candidate)

        self.assertEqual(user32.messages, [])
        self.assertEqual(user32.cursor_positions, [])
        self.assertEqual(user32.mouse_events, [])

    def test_recycled_handle_is_rejected_before_sending_input(self):
        # {
        #   責務: [test_recycled_handle_is_rejected_before_sending_input: HWND所有PID不一致で入力を拒否する]
        #   処理: [異なるPIDを返すfake user32に対するクリックを実行し拒否を検証する]
        #   引数: []
        #   戻り値: []
        # }
        user32 = FakeUser32()
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", window_process_id=456
        )
        candidate = ActionCandidate("click", "click", "Play", 30, 45)

        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
        ):
            with self.assertRaisesRegex(RuntimeError, "different process"):
                executor.execute(candidate)

        self.assertEqual(user32.messages, [])

    def test_live_executor_is_explicit_on_non_windows(self):
        if os.name != "nt":
            with self.assertRaises(RuntimeError):
                ActionExecutor(False).execute(ActionCandidate("a", "click", "A", 1, 1))

    def test_custom_live_executor_can_be_verified_without_os_input(self):
        class Fake:
            def execute(self, candidate):
                return type(
                    "Result",
                    (),
                    {
                        "action_id": candidate.action_id,
                        "executed": True,
                        "mode": "fake",
                        "detail": "ok",
                    },
                )()

        result = ActionExecutor(False, Fake()).execute(
            ActionCandidate("a", "click", "A", 1, 1)
        )
        self.assertTrue(result.executed)
        self.assertEqual(result.mode, "fake")

    def test_mouse_input_translates_window_coordinates_to_screen_without_live_input(
        self,
    ):
        user32 = FakeUser32()
        executor = WindowsInputExecutor(window_handle=123, input_mode="mouse")
        candidate = ActionCandidate("click", "click", "Play", 30, 45)

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._execute_click(candidate)

        self.assertGreater(len(user32.cursor_positions), 1)
        self.assertEqual(user32.cursor_positions[-1], (130, 245))
        self.assertEqual(user32.mouse_events, [(0x0002, 0, 0), (0x0004, 0, 0)])

    def test_mouse_input_reports_automated_cursor_position_before_moving(self):
        user32 = FakeUser32()
        notifications = []

        def record_notification(position, move_in_progress):
            notifications.append((position, move_in_progress))

        executor = WindowsInputExecutor(
            window_handle=123,
            input_mode="mouse",
            automated_cursor_position_callback=record_notification,
        )

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._execute_click(ActionCandidate("click", "click", "Play", 30, 45))

        self.assertEqual(
            notifications,
            [(point, True) for point in user32.cursor_positions]
            + [((130, 245), False)],
        )

    def test_failed_automated_cursor_move_clears_stop_monitor_notification(self):
        user32 = FakeUser32()
        user32.cursor_position_result = 0
        notifications = []

        def record_notification(position, move_in_progress):
            notifications.append((position, move_in_progress))

        executor = WindowsInputExecutor(
            window_handle=123,
            input_mode="mouse",
            automated_cursor_position_callback=record_notification,
        )

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            with self.assertRaisesRegex(
                RuntimeError, "クリックを送信しませんでした.*ウィンドウを再選択"
            ):
                executor._execute_click(
                    ActionCandidate("click", "click", "Play", 30, 45)
                )

        self.assertEqual(
            notifications, [(user32.cursor_positions[0], True), (None, False)]
        )
        self.assertEqual(user32.mouse_events, [])

    def test_execute_does_not_report_success_when_cursor_move_fails(self):
        user32 = FakeUser32()
        user32.cursor_position_result = 0
        executor = WindowsInputExecutor(window_handle=123, window_process_id=456)
        candidate = ActionCandidate("click", "click", "Play", 30, 45)

        with patch.object(windows_input.os, "name", "nt"):
            with patch.object(
                ctypes, "windll", SimpleNamespace(user32=user32), create=True
            ):
                with patch.object(executor, "_verify_target_identity"):
                    with self.assertRaisesRegex(
                        RuntimeError, "クリックを送信しませんでした"
                    ):
                        executor.execute(candidate)

        self.assertEqual(len(user32.cursor_positions), 1)
        self.assertEqual(user32.mouse_events, [])
        self.assertEqual(executor._held_mouse, set())

    def test_execute_does_not_report_success_when_window_message_fails(self):
        user32 = FakeUser32()
        user32.failed_messages = {0x0201}
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", window_process_id=456
        )
        candidate = ActionCandidate("click", "click", "Play", 30, 45)

        with patch.object(windows_input.os, "name", "nt"):
            with patch.object(
                ctypes, "windll", SimpleNamespace(user32=user32), create=True
            ):
                with patch.object(executor, "_verify_target_identity"):
                    with self.assertRaisesRegex(
                        RuntimeError, "マウス押下送信に失敗しました"
                    ):
                        executor.execute(candidate)

        self.assertEqual([message[1] for message in user32.messages], [0x0201])
        self.assertEqual(user32.mouse_events, [])
        self.assertEqual(executor._held_mouse, set())

    def test_window_message_translates_window_coordinates_to_client_lparam(self):
        user32 = FakeUser32()
        executor = WindowsInputExecutor(window_handle=123, input_mode="window_message")
        candidate = ActionCandidate("click", "click", "Play", 30, 45)

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._execute_click(candidate)

        expected_lparam = (15 << 16) | 22
        expected_messages = [
            (123, 0x0201, 0x0001, expected_lparam),
            (123, 0x0202, 0, expected_lparam),
        ]
        self.assertEqual(user32.messages, expected_messages)
        self.assertEqual(user32.cursor_positions, [])

    def test_release_all_releases_fake_held_inputs_and_clears_ledger(self):
        user32 = FakeUser32()
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=MemoryLedgerStore(),
            clock=lambda: 100.0,
        )
        executor = WindowsInputExecutor(input_ledger=ledger)

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._key_down(0x41)
            executor._mouse_down("left")

            self.assertTrue(executor.has_held_inputs)
            self.assertEqual(ledger.snapshot()["held_keys"], {"65": 101.0})
            self.assertEqual(ledger.snapshot()["held_mouse"], {"left": 101.0})

            with patch.object(windows_input.os, "name", "nt"):
                executor.release_all()

        self.assertFalse(executor.has_held_inputs)
        self.assertEqual(user32.key_events, [(0x41, 0), (0x41, 2)])
        self.assertEqual(user32.mouse_events, [(0x0002, 0, 0), (0x0004, 0, 0)])
        self.assertEqual(ledger.snapshot()["held_keys"], {})
        self.assertEqual(ledger.snapshot()["held_mouse"], {})

    # {
    #   "責務": ["SlowLedgerStore: 台帳の書込みで共有時計を進め、台帳更新に時間がかかる状況を再現する"],
    #   "フィールド": ["clock: 共有時計を保持する1要素のlist"]
    # }
    class SlowLedgerStore(MemoryLedgerStore):
        def __init__(self, clock):
            super().__init__()
            self.clock = clock

        # {
        #   "責務": ["write: 台帳の保存前に共有時計を200ms進めてから保存する"],
        #   "処理": ["clockの先頭要素へ0.2を加え、親クラスのwriteで値を保存する"],
        #   "引数": ["value: 保存する台帳の辞書"],
        #   "戻り値": []
        # }
        def write(self, value):
            self.clock[0] += 0.2
            super().write(value)

    # {
    #   "責務": ["_make_slow_mouse_executor: 台帳更新が時計を進めるexecutorを作る"],
    #   "処理": ["共有時計を100.0から始め、executorの時刻をその時計へ結びつける"],
    #   "引数": ["なし"],
    #   "戻り値": ["tuple: (executor, 共有時計のlist, fake user32)"]
    # }
    def _make_slow_mouse_executor(self):
        clock = [100.0]
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=self.SlowLedgerStore(clock),
            clock=lambda: clock[0],
        )
        executor = WindowsInputExecutor(input_ledger=ledger)
        executor._now = lambda: clock[0]
        return executor, clock, FakeUser32()

    def test_release_click_records_send_time_before_ledger_update(self):
        executor, clock, user32 = self._make_slow_mouse_executor()
        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._mouse_down("left")
            clock[0] = 105.0  # OSへ解放を送る時刻。台帳更新で200ms進む。
            with patch.object(windows_input.os, "name", "nt"):
                executor._release_click()

        self.assertEqual(user32.mouse_events[-1], (0x0004, 0, 0))
        self.assertEqual(executor._cursor_sends.button_at, 105.0)
        self.assertAlmostEqual(clock[0], 105.2)

    def test_release_all_records_send_time_before_ledger_update(self):
        executor, clock, user32 = self._make_slow_mouse_executor()
        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._mouse_down("left")
            clock[0] = 105.0
            with patch.object(windows_input.os, "name", "nt"):
                executor.release_all()

        self.assertEqual(user32.mouse_events[-1], (0x0004, 0, 0))
        self.assertEqual(executor._cursor_sends.button_at, 105.0)

    def test_release_without_held_button_keeps_previous_send_time(self):
        executor, clock, user32 = self._make_slow_mouse_executor()
        executor._cursor_sends.button_at = 42.0
        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            with patch.object(windows_input.os, "name", "nt"):
                executor._release_click()
                executor.release_all()

        self.assertEqual(user32.mouse_events, [])
        self.assertEqual(executor._cursor_sends.button_at, 42.0)

    def test_failed_mouse_release_keeps_previous_send_time(self):
        executor, clock, user32 = self._make_slow_mouse_executor()
        executor._cursor_sends.button_at = 42.0
        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._mouse_down("left")
            user32.failed_mouse_flags.add(0x0004)
            with patch.object(windows_input.os, "name", "nt"):
                with self.assertRaises(RuntimeError):
                    executor._release_click()

        self.assertEqual(executor._cursor_sends.button_at, 42.0)
        self.assertEqual(executor._held_mouse, {"left"})

    def test_failed_window_messages_leave_no_held_state_or_ledger_entry(self):
        user32 = FakeUser32()
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=MemoryLedgerStore(),
            clock=lambda: 100.0,
        )
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", input_ledger=ledger
        )

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            user32.failed_messages = {0x0100}
            with self.assertRaisesRegex(
                RuntimeError, "キー押下送信に失敗.*応答しているか"
            ):
                executor._key_down(0x41)

            self.assertEqual(ledger.snapshot()["held_keys"], {})
            self.assertEqual(executor._held_keys, set())

            user32.failed_messages = {0x0201}
            with self.assertRaisesRegex(
                RuntimeError, "マウス押下送信に失敗.*応答しているか"
            ):
                executor._post_click(0)

        self.assertEqual(ledger.snapshot()["held_mouse"], {})
        self.assertEqual(executor._held_mouse, set())
        self.assertEqual(
            user32.messages, [(123, 0x0100, 0x41, 0), (123, 0x0201, 0x0001, 0)]
        )
        self.assertEqual(user32.key_events, [])
        self.assertEqual(user32.mouse_events, [])

    def test_release_all_retries_failed_window_message_mouse_up_without_os_input(self):
        user32 = FakeUser32()
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=MemoryLedgerStore(),
            clock=lambda: 100.0,
        )
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", input_ledger=ledger
        )

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            user32.failed_messages = {0x0202}
            with self.assertRaisesRegex(
                RuntimeError, "マウス解放送信に失敗.*Sessionを停止"
            ):
                executor._post_click(0x1234)

            self.assertEqual(executor._held_mouse, {"left"})
            self.assertEqual(ledger.snapshot()["held_mouse"], {"left": 101.0})

            user32.failed_messages.clear()
            with patch.object(windows_input.os, "name", "nt"):
                executor.release_all()

        self.assertEqual(
            user32.messages,
            [
                (123, 0x0201, 0x0001, 0x1234),
                (123, 0x0202, 0, 0x1234),
                (123, 0x0202, 0, 0x1234),
            ],
        )
        self.assertEqual(user32.mouse_events, [])
        self.assertEqual(ledger.snapshot()["held_mouse"], {})

    def test_release_all_retries_failed_window_message_key_up(self):
        user32 = FakeUser32()
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=MemoryLedgerStore(),
            clock=lambda: 100.0,
        )
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", input_ledger=ledger
        )

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._key_down(0x41)
            user32.failed_messages = {0x0101}
            with patch.object(windows_input.os, "name", "nt"):
                with self.assertRaisesRegex(
                    RuntimeError, "キー解放送信に失敗.*Sessionを停止"
                ):
                    executor.release_all()

            self.assertEqual(executor._held_keys, {0x41})
            self.assertEqual(ledger.snapshot()["held_keys"], {"65": 101.0})

            user32.failed_messages.clear()
            with patch.object(windows_input.os, "name", "nt"):
                executor.release_all()

        self.assertEqual(
            user32.messages,
            [(123, 0x0100, 0x41, 0), (123, 0x0101, 0x41, 0), (123, 0x0101, 0x41, 0)],
        )
        self.assertEqual(user32.key_events, [])
        self.assertEqual(ledger.snapshot()["held_keys"], {})

    def test_release_all_keeps_global_key_ledger_after_release_api_failure(self):
        user32 = FakeUser32()
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=MemoryLedgerStore(),
            clock=lambda: 100.0,
        )
        executor = WindowsInputExecutor(input_ledger=ledger)

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._key_down(0x41)
            user32.failed_key_flags = {2}
            with patch.object(windows_input.os, "name", "nt"):
                with self.assertRaisesRegex(RuntimeError, "fake key event failed"):
                    executor.release_all()

                self.assertEqual(executor._held_keys, {0x41})
                self.assertEqual(ledger.snapshot()["held_keys"], {"65": 101.0})

                user32.failed_key_flags.clear()
                executor.release_all()

        self.assertEqual(user32.key_events, [(0x41, 0), (0x41, 2), (0x41, 2)])
        self.assertEqual(ledger.snapshot()["held_keys"], {})

    def test_release_all_keeps_global_mouse_ledger_after_release_api_failure(self):
        user32 = FakeUser32()
        ledger = InputLedger(
            Path("unused-input-ledger.json"),
            store=MemoryLedgerStore(),
            clock=lambda: 100.0,
        )
        executor = WindowsInputExecutor(input_ledger=ledger)

        with patch.object(
            ctypes, "windll", SimpleNamespace(user32=user32), create=True
        ):
            executor._mouse_down("left")
            user32.failed_mouse_flags = {0x0004}
            with patch.object(windows_input.os, "name", "nt"):
                with self.assertRaisesRegex(RuntimeError, "fake mouse event failed"):
                    executor.release_all()

                self.assertEqual(executor._held_mouse, {"left"})
                self.assertEqual(ledger.snapshot()["held_mouse"], {"left": 101.0})

                user32.failed_mouse_flags.clear()
                executor.release_all()

        self.assertEqual(
            user32.mouse_events, [(0x0002, 0, 0), (0x0004, 0, 0), (0x0004, 0, 0)]
        )
        self.assertEqual(ledger.snapshot()["held_mouse"], {})

    def test_special_key_names_are_defined(self):
        self.assertEqual(SPECIAL_KEYS["ENTER"], 0x0D)
        self.assertEqual(SPECIAL_KEYS["SPACE"], 0x20)
