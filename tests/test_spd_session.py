"""SPDの観測Sourceと実行器を標準Sessionへつなぐ試験。画面・入力・ゲームはすべて代役。"""

import json
from pathlib import Path
import struct
import tempfile
import unittest

from ai_game_player.models import ActionCandidate
from ai_game_player.observation_freshness import ObservationFreshness
from ai_game_player.run_control import RunController
from ai_game_player.runtime.session_composition import (
    RuntimeComposition,
    SessionRuntimeConfiguration,
)
from ai_game_player.safety_guard import EmergencyStop
from ai_game_player.spd_adapter import PNG_END, SpdScreenInputAdapter
from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_hud_models import SpdRecognition
from ai_game_player.spd_session import (
    SpdFocusCheck,
    SpdLiveExecutor,
    SpdObservationSource,
    spd_pipeline_factory,
)
from ai_game_player.spd_ui_layout import SpdUiLayout

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 1280, 720) + PNG_END
LAYOUT = SpdUiLayout(
    1280,
    720,
    {},
    {"wait_turn": "space", "search": "s"},
    frozenset({"wait_turn"}),
)
HUD_VALUES = {"depth": 1, "hp": 20, "ht": 20}


# {
#   "責務": "FakeDriver: 固定の画面を返し、押されたキーを記録する",
#   "フィールド": {"keys": "押されたキー", "failure": "取得で送出する失敗"}
# }
class FakeDriver:
    def __init__(self):
        self.keys = []
        self.failure = None

    # {
    #   "責務": "固定の画面を返す",
    #   "処理": [
    #     "失敗の指定があれば送出し、なければPNGを返す"
    #   ],
    #   "引数": [],
    #   "戻り値": {
    #     "png": "bytes"
    #   }
    # }
    def capture_png(self):
        if self.failure is not None:
            raise self.failure
        return PNG

    # {
    #   "責務": "クリックが使われないことを確かめる",
    #   "処理": [
    #     "呼ばれたら失敗にする"
    #   ],
    #   "引数": {
    #     "x": "横座標",
    #     "y": "縦座標"
    #   },
    #   "戻り値": []
    # }
    def click(self, x, y):
        raise AssertionError("click must not be used")

    # {
    #   "責務": "押されたキーを記録する",
    #   "処理": [
    #     "一覧へ追加する"
    #   ],
    #   "引数": {
    #     "key": "キー名"
    #   },
    #   "戻り値": []
    # }
    def press_key(self, key):
        self.keys.append(key)


# {
#   "責務": "FakeHud: 指定した値を認識結果として返す",
#   "フィールド": {"values": "返す値"}
# }
class FakeHud:
    def __init__(self, values):
        self.values = values

    # {
    #   "責務": "指定した値を認識結果にする",
    #   "処理": [
    #     "値の写しを返す"
    #   ],
    #   "引数": {
    #     "frame": "画面"
    #   },
    #   "戻り値": {
    #     "recognition": "SpdRecognition"
    #   }
    # }
    def recognize_frame(self, frame):
        return SpdRecognition(dict(self.values), {}, frame.captured_at)


# {
#   "責務": "SpdSessionTest: SPD接続の受入条件を代役で確かめる",
#   "フィールド": {
#     "driver": "画面と入力の代役",
#     "source": "観測Source",
#     "executors": "作られた実行器"
#   }
# }
class SpdSessionTest(unittest.TestCase):
    # {
    #   "責務": "試験ごとの代役と一時領域を用意する",
    #   "処理": [
    #     "代役を作り、一時ディレクトリの片付けを登録する"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        self.driver = FakeDriver()
        self.adapter = SpdScreenInputAdapter(
            self.driver, LAYOUT, sleeper=lambda _seconds: None
        )
        self.hud = FakeHud(HUD_VALUES)
        self.source = SpdObservationSource(
            self.adapter, LAYOUT, self.hud, ["wait_turn"]
        )
        self.target_ok = True
        self.on_target_check = lambda: None
        self.controller = RunController()
        self.emergency = EmergencyStop()
        self.executors = []
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    # {
    #   "責務": "対象確認の代役",
    #   "処理": ["試験が指定した割り込みを実行し、指定した結果を返す"],
    #   "引数": [],
    #   "戻り値": {"matched": "bool"}
    # }
    def _target_check(self):
        self.on_target_check()
        return self.target_ok

    # {
    #   "責務": "Pipelineごとの実行器を作る",
    #   "処理": [
    #     "作った実行器を記録して返す"
    #   ],
    #   "引数": [],
    #   "戻り値": {
    #     "executor": "SpdLiveExecutor"
    #   }
    # }
    def _make_executor(self):
        executor = SpdLiveExecutor(
            self.adapter, LAYOUT, ["wait_turn"], self._target_check
        )
        self.executors.append(executor)
        return executor

    # {
    #   "責務": "標準のSession構成でSPD接続のruntimeを作る",
    #   "処理": ["緊急停止を代役にした工場をRuntimeCompositionへ渡す", "終了時にcloseを登録する"],
    #   "引数": {"dry_run": "実入力を無効にするか"},
    #   "戻り値": {"runtime": "ManagedSessionRuntime"}
    # }
    def _session(self, dry_run):
        factory = spd_pipeline_factory(self._make_executor)

        def isolated(*args, **kwargs):
            return factory(*args, emergency_stop=self.emergency, **kwargs)

        isolated.__signature__ = factory.__signature__
        runtime = RuntimeComposition(pipeline_factory=isolated).create_session_runtime(
            SessionRuntimeConfiguration(
                "ローカル規則", "", "", self.directory, dry_run, None, "mouse", None
            ),
            source=self.source,
            controller=self.controller,
        )
        self.addCleanup(runtime.close)
        return runtime

    def test_observation_carries_hud_and_fresh_capture_reference(self):
        first, candidates = self.source.read()
        second, _ = self.source.read_fresh()
        self.assertEqual(first.features["spd_hud"]["values"], HUD_VALUES)
        json.dumps(first.to_dict())
        self.assertTrue(
            ObservationFreshness.from_observation(second).is_newer_than(
                ObservationFreshness.from_observation(first)
            )
        )
        self.assertEqual(
            [(c.action_id, c.kind, c.label) for c in candidates],
            [("spd:key:wait_turn", "key", "space")],
        )

    def test_unreadable_hud_yields_no_candidates(self):
        self.hud.values = {"depth": 1}
        self.assertEqual(self.source.read()[1], [])

    def test_capture_failure_is_not_replaced_by_a_guess(self):
        self.driver.failure = SpdAdapterFailure(
            SpdAdapterFailureKind.CAPTURE_FAILED, "boom"
        )
        with self.assertRaises(SpdAdapterFailure):
            self.source.read()

    def test_unconfirmed_unknown_and_empty_keys_are_rejected(self):
        for names, error in (
            (["search"], SpdAdapterFailure),
            (["missing"], SpdAdapterFailure),
            ([], ValueError),
        ):
            with self.subTest(names=names), self.assertRaises(error):
                SpdObservationSource(self.adapter, LAYOUT, self.hud, names)

    def test_standard_session_sends_the_allowed_key_once(self):
        runtime = self._session(dry_run=False)
        result = runtime.pipeline.run_and_execute()
        self.assertTrue(result.executed)
        self.assertIsNotNone(runtime.pipeline.event_journal)
        self.assertEqual(result.action_id, "spd:key:wait_turn")
        self.assertEqual(self.driver.keys, ["space"])
        self.assertTrue(self.executors[0].input_dispatch_started)

    def test_dry_run_session_sends_nothing(self):
        result = self._session(dry_run=True).pipeline.run_and_execute()
        self.assertEqual(result.mode, "dry_run")
        self.assertEqual(self.driver.keys, [])

    def test_wrong_target_window_sends_nothing(self):
        self.target_ok = False
        runtime = self._session(dry_run=False)
        with self.assertRaisesRegex(RuntimeError, "input target"):
            runtime.pipeline.run_and_execute()
        self.assertEqual(self.driver.keys, [])
        self.assertFalse(self.executors[0].input_dispatch_started)

    def test_failing_target_check_sends_nothing(self):
        # xdotoolの失敗のように、対象確認が例外を出す場合。
        def fail():
            raise SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "boom")

        self.on_target_check = fail
        runtime = self._session(dry_run=False)
        with self.assertRaises(SpdAdapterFailure):
            runtime.pipeline.run_and_execute()
        self.assertEqual(self.driver.keys, [])
        self.assertIs(self.executors[0].input_dispatch_started, False)

    def test_stop_during_target_check_sends_nothing(self):
        for name, stop in (
            ("controller", lambda: self.controller.stop("test")),
            ("emergency", lambda: self.emergency.trigger("test")),
        ):
            with self.subTest(name):
                self.controller.start()
                self.emergency.rearm()
                reached = []
                self.on_target_check = lambda: (reached.append(True), stop())
                runtime = self._session(dry_run=False)
                with self.assertRaises(RuntimeError):
                    runtime.pipeline.run_and_execute()
                self.assertEqual(reached, [True])
                self.assertEqual(self.driver.keys, [])

    def test_unreadable_hud_session_sends_nothing(self):
        self.hud.values = {}
        runtime = self._session(dry_run=False)
        with self.assertRaises((RuntimeError, ValueError)):
            runtime.pipeline.run_and_execute()
        self.assertEqual(self.driver.keys, [])

    def test_executor_refuses_unbound_and_altered_candidates(self):
        executor = self._make_executor()
        allowed = ActionCandidate("spd:key:wait_turn", "key", "space")
        with self.assertRaisesRegex(RuntimeError, "not bound"):
            executor.execute(allowed)
        executor.bind(lambda: False, lambda: None)
        for candidate in (
            ActionCandidate("spd:key:search", "key", "s"),
            ActionCandidate("spd:key:wait_turn", "key", "s"),
            ActionCandidate("spd:key:wait_turn", "wait", "space"),
            ActionCandidate("spd:key:wait_turn", "key", "space", hold_seconds=0.5),
        ):
            with (
                self.subTest(candidate=candidate),
                self.assertRaisesRegex(RuntimeError, "not allowed"),
            ):
                executor.execute(candidate)
        self.assertEqual(self.driver.keys, [])

    def test_focus_check_requires_the_exact_title(self):
        calls = []

        def runner(command, env, timeout_s):
            calls.append((tuple(command), env["DISPLAY"]))
            return b"Shattered Pixel Dungeon\n"

        self.assertTrue(SpdFocusCheck(":90", "Shattered Pixel Dungeon", runner)())
        self.assertFalse(SpdFocusCheck(":90", "Shattered", runner)())
        self.assertEqual(
            calls[0], (("xdotool", "getwindowfocus", "getwindowname"), ":90")
        )
        with self.assertRaises(ValueError):
            SpdFocusCheck(":90", " ", runner)


if __name__ == "__main__":
    unittest.main()
