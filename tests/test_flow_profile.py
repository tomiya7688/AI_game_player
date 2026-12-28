"""FlowProfile v1の復号・検査・Snapshot生成の試験（Issue #580）。fakeの部品だけを使う。"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from ai_game_player.flow_profile import (
    FLOW_NODE_FIELDS,
    FLOW_PROFILE_FIELDS,
    FlowProfile,
    FlowProfileError,
    decode_flow_profile,
    diff_flow_profiles,
)
from ai_game_player.flow_profile_validator import (
    FlowComponent,
    FlowComponentCatalog,
    compile_flow_profile,
)

SCHEMA_PATH = (
    Path(__file__).parents[1] / "schemas/flow_profile/v1/flow_profile.schema.json"
)
FRAME = ("frame.v1", 1)
ACTION = ("action.v1", 1)

# 部品ID: (kind, stage, 入力契約, 出力契約, 能力, GUARDEDか)
PARTS = {
    "core.capture": ("core_stage", "capture", FRAME, FRAME, ("screen.read",), False),
    "fake.ocr": ("provider", "perception", FRAME, FRAME, ("ocr.read",), False),
    "fake.ocr2": ("provider", "perception", FRAME, FRAME, ("ocr.read",), False),
    "fake.script": ("script", "ext.note", FRAME, FRAME, (), False),
    "fake.decide": ("provider", "decision", FRAME, ACTION, ("decision.choose",), False),
    "fake.log": ("adapter", "ext.log", ACTION, ACTION, (), False),
    "fake.risk": ("evaluator", "evaluation", ACTION, ACTION, (), True),
    "core.safety": ("core_stage", "safety", ACTION, ACTION, (), False),
    "core.execution": ("core_stage", "execution", ACTION, ACTION, (), False),
}
CHAIN = (
    "core.capture",
    "fake.ocr",
    "fake.decide",
    "fake.risk",
    "core.safety",
    "core.execution",
)


# {
#   "責務": "catalog: fake部品を登録した部品一覧を作る",
#   "処理": "PARTSの各行からFlowComponentを作る",
#   "引数": [],
#   "戻り値": "FlowComponentCatalog"
# }
def catalog() -> FlowComponentCatalog:
    return FlowComponentCatalog(
        FlowComponent(
            component=name,
            version="1",
            kind=kind,
            stage=stage,
            input_schema=source,
            output_schema=target,
            verified_capabilities=frozenset(capabilities),
            guarded=guarded,
        )
        for name, (kind, stage, source, target, capabilities, guarded) in PARTS.items()
    )


# {
#   "責務": "node: fake部品を使うnode文書を作る",
#   "処理": "部品定義と同じ値を持つdictを返し、指定fieldで上書きする",
#   "引数": {"name": "部品ID", "changes": "上書きするfield"},
#   "戻り値": "nodeのdict（node_idは部品IDと同じ）"
# }
def node(name: str, **changes: object) -> dict:
    kind, stage, source, target, capabilities, _ = PARTS[name]
    value = {
        "node_id": name,
        "kind": kind,
        "stage": stage,
        "component": name,
        "component_version": "1",
        "enabled": True,
        "input_schema": {"schema": source[0], "version": source[1]},
        "output_schema": {"schema": target[0], "version": target[1]},
        "timeout_ms": 100,
        "failure_policy": "safe_stop",
        "resource_class": "light",
        "capabilities": list(capabilities),
    }
    value.update(changes)
    return value


# {
#   "責務": "document: 直列のFlowProfile文書を作る",
#   "処理": "部品ID列をnodeと隣接edgeへ変換する",
#   "引数": {"names": "部品ID列", "changes": "上書きする最上位field"},
#   "戻り値": "FlowProfile文書のdict"
# }
def document(names: tuple[str, ...] = CHAIN, **changes: object) -> dict:
    value = {
        "schema_version": 1,
        "profile_id": "player.default",
        "version": 1,
        "base_flow_id": None,
        "nodes": [node(name) for name in names],
        "edges": [[a, b] for a, b in zip(names, names[1:])],
        "required_capabilities": ["decision.choose"],
        "relaxed_guards": [],
        "resource_profile_id": None,
        "provenance": "test",
    }
    value.update(changes)
    return value


# {
#   "責務": "relax: GUARDED部品を外す記録を作る",
#   "処理": "必須fieldを埋めたdictを返す",
#   "引数": {"component": "部品ID"},
#   "戻り値": "記録のdict"
# }
def relax(component: str) -> dict:
    return {
        "component": component,
        "reason": "検証用",
        "game_scope": "fake",
        "persistence": "session",
    }


# {
#   "責務": "FlowProfileTest: 復号・検査・差分の正常系と拒否を確かめる",
#   "フィールド": {}
# }
class FlowProfileTest(unittest.TestCase):
    # {
    #   "責務": "compile: 文書を復号して検査する",
    #   "処理": "from_dictの結果をfakeの部品一覧でcompileする",
    #   "引数": {"value": "文書"},
    #   "戻り値": "FlowSnapshot"
    # }
    def compile(self, value: dict):
        return compile_flow_profile(FlowProfile.from_dict(value), catalog())

    # {
    #   "責務": "rejects: 文書が指定codeで拒否されることを確かめる",
    #   "処理": "compileの例外codeを比較する",
    #   "引数": {"code": "期待するcode", "value": "文書"},
    #   "戻り値": []
    # }
    def rejects(self, code: str, value: dict) -> None:
        with self.assertRaises(FlowProfileError) as caught:
            self.compile(value)
        self.assertEqual(code, caught.exception.code, str(caught.exception))

    def test_valid_flow_and_round_trip(self):
        value = document()
        snapshot = self.compile(value)
        self.assertEqual(CHAIN, snapshot.order)
        self.assertEqual(snapshot, self.compile(copy.deepcopy(value)))
        profile = decode_flow_profile(json.dumps(value))
        self.assertEqual(value, profile.to_dict())

    def test_add_replace_reorder_and_branch(self):
        self.compile(document((*CHAIN[:2], "fake.script", *CHAIN[2:])))
        self.compile(document(("core.capture", "fake.ocr2", *CHAIN[2:])))
        self.compile(document(("core.capture", "fake.script", *CHAIN[1:])))
        value = document()
        value["nodes"].append(node("fake.script"))
        value["edges"] += [["fake.ocr", "fake.script"], ["fake.script", "fake.decide"]]
        self.compile(value)

    def test_optional_disable_is_spliced_and_checked(self):
        value = document()
        value["nodes"][1]["enabled"] = False
        snapshot = self.compile(value)
        self.assertNotIn("fake.ocr", snapshot.order)
        self.assertIn(("core.capture", "fake.decide"), snapshot.edges)
        broken = document()
        broken["nodes"][2]["enabled"] = False
        broken["required_capabilities"] = []
        self.rejects("schema_mismatch", broken)
        missing = document()
        missing["nodes"][1]["enabled"] = False
        missing["required_capabilities"] = ["ocr.read"]
        self.rejects("missing_capability", missing)

    def test_versions_fields_and_limits(self):
        self.rejects("unsupported_version", document(schema_version=2))
        for bad in (True, "1"):
            self.rejects("malformed", document(schema_version=bad))
        self.rejects("malformed", document(safety_override=True))
        tiered = document()
        tiered["nodes"][4]["tier"] = "optional"
        self.rejects("malformed", tiered)
        stale = document()
        stale["nodes"][1]["component_version"] = "2"
        self.rejects("component_mismatch", stale)
        many = document()
        many["nodes"] += [node("fake.script", node_id=f"n{i}") for i in range(70)]
        self.rejects("limit_exceeded", many)
        with self.assertRaises(FlowProfileError):
            decode_flow_profile('{"schema_version":1,"schema_version":1}')

    def test_graph_errors(self):
        value = document()
        value["edges"].append(["fake.decide", "fake.ocr"])
        self.rejects("cycle", value)
        value = document()
        value["edges"].append(["fake.ocr", "nowhere"])
        self.rejects("invalid_graph", value)
        value = document()
        value["nodes"].append(node("fake.script"))
        self.rejects("invalid_graph", value)
        value = document()
        value["nodes"].append(node("fake.ocr"))
        self.rejects("invalid_graph", value)
        value = document()
        value["nodes"][1]["stage"] = "planning"
        self.rejects("unknown_stage", value)
        self.rejects("stage_order", document(("fake.ocr", "core.capture", *CHAIN[2:])))
        value = document()
        value["nodes"][1]["component"] = "fake.unknown"
        self.rejects("unknown_component", value)
        value = document()
        value["nodes"][1]["output_schema"] = {"schema": "frame.v1", "version": 2}
        self.rejects("component_mismatch", value)
        value = document()
        value["edges"].append(["core.capture", "fake.risk"])
        self.rejects("schema_mismatch", value)

    def test_required_safety_cannot_be_removed_or_bypassed(self):
        for name in ("core.safety", "core.execution"):
            without = tuple(item for item in CHAIN if item != name)
            self.rejects("missing_safety", document(without))
            value = document()
            value["nodes"][CHAIN.index(name)]["enabled"] = False
            self.rejects("safety_disabled", value)
            value = document()
            value["nodes"][CHAIN.index(name)]["failure_policy"] = "skip"
            self.rejects("safety_bypass", value)
            value = document()
            value["nodes"][CHAIN.index(name)].update(
                component="fake.risk", kind="evaluator"
            )
            self.rejects("safety_replaced", value)
        value = document()
        value["edges"].append(["fake.decide", "core.execution"])
        self.rejects("safety_bypass", value)
        value = document()
        value["nodes"].append(node("core.safety", node_id="safety.second"))
        value["edges"].append(["fake.risk", "safety.second"])
        self.rejects("safety_replaced", value)

    def test_every_terminal_path_passes_execution(self):
        # safetyの後の分岐、safety前の行き止まり、executionを飛ばす合流を拒否する。
        for name, extra in (
            ("fake.log", [["core.safety", "fake.log"]]),
            ("fake.log", [["fake.risk", "fake.log"]]),
            ("fake.script", [["fake.ocr", "fake.script"]]),
            (
                "fake.log",
                [["core.safety", "fake.log"], ["core.execution", "fake.log"]],
            ),
        ):
            value = document()
            value["nodes"].append(node(name))
            value["edges"] += extra
            self.rejects("safety_bypass", value)
        # execution後の観測nodeは許可する。
        self.compile(document((*CHAIN, "fake.log")))

    def test_locked_kernel_is_outside_the_flow(self):
        for field, bad in (
            ("node_id", "kernel.stop"),
            ("component", "kernel.safety"),
            ("capabilities", ["kernel.disable"]),
        ):
            value = document()
            value["nodes"][1][field] = bad
            if field == "node_id":
                value["edges"] = [
                    [bad if end == "fake.ocr" else end for end in edge]
                    for edge in value["edges"]
                ]
            self.rejects("locked_kernel", value)
        self.rejects("locked_kernel", document(relaxed_guards=[relax("kernel.stop")]))

    def test_capabilities_are_fail_closed(self):
        value = document()
        value["nodes"][1]["capabilities"] = ["ocr.read", "vision.llm"]
        self.rejects("unverified_capability", value)
        for bad in ("input.direct", "safety.override"):
            value = document()
            value["nodes"][1]["capabilities"] = [bad]
            self.rejects("forbidden_capability", value)
        self.rejects(
            "missing_capability", document(required_capabilities=["vision.llm"])
        )
        with self.assertRaises(FlowProfileError):
            compile_flow_profile(
                FlowProfile.from_dict(document()), FlowComponentCatalog(())
            )

    def test_guarded_component_needs_record(self):
        without = tuple(item for item in CHAIN if item != "fake.risk")
        self.rejects("guard_unacknowledged", document(without))
        snapshot = self.compile(document(without, relaxed_guards=[relax("fake.risk")]))
        self.assertEqual(("fake.risk",), snapshot.relaxed_guards)
        disabled = document()
        disabled["nodes"][3]["enabled"] = False
        self.rejects("guard_unacknowledged", disabled)
        branch = document()
        branch["edges"].append(["fake.decide", "core.safety"])
        self.rejects("guard_unacknowledged", branch)
        skipped = document()
        skipped["nodes"][3]["failure_policy"] = "skip"
        self.rejects("safety_bypass", skipped)
        self.rejects(
            "invalid_relaxation", document(relaxed_guards=[relax("fake.risk")])
        )
        self.rejects(
            "invalid_relaxation", document(relaxed_guards=[relax("core.safety")])
        )

    def test_catalog_cannot_redefine_safety(self):
        for changes in ({"guarded": True}, {"kind": "script"}, {"stage": "ext.x"}):
            values = {
                "component": "core.safety",
                "version": "1",
                "kind": "core_stage",
                "stage": "safety",
                "input_schema": ACTION,
                "output_schema": ACTION,
                **changes,
            }
            with self.assertRaises(FlowProfileError):
                FlowComponentCatalog((FlowComponent(**values),))

    def test_diff_from_base(self):
        base = FlowProfile.from_dict(document())
        changed = document(
            ("core.capture", "fake.ocr2", *CHAIN[2:]), base_flow_id="player.default"
        )
        changed["nodes"][2]["timeout_ms"] = 200
        difference = diff_flow_profiles(base, FlowProfile.from_dict(changed))
        self.assertEqual(("fake.ocr2",), difference.added)
        self.assertEqual(("fake.ocr",), difference.removed)
        self.assertEqual(("fake.decide",), difference.changed)
        with self.assertRaises(FlowProfileError):
            diff_flow_profiles(base, base)

    def test_json_schema_matches_fields(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.assertEqual(sorted(FLOW_PROFILE_FIELDS), sorted(schema["required"]))
        self.assertEqual(
            sorted(FLOW_NODE_FIELDS), sorted(schema["$defs"]["node"]["required"])
        )


if __name__ == "__main__":
    unittest.main()
