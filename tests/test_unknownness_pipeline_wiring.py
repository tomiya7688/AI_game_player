import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player.action_safety import ActionSafetyEvaluator, SafetyStatus
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.recovery_controller import RecoveryController
from ai_game_player.recovery_models import RecoveryAction
from ai_game_player.recovery_session_adapter import RecoverySessionAdapter
from ai_game_player.run_control import ExecutionCancelled
from ai_game_player.unknownness import (
    UnknownnessEvidence,
    UnknownnessMonitor,
    UnknownnessScope,
    UnknownnessType,
)
from ai_game_player.unknownness_recovery_bridge import unknownness_to_self_check_event


# {
#   "責務": "Source: テスト用に固定の観測と候補を返す観測源を表す",
#   "フィールド": []
# }
class Source:
    # {
    #   "責務": "read: 固定の観測1件と設定済みの候補1件を返す",
    #   "処理": ["menu画面の観測とwait候補を組にして返す"],
    #   "引数": [],
    #   "戻り値": ["tuple[ScreenObservation, list[ActionCandidate]]: 観測と候補一覧"]
    # }
    def read(self):
        return ScreenObservation("menu", 100, 80, ["OK"]), [
            ActionCandidate("configured", "wait", "wait")
        ]


# {
#   "責務": "high_evidence: 閾値を超える決定論的な未知の根拠を作る",
#   "処理": ["perceptual scopeで未知score 0.9の根拠を1件返す"],
#   "引数": ["_observation: 観測（使わない）"],
#   "戻り値": ["list[UnknownnessEvidence]: 根拠1件"]
# }
def high_evidence(_observation):
    return [
        UnknownnessEvidence(
            "sig-1",
            UnknownnessType.LOW_RECOGNITION_CONFIDENCE,
            UnknownnessScope.PERCEPTUAL,
            0.9,
            1.0,
            1.0,
            "fake-detector",
            "low confidence",
        )
    ]


# {
#   "責務": "BlockEvaluator: 常にBLOCKを返すAction Safety評価器の試験用差し替え",
#   "フィールド": []
# }
class BlockEvaluator(ActionSafetyEvaluator):
    # {
    #   "責務": "evaluate: 通常の評価結果の状態だけBLOCKへ置き換える",
    #   "処理": ["親のevaluateを呼び、statusをBLOCKにして返す"],
    #   "引数": ["args: 親と同じ位置引数"],
    #   "戻り値": ["ActionSafetyResult: BLOCK状態の結果"]
    # }
    def evaluate(self, *args, **kwargs):
        result = super().evaluate(*args, **kwargs)
        return dataclasses.replace(result, status=SafetyStatus.BLOCK)


# {
#   "責務": "FakeJournal: Event Journalの追記を記録する試験用の代用品",
#   "フィールド": ["events: 追記された (event_type, kwargs) の一覧", "fail: Trueなら追記時にOSErrorを送出する"]
# }
class FakeJournal:
    # {
    #   "責務": "__init__: 空の記録領域と失敗設定を作る",
    #   "処理": ["eventsを空にし、failを保持する"],
    #   "引数": ["fail: 追記失敗を起こすか。既定はFalse"],
    #   "戻り値": []
    # }
    def __init__(self, fail=False):
        self.events = []
        self.fail = fail

    # {
    #   "責務": "append: 追記を1件記録する。失敗設定が有効なら例外にする",
    #   "処理": ["failならOSErrorを送出し、そうでなければ(event_type, kwargs)を保存する"],
    #   "引数": ["event_type: イベント種別", "kwargs: イベントの付随値"],
    #   "戻り値": [],
    #   "エラー": ["OSError: fail設定が有効な場合"]
    # }
    def append(self, event_type, **kwargs):
        if self.fail:
            raise OSError("journal down")
        self.events.append((event_type, kwargs))


# {
#   "責務": "UnknownnessPipelineWiringTest: 未知の検知と回復の接続を検証するテストケース群",
#   "フィールド": []
# }
class UnknownnessPipelineWiringTest(unittest.TestCase):
    # {
    #   "責務": "build: 試験用Pipelineと依存部品を一時ディレクトリ上に作る",
    #   "処理": ["Monitor・回復Adapter・停止記録を接続したPipelineを返す"],
    #   "引数": ["directory: 一時ディレクトリ", "monitor: 未知Monitor", "provider: 根拠関数", "evaluator: Safety評価器"],
    #   "戻り値": ["tuple: Pipeline・回復Adapter・停止理由リスト・Journal"]
    # }
    def build(self, directory, monitor, provider, evaluator=None, journal_fail=False):
        stops = []
        journal = FakeJournal(journal_fail)
        adapter = RecoverySessionAdapter(RecoveryController(), journal, stops.append)
        pipeline = DecisionPipeline(
            Source(),
            Path(directory),
            safety_evaluator=evaluator,
            unknownness_monitor=monitor,
            unknownness_evidence_provider=provider,
            recovery_adapter=adapter,
            monotonic_clock=lambda: 1.0,
        )
        return pipeline, adapter, stops, journal

    def test_unknownness_is_evaluated_once_on_main_path(self):
        monitor = UnknownnessMonitor()
        with tempfile.TemporaryDirectory() as directory:
            pipeline, *_ = self.build(directory, monitor, lambda _o: [])
            with mock.patch.object(
                monitor, "evaluate", wraps=monitor.evaluate
            ) as evaluate:
                pipeline.run_and_execute()
        self.assertEqual(evaluate.call_count, 1)

    def test_instant_unknown_withholds_input(self):
        with tempfile.TemporaryDirectory() as directory:
            pipeline, adapter, _, _ = self.build(
                directory, UnknownnessMonitor(), high_evidence
            )
            with (
                mock.patch.object(pipeline.executor, "execute") as execute,
                mock.patch.object(adapter, "handle_event") as handle,
            ):
                result = pipeline.run_and_execute()
        execute.assert_not_called()
        handle.assert_not_called()
        self.assertFalse(result.executed)
        self.assertEqual(result.mode, "unknown_withheld")

    def test_persistent_unknown_starts_recovery_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            pipeline, adapter, _, journal = self.build(
                directory, UnknownnessMonitor(confirm_observations=1), high_evidence
            )
            with (
                mock.patch.object(pipeline.executor, "execute") as execute,
                mock.patch.object(
                    adapter, "handle_event", wraps=adapter.handle_event
                ) as handle,
            ):
                result = pipeline.run_and_execute()
        execute.assert_not_called()
        self.assertEqual(handle.call_count, 1)
        self.assertEqual(result.mode, "unknown_withheld")
        self.assertIs(pipeline.last_recovery_plan.action, RecoveryAction.REOBSERVE)
        self.assertIn("recovery.plan", [name for name, _ in journal.events])

    def test_request_stop_uses_existing_stop_path(self):
        with tempfile.TemporaryDirectory() as directory:
            pipeline, adapter, stops, _ = self.build(
                directory,
                UnknownnessMonitor(confirm_observations=1),
                high_evidence,
                journal_fail=True,
            )
            with mock.patch.object(pipeline.executor, "execute") as execute:
                with self.assertRaises(ExecutionCancelled):
                    pipeline.run_and_execute()
        execute.assert_not_called()
        self.assertEqual(len(stops), 1)

    def test_safety_block_skips_unknownness(self):
        monitor = UnknownnessMonitor(confirm_observations=1)
        with tempfile.TemporaryDirectory() as directory:
            pipeline, adapter, _, _ = self.build(
                directory, monitor, high_evidence, evaluator=BlockEvaluator()
            )
            with (
                mock.patch.object(monitor, "evaluate") as evaluate,
                mock.patch.object(pipeline.executor, "execute") as execute,
            ):
                with self.assertRaises(RuntimeError):
                    pipeline.run_and_execute()
        evaluate.assert_not_called()
        execute.assert_not_called()

    def test_empty_evidence_does_not_stop_decision(self):
        with tempfile.TemporaryDirectory() as directory:
            pipeline, *_ = self.build(directory, UnknownnessMonitor(), lambda _o: [])
            result = pipeline.run_and_execute()
        self.assertEqual(result.mode, "dry_run")
        self.assertEqual(result.action_id, "configured")

    def test_bridge_converts_only_persistent_unknown(self):
        monitor = UnknownnessMonitor(confirm_observations=2)
        first = monitor.evaluate("o1", high_evidence(None))
        self.assertIsNone(unknownness_to_self_check_event(first, 1, "menu"))
        second = monitor.evaluate("o2", high_evidence(None))
        event = unknownness_to_self_check_event(second, 2, "menu")
        self.assertIsNotNone(event)
        self.assertEqual(event.step_count, 2)


if __name__ == "__main__":
    unittest.main()
