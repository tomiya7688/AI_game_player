"""Issue #390の連続カーソル移動と安全なクリックを、fakeのWin32と時計で検証する。"""

import ctypes
import json
import math
import threading
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player import windows_input
from ai_game_player.app import Application
from ai_game_player.cursor_trajectory import ease, trajectory_points
from ai_game_player.input_motion_profile import (
    Easing,
    InputStep,
    PathStyle,
    StepKind,
)
from ai_game_player.models import ActionCandidate
from ai_game_player.windows_input import WindowsInputExecutor
from test_windows_input import FakeUser32


# {
#   "責務": ["TargetUser32: 対象のPID・矩形と、N回目の移動で起こす出来事を持つfake"],
#   "フィールド": ["pid: 所有PID, origin: ウィンドウ左上, on_move: 移動のたびに呼ぶ関数, moves: 送信(時刻, 座標)"]
# }
class TargetUser32(FakeUser32):
    # {
    #   "責務": ["__init__: 時計を受け取りfakeを初期化する"],
    #   "処理": ["対象PIDを456、左上を(100, 200)にする"],
    #   "引数": ["clock: [現在秒]のlist"],
    #   "戻り値": []
    # }
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.pid = 456
        self.origin = (100, 200)
        self.on_move = lambda _count: None
        self.moves = []

    # {
    #   "責務": ["GetWindowThreadProcessId: 現在のfake PIDを返す"],
    #   "処理": ["出力領域へpidを書く"],
    #   "引数": ["_handle: HWND, process_id_pointer: 出力先"],
    #   "戻り値": ["int: 成功値"]
    # }
    def GetWindowThreadProcessId(self, _handle, process_id_pointer):
        ctypes.cast(
            process_id_pointer, ctypes.POINTER(ctypes.c_ulong)
        ).contents.value = self.pid
        return 1

    # {
    #   "責務": ["GetWindowRect: 現在のfake矩形を返す"],
    #   "処理": ["originから800x600の矩形を書く"],
    #   "引数": ["_handle: HWND, rect_pointer: 出力先"],
    #   "戻り値": ["int: 成功値"]
    # }
    def GetWindowRect(self, _handle, rect_pointer):
        rect = ctypes.cast(rect_pointer, ctypes.POINTER(ctypes.c_long * 4)).contents
        x, y = self.origin
        rect[:] = (x, y, x + 800, y + 600)
        return 1

    # {
    #   "責務": ["SetCursorPos: 移動を時刻つきで記録し、出来事を起こす"],
    #   "処理": ["記録後にon_moveを呼ぶ"],
    #   "引数": ["x: 画面x, y: 画面y"],
    #   "戻り値": ["int: APIの結果"]
    # }
    def SetCursorPos(self, x, y):
        result = super().SetCursorPos(x, y)
        self.moves.append((self.clock[0], (x, y)))
        self.on_move(len(self.moves))
        return result


# {
#   "責務": ["CursorTrajectoryTest: 経路と実行器の安全条件を検証する"],
#   "フィールド": ["clock: fakeの現在秒, user32: fake API, stopped: 停止要求"]
# }
class CursorTrajectoryTest(unittest.TestCase):
    # {
    #   "責務": ["setUp: fakeの時計とAPIを用意する"],
    #   "処理": ["停止要求を解除した状態にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        self.clock = [0.0]
        self.user32 = TargetUser32(self.clock)
        self.stopped = False
        self.notifications = []

    # {
    #   "責務": ["run_click: fakeの下でクリックを実行する"],
    #   "処理": ["時計と待ちを注入した実行器でexecuteする"],
    #   "引数": ["kind: click種類, x: ウィンドウ内x, sleep: 待ちで追加する処理, admission: 送信直前の検査"],
    #   "戻り値": ["WindowsInputExecutor: 実行後の実行器"]
    # }
    def run_click(self, kind="click", x=400, sleep=None, admission=None):
        def advance(seconds):
            self.clock[0] += seconds
            if sleep is not None:
                sleep()

        self.executor = WindowsInputExecutor(
            123,
            "mouse",
            456,
            stop_checker=lambda: self.stopped,
            input_admission=admission,
            automated_cursor_position_callback=lambda *args: self.notifications.append(
                args
            ),
            clock=lambda: self.clock[0],
            sleep=advance,
        )
        with self.fake_windows():
            self.executor.execute(ActionCandidate("a", kind, "Play", x, 300))
        return self.executor

    # {
    #   "責務": ["fake_windows: Windows環境をfakeへ差し替える"],
    #   "処理": ["os.nameとwindllをpatchする"],
    #   "引数": [],
    #   "戻り値": ["context manager"]
    # }
    @contextmanager
    def fake_windows(self):
        with (
            patch.object(windows_input.os, "name", "nt"),
            patch.object(
                ctypes, "windll", SimpleNamespace(user32=self.user32), create=True
            ),
        ):
            yield

    # {
    #   "責務": ["assert_no_click: 中断後に押下がないことを確認する"],
    #   "処理": ["mouseイベントと保持状態が空であることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def assert_no_click(self):
        self.assertEqual(self.user32.mouse_events, [])
        self.assertFalse(self.executor.has_held_inputs)

    def test_click_moves_continuously_and_duration_follows_distance(self):
        self.run_click(x=400)
        long_duration = self.user32.moves[-1][0]
        self.assertGreater(len(self.user32.moves), 10)
        self.assertEqual(self.user32.moves[-1][1], (500, 500))
        self.assertEqual(self.user32.mouse_events, [(2, 0, 0), (4, 0, 0)])
        self.assertEqual(self.notifications[-1], ((500, 500), False))

        self.setUp()
        self.user32.cursor = (480, 500)
        self.run_click(x=400)
        self.assertLess(self.user32.moves[-1][0], long_duration)

    def test_path_styles_are_bounded_and_end_at_target(self):
        def points(style, deviation, distance=300, bounds=None):
            step = InputStep(
                StepKind.MOVE_CURSOR,
                0.0,
                0.5,
                from_xy=(0, 100),
                to_xy=(distance, 100),
                easing=Easing.LINEAR,
                path_style=style,
                cadence_seconds=0.01,
                lateral_deviation_px=deviation,
            )
            return [point for _, point in trajectory_points(step, bounds)]

        direct = points(PathStyle.DIRECT, 0.0)
        gentle = points(PathStyle.GENTLE_CURVE, 20.0)
        meander = points(PathStyle.MEANDER, 20.0)
        self.assertEqual({y for _, y in direct}, {100})
        self.assertEqual({y >= 100 for _, y in gentle}, {True})
        self.assertGreater(max(y for _, y in meander), 105)
        self.assertLess(min(y for _, y in meander), 95)
        for path in (direct, gentle, meander):
            self.assertEqual(path[-1], (300, 100))
            self.assertTrue(all(abs(y - 100) <= 20 for _, y in path))
        short = points(PathStyle.MEANDER, 40.0, distance=10)
        self.assertTrue(all(abs(y - 100) <= 2 for _, y in short))
        clamped = points(PathStyle.GENTLE_CURVE, 40.0, bounds=(0, 90, 301, 101))
        self.assertTrue(all(90 <= y <= 100 for _, y in clamped))

    def test_easing_is_monotonic_from_zero_to_one(self):
        for easing in Easing:
            values = [ease(easing, i / 50) for i in range(51)]
            self.assertEqual((values[0], values[-1]), (0, 1))
            self.assertEqual(values, sorted(values))
        self.assertTrue(math.isclose(ease(Easing.EASE_IN_OUT, 0.5), 0.5))

    def test_stop_during_move_aborts_without_click(self):
        def stop(count):
            self.stopped = count == 3

        self.user32.on_move = stop
        with self.assertRaisesRegex(RuntimeError, "emergency stop"):
            self.run_click()
        self.assertEqual(len(self.user32.moves), 3)
        self.assert_no_click()
        self.assertEqual(self.notifications[-1], (self.user32.moves[-1][1], False))

    def test_admission_rejection_during_move_aborts_without_click(self):
        def admission():
            if len(self.user32.moves) == 2:
                raise RuntimeError("plan expired")

        with self.assertRaisesRegex(RuntimeError, "plan expired"):
            self.run_click(admission=admission)
        self.assertEqual(len(self.user32.moves), 2)
        self.assert_no_click()
        self.assertEqual(self.notifications[-1], (self.user32.moves[-1][1], False))

    def test_changes_during_move_abort_without_click(self):
        cases = {
            "different process": lambda: setattr(self.user32, "pid", 999),
            "移動した": lambda: setattr(self.user32, "origin", (101, 200)),
            "前面ウィンドウ": lambda: setattr(self.user32, "foreground", 7),
            "手動のマウス操作": lambda: setattr(self.user32, "cursor", (5, 5)),
        }
        for message, change in cases.items():
            for at in (3, "last"):
                with self.subTest(message=message, at=at):
                    self.setUp()
                    self.run_click()
                    total = len(self.user32.moves)
                    self.setUp()
                    number = total if at == "last" else at
                    self.user32.on_move = lambda count: (
                        change() if count == number else None
                    )
                    with self.assertRaisesRegex(RuntimeError, message):
                        self.run_click()
                    self.assertEqual(len(self.user32.moves), number)
                    self.assert_no_click()

    # {
    #   "責務": ["test_manual_move_keeps_diagnostics: 移動中と押下直前の検出が座標の診断を残すことを検証する"],
    #   "処理": ["3点目と最後の点の直後にカーソルを別の位置へ動かし、例外の診断を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_manual_move_keeps_diagnostics(self):
        self.run_click()
        total = len(self.user32.moves)
        for number, stage in ((3, "move"), (total, "pre_click")):
            with self.subTest(stage=stage):
                self.setUp()

                def move_away(count):
                    if count == number:
                        self.user32.cursor = (5, 5)

                self.user32.on_move = move_away
                with self.assertRaisesRegex(RuntimeError, "手動のマウス操作") as caught:
                    self.run_click()
                found = caught.exception.input_diagnostics
                sent = self.user32.moves[-1][1]
                self.assertEqual(found["stage"], stage)
                self.assertEqual(found["coordinates"], "window")
                self.assertEqual(found["sent_count"], number)
                self.assertEqual(found["planned_count"], total)
                self.assertEqual(found["expected"], [sent[0] - 100, sent[1] - 200])
                self.assertEqual(found["actual"], [-95, -195])
                self.assertEqual(found["delta"], [5 - sent[0], 5 - sent[1]])
                self.assertEqual(found["reread"], [-95, -195])
                self.assertEqual(found["readback_after_send"], [-95, -195])
                self.assertIsNotNone(found["ms_since_send"])
                self.assertIsNone(found["last_input_age_ms"])
                self.assertIsNone(found["ms_since_own_button"])
                json.dumps(found)
                self.assert_no_click()

    def test_covered_target_is_not_clicked(self):
        self.user32.hit_window = 999
        with self.assertRaisesRegex(RuntimeError, "対象以外のウィンドウ"):
            self.run_click()
        self.assert_no_click()

    def test_partial_cursor_failure_is_not_success(self):
        def fail(count):
            if count == 1:
                self.user32.cursor_position_result = 0

        self.user32.on_move = fail
        with self.assertRaisesRegex(RuntimeError, "SetCursorPos"):
            self.run_click()
        self.assertEqual(len(self.user32.moves), 2)
        self.assert_no_click()

    def test_stop_while_button_is_held_releases_it(self):
        def stop_after_down():
            self.stopped = bool(self.user32.mouse_events)

        with self.assertRaisesRegex(RuntimeError, "emergency stop"):
            self.run_click("double_click", sleep=stop_after_down)
        self.assertEqual(self.user32.mouse_events, [(2, 0, 0), (4, 0, 0)])
        self.assertFalse(self.executor.has_held_inputs)

    def test_second_click_is_revalidated(self):
        def move_after_first_up():
            if len(self.user32.mouse_events) == 2:
                self.user32.cursor = (5, 5)

        with self.assertRaisesRegex(RuntimeError, "手動のマウス操作") as caught:
            self.run_click("double_click", sleep=move_after_first_up)
        self.assertGreater(caught.exception.input_diagnostics["ms_since_own_button"], 0)
        self.assertEqual(self.user32.mouse_events, [(2, 0, 0), (4, 0, 0)])

    def test_stop_monitor_distinguishes_trajectory_from_manual_move(self):
        application = Application.__new__(Application)
        application._automated_cursor_position_lock = threading.Lock()
        application._automated_cursor_position = None
        application._automated_cursor_move_in_progress = False
        application._last_cursor_position = (0, 0)
        application.root = SimpleNamespace(after=lambda *_args: None)
        application.runtime_log = SimpleNamespace(write=lambda *_args: None)
        application._is_looping = lambda: True
        stopped = []
        application.stop = stopped.append
        cursor = [(0, 0)]
        application._cursor_position = lambda: cursor[0]

        def poll(position):
            cursor[0] = position
            with patch("ai_game_player.app.os.name", "posix"):
                application._poll_global_stop()

        application._record_automated_cursor_position((10, 10), True)
        application._record_automated_cursor_position((20, 20), True)
        poll((10, 10))  # 読取りが経路の途中でも自動移動とみなす
        poll((20, 20))
        self.assertEqual(stopped, [])
        poll((300, 300))  # 移動中の経路外は手動操作
        self.assertEqual(stopped, ["手動マウス移動"])

        stopped.clear()
        application._record_automated_cursor_position((20, 20), False)
        poll((20, 20))
        self.assertEqual(stopped, [])
        poll((10, 10))  # 完了後は過去の経路上でも手動操作
        self.assertEqual(stopped, ["手動マウス移動"])

    def test_new_move_discards_past_trajectory_points(self):
        application = Application.__new__(Application)
        application._automated_cursor_position_lock = threading.Lock()
        application._automated_cursor_position = None
        application._automated_cursor_move_in_progress = False
        # 監視が読まないまま1回目が終わり、次の移動が始まる。
        application._record_automated_cursor_position((10, 10), True)
        application._record_automated_cursor_position((20, 20), True)
        application._record_automated_cursor_position((20, 20), False)
        application._record_automated_cursor_position((50, 50), True)
        self.assertEqual(application._automated_cursor_path, {(20, 20), (50, 50)})


if __name__ == "__main__":
    unittest.main()
