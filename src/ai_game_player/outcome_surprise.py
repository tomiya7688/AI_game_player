"""評価予測と実際の操作結果を比較し、期待と結果の食い違い（驚き）を検出する。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite

from ai_game_player.evaluation_prediction import CandidatePrediction
from ai_game_player.outcome import OutcomeAssessment

# 1軸あたりの絶対誤差がこの値以上のとき「驚き」とみなす。仮値で、確定は #881。
DEFAULT_SURPRISE_THRESHOLD = 0.5
# この信頼度未満の予測軸は不確かなため比較対象に含めない。仮値で、確定は #881。
DEFAULT_MIN_PREDICTION_CONFIDENCE = 0.5


# {
#   "責務": "期待と結果の比較結果を不変データとして保持する。",
#   "フィールド": {
#     "surprised": "閾値以上の食い違いが1軸以上あれば真",
#     "max_error": "比較した高信頼軸での最大絶対誤差（比較0件は0.0）",
#     "mismatched_axes": "閾値を超えた軸名の一覧（元の順序を保持）",
#     "compared_axes": "比較に採用した軸の数",
#     "reason": "判定理由（ok / surprise_detected / no_prediction / no_comparable_axes）"
#   }
# }
@dataclass(frozen=True, slots=True)
class OutcomeSurpriseResult:
    surprised: bool
    max_error: float
    mismatched_axes: tuple[str, ...]
    compared_axes: int
    reason: str


# {
#   "責務": "CandidatePredictionと実測軸の値を比較し、期待と結果の食い違いを判定する。",
#   "処理": [
#     "閾値と最小信頼度の境界を検査する",
#     "予測がNoneならno_predictionを返す",
#     "信頼度以上かつ実測が有限数値の軸だけを選び、絶対誤差を計算する",
#     "閾値以上の軸があればsurprised=Trueを返す"
#   ],
#   "引数": {
#     "prediction": "同じ観測・候補に対する評価予測。未提供時はNone",
#     "actual_axes": "軸名から実測値（-1.0〜1.0想定の有限数値）への写像",
#     "threshold": "驚きとみなす最小絶対誤差（0より大きく2以下）",
#     "min_confidence": "比較に含める予測の最小信頼度（0以上1以下）"
#   },
#   "戻り値": {"OutcomeSurpriseResult": "比較結果"},
#   "エラー": {"ValueError": "thresholdまたはmin_confidenceが範囲外・非有限"}
# }
def compare_prediction_to_actual(
    prediction: CandidatePrediction | None,
    actual_axes: Mapping[str, float],
    *,
    threshold: float = DEFAULT_SURPRISE_THRESHOLD,
    min_confidence: float = DEFAULT_MIN_PREDICTION_CONFIDENCE,
) -> OutcomeSurpriseResult:
    if (
        type(threshold) not in (int, float)
        or not isfinite(threshold)
        or not 0.0 < threshold <= 2.0
    ):
        raise ValueError("threshold must be a finite number in (0, 2]")
    if (
        type(min_confidence) not in (int, float)
        or not isfinite(min_confidence)
        or not 0.0 <= min_confidence <= 1.0
    ):
        raise ValueError("min_confidence must be a finite number in [0, 1]")
    if prediction is None:
        return OutcomeSurpriseResult(
            surprised=False,
            max_error=0.0,
            mismatched_axes=(),
            compared_axes=0,
            reason="no_prediction",
        )

    mismatched: list[str] = []
    max_error = 0.0
    compared = 0
    for axis_pred in prediction.axes:
        if axis_pred.confidence < min_confidence:
            continue
        actual_value = actual_axes.get(axis_pred.axis)
        if (
            type(actual_value) not in (int, float)
            or not isfinite(actual_value)
        ):
            continue
        compared += 1
        error = abs(float(actual_value) - float(axis_pred.value))
        if error > max_error:
            max_error = error
        if error >= threshold:
            mismatched.append(axis_pred.axis)

    if compared == 0:
        return OutcomeSurpriseResult(
            surprised=False,
            max_error=0.0,
            mismatched_axes=(),
            compared_axes=0,
            reason="no_comparable_axes",
        )
    if mismatched:
        return OutcomeSurpriseResult(
            surprised=True,
            max_error=max_error,
            mismatched_axes=tuple(mismatched),
            compared_axes=compared,
            reason="surprise_detected",
        )
    return OutcomeSurpriseResult(
        surprised=False,
        max_error=max_error,
        mismatched_axes=(),
        compared_axes=compared,
        reason="ok",
    )


# {
#   "責務": "OutcomeAssessmentを実測progress軸へ変換して予測との食い違いを判定する。",
#   "処理": [
#     "successはprogress=1.0、failureはprogress=-1.0へ写像する",
#     "ongoingなど未確定状態は実測軸を空にして誤検出を防ぐ",
#     "compare_prediction_to_actualへ委譲する"
#   ],
#   "引数": {
#     "prediction": "同じ観測・候補に対する評価予測。未提供時はNone",
#     "outcome": "実行後に評価されたOutcomeAssessment",
#     "threshold": "驚きとみなす最小絶対誤差",
#     "min_confidence": "比較に含める予測の最小信頼度"
#   },
#   "戻り値": {"OutcomeSurpriseResult": "比較結果"},
#   "エラー": {"ValueError": "thresholdまたはmin_confidenceが範囲外・非有限"}
# }
def evaluate_outcome_surprise(
    prediction: CandidatePrediction | None,
    outcome: OutcomeAssessment | None,
    *,
    threshold: float = DEFAULT_SURPRISE_THRESHOLD,
    min_confidence: float = DEFAULT_MIN_PREDICTION_CONFIDENCE,
) -> OutcomeSurpriseResult:
    actual_axes: dict[str, float] = {}
    if outcome is not None:
        if outcome.status == "success":
            actual_axes["progress"] = 1.0
        elif outcome.status == "failure":
            actual_axes["progress"] = -1.0
    return compare_prediction_to_actual(
        prediction,
        actual_axes,
        threshold=threshold,
        min_confidence=min_confidence,
    )
