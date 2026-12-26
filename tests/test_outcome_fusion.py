import tempfile
import unittest
from pathlib import Path

from ai_game_player.engine import GamePlayerEngine
from ai_game_player.execution_receipt import ExecutionReceipt
from ai_game_player.evaluation_primitives import PrimitiveEvaluator
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.outcome import OutcomeAssessment
from ai_game_player.outcome_fusion import DeterministicOutcomeFusion, OutcomeDetector
from ai_game_player.outcome_models import OutcomeEvidence
from ai_game_player.terminal_context import TerminalEvidenceContext


def observation(
    *,
    ocr: list[str] | None = None,
    state: dict[str, object] | None = None,
    perceptual_hash: str | None = None,
    signature: str | None = None,
) -> ScreenObservation:
    features: dict[str, object] = {}
    if state is not None:
        features["state"] = state
    if perceptual_hash is not None:
        features["perceptual_hash"] = perceptual_hash
    if signature is not None:
        features["signature"] = signature
    return ScreenObservation("screen", 100, 100, list(ocr or []), features)


class SemanticStub:
    def __init__(self, assessment: OutcomeAssessment) -> None:
        self.assessment = assessment
        self.calls = 0

    def assess_outcome(self, observation, previous=None):
        self.calls += 1
        return self.assessment


class OutcomeFusionTests(unittest.TestCase):
    def test_state_and_screen_evidence_remain_separate(self):
        detector = OutcomeDetector()
        before = observation(
            state={"progress": 1, "resources": 5}, perceptual_hash="0000"
        )
        after = observation(
            state={"progress": 2, "resources": 4}, perceptual_hash="0000"
        )

        event = detector.detect(before, "advance", after)

        self.assertEqual(event.status, "changed")
        by_signal = {item.signal: item for item in event.evidence}
        self.assertEqual(by_signal["state_delta"].value, "changed")
        self.assertEqual(by_signal["screen_diff"].value, "stable")
        self.assertEqual(by_signal["state_delta"].details["progress_delta"], 1.0)
        self.assertEqual(by_signal["state_delta"].details["resource_delta"], -1.0)

    def test_screen_only_animation_does_not_become_progress(self):
        detector = OutcomeDetector()
        before = observation(state={"hp": 10}, perceptual_hash="0000")
        after = observation(state={"hp": 10}, perceptual_hash="ffff")

        event = detector.detect(before, "wait", after)
        evaluation = PrimitiveEvaluator().evaluate_event(event)

        self.assertEqual(event.status, "unchanged")
        self.assertFalse(event.state_changed)
        self.assertEqual(evaluation.axes["progress"].value, 0.0)
        self.assertLessEqual(evaluation.axes["progress"].confidence, 0.5)

    # {
    #   責務: [ゲーム成功の根拠があっても、状態差分の検査が出した「変化なし」を保持することを確かめる]
    #   処理: [
    #     1: 構造化状態は安定、画面差分は変化とする根拠を作る
    #     2: 根拠を融合し、状態検査がunchangedを選ぶことを確かめる
    #     3: 終端成功を加え、最終statusはsuccess、state_changedはFalseのままか検査する
    #   ]
    #   引数: [
    #   ]
    #   戻り値: [なし。期待値をassertで確認し、期待と異なる場合はunittestがテスト失敗にする]
    # }
    def test_terminal_result_preserves_fused_stability_state(self):
        evidence = (
            OutcomeEvidence(
                "terminal", "terminal", "success", 0.9, 0.95, "test/terminal"
            ),
            OutcomeEvidence("state", "state_delta", "stable", 0.85, 0.9, "test/state"),
            OutcomeEvidence(
                "screen", "screen_diff", "changed", 1.0, 0.7, "test/screen"
            ),
        )

        event = DeterministicOutcomeFusion().fuse("wait", evidence)

        self.assertEqual(event.status, "success")
        self.assertFalse(event.state_changed)

    # {
    #   責務: [ゲーム成功の根拠と、状態差分が示す「変化あり」を別々に記録することを確かめる]
    #   処理: [
    #     1: 終端成功と高い確信度の状態変化を示す根拠を作る
    #     2: 根拠を融合し、終端判定より先に状態差分も評価されることを確かめる
    #     3: 最終statusはsuccess、state_changedはTrueとして両方が残るか検査する
    #   ]
    #   引数: [
    #   ]
    #   戻り値: [なし。期待値をassertで確認し、期待と異なる場合はunittestがテスト失敗にする]
    # }
    def test_terminal_result_preserves_fused_change_state(self):
        evidence = (
            OutcomeEvidence(
                "terminal", "terminal", "success", 0.9, 0.95, "test/terminal"
            ),
            OutcomeEvidence("state", "state_delta", "changed", 0.9, 0.95, "test/state"),
        )

        event = DeterministicOutcomeFusion().fuse("advance", evidence)

        self.assertEqual(event.status, "success")
        self.assertTrue(event.state_changed)

    def test_temporal_followups_confirm_persistent_visual_change(self):
        detector = OutcomeDetector()
        before = observation(perceptual_hash="0000")
        after = observation(perceptual_hash="ffff")
        followups = (
            observation(perceptual_hash="ffff"),
            observation(perceptual_hash="fffe"),
        )

        event = detector.detect(before, "navigate", after, followups)

        state_delta = next(
            item for item in event.evidence if item.signal == "state_delta"
        )
        temporal = next(
            item for item in event.evidence if item.signal == "temporal_change"
        )
        self.assertEqual(state_delta.value, "unknown")
        self.assertFalse(state_delta.details["state_evidence_available"])
        self.assertEqual(temporal.value, "persistent")
        self.assertEqual(event.status, "changed")

    def test_temporal_followups_suppress_transient_visual_noise(self):
        detector = OutcomeDetector()
        before = observation(state={"hp": 10}, perceptual_hash="0000")
        after = observation(state={"hp": 10}, perceptual_hash="ffff")
        followups = (
            observation(state={"hp": 10}, perceptual_hash="0000"),
            observation(state={"hp": 10}, perceptual_hash="0001"),
        )

        event = detector.detect(before, "wait", after, followups)

        temporal = next(
            item for item in event.evidence if item.signal == "temporal_change"
        )
        self.assertEqual(temporal.value, "transient")
        self.assertEqual(event.status, "unchanged")

    def test_conflicting_terminal_evidence_is_preserved(self):
        # 矛盾した終端根拠は融合側で unknown かつ conflict として残す。
        event = DeterministicOutcomeFusion().fuse(
            "finish",
            (
                OutcomeEvidence(
                    "terminal_text", "terminal", "success", 0.9, 0.95, "test/terminal"
                ),
                OutcomeEvidence(
                    "terminal_text", "terminal", "failure", 0.9, 0.95, "test/terminal"
                ),
            ),
        )

        self.assertEqual(event.status, "unknown")
        self.assertTrue(event.conflict)
        self.assertTrue(event.abstained)
        terminal_values = {
            item.value for item in event.evidence if item.signal == "terminal"
        }
        self.assertEqual(terminal_values, {"success", "failure"})

    def test_conflicting_text_without_context_never_becomes_terminal(self):
        detector = OutcomeDetector()
        before = observation(ocr=["playing"])
        after = observation(ocr=["VICTORY", "GAME OVER"])

        event = detector.detect(before, "finish", after)

        self.assertNotIn(event.status, {"success", "failure"})
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))

    def test_semantic_provider_is_used_only_for_low_confidence_transition(self):
        semantic = SemanticStub(OutcomeAssessment("success", 0.8, "semantic clear"))
        detector = OutcomeDetector(semantic)
        before = observation(ocr=["menu A"])
        after = observation(ocr=["menu B"])

        event = detector.detect(before, "select", after)

        self.assertEqual(semantic.calls, 1)
        self.assertTrue(event.semantic_fallback_used)
        self.assertEqual(event.status, "success")

    def test_terminal_evidence_skips_semantic_fallback(self):
        semantic = SemanticStub(OutcomeAssessment("failure", 1.0, "should not run"))
        detector = OutcomeDetector(semantic)
        before = observation(ocr=["playing"])
        after = observation(ocr=["VICTORY"])
        context = TerminalEvidenceContext(
            frame_ref="frame-3",
            scene_id="scene-end",
            role="terminal_overlay",
            roi=(10, 10, 50, 20),
            persistence_count=2,
            confidence=0.9,
        )

        event = detector.detect(before, "finish", after, terminal_context=context)

        self.assertEqual(event.status, "success")
        self.assertEqual(semantic.calls, 0)
        self.assertFalse(event.semantic_fallback_used)

    def test_outcome_event_feeds_evaluation_primitives(self):
        detector = OutcomeDetector()
        before = observation(
            state={"progress": 2, "resources": 5}, perceptual_hash="0000"
        )
        after = observation(
            state={"progress": 3, "resources": 4}, perceptual_hash="0000"
        )

        result = PrimitiveEvaluator().evaluate_event(
            detector.detect(before, "advance", after)
        )

        self.assertEqual(result.axes["progress"].value, 1.0)
        self.assertEqual(result.axes["resources"].value, -1.0)
        self.assertGreater(result.axes["novelty"].value, 0.0)

    def test_engine_tracks_previous_action_in_outcome_event(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = GamePlayerEngine(Path(directory))
            candidate = ActionCandidate("continue", "click", "Continue", 50, 50, 0.9)
            first = observation(state={"progress": 1}, perceptual_hash="0000")
            second = observation(state={"progress": 2}, perceptual_hash="0000")

            decision = engine.step(first, [candidate])
            engine.record_execution_receipt(
                first,
                ExecutionReceipt(
                    decision.snapshot_id,
                    decision.action_id,
                    0,
                    first.screen_id,
                    str(first.features.get("signature", "")),
                    "executed",
                    True,
                ),
            )
            engine.complete_execution_observation(second, 0)
            engine.step(second, [candidate])

            self.assertIsNotNone(engine.last_outcome_event)
            assert engine.last_outcome_event is not None
            self.assertEqual(engine.last_outcome_event.action_id, decision.action_id)
            self.assertEqual(engine.last_outcome_event.status, "changed")


if __name__ == "__main__":
    unittest.main()
