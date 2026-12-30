"""outcome_surprise（期待と操作結果の比較）と MacroTrigger 連携の単体テスト。"""

from __future__ import annotations

import math
import unittest

from ai_game_player.evaluation_prediction import AxisPrediction, CandidatePrediction
from ai_game_player.macro_trigger import (
    MacroTriggerMonitor,
    TriggerEvidence,
    TriggerReason,
)
from ai_game_player.outcome import OutcomeAssessment
from ai_game_player.outcome_surprise import (
    compare_prediction_to_actual,
    evaluate_outcome_surprise,
)


# {
#   "責務": "試験用の単軸予測を含む CandidatePrediction を作る。",
#   "処理": ["指定した軸値・信頼度で AxisPrediction を組み立てる"],
#   "引数": {"axis": "軸名", "value": "予測値", "confidence": "信頼度"},
#   "戻り値": {"CandidatePrediction": "試験用の候補予測"}
# }
def _prediction(
    axis: str = "progress",
    value: float = 0.8,
    confidence: float = 0.9,
) -> CandidatePrediction:
    return CandidatePrediction(
        action_id="act-1",
        axes=(
            AxisPrediction(
                axis=axis,
                value=value,
                confidence=confidence,
                source_id="test_predictor",
                source_version="v1",
            ),
        ),
    )


# {
#   "責務": "outcome_surprise の境界・誤検出防止・MacroTrigger 連携を検証する。",
#   "フィールド": {}
# }
class OutcomeSurpriseTest(unittest.TestCase):
    # {
    #   "責務": "予測が無い場合は驚きなし（no_prediction）を返すことを確かめる。",
    #   "処理": ["prediction=None で比較する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_no_prediction(self) -> None:
        result = compare_prediction_to_actual(None, {"progress": -1.0})
        self.assertFalse(result.surprised)
        self.assertEqual(result.compared_axes, 0)
        self.assertEqual(result.reason, "no_prediction")

    # {
    #   "責務": "信頼度が低い予測では誤検出しないことを確かめる。",
    #   "処理": ["min_confidence 未満の予測と逆向きの実測を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_low_confidence_prediction_is_ignored(self) -> None:
        result = compare_prediction_to_actual(
            _prediction(value=1.0, confidence=0.2),
            {"progress": -1.0},
            min_confidence=0.5,
        )
        self.assertFalse(result.surprised)
        self.assertEqual(result.compared_axes, 0)
        self.assertEqual(result.reason, "no_comparable_axes")

    # {
    #   "責務": "期待通りの実測は驚きなし（ok）になることを確かめる。",
    #   "処理": ["閾値未満の誤差の実測を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expected_outcome_is_not_surprising(self) -> None:
        result = compare_prediction_to_actual(
            _prediction(value=0.7, confidence=0.9),
            {"progress": 0.9},
            threshold=0.5,
        )
        self.assertFalse(result.surprised)
        self.assertEqual(result.compared_axes, 1)
        self.assertAlmostEqual(result.max_error, 0.2)
        self.assertEqual(result.mismatched_axes, ())
        self.assertEqual(result.reason, "ok")

    # {
    #   "責務": "期待と結果が大きく食い違ったときに驚きが検出されることを確かめる。",
    #   "処理": ["成功予測に対して failure の OutcomeAssessment を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_failure_after_positive_prediction_triggers_surprise(self) -> None:
        result = evaluate_outcome_surprise(
            _prediction(value=0.8, confidence=0.9),
            OutcomeAssessment("failure", 0.9, "game over detected"),
        )
        self.assertTrue(result.surprised)
        self.assertEqual(result.mismatched_axes, ("progress",))
        self.assertAlmostEqual(result.max_error, 1.8)
        self.assertEqual(result.reason, "surprise_detected")

    # {
    #   "責務": "未確定の ongoing 結果では誤検出しないことを確かめる。",
    #   "処理": ["ongoing の OutcomeAssessment を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_ongoing_outcome_has_no_comparable_axes(self) -> None:
        result = evaluate_outcome_surprise(
            _prediction(value=0.8, confidence=0.9),
            OutcomeAssessment("ongoing", 0.4, "no terminal keyword"),
        )
        self.assertFalse(result.surprised)
        self.assertEqual(result.compared_axes, 0)
        self.assertEqual(result.reason, "no_comparable_axes")

    # {
    #   "責務": "非有限値や bool の実測値を比較対象から外すことを確かめる。",
    #   "処理": ["NaN・inf・bool を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_non_finite_and_bool_actuals_are_ignored(self) -> None:
        for bad in (math.nan, math.inf, -math.inf, True):
            with self.subTest(bad=bad):
                result = compare_prediction_to_actual(
                    _prediction(value=0.5, confidence=0.9),
                    {"progress": bad},  # type: ignore[dict-item]
                )
                self.assertFalse(result.surprised)
                self.assertEqual(result.compared_axes, 0)

    # {
    #   "責務": "範囲外の閾値・信頼度を拒否することを確かめる。",
    #   "処理": ["0 や負値や範囲超えを渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_parameters_raise_value_error(self) -> None:
        with self.assertRaises(ValueError):
            compare_prediction_to_actual(None, {}, threshold=0.0)
        with self.assertRaises(ValueError):
            compare_prediction_to_actual(None, {}, threshold=2.1)
        with self.assertRaises(ValueError):
            compare_prediction_to_actual(None, {}, min_confidence=-0.1)
        with self.assertRaises(ValueError):
            compare_prediction_to_actual(None, {}, min_confidence=1.1)

    # {
    #   "責務": "未接続時は Trigger が成立せず、明示証拠が渡されたときだけ成立することを確かめる。",
    #   "処理": ["既定値と unknownness_high / outcome_surprise を渡し、不応期中の解消も検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_macro_trigger_accepts_unknownness_and_outcome_surprise(self) -> None:
        state = {"screen_id": "s", "perceptual_hash": "0000000000000000", "signature": ""}
        monitor = MacroTriggerMonitor(refractory_ms=0)
        first = monitor.observe(
            state, TriggerEvidence(now_ms=0, episode_generation=1, has_valid_prior=True)
        )
        self.assertIsNone(first)

        surprise = evaluate_outcome_surprise(
            _prediction(value=0.9, confidence=0.95),
            OutcomeAssessment("failure", 0.9, "failed"),
        )
        triggered = monitor.observe(
            state,
            TriggerEvidence(
                now_ms=10,
                episode_generation=1,
                has_valid_prior=True,
                unknownness_high=True,
                outcome_surprise=surprise.surprised,
            ),
        )
        self.assertIsNotNone(triggered)
        assert triggered is not None
        self.assertEqual(
            triggered.reasons,
            (TriggerReason.UNKNOWNNESS_HIGH, TriggerReason.OUTCOME_SURPRISE),
        )

        # 不応期中に条件が解消したら保留中の理由は捨てる。
        guarded = MacroTriggerMonitor(refractory_ms=1000)
        guarded.observe(
            state, TriggerEvidence(now_ms=0, episode_generation=1, has_valid_prior=False)
        )
        guarded.observe(
            state,
            TriggerEvidence(
                now_ms=100,
                episode_generation=1,
                has_valid_prior=True,
                unknownness_high=True,
                outcome_surprise=True,
            ),
        )
        after_cooldown = guarded.observe(
            state,
            TriggerEvidence(
                now_ms=2000,
                episode_generation=1,
                has_valid_prior=True,
                unknownness_high=False,
                outcome_surprise=False,
            ),
        )
        self.assertIsNone(after_cooldown)


if __name__ == "__main__":
    unittest.main()
