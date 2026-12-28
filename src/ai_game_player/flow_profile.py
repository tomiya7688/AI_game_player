"""FlowProfile v1：Stage構成を表す版つきの不変な型と厳密な復号（Issue #580）。

型は文書の形だけを検査する。graph・Safety・能力の規則は`flow_profile_validator`が持つ。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ai_game_player.stage_envelope import StageEnvelopeError
from ai_game_player.stage_envelope_codec import (
    _decode_utf8_text,
    _object_without_duplicate_keys,
    _parse_binary64_number,
    _reject_excessive_nesting,
    _reject_non_finite_constant,
)

FLOW_PROFILE_SCHEMA_VERSION = 1
FLOW_PROFILE_MAX_ENCODED_BYTES = 262_144
FLOW_MAX_NODES = 64
FLOW_MAX_EDGES = 128
FLOW_MAX_CAPABILITIES = 32
FLOW_MAX_TIMEOUT_MS = 60_000
FLOW_NODE_KINDS = frozenset(
    {"core_stage", "provider", "hook", "script", "adapter", "evaluator"}
)
FLOW_FAILURE_POLICIES = frozenset({"safe_stop", "skip"})
FLOW_RESOURCE_CLASSES = frozenset({"light", "moderate", "heavy"})
FLOW_PERSISTENCE = frozenset({"session", "persistent"})
FLOW_PROFILE_FIELDS = (
    "schema_version",
    "profile_id",
    "version",
    "base_flow_id",
    "nodes",
    "edges",
    "required_capabilities",
    "relaxed_guards",
    "resource_profile_id",
    "provenance",
)
FLOW_NODE_FIELDS = (
    "node_id",
    "kind",
    "stage",
    "component",
    "component_version",
    "enabled",
    "input_schema",
    "output_schema",
    "timeout_ms",
    "failure_policy",
    "resource_class",
    "capabilities",
)
_RELAXATION_FIELDS = ("component", "reason", "game_scope", "persistence")
_ID_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{0,127}")
_VERSION_PATTERN = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}")
_CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")


# {
#   "責務": "FlowProfileError: FlowProfileの復号・検査が失敗した理由を機械判定できるcodeで伝える",
#   "フィールド": {"code": "失敗分類（malformed、cycle、safety_bypassなど）"}
# }
class FlowProfileError(ValueError):
    # {
    #   "責務": "__init__: codeと理由を保持する",
    #   "処理": "codeを属性へ保存し、理由文の先頭に付ける",
    #   "引数": {"code": "失敗分類", "message": "違反の説明"},
    #   "戻り値": []
    # }
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


# {
#   "責務": "FlowNode: Flowの1つのnodeの宣言を保持する",
#   "フィールド": {
#     "node_id/kind/stage": "識別子、種類、StageEnvelopeのstage ID",
#     "component/component_version": "使う部品と版",
#     "enabled": "有効か",
#     "input_schema/output_schema": "payload契約IDと版の組",
#     "timeout_ms/failure_policy/resource_class": "実行上限、失敗時の扱い、資源区分",
#     "capabilities": "このnodeが使う能力"
#   }
# }
@dataclass(frozen=True)
class FlowNode:
    node_id: str
    kind: str
    stage: str
    component: str
    component_version: str
    enabled: bool
    input_schema: tuple[str, int]
    output_schema: tuple[str, int]
    timeout_ms: int
    failure_policy: str
    resource_class: str
    capabilities: tuple[str, ...]

    # {
    #   "責務": "to_dict: 文書の形へ戻す",
    #   "処理": "tupleをlistと契約objectへ変換する",
    #   "引数": [],
    #   "戻り値": "nodeのdict"
    # }
    def to_dict(self) -> dict[str, Any]:
        value = {name: getattr(self, name) for name in FLOW_NODE_FIELDS}
        for name in ("input_schema", "output_schema"):
            schema, version = value[name]
            value[name] = {"schema": schema, "version": version}
        value["capabilities"] = list(self.capabilities)
        return value


# {
#   "責務": "GuardRelaxation: GUARDED部品を外すという利用者の記録を保持する",
#   "フィールド": {
#     "component": "外す部品ID",
#     "reason": "理由",
#     "game_scope": "対象ゲームの範囲",
#     "persistence": "sessionかpersistent"
#   }
# }
@dataclass(frozen=True)
class GuardRelaxation:
    component: str
    reason: str
    game_scope: str
    persistence: str


# {
#   "責務": "FlowProfile: 版つきのStage構成全体を保持する",
#   "フィールド": {
#     "schema_version/profile_id/version": "契約の版、識別子、構成の版",
#     "base_flow_id": "差分の元になるprofile_id。無ければNone",
#     "nodes/edges": "nodeと有向edge",
#     "required_capabilities": "構成全体に必要な能力",
#     "relaxed_guards": "外したGUARDED部品の記録",
#     "resource_profile_id/provenance": "資源設定のIDと作成元"
#   }
# }
@dataclass(frozen=True)
class FlowProfile:
    profile_id: str
    version: int
    nodes: tuple[FlowNode, ...]
    edges: tuple[tuple[str, str], ...]
    required_capabilities: tuple[str, ...]
    relaxed_guards: tuple[GuardRelaxation, ...]
    base_flow_id: str | None
    resource_profile_id: str | None
    provenance: str
    schema_version: int = FLOW_PROFILE_SCHEMA_VERSION

    # {
    #   "責務": "from_dict: 信頼できない文書を検査してFlowProfileを作る",
    #   "処理": "版を先に確認し、field集合・型・件数を検査する。未知fieldは拒否する",
    #   "引数": {"document": "JSON objectに当たるdict"},
    #   "戻り値": "FlowProfile"
    # }
    @classmethod
    def from_dict(cls, document: Any) -> FlowProfile:
        if not isinstance(document, Mapping):
            raise _malformed("profile must be an object")
        schema_version = document.get("schema_version")
        if type(schema_version) is not int:
            raise _malformed("schema_version must be an integer")
        if schema_version != FLOW_PROFILE_SCHEMA_VERSION:
            raise FlowProfileError(
                "unsupported_version", f"schema_version {schema_version}"
            )
        _fields(document, FLOW_PROFILE_FIELDS, "profile")
        edges = []
        for edge in _list(document["edges"], "edges", FLOW_MAX_EDGES):
            if not isinstance(edge, list) or len(edge) != 2:
                raise _malformed("edge must be a pair")
            edges.append((_id(edge[0], "edge"), _id(edge[1], "edge")))
        if len(set(edges)) != len(edges):
            raise _malformed("duplicate edge")
        relaxed = []
        for item in _list(document["relaxed_guards"], "relaxed_guards", FLOW_MAX_NODES):
            _fields(item, _RELAXATION_FIELDS, "relaxed_guards")
            relaxed.append(
                GuardRelaxation(
                    _id(item["component"], "component"),
                    _text(item["reason"], "reason"),
                    _text(item["game_scope"], "game_scope"),
                    _choice(item["persistence"], FLOW_PERSISTENCE, "persistence"),
                )
            )
        return cls(
            profile_id=_id(document["profile_id"], "profile_id"),
            version=_positive(document["version"], "version"),
            nodes=tuple(
                _node(item)
                for item in _list(document["nodes"], "nodes", FLOW_MAX_NODES)
            ),
            edges=tuple(edges),
            required_capabilities=_capabilities(
                document["required_capabilities"], "required_capabilities"
            ),
            relaxed_guards=tuple(relaxed),
            base_flow_id=_optional_id(document["base_flow_id"], "base_flow_id"),
            resource_profile_id=_optional_id(
                document["resource_profile_id"], "resource_profile_id"
            ),
            provenance=_text(document["provenance"], "provenance"),
        )

    # {
    #   "責務": "to_dict: 復号前と同じ形の文書を返す",
    #   "処理": "全fieldを素のJSON値へ変換する",
    #   "引数": [],
    #   "戻り値": "profileのdict"
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "version": self.version,
            "base_flow_id": self.base_flow_id,
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [list(edge) for edge in self.edges],
            "required_capabilities": list(self.required_capabilities),
            "relaxed_guards": [
                {name: getattr(item, name) for name in _RELAXATION_FIELDS}
                for item in self.relaxed_guards
            ],
            "resource_profile_id": self.resource_profile_id,
            "provenance": self.provenance,
        }


# {
#   "責務": "FlowProfileDiff: BaseからのnodeとedgeのFlow差分を保持する",
#   "フィールド": {
#     "added/removed/changed": "追加・削除・内容が変わったnode_id",
#     "added_edges/removed_edges": "追加・削除したedge"
#   }
# }
@dataclass(frozen=True)
class FlowProfileDiff:
    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]
    added_edges: tuple[tuple[str, str], ...]
    removed_edges: tuple[tuple[str, str], ...]


# {
#   "責務": "diff_flow_profiles: Baseを参照する構成の差分を返す",
#   "処理": "base_flow_idの一致を確認し、node_idとedgeの集合を比べる",
#   "引数": {"base": "元の構成", "profile": "base_flow_idで元を参照する構成"},
#   "戻り値": "FlowProfileDiff"
# }
def diff_flow_profiles(base: FlowProfile, profile: FlowProfile) -> FlowProfileDiff:
    if profile.base_flow_id != base.profile_id:
        raise FlowProfileError("base_mismatch", "profile does not reference this base")
    old = {node.node_id: node for node in base.nodes}
    new = {node.node_id: node for node in profile.nodes}
    return FlowProfileDiff(
        added=tuple(sorted(new.keys() - old.keys())),
        removed=tuple(sorted(old.keys() - new.keys())),
        changed=tuple(
            sorted(key for key in old.keys() & new.keys() if old[key] != new[key])
        ),
        added_edges=tuple(sorted(set(profile.edges) - set(base.edges))),
        removed_edges=tuple(sorted(set(base.edges) - set(profile.edges))),
    )


# {
#   "責務": "decode_flow_profile: JSON文書を厳密な規則でFlowProfileへ復号する",
#   "処理": "byte数と深さの上限、重複key、非有限数を拒否してからfrom_dictへ渡す",
#   "引数": {"data": "UTF-8のbytesか文字列"},
#   "戻り値": "FlowProfile"
# }
def decode_flow_profile(data: bytes | str) -> FlowProfile:
    if len(data) > FLOW_PROFILE_MAX_ENCODED_BYTES:
        raise FlowProfileError("limit_exceeded", "profile exceeds the byte limit")
    try:
        text = _decode_utf8_text(data)
        if len(text.encode("utf-8")) > FLOW_PROFILE_MAX_ENCODED_BYTES:
            raise FlowProfileError("limit_exceeded", "profile exceeds the byte limit")
        _reject_excessive_nesting(text)
        document = json.loads(
            text,
            object_pairs_hook=_object_without_duplicate_keys,
            parse_constant=_reject_non_finite_constant,
            parse_float=_parse_binary64_number,
        )
    except StageEnvelopeError as error:
        raise FlowProfileError(error.code, str(error)) from error
    except FlowProfileError:
        raise
    except ValueError as error:
        raise _malformed(f"invalid JSON: {error}") from error
    return FlowProfile.from_dict(document)


# {
#   "責務": "_node: node文書を検査してFlowNodeを作る",
#   "処理": "field集合と各値の型・範囲を検査する",
#   "引数": {"value": "nodeのdict"},
#   "戻り値": "FlowNode"
# }
def _node(value: Any) -> FlowNode:
    _fields(value, FLOW_NODE_FIELDS, "node")
    if type(value["enabled"]) is not bool:
        raise _malformed("enabled must be a boolean")
    timeout_ms = _positive(value["timeout_ms"], "timeout_ms")
    if timeout_ms > FLOW_MAX_TIMEOUT_MS:
        raise FlowProfileError("limit_exceeded", "timeout_ms exceeds the limit")
    version = value["component_version"]
    if not isinstance(version, str) or not _VERSION_PATTERN.fullmatch(version):
        raise _malformed("component_version")
    return FlowNode(
        node_id=_id(value["node_id"], "node_id"),
        kind=_choice(value["kind"], FLOW_NODE_KINDS, "kind"),
        stage=_id(value["stage"], "stage"),
        component=_id(value["component"], "component"),
        component_version=version,
        enabled=value["enabled"],
        input_schema=_schema(value["input_schema"], "input_schema"),
        output_schema=_schema(value["output_schema"], "output_schema"),
        timeout_ms=timeout_ms,
        failure_policy=_choice(
            value["failure_policy"], FLOW_FAILURE_POLICIES, "failure_policy"
        ),
        resource_class=_choice(
            value["resource_class"], FLOW_RESOURCE_CLASSES, "resource_class"
        ),
        capabilities=_capabilities(value["capabilities"], "capabilities"),
    )


# {
#   "責務": "_malformed: 形式違反の例外を作る",
#   "処理": "codeをmalformedにする",
#   "引数": {"message": "違反の説明"},
#   "戻り値": "FlowProfileError"
# }
def _malformed(message: str) -> FlowProfileError:
    return FlowProfileError("malformed", message)


# {
#   "責務": "_fields: objectのfield集合が過不足なく一致するか確認する",
#   "処理": "Mappingでない値と集合の不一致を拒否する",
#   "引数": {"value": "検査値", "names": "必須field", "label": "エラー文の名前"},
#   "戻り値": []
# }
def _fields(value: Any, names: tuple[str, ...], label: str) -> None:
    if not isinstance(value, Mapping) or set(value) != set(names):
        raise _malformed(f"{label} fields must be exactly {sorted(names)}")


# {
#   "責務": "_list: 件数上限内の配列か確認する",
#   "処理": "list以外と上限超過を拒否する",
#   "引数": {"value": "検査値", "label": "名前", "limit": "件数上限"},
#   "戻り値": "同じlist"
# }
def _list(value: Any, label: str, limit: int) -> list[Any]:
    if not isinstance(value, list):
        raise _malformed(f"{label} must be an array")
    if len(value) > limit:
        raise FlowProfileError("limit_exceeded", f"{label} exceeds {limit}")
    return value


# {
#   "責務": "_id: 名前空間つき小文字IDか確認する",
#   "処理": "字面の規則に合わない値を拒否する",
#   "引数": {"value": "検査値", "label": "名前"},
#   "戻り値": "同じ文字列"
# }
def _id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise _malformed(f"{label} is not a valid id")
    return value


# {
#   "責務": "_optional_id: NoneかIDか確認する",
#   "処理": "None以外は_idで検査する",
#   "引数": {"value": "検査値", "label": "名前"},
#   "戻り値": "IDかNone"
# }
def _optional_id(value: Any, label: str) -> str | None:
    return None if value is None else _id(value, label)


# {
#   "責務": "_text: 短い自由記述か確認する",
#   "処理": "空、512文字超、制御文字、対のないsurrogateを拒否する",
#   "引数": {"value": "検査値", "label": "名前"},
#   "戻り値": "同じ文字列"
# }
def _text(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or _CONTROL_PATTERN.search(value)
    ):
        raise _malformed(f"{label} must be a short text")
    return value


# {
#   "責務": "_positive: 1以上の整数か確認する",
#   "処理": "bool・小数・0以下を拒否する",
#   "引数": {"value": "検査値", "label": "名前"},
#   "戻り値": "同じ整数"
# }
def _positive(value: Any, label: str) -> int:
    if type(value) is not int or value < 1:
        raise _malformed(f"{label} must be a positive integer")
    return value


# {
#   "責務": "_choice: 許可された文字列の1つか確認する",
#   "処理": "集合外の値を拒否する",
#   "引数": {"value": "検査値", "allowed": "許可集合", "label": "名前"},
#   "戻り値": "同じ文字列"
# }
def _choice(value: Any, allowed: frozenset[str], label: str) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _malformed(f"{label} must be one of {sorted(allowed)}")
    return value


# {
#   "責務": "_schema: payload契約の参照を組へ変換する",
#   "処理": "schema IDと版を検査する",
#   "引数": {"value": "schemaとversionを持つobject", "label": "名前"},
#   "戻り値": "(schema, version)"
# }
def _schema(value: Any, label: str) -> tuple[str, int]:
    _fields(value, ("schema", "version"), label)
    return _id(value["schema"], label), _positive(value["version"], label)


# {
#   "責務": "_capabilities: 能力IDの配列を検査する",
#   "処理": "各IDの字面と重複を検査する",
#   "引数": {"value": "配列", "label": "名前"},
#   "戻り値": "能力IDのtuple"
# }
def _capabilities(value: Any, label: str) -> tuple[str, ...]:
    result = tuple(
        _id(item, label) for item in _list(value, label, FLOW_MAX_CAPABILITIES)
    )
    if len(set(result)) != len(result):
        raise _malformed(f"duplicate {label}")
    return result
