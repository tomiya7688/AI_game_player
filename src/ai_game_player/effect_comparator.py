"""操作前に固定した予測と、操作後の意味付き差分を6状態の決定表で比べる。

予測の生成・実入力・因果の判定・Runtimeは扱わない。根拠が足りない時は UNKNOWN のまま返す。
設計書: doc/design/issue-686-effect-comparator.md
"""

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
from math import isfinite
from typing import Any

from ai_game_player.change_snapshot import (
    ChangeSnapshot,
    ObservationRef,
    SnapshotStatus,
    TimingStatus,
)
from ai_game_player.execution_receipt import ExecutionReceipt
from ai_game_player.expected_effect import (
    ExpectedEffectSnapshot,
    ExpectedOperation,
    ExpectedPredicate,
    ExpectedStatus,
)
from ai_game_player.localized_change import BatchStatus
from ai_game_player.semantic_change import (
    ObservedField,
    SemanticChangeBatch,
    SemanticDelta,
)

# 差分の候補と後の要素の上限件数
MAX_ACTUAL = 128
# 述語・全体の理由
REASON_AMBIGUOUS = "ambiguous"
REASON_UNOBSERVABLE = "unobservable"
REASON_CAPACITY = "capacity"
# 後の観測が要素を捨てた事を示す理由。残った1件だけでは対象を一意にできない
_DROPPED_ELEMENTS = frozenset(
    {"element_invalid", "elements_invalid", "text_too_long", "ref_collision"}
)
# 差分にも変化の無い要素にも現れない組の理由
_UNLISTED_PAIRS = frozenset({"key_conflict", "unit_conflict", "key_too_long"})
# 対象が矛盾している差分の理由
_AMBIGUOUS_DELTAS = frozenset(
    {"ambiguous_association", "key_conflict", "unit_conflict"}
)
# 値や出現・消失の根拠にしてよい差分の理由。ここに無い理由は読まない
_TRUSTED_DELTAS = frozenset(
    {
        "numeric_delta",
        "text_changed",
        "moved_only",
        "appeared",
        "disappeared",
        "dialog_opened",
        "dialog_closed",
        "menu_opened",
        "menu_closed",
        "role_unknown",
        "scene_changed",
    }
)
# 前後の観測で一致が必要な項目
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


# {
#   "責務": {"Truth": "述語と分岐の成否を3値で表す"},
#   "フィールド": {"TRUE": "成立", "FALSE": "観測した値が条件と違う", "UNKNOWN": "判定できない（FALSEにしない）"}
# }
class Truth(str, Enum):
    TRUE = "TRUE"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"EffectStatus": "期待と実結果の比較の6状態を表す"},
#   "フィールド": {"MATCH": "予測の分岐が1つ一致", "PARTIAL": "一部の条件だけ確認できた", "CONTRADICTED": "全分岐が否定された", "UNRELATED_CHANGE": "対象は見えず無関係の変化がある", "UNOBSERVABLE": "観測できない", "UNKNOWN": "照合できない、または対象が曖昧"}
# }
class EffectStatus(str, Enum):
    MATCH = "MATCH"
    PARTIAL = "PARTIAL"
    CONTRADICTED = "CONTRADICTED"
    UNRELATED_CHANGE = "UNRELATED_CHANGE"
    UNOBSERVABLE = "UNOBSERVABLE"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"PredicateResult": "述語1件の判定と根拠を不変の値として保持する"},
#   "フィールド": {"id": "述語ID", "truth": "成否", "status": "述語の状態", "expected": "予測の述語", "actual": "(前の値, 後の値)かNone", "evidence_refs": "根拠の参照", "reason": "UNKNOWNの理由。それ以外は空文字"}
# }
@dataclass(frozen=True, slots=True)
class PredicateResult:
    id: str
    truth: Truth
    status: EffectStatus
    expected: ExpectedPredicate
    actual: tuple[Any, ...] | None
    evidence_refs: tuple[str, ...]
    reason: str


# {
#   "責務": {"BranchResult": "予測の分岐1件の成否を述語IDの内訳と共に保持する"},
#   "フィールド": {"branch_id": "分岐ID", "truth": "分岐内ANDの結果", "matched_ids": "成立した述語", "contradicted_ids": "否定された述語", "unobserved_ids": "観測できない述語", "ambiguous_ids": "対象が曖昧な述語"}
# }
@dataclass(frozen=True, slots=True)
class BranchResult:
    branch_id: str
    truth: Truth
    matched_ids: tuple[str, ...]
    contradicted_ids: tuple[str, ...]
    unobserved_ids: tuple[str, ...]
    ambiguous_ids: tuple[str, ...]


# {
#   "責務": {"EffectComparisonBatch": "1回の比較結果を不変の値として保持する。因果や成功の証明ではない"},
#   "フィールド": {"status": "全体の状態", "items": "述語ごとの結果", "branches": "分岐ごとの結果", "matched_branch_ids": "成立した分岐", "unexpected_changes": "予測で説明できない差分", "expected_digest": "予測の内容のdigest", "before_ref・after_ref": "前後の観測参照", "reasons": "照合の不成立や不足の理由"}
# }
@dataclass(frozen=True, slots=True)
class EffectComparisonBatch:
    status: EffectStatus
    items: tuple[PredicateResult, ...]
    branches: tuple[BranchResult, ...]
    matched_branch_ids: tuple[str, ...]
    unexpected_changes: tuple[SemanticDelta, ...]
    expected_digest: str
    before_ref: ObservationRef
    after_ref: ObservationRef
    reasons: tuple[str, ...]


# {
#   "責務": {"_Judged": "述語の判定と、根拠に使った差分の位置を保持する"},
#   "フィールド": {"result": "述語の結果", "delta_indexes": "候補になった差分の番号", "seen": "対象の観測があった、または無関係と言えない差分があったか"}
# }
@dataclass(frozen=True, slots=True)
class _Judged:
    result: PredicateResult
    delta_indexes: frozenset[int]
    seen: bool


# {
#   "責務": {"compare": "固定した予測と実結果を照合し、決定表で状態を返す"},
#   "処理": ["host入力の型と数値を検査する", "受領記録・世代・時刻・期限を照合し、不成立なら値を比べずUNKNOWNにする", "述語ごとに対象を選んで判定し、分岐内AND・分岐間ORで全体の状態を決める", "予測で説明できない差分を残す"],
#   "引数": {"expected": "操作前に固定した予測", "actual": "#645の意味付き差分", "after": "操作後の観測", "receipt": "実行の受領記録", "now_ns": "観測と同じ時計の現在時刻"},
#   "戻り値": {"EffectComparisonBatch": "比較結果"},
#   "エラー": {"型の不正・NaN・無限大": "ValueError"}
# }
def compare(
    expected: ExpectedEffectSnapshot,
    actual: SemanticChangeBatch,
    *,
    after: ChangeSnapshot,
    receipt: ExecutionReceipt,
    now_ns: int,
) -> EffectComparisonBatch:
    _check_inputs(expected, actual, after, receipt, now_ns)

    blockers = _gate_reasons(expected, actual, after, receipt, now_ns)
    if blockers:
        return _blocked(expected, after, blockers)

    hold = _global_hold(actual, after)
    judged = {
        predicate.id: _judge(predicate, actual, after, hold)
        for predicate in expected.predicates
    }
    branches = tuple(
        _branch(branch.branch_id, branch.predicate_ids, judged)
        for branch in expected.branches
    )
    matched = tuple(b.branch_id for b in branches if b.truth is Truth.TRUE)
    unexpected = _unexpected(expected, actual, judged, matched)
    status = _status(branches, judged, unexpected, actual)
    reasons = [item.reason for item in actual.unresolved_requests]
    if hold:
        reasons.append(hold)
    return EffectComparisonBatch(
        status=status,
        items=tuple(judged[p.id].result for p in expected.predicates),
        branches=branches,
        matched_branch_ids=matched,
        unexpected_changes=unexpected,
        expected_digest=expected.content_digest,
        before_ref=expected.before,
        after_ref=after.ref,
        reasons=tuple(sorted(set(reasons))),
    )


# {
#   "責務": {"_check_inputs": "host入力の型と数値を検査する"},
#   "処理": ["引数の型と列挙値とタプルを確かめ、数値専用の欄の文字を拒否し、差分と変化の無い要素の数値がboolやNaNや無限大でないことを確かめる"],
#   "引数": {"expected": "予測", "actual": "差分", "after": "操作後", "receipt": "受領記録", "now_ns": "現在時刻"},
#   "戻り値": [],
#   "エラー": {"不正": "ValueError"}
# }
def _check_inputs(
    expected: Any, actual: Any, after: Any, receipt: Any, now_ns: Any
) -> None:
    for name, value, kind in (
        ("expected", expected, ExpectedEffectSnapshot),
        ("actual", actual, SemanticChangeBatch),
        ("after", after, ChangeSnapshot),
        ("receipt", receipt, ExecutionReceipt),
    ):
        if not isinstance(value, kind):
            raise ValueError(f"{name} must be {kind.__name__}")
    if type(now_ns) is not int or now_ns < 0:
        raise ValueError("now_ns must be a non-negative integer")
    if not all(isinstance(item, SemanticDelta) for item in actual.deltas):
        raise ValueError("actual.deltas must contain SemanticDelta items")
    if not all(isinstance(item, ObservedField) for item in actual.observed_fields):
        raise ValueError("actual.observed_fields must contain ObservedField items")
    if not isinstance(actual.status, BatchStatus) or not isinstance(
        after.status, SnapshotStatus
    ):
        raise ValueError("actual.status and after.status must be enum values")
    for name in ("deltas", "observed_fields", "unresolved_requests"):
        if type(getattr(actual, name)) is not tuple:
            raise ValueError(f"actual.{name} must be a tuple")
    for delta in actual.deltas:
        if type(delta.reason) is not str or type(delta.change_refs) is not tuple:
            raise ValueError("delta reason and change_refs have invalid types")
    numbers = [f.value for f in actual.observed_fields]
    numbers.extend(delta.delta for delta in actual.deltas)
    values = list(numbers)
    for delta in actual.deltas:
        values.extend((delta.before_value, delta.after_value))
    if any(isinstance(value, str) for value in numbers):
        raise ValueError("actual delta and field value must be numbers or None")
    for value in values:
        if isinstance(value, bool) or not isinstance(
            value, (int, float, str, type(None))
        ):
            raise ValueError("actual values must be numbers, text or None")
        if isinstance(value, float) and not isfinite(value):
            raise ValueError("actual values must be finite")


# {
#   "責務": {"_gate_reasons": "値を比べてはいけない理由を全て集める"},
#   "処理": ["受領記録と予測の対応、観測参照の一致、時刻の検証と順序、予測の状態と期限を調べる"],
#   "引数": {"expected": "予測", "actual": "差分", "after": "操作後", "receipt": "受領記録", "now_ns": "現在時刻"},
#   "戻り値": {"list[str]": "理由の列。空なら比較できる"}
# }
def _gate_reasons(
    expected: ExpectedEffectSnapshot,
    actual: SemanticChangeBatch,
    after: ChangeSnapshot,
    receipt: ExecutionReceipt,
    now_ns: int,
) -> list[str]:
    before, new = expected.before, after.ref
    reasons: list[str] = []
    if (
        receipt.execution_status != "executed"
        or receipt.input_dispatch_started is not True
    ):
        reasons.append("receipt_not_executed")
    for name, wanted in (
        ("snapshot_id", expected.snapshot_id),
        ("action_id", expected.action_id),
        ("action_generation", before.action_generation),
        ("screen_id", before.screen_id),
        ("state_signature", before.state_signature),
    ):
        if getattr(receipt, name) != wanted:
            reasons.append(f"receipt_mismatch:{name}")
    if actual.before_observation_ref != before:
        reasons.append("ref_mismatch:before")
    if actual.after_observation_ref != new:
        reasons.append("ref_mismatch:after")
    reasons.extend(
        f"ref_mismatch:{name}"
        for name in _SAME_REF_FIELDS
        if getattr(before, name) != getattr(new, name)
    )
    if (
        before.timing_status is not TimingStatus.VERIFIED
        or new.timing_status is not TimingStatus.VERIFIED
    ):
        reasons.append("time_unverified")
    elif (
        before.captured_ns is not None
        and new.captured_ns is not None
        and before.frame_sequence is not None
        and new.frame_sequence is not None
    ):
        # VERIFIEDは時刻と順序が揃う事をObservationRefが保証する
        if new.captured_ns <= before.captured_ns:
            reasons.append("time_not_advanced")
        if new.frame_sequence <= before.frame_sequence:
            reasons.append("frame_order_invalid")
        if new.captured_ns < expected.created_ns:
            reasons.append("after_captured_before_freeze")
    if before.frame_id == new.frame_id:
        reasons.append("frame_not_advanced")
    if expected.status is not ExpectedStatus.SPECIFIED:
        reasons.append("expected_unknown")
    if now_ns >= expected.deadline_ns:
        reasons.append("deadline_passed")
    return reasons


# {
#   "責務": {"_blocked": "照合が不成立の時の結果を作る"},
#   "処理": ["値を比べず、全述語と全分岐をUNKNOWNにする"],
#   "引数": {"expected": "予測", "after": "操作後", "reasons": "不成立の理由"},
#   "戻り値": {"EffectComparisonBatch": "statusがUNKNOWNの結果"}
# }
def _blocked(
    expected: ExpectedEffectSnapshot, after: ChangeSnapshot, reasons: list[str]
) -> EffectComparisonBatch:
    items = tuple(
        PredicateResult(
            p.id, Truth.UNKNOWN, EffectStatus.UNKNOWN, p, None, (), reasons[0]
        )
        for p in expected.predicates
    )
    branches = tuple(
        BranchResult(b.branch_id, Truth.UNKNOWN, (), (), b.predicate_ids, ())
        for b in expected.branches
    )
    return EffectComparisonBatch(
        EffectStatus.UNKNOWN,
        items,
        branches,
        (),
        (),
        expected.content_digest,
        expected.before,
        after.ref,
        tuple(reasons),
    )


# {
#   "責務": {"_global_hold": "どの述語も対象を選べない共通の理由を返す"},
#   "処理": ["容量超過や打ち切りは容量の理由、差分か後の観測がUNKNOWNか要素の欠落があれば観測不能にする"],
#   "引数": {"actual": "差分", "after": "操作後"},
#   "戻り値": {"str": "理由。無ければ空文字"}
# }
def _global_hold(actual: SemanticChangeBatch, after: ChangeSnapshot) -> str:
    if (
        any(item.reason == REASON_CAPACITY for item in actual.unresolved_requests)
        or REASON_CAPACITY in after.reasons
        or len(actual.deltas) + len(actual.observed_fields) > MAX_ACTUAL
        or len(after.elements) > MAX_ACTUAL
    ):
        return REASON_CAPACITY
    if (
        actual.status is BatchStatus.UNKNOWN
        or after.status is SnapshotStatus.UNKNOWN
        or _DROPPED_ELEMENTS.intersection(after.reasons)
    ):
        return REASON_UNOBSERVABLE
    return ""


# {
#   "責務": {"_judge": "述語1件の対象を選び、成否を判定する"},
#   "処理": ["共通の保留を先に適用し、場面の述語を分ける", "差分と変化の無い要素の全候補を集め、一意な1件だけを値の判定へ渡す"],
#   "引数": {"predicate": "述語", "actual": "差分", "after": "操作後", "hold": "共通の保留理由"},
#   "戻り値": {"_Judged": "判定と根拠"}
# }
def _judge(
    predicate: ExpectedPredicate,
    actual: SemanticChangeBatch,
    after: ChangeSnapshot,
    hold: str,
) -> _Judged:
    if hold:
        # 対象を選んでいないので、差分が無関係だとは言えない
        return _judged(predicate, None, hold, seen=True)
    if predicate.operation is ExpectedOperation.TRANSITION:
        return _judge_transition(predicate, actual)

    ref, key = predicate.element_ref, predicate.semantic_key
    deltas: list[int] = []
    fields: list[ObservedField] = []
    unclear = False
    # 後の要素へ結び付かない差分（消失など）は、対象と無関係だと言えない
    unbound = False
    for index, delta in enumerate(actual.deltas):
        matched_key = key is None or _delta_has_key(delta, key)
        if ref is not None:
            refs = _after_refs(delta, after)
            if ref not in refs:
                unbound = unbound or (matched_key and not refs)
                continue
            # 同じ要素なのに別の意味キーは、矛盾した根拠なので確定しない
            unclear = unclear or len(refs) > 1
            unclear = unclear or (not matched_key and delta.semantic_key is not None)
        if matched_key:
            deltas.append(index)
    for item in actual.observed_fields:
        matched_key = key is None or item.semantic_key == key
        if ref is not None:
            if item.before_ref != ref:
                # 後のIDだけが一致するのはIDの振り直しで、対象を確定できない
                unclear = unclear or (matched_key and item.after_ref == ref)
                continue
            unclear = unclear or (not matched_key and item.semantic_key is not None)
        if matched_key:
            fields.append(item)

    if ref is None:
        unclear = unclear or sum(e.semantic_key == key for e in after.elements) > 1
    count = len(deltas) + len(fields)
    # 一覧に現れない矛盾した組は、同じ対象の別の根拠かもしれない
    unlisted = any(
        r.reason in _UNLISTED_PAIRS and not r.change_refs
        for r in actual.unresolved_requests
    )
    unclear = unclear or (unlisted and ref is None and count > 0)
    unbound = unbound or unlisted
    if unclear or count > 1:
        return _judged(predicate, None, REASON_AMBIGUOUS, deltas, count > 0)
    if not count:
        return _judged(predicate, None, REASON_UNOBSERVABLE, seen=unbound)
    if fields:
        return _judge_field(predicate, fields[0])
    return _judge_delta(predicate, actual.deltas[deltas[0]], deltas)


# {
#   "責務": {"_delta_has_key": "差分が指定の意味キーの対象かを判定する"},
#   "処理": ["正規キーの一致を見る。キーを失った矛盾の差分は代替候補も見る"],
#   "引数": {"delta": "差分", "key": "意味キー"},
#   "戻り値": {"bool": "対象ならTrue"}
# }
def _delta_has_key(delta: SemanticDelta, key: str) -> bool:
    if delta.semantic_key == key:
        return True
    return delta.reason == "key_conflict" and key in delta.alternatives


# {
#   "責務": {"_after_refs": "差分の後の位置と完全に一致する後の要素のIDを返す"},
#   "処理": ["位置の近さは使わない。後の位置が無い差分は空にする"],
#   "引数": {"delta": "差分", "after": "操作後"},
#   "戻り値": {"list[str]": "要素IDの列"}
# }
def _after_refs(delta: SemanticDelta, after: ChangeSnapshot) -> list[str]:
    if delta.after_bbox is None:
        return []
    return [e.ref for e in after.elements if e.bbox == delta.after_bbox]


# {
#   "責務": {"_judged": "判定結果と根拠をまとめる"},
#   "処理": ["成否から述語の状態を決める。UNKNOWNは曖昧ならUNKNOWN、他はUNOBSERVABLEにする"],
#   "引数": {"predicate": "述語", "truth": "成否。NoneはUNKNOWN", "reason": "UNKNOWNの理由", "deltas": "候補の差分番号", "seen": "候補があったか", "actual": "前後の値", "evidence": "根拠の参照"},
#   "戻り値": {"_Judged": "判定と根拠"}
# }
def _judged(
    predicate: ExpectedPredicate,
    truth: Truth | None,
    reason: str = "",
    deltas: list[int] | None = None,
    seen: bool = False,
    actual: tuple[Any, ...] | None = None,
    evidence: tuple[str, ...] = (),
) -> _Judged:
    resolved = Truth.UNKNOWN if truth is None else truth
    if resolved is Truth.TRUE:
        status = EffectStatus.MATCH
    elif resolved is Truth.FALSE:
        status = EffectStatus.CONTRADICTED
    elif reason == REASON_AMBIGUOUS:
        status = EffectStatus.UNKNOWN
    else:
        status = EffectStatus.UNOBSERVABLE
    result = PredicateResult(
        predicate.id, resolved, status, predicate, actual, evidence, reason
    )
    return _Judged(result, frozenset(deltas or ()), seen)


# {
#   "責務": {"_truth": "条件の真偽を3値へ写す"},
#   "処理": ["真ならTRUE、偽ならFALSEにする"],
#   "引数": {"condition": "観測値と条件の比較結果"},
#   "戻り値": {"Truth": "成否"}
# }
def _truth(condition: bool) -> Truth:
    return Truth.TRUE if condition else Truth.FALSE


# {
#   "責務": {"_judge_transition": "場面の変化を観測参照の場面IDで判定する"},
#   "処理": ["両方の場面IDが分かる時だけ比べる。要素の指定がある述語は判定しない"],
#   "引数": {"predicate": "TRANSITIONの述語", "actual": "差分"},
#   "戻り値": {"_Judged": "判定と根拠"}
# }
def _judge_transition(
    predicate: ExpectedPredicate, actual: SemanticChangeBatch
) -> _Judged:
    old, new = actual.before_observation_ref, actual.after_observation_ref
    scenes = (old.scene_id, new.scene_id)
    if predicate.element_ref is not None or None in scenes:
        return _judged(predicate, None, REASON_UNOBSERVABLE)
    indexes = [
        i for i, delta in enumerate(actual.deltas) if delta.reason == "scene_changed"
    ]
    return _judged(
        predicate,
        _truth(scenes[0] != scenes[1]),
        deltas=indexes,
        seen=True,
        actual=scenes,
        evidence=(old.frame_id, new.frame_id),
    )


# {
#   "責務": {"_judge_field": "変化の無い可視要素を根拠に述語を判定する"},
#   "処理": ["出現と消失は否定し、数値は前後同じ、文字は後の値だけとして比べる。文字だけの不変は判定しない。単位は分からないので単位の指定があれば判定しない"],
#   "引数": {"predicate": "述語", "item": "変化の無い要素"},
#   "戻り値": {"_Judged": "判定と根拠"}
# }
def _judge_field(predicate: ExpectedPredicate, item: ObservedField) -> _Judged:
    operation = predicate.operation
    value: Any = item.value
    if operation is ExpectedOperation.EQUALS and isinstance(predicate.value, str):
        value = item.text
    elif operation is ExpectedOperation.UNCHANGED and value is None:
        # 上流は大文字小文字と空白の違いを同じ組にするため、文字の不変は証明できない
        value = item.text

    truth: Truth | None = None
    if operation in (ExpectedOperation.APPEAR, ExpectedOperation.DISAPPEAR):
        truth = Truth.FALSE
    elif predicate.unit is None and value is not None:
        if operation is ExpectedOperation.EQUALS:
            truth = _equals(predicate, value)
        elif operation is ExpectedOperation.UNCHANGED:
            truth = Truth.TRUE if item.value is not None else None
        elif item.value is not None:
            # 差0は増加にも減少にも一致しない
            truth = Truth.FALSE
    return _judged(
        predicate,
        truth,
        "" if truth else REASON_UNOBSERVABLE,
        # 値も文字も読めない要素は、期待対象を観測した事にしない
        seen=truth is not None or value is not None,
        # 文字は後の値だけが分かる。前の文字は作らない
        actual=(None if isinstance(value, str) else value, value),
        evidence=(f"observed:{item.before_ref}:{item.after_ref}",),
    )


# {
#   "責務": {"_judge_delta": "一意な差分1件を根拠に述語を判定する"},
#   "処理": ["保留の差分は読まず理由を残す", "出現と消失は片側の位置で判定し、値の述語は単位と値の有無を確かめて比べる"],
#   "引数": {"predicate": "述語", "delta": "差分", "indexes": "差分の番号"},
#   "戻り値": {"_Judged": "判定と根拠"}
# }
def _judge_delta(
    predicate: ExpectedPredicate, delta: SemanticDelta, indexes: list[int]
) -> _Judged:
    truth: Truth | None = None
    reason = REASON_UNOBSERVABLE
    appeared = delta.before_bbox is None and delta.after_bbox is not None
    disappeared = delta.before_bbox is not None and delta.after_bbox is None
    operation = predicate.operation
    if delta.reason in _AMBIGUOUS_DELTAS:
        reason = REASON_AMBIGUOUS
    elif delta.reason in _TRUSTED_DELTAS:
        if operation is ExpectedOperation.APPEAR:
            truth = _truth(appeared)
        elif operation is ExpectedOperation.DISAPPEAR:
            truth = _truth(disappeared)
        elif not appeared and not disappeared:
            if predicate.unit is not None and delta.unit != predicate.unit:
                if delta.unit is not None:
                    reason = REASON_AMBIGUOUS
            else:
                truth = _compare_values(predicate, delta)
    return _judged(
        predicate,
        truth,
        "" if truth else reason,
        indexes,
        True,
        (delta.before_value, delta.after_value),
        delta.change_refs,
    )


# {
#   "責務": {"_compare_values": "前後にある差分の値を述語の条件と比べる"},
#   "処理": ["数値の差は数値の差分からだけ読み、文字は文字の差分からだけ読む"],
#   "引数": {"predicate": "値の述語", "delta": "前後にある信頼できる差分"},
#   "戻り値": {"Truth | None": "成否。読めなければNone"}
# }
def _compare_values(predicate: ExpectedPredicate, delta: SemanticDelta) -> Truth | None:
    operation = predicate.operation
    difference = _difference(delta) if delta.reason == "numeric_delta" else None
    textual = delta.reason == "text_changed" and isinstance(delta.after_value, str)
    if operation is ExpectedOperation.EQUALS:
        if isinstance(predicate.value, str):
            return _equals(predicate, delta.after_value) if textual else None
        return None if difference is None else _equals(predicate, delta.after_value)
    if operation is ExpectedOperation.UNCHANGED and textual:
        return Truth.FALSE
    if difference is None:
        return None
    if operation is ExpectedOperation.UNCHANGED:
        return _truth(abs(difference) <= predicate.abs_tolerance)
    signed = difference if operation is ExpectedOperation.INCREASE else -difference
    return _truth(signed > 0 and predicate.low <= signed <= predicate.high)


# {
#   "責務": {"_equals": "観測値が予測の値と一致するかを判定する"},
#   "処理": ["文字は完全一致、数値は丸め無しの絶対差が許容差以下。型が違う値は判定しない"],
#   "引数": {"predicate": "EQUALSの述語", "value": "観測値"},
#   "戻り値": {"Truth | None": "成否。比べられなければNone"}
# }
def _equals(predicate: ExpectedPredicate, value: Any) -> Truth | None:
    if isinstance(predicate.value, str):
        return _truth(value == predicate.value) if isinstance(value, str) else None
    if not isinstance(value, (int, float)):
        return None
    # intとfloatの混在をfloatへ丸めないよう、有理数で比べる
    gap = Fraction(value) - Fraction(predicate.value)
    return _truth(abs(gap) <= predicate.abs_tolerance)


# {
#   "責務": {"_difference": "数値の差分の前後値から丸め無しの差を求める"},
#   "処理": ["上流の丸めを含むdeltaは使わず、前後の値を有理数にして引く"],
#   "引数": {"delta": "数値の差分"},
#   "戻り値": {"Fraction | None": "差。前後の数値が無ければNone"}
# }
def _difference(delta: SemanticDelta) -> Fraction | None:
    old, new = delta.before_value, delta.after_value
    if not isinstance(old, (int, float)) or not isinstance(new, (int, float)):
        return None
    return Fraction(new) - Fraction(old)


# {
#   "責務": {"_branch": "分岐内の述語をANDでまとめる"},
#   "処理": ["1つでもFALSEならFALSE、全てTRUEならTRUE、他はUNKNOWN。内訳のIDを分類する"],
#   "引数": {"branch_id": "分岐ID", "predicate_ids": "分岐の述語ID", "judged": "述語IDごとの判定"},
#   "戻り値": {"BranchResult": "分岐の結果"}
# }
def _branch(
    branch_id: str, predicate_ids: tuple[str, ...], judged: dict[str, _Judged]
) -> BranchResult:
    matched: list[str] = []
    contradicted: list[str] = []
    unobserved: list[str] = []
    ambiguous: list[str] = []
    for predicate_id in predicate_ids:
        result = judged[predicate_id].result
        if result.truth is Truth.TRUE:
            matched.append(predicate_id)
        elif result.truth is Truth.FALSE:
            contradicted.append(predicate_id)
        elif result.reason == REASON_AMBIGUOUS:
            ambiguous.append(predicate_id)
        else:
            unobserved.append(predicate_id)
    if contradicted:
        truth = Truth.FALSE
    elif unobserved or ambiguous:
        truth = Truth.UNKNOWN
    else:
        truth = Truth.TRUE
    return BranchResult(
        branch_id,
        truth,
        tuple(matched),
        tuple(contradicted),
        tuple(unobserved),
        tuple(ambiguous),
    )


# {
#   "責務": {"_unexpected": "予測で説明できない差分を残す"},
#   "処理": ["成立した分岐があればその述語の候補を、無ければ全述語の候補を除き、参照の順に並べる"],
#   "引数": {"expected": "予測", "actual": "差分", "judged": "述語の判定", "matched": "成立した分岐ID"},
#   "戻り値": {"tuple": "想定外の差分"}
# }
def _unexpected(
    expected: ExpectedEffectSnapshot,
    actual: SemanticChangeBatch,
    judged: dict[str, _Judged],
    matched: tuple[str, ...],
) -> tuple[SemanticDelta, ...]:
    if matched:
        ids = {
            predicate_id
            for branch in expected.branches
            if branch.branch_id in matched
            for predicate_id in branch.predicate_ids
        }
    else:
        ids = set(judged)
    explained: set[int] = set()
    for predicate_id in ids:
        explained |= judged[predicate_id].delta_indexes
    rest = [d for i, d in enumerate(actual.deltas) if i not in explained]
    return tuple(sorted(rest, key=lambda delta: delta.change_refs))


# {
#   "責務": {"_status": "決定表の順で全体の状態を決める"},
#   "処理": ["一致、全否定、部分一致、曖昧、無関係の変化、観測不能の順に判定する"],
#   "引数": {"branches": "分岐の結果", "judged": "述語の判定", "unexpected": "想定外の差分", "actual": "差分"},
#   "戻り値": {"EffectStatus": "全体の状態"}
# }
def _status(
    branches: tuple[BranchResult, ...],
    judged: dict[str, _Judged],
    unexpected: tuple[SemanticDelta, ...],
    actual: SemanticChangeBatch,
) -> EffectStatus:
    if any(branch.truth is Truth.TRUE for branch in branches):
        return EffectStatus.MATCH
    open_branches = [b for b in branches if b.truth is not Truth.FALSE]
    if not open_branches:
        return EffectStatus.CONTRADICTED
    if any(branch.matched_ids for branch in open_branches):
        return EffectStatus.PARTIAL
    if any(branch.ambiguous_ids for branch in open_branches):
        return EffectStatus.UNKNOWN
    # 対象の差分を持たない保留要求がある時は、無関係と確定しない
    pending = any(not r.change_refs for r in actual.unresolved_requests)
    seen = any(item.seen for item in judged.values())
    if not pending and not seen and _unrelated(unexpected):
        return EffectStatus.UNRELATED_CHANGE
    return EffectStatus.UNOBSERVABLE


# {
#   "責務": {"_unrelated": "想定外の差分が、確定した無関係の変化だと言えるかを判定する"},
#   "処理": ["保留の差分が1件でもあれば関係を否定しない。移動と差0を除いた変化が1件以上あることを確かめる"],
#   "引数": {"unexpected": "想定外の差分"},
#   "戻り値": {"bool": "言えればTrue"}
# }
def _unrelated(unexpected: tuple[SemanticDelta, ...]) -> bool:
    if any(delta.reason not in _TRUSTED_DELTAS for delta in unexpected):
        return False
    return any(
        delta.reason != "moved_only"
        and not (delta.reason == "numeric_delta" and delta.delta == 0)
        for delta in unexpected
    )
