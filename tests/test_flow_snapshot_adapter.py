"""FlowSnapshotExecutionAdapter の正常系・skip・safe_stop・identity検査の単体テスト。"""

from __future__ import annotations

import unittest

from ai_game_player.flow_profile import FlowNode, FlowProfile
from ai_game_player.flow_profile_validator import FlowSnapshot
from ai_game_player.flow_snapshot_adapter import FlowSnapshotExecutionAdapter


# {
#   "責務": "試験用の最小FlowNodeを作る。",
#   "処理": ["既定値と引数からFlowNodeを返す"],
#   "引数": {"node_id": "node ID", "stage": "stage ID", "component": "部品ID", "failure_policy": "失敗時方針", "timeout_ms": "上限ms"},
#   "戻り値": {"FlowNode": "試験用node"}
# }
def _node(
    node_id: str,
    stage: str,
    component: str,
    *,
    failure_policy: str = "safe_stop",
    timeout_ms: int = 100,
) -> FlowNode:
    return FlowNode(
        node_id=node_id,
        kind="core_stage" if stage.startswith("core.") else "extension",
        stage=stage,
        component=component,
        component_version="1.0",
        enabled=True,
        input_schema="any/v1",
        output_schema="any/v1",
        timeout_ms=timeout_ms,
        failure_policy=failure_policy,
        resource_class="cpu",
        capabilities=(),
    )


# {
#   "責務": "試験用の最小FlowProfileとFlowSnapshotの組を作る。",
#   "処理": ["optional nodeとsafety/execution nodeを含む構成を返す"],
#   "引数": {"opt_policy": "optional nodeのfailure_policy", "safety_policy": "safety nodeのfailure_policy"},
#   "戻り値": {"tuple": "(FlowSnapshot, FlowProfile)"}
# }
def _fixture(
    *, opt_policy: str = "skip", safety_policy: str = "safe_stop"
) -> tuple[FlowSnapshot, FlowProfile]:
    nodes = (
        _node("opt", "ext.hook", "hook.opt", failure_policy=opt_policy, timeout_ms=50),
        _node("safe", "core.safety", "core.safety", failure_policy=safety_policy),
        _node("exec", "core.execution", "core.execution"),
    )
    edges = (
        ("opt", "safe"),
        ("safe", "exec"),
    )
    profile = FlowProfile(
        schema_version=1,
        profile_id="test-flow",
        version=2,
        base_flow_id="base",
        nodes=nodes,
        edges=edges,
        required_capabilities=(),
        relaxed_guards=(),
        resource_profile_id="res-default",
        provenance="test",
    )
    snapshot = FlowSnapshot(
        profile_id="test-flow",
        version=2,
        order=("opt", "safe", "exec"),
        edges=(("opt", "safe"), ("safe", "exec")),
        relaxed_guards=(),
        digest="abc123",
    )
    return snapshot, profile


# {
#   "責務": "FlowSnapshotExecutionAdapterの契約を検証する。",
#   "フィールド": {}
# }
class FlowSnapshotExecutionAdapterTest(unittest.TestCase):
    # {
    #   "責務": "正常系で全nodeが順番どおり実行されトレースが残ることを確かめる。",
    #   "処理": ["3つのhandlerを渡してrun_stepを実行する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_runs_in_snapshot_order_and_records_trace(self) -> None:
        snapshot, profile = _fixture()
        adapter = FlowSnapshotExecutionAdapter(snapshot, profile)
        self.assertEqual(adapter.planned_node_ids, ("opt", "safe", "exec"))

        trace = adapter.run_step(
            ["init"],
            handlers={
                "opt": lambda x: [*x, "opt"],
                "core.safety": lambda x: [*x, "safe"],
                "core.execution": lambda x: [*x, "exec"],
            },
        )
        self.assertEqual(trace.stopped_reason, "")
        self.assertEqual(trace.final_payload, ["init", "opt", "safe", "exec"])
        self.assertEqual([r.status for r in trace.node_records], ["ok", "ok", "ok"])
        self.assertEqual(trace.to_summary_dict()["digest"], "abc123")

    # {
    #   "責務": "optional nodeの例外・timeoutがskipされ、本流が継続することを確かめる。",
    #   "処理": ["例外発生handlerとtimeout超過時計で実行する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_optional_node_failure_and_timeout_skip(self) -> None:
        snapshot, profile = _fixture(opt_policy="skip")
        adapter = FlowSnapshotExecutionAdapter(snapshot, profile)

        def boom(_: object) -> object:
            raise RuntimeError("boom")

        trace = adapter.run_step(
            "payload",
            handlers={
                "opt": boom,
                "core.safety": lambda x: f"{x}+safe",
                "core.execution": lambda x: f"{x}+exec",
            },
        )
        self.assertEqual(trace.stopped_reason, "")
        self.assertEqual(trace.final_payload, "payload+safe+exec")
        self.assertEqual(trace.node_records[0].status, "skipped")

        ticks = iter([0, 100, 100, 105, 105, 110])
        timeout_trace = adapter.run_step(
            "payload",
            handlers={
                "opt": lambda x: "bad",
                "core.safety": lambda x: f"{x}+safe",
                "core.execution": lambda x: f"{x}+exec",
            },
            clock_ms=lambda: next(ticks),
        )
        self.assertEqual(timeout_trace.stopped_reason, "")
        self.assertEqual(timeout_trace.node_records[0].detail, "timeout")
        self.assertEqual(timeout_trace.final_payload, "payload+safe+exec")

    # {
    #   "責務": "Safety stageはfailure_policy=skipでも失敗時に必ずsafe_stopすることを確かめる。",
    #   "処理": ["core.safetyで例外を発生させexecutionが呼ばれないことを検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_safety_stage_never_skips_on_failure(self) -> None:
        snapshot, profile = _fixture(safety_policy="skip")
        adapter = FlowSnapshotExecutionAdapter(snapshot, profile)
        executed = []

        def fail_safety(_: object) -> object:
            raise RuntimeError("safety down")

        trace = adapter.run_step(
            "payload",
            handlers={
                "opt": lambda x: x,
                "core.safety": fail_safety,
                "core.execution": lambda x: executed.append(x) or x,
            },
        )
        self.assertEqual(executed, [])
        self.assertTrue(trace.stopped_reason.startswith("error:RuntimeError:safe"))
        self.assertEqual(trace.node_records[-1].status, "safe_stop")

    # {
    #   "責務": "snapshotとprofileの不一致を起動前に拒否することを確かめる。",
    #   "処理": ["versionが異なるsnapshotでValueErrorを検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mismatched_snapshot_rejected(self) -> None:
        snapshot, profile = _fixture()
        wrong = FlowSnapshot(
            profile_id=snapshot.profile_id,
            version=99,
            order=snapshot.order,
            edges=snapshot.edges,
            relaxed_guards=(),
            digest=snapshot.digest,
        )
        with self.assertRaises(ValueError):
            FlowSnapshotExecutionAdapter(wrong, profile)


if __name__ == "__main__":
    unittest.main()
