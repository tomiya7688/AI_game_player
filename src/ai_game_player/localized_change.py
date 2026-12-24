"""操作前後の ChangeSnapshot を固定規則で比べ、局所要素の差分を返す。

設計書: doc/design/issue-684-localized-change.md
"""

from dataclasses import dataclass, replace
from enum import Enum
from math import hypot

from ai_game_player.candidate_identity import iou, valid_bbox
from ai_game_player.change_snapshot import (
    ChangeSnapshot,
    CoverageStatus,
    ElementSnapshot,
    ObservationRef,
    SnapshotStatus,
    TimingStatus,
)

# 要素（片側）と出力の上限件数。pair は 128*128=16384 で常に上限内になる
MAX_ELEMENTS = 128
MAX_CHANGES = 128
# 対応付けの初期工程値（認識精度の保証ではない）
MIN_IOU = 0.5
AMBIGUOUS_IOU_GAP = 0.05
AMBIGUOUS_DISTANCE_GAP = 1.0
# 閾値ちょうどの比較で浮動小数の誤差を吸収する幅
EPSILON = 1e-9
# 比較の前提として一致が必要な観測参照の項目
_SAME_REF_FIELDS = (
    "session_id",
    "target_id",
    "source_id",
    "source_generation",
    "action_generation",
    "clock_id",
    "coordinate_space",
    "width",
    "height",
)
# 要素が観測参照と食い違うことを示す理由
_UNTRUSTED_REASONS = frozenset(
    {"signature_mismatch", "coordinate_space_unknown", "dimension_mismatch"}
)


# {
#   "責務": {"ChangeKind": "局所差分の種類を示す"},
#   "フィールド": {"MOVED": "位置か大きさが変わった", "TEXT_CHANGED": "文字が変わった", "VALUE_CHANGED": "数値が変わった", "APPEARED": "現れた", "DISAPPEARED": "消えた", "SCENE_CHANGED": "場面が変わった", "UNOBSERVABLE": "観測が足りず確かめられない", "UNKNOWN": "対応が一意に決まらない"}
# }
class ChangeKind(str, Enum):
    MOVED = "MOVED"
    TEXT_CHANGED = "TEXT_CHANGED"
    VALUE_CHANGED = "VALUE_CHANGED"
    APPEARED = "APPEARED"
    DISAPPEARED = "DISAPPEARED"
    SCENE_CHANGED = "SCENE_CHANGED"
    UNOBSERVABLE = "UNOBSERVABLE"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"BatchStatus": "差分一式をどこまで信頼できるかを示す"},
#   "フィールド": {"COMPLETE": "比較できた範囲に欠けが無い", "PARTIAL": "一部を確かめられない", "UNKNOWN": "比較の結果全体を根拠にできない"}
# }
class BatchStatus(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"LocalizedChange": "局所差分1件を不変の値として保持する"},
#   "フィールド": {"kind": "差分の種類", "before_ref・after_ref": "前後の要素ID（無い側はNone）", "before_bbox・after_bbox": "前後の位置", "before_value・after_value": "前後の数値", "text_before・text_after": "前後の文字", "semantic_key": "意味キー", "evidence_refs": "根拠の参照", "confidence": "元の要素の確信度の小さい方", "reason": "判定の理由"}
# }
@dataclass(frozen=True, slots=True)
class LocalizedChange:
    kind: ChangeKind
    before_ref: str | None
    after_ref: str | None
    before_bbox: tuple[int, int, int, int] | None
    after_bbox: tuple[int, int, int, int] | None
    before_value: int | float | None
    after_value: int | float | None
    text_before: str | None
    text_after: str | None
    semantic_key: str | None
    evidence_refs: tuple[str, ...]
    confidence: float
    reason: str


# {
#   "責務": {"LocalizedChangeBatch": "1回の前後比較の結果を不変の値として保持する"},
#   "フィールド": {"before_observation_ref・after_observation_ref": "前後の観測参照", "changes": "差分の列。空でもstatusがCOMPLETEでなければ変化なしと読まない", "status": "全体の信頼度", "reasons": "不足と保留の理由"}
# }
@dataclass(frozen=True, slots=True)
class LocalizedChangeBatch:
    before_observation_ref: ObservationRef
    after_observation_ref: ObservationRef
    changes: tuple[LocalizedChange, ...]
    status: BatchStatus
    reasons: tuple[str, ...]


# {
#   "責務": {"compare": "前後のSnapshotを固定規則で比べて局所差分を返す"},
#   "処理": ["比較の前提を検査し、不成立なら差分なしのUNKNOWNを返す", "sceneが両側既知で異なればSCENE_CHANGEDだけを返す", "要素を正準順に並べて上限で切り、候補・競合・一対一対応の順に判定する", "不在を証明できない出現・消失はUNOBSERVABLEにし、上限とstatusを集約する"],
#   "引数": {"before": "操作前のSnapshot", "after": "操作後のSnapshot"},
#   "戻り値": {"LocalizedChangeBatch": "差分と信頼度"},
#   "エラー": {"引数がChangeSnapshotでない": "ValueError"}
# }
def compare(before: ChangeSnapshot, after: ChangeSnapshot) -> LocalizedChangeBatch:
    if not isinstance(before, ChangeSnapshot) or not isinstance(after, ChangeSnapshot):
        raise ValueError("before and after must be ChangeSnapshot")

    blockers = _precondition_reasons(before, after)
    if blockers:
        return _batch(before, after, (), BatchStatus.UNKNOWN, blockers)

    reasons = _input_reasons(before, after)
    scenes = (before.ref.scene_id, after.ref.scene_id)
    if None not in scenes and scenes[0] != scenes[1]:
        return _finish(before, after, [_scene_change(before, after)], reasons)
    if None in scenes:
        reasons.append("scene_unknown")

    over_capacity = (
        len(before.elements) > MAX_ELEMENTS or len(after.elements) > MAX_ELEMENTS
    )
    olds = sorted(before.elements, key=_canonical_key)[:MAX_ELEMENTS]
    news = sorted(after.elements, key=_canonical_key)[:MAX_ELEMENTS]
    matches, ambiguous_old, ambiguous_new = _associate(olds, news)

    # 不在の証明は、両Snapshotが完全で上限超過が無い時だけ可能
    provable = (
        not over_capacity
        and before.status is SnapshotStatus.COMPLETE
        and after.status is SnapshotStatus.COMPLETE
    )
    matched_new = set(matches.values())
    changes: list[LocalizedChange] = []
    for i, old in enumerate(olds):
        if i in ambiguous_old:
            changes.append(_one_sided(ChangeKind.UNKNOWN, before, old, True))
        elif i in matches:
            changes.extend(_diff(before, after, old, news[matches[i]]))
        else:
            proven = provable and _covered(after, old.bbox)
            kind = ChangeKind.DISAPPEARED if proven else ChangeKind.UNOBSERVABLE
            changes.append(_one_sided(kind, before, old, True))
    for j, new in enumerate(news):
        if j in ambiguous_new:
            changes.append(_one_sided(ChangeKind.UNKNOWN, after, new, False))
        elif j not in matched_new:
            proven = provable and _covered(before, new.bbox)
            kind = ChangeKind.APPEARED if proven else ChangeKind.UNOBSERVABLE
            changes.append(_one_sided(kind, after, new, False))

    if over_capacity or len(changes) > MAX_CHANGES:
        reasons.append("capacity")
        changes = [_withdraw_absence(change) for change in changes[:MAX_CHANGES]]
    if _state_scalars(before) != _state_scalars(after):
        reasons.append("state_scalars_not_compared")
    return _finish(before, after, changes, reasons)


# {
#   "責務": {"_precondition_reasons": "比較してはいけない組の理由を集める"},
#   "処理": ["観測参照の項目の不一致、時刻の未検証と逆行、同じframe、信頼できないSnapshotを調べる"],
#   "引数": {"before": "操作前", "after": "操作後"},
#   "戻り値": {"list[str]": "理由の列。空なら比較できる"}
# }
def _precondition_reasons(before: ChangeSnapshot, after: ChangeSnapshot) -> list[str]:
    old, new = before.ref, after.ref
    reasons = [
        f"ref_mismatch:{name}"
        for name in _SAME_REF_FIELDS
        if getattr(old, name) != getattr(new, name)
    ]
    if (
        old.timing_status is not TimingStatus.VERIFIED
        or new.timing_status is not TimingStatus.VERIFIED
    ):
        reasons.append("time_unverified")
    else:
        if new.captured_ns <= old.captured_ns:
            reasons.append("time_not_advanced")
        if new.frame_sequence <= old.frame_sequence:
            reasons.append("frame_order_invalid")
    if old.frame_id == new.frame_id:
        reasons.append("frame_not_advanced")
    if _UNTRUSTED_REASONS.intersection(before.reasons):
        reasons.append("before_untrusted")
    if _UNTRUSTED_REASONS.intersection(after.reasons):
        reasons.append("after_untrusted")
    return reasons


# {
#   "責務": {"_input_reasons": "入力Snapshotの不完全さを理由へ写す"},
#   "処理": ["COMPLETEでない側を before_partial・after_unknown などの形で残し、観測の打ち切りはcapacityで引き継ぐ"],
#   "引数": {"before": "操作前", "after": "操作後"},
#   "戻り値": {"list[str]": "理由の列"}
# }
def _input_reasons(before: ChangeSnapshot, after: ChangeSnapshot) -> list[str]:
    reasons = [
        f"{side}_{snapshot.status.value.lower()}"
        for side, snapshot in (("before", before), ("after", after))
        if snapshot.status is not SnapshotStatus.COMPLETE
    ]
    # 打ち切られた観測は、後段が対象の一意性を確定しないよう理由を引き継ぐ
    if "capacity" in before.reasons or "capacity" in after.reasons:
        reasons.append("capacity")
    return reasons


# {
#   "責務": {"_finish": "差分と理由からstatusを決めてBatchを作る"},
#   "処理": ["入力がUNKNOWNならUNKNOWN、理由か保留の差分があればPARTIAL、無ければCOMPLETEにする"],
#   "引数": {"before": "操作前", "after": "操作後", "changes": "差分", "reasons": "理由"},
#   "戻り値": {"LocalizedChangeBatch": "結果"}
# }
def _finish(
    before: ChangeSnapshot,
    after: ChangeSnapshot,
    changes: list[LocalizedChange],
    reasons: list[str],
) -> LocalizedChangeBatch:
    held = (ChangeKind.UNKNOWN, ChangeKind.UNOBSERVABLE)
    reasons = reasons + [c.reason for c in changes if c.kind in held]
    if SnapshotStatus.UNKNOWN in (before.status, after.status):
        status = BatchStatus.UNKNOWN
    elif reasons:
        status = BatchStatus.PARTIAL
    else:
        status = BatchStatus.COMPLETE
    return _batch(before, after, tuple(changes), status, reasons)


# {
#   "責務": {"_batch": "理由の重複を除いてBatchを組み立てる"},
#   "処理": ["初出の順で重複を除き、観測参照と一緒に格納する"],
#   "引数": {"before": "操作前", "after": "操作後", "changes": "差分の列", "status": "信頼度", "reasons": "理由"},
#   "戻り値": {"LocalizedChangeBatch": "結果"}
# }
def _batch(
    before: ChangeSnapshot,
    after: ChangeSnapshot,
    changes: tuple[LocalizedChange, ...],
    status: BatchStatus,
    reasons: list[str],
) -> LocalizedChangeBatch:
    return LocalizedChangeBatch(
        before.ref, after.ref, changes, status, tuple(dict.fromkeys(reasons))
    )


# {
#   "責務": {"_canonical_key": "入力順に依存しない要素の並べ順を作る"},
#   "処理": ["位置・型・種類・文字・意味キー・数値・確信度・出所・ID・相関グループを順に並べる"],
#   "引数": {"element": "要素"},
#   "戻り値": {"tuple": "比較できるキー"}
# }
def _canonical_key(element: ElementSnapshot) -> tuple:
    return (
        element.bbox,
        element.element_type,
        element.kind,
        element.text is None,
        element.text or "",
        element.semantic_key is None,
        element.semantic_key or "",
        element.value is None,
        element.value or 0,
        element.confidence,
        element.source,
        element.ref,
        element.correlation_group is None,
        element.correlation_group or "",
    )


# {
#   "責務": {"_normalize": "文字をcasefoldと空白の連結だけで正規化する"},
#   "処理": ["Noneは空文字にする"],
#   "引数": {"text": "文字"},
#   "戻り値": {"str": "正規化した文字"}
# }
def _normalize(text: str | None) -> str:
    return " ".join((text or "").casefold().split())


# {
#   "責務": {"_candidate": "2要素が対応の候補かを位置と文字の証拠で判定する"},
#   "処理": ["kindとelement_typeの一致を求め、IoUが閾値以上か、同じ文字で中心が近ければ候補にする。IDは使わない"],
#   "引数": {"old": "前の要素", "new": "後の要素"},
#   "戻り値": {"tuple[float, float] | None": "(IoU, 中心距離)。候補でなければNone"}
# }
def _candidate(
    old: ElementSnapshot, new: ElementSnapshot
) -> tuple[float, float] | None:
    if (old.kind, old.element_type) != (new.kind, new.element_type):
        return None
    if not valid_bbox(old.bbox) or not valid_bbox(new.bbox):
        return None
    overlap = iou(old.bbox, new.bbox)
    ax, ay, aw, ah = old.bbox
    bx, by, bw, bh = new.bbox
    distance = hypot(ax + aw / 2 - bx - bw / 2, ay + ah / 2 - by - bh / 2)
    if overlap >= MIN_IOU - EPSILON:
        return overlap, distance
    text = _normalize(old.text)
    near = distance <= min(aw, ah, bw, bh) / 4 + EPSILON
    if text and text == _normalize(new.text) and near:
        return overlap, distance
    return None


# {
#   "責務": {"_is_tied": "1要素の1位の候補と区別できない別の候補があるかを判定する"},
#   "処理": ["IoU降順・距離昇順の1位を選び、他の各候補とのIoU差が0.05以内かつ距離差が1px以内かを調べる"],
#   "引数": {"scores": "(IoU, 中心距離)の列"},
#   "戻り値": {"bool": "1位と区別できない候補があればTrue"}
# }
def _is_tied(scores: list[tuple[float, float]]) -> bool:
    ordered = sorted(scores, key=lambda score: (-score[0], score[1]))
    best_overlap, best_distance = ordered[0]
    return any(
        best_overlap - overlap <= AMBIGUOUS_IOU_GAP + EPSILON
        and abs(distance - best_distance) <= AMBIGUOUS_DISTANCE_GAP + EPSILON
        for overlap, distance in ordered[1:]
    )


# {
#   "責務": {"_associate": "候補を作り、競合成分を保留して残りを一対一に対応させる"},
#   "処理": ["候補を辺にした連結成分のうち、区別できない候補を持つ要素を含む成分を全て保留する", "残りはIoU降順・距離昇順・正準順のgreedyで対応させる"],
#   "引数": {"olds": "正準順の前の要素", "news": "正準順の後の要素"},
#   "戻り値": {"tuple": "(前の番号から後の番号への対応, 保留した前の番号, 保留した後の番号)"}
# }
def _associate(
    olds: list[ElementSnapshot], news: list[ElementSnapshot]
) -> tuple[dict[int, int], set[int], set[int]]:
    scores: dict[tuple[int, int], tuple[float, float]] = {}
    # 節点は(側, 番号)。側は0が前、1が後
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for i, old in enumerate(olds):
        for j, new in enumerate(news):
            score = _candidate(old, new)
            if score is not None:
                scores[i, j] = score
                edges.setdefault((0, i), []).append((1, j))
                edges.setdefault((1, j), []).append((0, i))

    tied = [
        node
        for node, others in edges.items()
        if _is_tied(
            [
                scores[(node[1], other[1]) if node[0] == 0 else (other[1], node[1])]
                for other in others
            ]
        )
    ]
    # 区別できない要素から辿れる成分全体を保留にする
    held: set[tuple[int, int]] = set()
    stack = tied
    while stack:
        node = stack.pop()
        if node not in held:
            held.add(node)
            stack.extend(edges[node])
    ambiguous_old = {index for side, index in held if side == 0}
    ambiguous_new = {index for side, index in held if side == 1}

    matches: dict[int, int] = {}
    used_new: set[int] = set()
    for (i, j), _ in sorted(
        scores.items(), key=lambda item: (-item[1][0], item[1][1], item[0])
    ):
        if i not in ambiguous_old and i not in matches and j not in used_new:
            matches[i] = j
            used_new.add(j)
    return matches, ambiguous_old, ambiguous_new


# {
#   "責務": {"_evidence": "要素の根拠参照を#683と同じ書式で作る"},
#   "処理": ["frame_idと要素IDを連結する"],
#   "引数": {"snapshot": "観測", "element": "要素"},
#   "戻り値": {"str": "根拠参照"}
# }
def _evidence(snapshot: ChangeSnapshot, element: ElementSnapshot) -> str:
    return f"{snapshot.ref.frame_id}:element:{element.ref}"


# {
#   "責務": {"_diff": "対応した1組から差分を作る"},
#   "処理": ["位置・文字・数値の順に比べる。片側だけ欠けた文字や数値は変化と断定せずUNOBSERVABLEにする"],
#   "引数": {"before": "操作前", "after": "操作後", "old": "前の要素", "new": "後の要素"},
#   "戻り値": {"list[LocalizedChange]": "差分。変化が無ければ空"}
# }
def _diff(
    before: ChangeSnapshot,
    after: ChangeSnapshot,
    old: ElementSnapshot,
    new: ElementSnapshot,
) -> list[LocalizedChange]:
    found: list[tuple[ChangeKind, str]] = []
    if old.bbox != new.bbox:
        found.append((ChangeKind.MOVED, "bbox_differs"))
    if (old.text is None) != (new.text is None):
        found.append((ChangeKind.UNOBSERVABLE, "text_unobserved"))
    elif _normalize(old.text) != _normalize(new.text):
        found.append((ChangeKind.TEXT_CHANGED, "text_differs"))
    if old.value != new.value or (
        old.value is not None and old.semantic_key != new.semantic_key
    ):
        # 値と意味キーが両方一致すれば変化なし。異なる値は意味キーが揃う時だけ比べる
        same_key = old.semantic_key is not None and old.semantic_key == new.semantic_key
        if not same_key or old.value is None or new.value is None:
            found.append((ChangeKind.UNOBSERVABLE, "value_unobserved"))
        else:
            found.append((ChangeKind.VALUE_CHANGED, "value_differs"))
    return [
        LocalizedChange(
            kind=kind,
            before_ref=old.ref,
            after_ref=new.ref,
            before_bbox=old.bbox,
            after_bbox=new.bbox,
            before_value=old.value,
            after_value=new.value,
            text_before=old.text,
            text_after=new.text,
            semantic_key=old.semantic_key
            if old.semantic_key == new.semantic_key
            else None,
            evidence_refs=(_evidence(before, old), _evidence(after, new)),
            confidence=min(old.confidence, new.confidence),
            reason=reason,
        )
        for kind, reason in found
    ]


# {
#   "責務": {"_one_sided": "片側の要素だけを持つ差分を作る"},
#   "処理": ["前の側か後の側の項目だけを埋め、種類に応じた理由を付ける"],
#   "引数": {"kind": "差分の種類", "snapshot": "要素を持つ観測", "element": "要素", "is_before": "前の側ならTrue"},
#   "戻り値": {"LocalizedChange": "差分"}
# }
def _one_sided(
    kind: ChangeKind,
    snapshot: ChangeSnapshot,
    element: ElementSnapshot,
    is_before: bool,
) -> LocalizedChange:
    reason = {
        ChangeKind.UNKNOWN: "ambiguous_association",
        ChangeKind.UNOBSERVABLE: "absence_unproven",
        ChangeKind.APPEARED: "absent_in_before",
        ChangeKind.DISAPPEARED: "absent_in_after",
    }[kind]
    old = element if is_before else None
    new = None if is_before else element
    return LocalizedChange(
        kind=kind,
        before_ref=old.ref if old else None,
        after_ref=new.ref if new else None,
        before_bbox=old.bbox if old else None,
        after_bbox=new.bbox if new else None,
        before_value=old.value if old else None,
        after_value=new.value if new else None,
        text_before=old.text if old else None,
        text_after=new.text if new else None,
        semantic_key=element.semantic_key,
        evidence_refs=(_evidence(snapshot, element),),
        confidence=element.confidence,
        reason=reason,
    )


# {
#   "責務": {"_scene_change": "場面の変化を表す差分を作る"},
#   "処理": ["要素の項目は持たず、前後のframe_idを根拠にする。場面IDはhostが決める値のため確信度は1にする"],
#   "引数": {"before": "操作前", "after": "操作後"},
#   "戻り値": {"LocalizedChange": "SCENE_CHANGEDの差分"}
# }
def _scene_change(before: ChangeSnapshot, after: ChangeSnapshot) -> LocalizedChange:
    return LocalizedChange(
        kind=ChangeKind.SCENE_CHANGED,
        before_ref=None,
        after_ref=None,
        before_bbox=None,
        after_bbox=None,
        before_value=None,
        after_value=None,
        text_before=None,
        text_after=None,
        semantic_key=None,
        evidence_refs=(before.ref.frame_id, after.ref.frame_id),
        confidence=1.0,
        reason="scene_id_differs",
    )


# {
#   "責務": {"_covered": "範囲1件が対象の矩形を完全に確認しているかを判定する"},
#   "処理": ["COMPLETEのCoverageRecordのどれか1件が矩形を含むかを調べる。和集合では判定しない"],
#   "引数": {"snapshot": "要素が無い側の観測", "bbox": "対象の矩形"},
#   "戻り値": {"bool": "含まれればTrue"}
# }
def _covered(snapshot: ChangeSnapshot, bbox: tuple[int, int, int, int]) -> bool:
    x, y, w, h = bbox
    return any(
        record.status is CoverageStatus.COMPLETE
        and record.bbox[0] <= x
        and record.bbox[1] <= y
        and x + w <= record.bbox[0] + record.bbox[2]
        and y + h <= record.bbox[1] + record.bbox[3]
        for record in snapshot.coverage
    )


# {
#   "責務": {"_withdraw_absence": "上限超過の時に出現と消失の断定を取り下げる"},
#   "処理": ["APPEAREDとDISAPPEAREDをUNOBSERVABLEにし、他はそのまま返す"],
#   "引数": {"change": "差分"},
#   "戻り値": {"LocalizedChange": "取り下げ後の差分"}
# }
def _withdraw_absence(change: LocalizedChange) -> LocalizedChange:
    if change.kind not in (ChangeKind.APPEARED, ChangeKind.DISAPPEARED):
        return change
    return replace(change, kind=ChangeKind.UNOBSERVABLE, reason="absence_unproven")


# {
#   "責務": {"_state_scalars": "要素に紐づかない状態の数値を比較用に取り出す"},
#   "処理": ["element_refの無い数値を(キー, 値)の集合にする"],
#   "引数": {"snapshot": "観測"},
#   "戻り値": {"set": "(キー, 値)の集合"}
# }
def _state_scalars(snapshot: ChangeSnapshot) -> set[tuple[str, int | float]]:
    return {(s.key, s.value) for s in snapshot.scalars if s.element_ref is None}
