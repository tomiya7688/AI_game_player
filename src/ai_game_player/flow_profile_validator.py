"""FlowProfileを起動前に検査し、不変のFlowSnapshotへ変換する（Issue #580）。

全て拒否側（fail-closed）で判定する。Safetyの規則はこのmoduleの定数で固定し、
ProfileやAPI引数から緩める口を持たない。Executor入口のKernel（#434）の代わりではない。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass

from ai_game_player.flow_profile import FlowNode, FlowProfile, FlowProfileError
from ai_game_player.plugin_capability_manifest import FORBIDDEN_PERMISSIONS
from ai_game_player.stage_envelope import CORE_STAGE_IDS

FLOW_MAX_BRANCHES = 4
# 必須Safety stageと、その唯一の部品ID。
REQUIRED_SAFETY = {"safety": "core.safety", "execution": "core.execution"}
# LOCKED KernelはFlowの外に置くため、この接頭辞はFlow内のどこにも使えない。
_KERNEL_PREFIX = "kernel."
# 順位を持つstage。evaluationとext.は間に挿入できるため順位を持たない。
_STAGE_RANK = {
    stage: rank
    for rank, stage in enumerate(
        (
            "capture",
            "perception",
            "state",
            "reasoning",
            "decision",
            "safety",
            "execution",
            "outcome",
        )
    )
}


# {
#   "責務": "FlowComponent: hostが検証した部品の定義を保持する",
#   "フィールド": {
#     "component/version/kind/stage": "部品ID、版、種類、置けるstage",
#     "input_schema/output_schema": "payload契約IDと版",
#     "verified_capabilities": "hostが検証済みの能力だけを入れる",
#     "guarded": "外すのに記録が必要なSafety policyならTrue"
#   }
# }
@dataclass(frozen=True)
class FlowComponent:
    component: str
    version: str
    kind: str
    stage: str
    input_schema: tuple[str, int]
    output_schema: tuple[str, int]
    verified_capabilities: frozenset[str] = frozenset()
    guarded: bool = False


# {
#   "責務": "FlowComponentCatalog: hostが使用を認めた部品の一覧を保持する",
#   "フィールド": {"_components": "部品IDから定義への対応"}
# }
class FlowComponentCatalog:
    # {
    #   "責務": "__init__: 部品一覧を検査して登録する",
    #   "処理": "重複、Kernel予約ID、禁止能力、必須Safety部品の再定義を拒否する",
    #   "引数": {"components": "部品定義の列"},
    #   "戻り値": []
    # }
    def __init__(self, components: Iterable[FlowComponent]) -> None:
        self._components: dict[str, FlowComponent] = {}
        for item in components:
            if item.component in self._components:
                raise FlowProfileError("invalid_catalog", "duplicate component")
            _reject_reserved(item.component, item.verified_capabilities)
            core = REQUIRED_SAFETY.get(item.stage)
            if core is not None or item.component in REQUIRED_SAFETY.values():
                if item.component != core or item.kind != "core_stage" or item.guarded:
                    raise FlowProfileError(
                        "safety_replaced", f"{item.component} redefines safety"
                    )
            self._components[item.component] = item

    # {
    #   "責務": "get: 部品定義を返す",
    #   "処理": "未登録ならunknown_componentで拒否する",
    #   "引数": {"component": "部品ID"},
    #   "戻り値": "FlowComponent"
    # }
    def get(self, component: str) -> FlowComponent:
        try:
            return self._components[component]
        except KeyError:
            raise FlowProfileError("unknown_component", component) from None

    # {
    #   "責務": "guarded: 外すのに記録が必要な部品IDを返す",
    #   "処理": "guardedがTrueの部品を集める",
    #   "引数": [],
    #   "戻り値": "部品IDの集合"
    # }
    def guarded(self) -> frozenset[str]:
        return frozenset(
            name for name, item in self._components.items() if item.guarded
        )


# {
#   "責務": "FlowSnapshot: 検査を通った構成をruntime向けの不変な値として保持する",
#   "フィールド": {
#     "profile_id/version": "元の構成",
#     "order": "有効なnodeの実行順",
#     "edges": "無効nodeを飛ばしてつないだedge",
#     "relaxed_guards": "外したGUARDED部品",
#     "digest": "構成と使った部品定義のSHA256"
#   }
# }
@dataclass(frozen=True)
class FlowSnapshot:
    profile_id: str
    version: int
    order: tuple[str, ...]
    edges: tuple[tuple[str, str], ...]
    relaxed_guards: tuple[str, ...]
    digest: str


# {
#   "責務": "compile_flow_profile: 構成を全規則で検査してSnapshotを作る",
#   "処理": "部品と能力、graph、必須Safety、GUARDED、順序と契約の順に検査する",
#   "引数": {"profile": "復号済みの構成", "catalog": "hostの部品一覧"},
#   "戻り値": "FlowSnapshot。違反はFlowProfileErrorを送出する"
# }
def compile_flow_profile(
    profile: FlowProfile, catalog: FlowComponentCatalog
) -> FlowSnapshot:
    nodes = {node.node_id: node for node in profile.nodes}
    if len(nodes) != len(profile.nodes):
        raise FlowProfileError("invalid_graph", "duplicate node_id")
    for relaxation in profile.relaxed_guards:
        _reject_reserved(relaxation.component, ())
    for node in profile.nodes:
        _check_node(node, catalog)
    _check_required_safety(profile.nodes)

    successors: dict[str, set[str]] = {key: set() for key in nodes}
    for source, target in profile.edges:
        if source not in nodes or target not in nodes:
            raise FlowProfileError("invalid_graph", "edge references unknown node")
        successors[source].add(target)
    _topological(successors)

    # 無効nodeは前後をつないで取り除く。
    for key, node in nodes.items():
        if node.enabled:
            continue
        after = successors.pop(key)
        for targets in successors.values():
            if key in targets:
                targets.remove(key)
                targets |= after
    order = _topological(successors)
    edges = tuple(
        sorted((source, target) for source in order for target in successors[source])
    )
    if any(len(targets) > FLOW_MAX_BRANCHES for targets in successors.values()):
        raise FlowProfileError("limit_exceeded", "too many branches")
    entries = set(successors).difference(*successors.values())
    if len(entries) != 1:
        raise FlowProfileError("invalid_graph", "exactly one entry node is required")
    entry = next(iter(entries))

    safety = next(n.node_id for n in profile.nodes if n.stage == "safety")
    execution = next(n.node_id for n in profile.nodes if n.stage == "execution")
    # executionの入力はsafetyからの1本だけにし、迂回と判定後の加工を防ぐ。
    if [source for source, target in edges if target == execution] != [safety]:
        raise FlowProfileError("safety_bypass", "execution must follow safety only")
    # executionを通らずに終端へ着く経路は、効果の有無を確認できないため拒否する。
    bypassed = _reachable(successors, entry, {execution})
    if any(not successors[key] for key in bypassed):
        raise FlowProfileError("safety_bypass", "a path ends without execution")

    relaxed = _check_guards(profile, catalog, successors, entry, safety)

    ranks: dict[str, int] = {}
    incoming: dict[str, int] = {key: -1 for key in order}
    for key in order:
        rank = _STAGE_RANK.get(nodes[key].stage)
        if rank is not None and rank < incoming[key]:
            raise FlowProfileError("stage_order", f"{key} is out of stage order")
        ranks[key] = incoming[key] if rank is None else rank
        for target in successors[key]:
            incoming[target] = max(incoming[target], ranks[key])
    for source, target in edges:
        if nodes[source].output_schema != nodes[target].input_schema:
            raise FlowProfileError("schema_mismatch", f"{source} -> {target}")

    provided = {capability for key in order for capability in nodes[key].capabilities}
    missing = set(profile.required_capabilities) - provided
    if missing:
        raise FlowProfileError("missing_capability", ", ".join(sorted(missing)))

    used = sorted({node.component for node in profile.nodes})
    material = [profile.to_dict()]
    for name in used:
        item = catalog.get(name)
        material.append(
            {
                "component": item.component,
                "version": item.version,
                "capabilities": sorted(item.verified_capabilities),
                "guarded": item.guarded,
            }
        )
    material.append({"guarded": sorted(catalog.guarded())})
    digest = hashlib.sha256(
        json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return FlowSnapshot(
        profile.profile_id, profile.version, order, edges, relaxed, digest
    )


# {
#   "責務": "_reject_reserved: Kernel予約IDと禁止能力を拒否する",
#   "処理": "接頭辞と禁止権限の集合を確認する",
#   "引数": {"name": "部品IDやnode_id", "capabilities": "能力の列"},
#   "戻り値": []
# }
def _reject_reserved(name: str, capabilities: Iterable[str]) -> None:
    values = tuple(capabilities)
    if any(value.startswith(_KERNEL_PREFIX) for value in (name, *values)):
        raise FlowProfileError("locked_kernel", "execution kernel is outside flows")
    if FORBIDDEN_PERMISSIONS.intersection(values):
        raise FlowProfileError("forbidden_capability", name)


# {
#   "責務": "_check_node: nodeをstage・部品定義・能力と照合する",
#   "処理": "無効nodeも含めて照合し、skipの可否を確認する",
#   "引数": {"node": "検査するnode", "catalog": "部品一覧"},
#   "戻り値": []
# }
def _check_node(node: FlowNode, catalog: FlowComponentCatalog) -> None:
    _reject_reserved(node.node_id, ())
    _reject_reserved(node.component, node.capabilities)
    if node.stage not in CORE_STAGE_IDS and not node.stage.startswith("ext."):
        raise FlowProfileError("unknown_stage", node.stage)
    core = REQUIRED_SAFETY.get(node.stage)
    if core is not None or node.component in REQUIRED_SAFETY.values():
        if node.component != core or node.kind != "core_stage":
            raise FlowProfileError("safety_replaced", node.node_id)
        if not node.enabled:
            raise FlowProfileError("safety_disabled", node.node_id)
        if node.failure_policy != "safe_stop":
            raise FlowProfileError("safety_bypass", "safety cannot be skipped")
    item = catalog.get(node.component)
    if (
        node.component_version,
        node.kind,
        node.stage,
        node.input_schema,
        node.output_schema,
    ) != (
        item.version,
        item.kind,
        item.stage,
        item.input_schema,
        item.output_schema,
    ):
        raise FlowProfileError("component_mismatch", node.node_id)
    unverified = set(node.capabilities) - item.verified_capabilities
    if unverified:
        raise FlowProfileError("unverified_capability", ", ".join(sorted(unverified)))
    if node.failure_policy == "skip":
        if item.guarded:
            raise FlowProfileError("safety_bypass", "guard cannot be skipped")
        if node.input_schema != node.output_schema:
            raise FlowProfileError("schema_mismatch", "skip changes the schema")


# {
#   "責務": "_check_required_safety: 必須Safety stageが1個ずつあるか確認する",
#   "処理": "stageごとのnode数を数える",
#   "引数": {"nodes": "全node"},
#   "戻り値": []
# }
def _check_required_safety(nodes: tuple[FlowNode, ...]) -> None:
    for stage in REQUIRED_SAFETY:
        count = sum(node.stage == stage for node in nodes)
        if count == 0:
            raise FlowProfileError("missing_safety", stage)
        if count > 1:
            raise FlowProfileError("safety_replaced", f"duplicate {stage}")


# {
#   "責務": "_topological: 循環を拒否して決定的な実行順を返す",
#   "処理": "入次数0のnodeをID順に取り出す",
#   "引数": {"successors": "node_idから後続集合への対応"},
#   "戻り値": "実行順のtuple"
# }
def _topological(successors: dict[str, set[str]]) -> tuple[str, ...]:
    degree = {key: 0 for key in successors}
    for targets in successors.values():
        for target in targets:
            degree[target] += 1
    ready = sorted(key for key, count in degree.items() if count == 0)
    order: list[str] = []
    while ready:
        key = ready.pop(0)
        order.append(key)
        for target in successors[key]:
            degree[target] -= 1
            if degree[target] == 0:
                ready.append(target)
        ready.sort()
    if len(order) != len(successors):
        raise FlowProfileError("cycle", "flow graph has a cycle")
    return tuple(order)


# {
#   "責務": "_reachable: 指定nodeを通らずに到達できるnodeを返す",
#   "処理": "始点から後続をたどり、除外nodeで打ち切る",
#   "引数": {"successors": "有効graph", "entry": "始点", "blocked": "除外するnode_id"},
#   "戻り値": "到達できるnode_idの集合"
# }
def _reachable(
    successors: dict[str, set[str]], entry: str, blocked: set[str]
) -> set[str]:
    seen: set[str] = set()
    stack = [entry]
    while stack:
        key = stack.pop()
        if key not in seen and key not in blocked:
            seen.add(key)
            stack.extend(successors[key])
    return seen


# {
#   "責務": "_check_guards: 外れたGUARDED部品と利用者の記録が一致するか確認する",
#   "処理": "safetyへの全経路が通らないGUARDED部品を外れたと扱い、記録と比べる",
#   "引数": {
#     "profile": "構成",
#     "catalog": "部品一覧",
#     "successors": "有効graph",
#     "entry": "始点",
#     "safety": "safety nodeのID"
#   },
#   "戻り値": "外れた部品IDのtuple"
# }
def _check_guards(
    profile: FlowProfile,
    catalog: FlowComponentCatalog,
    successors: dict[str, set[str]],
    entry: str,
    safety: str,
) -> tuple[str, ...]:
    removed = set()
    for component in catalog.guarded():
        blocked = {
            node.node_id for node in profile.nodes if node.component == component
        }
        # 部品のnodeを除いてもsafetyへ届くなら、回避できる経路がある。
        seen = _reachable(successors, entry, blocked)
        if safety in seen:
            removed.add(component)
    recorded = [item.component for item in profile.relaxed_guards]
    if removed - set(recorded):
        raise FlowProfileError(
            "guard_unacknowledged", ", ".join(sorted(removed - set(recorded)))
        )
    if set(recorded) - removed or len(set(recorded)) != len(recorded):
        raise FlowProfileError("invalid_relaxation", "record does not match the flow")
    return tuple(sorted(removed))
