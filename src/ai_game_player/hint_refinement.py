"""#562 先行Stage・前ActionのHint Contextを次の認識方法・OCR ROI・候補順位への反映案にする純粋なAdapter。

設計: doc/design/issue-562-refinement-adapter.md
実行経路（認識・ActionCandidate・planner・run_control）には接続しない。時刻・版・世代はすべて引数で受け取り、時計を読まない。
HARD制約では候補を除外しない（注記と順位の後ろ送りだけ）。除外は安全ブロックだけにする。鮮度が有効でないContextは何も反映しない。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from ai_game_player import hint_context as hc

# 想定除外率（HARD違反の候補数 / 残り候補数）がこの値以上なら、再観測と追加検出器を要求する。
OVERFILTER_RATIO = 0.8
# 候補の配置段（小さいほど先）。MODAL内の候補、通常の候補、HARD違反の候補の順にする。
_TIER_MODAL = 0
_TIER_NORMAL = 1
_TIER_DEMOTED = 2


# {
#   "責務": ["RefinementPlan: 先行Hintを次の認識・候補順位へ反映した結果（提案と注記）を表す"],
#   "フィールド": [
#     "freshness: Hint Contextの鮮度判定の結果",
#     "reflected: 反映したかどうか（鮮度が有効な時だけtrue）",
#     "ordered_ids: 残す候補の順位（高いものが先）。安全ブロック以外の全候補を含む",
#     "excluded: 安全ブロックで除外した候補IDと理由（Hintによる除外は無い）",
#     "demoted: HARD制約に違反して末尾へ回した候補IDと理由（ordered_idsに残る）",
#     "scores: 残す候補のSOFT順位スコア",
#     "detector_refs: 次の認識方法の提案（検出器の参照。昇順・重複なし）",
#     "roi_boxes: OCR ROIの提案（ROI項目の矩形）",
#     "modal_boxes: 前面の重なり（MODAL）の矩形。内側の候補を先頭寄りにする",
#     "reobserve_requested: 再観測を要求するか",
#     "extra_detector_requested: 追加検出器を要求するか",
#     "item_count: 入力Contextの項目数（Trace）",
#     "hard_demoted_count: HARD違反で末尾へ回した候補数（Trace）"
#   ]
# }
@dataclass(frozen=True)
class RefinementPlan:
    freshness: hc.FreshnessDecision
    reflected: bool
    ordered_ids: tuple[str, ...]
    excluded: dict[str, str]
    demoted: dict[str, str]
    scores: dict[str, float]
    detector_refs: tuple[str, ...]
    roi_boxes: tuple[hc.BoundingBox, ...]
    modal_boxes: tuple[hc.BoundingBox, ...]
    reobserve_requested: bool
    extra_detector_requested: bool
    item_count: int
    hard_demoted_count: int


# {
#   "責務": ["_placement_tier: 候補の配置段を求める（小さいほど先に出す）"],
#   "処理": [
#     "HARD違反で末尾へ回した候補は最後の段にする",
#     "MODAL内にある候補（点が判明している場合）は先頭の段にする",
#     "それ以外は通常の段にする"
#   ],
#   "引数": [
#     "candidate: 判定する候補",
#     "demoted: HARD違反の候補ID集合",
#     "modal_boxes: MODALの矩形の列"
#   ],
#   "戻り値": ["int: 配置段（_TIER_MODAL・_TIER_NORMAL・_TIER_DEMOTED のいずれか）"]
# }
def _placement_tier(
    candidate: hc.CandidateRef,
    demoted: dict[str, str],
    modal_boxes: Sequence[hc.BoundingBox],
) -> int:
    if candidate.candidate_id in demoted:
        return _TIER_DEMOTED
    if modal_boxes and candidate.point is not None:
        if any(box.contains(candidate.point) for box in modal_boxes):
            return _TIER_MODAL
    return _TIER_NORMAL


# {
#   "責務": ["build_refinement_plan: 先行Hint Contextを次の認識・ROI・候補順位への反映案に変換する純粋関数"],
#   "処理": [
#     "候補IDの重複を検査する",
#     "check_freshnessで鮮度を判定し、ACCEPTED以外なら入力順のまま何も反映せずに返す",
#     "安全ブロックの候補だけを除外する。Hintでは覆せない",
#     "SOFT項目だけで順位スコアを求め、HARD項目による違反は末尾へ回す注記にする（除外しない）",
#     "MODAL内の候補を先頭寄り、HARD違反を末尾、残りを通常の段にし、段の中ではスコアの高い順・同点は入力順にする",
#     "DETECTOR・ROIの項目から認識方法とOCR ROIの提案を作る",
#     "残り候補がない、またはHARD違反の割合が OVERFILTER_RATIO 以上なら再観測と追加検出器を要求する"
#   ],
#   "引数": [
#     "candidates: 候補の列（candidate_idは一意）",
#     "safety_blocked: 安全判定でblockされた候補のID集合",
#     "context: 先行Hint Context",
#     "now_ms: 評価時刻（ms）。時計は読まない",
#     "expected_version: 期待する版番号",
#     "current: 現在の世代",
#     "expected_schema_version: 期待する形式版（既定はhint_context.SCHEMA_VERSION）"
#   ],
#   "戻り値": ["RefinementPlan: 反映計画。ordered_idsと excluded は入力候補を過不足なく分割する"],
#   "エラー": ["HintContextError: candidate_idが重複する場合、または鮮度判定の引数が不正な場合"]
# }
def build_refinement_plan(
    candidates: Sequence[hc.CandidateRef],
    *,
    safety_blocked: frozenset[str],
    context: hc.HintContext,
    now_ms: int,
    expected_version: int,
    current: hc.HintGeneration,
    expected_schema_version: int = hc.SCHEMA_VERSION,
) -> RefinementPlan:
    ids = [candidate.candidate_id for candidate in candidates]
    if len(set(ids)) != len(ids):
        raise hc.HintContextError("candidate_idは重複できません")
    decision = hc.check_freshness(
        context,
        now_ms=now_ms,
        expected_version=expected_version,
        current=current,
        expected_schema_version=expected_schema_version,
    )
    # 安全ブロックは、鮮度の結果に関係なく必ず除外する（Hintで覆さない）。
    excluded = {cid: "safety_blocked" for cid in ids if cid in safety_blocked}
    kept = [
        candidate
        for candidate in candidates
        if candidate.candidate_id not in safety_blocked
    ]
    if decision is not hc.FreshnessDecision.ACCEPTED:
        # 鮮度が有効でない時は何も反映せず、入力順のまま返す。
        return RefinementPlan(
            freshness=decision,
            reflected=False,
            ordered_ids=tuple(candidate.candidate_id for candidate in kept),
            excluded=excluded,
            demoted={},
            scores={},
            detector_refs=(),
            roi_boxes=(),
            modal_boxes=(),
            reobserve_requested=False,
            extra_detector_requested=False,
            item_count=len(context.items),
            hard_demoted_count=0,
        )

    # SOFT項目だけの複製Contextで順位スコアを求める。除外はゼロになる（safety_blockedは空で渡す）。
    soft_items = tuple(
        item for item in context.items if item.strength is hc.HintStrength.SOFT
    )
    soft_app = hc.apply_hints(
        kept, safety_blocked=frozenset(), context=replace(context, items=soft_items)
    )
    # 全項目で評価し、HARD違反の候補を注記として取り出す。この注記は候補を消さない。
    hard_app = hc.apply_hints(kept, safety_blocked=frozenset(), context=context)
    demoted = dict(hard_app.excluded)
    modal_boxes = tuple(
        item.box
        for item in context.items
        if item.kind is hc.HintKind.MODAL and item.box is not None
    )
    indexed = list(enumerate(kept))
    indexed.sort(
        key=lambda pair: (
            _placement_tier(pair[1], demoted, modal_boxes),
            -soft_app.scores[pair[1].candidate_id],
            pair[0],
        )
    )
    ordered_ids = tuple(candidate.candidate_id for _, candidate in indexed)

    detector_refs = tuple(
        sorted(
            {
                item.detector_ref
                for item in context.items
                if item.kind is hc.HintKind.DETECTOR and item.detector_ref is not None
            }
        )
    )
    roi_boxes = tuple(
        item.box
        for item in context.items
        if item.kind is hc.HintKind.ROI and item.box is not None
    )
    # 残り候補が0件、またはHARD違反の割合が閾値以上なら、再観測と追加検出器を要求する。
    remaining = len(kept)
    overfilter = remaining == 0 or len(demoted) / remaining >= OVERFILTER_RATIO
    return RefinementPlan(
        freshness=decision,
        reflected=True,
        ordered_ids=ordered_ids,
        excluded=excluded,
        demoted=demoted,
        scores=dict(soft_app.scores),
        detector_refs=detector_refs,
        roi_boxes=roi_boxes,
        modal_boxes=modal_boxes,
        reobserve_requested=overfilter,
        extra_detector_requested=overfilter,
        item_count=len(context.items),
        hard_demoted_count=len(demoted),
    )
