import unittest

from ai_game_player.challenger_evaluation import evaluate_candidate
from ai_game_player.challenger_evaluation_models import (
    EvaluationCase,
    EvaluationPolicy,
    PredictionInput,
)
from ai_game_player.challenger_prototype_evaluator import (
    PROTOTYPE_EVALUABLE_STRATEGIES,
    PrototypeEvaluator,
    predict_with_prototypes,
)
from ai_game_player.challenger_update import build_challenger
from tests.test_challenger_update import (
    DECISION,
    TIME,
    case,
    overconfident,
    proposals_for,
)

EVALUATED = "2026-12-22T00:30:00Z"
POLICY = EvaluationPolicy(min_scored_per_group=10)


def _artifact():
    # {
    #   "責務": "_artifact: 負例prototypeを持つChallengerを作る（試験の共通入力）",
    #   "処理": "overconfident(1,2,3)の提案からprototype戦略の候補を選び、Challengerにする",
    #   "引数": [],
    #   "戻り値": "ChallengerArtifact（strategyはprototype）"
    # }
    artifact = build_challenger(
        proposals_for(overconfident(1, 2, 3)).proposals[1], DECISION, created_at=TIME
    )
    assert artifact.proposal.strategy == "prototype"
    return artifact


def _cases(negative_outcome="failure", positive_outcome="success"):
    # {
    #   "責務": "_cases: prototypeの負例と同じrefの症例と、それ以外の症例を群つきで作る",
    #   "処理": "target: ref 1..3（負例）+ 9件の正例, regression: 12件の正例。信号は0.9",
    #   "引数": {"negative_outcome": "負例refの結果", "positive_outcome": "それ以外の結果"},
    #   "戻り値": "list[EvaluationCase]"
    # }
    negatives = [
        EvaluationCase(
            case(n, decision_expected_success=0.9, outcome=negative_outcome), "target"
        )
        for n in (1, 2, 3)
    ]
    positives = [
        EvaluationCase(
            case(100 + n, decision_expected_success=0.9, outcome=positive_outcome),
            "target",
        )
        for n in range(9)
    ]
    regression = [
        EvaluationCase(
            case(200 + n, decision_expected_success=0.9, outcome="success"),
            "regression",
        )
        for n in range(12)
    ]
    return negatives + positives + regression


# {
#   "責務": "PredictWithPrototypesTest: prototype対応の評価（#900）の振る舞いと、正解ラベルが予測へ漏れないことを確かめる",
#   "フィールド": {
#     "artifact": "負例prototypeを持つChallenger（setUpで作る）"
#   }
# }
class PredictWithPrototypesTest(unittest.TestCase):
    def setUp(self):
        # {
        #   "責務": "setUp: 試験ごとにprototype戦略のChallengerを作り直す",
        #   "処理": "_artifactを呼び、self.artifactに入れる",
        #   "引数": [],
        #   "戻り値": "[]"
        # }
        self.artifact = _artifact()

    def test_predict_with_prototypes_uses_only_the_reference_and_signal(self):
        # {
        #   "責務": "負例と同じrefは信号が高くても不採用、それ以外は組込みの規則どおり",
        #   "処理": "challengerで負例ref（信号1.0）と別ref（信号1.0）を判定する",
        #   "引数": [],
        #   "戻り値": "なし（assertで検証）"
        # }
        negative = PredictionInput(
            ref=case(1).ref, decision_expected_success=1.0, recognition_reliability=None
        )
        other = PredictionInput(
            ref=case(999).ref,
            decision_expected_success=1.0,
            recognition_reliability=None,
        )
        self.assertFalse(predict_with_prototypes(self.artifact.challenger, negative))
        self.assertTrue(predict_with_prototypes(self.artifact.challenger, other))

    def test_prototype_only_challenger_differs_from_champion_on_negative_refs(self):
        # {
        #   "責務": "prototypeだけ違う候補が、負例refの症例でChampionと別の予測になり、改善として測られる",
        #   "処理": "同じ症例で採点し、負例refの予測がChampionとChallengerで違うことと、改善の信号を確かめる",
        #   "引数": [],
        #   "戻り値": "なし（assertで検証）"
        # }
        negative = PredictionInput(
            ref=case(1).ref, decision_expected_success=0.9, recognition_reliability=None
        )
        self.assertTrue(predict_with_prototypes(self.artifact.parent, negative))
        self.assertFalse(predict_with_prototypes(self.artifact.challenger, negative))
        evaluation, event = PrototypeEvaluator().evaluate(
            self.artifact,
            _cases(),
            POLICY,
            evaluation_ref="eval.proto.diff",
            evaluated_at=EVALUATED,
        )
        target = event.groups["target"]
        self.assertEqual(
            (target["champion"].correct, target["challenger"].correct), (9, 12)
        )
        self.assertEqual(event.reasons, ("improved_without_regression",))
        self.assertEqual(event.signal, "escalate")
        self.assertEqual(evaluation.target_cases, 12)

    def test_prototype_regression_is_detected(self):
        # {
        #   "責務": "負例refと同じ正例を回帰群に置くと、prototypeによる不採用が回帰として検出される",
        #   "処理": "回帰群の1件（ref 1）を正例にし、Challengerがそれを落とすことで正解率が下がり、de_escalateになることを確かめる",
        #   "引数": [],
        #   "戻り値": "なし（assertで検証）"
        # }
        cases = (
            [
                EvaluationCase(
                    case(n, decision_expected_success=0.9, outcome="failure"), "target"
                )
                for n in (2, 3)
            ]
            + [
                EvaluationCase(
                    case(100 + n, decision_expected_success=0.9, outcome="success"),
                    "target",
                )
                for n in range(10)
            ]
            + [
                EvaluationCase(
                    case(1, decision_expected_success=0.9, outcome="success"),
                    "regression",
                )
            ]
            + [
                EvaluationCase(
                    case(200 + n, decision_expected_success=0.9, outcome="success"),
                    "regression",
                )
                for n in range(11)
            ]
        )
        _, event = PrototypeEvaluator().evaluate(
            self.artifact,
            cases,
            POLICY,
            evaluation_ref="eval.proto.regression",
            evaluated_at=EVALUATED,
        )
        regression = event.groups["regression"]
        self.assertGreater(
            regression["champion"].accuracy, regression["challenger"].accuracy
        )
        self.assertEqual(
            (event.signal, event.reasons), ("de_escalate", ("regression",))
        )

    def test_prototype_evaluator_is_evaluable(self):
        # {
        #   "責務": "prototypeを評価可能なstrategyに含めると、採点不可（unsupported_evaluation）にならない",
        #   "処理": "PrototypeEvaluatorで採点し、理由に未対応が無く、目標の件数が実測されることを確かめる",
        #   "引数": [],
        #   "戻り値": "なし（assertで検証）"
        # }
        self.assertIn("prototype", PROTOTYPE_EVALUABLE_STRATEGIES)
        evaluation, event = PrototypeEvaluator().evaluate(
            self.artifact,
            _cases(),
            POLICY,
            evaluation_ref="eval.proto.evaluable",
            evaluated_at=EVALUATED,
        )
        self.assertNotIn("unsupported_evaluation", event.reasons)
        self.assertEqual(evaluation.target_cases, 12)
        self.assertEqual(evaluation.regression_cases, 12)

    def test_predictor_never_receives_labels(self):
        # {
        #   "責務": "予測関数に渡る入力は正解ラベルを含まず、正解ラベルを変えても予測の入力と結果が変わらない",
        #   "処理": "成功と失敗を入れ替えた2組の症例で採点し、予測関数が受け取る入力の列が同じで、型がPredictionInputであることを確かめる",
        #   "引数": [],
        #   "戻り値": "なし（assertで検証）"
        # }
        def run(cases):
            # {
            #   "責務": "run: 症例を採点し、予測関数が受け取った入力の列を返す",
            #   "処理": "予測関数を記録用の関数に差し替えてevaluate_candidateを呼び、受け取った入力を並べる",
            #   "引数": {"cases": "群つきの症例の列"},
            #   "戻り値": "list[PredictionInput]: 予測関数が受け取った順の入力"
            # }
            received = []

            def spy(parameters, prediction):
                received.append(prediction)
                return predict_with_prototypes(parameters, prediction)

            evaluate_candidate(
                self.artifact,
                cases,
                POLICY,
                evaluation_ref="eval.proto.leak",
                evaluated_at=EVALUATED,
                predictor=spy,
                evaluable_strategies=PROTOTYPE_EVALUABLE_STRATEGIES,
            )
            return received

        original = run(_cases("failure", "success"))
        flipped = run(_cases("success", "failure"))
        self.assertTrue(original)
        self.assertEqual(original, flipped)
        self.assertTrue(all(type(item) is PredictionInput for item in original))
        self.assertEqual(
            set(PredictionInput.__dataclass_fields__),
            {"ref", "decision_expected_success", "recognition_reliability"},
        )
