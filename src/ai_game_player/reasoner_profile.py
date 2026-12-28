"""版つきReasonerProfile（利用者が組むRoleごとのstack）の型と検証（Issue #585）。

設計: doc/design/issue-585-reasoner-profile.md
Profileは識別子と数値だけを持ち、秘密値・認証情報は持たない。検証は登録（ModelRegistration）と
同意（RemoteConsentChecker）を引数で受け取り、ネットワーク・GPU・時計・ファイルには触れない。
保存・実行経路への配線は含まない。検証が通ったstackは不変のReasonerRoutingSnapshotになる。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
import re
from typing import Any, Protocol

from ai_game_player.decision_provider_contract import (
    MAX_DEADLINE_MS,
    MIN_DEADLINE_MS,
    DecisionContractError,
    _check_known_keys,
    _require_bool,
    _to_enum,
)
from ai_game_player.external_agent_runner import is_secret_name
from ai_game_player.inference_capability_v2 import (
    CapabilityLocation,
    InferenceCapabilityV2,
)
from ai_game_player.inference_task_v2 import (
    TASK_OUTPUT,
    InputKind,
    TaskKind,
    require_int,
)

# Profileの版の識別子。要求の版（reasoner_profile/v1）として扱う。
SCHEMA_REASONER_PROFILE = "reasoner_profile/v1"
# Profileの整数の版。未知の版は拒否する（fail closed）。
REASONER_PROFILE_SCHEMA_VERSION = 1
# Profileの版（利用者が上げる整数）の上限。
MAX_PROFILE_VERSION = 1_000_000
# Roleごとの1手番の呼び出し上限の範囲。
MIN_CALLS = 1
MAX_CALLS = 8
# Roleごとのfallbackの件数の上限。
MAX_FALLBACKS = 2
# 同意の区分（Remoteへ送る推論の要求）。宛先はModelのmodel_id。
REASONER_REMOTE_DATA_CLASS = "reasoner_request"
# 識別子（model_id・profile_id）の形。
_IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,63}")
# Profileの必須の項目。
_PROFILE_KEYS = frozenset(
    {"schema", "schema_version", "profile_id", "profile_version", "roles"}
)
# Role配置の項目。
_ROLE_KEYS = frozenset(
    {"role", "enabled", "primary", "fallbacks", "deadline_ms", "max_calls"}
)

# 拒否理由のコード（DecisionContractErrorのcodeに入る）。
CODE_UNSUPPORTED_VERSION = "unsupported_version"
CODE_UNKNOWN_FIELD = "unknown_field"
CODE_SECRET_FIELD_REJECTED = "secret_field_rejected"
CODE_SECRET_VALUE_REJECTED = "secret_value_rejected"
CODE_DUPLICATE_ROLE = "duplicate_role"
CODE_MISSING_ROLE = "missing_role"
CODE_UNREGISTERED_MODEL = "unregistered_model"
CODE_FALLBACK_CONFLICT = "fallback_conflict"
CODE_CAPABILITY_MISSING = "capability_missing"
CODE_DEADLINE_TOO_SHORT = "deadline_too_short"
CODE_REMOTE_IN_FALLBACK = "remote_in_fallback"
CODE_REMOTE_UNVERIFIED = "remote_unverified"
CODE_REMOTE_BILLED = "remote_billed"
CODE_REMOTE_CONSENT_REQUIRED = "remote_consent_required"


# {
#   "責務": "Roleの種類を表す。Roleごとに必要な能力が1つに決まる",
#   "フィールド": {"値": "semantic_encoder・realtime_decision・small・general・heavy・vision・strategic_backgroundの固定7種類"}
# }
class ReasonerRole(str, Enum):
    SEMANTIC_ENCODER = "semantic_encoder"
    REALTIME_DECISION = "realtime_decision"
    SMALL = "small"
    GENERAL = "general"
    HEAVY = "heavy"
    VISION = "vision"
    STRATEGIC_BACKGROUND = "strategic_background"


# Roleごとに必要な（task kind, 入力の種類）。出力はTASK_OUTPUTから求める。
ROLE_REQUIREMENTS: dict[ReasonerRole, tuple[TaskKind, InputKind]] = {
    ReasonerRole.SEMANTIC_ENCODER: (TaskKind.TEXT_EMBED, InputKind.INLINE_TEXT),
    ReasonerRole.REALTIME_DECISION: (
        TaskKind.CANDIDATE_DECISION,
        InputKind.CANDIDATE_SET,
    ),
    ReasonerRole.SMALL: (TaskKind.TEXT_CLASSIFY, InputKind.INLINE_TEXT),
    ReasonerRole.GENERAL: (TaskKind.TEXT_REASON, InputKind.INLINE_TEXT),
    ReasonerRole.HEAVY: (TaskKind.STRUCTURED_REASONING, InputKind.INLINE_TEXT),
    ReasonerRole.VISION: (TaskKind.VISUAL_QUESTION_ANSWER, InputKind.RESOURCE_REF),
    ReasonerRole.STRATEGIC_BACKGROUND: (TaskKind.PLAN, InputKind.INLINE_TEXT),
}


# {
#   "責務": "登録Modelの検証状態を表す。未検証のRemoteは拒否の対象にする",
#   "フィールド": {"値": "verified・unverifiedの固定2種類"}
# }
class ModelVerification(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"


# {
#   "責務": "登録Modelの課金状態を表す。unknownは課金ありとして扱う（fail closed）",
#   "フィールド": {"値": "free・billed・unknownの固定3種類"}
# }
class ModelBilling(str, Enum):
    FREE = "free"
    BILLED = "billed"
    UNKNOWN = "unknown"


# {
#   "責務": "検証の入力として注入される登録Modelを表す（#441のRegistry実装まで、この型を入力にする）",
#   "フィールド": {
#     "model_id": "Modelの識別。capability.provider_idと一致させる",
#     "capability": "受け付けるtask・入力・出力・p95の宣言（#523の型）",
#     "verification": "検証状態",
#     "billing": "課金状態"
#   }
# }
@dataclass(frozen=True)
class ModelRegistration:
    model_id: str
    capability: InferenceCapabilityV2
    verification: ModelVerification
    billing: ModelBilling

    # {
    #   "責務": "登録の値を検査し、列挙へ正規化する",
    #   "処理": ["model_idの形を検査する", "capabilityのprovider_idと一致するか確かめる", "検証状態と課金状態を列挙へ変換する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _check_identifier("model_id", self.model_id)
        if not isinstance(self.capability, InferenceCapabilityV2):
            raise DecisionContractError(
                "invalid_value",
                "capability はInferenceCapabilityV2である必要があります",
            )
        if self.capability.provider_id != self.model_id:
            raise DecisionContractError(
                "invalid_value", "model_idとcapability.provider_idが一致しません"
            )
        object.__setattr__(
            self,
            "verification",
            _to_enum(ModelVerification, self.verification, "verification"),
        )
        object.__setattr__(
            self, "billing", _to_enum(ModelBilling, self.billing, "billing")
        )

    # {
    #   "責務": "登録Modelが宛先として外へ送られるRemoteかを返す",
    #   "処理": ["capabilityのlocationを見る"],
    #   "引数": [],
    #   "戻り値": ["Remoteならtrue"]
    # }
    @property
    def is_remote(self) -> bool:
        return self.capability.location is CapabilityLocation.REMOTE


# {
#   "責務": "Remote Modelへの送信の同意を問い合わせる口（#226のConsentStoreと同じ形）",
#   "フィールド": {"is_granted": "区分と宛先の組に同意があるかを返す関数"}
# }
class RemoteConsentChecker(Protocol):
    # {
    #   "責務": "区分と宛先の組に同意があるかを返す",
    #   "処理": ["同意の設定を読む（実装側）", "同意の有無を返す"],
    #   "引数": {"data_class": "区分", "destination": "宛先（model_id）"},
    #   "戻り値": ["同意の有無（bool）"]
    # }
    def is_granted(self, data_class: str, destination: str) -> bool: ...


# {
#   "責務": "Roleごとの配置（primary・fallback・締め切り・呼び出し上限）を表す",
#   "フィールド": {
#     "role": "Role",
#     "enabled": "使うか。falseの時primaryは無く、fallbackは空",
#     "primary": "最初に使うModelの識別（無効の時はNone）",
#     "fallbacks": "primaryが使えない時の順番（Localだけ。0〜2件）",
#     "deadline_ms": "このRoleの締め切り（ms）",
#     "max_calls": "このRoleで1手番に呼べる上限"
#   }
# }
@dataclass(frozen=True)
class RoleAssignment:
    role: ReasonerRole
    enabled: bool
    primary: str | None
    fallbacks: tuple[str, ...]
    deadline_ms: int
    max_calls: int

    # {
    #   "責務": "配置の値を型と範囲で検査し、列挙と組へ正規化する",
    #   "処理": ["Roleを列挙へ変換する", "enabledを真偽として検査する", "primaryと有効・無効の整合を検査する", "fallbackの件数と形を検査する", "締め切りと呼び出し上限の範囲を検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        object.__setattr__(self, "role", _to_enum(ReasonerRole, self.role, "role"))
        _require_bool("enabled", self.enabled)
        fallbacks = _as_tuple("fallbacks", self.fallbacks)
        object.__setattr__(self, "fallbacks", fallbacks)
        if self.enabled:
            if self.primary is None:
                raise DecisionContractError(
                    "invalid_value", f"{self.role.value} は有効なのでprimaryが必要です"
                )
        else:
            if self.primary is not None or fallbacks:
                raise DecisionContractError(
                    "invalid_value", f"{self.role.value} は無効なので配置を置けません"
                )
        if self.primary is not None:
            _check_identifier("primary", self.primary)
        if len(fallbacks) > MAX_FALLBACKS:
            raise DecisionContractError(
                "limit_exceeded", f"fallbacksは{MAX_FALLBACKS}件以内にしてください"
            )
        for item in fallbacks:
            _check_identifier("fallbacks", item)
        require_int("deadline_ms", self.deadline_ms, MIN_DEADLINE_MS, MAX_DEADLINE_MS)
        require_int("max_calls", self.max_calls, MIN_CALLS, MAX_CALLS)

    # {
    #   "責務": "配置を辞書（JSONへ入れられる形）にする",
    #   "処理": ["列挙を値へ変換する", "fallbackを配列にする"],
    #   "引数": [],
    #   "戻り値": ["配置の辞書"]
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role.value,
            "enabled": self.enabled,
            "primary": self.primary,
            "fallbacks": list(self.fallbacks),
            "deadline_ms": self.deadline_ms,
            "max_calls": self.max_calls,
        }


# {
#   "責務": "版つきのstack（利用者が組むRoleごとの配置の全体）を表す",
#   "フィールド": {
#     "profile_id": "Profileの識別",
#     "profile_version": "Profileの版（利用者が上げる整数）",
#     "roles": "Roleごとの配置。7 Roleがちょうど1件ずつ現れる"
#   }
# }
@dataclass(frozen=True)
class ReasonerProfile:
    profile_id: str
    profile_version: int
    roles: tuple[RoleAssignment, ...]

    # {
    #   "責務": "Profileの値を検査する（識別子・版・Roleの重複と欠落）",
    #   "処理": ["profile_idの形を検査する", "profile_versionの範囲を検査する", "Roleの配置の型を検査する", "Roleの重複を拒否する", "必要な7 Roleの欠落を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _check_identifier("profile_id", self.profile_id)
        require_int("profile_version", self.profile_version, 1, MAX_PROFILE_VERSION)
        roles = _as_tuple("roles", self.roles)
        if not all(isinstance(item, RoleAssignment) for item in roles):
            raise DecisionContractError(
                "invalid_value", "roles は配置の列である必要があります"
            )
        seen: set[ReasonerRole] = set()
        for item in roles:
            if item.role in seen:
                raise DecisionContractError(
                    CODE_DUPLICATE_ROLE, f"Roleが重複しています: {item.role.value}"
                )
            seen.add(item.role)
        missing = [role.value for role in ReasonerRole if role not in seen]
        if missing:
            raise DecisionContractError(
                CODE_MISSING_ROLE, f"Roleが不足しています: {', '.join(missing)}"
            )
        object.__setattr__(self, "roles", roles)

    # {
    #   "責務": "辞書からProfileを作る。版・秘密らしい項目名・未知の項目を先に拒否する",
    #   "処理": ["辞書であることを確かめる", "秘密らしい項目名を拒否する", "schemaと版を確かめる", "未知の項目を拒否する", "Roleごとの配置を作り、型の検査を通す"],
    #   "引数": {"data": "JSONを読んだ辞書"},
    #   "戻り値": ["ReasonerProfile"]
    # }
    @classmethod
    def from_dict(cls, data: object) -> ReasonerProfile:
        if not isinstance(data, Mapping):
            raise DecisionContractError(
                "invalid_value", "Profileは辞書である必要があります"
            )
        _reject_secret_keys(data)
        if data.get("schema") != SCHEMA_REASONER_PROFILE:
            raise DecisionContractError(CODE_UNSUPPORTED_VERSION, "未対応のschemaです")
        if data.get("schema_version") != REASONER_PROFILE_SCHEMA_VERSION or isinstance(
            data.get("schema_version"), bool
        ):
            raise DecisionContractError(
                CODE_UNSUPPORTED_VERSION, "未対応のschema_versionです"
            )
        _check_known_keys(dict(data), set(_PROFILE_KEYS))
        raw_roles = _as_tuple("roles", data.get("roles"))
        roles = tuple(_role_from_dict(item) for item in raw_roles)
        return cls(
            profile_id=data.get("profile_id"),  # type: ignore[arg-type]
            profile_version=data.get("profile_version"),  # type: ignore[arg-type]
            roles=roles,
        )

    # {
    #   "責務": "Profileを、JSONへ入れられる辞書にする",
    #   "処理": ["schemaと版を付ける", "各Roleの配置を辞書にする"],
    #   "引数": [],
    #   "戻り値": ["Profileの辞書（allow_nan=Falseで往復できる）"]
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_REASONER_PROFILE,
            "schema_version": REASONER_PROFILE_SCHEMA_VERSION,
            "profile_id": self.profile_id,
            "profile_version": self.profile_version,
            "roles": [item.to_dict() for item in self.roles],
        }


# {
#   "責務": "検証が通ったRoleの経路を不変の値として表す（#440のCascadeが読む表）",
#   "フィールド": {
#     "role": "Role",
#     "enabled": "使うか",
#     "primary": "最初に使うModel（無効の時はNone）",
#     "fallbacks": "fallbackの順番",
#     "deadline_ms": "締め切り（ms）",
#     "max_calls": "呼び出し上限"
#   }
# }
@dataclass(frozen=True)
class RoleRoute:
    role: ReasonerRole
    enabled: bool
    primary: str | None
    fallbacks: tuple[str, ...]
    deadline_ms: int
    max_calls: int


# {
#   "責務": "検証が通ったstackの不変なスナップショット（保存の前後で同じ値を読めるようにする）",
#   "フィールド": {
#     "profile_id": "元のProfileの識別",
#     "profile_version": "元のProfileの版",
#     "routes": "Roleごとの経路（Profileの順）"
#   }
# }
@dataclass(frozen=True)
class ReasonerRoutingSnapshot:
    profile_id: str
    profile_version: int
    routes: tuple[RoleRoute, ...]


# {
#   "責務": "Profileを登録・同意と照らし合わせて検証し、不変のRouting Snapshotを返す。最初に失敗した理由で拒否する",
#   "処理": ["有効なRoleのmodel_idが登録にあるか見る", "fallbackの重複を見る", "Roleの必要な能力を見る", "締め切りがp95以上か見る", "Remoteのfallbackを拒否する", "Remoteの検証状態と課金を見る", "Remote primaryの同意を見る（既定は拒否）", "Routeを組んで返す"],
#   "引数": {
#     "profile": "検査するReasonerProfile",
#     "registry": "model_id→ModelRegistrationの辞書（注入）",
#     "consent": "Remote同意の問い合わせ口。Noneなら同意なしとして扱う"
#   },
#   "戻り値": ["ReasonerRoutingSnapshot"]
# }
def validate_reasoner_profile(
    profile: ReasonerProfile,
    registry: Mapping[str, ModelRegistration],
    consent: RemoteConsentChecker | None = None,
) -> ReasonerRoutingSnapshot:
    active = [item for item in profile.roles if item.enabled]
    for item in active:
        for model_id in _models_of(item):
            _check_registered(model_id, registry)
    for item in active:
        models = _models_of(item)
        if len(set(models)) != len(models):
            raise DecisionContractError(
                CODE_FALLBACK_CONFLICT,
                f"{item.role.value} のfallbackがprimaryと重複しています",
            )
    for item in active:
        task, input_kind = ROLE_REQUIREMENTS[item.role]
        for model_id in _models_of(item):
            _check_capability(item.role, registry[model_id], task, input_kind)
    for item in active:
        for model_id in _models_of(item):
            entry = registry[model_id]
            if item.deadline_ms < entry.capability.p95_latency_ms:
                raise DecisionContractError(
                    CODE_DEADLINE_TOO_SHORT,
                    f"{item.role.value} の締め切りがModelのp95より短いです",
                )
    for item in active:
        for model_id in item.fallbacks:
            if registry[model_id].is_remote:
                raise DecisionContractError(
                    CODE_REMOTE_IN_FALLBACK,
                    f"{item.role.value} のfallbackにRemote Modelは置けません",
                )
    for item in active:
        for model_id in _models_of(item):
            entry = registry[model_id]
            if not entry.is_remote:
                continue
            if entry.verification is not ModelVerification.VERIFIED:
                raise DecisionContractError(
                    CODE_REMOTE_UNVERIFIED, "未検証のRemote Modelは使えません"
                )
            if entry.billing is not ModelBilling.FREE:
                raise DecisionContractError(
                    CODE_REMOTE_BILLED,
                    "課金ありまたは課金不明のRemote Modelは使えません",
                )
    for item in active:
        if item.primary is not None and registry[item.primary].is_remote:
            if consent is None or not consent.is_granted(
                REASONER_REMOTE_DATA_CLASS, item.primary
            ):
                raise DecisionContractError(
                    CODE_REMOTE_CONSENT_REQUIRED,
                    f"{item.role.value} のRemote Modelへの同意がありません",
                )
    routes = tuple(
        RoleRoute(
            role=item.role,
            enabled=item.enabled,
            primary=item.primary,
            fallbacks=item.fallbacks,
            deadline_ms=item.deadline_ms,
            max_calls=item.max_calls,
        )
        for item in profile.roles
    )
    return ReasonerRoutingSnapshot(
        profile_id=profile.profile_id,
        profile_version=profile.profile_version,
        routes=routes,
    )


# {
#   "責務": "1件の配置の辞書を検査して配置にする",
#   "処理": ["辞書であることを確かめる", "秘密らしい項目名を拒否する", "未知の項目を拒否する", "RoleAssignmentを作る"],
#   "引数": {"data": "配置の辞書"},
#   "戻り値": ["RoleAssignment"]
# }
def _role_from_dict(data: object) -> RoleAssignment:
    if not isinstance(data, Mapping):
        raise DecisionContractError(
            "invalid_value", "Role配置は辞書である必要があります"
        )
    _reject_secret_keys(data)
    _check_known_keys(dict(data), set(_ROLE_KEYS))
    primary = data.get("primary")
    return RoleAssignment(
        role=data.get("role"),  # type: ignore[arg-type]
        enabled=data.get("enabled"),  # type: ignore[arg-type]
        primary=primary,  # type: ignore[arg-type]
        fallbacks=tuple(_as_tuple("fallbacks", data.get("fallbacks"))),
        deadline_ms=data.get("deadline_ms"),  # type: ignore[arg-type]
        max_calls=data.get("max_calls"),  # type: ignore[arg-type]
    )


# {
#   "責務": "秘密らしい名前の項目を、型の検査より前に拒否する",
#   "処理": ["辞書の項目名を1件ずつ見る", "秘密らしい名前があれば拒否する"],
#   "引数": {"data": "項目を持つ辞書"},
#   "戻り値": []
# }
def _reject_secret_keys(data: Mapping[Any, Any]) -> None:
    for key in data:
        if isinstance(key, str) and is_secret_name(key):
            raise DecisionContractError(
                CODE_SECRET_FIELD_REJECTED, "秘密らしい項目名は使えません"
            )


# {
#   "責務": "識別子（model_id・profile_id・primary）の形と秘密らしさを検査する",
#   "処理": ["形が識別子の正規表現に一致するか見る", "秘密らしい名前を含まないか見る"],
#   "引数": {"name": "項目名", "value": "検査する値"},
#   "戻り値": []
# }
def _check_identifier(name: str, value: object) -> None:
    if not isinstance(value, str) or not _IDENTIFIER_PATTERN.fullmatch(value):
        raise DecisionContractError(
            "invalid_value",
            f"{name} は識別子の形（小文字で始まる英数字_-）である必要があります",
        )
    if is_secret_name(value):
        raise DecisionContractError(
            CODE_SECRET_VALUE_REJECTED, f"{name} に秘密らしい名前は使えません"
        )


# {
#   "責務": "値を列（タプル）にする。文字列や辞書は列として扱わない",
#   "処理": ["文字列と辞書を拒否する", "列をタプルにする"],
#   "引数": {"name": "項目名", "value": "列であるべき値"},
#   "戻り値": ["タプル"]
# }
def _as_tuple(name: str, value: object) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise DecisionContractError("invalid_value", f"{name} は列である必要があります")
    return tuple(value)


# {
#   "責務": "Roleのfallbackを含むすべてのmodel_idの登録があるかを確かめる",
#   "処理": ["秘密らしい名前を拒否する", "登録が無い・宣言のmodel_idと一致しない時は拒否する"],
#   "引数": {"model_id": "確かめるmodel_id", "registry": "登録の辞書"},
#   "戻り値": []
# }
def _check_registered(model_id: str, registry: Mapping[str, ModelRegistration]) -> None:
    if is_secret_name(model_id):
        raise DecisionContractError(
            CODE_SECRET_VALUE_REJECTED, "model_id に秘密らしい名前は使えません"
        )
    entry = registry.get(model_id)
    if entry is None or entry.model_id != model_id:
        raise DecisionContractError(
            CODE_UNREGISTERED_MODEL, f"未登録のModelです: {model_id}"
        )


# {
#   "責務": "Modelが、Roleに必要な（task・入力・出力）を持つかを確かめる",
#   "処理": ["task kindが宣言にあるか見る", "入力の種類が宣言にあるか見る", "TASK_OUTPUTの出力が宣言にあるか見る"],
#   "引数": {"role": "Role", "entry": "登録Model", "task": "必要なtask kind", "input_kind": "必要な入力の種類"},
#   "戻り値": []
# }
def _check_capability(
    role: ReasonerRole,
    entry: ModelRegistration,
    task: TaskKind,
    input_kind: InputKind,
) -> None:
    cap = entry.capability
    needed_output = TASK_OUTPUT[task]
    if (
        task not in cap.task_kinds
        or input_kind not in cap.input_kinds
        or needed_output not in cap.output_kinds
    ):
        raise DecisionContractError(
            CODE_CAPABILITY_MISSING,
            f"{role.value} に必要な能力が{entry.model_id}にありません",
        )


# {
#   "責務": "配置が使うModelの識別を、primary・fallbackの順で列にする",
#   "処理": ["primaryがあれば先頭に置く", "fallbackを順に続ける"],
#   "引数": {"item": "Roleの配置"},
#   "戻り値": ["model_idのタプル"]
# }
def _models_of(item: RoleAssignment) -> tuple[str, ...]:
    if item.primary is None:
        return item.fallbacks
    return (item.primary, *item.fallbacks)
