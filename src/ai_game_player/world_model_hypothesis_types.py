"""力学仮説の型定義です。更新規則は world_model_hypotheses にあります。

設計: doc/design/issue-783-rule-hypotheses.md
"""

from dataclasses import dataclass
from enum import Enum

from ai_game_player.evaluation_signals import (
    CATEGORY_PATTERN,
    KEY_PATTERN,
    UNIT_PATTERN,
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
#   "フィールド": {
#     "hypothesis": "仮説", "evidence": "判定済みの証拠", "capacity_blocked": "容量超過で証拠を取りこぼしたか",
#     "derivation_refs": "この規則を選ぶのに使った事象の参照。支持の件数に数えない"
#   }
# }
@dataclass(frozen=True, slots=True)
class HypothesisRecord:
    hypothesis: MechanicsHypothesis
    evidence: tuple[EvidenceEntry, ...] = ()
    capacity_blocked: bool = False
    derivation_refs: tuple[str, ...] = ()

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
