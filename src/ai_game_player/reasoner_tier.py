"""Reasoner Tier契約（Tier0〜4の意味）と登録Modelの決定論的な配置判定（Issue #559）。

設計: doc/design/issue-559-reasoner-tier.md
Tierの所属はModelのサイズではなく、測定済みのコストと宣言された能力レベルだけで決める。
判定はネットワーク・GPU・時計・ファイルに触れず、注入された候補と要求だけを使う。
不正な入力は DecisionContractError で拒否し、配置できない理由は理由コードで返す（fail closed）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ai_game_player.decision_provider_contract import (
    MAX_DEADLINE_MS,
    MIN_DEADLINE_MS,
    DecisionContractError,
)
from ai_game_player.inference_capability_v2 import CapabilityLocation
from ai_game_player.inference_task_v2 import TASK_OUTPUT, require_int
from ai_game_player.reasoner_profile import (
    CODE_CAPABILITY_MISSING,
    CODE_DEADLINE_TOO_SHORT,
    CODE_REMOTE_BILLED,
    CODE_REMOTE_UNVERIFIED,
    CODE_UNKNOWN_FIELD,
    CODE_UNSUPPORTED_VERSION,
    ROLE_REQUIREMENTS,
    ModelBilling,
    ModelRegistration,
    ModelVerification,
    ReasonerRole,
)

# Tier Profileの版の識別子。未知の版は拒否する（fail closed）。
SCHEMA_TIER_PROFILE = "reasoner_tier_profile/v1"
# Tier Profileの整数の版。
TIER_PROFILE_SCHEMA_VERSION = 1
# Profileの版（利用者が上げる整数）の上限。
MAX_PROFILE_VERSION = 1_000_000
# 難しさ・能力レベル・重要度・あいまい度の範囲（0〜4の5段階）。
MAX_DIFFICULTY = 4
# 作業の予算とコストの上限（MB・ms）。範囲外の値は拒否する。
MAX_MEMORY_MB = 1_000_000
MAX_LATENCY_MS = 10_000_000
MAX_SAMPLES = 10_000_000
# あいまい度がこの値以上なら有効な難しさを1上げる。
AMBIGUITY_THRESHOLD = 3
# p95を判定に使うための最低標本数。これ未満は少数標本として未測定（cost_unknown）扱いにする。
MIN_P95_SAMPLES = 10

# 拒否理由のコード（この契約で新設する分）。既存の値は reasoner_profile から再利用する。
CODE_INVALID_VALUE = "invalid_value"
CODE_DUPLICATE_MODEL = "duplicate_model"
CODE_DISABLED = "disabled"
CODE_REMOTE_DISABLED = "remote_disabled"
CODE_CAPABILITY_UNKNOWN = "capability_unknown"
CODE_CAPABILITY_INSUFFICIENT = "capability_insufficient"
CODE_COST_UNKNOWN = "cost_unknown"
CODE_GPU_NOT_ALLOWED = "gpu_not_allowed"
CODE_RAM_EXCEEDED = "ram_budget_exceeded"
CODE_VRAM_EXCEEDED = "vram_budget_exceeded"
CODE_ABOVE_TIERS = "cost_above_tiers"
CODE_NO_CANDIDATES = "no_candidates"
CODE_NO_ELIGIBLE = "no_eligible_candidate"
# 有効な難しさが最上位のTier（4）を超える時の理由。上限へ丸めず配置しない（fail closed）。
CODE_DIFFICULTY_ABOVE_TIERS = "difficulty_above_tiers"


# {
#   "責務": "Tierの段階を表す。tier0は最も安く、tier4は最も重い。順序は列挙の順と同じ",
#   "フィールド": {"値": "tier0・tier1・tier2・tier3・tier4の固定5種類"}
# }
class ReasonerTier(str, Enum):
    TIER0 = "tier0"
    TIER1 = "tier1"
    TIER2 = "tier2"
    TIER3 = "tier3"
    TIER4 = "tier4"


# Tierの順序（低い順）。順序の比較に使う。
_TIER_ORDER: tuple[ReasonerTier, ...] = tuple(ReasonerTier)


# {
#   "責務": "作業の危険度を表す。highは有効な難しさを1上げる",
#   "フィールド": {"値": "low・medium・highの固定3種類"}
# }
class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# {
#   "責務": "信号の種類を表す。Reasoner Cascade段階の語彙（planner段階のPlanningOutcomeとは別）",
#   "フィールド": {"値": "RESOLVE・ABSTAIN・ESCALATE・REQUEST_MORE_CONTEXTの固定4種類"}
# }
class ReasonerSignal(str, Enum):
    RESOLVE = "resolve"
    ABSTAIN = "abstain"
    ESCALATE = "escalate"
    REQUEST_MORE_CONTEXT = "request_more_context"


# {
#   "責務": "配置判定の結果の状態を表す",
#   "フィールド": {"値": "placed（配置できた）・not_placed（配置しない）の2種類"}
# }
class PlacementStatus(str, Enum):
    PLACED = "placed"
    NOT_PLACED = "not_placed"


# {
#   "責務": "1つのTierの上限（扱える難しさ、コストのp95・RAM・VRAM）を表す",
#   "フィールド": {
#     "tier": "Tierの段階",
#     "max_difficulty": "扱える難しさの上限（0〜4）",
#     "max_p95_ms": "p95の上限（ms）",
#     "max_ram_mb": "RAMの上限（MB）",
#     "max_vram_mb": "VRAMの上限（MB）"
#   }
# }
@dataclass(frozen=True)
class TierSpec:
    tier: ReasonerTier
    max_difficulty: int
    max_p95_ms: int
    max_ram_mb: int
    max_vram_mb: int

    # {
    #   "責務": "上限の値を範囲で検査する",
    #   "処理": ["Tierの型を確かめる", "各上限を範囲で検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.tier, ReasonerTier):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "tier は列挙である必要があります"
            )
        require_int("max_difficulty", self.max_difficulty, 0, MAX_DIFFICULTY)
        require_int("max_p95_ms", self.max_p95_ms, 0, MAX_LATENCY_MS)
        require_int("max_ram_mb", self.max_ram_mb, 0, MAX_MEMORY_MB)
        require_int("max_vram_mb", self.max_vram_mb, 0, MAX_MEMORY_MB)


# {
#   "責務": "版つきのTier Profile（tier0〜tier4の5件の上限）を表す。上限は下の段から単調に増える",
#   "フィールド": {
#     "profile_version": "Profileの版（利用者が上げる整数）",
#     "tiers": "tier0からtier4の順のTierSpec（ちょうど5件）"
#   }
# }
@dataclass(frozen=True)
class TierProfile:
    profile_version: int
    tiers: tuple[TierSpec, ...]

    # {
    #   "責務": "Profileの版・件数・順序・単調性を検査する",
    #   "処理": ["版を範囲で検査する", "Tierが5件でtier0からtier4の順か確かめる", "上限が下の段から増えないか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        require_int("profile_version", self.profile_version, 1, MAX_PROFILE_VERSION)
        tiers = tuple(self.tiers)
        object.__setattr__(self, "tiers", tiers)
        if [spec.tier for spec in tiers] != list(_TIER_ORDER):
            raise DecisionContractError(
                CODE_INVALID_VALUE,
                "tiers はtier0からtier4の順に5件そろえる必要があります",
            )
        for lower, upper in zip(tiers, tiers[1:]):
            if (
                lower.max_difficulty > upper.max_difficulty
                or lower.max_p95_ms > upper.max_p95_ms
                or lower.max_ram_mb > upper.max_ram_mb
                or lower.max_vram_mb > upper.max_vram_mb
            ):
                raise DecisionContractError(
                    CODE_INVALID_VALUE,
                    f"{lower.tier.value} の上限が {upper.tier.value} より大きくなっています",
                )


# 既定のTier Profile（版1）。上限は設計上の値で、実測（#539）で見直す。
TIER_PROFILE_V1 = TierProfile(
    profile_version=1,
    tiers=(
        TierSpec(ReasonerTier.TIER0, 0, 10, 64, 0),
        TierSpec(ReasonerTier.TIER1, 1, 100, 512, 0),
        TierSpec(ReasonerTier.TIER2, 2, 1000, 2048, 2048),
        TierSpec(ReasonerTier.TIER3, 3, 5000, 8192, 8192),
        TierSpec(ReasonerTier.TIER4, 4, MAX_DEADLINE_MS, 16384, 24576),
    ),
)


# {
#   "責務": "辞書のTier Profileを検査して型にする。未知の版・未知の項目・範囲外は拒否する",
#   "処理": ["版と未知の項目を確かめる", "Tierの項目を1件ずつ型にする", "TierProfileの検査に通す"],
#   "引数": {"data": "Profileの辞書"},
#   "戻り値": ["TierProfile"]
# }
def parse_tier_profile(data: Mapping[str, Any]) -> TierProfile:
    if not isinstance(data, Mapping):
        raise DecisionContractError(
            CODE_INVALID_VALUE, "Profileは辞書である必要があります"
        )
    _check_keys(data, {"schema", "schema_version", "profile_version", "tiers"})
    if data.get("schema") != SCHEMA_TIER_PROFILE:
        raise DecisionContractError(CODE_UNSUPPORTED_VERSION, "未知のProfileの版です")
    schema_version = data.get("schema_version")
    # bool は int の部分型のためTrueが1として通ってしまうので、型を先に拒否する。
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != TIER_PROFILE_SCHEMA_VERSION
    ):
        raise DecisionContractError(CODE_UNSUPPORTED_VERSION, "未知の版の整数です")
    version = require_int(
        "profile_version", data.get("profile_version"), 1, MAX_PROFILE_VERSION
    )
    raw_tiers = data.get("tiers")
    if not isinstance(raw_tiers, (list, tuple)):
        raise DecisionContractError(
            CODE_INVALID_VALUE, "tiers は配列である必要があります"
        )
    return TierProfile(
        profile_version=version,
        tiers=tuple(_parse_tier_spec(item) for item in raw_tiers),
    )


# {
#   "責務": "辞書1件をTierSpecにする",
#   "処理": ["項目名を検査する", "Tierの列挙と各整数を範囲で検査する"],
#   "引数": {"item": "Tierの辞書"},
#   "戻り値": ["TierSpec"]
# }
def _parse_tier_spec(item: object) -> TierSpec:
    if not isinstance(item, Mapping):
        raise DecisionContractError(
            CODE_INVALID_VALUE, "Tierは辞書である必要があります"
        )
    _check_keys(
        item,
        {"tier", "max_difficulty", "max_p95_ms", "max_ram_mb", "max_vram_mb"},
    )
    try:
        tier = ReasonerTier(item.get("tier"))
    except (ValueError, TypeError) as exc:
        # 配列などの変換できない値はTypeErrorになるため、同じ拒否に揃える。
        raise DecisionContractError(CODE_INVALID_VALUE, "未知のTierです") from exc
    return TierSpec(
        tier=tier,
        max_difficulty=require_int(
            "max_difficulty", item.get("max_difficulty"), 0, MAX_DIFFICULTY
        ),
        max_p95_ms=require_int("max_p95_ms", item.get("max_p95_ms"), 0, MAX_LATENCY_MS),
        max_ram_mb=require_int("max_ram_mb", item.get("max_ram_mb"), 0, MAX_MEMORY_MB),
        max_vram_mb=require_int(
            "max_vram_mb", item.get("max_vram_mb"), 0, MAX_MEMORY_MB
        ),
    )


# {
#   "責務": "辞書の項目名が既知の集合に収まり、必須の項目が揃うことを確かめる",
#   "処理": ["未知の項目があれば拒否する", "必須の項目が無ければ拒否する"],
#   "引数": {"data": "辞書", "expected": "既知の項目名の集合"},
#   "戻り値": []
# }
def _check_keys(data: Mapping[Any, Any], expected: set[str]) -> None:
    unknown = set(data.keys()) - expected
    if unknown:
        raise DecisionContractError(CODE_UNKNOWN_FIELD, "未知の項目があります")
    missing = expected - set(data.keys())
    if missing:
        raise DecisionContractError(CODE_INVALID_VALUE, "必須の項目が不足しています")


# {
#   "責務": "コストの実測値を表す（#539のCostStatsの代わりに注入する最小の型）",
#   "フィールド": {
#     "p50_ms": "中央値（ms）",
#     "p95_ms": "p95（ms）。p50以上",
#     "ram_mb": "必要なRAM（MB）",
#     "vram_mb": "必要なVRAM（MB）。0はGPUを使わない",
#     "samples": "標本数。MIN_P95_SAMPLES未満は少数標本として未測定扱い（配置しない）"
#   }
# }
@dataclass(frozen=True)
class ModelCostObservation:
    p50_ms: int
    p95_ms: int
    ram_mb: int
    vram_mb: int
    samples: int

    # {
    #   "責務": "コストの値を範囲とp50・p95の順序で検査する",
    #   "処理": ["各整数を範囲で検査する", "p50がp95以下か確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        require_int("p50_ms", self.p50_ms, 0, MAX_LATENCY_MS)
        require_int("p95_ms", self.p95_ms, 0, MAX_LATENCY_MS)
        require_int("ram_mb", self.ram_mb, 0, MAX_MEMORY_MB)
        require_int("vram_mb", self.vram_mb, 0, MAX_MEMORY_MB)
        require_int("samples", self.samples, 0, MAX_SAMPLES)
        if self.p50_ms > self.p95_ms:
            raise DecisionContractError(
                CODE_INVALID_VALUE, "p50はp95以下である必要があります"
            )


# {
#   "責務": "配置の候補（登録・コスト・能力レベル・有効フラグ）を表す。Registry（#441）の代わりに注入する",
#   "フィールド": {
#     "registration": "登録（識別・能力宣言・検証状態・課金）",
#     "cost": "測定済みのコスト（無ければ未測定）",
#     "capability_level": "宣言された能力レベル（扱える難しさの上限。無ければ不明）",
#     "enabled": "利用可否。偽は選ばない"
#   }
# }
@dataclass(frozen=True)
class ModelCandidate:
    registration: ModelRegistration
    cost: ModelCostObservation | None
    capability_level: int | None
    enabled: bool

    # {
    #   "責務": "候補の型と能力レベルの範囲を検査する",
    #   "処理": ["登録の型を確かめる", "コストの型を確かめる", "能力レベルを範囲で検査する", "有効フラグを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.registration, ModelRegistration):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "registration は登録である必要があります"
            )
        if self.cost is not None and not isinstance(self.cost, ModelCostObservation):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "cost は測定値である必要があります"
            )
        if self.capability_level is not None:
            require_int("capability_level", self.capability_level, 0, MAX_DIFFICULTY)
        if not isinstance(self.enabled, bool):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "enabled は真偽である必要があります"
            )


# {
#   "責務": "配置を求める作業（Role・難しさ・リスク・締め切り・予算・Remote許可）を表す",
#   "フィールド": {
#     "role": "必要なRole",
#     "difficulty": "難しさ（0〜4）",
#     "importance": "重要度（0〜4）。記録のみで配置には使わない",
#     "ambiguity": "あいまい度（0〜4。3以上で有効な難しさを1上げる）",
#     "risk": "リスク（highで有効な難しさを1上げる）",
#     "deadline_ms": "締め切り（ms）",
#     "ram_budget_mb": "RAM予算（MB）",
#     "vram_budget_mb": "VRAM予算（MB）。0はGPUを使わない",
#     "remote_enabled": "Remoteの利用が許可されているか"
#   }
# }
@dataclass(frozen=True)
class TaskDifficulty:
    role: ReasonerRole
    difficulty: int
    importance: int
    ambiguity: int
    risk: RiskLevel
    deadline_ms: int
    ram_budget_mb: int
    vram_budget_mb: int
    remote_enabled: bool

    # {
    #   "責務": "要求の値を型と範囲で検査する",
    #   "処理": ["Roleとリスクの型を確かめる", "各整数を範囲で検査する", "Remote許可の型を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.role, ReasonerRole):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "role は列挙である必要があります"
            )
        if not isinstance(self.risk, RiskLevel):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "risk は列挙である必要があります"
            )
        require_int("difficulty", self.difficulty, 0, MAX_DIFFICULTY)
        require_int("importance", self.importance, 0, MAX_DIFFICULTY)
        require_int("ambiguity", self.ambiguity, 0, MAX_DIFFICULTY)
        require_int("deadline_ms", self.deadline_ms, MIN_DEADLINE_MS, MAX_DEADLINE_MS)
        require_int("ram_budget_mb", self.ram_budget_mb, 0, MAX_MEMORY_MB)
        require_int("vram_budget_mb", self.vram_budget_mb, 0, MAX_MEMORY_MB)
        if not isinstance(self.remote_enabled, bool):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "remote_enabled は真偽である必要があります"
            )


# {
#   "責務": "候補1件の不合格の理由を表す",
#   "フィールド": {"model_id": "候補の識別", "code": "理由コード"}
# }
@dataclass(frozen=True)
class Rejection:
    model_id: str
    code: str


# {
#   "責務": "配置判定の結果を表す。配置できない時は理由コードと候補ごとの理由を返す",
#   "フィールド": {
#     "status": "placed・not_placed",
#     "model_id": "配置したModelの識別（配置できない時は無し）",
#     "tier": "配置したTier（配置できない時は無し）",
#     "required_tier": "要求が必要とするTier（有効な難しさが4を超える時は無し）",
#     "effective_difficulty": "リスクとあいまい度を加えた有効な難しさ（上限で丸めない。4を超えれば配置しない）",
#     "reason_code": "配置できなかった全体の理由（配置時は無し）",
#     "rejections": "候補ごとの不合格の理由（model_idの昇順）"
#   }
# }
@dataclass(frozen=True)
class PlacementResult:
    status: PlacementStatus
    model_id: str | None
    tier: ReasonerTier | None
    required_tier: ReasonerTier | None
    effective_difficulty: int
    reason_code: str | None
    rejections: tuple[Rejection, ...]


# {
#   "責務": "信号と理由・出所・目標Tierを表す型（この段階では発行しない）",
#   "フィールド": {
#     "signal": "信号の種類",
#     "reason_code": "理由コード（空でない文字列）",
#     "method_id": "出所のModelの識別",
#     "tier": "出所のTier",
#     "profile_version": "出所のProfileの版",
#     "target_tier": "ESCALATEの目標Tier（現在より高いこと）。他の信号では無し"
#   }
# }
@dataclass(frozen=True)
class EscalationSignal:
    signal: ReasonerSignal
    reason_code: str
    method_id: str
    tier: ReasonerTier
    profile_version: int
    target_tier: ReasonerTier | None

    # {
    #   "責務": "信号の必須項目と目標Tierの関係を検査する",
    #   "処理": ["信号・Tier・理由・出所を型と範囲で検査する", "ESCALATEは現在より高い目標Tierが必要と確かめる", "他の信号は目標Tierを持てないと確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.signal, ReasonerSignal):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "signal は列挙である必要があります"
            )
        if not isinstance(self.tier, ReasonerTier):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "tier は列挙である必要があります"
            )
        if not isinstance(self.reason_code, str) or not self.reason_code:
            raise DecisionContractError(
                CODE_INVALID_VALUE, "reason_code は空でない文字列である必要があります"
            )
        if not isinstance(self.method_id, str) or not self.method_id:
            raise DecisionContractError(
                CODE_INVALID_VALUE, "method_id は空でない文字列である必要があります"
            )
        require_int("profile_version", self.profile_version, 1, MAX_PROFILE_VERSION)
        if self.signal is ReasonerSignal.ESCALATE:
            if not isinstance(self.target_tier, ReasonerTier):
                raise DecisionContractError(
                    CODE_INVALID_VALUE, "ESCALATEには目標Tierが必要です"
                )
            if _tier_index(self.target_tier) <= _tier_index(self.tier):
                raise DecisionContractError(
                    CODE_INVALID_VALUE, "ESCALATEの目標Tierは現在より高い必要があります"
                )
        elif self.target_tier is not None:
            raise DecisionContractError(
                CODE_INVALID_VALUE, "目標Tierは ESCALATE の時だけ持てます"
            )


# {
#   "責務": "Tierの順序の添字を返す",
#   "処理": ["列挙の順の添字を求める"],
#   "引数": {"tier": "Tier"},
#   "戻り値": ["0〜4の整数"]
# }
def _tier_index(tier: ReasonerTier) -> int:
    return _TIER_ORDER.index(tier)


# {
#   "責務": "難しさ・リスク・あいまい度から有効な難しさを決定論的に求める",
#   "処理": ["リスクがhighなら1上げる", "あいまい度が閾値以上なら1上げる", "上限では丸めず、加点後の値をそのまま返す（4を超えれば呼び出し側が配置しない）"],
#   "引数": {"task": "要求"},
#   "戻り値": ["有効な難しさ（0〜6。4を超える値は配置不可）"]
# }
def effective_difficulty(task: TaskDifficulty) -> int:
    bump = 0
    if task.risk is RiskLevel.HIGH:
        bump += 1
    if task.ambiguity >= AMBIGUITY_THRESHOLD:
        bump += 1
    return task.difficulty + bump


# {
#   "責務": "難しさを扱える最小のTierを求める（要求が必要とするTier）",
#   "処理": ["Tierを順に見て、扱える難しさの上限が足りる最初のものを返す"],
#   "引数": {"difficulty": "有効な難しさ（0〜4）", "profile": "Tier Profile"},
#   "戻り値": ["Tier（無ければNone）"]
# }
def _capability_tier(difficulty: int, profile: TierProfile) -> ReasonerTier | None:
    for spec in profile.tiers:
        if difficulty <= spec.max_difficulty:
            return spec.tier
    return None


# {
#   "責務": "測定したコストが収まる最小のTierを求める（p95・RAM・VRAMの3つすべて）",
#   "処理": ["Tierを順に見て、p95・RAM・VRAMの上限がすべて足りる最初のものを返す"],
#   "引数": {"cost": "測定済みのコスト", "profile": "Tier Profile"},
#   "戻り値": ["Tier（どれにも収まらなければNone）"]
# }
def _cost_tier(cost: ModelCostObservation, profile: TierProfile) -> ReasonerTier | None:
    for spec in profile.tiers:
        if (
            cost.p95_ms <= spec.max_p95_ms
            and cost.ram_mb <= spec.max_ram_mb
            and cost.vram_mb <= spec.max_vram_mb
        ):
            return spec.tier
    return None


# {
#   "責務": "コストが判定に使える（測定済みで標本が最低数以上）かを返す。少数標本のp95は使わない",
#   "処理": ["コストが無ければ偽", "標本数が最低数（MIN_P95_SAMPLES）以上なら真"],
#   "引数": {"cost": "測定値（無ければNone）"},
#   "戻り値": ["判定に使えるならTrue"]
# }
def _has_known_cost(cost: ModelCostObservation | None) -> bool:
    return cost is not None and cost.samples >= MIN_P95_SAMPLES


# {
#   "責務": "候補の所属Tierを、コストと能力レベルから決める。Modelのサイズは使わない",
#   "処理": ["コストが無い・標本0なら不明とする", "能力レベルが無ければ不明とする", "コストのTierと能力のTierの大きい方を所属とする", "どちらも求まらなければ上限超えとする"],
#   "引数": {"candidate": "候補", "profile": "Tier Profile"},
#   "戻り値": ["(所属Tier, 理由コード)。所属が決まれば理由はNone"]
# }
def classify_candidate(
    candidate: ModelCandidate, profile: TierProfile = TIER_PROFILE_V1
) -> tuple[ReasonerTier | None, str | None]:
    cost = candidate.cost
    if not _has_known_cost(cost):
        return None, CODE_COST_UNKNOWN
    if candidate.capability_level is None:
        return None, CODE_CAPABILITY_UNKNOWN
    cost_tier = _cost_tier(cost, profile)
    capability_tier = _capability_tier(candidate.capability_level, profile)
    if cost_tier is None or capability_tier is None:
        return None, CODE_ABOVE_TIERS
    if _tier_index(cost_tier) >= _tier_index(capability_tier):
        return cost_tier, None
    return capability_tier, None


# {
#   "責務": "Roleの必要な能力（task・入力・出力）を候補が持つかを返す（例外を出さない）",
#   "処理": ["Roleの必要なtaskと入力を求める", "出力をTASK_OUTPUTから求める", "3つすべてを持つか確かめる"],
#   "引数": {"role": "Role", "registration": "登録"},
#   "戻り値": ["持つならTrue"]
# }
def _has_role_capability(role: ReasonerRole, registration: ModelRegistration) -> bool:
    task, input_kind = ROLE_REQUIREMENTS[role]
    cap = registration.capability
    return (
        task in cap.task_kinds
        and input_kind in cap.input_kinds
        and TASK_OUTPUT[task] in cap.output_kinds
    )


# {
#   "責務": "1候補が要求に合うかを順に検査し、最初の不合格の理由とTierを返す",
#   "処理": ["無効化を確かめる", "Remoteは許可・検証・無料を確かめる", "Roleの能力と能力レベルを確かめる", "コスト・締め切り・GPU・予算を確かめる", "所属Tierを求める"],
#   "引数": {"task": "要求", "candidate": "候補", "difficulty": "有効な難しさ", "profile": "Tier Profile"},
#   "戻り値": ["(理由コード, 所属Tier)。合格なら理由はNone"]
# }
def _judge(
    task: TaskDifficulty,
    candidate: ModelCandidate,
    difficulty: int,
    profile: TierProfile,
) -> tuple[str | None, ReasonerTier | None]:
    registration = candidate.registration
    if not candidate.enabled:
        return CODE_DISABLED, None
    if registration.capability.location is CapabilityLocation.REMOTE:
        if not task.remote_enabled:
            return CODE_REMOTE_DISABLED, None
        if registration.verification is not ModelVerification.VERIFIED:
            return CODE_REMOTE_UNVERIFIED, None
        if registration.billing is not ModelBilling.FREE:
            return CODE_REMOTE_BILLED, None
    if not _has_role_capability(task.role, registration):
        return CODE_CAPABILITY_MISSING, None
    if candidate.capability_level is None:
        return CODE_CAPABILITY_UNKNOWN, None
    if candidate.capability_level < difficulty:
        return CODE_CAPABILITY_INSUFFICIENT, None
    cost = candidate.cost
    if not _has_known_cost(cost):
        return CODE_COST_UNKNOWN, None
    if cost.p95_ms > task.deadline_ms:
        return CODE_DEADLINE_TOO_SHORT, None
    if registration.capability.requires_gpu and task.vram_budget_mb == 0:
        return CODE_GPU_NOT_ALLOWED, None
    if cost.ram_mb > task.ram_budget_mb:
        return CODE_RAM_EXCEEDED, None
    if cost.vram_mb > task.vram_budget_mb:
        return CODE_VRAM_EXCEEDED, None
    tier, code = classify_candidate(candidate, profile)
    if tier is None:
        return code, None
    return None, tier


# {
#   "責務": "要求に対して候補を決定論的に配置する。能力不足・不明・コスト不明は配置しない（fail closed）",
#   "処理": ["候補の識別の重複を拒否する", "候補を識別の昇順に並べる", "有効な難しさと必要なTierを求める", "各候補を検査し、合格と不合格の理由を集める", "合格した候補のうち（Tier、p95、識別）が最小のものを選ぶ"],
#   "引数": {"task": "要求", "candidates": "候補の列（順序に依らず結果は同じ）", "profile": "Tier Profile"},
#   "戻り値": ["PlacementResult"]
# }
def place_task(
    task: TaskDifficulty,
    candidates: Sequence[ModelCandidate],
    profile: TierProfile = TIER_PROFILE_V1,
) -> PlacementResult:
    if not isinstance(task, TaskDifficulty):
        raise DecisionContractError(
            CODE_INVALID_VALUE, "task は要求である必要があります"
        )
    items = list(candidates)
    _check_unique_ids(items)
    ordered = sorted(items, key=lambda c: c.registration.model_id)
    difficulty = effective_difficulty(task)
    if difficulty > MAX_DIFFICULTY:
        # 上限へ丸めると要求が弱くなるため、最上位のTierを超える要求は全候補を配置しない。
        return PlacementResult(
            PlacementStatus.NOT_PLACED,
            None,
            None,
            None,
            difficulty,
            CODE_DIFFICULTY_ABOVE_TIERS,
            tuple(
                Rejection(c.registration.model_id, CODE_DIFFICULTY_ABOVE_TIERS)
                for c in ordered
            ),
        )
    required = _capability_tier(difficulty, profile)
    if required is None:
        raise DecisionContractError(CODE_INVALID_VALUE, "必要なTierがありません")
    if not ordered:
        return PlacementResult(
            PlacementStatus.NOT_PLACED,
            None,
            None,
            required,
            difficulty,
            CODE_NO_CANDIDATES,
            (),
        )
    eligible: list[tuple[int, int, str, ReasonerTier]] = []
    rejections: list[Rejection] = []
    for candidate in ordered:
        model_id = candidate.registration.model_id
        code, tier = _judge(task, candidate, difficulty, profile)
        if tier is None:
            rejections.append(Rejection(model_id, code or CODE_NO_ELIGIBLE))
            continue
        p95 = candidate.cost.p95_ms if candidate.cost is not None else 0
        eligible.append((_tier_index(tier), p95, model_id, tier))
    if not eligible:
        return PlacementResult(
            PlacementStatus.NOT_PLACED,
            None,
            None,
            required,
            difficulty,
            CODE_NO_ELIGIBLE,
            tuple(rejections),
        )
    _, _, chosen_id, chosen_tier = min(eligible)
    return PlacementResult(
        PlacementStatus.PLACED,
        chosen_id,
        chosen_tier,
        required,
        difficulty,
        None,
        tuple(rejections),
    )


# {
#   "責務": "候補の識別が重複していないことを確かめる",
#   "処理": ["識別を集め、重複があれば拒否する"],
#   "引数": {"candidates": "候補の列"},
#   "戻り値": []
# }
def _check_unique_ids(candidates: Sequence[ModelCandidate]) -> None:
    seen: set[str] = set()
    for candidate in candidates:
        if not isinstance(candidate, ModelCandidate):
            raise DecisionContractError(
                CODE_INVALID_VALUE, "候補は ModelCandidate である必要があります"
            )
        model_id = candidate.registration.model_id
        if model_id in seen:
            raise DecisionContractError(
                CODE_DUPLICATE_MODEL, f"{model_id} が重複しています"
            )
        seen.add(model_id)


# {
#   "責務": "候補をTierごとに並べる。同じTierに複数のModelを置けることを示す",
#   "処理": ["識別の重複を拒否する", "各候補の所属Tierを求める", "Tierごとに識別の昇順で集める", "所属できない候補は理由と一緒に返す"],
#   "引数": {"candidates": "候補の列", "profile": "Tier Profile"},
#   "戻り値": ["(Tierごとの識別の列, 所属できない候補の理由の列)"]
# }
def group_by_tier(
    candidates: Sequence[ModelCandidate],
    profile: TierProfile = TIER_PROFILE_V1,
) -> tuple[dict[ReasonerTier, tuple[str, ...]], tuple[Rejection, ...]]:
    _check_unique_ids(candidates)
    members: dict[ReasonerTier, list[str]] = {tier: [] for tier in _TIER_ORDER}
    unclassified: list[Rejection] = []
    for candidate in sorted(candidates, key=lambda c: c.registration.model_id):
        model_id = candidate.registration.model_id
        tier, code = classify_candidate(candidate, profile)
        if tier is None:
            unclassified.append(Rejection(model_id, code or CODE_NO_ELIGIBLE))
        else:
            members[tier].append(model_id)
    groups = {tier: tuple(ids) for tier, ids in members.items()}
    return groups, tuple(unclassified)
