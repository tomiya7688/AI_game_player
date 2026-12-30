"""検証済みFlowSnapshotをSession境界で固定し実行するAdapter（Issue #581）。

毎ステップgraphを再構築せず、compile済みFlowSnapshotのorderに沿って
登録済みStage handlerを実行する。Safety stageは常にsafe_stopで扱い、
optional/non-safety nodeの失敗・timeoutはfailure_policyに従って
bounded fallback（skip）またはsafe_stopとする。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ai_game_player.flow_profile import FlowNode, FlowProfile
from ai_game_player.flow_profile_validator import REQUIRED_SAFETY, FlowSnapshot

StageHandler = Callable[[Any], Any]


# {
#   "責務": "1つのnode実行結果をReplay比較可能な形で保持する。",
#   "フィールド": {
#     "node_id": "実行対象node ID",
#     "stage": "stage ID",
#     "status": "ok / skipped / safe_stop",
#     "elapsed_ms": "実行所要時間（ミリ秒）",
#     "detail": "理由やエラー種別"
#   }
# }
@dataclass(frozen=True, slots=True)
class FlowNodeTrace:
    node_id: str
    stage: str
    status: str
    elapsed_ms: int
    detail: str = ""


# {
#   "責務": "1ステップ分のFlowSnapshot実行トレースを保持する。",
#   "フィールド": {
#     "profile_id": "FlowProfile ID",
#     "version": "FlowProfile version",
#     "digest": "FlowSnapshot SHA256",
#     "node_records": "実行した各nodeの記録",
#     "stopped_reason": "停止理由。完了時は空文字",
#     "final_payload": "最終出力payload"
#   }
# }
@dataclass(frozen=True, slots=True)
class FlowExecutionTrace:
    profile_id: str
    version: int
    digest: str
    node_records: tuple[FlowNodeTrace, ...]
    stopped_reason: str
    final_payload: Any

    # {
    #   "責務": "トレースをReplayで比較しやすい辞書へ変換する。",
    #   "処理": ["identity・停止理由・各nodeの記録をdictにする"],
    #   "引数": [],
    #   "戻り値": {"dict": "比較用辞書"}
    # }
    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "version": self.version,
            "digest": self.digest,
            "stopped_reason": self.stopped_reason,
            "nodes": [
                {
                    "node_id": r.node_id,
                    "stage": r.stage,
                    "status": r.status,
                    "elapsed_ms": r.elapsed_ms,
                    "detail": r.detail,
                }
                for r in self.node_records
            ],
        }


# {
#   "責務": "FlowSnapshotとFlowProfileからSession用の固定実行計画を保持して実行する。",
#   "フィールド": {
#     "snapshot": "検証済みのimmutable FlowSnapshot",
#     "_plan": "snapshot.order順に固定したFlowNodeのtuple"
#   }
# }
class FlowSnapshotExecutionAdapter:
    # {
    #   "責務": "FlowSnapshotと元profileの対応を検査し、実行計画を一度だけ固定する。",
    #   "処理": [
    #     "profile_id・versionの一致を確かめる",
    #     "snapshot.orderの全nodeがprofileに存在することを確かめtupleへ固定する"
    #   ],
    #   "引数": {
    #     "snapshot": "compile_flow_profileが返したFlowSnapshot",
    #     "profile": "対応するFlowProfile"
    #   },
    #   "戻り値": [],
    #   "エラー": {"ValueError": "snapshotとprofileのID/version/node集合が不一致"}
    # }
    def __init__(self, snapshot: FlowSnapshot, profile: FlowProfile) -> None:
        if (
            snapshot.profile_id != profile.profile_id
            or snapshot.version != profile.version
        ):
            raise ValueError("snapshot does not match profile identity or version")
        nodes_by_id = {node.node_id: node for node in profile.nodes}
        plan: list[FlowNode] = []
        for node_id in snapshot.order:
            node = nodes_by_id.get(node_id)
            if node is None:
                raise ValueError(f"snapshot references unknown node: {node_id}")
            plan.append(node)
        self.snapshot = snapshot
        self._plan: tuple[FlowNode, ...] = tuple(plan)

    # {
    #   "責務": "固定済みの実行順をtupleで返す。",
    #   "処理": ["_planのnode_id列を返す"],
    #   "引数": [],
    #   "戻り値": {"tuple": "実行順のnode_id列"}
    # }
    @property
    def planned_node_ids(self) -> tuple[str, ...]:
        return tuple(node.node_id for node in self._plan)

    # {
    #   "責務": "1ステップ分のpayloadを固定計画に沿って実行しトレースを返す。",
    #   "処理": [
    #     "各nodeに対応するhandlerを呼び、所要時間を計測する",
    #     "Safety必須stageはskipを許さず常にsafe_stopにする",
    #     "非Safety nodeのfailure_policy=skipではpayloadを保ったまま次へ進む"
    #   ],
    #   "引数": {
    #     "payload": "初期入力payload",
    #     "handlers": "componentまたはnode_idからStageHandlerへの写像",
    #     "clock_ms": "単調時計関数（ミリ秒）"
    #   },
    #   "戻り値": {"FlowExecutionTrace": "実行結果と監査トレース"}
    # }
    def run_step(
        self,
        payload: Any,
        *,
        handlers: Mapping[str, StageHandler],
        clock_ms: Callable[[], int] = lambda: 0,
    ) -> FlowExecutionTrace:
        records: list[FlowNodeTrace] = []
        current = payload
        for node in self._plan:
            is_safety_stage = (
                node.stage in REQUIRED_SAFETY
                or node.stage in REQUIRED_SAFETY.values()
                or node.component in REQUIRED_SAFETY.values()
            )
            allow_skip = (not is_safety_stage) and node.failure_policy == "skip"
            handler = handlers.get(node.node_id) or handlers.get(node.component)
            if handler is None:
                if allow_skip:
                    records.append(
                        FlowNodeTrace(
                            node.node_id, node.stage, "skipped", 0, "missing_handler"
                        )
                    )
                    continue
                records.append(
                    FlowNodeTrace(
                        node.node_id, node.stage, "safe_stop", 0, "missing_handler"
                    )
                )
                return FlowExecutionTrace(
                    self.snapshot.profile_id,
                    self.snapshot.version,
                    self.snapshot.digest,
                    tuple(records),
                    f"missing_handler:{node.node_id}",
                    current,
                )

            start_ms = int(clock_ms())
            try:
                output = handler(current)
            except Exception as exc:  # noqa: BLE001
                elapsed = max(0, int(clock_ms()) - start_ms)
                detail = f"error:{type(exc).__name__}"
                if allow_skip:
                    records.append(
                        FlowNodeTrace(
                            node.node_id, node.stage, "skipped", elapsed, detail
                        )
                    )
                    continue
                records.append(
                    FlowNodeTrace(
                        node.node_id, node.stage, "safe_stop", elapsed, detail
                    )
                )
                return FlowExecutionTrace(
                    self.snapshot.profile_id,
                    self.snapshot.version,
                    self.snapshot.digest,
                    tuple(records),
                    f"{detail}:{node.node_id}",
                    current,
                )

            elapsed = max(0, int(clock_ms()) - start_ms)
            if elapsed > node.timeout_ms:
                if allow_skip:
                    records.append(
                        FlowNodeTrace(
                            node.node_id, node.stage, "skipped", elapsed, "timeout"
                        )
                    )
                    continue
                records.append(
                    FlowNodeTrace(
                        node.node_id, node.stage, "safe_stop", elapsed, "timeout"
                    )
                )
                return FlowExecutionTrace(
                    self.snapshot.profile_id,
                    self.snapshot.version,
                    self.snapshot.digest,
                    tuple(records),
                    f"timeout:{node.node_id}",
                    current,
                )

            current = output
            records.append(FlowNodeTrace(node.node_id, node.stage, "ok", elapsed))

        return FlowExecutionTrace(
            self.snapshot.profile_id,
            self.snapshot.version,
            self.snapshot.digest,
            tuple(records),
            "",
            current,
        )
