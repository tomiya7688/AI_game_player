"""観測と反例から、操作と状態遷移の力学仮説を生成・更新する純粋な契約。

ゲーム名に依存しない信号条件と操作の役割で規則を表します。出力は常に仮説であり、
確定したルール・操作許可ではありません。LLM・OS・保存処理は呼びません。
設計: doc/design/issue-783-rule-hypotheses.md
"""

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from enum import Enum
from typing import Any

from ai_game_player.evaluation_signals import (
    CATEGORY_PATTERN,
    KEY_PATTERN,
    UNIT_PATTERN,
    Availability,
    EvaluationSignalV2,
    SignalKind,
)
from ai_game_player.knowledge_scope import KnowledgeScope, validate_identifier

SCHEMA = "mechanics-hypothesis/v1"
RULE_LANGUAGE_VERSION = "signal-rule/v1"
# 条件と効果で扱える信号の種類です。VECTOR は比較規則が未定義のため対象外です。
_SCALAR_KINDS = (SignalKind.NUMERIC, SignalKind.BOOLEAN, SignalKind.CATEGORY)
_ORDER_OPERATORS = ("lt", "le", "gt", "ge")


# {
#   "責務": {"Operator": "条件で使える比較演算子を閉じた集合にする"},
#   "フィールド": {"EQ": "等しい", "NE": "異なる", "LT": "より小さい", "LE": "以下", "GT": "より大きい", "GE": "以上"}
# }
class Operator(str, Enum):
    EQ = "eq"
    NE = "ne"
    LT = "lt"
    LE = "le"
    GT = "gt"
    GE = "ge"


# {
#   "責務": {"DeltaKind": "効果の変化の型を表す"},
#   "フィールド": {"SET": "指定値になる", "UNCHANGED": "変わらない", "INCREASE": "増える", "DECREASE": "減る"}
# }
class DeltaKind(str, Enum):
    SET = "set"
    UNCHANGED = "unchanged"
    INCREASE = "increase"
    DECREASE = "decrease"


# {
#   "責務": {"HypothesisStatus": "仮説の検証状態を表す。どれも確定ルールではない"},
#   "フィールド": {"PROPOSED": "未検証または判定不能", "SUPPORTED": "独立した整合証拠が複数", "REFUTED": "同じ条件で独立した矛盾", "OUT_OF_SCOPE": "前提が成り立たない観測だけ"}
# }
class HypothesisStatus(str, Enum):
    PROPOSED = "PROPOSED"
    SUPPORTED = "SUPPORTED"
    REFUTED = "REFUTED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"


# {
#   "責務": {"HypothesisProvenance": "仮説の出所を表す"},
#   "フィールド": {"SELF_INFERRED": "自分の推定", "USER_HINT": "利用者の示唆", "TEST_REFERENCE": "試験用の参照"}
# }
class HypothesisProvenance(str, Enum):
    SELF_INFERRED = "SELF_INFERRED"
    USER_HINT = "USER_HINT"
    TEST_REFERENCE = "TEST_REFERENCE"


# {
#   "責務": {"HypothesisConfidence": "信頼度の由来を表す。CALIBRATED は較正器がないため本部品では付けない"},
#   "フィールド": {"HEURISTIC": "観測件数による経験則", "CALIBRATED": "較正済み", "UNKNOWN": "証拠なし"}
# }
class HypothesisConfidence(str, Enum):
    HEURISTIC = "HEURISTIC"
    CALIBRATED = "CALIBRATED"
    UNKNOWN = "UNKNOWN"


# {
#   "責務": {"_check_typed_value": "信号の種類に合うスカラー値だけを通す"},
#   "処理": ["種類がスカラーかを調べる", "型と文字列の形式を調べる"],
#   "引数": {"kind": "信号の種類", "value": "検査する値"},
#   "戻り値": []
# }
def _check_typed_value(kind: SignalKind, value: object) -> None:
    valid = (
        (kind is SignalKind.NUMERIC and type(value) in (int, float))
        or (kind is SignalKind.BOOLEAN and type(value) is bool)
        or (
            kind is SignalKind.CATEGORY
            and type(value) is str
            and CATEGORY_PATTERN.fullmatch(value) is not None
        )
    )
    # NaN は自分自身と等しくならないため、ここで拒否します。
    if not valid or value != value or value in (float("inf"), float("-inf")):
        raise ValueError("value does not match the signal kind")


# {
#   "責務": {"SignalPredicate": "信号キー・型・単位を持つ前提条件1件を表す"},
#   "フィールド": {"key": "信号キー", "kind": "値の種類", "unit": "単位", "operator": "比較演算子", "value": "比較する値"}
# }
@dataclass(frozen=True, slots=True)
class SignalPredicate:
    key: str
    kind: SignalKind
    unit: str
    operator: Operator
    value: object

    def __post_init__(self) -> None:
        if not KEY_PATTERN.fullmatch(self.key) or not UNIT_PATTERN.fullmatch(self.unit):
            raise ValueError("predicate key or unit has an invalid format")
        if not isinstance(self.operator, Operator):
            raise ValueError("operator must be an Operator")
        if self.operator.value in _ORDER_OPERATORS and self.kind is not (
            SignalKind.NUMERIC
        ):
            raise ValueError("order operators require NUMERIC")
        _check_typed_value(self.kind, self.value)


# {
#   "責務": {"PredictedSignalDelta": "想定する、または実現した信号の変化1件を表す"},
#   "フィールド": {"key": "信号キー", "kind": "値の種類", "unit": "単位", "change": "変化の型", "value": "SET の時の値。それ以外は None"}
# }
@dataclass(frozen=True, slots=True)
class PredictedSignalDelta:
    key: str
    kind: SignalKind
    unit: str
    change: DeltaKind
    value: object = None

    def __post_init__(self) -> None:
        if not KEY_PATTERN.fullmatch(self.key) or not UNIT_PATTERN.fullmatch(self.unit):
            raise ValueError("effect key or unit has an invalid format")
        if self.kind not in _SCALAR_KINDS or not isinstance(self.change, DeltaKind):
            raise ValueError("effect kind or change is invalid")
        if self.change is DeltaKind.SET:
            _check_typed_value(self.kind, self.value)
        elif self.value is not None:
            raise ValueError("only SET carries a value")
        if self.change in (DeltaKind.INCREASE, DeltaKind.DECREASE) and (
            self.kind is not SignalKind.NUMERIC
        ):
            raise ValueError("INCREASE and DECREASE require NUMERIC")


# {
#   "責務": {"ActionPattern": "操作を対象の役割・位置関係・入力手順へ抽象化する"},
#   "フィールド": {"role": "対象の役割の識別子", "relation": "位置関係の識別子", "steps": "必要な入力の識別子の順序列（1から8）"}
# }
@dataclass(frozen=True, slots=True)
class ActionPattern:
    role: str
    relation: str
    steps: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.steps) is not tuple or not 1 <= len(self.steps) <= 8:
            raise ValueError("steps must be a tuple of 1 to 8 identifiers")
        for name in (self.role, self.relation, *self.steps):
            validate_identifier(name, "action pattern")


# {
#   "責務": {"OutcomeAlternative": "観測された結果の型と独立した観測数を保持する"},
#   "フィールド": {"effects": "実現した変化", "observed_count": "独立した観測の数"}
# }
@dataclass(frozen=True, slots=True)
class OutcomeAlternative:
    effects: tuple[PredictedSignalDelta, ...]
    observed_count: int


# {
#   "責務": {"MechanicsHypothesis": "操作と状態遷移の候補規則1件を不変に保持する"},
#   "フィールド": {
#     "id": "仮説の識別子", "version": "版（1以上）", "parent_ref": "直前の版の参照",
#     "context_scope": "知識の適用範囲", "goal_ref": "関連する目標の参照",
#     "source_episode_refs": "根拠の episode 参照", "preconditions": "前提条件（16まで）",
#     "action_pattern": "抽象化した操作", "effects": "想定する変化（1から16）",
#     "delay_window_steps": "効果が現れる step 数の範囲", "outcome_alternatives": "観測した結果の型",
#     "unknown_mass": "未知の結果の割合", "confidence_kind": "信頼度の由来",
#     "support_count": "独立した整合証拠の数", "contradiction_count": "独立した矛盾証拠の数",
#     "correlation_group": "同じ元データ由来の提案をまとめる識別子",
#     "rule_language_version": "規則の表現の版", "provenance": "出所", "status": "検証状態",
#     "schema": "契約の版"
#   }
# }
@dataclass(frozen=True, slots=True)
class MechanicsHypothesis:
    id: str
    context_scope: KnowledgeScope
    action_pattern: ActionPattern
    effects: tuple[PredictedSignalDelta, ...]
    preconditions: tuple[SignalPredicate, ...] = ()
    version: int = 1
    parent_ref: str | None = None
    goal_ref: str | None = None
    source_episode_refs: tuple[str, ...] = ()
    delay_window_steps: tuple[int, int] = (0, 1)
    outcome_alternatives: tuple[OutcomeAlternative, ...] = ()
    unknown_mass: float = 1.0
    confidence_kind: HypothesisConfidence = HypothesisConfidence.UNKNOWN
    support_count: int = 0
    contradiction_count: int = 0
    correlation_group: str | None = None
    rule_language_version: str = RULE_LANGUAGE_VERSION
    provenance: HypothesisProvenance = HypothesisProvenance.SELF_INFERRED
    status: HypothesisStatus = HypothesisStatus.PROPOSED
    schema: str = SCHEMA

    def __post_init__(self) -> None:
        validate_identifier(self.id, "hypothesis id")
        if self.goal_ref is not None:
            validate_identifier(self.goal_ref, "goal_ref")
        if self.correlation_group is not None:
            validate_identifier(self.correlation_group, "correlation_group")
        if self.schema != SCHEMA or self.rule_language_version != RULE_LANGUAGE_VERSION:
            raise ValueError("unsupported hypothesis schema or rule language")
        if not (
            isinstance(self.context_scope, KnowledgeScope)
            and isinstance(self.action_pattern, ActionPattern)
            and isinstance(self.provenance, HypothesisProvenance)
        ):
            raise ValueError("scope, action pattern and provenance must be typed")
        if type(self.effects) is not tuple or not all(
            isinstance(item, PredictedSignalDelta) for item in self.effects
        ):
            raise ValueError("effects must be a tuple of PredictedSignalDelta")
        if type(self.preconditions) is not tuple or not all(
            isinstance(item, SignalPredicate) for item in self.preconditions
        ):
            raise ValueError("preconditions must be a tuple of SignalPredicate")
        if not self.effects:
            raise ValueError("effects must not be empty")
        low, high = self.delay_window_steps
        if type(low) is not int or type(high) is not int or not 0 <= low <= high:
            raise ValueError("delay window is invalid")
        if not 0.0 <= self.unknown_mass <= 1.0:
            raise ValueError("unknown_mass must be between 0 and 1")


# {
#   "責務": {"ExperienceSlice": "実行した操作1回、または無操作区間1回の前後観測を表す"},
#   "フィールド": {
#     "ref": "この事象の参照", "episode_ref": "episode の参照", "scope": "知識の適用範囲",
#     "before": "操作前の信号", "after": "操作後の新しい信号", "action": "実行した操作。無操作の対照区間は None",
#     "action_ref": "実行 receipt の参照", "action_sent": "実際に送信したか", "dry_run": "dry-run か",
#     "action_run_generation": "操作を出した実行の世代", "delay_steps": "操作から after までの step 数",
#     "correlation_group": "同じ元データ由来をまとめる識別子",
#     "concurrent_action_refs": "区間内の他の操作。あると原因を特定しない"
#   }
# }
@dataclass(frozen=True, slots=True)
class ExperienceSlice:
    ref: str
    episode_ref: str
    scope: KnowledgeScope
    before: tuple[EvaluationSignalV2, ...]
    after: tuple[EvaluationSignalV2, ...]
    action: ActionPattern | None = None
    action_ref: str | None = None
    action_sent: bool = False
    dry_run: bool = False
    action_run_generation: int | None = None
    delay_steps: int = 0
    correlation_group: str | None = None
    concurrent_action_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        validate_identifier(self.ref, "slice ref")
        validate_identifier(self.episode_ref, "episode ref")
        for name in (self.action_ref, self.correlation_group):
            if name is not None:
                validate_identifier(name, "slice reference")
        for signals in (self.before, self.after):
            if type(signals) is not tuple or len(signals) > 128:
                raise ValueError("signals must be a tuple of at most 128 items")
        if type(self.delay_steps) is not int or self.delay_steps < 0:
            raise ValueError("delay_steps must be a non-negative integer")


# {
#   "責務": {"EvidenceEntry": "仮説に対する観測1件の判定を、再計算できる最小の形で保持する"},
#   "フィールド": {
#     "slice_ref": "事象の参照", "episode_ref": "episode の参照", "verdict": "support/contradiction/out_of_scope/unobserved/spontaneous",
#     "independence_keys": "どれかが一致すれば同じ出所とみなす鍵", "facts": "操作前の非数値の事実（キーと値）",
#     "realized": "想定したキーで実際に起きた変化", "digest": "事象の内容の指紋"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvidenceEntry:
    slice_ref: str
    episode_ref: str
    verdict: str
    independence_keys: tuple[str, ...]
    facts: tuple[tuple[str, str, str, object], ...]
    realized: tuple[PredictedSignalDelta, ...]
    digest: str


# {
#   "責務": {"HypothesisRecord": "仮説と、その判定に使った証拠と保留の有無を束ねる"},
#   "フィールド": {"hypothesis": "仮説", "evidence": "判定済みの証拠", "capacity_blocked": "容量超過で証拠を取りこぼしたか"}
# }
@dataclass(frozen=True, slots=True)
class HypothesisRecord:
    hypothesis: MechanicsHypothesis
    evidence: tuple[EvidenceEntry, ...] = ()
    capacity_blocked: bool = False

    # {
    #   "責務": {"count": "指定した判定の事象数を返す"},
    #   "処理": ["判定が一致する証拠を数える"],
    #   "引数": {"verdict": "判定の名前"},
    #   "戻り値": {"count": "件数。独立数ではなく事象数"}
    # }
    def count(self, verdict: str) -> int:
        return sum(entry.verdict == verdict for entry in self.evidence)


# {
#   "責務": {"MechanicsHypothesisStore": "仮説の記録の不変な集合を保持する"},
#   "フィールド": {"records": "仮説の記録"}
# }
@dataclass(frozen=True, slots=True)
class MechanicsHypothesisStore:
    records: tuple[HypothesisRecord, ...] = ()

    # {
    #   "責務": {"get": "識別子で記録を引く"},
    #   "処理": ["同じ識別子の記録を探す"],
    #   "引数": {"hypothesis_id": "仮説の識別子"},
    #   "戻り値": {"record": "記録。なければ None"}
    # }
    def get(self, hypothesis_id: str) -> HypothesisRecord | None:
        for record in self.records:
            if record.hypothesis.id == hypothesis_id:
                return record
        return None


# {
#   "責務": {"HypothesisPolicy": "初期工程の容量上限と支持の基準を保持する。測定で更新する値"},
#   "フィールド": {
#     "max_hypotheses": "1 scope の仮説数", "max_evidence": "仮説ごとの証拠数", "max_preconditions": "前提数",
#     "max_effects": "効果数", "max_store_bytes": "Store の JSON の大きさ", "max_events": "1回の更新の事象数",
#     "min_support": "SUPPORTED に要る独立証拠数", "min_run_generation": "これより古い世代の事象は使わない"
#   }
# }
@dataclass(frozen=True, slots=True)
class HypothesisPolicy:
    max_hypotheses: int = 32
    max_evidence: int = 64
    max_preconditions: int = 16
    max_effects: int = 16
    max_store_bytes: int = 128 * 1024
    max_events: int = 64
    min_support: int = 2
    min_run_generation: int = 0


# {
#   "責務": {"HypothesisUpdate": "更新結果と、使わなかった入力・衝突を黙って捨てずに返す"},
#   "フィールド": {
#     "state": "OK か CAPACITY", "store": "更新後の Store", "rejected": "（参照, 理由）の組",
#     "unresolved": "容量や衝突で処理できなかった参照", "conflicts": "（仮説ID, 仮説ID, 事象参照）の組"
#   }
# }
@dataclass(frozen=True, slots=True)
class HypothesisUpdate:
    state: str
    store: MechanicsHypothesisStore
    rejected: tuple[tuple[str, str], ...] = ()
    unresolved: tuple[str, ...] = ()
    conflicts: tuple[tuple[str, str, str], ...] = ()


# {
#   "責務": {"NextStatePrediction": "仮説1件による次状態の予測。現実の値ではない"},
#   "フィールド": {
#     "hypothesis_ref": "仮説と版の参照", "status": "仮説の検証状態", "alternatives": "（変化, 重み）の組",
#     "unknown_mass": "未知の割合", "weight_kind": "重みの由来。常に HEURISTIC", "source": "常に HYPOTHETICAL",
#     "rule_language_version": "予測器の版"
#   }
# }
@dataclass(frozen=True, slots=True)
class NextStatePrediction:
    hypothesis_ref: str
    status: HypothesisStatus
    alternatives: tuple[tuple[tuple[PredictedSignalDelta, ...], float], ...]
    unknown_mass: float
    weight_kind: str = "HEURISTIC"
    source: str = "HYPOTHETICAL"
    rule_language_version: str = RULE_LANGUAGE_VERSION


# {
#   "責務": {"_observed": "観測した事実の信号だけをキーで引ける形にする"},
#   "処理": ["OBSERVED の信号だけを残す", "同じキーが複数あれば曖昧として除く"],
#   "引数": {"signals": "信号の tuple"},
#   "戻り値": {"facts": "キーから信号への辞書"}
# }
def _observed(
    signals: tuple[EvaluationSignalV2, ...],
) -> dict[str, EvaluationSignalV2]:
    found: dict[str, EvaluationSignalV2] = {}
    repeated: set[str] = set()
    for signal in signals:
        if signal.availability is not Availability.OBSERVED:
            continue
        if signal.key in found:
            repeated.add(signal.key)
        found[signal.key] = signal
    return {key: value for key, value in found.items() if key not in repeated}


# {
#   "責務": {"_rejection": "学習に使えない事象の理由を返す"},
#   "処理": [
#     "無送信・dry-run を拒否する", "観測の欠落を拒否する",
#     "session・target・世代・時計が混ざる事象を拒否する", "操作前より新しくない観測を拒否する"
#   ],
#   "引数": {"item": "事象", "policy": "方針"},
#   "戻り値": {"reason": "拒否理由。使える場合は None"}
# }
def _rejection(item: ExperienceSlice, policy: HypothesisPolicy) -> str | None:
    if item.dry_run:
        return "dry_run"
    if item.action is not None and (not item.action_sent or item.action_ref is None):
        return "action_not_sent"
    if item.action is None and (item.action_sent or item.action_ref is not None):
        return "control_has_action"
    before, after = _observed(item.before), _observed(item.after)
    if not before or not after:
        return "missing_observation"
    signals = (*before.values(), *after.values())
    identities = {
        (
            s.session_id,
            s.target_id,
            s.source_generation,
            s.run_generation,
            s.clock_id,
        )
        for s in signals
    }
    if len(identities) != 1:
        return "mixed_context"
    generation = signals[0].run_generation
    if generation < policy.min_run_generation or (
        item.action is not None and item.action_run_generation != generation
    ):
        return "old_epoch"
    if signals[0].clock_id is None or any(s.captured_ns is None for s in signals):
        return "unverifiable_order"
    if min(s.captured_ns or 0 for s in after.values()) <= max(
        s.captured_ns or 0 for s in before.values()
    ):
        return "not_fresh_after"
    return None


# {
#   "責務": {"_holds": "前提条件1件が観測で成り立つかを判定する"},
#   "処理": ["信号がないか型・単位が違えば不明にする", "演算子で比較する"],
#   "引数": {"predicate": "前提条件", "facts": "観測した信号の辞書"},
#   "戻り値": {"result": "True・False、判定できなければ None"}
# }
def _holds(
    predicate: SignalPredicate, facts: dict[str, EvaluationSignalV2]
) -> bool | None:
    signal = facts.get(predicate.key)
    if (
        signal is None
        or signal.kind is not predicate.kind
        or signal.unit != predicate.unit
    ):
        return None
    left: Any = signal.value
    right: Any = predicate.value
    if predicate.operator is Operator.EQ:
        return bool(left == right)
    if predicate.operator is Operator.NE:
        return bool(left != right)
    if predicate.operator is Operator.LT:
        return bool(left < right)
    if predicate.operator is Operator.LE:
        return bool(left <= right)
    if predicate.operator is Operator.GT:
        return bool(left > right)
    return bool(left >= right)


# {
#   "責務": {"_realized": "想定したキーで実際に起きた変化を前後の観測から作る"},
#   "処理": ["前後の型と単位が一致するかを調べる", "想定の型に合わせて変化を分類する"],
#   "引数": {"effect": "想定する変化", "before": "前の事実", "after": "後の事実"},
#   "戻り値": {"result": "（実現した変化, 想定と一致するか）。観測できなければ None"}
# }
def _realized(
    effect: PredictedSignalDelta,
    before: dict[str, EvaluationSignalV2],
    after: dict[str, EvaluationSignalV2],
) -> tuple[PredictedSignalDelta, bool] | None:
    old, new = before.get(effect.key), after.get(effect.key)
    if old is None or new is None:
        return None
    if any(s.kind is not effect.kind or s.unit != effect.unit for s in (old, new)):
        return None
    old_value: Any = old.value
    new_value: Any = new.value
    if old_value == new_value:
        change, value = DeltaKind.UNCHANGED, None
    elif effect.change in (DeltaKind.INCREASE, DeltaKind.DECREASE):
        change = DeltaKind.INCREASE if new_value > old_value else DeltaKind.DECREASE
        value = None
    else:
        change, value = DeltaKind.SET, new_value
    actual = PredictedSignalDelta(effect.key, effect.kind, effect.unit, change, value)
    matched = (
        new_value == effect.value
        if effect.change is DeltaKind.SET
        else change is effect.change
    )
    return actual, matched


# {
#   "責務": {"_judge": "仮説に対する事象1件の判定と証拠を作る"},
#   "処理": [
#     "scope・操作・遅延が対象外の事象は使わない", "前提が偽なら out_of_scope、不明なら unobserved にする",
#     "無操作の対照区間で効果が起きれば spontaneous にする", "複数操作の区間は原因を特定せず unobserved にする"
#   ],
#   "引数": {"hypothesis": "仮説", "item": "使える事象"},
#   "戻り値": {"entry": "証拠。この仮説と無関係なら None"}
# }
def _judge(
    hypothesis: MechanicsHypothesis, item: ExperienceSlice
) -> EvidenceEntry | None:
    if item.scope != hypothesis.context_scope:
        return None
    if item.action is not None:
        low, high = hypothesis.delay_window_steps
        if item.action != hypothesis.action_pattern:
            return None
        if not low <= item.delay_steps <= high:
            return None
    before, after = _observed(item.before), _observed(item.after)
    held = [_holds(predicate, before) for predicate in hypothesis.preconditions]
    outcomes = [_realized(effect, before, after) for effect in hypothesis.effects]
    seen = [outcome for outcome in outcomes if outcome is not None]
    known = len(seen) == len(outcomes)
    matched = known and all(same for _, same in seen)
    if item.action is None:
        # 対照区間は、操作なしでも同じ効果が起きた場合だけ証拠にします。
        if False in held or None in held or not matched:
            return None
        verdict = "spontaneous"
    elif False in held:
        verdict = "out_of_scope"
    elif None in held or not known or item.concurrent_action_refs:
        verdict = "unobserved"
    else:
        verdict = "support" if matched else "contradiction"
    facts = tuple(
        sorted(
            (s.key, s.kind.value, s.unit, s.value)
            for s in before.values()
            if s.kind in (SignalKind.BOOLEAN, SignalKind.CATEGORY)
        )[:16]
    )
    keys = [
        f"ref:{item.ref}",
        *(f"obs:{s.observation_ref}" for s in after.values()),
    ]
    if item.correlation_group is not None:
        keys.append(f"group:{item.correlation_group}")
    keys.extend(
        f"signal:{s.correlation_group}"
        for s in after.values()
        if s.correlation_group is not None
    )
    if item.action_ref is not None:
        keys.append(f"action:{item.action_ref}")
    return EvidenceEntry(
        item.ref,
        item.episode_ref,
        verdict,
        tuple(sorted(set(keys))),
        facts,
        tuple(actual for actual, _ in seen),
        _digest(asdict(item)),
    )


# {
#   "責務": {"_digest": "値の正規化 JSON の指紋を作る"},
#   "処理": ["キー順を固定した JSON にする", "SHA-256 を計算する"],
#   "引数": {"value": "JSON にできる値（Enum は値にする）"},
#   "戻り値": {"digest": "16進の指紋"}
# }
def _digest(value: object) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


# {
#   "責務": {"_canonical": "値を順序の固定した JSON のバイト列にする"},
#   "処理": ["Enum を値にして JSON にする"],
#   "引数": {"value": "JSON にできる値"},
#   "戻り値": {"data": "UTF-8 のバイト列"}
# }
def _canonical(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=lambda item: item.value,
    ).encode()


# {
#   "責務": {"_independent": "出所を共有する証拠をまとめ、独立した塊にする"},
#   "処理": ["鍵が重なる証拠を同じ塊へ併合する"],
#   "引数": {"entries": "証拠の tuple"},
#   "戻り値": {"clusters": "塊ごとの証拠の一覧"}
# }
def _independent(entries: tuple[EvidenceEntry, ...]) -> list[list[EvidenceEntry]]:
    clusters: list[tuple[set[str], list[EvidenceEntry]]] = []
    for entry in entries:
        keys, members = set(entry.independence_keys), [entry]
        rest = []
        for other_keys, other_members in clusters:
            if keys & other_keys:
                keys |= other_keys
                members = other_members + members
            else:
                rest.append((other_keys, other_members))
        clusters = [*rest, (keys, members)]
    return [members for _, members in clusters]


# {
#   "責務": {"_assess": "証拠から件数・代替結果・未知の割合・状態を再計算する"},
#   "処理": [
#     "独立した塊ごとに支持・矛盾を数える。支持と矛盾が混ざる塊は数えない",
#     "矛盾があれば REFUTED、対照区間で効果が起きれば PROPOSED、独立支持が基準以上なら SUPPORTED にする",
#     "内容が変われば版を上げ、直前の版を parent_ref にする"
#   ],
#   "引数": {"record": "更新後の証拠を持つ記録", "previous": "更新前の仮説", "policy": "方針"},
#   "戻り値": {"record": "仮説を更新した記録"}
# }
def _assess(
    record: HypothesisRecord,
    previous: MechanicsHypothesis,
    policy: HypothesisPolicy,
) -> HypothesisRecord:
    support = contradiction = 0
    alternatives: dict[tuple[PredictedSignalDelta, ...], int] = {}
    for members in _independent(record.evidence):
        decided = [e for e in members if e.verdict in ("support", "contradiction")]
        verdicts = {e.verdict for e in decided}
        if len(verdicts) != 1:
            continue
        support += verdicts == {"support"}
        contradiction += verdicts == {"contradiction"}
        alternatives[decided[0].realized] = alternatives.get(decided[0].realized, 0) + 1
    observed = support + contradiction
    if contradiction:
        status = HypothesisStatus.REFUTED
    elif record.count("spontaneous") or record.capacity_blocked:
        status = HypothesisStatus.PROPOSED
    elif support >= policy.min_support:
        status = HypothesisStatus.SUPPORTED
    elif record.count("out_of_scope") and not observed:
        status = HypothesisStatus.OUT_OF_SCOPE
    else:
        status = HypothesisStatus.PROPOSED
    updated = replace(
        previous,
        source_episode_refs=tuple(
            sorted(
                set(previous.source_episode_refs)
                | {e.episode_ref for e in record.evidence}
            )
        )[: policy.max_evidence],
        outcome_alternatives=tuple(
            OutcomeAlternative(effects, count)
            for effects, count in sorted(
                alternatives.items(),
                key=lambda pair: _digest([asdict(e) for e in pair[0]]),
            )
        ),
        # 1件分を未知に残す経験則です。較正した確率ではありません。
        unknown_mass=1.0 / (observed + 1),
        confidence_kind=HypothesisConfidence.HEURISTIC
        if observed
        else HypothesisConfidence.UNKNOWN,
        support_count=support,
        contradiction_count=contradiction,
        status=status,
    )
    if updated != previous:
        updated = replace(
            updated,
            version=previous.version + 1,
            parent_ref=f"{previous.id}@{previous.version}",
        )
    return replace(record, hypothesis=updated)


# {
#   "責務": {"_fresh": "提案の検証状態と件数を消し、未検証の仮説にする"},
#   "処理": ["提案が名乗る状態・件数・信頼度を使わない"],
#   "引数": {"proposal": "提案された仮説"},
#   "戻り値": {"hypothesis": "版1の PROPOSED 仮説"}
# }
def _fresh(proposal: MechanicsHypothesis) -> MechanicsHypothesis:
    return replace(
        proposal,
        version=1,
        parent_ref=None,
        source_episode_refs=(),
        outcome_alternatives=(),
        unknown_mass=1.0,
        confidence_kind=HypothesisConfidence.UNKNOWN,
        support_count=0,
        contradiction_count=0,
        status=HypothesisStatus.PROPOSED,
    )


# {
#   "責務": {"_alternatives": "反証された仮説から、前提を1件足した代替仮説を作る"},
#   "処理": [
#     "支持の全件で同じ値を持つ非数値の事実を候補にする",
#     "矛盾の全件で異なる値が観測されたキーだけを前提にする"
#   ],
#   "引数": {"record": "反証された記録"},
#   "戻り値": {"proposals": "代替仮説の一覧。説明できるキーがなければ空"}
# }
def _alternatives(record: HypothesisRecord) -> list[MechanicsHypothesis]:
    base = record.hypothesis
    supports = [e for e in record.evidence if e.verdict == "support"]
    failures = [e for e in record.evidence if e.verdict == "contradiction"]
    if not supports or not failures:
        return []
    used = {predicate.key for predicate in base.preconditions}
    found = []
    for key, kind, unit, value in supports[0].facts:
        if key in used:
            continue
        if not all((key, kind, unit, value) in e.facts for e in supports):
            continue
        if not all(
            any(f[:3] == (key, kind, unit) and f[3] != value for f in e.facts)
            for e in failures
        ):
            continue
        predicate = SignalPredicate(key, SignalKind(kind), unit, Operator.EQ, value)
        suffix = _digest(asdict(predicate))[:8]
        found.append(
            _fresh(
                replace(
                    base,
                    id=f"{base.id[:100]}.alt.{suffix}",
                    preconditions=(*base.preconditions, predicate),
                    provenance=HypothesisProvenance.SELF_INFERRED,
                )
            )
        )
    return found


# {
#   "責務": {"_rule": "仮説の規則部分（検証結果を除く）を取り出す"},
#   "処理": ["scope・操作・前提・効果・遅延を組にする"],
#   "引数": {"hypothesis": "仮説"},
#   "戻り値": {"rule": "比較用の組"}
# }
def _rule(hypothesis: MechanicsHypothesis) -> tuple[object, ...]:
    return (
        hypothesis.context_scope,
        hypothesis.action_pattern,
        frozenset(hypothesis.preconditions),
        frozenset(hypothesis.effects),
        hypothesis.delay_window_steps,
    )


# {
#   "責務": {"_apply": "記録1件へ事象群を足して再評価する"},
#   "処理": [
#     "同じ参照の再送は無視し、内容が違えば拒否する", "証拠の上限を超えた事象は保留にして支持を止める",
#     "再計算する"
#   ],
#   "引数": {"record": "記録", "slices": "使える事象", "policy": "方針", "rejected": "拒否の追記先", "unresolved": "保留の追記先"},
#   "戻り値": {"record": "更新した記録"}
# }
def _apply(
    record: HypothesisRecord,
    slices: list[ExperienceSlice],
    policy: HypothesisPolicy,
    rejected: set[tuple[str, str]],
    unresolved: set[str],
) -> HypothesisRecord:
    previous = record.hypothesis
    evidence = list(record.evidence)
    known = {entry.slice_ref: entry.digest for entry in evidence}
    blocked = record.capacity_blocked
    for item in slices:
        entry = _judge(previous, item)
        if entry is None:
            continue
        if item.ref in known:
            if known[item.ref] != entry.digest:
                rejected.add((item.ref, "ref_content_mismatch"))
            continue
        if len(evidence) >= policy.max_evidence:
            blocked = True
            unresolved.add(item.ref)
            continue
        known[item.ref] = entry.digest
        evidence.append(entry)
    if len(evidence) == len(record.evidence) and blocked == record.capacity_blocked:
        return record
    return _assess(
        HypothesisRecord(previous, tuple(evidence), blocked), previous, policy
    )


# {
#   "責務": {"_conflicts": "同じ操作の仮説が同じ事象で食い違う組を列挙する"},
#   "処理": ["同じ scope と操作の組で、支持と矛盾が分かれる事象を集める"],
#   "引数": {"records": "記録の一覧"},
#   "戻り値": {"conflicts": "（仮説ID, 仮説ID, 事象参照）の tuple"}
# }
def _conflicts(
    records: list[HypothesisRecord],
) -> tuple[tuple[str, str, str], ...]:
    found = set()
    for left in records:
        for right in records:
            a, b = left.hypothesis, right.hypothesis
            if a.id >= b.id or (a.context_scope, a.action_pattern) != (
                b.context_scope,
                b.action_pattern,
            ):
                continue
            others = {e.slice_ref: e.verdict for e in right.evidence}
            for entry in left.evidence:
                pair = {entry.verdict, others.get(entry.slice_ref)}
                # 片方だけが矛盾する事象は、2仮説が同じ観測を違って説明している印です。
                if "contradiction" in pair and pair & {"support", "out_of_scope"}:
                    found.add((a.id, b.id, entry.slice_ref))
    return tuple(sorted(found))


# {
#   "責務": {"propose_and_update": "提案と観測から仮説の Store を純粋に更新する"},
#   "処理": [
#     "事象数の上限を超えたら何も変えず CAPACITY を返す", "使えない事象を理由付きで除く",
#     "提案を未検証にして登録する。上限超過と識別子の衝突は保留にする",
#     "各仮説を再評価し、反証された仮説の代替を作る", "Store が大きすぎれば元の Store を返す"
#   ],
#   "引数": {"history": "観測の事象", "proposals": "提案された仮説", "previous": "直前の Store", "policy": "容量と基準"},
#   "戻り値": {"update": "状態・新しい Store・拒否・保留・衝突"}
# }
def propose_and_update(
    history: tuple[ExperienceSlice, ...],
    proposals: tuple[MechanicsHypothesis, ...],
    previous: MechanicsHypothesisStore,
    policy: HypothesisPolicy = HypothesisPolicy(),
) -> HypothesisUpdate:
    if len(history) > policy.max_events:
        return HypothesisUpdate(
            "CAPACITY", previous, unresolved=tuple(item.ref for item in history)
        )
    rejected: set[tuple[str, str]] = set()
    unresolved: set[str] = set()
    slices = []
    for item in history:
        reason = _rejection(item, policy)
        if reason is None:
            slices.append(item)
        else:
            rejected.add((item.ref, reason))
    records = {record.hypothesis.id: record for record in previous.records}
    capacity = False

    # {
    #   "責務": {"register": "提案1件を上限を守って登録し、手元の事象で評価する"},
    #   "処理": ["上限と衝突を調べる", "同じ規則があれば足さない", "登録して評価する"],
    #   "引数": {"proposal": "提案された仮説"},
    #   "戻り値": []
    # }
    def register(proposal: MechanicsHypothesis) -> None:
        nonlocal capacity
        existing = records.get(proposal.id)
        if existing is not None:
            if _rule(existing.hypothesis) != _rule(proposal):
                rejected.add((proposal.id, "id_conflict"))
            return
        if any(_rule(r.hypothesis) == _rule(proposal) for r in records.values()):
            return
        in_scope = sum(
            r.hypothesis.context_scope == proposal.context_scope
            for r in records.values()
        )
        if (
            in_scope >= policy.max_hypotheses
            or len(proposal.preconditions) > policy.max_preconditions
            or len(proposal.effects) > policy.max_effects
        ):
            capacity = True
            unresolved.add(proposal.id)
            return
        records[proposal.id] = _apply(
            HypothesisRecord(_fresh(proposal)), slices, policy, rejected, unresolved
        )

    for key, record in list(records.items()):
        records[key] = _apply(record, slices, policy, rejected, unresolved)
    for proposal in proposals:
        register(proposal)
    for record in list(records.values()):
        if record.hypothesis.status is HypothesisStatus.REFUTED:
            for alternative in _alternatives(record):
                register(alternative)
    ordered = [records[key] for key in sorted(records)]
    if len(_canonical([asdict(r) for r in ordered])) > policy.max_store_bytes:
        return HypothesisUpdate(
            "CAPACITY",
            previous,
            tuple(sorted(rejected)),
            tuple(sorted({item.ref for item in history} | {p.id for p in proposals})),
        )
    capacity = capacity or any(item.ref in unresolved for item in history)
    return HypothesisUpdate(
        "CAPACITY" if capacity else "OK",
        MechanicsHypothesisStore(tuple(ordered)),
        tuple(sorted(rejected)),
        tuple(sorted(unresolved)),
        _conflicts(ordered),
    )


# {
#   "責務": {"predict_next": "現在の観測と操作に当てはまる仮説ごとの予測を返す"},
#   "処理": [
#     "反証済み・scope違い・操作違い・前提が確認できない仮説を除く",
#     "観測した結果の型に重みを付け、残りを未知にする"
#   ],
#   "引数": {"store": "仮説の Store", "scope": "現在の適用範囲", "signals": "現在の信号", "action": "検討する操作"},
#   "戻り値": {"predictions": "予測の tuple。空なら全て未知"}
# }
def predict_next(
    store: MechanicsHypothesisStore,
    scope: KnowledgeScope,
    signals: tuple[EvaluationSignalV2, ...],
    action: ActionPattern,
) -> tuple[NextStatePrediction, ...]:
    facts = _observed(signals)
    predictions = []
    for record in store.records:
        h = record.hypothesis
        if (
            h.status is HypothesisStatus.REFUTED
            or h.context_scope != scope
            or h.action_pattern != action
            or not all(_holds(p, facts) is True for p in h.preconditions)
        ):
            continue
        observed = sum(a.observed_count for a in h.outcome_alternatives)
        alternatives = tuple(
            (a.effects, a.observed_count / (observed + 1))
            for a in h.outcome_alternatives
        )
        predictions.append(
            NextStatePrediction(
                f"{h.id}@{h.version}", h.status, alternatives, h.unknown_mass
            )
        )
    return tuple(predictions)
