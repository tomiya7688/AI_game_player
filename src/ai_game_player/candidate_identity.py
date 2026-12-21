from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from math import isfinite

from ai_game_player.models import ActionCandidate

MAX_CANDIDATES = 128
MAX_PAIR_COMPARISONS = 16_384

REASON_OK = "ok"
REASON_CAPACITY = "unknown/capacity"
REASON_COLLISION = "collision/same_id_different_target"
REASON_AMBIGUOUS = "unknown/ambiguous_identity"
REASON_INVALID = "rejected/invalid_geometry"

# 利用者へ表示する保留理由の説明
WITHHELD_EXPLANATIONS = {
    REASON_CAPACITY: "候補が多すぎるため、すべて保留",
    REASON_COLLISION: "同じIDが別の対象を指すため保留",
    REASON_AMBIGUOUS: "同じ対象か判断できないため保留",
    REASON_INVALID: "矩形の値が不正なため除外",
}


class Grounding(Enum):
    SAME = "same"
    DIFFERENT = "different"
    AMBIGUOUS = "ambiguous"


# {
#   責務: [CandidateIdentity: 統合前の1候補が「どの画面のどの要素か」を比較するための証拠を保持する]
#   フィールド: [action_id: 候補ID, kind: 操作種別, coordinate_space: 座標系名（不明はNone）, bbox: 外接矩形, center: 中心座標, source: 入力元, frame_ref: 画面の参照名（不明はNone）, action_generation: 候補世代（不明はNone）, text: 正規化済み表示文字]
# }
@dataclass(frozen=True)
class CandidateIdentity:
    action_id: str
    kind: str
    bbox: tuple[int, int, int, int] | None
    center: tuple[int, int] | None
    source: str
    coordinate_space: str | None = None
    frame_ref: str | None = None
    action_generation: int | None = None
    text: str = ""


# {
#   責務: [MergeContext: 呼び出し元が明示する座標系・Frame・世代を入力元ごとに保持する]
#   フィールド: [coordinate_spaces: 入力元名から座標系名への対応, frame_refs: 入力元名からFrame参照への対応, generations: 入力元名から候補世代への対応]
#   補足: [未指定の入力元は「単一Frame内・同一座標系・同一世代」とみなす。指定済みで食い違う場合は統合しない]
# }
@dataclass(frozen=True)
class MergeContext:
    coordinate_spaces: dict[str, str] = field(default_factory=dict)
    frame_refs: dict[str, str] = field(default_factory=dict)
    generations: dict[str, int] = field(default_factory=dict)


# {
#   "責務": {
#     "merge_context_from_features": "同一Frameの観測featuresから、入力元ごとの座標系・Frame・世代をMergeContextへ写す"
#   },
#   "処理": [
#     "capture_regionの座標系名を読む",
#     "capture_metadataのframe_idとsource_generationを読む",
#     "型が正しい値だけを、指定された入力元すべてへ同じ値として割り当てる",
#     "どれも読めなければ空のMergeContextを返す"
#   ],
#   "引数": {
#     "features": "ScreenObservationのfeatures",
#     "groups": "同じFrameから得た入力元名。呼び出し側が別Frame由来の入力元（外部指定のOCR結果など）を除いて渡す"
#   },
#   "戻り値": {
#     "MergeContext": "読めた値だけを持つ文脈。値が不明な項目は食い違い判定の対象にならない"
#   },
#   "補足": [
#     "automation入力元は出所の情報が観測にないため、既定では含めない",
#     "boolは世代として受け付けない"
#   ]
# }
def merge_context_from_features(
    features: Mapping[str, object],
    groups: tuple[str, ...] = ("ocr", "image"),
) -> MergeContext:
    region = features.get("capture_region")
    metadata = features.get("capture_metadata")
    space = region.get("coordinate_space") if isinstance(region, Mapping) else None
    frame = metadata.get("frame_id") if isinstance(metadata, Mapping) else None
    generation = (
        metadata.get("source_generation") if isinstance(metadata, Mapping) else None
    )
    return MergeContext(
        coordinate_spaces=(
            {name: space for name in groups} if isinstance(space, str) and space else {}
        ),
        frame_refs=(
            {name: frame for name in groups} if isinstance(frame, str) and frame else {}
        ),
        generations=(
            {name: generation for name in groups}
            if isinstance(generation, int) and not isinstance(generation, bool)
            else {}
        ),
    )


# {
#   責務: [CandidateMergeReport: 統合結果と、統合しなかった理由を呼び出し元へ返す]
#   フィールド: [candidates: 最終許可候補, sources: 各候補を検出した入力元, origin_ids: 各候補へ統合した元ID, collisions: 同ID異対象のため退避した候補, rejected: 理由付きで拒否した候補, reason: 全体判定の固定理由, comparisons: 実際に行った比較回数]
# }
@dataclass(frozen=True)
class CandidateMergeReport:
    candidates: tuple[ActionCandidate, ...] = ()
    sources: tuple[tuple[str, ...], ...] = ()
    origin_ids: tuple[tuple[str, ...], ...] = ()
    collisions: tuple[ActionCandidate, ...] = ()
    collision_origin_ids: tuple[tuple[str, ...], ...] = ()
    collision_sources: tuple[tuple[str, ...], ...] = ()
    rejected: tuple[tuple[ActionCandidate, str], ...] = ()
    reason: str = REASON_OK
    comparisons: int = 0


# {
#   責務: [valid_bbox: 矩形が型契約どおりで、有限な正の大きさを持つか検査する]
#   処理: [長さ4のtuple/listで、4値がすべてint（boolを除く）であることを確認し、幅・高さが正であることを確認する]
#   引数: [bbox: 検査する矩形]
#   戻り値: [bool: 利用できる矩形ならTrue。非数値・None・float・boolを含む場合はFalse]
# }
def valid_bbox(bbox: tuple[int, int, int, int]) -> bool:
    try:
        return (
            len(bbox) == 4
            and all(
                isinstance(value, int) and not isinstance(value, bool) for value in bbox
            )
            and all(isfinite(value) for value in bbox)
            and bbox[2] > 0
            and bbox[3] > 0
        )
    except (OverflowError, TypeError):
        # 巨大な整数はfloat変換できず、長さを持たない値は比較できないため不正な幾何として扱う
        return False


# {
#   責務: [iou: 2矩形の重なり率を求める]
#   処理: [交差面積を和集合面積で割る。呼び出し前にvalid_bboxで検査済みであること]
#   引数: [left: 矩形, right: 矩形]
#   戻り値: [float: 0以上1以下の重なり率]
# }
def iou(left: tuple[int, int, int, int], right: tuple[int, int, int, int]) -> float:
    left_x, left_y, left_width, left_height = left
    right_x, right_y, right_width, right_height = right
    overlap_width = max(
        0, min(left_x + left_width, right_x + right_width) - max(left_x, right_x)
    )
    overlap_height = max(
        0, min(left_y + left_height, right_y + right_height) - max(left_y, right_y)
    )
    overlap = overlap_width * overlap_height
    return overlap / (left_width * left_height + right_width * right_height - overlap)


# {
#   "責務": {
#     "ground_pair": "2候補が同じ画面要素かを、IDではなく証拠で判定する"
#   },
#   "処理": [
#     "座標系・Frame・世代が両方既知で食い違えばAMBIGUOUSを返す",
#     "種別が違えばDIFFERENTを返す",
#     "矩形が重ならない設定済み・認識済み候補（画像由来を除く）は近接だけでは同一視せずDIFFERENTを返す",
#     "矩形の重なり率が閾値以上ならSAME（文字が食い違えばDIFFERENT）を返す",
#     "中心距離が許容値内で、文字が両方あれば一致する場合だけSAMEを返す（文字が片方でも無い組は、画像由来を含む場合だけSAME、それ以外はDIFFERENT）"
#   ],
#   "引数": {
#     "left": "比較する候補",
#     "right": "比較する候補",
#     "proximity": "中心距離の許容値",
#     "iou_threshold": "重なり率の閾値"
#   },
#   "戻り値": {
#     "Grounding": "SAME=同一要素として統合してよい、DIFFERENT=別候補として残す、AMBIGUOUS=座標系・Frame・世代の食い違いで判定できず保留する"
#   },
#   "エラー": {
#     "ValueError": "proximityが0以上のint（bool除く）でない、またはiou_thresholdが0以上1以下の数（bool・NaN除く）でない"
#   },
#   "補足": [
#     "IDは判定に使わない"
#   ]
# }
def ground_pair(
    left: CandidateIdentity,
    right: CandidateIdentity,
    proximity: int = 20,
    iou_threshold: float = 0.5,
) -> Grounding:
    if not isinstance(proximity, int) or isinstance(proximity, bool) or proximity < 0:
        raise ValueError("proximity must be an integer >= 0")
    if (
        not isinstance(iou_threshold, (int, float))
        or isinstance(iou_threshold, bool)
        or not 0 <= iou_threshold <= 1
    ):
        raise ValueError("iou_threshold must be a number between 0 and 1")
    for first, second in (
        (left.coordinate_space, right.coordinate_space),
        (left.frame_ref, right.frame_ref),
        (left.action_generation, right.action_generation),
    ):
        if first is not None and second is not None and first != second:
            return Grounding.AMBIGUOUS
    if left.kind != right.kind:
        return Grounding.DIFFERENT
    text_conflict = bool(left.text and right.text and left.text != right.text)
    if (
        left.bbox is not None
        and right.bbox is not None
        and "image" not in (left.source, right.source)
        and iou(left.bbox, right.bbox) == 0
    ):
        # 矩形が重ならない設定済み・認識済み候補は、中心のIoU閾値より先に判定し、近接だけでは同一視しない
        return Grounding.DIFFERENT
    if (
        left.bbox is not None
        and right.bbox is not None
        and iou(left.bbox, right.bbox) >= iou_threshold
    ):
        return Grounding.DIFFERENT if text_conflict else Grounding.SAME
    if left.center is None or right.center is None:
        # 位置の証拠がない組（キー操作など）は統合せず別候補として扱う。同IDなら呼び出し側がcollisionにする
        return Grounding.DIFFERENT
    near = (
        abs(left.center[0] - right.center[0]) <= proximity
        and abs(left.center[1] - right.center[1]) <= proximity
    )
    if not near:
        return Grounding.DIFFERENT
    if left.text and right.text:
        return Grounding.DIFFERENT if text_conflict else Grounding.SAME
    return (
        Grounding.SAME
        if "image" in (left.source, right.source)
        else Grounding.DIFFERENT
    )


# {
#   "責務": {
#     "describe_withheld": "統合で許可候補から外した候補を、表示用の理由つき一覧へ変換する"
#   },
#   "処理": [
#     "容量超過なら全候補を保留した旨の1件を返す",
#     "ID衝突した候補を入力元つきで並べる",
#     "拒否した候補を固定理由つきで並べる"
#   ],
#   "引数": {
#     "report": "統合結果"
#   },
#   "戻り値": {
#     "list[dict[str, object]]": "候補ID・表示名・固定理由・日本語の説明・入力元を持つ表示用の一覧"
#   },
#   "補足": [
#     "表示専用。戻り値を操作候補や判断入力へ戻さない",
#     "拒否した候補の入力元は報告にないため空にする"
#   ]
# }
def describe_withheld(report: CandidateMergeReport) -> list[dict[str, object]]:
    if report.reason == REASON_CAPACITY:
        return [_withheld_entry(None, None, REASON_CAPACITY, ())]
    entries = []
    for index, candidate in enumerate(report.collisions):
        # 衝突は同じIDが複数並ぶため、IDではなく並び順で入力元を対応させる
        sources = (
            report.collision_sources[index]
            if index < len(report.collision_sources)
            else ()
        )
        entries.append(
            _withheld_entry(
                candidate.action_id, candidate.label, REASON_COLLISION, sources
            )
        )
    for candidate, reason in report.rejected:
        entries.append(
            _withheld_entry(candidate.action_id, candidate.label, reason, ())
        )
    return entries


# {
#   "責務": {
#     "_withheld_entry": "保留候補1件の表示用データを作る"
#   },
#   "処理": [
#     "固定理由に対応する日本語の説明を添える"
#   ],
#   "引数": {
#     "action_id": "候補ID。全体の保留ではNone",
#     "label": "表示名。全体の保留ではNone",
#     "reason": "固定理由",
#     "sources": "検出した入力元"
#   },
#   "戻り値": {
#     "dict[str, object]": "表示用の1件"
#   }
# }
def _withheld_entry(
    action_id: str | None,
    label: str | None,
    reason: str,
    sources: tuple[str, ...],
) -> dict[str, object]:
    return {
        "action_id": action_id,
        "label": label,
        "status": "withheld",
        "reason": reason,
        "explanation": WITHHELD_EXPLANATIONS.get(reason, "理由を特定できないため保留"),
        "sources": list(sources),
    }
