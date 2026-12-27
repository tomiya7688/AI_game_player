from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.action_safety import SafetyStatus
from ai_game_player.event_journal import EventJournal
from ai_game_player.game_session import (
    GameSessionController,
    LoopObservation,
    SessionStep,
)
from ai_game_player.models import ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.recovery_controller import RecoveryController
from ai_game_player.recovery_models import RecoveryAction
from ai_game_player.recovery_session_adapter import RecoverySessionAdapter
from ai_game_player.run_control import ExecutionCancelled
from ai_game_player.self_check_models import (
    SelfCheckCategory,
    SelfCheckConfig,
    SelfCheckEvent,
    SelfCheckSeverity,
)
from test_execution_outcome_attribution import (
    SequenceProvider,
    Source,
    game_over_observation,
    observation,
)


# {
#   "責務": "CountingBackend: OS入力の代わりに送信回数を数える",
#   "フィールド": {"sent": "送った操作IDの一覧"}
# }
class CountingBackend:
    # {
    #   "責務": "__init__: 送信記録を空にする",
    #   "処理": ["一覧を作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self):
        self.sent = []

    # {
    #   "責務": "execute: 送信を記録して実入力成功を返す",
    #   "処理": ["操作IDを追記する"],
    #   "引数": {"candidate": "実行候補"},
    #   "戻り値": {"ExecutionResult": "live成功"}
    # }
    def execute(self, candidate):
        self.sent.append(candidate.action_id)
        return ExecutionResult(candidate.action_id, True, "live", "sent")


# {
#   "責務": "SelfCheckWiringTests: 実Pipelineを通るSelf-Check接続を確認する",
#   "フィールド": []
# }
class SelfCheckWiringTests(unittest.TestCase):
    # {
    #   "責務": "live: 実Pipelineを実入力経路のまま代役backendで作る",
    #   "処理": ["同じ操作を選び続けるProviderとJournalを接続し、追記を記録して、終了時にcloseする"],
    #   "引数": {"arguments": "DecisionPipelineへ追加する引数"},
    #   "戻り値": {"tuple": "pipeline・source・backend・Journal追記のspy"}
    # }
    def live(self, **arguments):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        journal = EventJournal(Path(directory.name) / "session.sqlite3")
        spy = mock.patch.object(journal, "append", wraps=journal.append)
        appended = spy.start()
        self.addCleanup(spy.stop)
        source = Source()
        pipeline = DecisionPipeline(
            source,
            Path(directory.name),
            SequenceProvider(["a"] * 50),
            event_journal=journal,
            **arguments,
        )
        self.addCleanup(pipeline.close)
        backend = CountingBackend()
        pipeline.executor.dry_run = False
        pipeline.executor.live_executor = backend
        return pipeline, source, backend, appended

    # {
    #   "責務": "step: 1回実入力し、GUIの連続実行と同じく操作後の観測を完了させる",
    #   "処理": ["run_and_executeの後にcomplete_execution_observationを呼ぶ"],
    #   "引数": {"pipeline": "対象", "source": "観測元"},
    #   "戻り値": []
    # }
    def step(self, pipeline, source):
        pipeline.run_and_execute()
        pipeline.complete_execution_observation(source.observation)

    # {
    #   "責務": "events: Journalへ追記された指定種類のpayloadを返す",
    #   "処理": ["spyの呼び出しから選ぶ"],
    #   "引数": {"appended": "spy", "event_type": "event種別"},
    #   "戻り値": {"list": "payload一覧"}
    # }
    def events(self, appended, event_type="self_check.event"):
        return [
            call.kwargs["payload"]
            for call in appended.call_args_list
            if call.args[0] == event_type
        ]

    def test_repeated_action_without_progress_is_detected_once_per_outcome(self):
        pipeline, source, backend, appended = self.live()
        monitor = pipeline.self_check.monitor
        with mock.patch.object(monitor, "observe", wraps=monitor.observe) as observed:
            for _ in range(4):
                # 次のrun_and_executeも同じ受領記録を完了させるが、二重には数えない
                self.step(pipeline, source)
            pipeline.complete_execution_observation(source.observation)

        self.assertEqual(backend.sent, ["a"] * 4)
        self.assertEqual(observed.call_count, 4)
        categories = [item["category"] for item in self.events(appended)]
        self.assertEqual(categories.count("stagnation"), 1)
        self.assertEqual(categories.count("repeated_cycle"), 1)

    def test_next_run_completes_a_single_step_outcome(self):
        pipeline, _source, _backend, appended = self.live()
        for _ in range(4):
            pipeline.run_and_execute()

        categories = {item["category"] for item in self.events(appended)}
        self.assertEqual(categories, {"stagnation", "repeated_cycle"})

    def test_disabled_monitor_keeps_dispatch_and_records_nothing(self):
        pipeline, source, backend, appended = self.live(self_check_enabled=False)
        for _ in range(4):
            self.step(pipeline, source)

        self.assertIsNone(pipeline.self_check)
        self.assertEqual(backend.sent, ["a"] * 4)
        self.assertEqual(self.events(appended), [])
        self.assertEqual(pipeline.last_self_check_events, ())

    def test_monitor_failure_is_contained(self):
        pipeline, source, backend, appended = self.live()
        with mock.patch.object(
            pipeline.self_check.monitor, "observe", side_effect=RuntimeError("boom")
        ):
            for _ in range(2):
                self.step(pipeline, source)

        self.assertEqual(backend.sent, ["a"] * 2)
        self.assertEqual(
            self.events(appended, "self_check.failure"),
            [{"error_type": "RuntimeError"}] * 2,
        )

    def test_monitor_recovers_on_the_step_after_a_failure(self):
        pipeline, source, backend, appended = self.live()
        monitor = pipeline.self_check.monitor
        original = monitor.observe
        calls = {"count": 0}

        # 最初の1回だけ失敗し、以降は実際の検出器へ渡す
        def fail_once(sample):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("boom")
            return original(sample)

        with mock.patch.object(monitor, "observe", side_effect=fail_once):
            for _ in range(5):
                self.step(pipeline, source)

        # 失敗した1 stepは入力を止めず、次のstepから検出が続く
        self.assertEqual(backend.sent, ["a"] * 5)
        self.assertEqual(
            self.events(appended, "self_check.failure"),
            [{"error_type": "RuntimeError"}],
        )
        categories = [item["category"] for item in self.events(appended)]
        self.assertEqual(categories.count("stagnation"), 1)
        self.assertEqual(categories.count("repeated_cycle"), 1)

    def test_failed_recovery_for_one_event_does_not_drop_later_events(self):
        recovery = mock.Mock()
        recovery.handle_event.side_effect = [RuntimeError("adapter"), mock.Mock()]
        pipeline, source, _backend, appended = self.live(recovery_adapter=recovery)
        first = SelfCheckEvent(
            SelfCheckCategory.STAGNATION,
            SelfCheckSeverity.WARNING,
            1,
            "scene",
            "reason",
            ("evidence",),
        )
        second = replace(first, category=SelfCheckCategory.REPEATED_CYCLE)
        with mock.patch.object(
            pipeline.self_check, "observe", return_value=(first, second)
        ):
            self.step(pipeline, source)

        # 1件目の回復Adapterの失敗を記録し、2件目も回復Adapterへ渡す
        self.assertEqual(recovery.handle_event.call_count, 2)
        delivered = recovery.handle_event.call_args_list[1].args[0]
        self.assertEqual(delivered.category, SelfCheckCategory.REPEATED_CYCLE)
        self.assertEqual(
            self.events(appended, "self_check.failure"),
            [{"error_type": "RuntimeError"}],
        )
        self.assertEqual(len(self.events(appended)), 2)

    def test_safety_block_is_unchanged_after_a_detection(self):
        pipeline, source, backend, _appended = self.live()
        for _ in range(3):
            self.step(pipeline, source)
        evaluate = pipeline.safety_evaluator.evaluate
        with mock.patch.object(
            pipeline.safety_evaluator,
            "evaluate",
            side_effect=lambda *args, **kwargs: replace(
                evaluate(*args, **kwargs), status=SafetyStatus.BLOCK
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "blocked action"):
                pipeline.run_and_execute()

        self.assertEqual(len(backend.sent), 3)

    def test_warning_reaches_recovery_without_extra_input(self):
        recovery = RecoverySessionAdapter(
            RecoveryController(), mock.Mock(), mock.Mock()
        )
        pipeline, source, backend, _appended = self.live(recovery_adapter=recovery)
        for _ in range(3):
            self.step(pipeline, source)

        self.assertIsNotNone(pipeline.last_recovery_plan)
        self.assertIsNot(
            pipeline.last_recovery_plan.action, RecoveryAction.REQUEST_STOP
        )
        self.assertEqual(len(backend.sent), 3)

    def test_critical_mismatch_stops_before_the_next_input(self):
        holder = {}
        recovery = RecoverySessionAdapter(
            RecoveryController(),
            mock.Mock(),
            lambda _reason: holder["pipeline"].controller.stop(),
        )
        pipeline, source, backend, appended = self.live(
            recovery_adapter=recovery,
            expected_outcome_provider=lambda _result: "success",
        )
        holder["pipeline"] = pipeline
        pipeline.run_and_execute()
        source.observation = game_over_observation()
        with self.assertRaises(ExecutionCancelled):
            pipeline.run_and_execute()

        self.assertEqual(backend.sent, ["a"])
        self.assertEqual(self.events(appended)[0]["severity"], "critical")
        self.assertEqual(
            pipeline.last_recovery_plan.action, RecoveryAction.REQUEST_STOP
        )

    def test_history_resets_on_rearm_scene_change_and_long_gap(self):
        now = [0.0]
        pipeline, source, _backend, appended = self.live(monotonic_clock=lambda: now[0])
        for _ in range(2):
            self.step(pipeline, source)
        appended.reset_mock()
        monitor = pipeline.self_check.monitor

        pipeline.controller.stop()
        pipeline.controller.start()
        self.step(pipeline, source)
        self.assertEqual(monitor._step_count, 1)

        source.observation = ScreenObservation(
            "other", 200, 120, features={"signature": "before"}
        )
        self.step(pipeline, source)
        self.step(pipeline, source)
        self.assertLessEqual(monitor._step_count, 2)

        now[0] = 1000.0
        self.step(pipeline, source)
        self.assertEqual(monitor._step_count, 1)
        self.assertNotIn(
            SelfCheckCategory.STAGNATION.value,
            [item["category"] for item in self.events(appended)],
        )

    def test_late_outcome_of_a_stopped_generation_is_ignored(self):
        pipeline, source, _backend, _appended = self.live()
        token = pipeline.controller.rearm_token
        pipeline.run_and_execute()
        pipeline.controller.stop()
        with self.assertRaises(ExecutionCancelled):
            pipeline.complete_execution_observation(
                source.observation, expected_rearm_token=token
            )
        self.assertEqual(pipeline.self_check.monitor._step_count, 0)

    def test_scene_duration_uses_time_since_scene_entry(self):
        now = [0.0]
        pipeline, source, _backend, appended = self.live(
            monotonic_clock=lambda: now[0],
            self_check_config=SelfCheckConfig(scene_duration_limit_seconds=50.0),
        )
        self.step(pipeline, source)
        now[0] = 60.0
        source.observation = observation("after", 1)
        self.step(pipeline, source)

        self.assertIn(
            "scene_duration_anomaly",
            [item["category"] for item in self.events(appended)],
        )

    def test_history_stays_bounded(self):
        pipeline, source, _backend, _appended = self.live(
            self_check_config=SelfCheckConfig(history_limit=8)
        )
        for _ in range(20):
            self.step(pipeline, source)

        self.assertEqual(len(pipeline.self_check.monitor._history), 8)
        self.assertLessEqual(len(pipeline.last_self_check_events), 5)

    def test_loop_does_not_step_when_completion_stops_the_session(self):
        steps = []
        holder = {}
        runtime = mock.Mock()
        runtime.complete_execution_observation.side_effect = lambda *_args, **_kwargs: (
            holder["session"].stop("self-check")
        )
        scheduled = []
        scheduler = mock.Mock()
        scheduler.schedule.side_effect = lambda _delay, callback: scheduled.append(
            callback
        )
        session = GameSessionController(
            runtime_factory=lambda: runtime,
            step_handler=lambda *_args, **_kwargs: (
                steps.append(1) or SessionStep(False)
            ),
            scheduler=scheduler,
            loop_observer=lambda: LoopObservation(observation("x")),
        )
        holder["session"] = session
        session.start_loop("execute")
        scheduled.pop(0)()

        self.assertEqual(steps, [])


if __name__ == "__main__":
    unittest.main()
