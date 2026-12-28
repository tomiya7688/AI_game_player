"""安全機能の階層分類（LOCKED/GUARDED/OPTIONAL）と版つきPolicy契約（Issue #518）。

純粋な契約だけを持ち、実行経路からは使わない。全て拒否側（fail-closed）で判定する。
Executor境界での強制は#519、GUARDEDの緩和の保存と期限は#520が担当する。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any, TypeVar

from ai_game_player.stage_envelope import StageEnvelopeError
from ai_game_player.stage_envelope_codec import (
    _decode_utf8_text,
    _object_without_duplicate_keys,
    _reject_excessive_nesting,
    _reject_non_finite_constant,
)

SAFETY_TIER_SCHEMA_VERSION = 1
SAFETY_TIER_MAX_ENCODED_BYTES = 262_144
SAFETY_TIER_MAX_ITEMS = 64
_LOCKED_PREFIX = "kernel."
_ID_PATTERN = re.compile(r"[a-z][a-z0-9_.]{0,127}")
_SURFACE_PATTERN = re.compile(r"[a-z][a-z0-9_.]{0,63}:[A-Za-z0-9_.+]{1,127}")
_CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")
_TABLE_FIELDS = ("schema_version", "generation", "capabilities")
_CAPABILITY_FIELDS = (
    "capability_id",
    "tier",
    "authority",
    "operations",
    "required_conditions",
    "surfaces",
    "evidence",
)
_PROFILE_FIELDS = ("schema_version", "generation", "changes")
_CHANGE_FIELDS = ("capability_id", "operation", "reason")
_E = TypeVar("_E", bound=Enum)


# {
#   "責務": "SafetyTier: 安全機能を外せる度合いの3階層を表す",
#   "フィールド": {
#     "LOCKED": "外せない",
#     "GUARDED": "Expertが必須条件を満たした時だけ変えられる",
#     "OPTIONAL": "利用者が自由に切り替えられる"
#   }
# }
class SafetyTier(str, Enum):
    LOCKED = "locked"
    GUARDED = "guarded"
    OPTIONAL = "optional"


# {
#   "責務": "PolicyAuthority: 変更に必要な権限と、変更する者が持つ権限を表す",
#   "フィールド": {
#     "NONE": "権限なし。AIプレイヤーやPluginもこれに当たる",
#     "USER": "通常の利用者",
#     "EXPERT": "Expert/Developerの利用者"
#   }
# }
class PolicyAuthority(str, Enum):
    NONE = "none"
    USER = "user"
    EXPERT = "expert"


# {
#   "責務": "PolicyOperation: 安全機能に対する変更の種類を表す",
#   "フィールド": {
#     "TIGHTEN/RELAX": "上限などを厳しくする、緩める",
#     "DISABLE": "無効にする",
#     "ADD/REMOVE/REORDER": "構成へ加える、外す、順序を変える"
#   }
# }
class PolicyOperation(str, Enum):
    TIGHTEN = "tighten"
    RELAX = "relax"
    DISABLE = "disable"
    ADD = "add"
    REMOVE = "remove"
    REORDER = "reorder"


# {
#   "責務": "PolicyCondition: 変更の前にhostが確認する条件の名前を表す",
#   "フィールド": {
#     "EXPERT_CONFIRMED": "Expertが明示的に確認した",
#     "RISK_WARNING_SHOWN": "外す内容と危険を表示した",
#     "PROFILE_RECORDED": "変更をProfileへ記録した",
#     "GAME_SCOPE_SET": "対象ゲームを限定した",
#     "LIFETIME_SET": "期限、またはsessionだけか永続かを決めた",
#     "STOP_ORIGIN_VERIFIED": "停止キーの入力が利用者によるものか区別できる"
#   }
# }
class PolicyCondition(str, Enum):
    EXPERT_CONFIRMED = "expert_confirmed"
    RISK_WARNING_SHOWN = "risk_warning_shown"
    PROFILE_RECORDED = "profile_recorded"
    GAME_SCOPE_SET = "game_scope_set"
    LIFETIME_SET = "lifetime_set"
    STOP_ORIGIN_VERIFIED = "stop_origin_verified"


GUARDED_CONDITIONS = frozenset(PolicyCondition) - {PolicyCondition.STOP_ORIGIN_VERIFIED}
# 階層ごとの権限、許す操作の上限、必須条件の下限。
_TIER_RULES = {
    SafetyTier.LOCKED: (PolicyAuthority.NONE, frozenset(), frozenset()),
    SafetyTier.GUARDED: (
        PolicyAuthority.EXPERT,
        frozenset(
            {PolicyOperation.TIGHTEN, PolicyOperation.RELAX, PolicyOperation.DISABLE}
        ),
        GUARDED_CONDITIONS,
    ),
    SafetyTier.OPTIONAL: (
        PolicyAuthority.USER,
        frozenset(PolicyOperation),
        frozenset(),
    ),
}
_STRENGTH = {SafetyTier.OPTIONAL: 0, SafetyTier.GUARDED: 1, SafetyTier.LOCKED: 2}
# 停止経路はLOCKEDだが、停止に使うキー自体はLOCKEDにしない（#435）。
_STOP_HOTKEY_SURFACES = frozenset(
    {"safety_guard.key:F12", "safety_guard.key:ESC", "safety_guard.key:ESCAPE"}
)


# {
#   "責務": "SafetyTierError: 分類やProfileを拒否した理由を機械判定できるcodeで伝える",
#   "フィールド": {"code": "拒否の分類。一覧は設計書issue-518にある"}
# }
class SafetyTierError(ValueError):
    # {
    #   "責務": "__init__: codeと理由を保持する",
    #   "処理": "codeを属性へ保存し、理由文の先頭に付ける",
    #   "引数": {"code": "拒否の分類", "message": "違反の説明"},
    #   "戻り値": []
    # }
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


# {
#   "責務": "PolicyCapability: 1つの安全機能の階層と、変更してよい範囲を保持する",
#   "フィールド": {
#     "capability_id": "機能のID。kernel.で始まるものだけがLOCKED",
#     "tier": "階層",
#     "authority": "変更に必要な権限",
#     "operations": "許す操作",
#     "required_conditions": "変更に必要な条件の全て",
#     "surfaces": "実装側の拒否code・検査名・設定項目の名前",
#     "evidence": "分類の根拠"
#   }
# }
@dataclass(frozen=True)
class PolicyCapability:
    capability_id: str
    tier: SafetyTier
    authority: PolicyAuthority
    operations: frozenset[PolicyOperation]
    required_conditions: frozenset[PolicyCondition]
    surfaces: tuple[str, ...]
    evidence: str

    # {
    #   "責務": "__post_init__: 型と、階層の規則への適合を検査する",
    #   "処理": "IDの接頭辞、権限、操作、条件が階層の規則に収まるか確かめ、停止キーのLOCKED化も拒否する",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "SafetyTierError: malformed、duplicate、misclassified"
    # }
    def __post_init__(self) -> None:
        _id(self.capability_id)
        _text(self.evidence, "evidence")
        _instance(self.tier, SafetyTier, "tier")
        _instance(self.authority, PolicyAuthority, "authority")
        _members(self.operations, PolicyOperation, "operations")
        _members(self.required_conditions, PolicyCondition, "required_conditions")
        if not isinstance(self.surfaces, tuple) or not self.surfaces:
            raise _malformed("surfaces must be a non-empty tuple")
        for surface in self.surfaces:
            if not isinstance(surface, str) or not _SURFACE_PATTERN.fullmatch(surface):
                raise _malformed("surface is not valid")
        if len(set(self.surfaces)) != len(self.surfaces):
            raise SafetyTierError("duplicate", f"surface in {self.capability_id}")
        locked = self.tier is SafetyTier.LOCKED
        authority, operations, conditions = _TIER_RULES[self.tier]
        if (
            locked != self.capability_id.startswith(_LOCKED_PREFIX)
            or self.authority is not authority
            or not self.operations <= operations
            or not self.required_conditions >= conditions
        ):
            raise SafetyTierError(
                "misclassified", f"{self.capability_id} does not fit {self.tier.value}"
            )
        if locked and _STOP_HOTKEY_SURFACES.intersection(self.surfaces):
            raise SafetyTierError("misclassified", "a stop hotkey is not locked")

    # {
    #   "責務": "to_dict: 文書の形へ変換する",
    #   "処理": "列挙値を文字列にし、集合を並べ替えたlistにする",
    #   "引数": [],
    #   "戻り値": "項目のdict"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "tier": self.tier.value,
            "authority": self.authority.value,
            "operations": sorted(item.value for item in self.operations),
            "required_conditions": sorted(
                item.value for item in self.required_conditions
            ),
            "surfaces": list(self.surfaces),
            "evidence": self.evidence,
        }


# {
#   "責務": "SafetyTierTable: ある世代の分類全体を保持する",
#   "フィールド": {
#     "generation": "分類内容の世代。変更のたびに増やす",
#     "capabilities": "全ての項目",
#     "schema_version": "文書の形の版"
#   }
# }
@dataclass(frozen=True)
class SafetyTierTable:
    generation: int
    capabilities: tuple[PolicyCapability, ...]
    schema_version: int = SAFETY_TIER_SCHEMA_VERSION

    # {
    #   "責務": "__post_init__: 版、件数、IDとsurfaceの重複を検査する",
    #   "処理": "1つのsurfaceが複数の項目に属することも拒否する",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "SafetyTierError: unsupported_version、malformed、limit_exceeded、duplicate"
    # }
    def __post_init__(self) -> None:
        _versions(self.schema_version, self.generation)
        _tuple_of(self.capabilities, PolicyCapability, "capabilities")
        ids = [item.capability_id for item in self.capabilities]
        surfaces = [name for item in self.capabilities for name in item.surfaces]
        if len(set(ids)) != len(ids) or len(set(surfaces)) != len(surfaces):
            raise SafetyTierError("duplicate", "capability or surface")

    # {
    #   "責務": "to_dict: 文書の形へ変換する",
    #   "処理": "全項目をdictにする",
    #   "引数": [],
    #   "戻り値": "表のdict"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generation": self.generation,
            "capabilities": [item.to_dict() for item in self.capabilities],
        }


# {
#   "責務": "PolicyChange: 1つの機能への変更の希望を保持する",
#   "フィールド": {
#     "capability_id": "対象の機能",
#     "operation": "操作",
#     "reason": "理由"
#   }
# }
@dataclass(frozen=True)
class PolicyChange:
    capability_id: str
    operation: PolicyOperation
    reason: str

    # {
    #   "責務": "__post_init__: 値の型を検査する",
    #   "処理": "ID、操作、理由の形を確かめる",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "SafetyTierError: malformed"
    # }
    def __post_init__(self) -> None:
        _id(self.capability_id)
        _instance(self.operation, PolicyOperation, "operation")
        _text(self.reason, "reason")


# {
#   "責務": "PolicyProfile: 変更の希望をまとめて保持する。権限や確認の証明にはならない",
#   "フィールド": {
#     "generation": "作成時に見た分類表の世代",
#     "changes": "変更の希望。1つの機能につき1件",
#     "schema_version": "文書の形の版"
#   }
# }
@dataclass(frozen=True)
class PolicyProfile:
    generation: int
    changes: tuple[PolicyChange, ...]
    schema_version: int = SAFETY_TIER_SCHEMA_VERSION

    # {
    #   "責務": "__post_init__: 版、件数、対象の重複を検査する",
    #   "処理": "同じ機能への複数の変更は、意味が曖昧なため拒否する",
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": "SafetyTierError: unsupported_version、malformed、limit_exceeded、duplicate"
    # }
    def __post_init__(self) -> None:
        _versions(self.schema_version, self.generation)
        _tuple_of(self.changes, PolicyChange, "changes")
        ids = {item.capability_id for item in self.changes}
        if len(ids) != len(self.changes):
            raise SafetyTierError("duplicate", "one change per capability")

    # {
    #   "責務": "to_dict: 文書の形へ変換する",
    #   "処理": "全ての変更をdictにする",
    #   "引数": [],
    #   "戻り値": "Profileのdict"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "generation": self.generation,
            "changes": [
                {
                    "capability_id": item.capability_id,
                    "operation": item.operation.value,
                    "reason": item.reason,
                }
                for item in self.changes
            ],
        }


# {
#   "責務": "decode_safety_tier_table: 分類表の文書を復号し、組み込みの表より弱い内容を拒否する",
#   "処理": "形を検査してから、世代、未知の項目とsurface、弱体化の順に比べる",
#   "引数": {"data": "UTF-8のbytesか文字列"},
#   "戻り値": "SafetyTierTable",
#   "エラー": "SafetyTierError: 違反の種類ごとのcode"
# }
def decode_safety_tier_table(data: bytes | str) -> SafetyTierTable:
    document = _load(data, _TABLE_FIELDS)
    items = []
    for value in _list(document["capabilities"], "capabilities"):
        _fields(value, _CAPABILITY_FIELDS)
        items.append(
            PolicyCapability(
                capability_id=value["capability_id"],
                tier=_member(SafetyTier, value["tier"]),
                authority=_member(PolicyAuthority, value["authority"]),
                operations=_member_set(PolicyOperation, value["operations"]),
                required_conditions=_member_set(
                    PolicyCondition, value["required_conditions"]
                ),
                surfaces=tuple(_list(value["surfaces"], "surfaces")),
                evidence=value["evidence"],
            )
        )
    table = SafetyTierTable(document["generation"], tuple(items))
    if table.generation != SAFETY_TIER_TABLE.generation:
        raise SafetyTierError("generation_mismatch", str(table.generation))
    for item in table.capabilities:
        if item.capability_id not in _BY_ID:
            raise SafetyTierError("unknown_capability", item.capability_id)
        for surface in item.surfaces:
            capability_for_surface(surface)
    _reject_weakening(SAFETY_TIER_TABLE, table)
    return table


# {
#   "責務": "check_table_upgrade: 新しい世代の表が、古い表の保護を保つか確かめる",
#   "処理": "世代が増えたことと、削除・格下げ・条件の緩和がないことを確かめる。項目の追加は許す",
#   "引数": {"base": "古い表", "new": "新しい表"},
#   "戻り値": [],
#   "エラー": "SafetyTierError: malformed、generation_mismatch、capability_removed、tier_weakened"
# }
def check_table_upgrade(base: SafetyTierTable, new: SafetyTierTable) -> None:
    _instance(base, SafetyTierTable, "base")
    _instance(new, SafetyTierTable, "new")
    if new.generation <= base.generation:
        raise SafetyTierError("generation_mismatch", "generation must increase")
    _reject_weakening(base, new)


# {
#   "責務": "capability_for_surface: 拒否codeや設定項目の分類を引く",
#   "処理": "組み込みの表を探す。未分類の名前に既定の階層を与えず、拒否する",
#   "引数": {"surface": "source:nameの形の名前"},
#   "戻り値": "PolicyCapability",
#   "エラー": "SafetyTierError: unknown_surface"
# }
def capability_for_surface(surface: str) -> PolicyCapability:
    item = _BY_SURFACE.get(surface) if isinstance(surface, str) else None
    if item is None:
        raise SafetyTierError("unknown_surface", repr(surface)[:200])
    return item


# {
#   "責務": "decode_policy_profile: 変更の希望の文書を復号する",
#   "処理": "形だけを検査する。権限や確認済みを名乗るfieldは未知のfieldとして拒否する",
#   "引数": {"data": "UTF-8のbytesか文字列"},
#   "戻り値": "PolicyProfile",
#   "エラー": "SafetyTierError: 形の違反ごとのcode"
# }
def decode_policy_profile(data: bytes | str) -> PolicyProfile:
    document = _load(data, _PROFILE_FIELDS)
    changes = []
    for value in _list(document["changes"], "changes"):
        _fields(value, _CHANGE_FIELDS)
        changes.append(
            PolicyChange(
                value["capability_id"],
                _member(PolicyOperation, value["operation"]),
                value["reason"],
            )
        )
    return PolicyProfile(document["generation"], tuple(changes))


# {
#   "責務": "validate_policy_profile: 変更の希望を全て検査し、対象の機能を返す",
#   "処理": "世代、未知の項目、LOCKED、操作、権限、条件の順に確かめる。1件でも違反があれば全体を拒否する",
#   "引数": {
#     "profile": "変更の希望",
#     "authority": "hostが確認した変更者の権限。省略時は権限なし",
#     "satisfied": "機能IDから、hostが確認した条件の集合への対応。省略時は条件なし"
#   },
#   "戻り値": "変更を認めた機能のtuple（Profileの順）",
#   "エラー": "SafetyTierError: 違反の種類ごとのcode",
#   "補足": "設定は変えない。結果の適用は#520が担当する"
# }
def validate_policy_profile(
    profile: PolicyProfile,
    *,
    authority: PolicyAuthority = PolicyAuthority.NONE,
    satisfied: Mapping[str, frozenset[PolicyCondition]] | None = None,
) -> tuple[PolicyCapability, ...]:
    _instance(profile, PolicyProfile, "profile")
    _instance(authority, PolicyAuthority, "authority")
    confirmed = {} if satisfied is None else satisfied
    _instance(confirmed, Mapping, "satisfied")
    if profile.generation != SAFETY_TIER_TABLE.generation:
        raise SafetyTierError("generation_mismatch", str(profile.generation))
    accepted = []
    for change in profile.changes:
        name = change.capability_id
        item = _BY_ID.get(name)
        if item is None:
            raise SafetyTierError("unknown_capability", name)
        if item.tier is SafetyTier.LOCKED:
            raise SafetyTierError("locked", name)
        if change.operation not in item.operations:
            raise SafetyTierError(
                "operation_denied", f"{name}: {change.operation.value}"
            )
        # Expertは利用者の権限も兼ねる。
        if authority not in (item.authority, PolicyAuthority.EXPERT):
            raise SafetyTierError("authority_denied", name)
        conditions = confirmed.get(name, frozenset())
        _members(conditions, PolicyCondition, "satisfied")
        missing = item.required_conditions - conditions
        if missing:
            names = ", ".join(sorted(condition.value for condition in missing))
            raise SafetyTierError("condition_missing", f"{name}: {names}")
        accepted.append(item)
    return tuple(accepted)


# {
#   "責務": "_reject_weakening: 比較元より保護が弱い表を拒否する",
#   "処理": "項目の削除、階層・操作・条件の緩和、surfaceの消失と緩い階層への移動を確かめる",
#   "引数": {"base": "比較元", "new": "検査する表"},
#   "戻り値": [],
#   "エラー": "SafetyTierError: capability_removed、tier_weakened"
# }
def _reject_weakening(base: SafetyTierTable, new: SafetyTierTable) -> None:
    by_id = {item.capability_id: item for item in new.capabilities}
    tiers = {name: item.tier for item in new.capabilities for name in item.surfaces}
    for old in base.capabilities:
        item = by_id.get(old.capability_id)
        if item is None:
            raise SafetyTierError("capability_removed", old.capability_id)
        if (
            _STRENGTH[item.tier] < _STRENGTH[old.tier]
            or not item.operations <= old.operations
            or not item.required_conditions >= old.required_conditions
        ):
            raise SafetyTierError("tier_weakened", old.capability_id)
        for surface in old.surfaces:
            tier = tiers.get(surface)
            if tier is None or _STRENGTH[tier] < _STRENGTH[old.tier]:
                raise SafetyTierError("tier_weakened", surface)


# {
#   "責務": "_malformed: 形の違反の例外を作る",
#   "処理": "codeをmalformedにする",
#   "引数": {"message": "違反の説明"},
#   "戻り値": "SafetyTierError"
# }
def _malformed(message: str) -> SafetyTierError:
    return SafetyTierError("malformed", message)


# {
#   "責務": "_load: JSON文書を厳密に読み、版とfieldを確かめる",
#   "処理": "大きさ、深さ、重複key、非有限数を検査し、版を確かめてからfieldの過不足を調べる",
#   "引数": {"data": "UTF-8のbytesか文字列", "names": "必須field"},
#   "戻り値": "最上位のobject",
#   "エラー": "SafetyTierError: limit_exceeded、malformed、unsupported_version"
# }
def _load(data: bytes | str, names: tuple[str, ...]) -> Mapping[str, Any]:
    if not isinstance(data, (bytes, str)):
        raise _malformed("document must be bytes or text")
    if len(data) > SAFETY_TIER_MAX_ENCODED_BYTES:
        raise SafetyTierError("limit_exceeded", "document exceeds the byte limit")
    try:
        text = _decode_utf8_text(data)
        _reject_excessive_nesting(text)
        document = json.loads(
            text,
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_non_finite_constant,
        )
    except (StageEnvelopeError, ValueError, RecursionError) as error:
        raise _malformed(f"invalid JSON: {error}") from error
    if not isinstance(document, Mapping):
        raise _malformed("document must be an object")
    _versions(document.get("schema_version"), document.get("generation"))
    _fields(document, names)
    return document


# {
#   "責務": "_versions: schema版と世代を検査する",
#   "処理": "整数以外（真偽値を含む）を拒否し、対応する版か、世代が1以上かを確かめる",
#   "引数": {"schema_version": "文書の形の版", "generation": "分類の世代"},
#   "戻り値": []
# }
def _versions(schema_version: object, generation: object) -> None:
    if type(schema_version) is not int:
        raise _malformed("schema_version must be an integer")
    if schema_version != SAFETY_TIER_SCHEMA_VERSION:
        raise SafetyTierError("unsupported_version", str(schema_version))
    if type(generation) is not int or generation < 1:
        raise _malformed("generation must be a positive integer")


# {
#   "責務": "_fields: objectのfieldが過不足なく一致するか確かめる",
#   "処理": "object以外と、fieldの不一致を拒否する",
#   "引数": {"value": "検査値", "names": "必須field"},
#   "戻り値": []
# }
def _fields(value: object, names: tuple[str, ...]) -> None:
    if not isinstance(value, Mapping) or set(value) != set(names):
        raise _malformed(f"fields must be exactly {sorted(names)}")


# {
#   "責務": "_list: 件数の上限内の配列か確かめる",
#   "処理": "list以外と上限超過を拒否する",
#   "引数": {"value": "検査値", "label": "名前"},
#   "戻り値": "同じlist"
# }
def _list(value: object, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise _malformed(f"{label} must be an array")
    if len(value) > SAFETY_TIER_MAX_ITEMS:
        raise SafetyTierError("limit_exceeded", label)
    return value


# {
#   "責務": "_tuple_of: 指定した型だけを持つ、件数の上限内のtupleか確かめる",
#   "処理": "tuple以外、上限超過、違う型の要素を拒否する",
#   "引数": {"value": "検査値", "kind": "要素の型", "label": "名前"},
#   "戻り値": []
# }
def _tuple_of(value: object, kind: type, label: str) -> None:
    if not isinstance(value, tuple):
        raise _malformed(f"{label} must be a tuple")
    if len(value) > SAFETY_TIER_MAX_ITEMS:
        raise SafetyTierError("limit_exceeded", label)
    for item in value:
        _instance(item, kind, label)


# {
#   "責務": "_instance: 値が指定した型か確かめる",
#   "処理": "違えば拒否する。文字列は列挙型の代わりにならない",
#   "引数": {"value": "検査値", "kind": "型", "label": "名前"},
#   "戻り値": []
# }
def _instance(value: object, kind: type, label: str) -> None:
    if not isinstance(value, kind):
        raise _malformed(f"{label} must be {kind.__name__}")


# {
#   "責務": "_members: 指定した列挙型だけを持つfrozensetか確かめる",
#   "処理": "変更できる集合と、違う型の要素を拒否する",
#   "引数": {"value": "検査値", "kind": "列挙型", "label": "名前"},
#   "戻り値": []
# }
def _members(value: object, kind: type[Enum], label: str) -> None:
    if not isinstance(value, frozenset):
        raise _malformed(f"{label} must be a frozenset")
    for item in value:
        _instance(item, kind, label)


# {
#   "責務": "_member: 文書の文字列を列挙値へ変換する",
#   "処理": "文字列以外と未知の値を拒否する",
#   "引数": {"kind": "列挙型", "value": "文書の値"},
#   "戻り値": "列挙値"
# }
def _member(kind: type[_E], value: object) -> _E:
    if isinstance(value, str):
        for item in kind:
            if item.value == value:
                return item
    raise _malformed(f"unknown {kind.__name__}")


# {
#   "責務": "_member_set: 文書の配列を列挙値の集合へ変換する",
#   "処理": "各要素を変換し、重複を拒否する",
#   "引数": {"kind": "列挙型", "value": "文書の配列"},
#   "戻り値": "列挙値のfrozenset"
# }
def _member_set(kind: type[_E], value: object) -> frozenset[_E]:
    items = [_member(kind, item) for item in _list(value, kind.__name__)]
    if len(set(items)) != len(items):
        raise SafetyTierError("duplicate", kind.__name__)
    return frozenset(items)


# {
#   "責務": "_id: 機能IDの形か確かめる",
#   "処理": "小文字の規則に合わない値を拒否する",
#   "引数": {"value": "検査値"},
#   "戻り値": []
# }
def _id(value: object) -> None:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise _malformed("capability_id is not valid")


# {
#   "責務": "_text: 短い文か確かめる",
#   "処理": "空、512文字超、制御文字、対のないsurrogateを拒否する",
#   "引数": {"value": "検査値", "label": "名前"},
#   "戻り値": []
# }
def _text(value: object, label: str) -> None:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or _CONTROL_PATTERN.search(value)
    ):
        raise _malformed(f"{label} must be a short text")


# {
#   "責務": "_capability: 階層の規則どおりの項目を作る",
#   "処理": "権限と操作は階層の値を使い、必須条件には追加分を加える。surfaceはsourceごとの名前から作る",
#   "引数": {
#     "tier": "階層",
#     "capability_id": "機能のID",
#     "evidence": "分類の根拠",
#     "surfaces": "sourceから、空白で区切った名前への対応",
#     "extra": "追加の必須条件"
#   },
#   "戻り値": "PolicyCapability"
# }
def _capability(
    tier: SafetyTier,
    capability_id: str,
    evidence: str,
    surfaces: Mapping[str, str],
    extra: frozenset[PolicyCondition] = frozenset(),
) -> PolicyCapability:
    authority, operations, conditions = _TIER_RULES[tier]
    return PolicyCapability(
        capability_id,
        tier,
        authority,
        operations,
        conditions | extra,
        tuple(
            f"{source}:{name}"
            for source, names in surfaces.items()
            for name in names.split()
        ),
        evidence,
    )


# 分類の正本。内容を変える時はgenerationを増やし、設計書issue-518も更新する。
SAFETY_TIER_TABLE = SafetyTierTable(
    generation=1,
    capabilities=(
        _capability(
            SafetyTier.LOCKED,
            "kernel.emergency_stop",
            "#33 #434: 停止経路。特定のキーではない（#435）",
            {"safety_guard.code": "emergency_stop"},
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.input_release",
            "#40 #434: 押し続けの上限と解放",
            {
                "safety_guard.code": "hold_timeout wait_timeout",
                "safety_guard.config": "max_hold_seconds max_wait_seconds",
                "fail_safe.config": "hold_ttl_seconds watchdog_poll_seconds",
            },
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.runtime_lease",
            "#40 #434: leaseとwatchdogによる停止、再開時の明示的な許可",
            {
                "fail_safe.code": "runtime_not_active lease_expired storage_failure",
                "fail_safe.config": "lease_timeout_seconds",
                "fail_safe.watchdog": (
                    "owner_process_lost target_process_lost target_window_lost"
                    " unsupported_lease_schema invalid_lease_timestamp"
                    " lease_clock_mismatch lease_expired observation_stale"
                ),
            },
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.target_boundary",
            "#33 #434: 許可した対象の外へ入力しない",
            {
                "safety_guard.code": (
                    "target_missing target_invalid target_pid_invalid"
                    " target_pid_changed target_not_foreground outside_client_area"
                ),
                "safety_guard.config": "require_target require_foreground",
                "fail_safe.code": "target_changed",
                "action_safety.check": "target_scope",
            },
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.os_escape_keys",
            "#33 #434: 対象の外やOSへ作用するキー",
            {
                "safety_guard.code": "denied_key",
                "safety_guard.key": (
                    "ALT+TAB ALT+F4 CTRL+ALT+DELETE WIN WINDOWS LWIN RWIN"
                ),
            },
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.command_freshness",
            "#40 #43 #434: 古い・重複した・別世代の判断と操作を拒否する",
            {
                "fail_safe.code": (
                    "observation_stale stale_epoch invalid_command_timestamp"
                    " stale_command stale_observation stale_sequence stale_session"
                    " queue_full"
                ),
                "fail_safe.config": (
                    "observation_timeout_seconds max_command_age_seconds"
                    " max_queue_depth"
                ),
                "decision_verifier.check": (
                    "snapshot_reference scene_reference state_reference"
                    " context_scene_consistency scene_signature_unavailable"
                ),
            },
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.action_schema",
            "#33 #43 #434: 操作の構造と、許可された候補との一致",
            {
                "safety_guard.code": "invalid_action invalid_coordinate native_reject",
                "decision_verifier.check": (
                    "decision_schema allowed_candidate_grounding"
                    " context_candidate_consistency"
                ),
                "action_safety.check": (
                    "action_schema spatial_invariant target_consistency explicit_danger"
                ),
            },
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.fail_closed",
            "#33 #434: 検査自体の失敗を許可にしない",
            {"safety_guard.code": "guard_exception"},
        ),
        _capability(
            SafetyTier.LOCKED,
            "kernel.no_direct_input",
            "#434 #580: 境界を通らない入力と、必須stageの迂回を認めない",
            {
                "plugin.permission": "input.direct safety.override",
                "flow.component": "core.safety core.execution",
            },
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.semantic_risk",
            "#22 #434 #520: 操作の意味の危険と、目標・予測効果との照合",
            {
                "action_safety.check": (
                    "semantic_risk semantic_unknown semantic_user_approval"
                    " semantic_escalation goal_alignment expected_effect"
                    " recognition_confidence high_risk_low_recognition"
                    " upstream_score_anomaly"
                )
            },
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.decision_reason",
            "#43 #434: 理由と操作の矛盾",
            {"decision_verifier.check": "reason_action_consistency"},
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.repetition",
            "#33 #434 #520: 同じ操作の繰返しと進展なし",
            {
                "safety_guard.code": "repeat_limit cycle_limit no_progress",
                "safety_guard.config": (
                    "max_same_action_repeats max_cycle_repeats no_progress_repeat_limit"
                ),
                "module": "loop_guard.LoopGuard",
            },
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.session_limit",
            "#434: 操作数と時間のsoft limit",
            {
                "safety_guard.code": "session_action_limit session_time_limit",
                "safety_guard.config": "max_session_actions max_session_seconds",
            },
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.rate_limit",
            "#33 #434 #520: 通常の入力頻度。押し続けの上限は含まない",
            {
                "safety_guard.code": "rate_limit burst_limit",
                "safety_guard.config": (
                    "max_actions_per_second rate_window_seconds"
                    " max_burst_actions burst_window_seconds"
                ),
            },
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.target_stability",
            "#402 #434 #520: 複数Frameでの対象の安定確認",
            {"module": "temporal_target_tracker.TemporalTargetTracker"},
        ),
        _capability(
            SafetyTier.GUARDED,
            "guard.stop_hotkey_key",
            "#435 #557: 停止監視が入力の出どころを区別できるまで緩められない",
            {"safety_guard.key": "F12"},
            frozenset({PolicyCondition.STOP_ORIGIN_VERIFIED}),
        ),
        _capability(
            SafetyTier.OPTIONAL,
            "optional.self_check",
            "#434: 品質向上用のSelf-Check",
            {"module": "self_check.SelfCheckMonitor"},
        ),
        _capability(
            SafetyTier.OPTIONAL,
            "optional.unknownness",
            "#434: 未知の度合いの評価と、未知時の行動選択",
            {
                "module": (
                    "unknownness.UnknownnessMonitor"
                    " unknown_action_policy.decide_unknown_action"
                )
            },
        ),
    ),
)
_BY_ID = {item.capability_id: item for item in SAFETY_TIER_TABLE.capabilities}
_BY_SURFACE = {
    surface: item
    for item in SAFETY_TIER_TABLE.capabilities
    for surface in item.surfaces
}
