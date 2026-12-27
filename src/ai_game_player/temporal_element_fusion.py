"""Associate UI elements across a FrameWindow and fuse them without reading pixels."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from itertools import groupby
from math import floor, hypot, isfinite
from statistics import median

from ai_game_player.candidate_identity import iou, valid_bbox
from ai_game_player.frame_stream import FramePacket
from ai_game_player.frame_window import (
    MAX_WINDOW_FRAMES,
    FrameWindow,
    FrameWindowStatus,
)
from ai_game_player.models import DetectedElement

MAX_ELEMENTS_PER_FRAME = 128
MAX_COMPARISONS = MAX_WINDOW_FRAMES * MAX_ELEMENTS_PER_FRAME**2
# 外れ値・2件の食い違いとみなす最小のずれ。小さな検出の揺れは除外しない。
OUTLIER_MIN_TOLERANCE_PX = 2.0
OUTLIER_TOLERANCE_RATIO = 0.25
_AXES = ("center_x", "center_y", "width", "height")


# {
#   "責務": {"FusionMode": "存在と位置の統合方式を示す"},
#   "フィールド": {"MAJORITY_PRESENCE": "多数決と中央値", "TOP_CONFIDENCE_2": "confidence上位2件の平均", "BEST_OF_BURST": "最高confidenceの1件", "MEDIAN_GEOMETRY": "中央値", "TRIMMED_MEAN_GEOMETRY": "最小と最大を除いた平均"}
# }
class FusionMode(str, Enum):
    MAJORITY_PRESENCE = "MAJORITY_PRESENCE"
    TOP_CONFIDENCE_2 = "TOP_CONFIDENCE_2"
    BEST_OF_BURST = "BEST_OF_BURST"
    MEDIAN_GEOMETRY = "MEDIAN_GEOMETRY"
    TRIMMED_MEAN_GEOMETRY = "TRIMMED_MEAN_GEOMETRY"


# {
#   "責務": {"ElementStatus": "統合した要素の確からしさの区分を示す"},
#   "フィールド": {"FUSED": "多数のFrameが支持", "LOW_CONFIDENCE": "支持Frameが不足。捨てない", "UNKNOWN": "対応付けの衝突や2件の食い違いで判定できない"}
# }
class ElementStatus(str, Enum):
    FUSED = "FUSED"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"ReportStatus": "統合全体の結果区分を示す"},
#   "フィールド": {"OK": "計算できた", "UNAVAILABLE": "Windowが使えない", "OVERFLOW": "上限超過で計算しない"}
# }
class ReportStatus(str, Enum):
    OK = "OK"
    UNAVAILABLE = "UNAVAILABLE"
    OVERFLOW = "OVERFLOW"


# {
#   "責務": {"FusionPolicy": "版付きの統合方針を保持する。evidence_fusion.FusionPolicyとは別物"},
#   "フィールド": {"policy_id": "結果に残す版", "mode": "統合方式", "iou_threshold": "対応付けのIoU下限", "center_distance_ratio": "中心距離の上限(要素の短辺に対する比)", "outlier_z": "外れ値の修正Z値の閾値"}
# }
@dataclass(frozen=True)
class FusionPolicy:
    policy_id: str
    mode: FusionMode
    iou_threshold: float = 0.5
    center_distance_ratio: float = 0.25
    outlier_z: float = 3.5

    # {
    #   "責務": {"__post_init__": "型と値の範囲が不正な方針を拒否する"},
    #   "処理": ["版、方式、閾値の型と範囲を確認する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"型・値域の不正": "ValueError"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.policy_id, str) or not self.policy_id:
            raise ValueError("policy_id must be a non-empty string")
        if not isinstance(self.mode, FusionMode):
            raise ValueError("mode must be a FusionMode")
        for value in (self.iou_threshold, self.center_distance_ratio, self.outlier_z):
            if type(value) not in (int, float) or not isfinite(value):
                raise ValueError("policy thresholds must be finite numbers")
        if not 0 < self.iou_threshold <= 1:
            raise ValueError("iou_threshold must be in (0, 1]")
        if self.center_distance_ratio < 0 or self.outlier_z <= 0:
            raise ValueError("center_distance_ratio and outlier_z are out of range")


# {
#   "責務": {"FusedElement": "複数Frameから統合した1要素と根拠を保持する。Actionの成功や安全の許可は表さない"},
#   "フィールド": {"element_ref": "最新の支持要素の frame_id:element_id", "type・kind": "要素の種類", "normalized_bbox": "最新Frameの寸法で割った矩形", "bbox": "最新Frameのpixel矩形", "source_frame_ids": "支持したframe_id(古い順)", "evidence_ref": "統合に使った元要素", "correlation_group": "代表要素のsource", "confidence・uncertainty": "0から1。和は1", "status": "確からしさ", "dangerous": "元要素のいずれかが危険ならTrue"}
# }
@dataclass(frozen=True)
class FusedElement:
    element_ref: str
    type: str
    kind: str
    normalized_bbox: tuple[float, float, float, float]
    bbox: tuple[int, int, int, int]
    source_frame_ids: tuple[int, ...]
    evidence_ref: tuple[str, ...]
    correlation_group: str
    confidence: float
    uncertainty: float
    status: ElementStatus
    dangerous: bool


# {
#   "責務": {"FusionReport": "統合結果と、捨てた入力や外れ値の理由を保持する"},
#   "フィールド": {"status": "全体の区分", "policy_id": "使った方針", "used_frames": "使ったframe_id(古い順)", "dropped_frames": "(frame_id, 理由)", "match_errors": "曖昧で結べなかった要素数", "outliers": "(element_ref, 外れた軸)", "elements": "confidence降順の要素", "dropped_elements": "(element_ref, 理由)"}
# }
@dataclass(frozen=True)
class FusionReport:
    status: ReportStatus
    policy_id: str
    used_frames: tuple[int, ...] = ()
    dropped_frames: tuple[tuple[int, str], ...] = ()
    match_errors: int = 0
    outliers: tuple[tuple[str, str], ...] = ()
    elements: tuple[FusedElement, ...] = ()
    dropped_elements: tuple[tuple[str, str], ...] = ()


# {
#   "責務": {"_Member": "対応付けに使う元要素1件を保持する"},
#   "フィールド": {"frame_id": "出所のFrame", "ref": "frame_id:element_id", "element": "元の検出要素"}
# }
@dataclass(frozen=True)
class _Member:
    frame_id: int
    ref: str
    element: DetectedElement


# {
#   "責務": {"_Cluster": "同じ要素とみなした元要素の集まりを保持する"},
#   "フィールド": {"members": "新しい順の元要素。先頭が代表", "ambiguous": "対応付けが衝突したか", "matchable": "以後のFrameと比べるか"}
# }
@dataclass
class _Cluster:
    members: list[_Member]
    ambiguous: bool = False
    matchable: bool = True


# {
#   "責務": {"TemporalElementFusion": "FrameWindow内の同じUI要素を対応付けて統合する純粋計算"},
#   "フィールド": {}
# }
class TemporalElementFusion:
    # {
    #   "責務": {"fuse": "Frameごとの検出要素を統合する。画素とOS入力には触れない"},
    #   "処理": ["入力とWindow状態を確認する", "世代・寸法が最新と違うFrameと不正な矩形を理由つきで捨てる", "新しいFrameから順に一対一で対応付ける", "クラスタごとに外れ値を除いて統合する"],
    #   "引数": {"frame_window": "FrameWindowCollectorの収集結果", "elements_by_frame": "FramePacket.frame_idごとの検出要素。キーが無いFrameは未検出、空のtupleは要素なしとして扱う", "policy": "統合方針"},
    #   "戻り値": {"FusionReport": "統合結果。上限超過はOVERFLOWで要素なし"},
    #   "エラー": {"引数の型の不正": "ValueError"}
    # }
    def fuse(
        self,
        frame_window: FrameWindow,
        elements_by_frame: Mapping[int, tuple[DetectedElement, ...]],
        policy: FusionPolicy,
    ) -> FusionReport:
        if not isinstance(frame_window, FrameWindow):
            raise ValueError("frame_window must be a FrameWindow")
        if not isinstance(elements_by_frame, Mapping):
            raise ValueError("elements_by_frame must be a mapping")
        if not isinstance(policy, FusionPolicy):
            raise ValueError("policy must be a FusionPolicy")
        packets = frame_window.packets
        if frame_window.status is FrameWindowStatus.UNAVAILABLE or not packets:
            return FusionReport(ReportStatus.UNAVAILABLE, policy.policy_id)
        overflow = FusionReport(ReportStatus.OVERFLOW, policy.policy_id)
        if len(packets) > MAX_WINDOW_FRAMES:
            return overflow
        for packet in packets:
            elements = elements_by_frame.get(packet.frame_id, ())
            if not isinstance(elements, tuple) or not all(
                isinstance(element, DetectedElement) for element in elements
            ):
                raise ValueError("elements must be a tuple of DetectedElement")
            if len(elements) > MAX_ELEMENTS_PER_FRAME:
                return overflow

        clusters: list[_Cluster] = []
        used: list[int] = []
        dropped_frames: list[tuple[int, str]] = []
        dropped_elements: list[tuple[str, str]] = []
        newest: FramePacket | None = None
        match_errors = 0
        comparisons = 0
        for packet in reversed(packets):
            frame_id = packet.frame_id
            if packet.source_generation != frame_window.source_generation:
                dropped_frames.append((frame_id, "source_generation"))
                continue
            newest = newest or packet
            if _layout(packet) != _layout(newest):
                dropped_frames.append((frame_id, "geometry_mismatch"))
                continue
            if frame_id not in elements_by_frame:
                dropped_frames.append((frame_id, "no_elements"))
                continue
            used.append(frame_id)
            members = _members(packet, elements_by_frame[frame_id], dropped_elements)
            comparisons += len(members) * sum(c.matchable for c in clusters)
            if comparisons > MAX_COMPARISONS:
                return overflow
            match_errors += _associate(clusters, members, policy)

        outliers: list[tuple[str, str]] = []
        fused: list[FusedElement] = []
        if newest is not None:
            size = (newest.frame.width, newest.frame.height)
            fused = [_fuse(c, len(used), size, policy, outliers) for c in clusters]
        return FusionReport(
            status=ReportStatus.OK,
            policy_id=policy.policy_id,
            used_frames=tuple(sorted(used)),
            dropped_frames=tuple(sorted(dropped_frames)),
            match_errors=match_errors,
            outliers=tuple(sorted(outliers)),
            elements=tuple(sorted(fused, key=lambda e: (-e.confidence, e.element_ref))),
            dropped_elements=tuple(sorted(dropped_elements)),
        )


# {
#   "責務": {"_layout": "Frameの座標系を比較できる値にする"},
#   "処理": ["寸法とROI変換を組にする"],
#   "引数": {"packet": "対象のFramePacket"},
#   "戻り値": {"tuple": "幅・高さ・capture_geometry"}
# }
def _layout(packet: FramePacket) -> tuple[object, ...]:
    frame = packet.frame
    return (frame.width, frame.height, frame.capture_geometry)


# {
#   "責務": {"_members": "1 Frameの要素を検査して対応付けの入力にする"},
#   "処理": ["不正な矩形とFrame外の矩形を理由つきで捨てる", "同じelement_idには連番を付けて参照を一意にする"],
#   "引数": {"packet": "Frame", "elements": "そのFrameの検出要素", "dropped": "捨てた要素の追記先"},
#   "戻り値": {"list": "使える元要素"}
# }
def _members(
    packet: FramePacket,
    elements: tuple[DetectedElement, ...],
    dropped: list[tuple[str, str]],
) -> list[_Member]:
    members: list[_Member] = []
    seen: Counter[str] = Counter()
    for element in elements:
        base = f"{packet.frame_id}:{element.element_id}"
        ref = f"{base}#{seen[base]}" if seen[base] else base
        seen[base] += 1
        box = element.bbox
        if (
            not valid_bbox(box)
            or box[0] < 0
            or box[1] < 0
            or box[0] + box[2] > packet.frame.width
            or box[1] + box[3] > packet.frame.height
        ):
            dropped.append((ref, "bad_geometry"))
            continue
        members.append(_Member(packet.frame_id, ref, element))
    return members


# {
#   "責務": {"_candidate_key": "2要素が対応候補なら並べ替えの鍵を返す"},
#   "処理": ["型とkindの一致を確認する", "IoUか、中心距離と文字の一致で候補にする"],
#   "引数": {"left": "代表要素", "right": "比較する要素", "policy": "閾値"},
#   "戻り値": {"tuple": "IoU降順・中心距離昇順の鍵", "None": "候補でない"}
# }
def _candidate_key(
    left: DetectedElement, right: DetectedElement, policy: FusionPolicy
) -> tuple[float, float] | None:
    if (left.element_type, left.kind) != (right.element_type, right.kind):
        return None
    overlap = iou(left.bbox, right.bbox)
    distance = hypot(
        left.bbox[0] + left.bbox[2] / 2 - right.bbox[0] - right.bbox[2] / 2,
        left.bbox[1] + left.bbox[3] / 2 - right.bbox[1] - right.bbox[3] / 2,
    )
    if overlap < policy.iou_threshold:
        short_side = min(*left.bbox[2:], *right.bbox[2:])
        text = " ".join((left.text or "").split())
        if (
            not text
            or text != " ".join((right.text or "").split())
            or distance > short_side * policy.center_distance_ratio
        ):
            return None
    return (-round(overlap, 9), round(distance, 9))


# {
#   "責務": {"_associate": "1 Frameの要素を既存クラスタへ貪欲に一対一で結ぶ"},
#   "処理": ["候補を鍵と参照の順に並べる", "同点で要素かクラスタが重なる候補は結ばず曖昧にする", "結べない要素は新しいクラスタにする"],
#   "引数": {"clusters": "更新するクラスタ", "members": "このFrameの元要素", "policy": "閾値"},
#   "戻り値": {"int": "曖昧で結べなかった要素数"}
# }
def _associate(
    clusters: list[_Cluster], members: list[_Member], policy: FusionPolicy
) -> int:
    candidates = []
    for m, member in enumerate(members):
        for c, cluster in enumerate(clusters):
            if not cluster.matchable:
                continue
            key = _candidate_key(cluster.members[0].element, member.element, policy)
            if key is not None:
                candidates.append((key, member.ref, cluster.members[0].ref, m, c))
    candidates.sort()

    done_members: set[int] = set()
    done_clusters: set[int] = set()
    ambiguous: set[int] = set()
    for _, group in groupby(candidates, key=lambda item: item[0]):
        live = [
            (m, c)
            for *_, m, c in group
            if m not in done_members and c not in done_clusters
        ]
        member_count = Counter(m for m, _ in live)
        cluster_count = Counter(c for _, c in live)
        for m, c in live:
            if member_count[m] > 1 or cluster_count[c] > 1:
                ambiguous.add(m)
                clusters[c].ambiguous = True
            else:
                clusters[c].members.append(members[m])
            done_members.add(m)
            done_clusters.add(c)

    for m, member in enumerate(members):
        if m in ambiguous:
            clusters.append(_Cluster([member], ambiguous=True, matchable=False))
        elif m not in done_members:
            clusters.append(_Cluster([member]))
    return len(ambiguous)


# {
#   "責務": {"_geometry": "矩形を中心x・中心y・幅・高さにする"},
#   "処理": ["左上と寸法から中心を求める"],
#   "引数": {"member": "元要素"},
#   "戻り値": {"tuple": "4つの値"}
# }
def _geometry(member: _Member) -> tuple[float, float, float, float]:
    x, y, width, height = member.element.bbox
    return (x + width / 2, y + height / 2, width, height)


# {
#   "責務": {"_reject_outliers": "位置や寸法が外れた元要素を分ける"},
#   "処理": ["3件以上の時だけ軸ごとの中央値とMADを求める", "許容ずれを超え、かつMADが0か修正Z値が閾値超の要素を外れ値にする"],
#   "引数": {"members": "クラスタの元要素", "policy": "閾値"},
#   "戻り値": {"tuple": "残す要素と、(要素, 外れた軸)の一覧"}
# }
def _reject_outliers(
    members: list[_Member], policy: FusionPolicy
) -> tuple[list[_Member], list[tuple[_Member, str]]]:
    if len(members) < 3:
        return members, []
    values = [_geometry(m) for m in members]
    centers = [median(column) for column in zip(*values)]
    mads = [
        median(abs(v - center) for v in column)
        for column, center in zip(zip(*values), centers)
    ]
    tolerance = _tolerance(members)
    kept: list[_Member] = []
    rejected: list[tuple[_Member, str]] = []
    for member, value in zip(members, values):
        for axis, v, center, mad in zip(_AXES, value, centers, mads):
            deviation = abs(v - center)
            if deviation > tolerance and (
                mad == 0 or 0.6745 * deviation / mad > policy.outlier_z
            ):
                rejected.append((member, axis))
                break
        else:
            kept.append(member)
    return kept, rejected


# {
#   "責務": {"_tolerance": "クラスタの寸法に応じた許容ずれを返す"},
#   "処理": ["短辺の中央値の比と最小pixelの大きい方を取る"],
#   "引数": {"members": "元要素"},
#   "戻り値": {"float": "許容するpixel数"}
# }
def _tolerance(members: list[_Member]) -> float:
    short_side = median(min(m.element.bbox[2:]) for m in members)
    return max(OUTLIER_MIN_TOLERANCE_PX, short_side * OUTLIER_TOLERANCE_RATIO)


# {
#   "責務": {"_group_maxima": "同じsourceの根拠を1つにまとめたconfidenceを返す"},
#   "処理": ["sourceごとの最大値を高い順に並べる"],
#   "引数": {"members": "元要素"},
#   "戻り値": {"list": "相関群ごとの最大confidence"}
# }
def _group_maxima(members: list[_Member]) -> list[float]:
    maxima: dict[str, float] = {}
    for member in members:
        source = member.element.source
        maxima[source] = max(maxima.get(source, 0.0), member.element.confidence)
    return sorted(maxima.values(), reverse=True)


# {
#   "責務": {"_combine": "方式に従って矩形とconfidenceを求める"},
#   "処理": ["最高・上位2件・中央値・刈込平均のいずれかで各座標を求める", "confidenceはsourceごとの最大値から求め、独立票として掛け合わせない"],
#   "引数": {"members": "外れ値を除いた新しい順の元要素", "frames": "使ったFrame数", "mode": "統合方式"},
#   "戻り値": {"tuple": "丸める前の矩形とconfidence"}
# }
def _combine(
    members: list[_Member], frames: int, mode: FusionMode
) -> tuple[list[float], float]:
    # 安定ソートなので、同じconfidenceでは新しいFrameが先になる。
    ranked = sorted(members, key=lambda m: -m.element.confidence)
    if mode is FusionMode.BEST_OF_BURST:
        return list(ranked[0].element.bbox), ranked[0].element.confidence
    maxima = _group_maxima(members)
    if mode is FusionMode.TOP_CONFIDENCE_2:
        columns = zip(*(m.element.bbox for m in ranked[:2]))
        top = maxima[:2]
        return [sum(c) / len(c) for c in columns], sum(top) / len(top)
    columns = [sorted(c) for c in zip(*(m.element.bbox for m in members))]
    if mode is FusionMode.TRIMMED_MEAN_GEOMETRY:
        trimmed = [c[1:-1] if len(c) >= 3 else c for c in columns]
        box = [sum(c) / len(c) for c in trimmed]
    else:
        box = [median(c) for c in columns]
    return box, len(members) / frames * (sum(maxima) / len(maxima))


# {
#   "責務": {"_fuse": "1クラスタをFusedElementにする"},
#   "処理": ["外れ値を除く", "2件が食い違う時は最新の矩形を使いUNKNOWNにする", "支持Frameが過半数未満ならLOW_CONFIDENCEにする", "矩形を四捨五入してFrame内へ収める"],
#   "引数": {"cluster": "対象", "frames": "使ったFrame数", "size": "最新Frameの幅と高さ", "policy": "方針", "outliers": "外れ値の追記先"},
#   "戻り値": {"FusedElement": "統合した要素"}
# }
def _fuse(
    cluster: _Cluster,
    frames: int,
    size: tuple[int, int],
    policy: FusionPolicy,
    outliers: list[tuple[str, str]],
) -> FusedElement:
    kept, rejected = _reject_outliers(cluster.members, policy)
    unknown = cluster.ambiguous
    if not kept:
        kept, rejected, unknown = cluster.members, [], True
    outliers.extend((member.ref, axis) for member, axis in rejected)
    box, confidence = _combine(kept, frames, policy.mode)
    if len(kept) == 2:
        first, second = _geometry(kept[0]), _geometry(kept[1])
        if any(abs(a - b) > _tolerance(kept) for a, b in zip(first, second)):
            box = list(kept[0].element.bbox)
            unknown = True
    if unknown:
        status = ElementStatus.UNKNOWN
    elif len(kept) < frames // 2 + 1:
        status = ElementStatus.LOW_CONFIDENCE
    else:
        status = ElementStatus.FUSED

    width, height = size
    x, y, w, h = (floor(value + 0.5) for value in box)
    x, y = min(x, width - 1), min(y, height - 1)
    w, h = max(1, min(w, width - x)), max(1, min(h, height - y))
    representative = kept[0]
    ordered = sorted(kept, key=lambda m: (m.frame_id, m.ref))
    return FusedElement(
        element_ref=representative.ref,
        type=representative.element.element_type,
        kind=representative.element.kind,
        normalized_bbox=(x / width, y / height, w / width, h / height),
        bbox=(x, y, w, h),
        source_frame_ids=tuple(m.frame_id for m in ordered),
        evidence_ref=tuple(m.ref for m in ordered),
        correlation_group=representative.element.source,
        confidence=confidence,
        uncertainty=1.0 - confidence,
        status=status,
        dangerous=any(m.element.dangerous for m in cluster.members),
    )
