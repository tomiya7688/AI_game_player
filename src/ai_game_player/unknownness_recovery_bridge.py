from ai_game_player.self_check_models import (
    SelfCheckCategory,
    SelfCheckEvent,
    SelfCheckSeverity,
)
from ai_game_player.unknownness import UnknownnessResult


# {
#   "責務": "unknownness_to_self_check_event: 持続的な未知だけをRecoverySessionAdapterが受けるSelfCheckEventへ変換する",
#   "処理": [
#     "1: persistent_unknownでなければNoneを返す",
#     "2: 持続scopeと原因を理由文・根拠へ書き出す",
#     "3: 既存の型を変えないためEVALUATOR_DISAGREEMENT・WARNINGの既存値で包む"
#   ],
#   "引数": [
#     "result: UnknownnessMonitor.evaluateの結果",
#     "step_count: Pipelineが単調増加させる1以上の評価回数",
#     "scene_id: 現在の画面ID"
#   ],
#   "戻り値": ["SelfCheckEvent | None: 持続的な未知ならイベント。瞬間的な未知だけ、または未知なしならNone"],
#   "エラー": ["ValueError: step_countが1未満、またはscene_idが空の場合（SelfCheckEventの検証に従う）"]
# }
def unknownness_to_self_check_event(
    result: UnknownnessResult, step_count: int, scene_id: str
) -> SelfCheckEvent | None:
    if not result.persistent_unknown:
        return None
    scopes = ",".join(value.value for value in result.persistent_scopes)
    types = ",".join(value.value for value in result.persistent_types)
    evidence = [f"observation_id={result.observation_id}", f"scopes={scopes}"]
    for assessment in result.scopes:
        if assessment.persistent_unknown:
            score = "none" if assessment.score is None else f"{assessment.score:.3f}"
            evidence.append(f"{assessment.scope.value}:score={score}")
    return SelfCheckEvent(
        SelfCheckCategory.EVALUATOR_DISAGREEMENT,
        SelfCheckSeverity.WARNING,
        step_count,
        scene_id,
        f"persistent unknownness scopes={scopes} types={types}",
        tuple(evidence),
    )
