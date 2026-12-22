"""#900 prototype戦略の専用Evaluator。負例prototypeの参照を採点へ反映し、prototypeだけ違う候補を改善0と測らない。

採否は行わない（#171）。採点はofflineで、実Provider・実Decisionは通さない。設計は doc/design/issue-900-prototype-evaluator.md を参照する。
"""

from collections.abc import Callable
from dataclasses import dataclass
import time

from ai_game_player.challenger_evaluation import evaluate_candidate, predict_accept
from ai_game_player.challenger_evaluation_models import (
    EvaluationCase,
    EvaluationEvent,
    EvaluationPolicy,
    PredictionInput,
)
from ai_game_player.challenger_promotion_models import CandidateEvaluation
from ai_game_player.challenger_update_models import (
    ChallengerArtifact,
    ComponentParameters,
)

# prototypeを評価できるstrategy。予測関数predict_with_prototypesと組にしてだけ使う。
PROTOTYPE_EVALUABLE_STRATEGIES = ("calibration", "threshold", "prototype")


# {
#   "責務": "predict_with_prototypes: 症例がprototypeの負例と同じrefなら不採用、それ以外は組込みの規則で判定する",
#   "処理": "1: prototypesのrefを集合にする, 2: 入力のrefが集合に含まれれば False を返す, 3: 含まれなければ predict_accept に任せる",
#   "引数": {
#     "parameters": "評価するparameter（prototypesを含む）",
#     "prediction": "予測用の入力PredictionInput（正解ラベルを含まない）"
#   },
#   "戻り値": "bool: 採用するか",
#   "エラー": "信号が無い症例はpredict_acceptからValueErrorを受ける（採点では誤り扱い）"
# }
def predict_with_prototypes(
    parameters: ComponentParameters, prediction: PredictionInput
) -> bool:
    references = {item.ref for item in parameters.prototypes}
    if prediction.ref in references:
        return False
    return predict_accept(parameters, prediction)


# {
#   "責務": "PrototypeEvaluator: prototype対応の予測関数と評価可能strategyを1組にし、組の誤用を防ぐ型付きEvaluator",
#   "フィールド": "なし（予測関数と評価可能strategyは固定）"
# }
@dataclass(frozen=True, slots=True)
class PrototypeEvaluator:
    # {
    #   "責務": "evaluate: ChampionとChallengerを同じ症例で採点し、#171向けの評価と保存用Eventを返す",
    #   "処理": "evaluate_candidateに、prototype対応の予測関数と評価可能strategyを渡して採点する",
    #   "引数": {
    #     "artifact": "#170のChallenger",
    #     "cases": "群つきの症例",
    #     "policy": "評価の方針",
    #     "evaluation_ref": "評価の識別子",
    #     "evaluated_at": "測り終えた時刻（UTC）",
    #     "clock": "秒を返す時計（試験で差し替え可）"
    #   },
    #   "戻り値": "tuple[CandidateEvaluation, EvaluationEvent]",
    #   "エラー": "EvaluationError（evaluate_candidateと同じ）"
    # }
    def evaluate(
        self,
        artifact: ChallengerArtifact,
        cases: list[EvaluationCase],
        policy: EvaluationPolicy,
        *,
        evaluation_ref: str,
        evaluated_at: str,
        clock: Callable[[], float] = time.perf_counter,
    ) -> tuple[CandidateEvaluation, EvaluationEvent]:
        return evaluate_candidate(
            artifact,
            cases,
            policy,
            evaluation_ref=evaluation_ref,
            evaluated_at=evaluated_at,
            predictor=predict_with_prototypes,
            clock=clock,
            evaluable_strategies=PROTOTYPE_EVALUABLE_STRATEGIES,
        )
