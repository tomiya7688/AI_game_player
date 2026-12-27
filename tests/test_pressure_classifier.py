"""負荷分類（LIGHT・MODERATE・HEAVY・BLOCKED）とadmissionの試験（Issue #545）。

時刻はすべて注入した値で、wall-clockの閾値は使わない。値の境界は #544 の Balanced Preset（仮の値）に合わせる。
"""

from __future__ import annotations

import math
import unittest
from typing import Any

from ai_game_player.pressure_classifier import (
    MAX_TRACKED_OPERATIONS,
    AdmissionDecision,
    AdmissionGate,
    AdmissionRecord,
    PressureTiming,
    ReasonCode,
    ResourceSample,
    WorkItem,
    WorkKind,
    apply_admission,
    evaluate_pressure,
    scene_factor,
)
from ai_game_player.resource_budget import (
    GIB,
    HostFacts,
    OperationClass,
    OperationCost,
    Preset,
    resolve_budget,
)

HOST_A = HostFacts(
    total_ram_bytes=32 * GIB,
    available_ram_bytes=20 * GIB,
    total_vram_bytes=8 * GIB,
    gpu_present=True,
)
RESOLVED_A = resolve_budget(Preset.BALANCED, HOST_A)
TIMING = PressureTiming(cooldown_s=10.0, max_sample_age_s=5.0)


# {
#   "責務": "_cost: 全項目を測定済みの操作コストを作る（試験用）",
#   "処理": "引数の資源量を使い、CPU・GPU・推論・キュー・I/Oは既定の軽い値にする",
#   "引数": "name: 操作名, ram: RAM(bytes), vram: VRAM(bytes)",
#   "戻り値": "OperationCost: 測定済みのコスト"
# }
def _cost(name: str = "op", ram: int = 4 * GIB, vram: int = 0) -> OperationCost:
    return OperationCost(
        name=name,
        ram_bytes=ram,
        vram_bytes=vram,
        cpu_percent=10.0,
        gpu_percent=10.0,
        inference_p95_ms=100.0,
        queue_wait_ms=0.0,
        disk_write_bytes_per_s=0,
    )


# {
#   "責務": "_raw: 正常な生の観測値を作る（試験用）",
#   "処理": "sampled_atを now にし、既定は余裕のある値にする。上書きしたい項目だけ引数で変える",
#   "引数": "now: 観測時刻（秒）, overrides: 上書きする項目",
#   "戻り値": "dict: 生の観測値"
# }
def _raw(now: float, **overrides: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "sampled_at": now,
        "available_ram_bytes": 20 * GIB,
        "available_vram_bytes": 6 * GIB,
        "cpu_percent": 10.0,
        "gpu_percent": 10.0,
        "disk_write_bytes_per_s": 0,
        "inference_p95_ms": 100.0,
        "queue_wait_ms": 0.0,
    }
    raw.update(overrides)
    return raw


# {
#   "責務": "_count_transitions: 系列の隣り合う値が変わった回数を数える（試験用）",
#   "処理": "先頭から隣り合う組を比べ、異なる組の数を返す",
#   "引数": "values: 比べる値の列",
#   "戻り値": "int: 変化の回数"
# }
def _count_transitions(values: list[Any]) -> int:
    return sum(1 for before, after in zip(values, values[1:]) if before != after)


# {
#   "責務": "PressureClassifierTest: 分類・圧迫・admissionの受入条件を試験する",
#   "フィールド": []
# }
class PressureClassifierTest(unittest.TestCase):
    # {
    #   "責務": "test_same_operation_changes_with_resources_and_host: 同じ操作がホストと資源で分類を変えることを試験する",
    #   "処理": "GPU学習の操作を、通常・VRAM圧迫・GPU不在の3条件で判定し、分類と決定を比べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_same_operation_changes_with_resources_and_host(self) -> None:
        item = WorkItem(_cost(vram=2 * GIB), kind=WorkKind.GPU_JOB)

        normal = AdmissionGate(TIMING).admit(item, _raw(0.0), 0.0, RESOLVED_A)
        self.assertEqual(normal.operation_class, OperationClass.MODERATE)
        self.assertEqual(normal.decision, AdmissionDecision.ADMIT)

        pressed = AdmissionGate(TIMING).admit(
            item, _raw(0.0, available_vram_bytes=1 * GIB), 0.0, RESOLVED_A
        )
        self.assertEqual(pressed.operation_class, OperationClass.HEAVY)
        self.assertEqual(pressed.decision, AdmissionDecision.DEFER)
        self.assertIn(ReasonCode.VRAM_PRESSURE, [r.code for r in pressed.reasons])

        no_gpu_host = HostFacts(
            total_ram_bytes=32 * GIB, available_ram_bytes=20 * GIB, total_vram_bytes=0
        )
        no_gpu = AdmissionGate(TIMING).admit(
            item, _raw(0.0), 0.0, resolve_budget(Preset.BALANCED, no_gpu_host)
        )
        self.assertEqual(no_gpu.operation_class, OperationClass.BLOCKED)
        self.assertEqual(no_gpu.decision, AdmissionDecision.REJECT)
        self.assertIn(
            ReasonCode.GPU_TRAINING_DISABLED, [r.code for r in no_gpu.reasons]
        )

    # {
    #   "責務": "test_same_operation_changes_with_total_ram: 同じ操作がRAMの総量で分類を変えることを試験する",
    #   "処理": "4GiBの操作を、総量32GiBと8GiBのホストで判定する。8GiBでは上限に近く重くなる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_same_operation_changes_with_total_ram(self) -> None:
        item = WorkItem(_cost(ram=4 * GIB))
        small_host = HostFacts(
            total_ram_bytes=8 * GIB,
            available_ram_bytes=6 * GIB,
            total_vram_bytes=8 * GIB,
            gpu_present=True,
        )
        large = AdmissionGate(TIMING).admit(item, _raw(0.0), 0.0, RESOLVED_A)
        small = AdmissionGate(TIMING).admit(
            item,
            _raw(0.0, available_ram_bytes=6 * GIB),
            0.0,
            resolve_budget(Preset.BALANCED, small_host),
        )
        self.assertEqual(large.operation_class, OperationClass.LIGHT)
        self.assertEqual(small.operation_class, OperationClass.HEAVY)
        self.assertEqual(small.decision, AdmissionDecision.DEFER)
        self.assertIn(ReasonCode.COST_OVER_BUDGET, [r.code for r in small.reasons])

    # {
    #   "責務": "test_scene_changes_inference_decision: 場面によって推論遅延の許容が変わり、未知の場面は厳しい側になることを試験する",
    #   "処理": "推論p95 1500msの学習操作を、場面ごとに判定する。未知の場面は realtime と同じ分類・理由・決定になることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_scene_changes_inference_decision(self) -> None:
        expected = {
            "realtime": AdmissionDecision.DEFER,
            "default": AdmissionDecision.ADMIT,
            "turn_based": AdmissionDecision.ADMIT,
            "unknown_scene": AdmissionDecision.DEFER,
        }
        events = {}
        for scene, decision in expected.items():
            with self.subTest(scene=scene):
                item = WorkItem(_cost(), kind=WorkKind.OPTIONAL_LEARNING, scene=scene)
                event = AdmissionGate(TIMING).admit(
                    item, _raw(0.0, inference_p95_ms=1500.0), 0.0, RESOLVED_A
                )
                self.assertEqual(event.decision, decision)
                events[scene] = event
        self.assertEqual(scene_factor("unknown_scene"), scene_factor("realtime"))
        self.assertEqual(
            events["unknown_scene"].operation_class, events["realtime"].operation_class
        )
        self.assertEqual(
            [r.code for r in events["unknown_scene"].reasons],
            [r.code for r in events["realtime"].reasons],
        )

    # {
    #   "責務": "test_inference_latency_uses_scene_hysteresis: 推論p95の圧迫が場面係数込みの閾値でヒステリシス判定されることを試験する",
    #   "処理": "realtimeの閾値の帯の内側の値を、圧迫中の履歴ありとなしで判定し、履歴ありだけHEAVYのままになることを確かめる。帯の下では解除されることも確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_inference_latency_uses_scene_hysteresis(self) -> None:
        threshold = RESOLVED_A.budget.max_inference_p95_ms * scene_factor("realtime")
        hysteresis = RESOLVED_A.budget.pressure_hysteresis
        inside = threshold * (1 - hysteresis) + 0.5
        below = threshold * (1 - hysteresis) - 1.0
        item = WorkItem(_cost(), kind=WorkKind.OPTIONAL_LEARNING, scene="realtime")

        gate = AdmissionGate(TIMING)
        hot = gate.admit(
            item, _raw(0.0, inference_p95_ms=threshold + 1.0), 0.0, RESOLVED_A
        )
        held = gate.admit(item, _raw(1.0, inference_p95_ms=inside), 1.0, RESOLVED_A)
        released = gate.admit(item, _raw(2.0, inference_p95_ms=below), 2.0, RESOLVED_A)
        self.assertEqual(hot.operation_class, OperationClass.HEAVY)
        self.assertEqual(held.operation_class, OperationClass.HEAVY)
        self.assertIn(ReasonCode.INFERENCE_LATENCY, [r.code for r in held.reasons])
        self.assertNotEqual(released.operation_class, OperationClass.HEAVY)

        fresh = AdmissionGate(TIMING).admit(
            item, _raw(0.0, inference_p95_ms=inside), 0.0, RESOLVED_A
        )
        self.assertNotEqual(fresh.operation_class, OperationClass.HEAVY)

    # {
    #   "責務": "test_oscillation_at_threshold_keeps_admission_bounded: 圧迫が毎回入れ替わってもadmissionが無制限に振動しないことを試験する",
    #   "処理": "待ち時間を20秒と0秒の間で毎秒入れ替え、100秒分の判定を集める。判定の数を先に確かめ、決定の遷移回数と変化の記録の数が一致し、決定の遷移回数がcooldownで決まる上限以下で、分類は入力どおり毎回変わることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_oscillation_at_threshold_keeps_admission_bounded(self) -> None:
        gate = AdmissionGate(TIMING)
        item = WorkItem(_cost(), kind=WorkKind.OPTIONAL_LEARNING)
        duration = 100
        events = []
        for tick in range(duration):
            wait = 20000.0 if tick % 2 == 0 else 0.0
            events.append(
                gate.admit(
                    item, _raw(float(tick), queue_wait_ms=wait), float(tick), RESOLVED_A
                )
            )
        self.assertEqual(len(events), duration)
        changes = sum(1 for event in events if event.changed)
        decision_changes = _count_transitions([event.decision for event in events])
        class_changes = _count_transitions([event.operation_class for event in events])
        upper = 2 * ((duration - 1) // 10) + 2
        self.assertGreater(changes, 1)
        # 最初の判定は記録を作るため changed になる。以降の changed は決定の遷移と一致する
        self.assertEqual(changes, decision_changes + 1)
        self.assertLessEqual(decision_changes, upper)
        # 分類は状態を持たず入力に従うため、毎回反転する（振動を抑えるのは決定のcooldown）
        self.assertEqual(class_changes, duration - 1)

    # {
    #   "責務": "test_pressure_band_does_not_toggle: ヒステリシスの帯の内側で振れても圧迫が反転しないことを試験する",
    #   "処理": "CPUを上限超えで圧迫させた後、上限×(1-h)と上限の間で振らせ、圧迫が1回しか入らないことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_pressure_band_does_not_toggle(self) -> None:
        limit = RESOLVED_A.budget.max_cpu_percent
        hysteresis = RESOLVED_A.budget.pressure_hysteresis
        inside = limit * (1 - hysteresis) + 0.5
        samples = [limit + 1.0] + [inside, limit - 0.5] * 20
        active: frozenset[str] = frozenset()
        transitions = 0
        for index, cpu in enumerate(samples):
            sample = ResourceSample(cpu_percent=cpu)
            snapshot = evaluate_pressure(active, sample, RESOLVED_A)
            now_active = "cpu" in snapshot.active_names()
            if index == 0:
                self.assertTrue(now_active)
            else:
                self.assertTrue(now_active, f"cpu pressure released at {cpu}")
            if now_active != ("cpu" in active):
                transitions += 1
            active = snapshot.active_names()
        self.assertEqual(transitions, 1)

    # {
    #   "責務": "test_fake_stream_reproduces_reasons_and_classes: 固定の観測列で、理由と分類が毎回同じになることを試験する",
    #   "処理": "VRAM圧迫→解消→cooldown内の保留→cooldown経過の列を2回流し、イベントの辞書が完全一致し、期待する理由と決定になることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fake_stream_reproduces_reasons_and_classes(self) -> None:
        item = WorkItem(_cost(vram=2 * GIB), kind=WorkKind.GPU_JOB)
        stream = [
            (0.0, _raw(0.0)),
            (1.0, _raw(1.0, available_vram_bytes=1 * GIB)),
            (2.0, _raw(2.0)),
            (12.0, _raw(12.0)),
        ]

        def run() -> list[dict[str, Any]]:
            gate = AdmissionGate(TIMING)
            return [
                gate.admit(item, raw, now, RESOLVED_A).to_mapping()
                for now, raw in stream
            ]

        first = run()
        self.assertEqual(first, run())
        steps = [
            ("admit", True, ["cost_over_budget"]),
            ("defer", True, ["cost_over_budget", "vram_pressure"]),
            ("defer", False, ["cost_over_budget", "held_by_cooldown"]),
            ("admit", True, ["cost_over_budget"]),
        ]
        self.assertEqual(len(first), len(steps))
        for event, (decision, changed, codes) in zip(first, steps):
            self.assertEqual(event["decision"], decision)
            self.assertEqual(event["changed"], changed)
            self.assertEqual([r["code"] for r in event["reasons"]], codes)
        vram_reason = first[1]["reasons"][1]
        self.assertEqual(vram_reason["resource"], "vram")
        self.assertAlmostEqual(vram_reason["observed"], 7 * GIB, delta=1024)
        self.assertAlmostEqual(vram_reason["threshold"], 6.8 * GIB, delta=1024)

    # {
    #   "責務": "test_unknown_and_invalid_samples_are_safe: 欠測・異常・古い値で危険な側に倒れないことを試験する",
    #   "処理": "NaN・負値・空きの超過・bool・古い値・時刻の欠落・未来の時刻・非辞書を与え、ADMITにならないか、安全側の理由が付くことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_and_invalid_samples_are_safe(self) -> None:
        generic = WorkItem(_cost())
        gpu_job = WorkItem(_cost(vram=2 * GIB), kind=WorkKind.GPU_JOB)

        nan_cpu = AdmissionGate(TIMING).admit(
            generic, _raw(0.0, cpu_percent=math.nan), 0.0, RESOLVED_A
        )
        self.assertEqual(nan_cpu.operation_class, OperationClass.MODERATE)
        codes = [r.code for r in nan_cpu.reasons]
        self.assertIn(ReasonCode.CPU_UNKNOWN, codes)
        self.assertIn(ReasonCode.SAMPLE_INVALID, codes)

        negative_ram = AdmissionGate(TIMING).admit(
            generic, _raw(0.0, available_ram_bytes=-1), 0.0, RESOLVED_A
        )
        self.assertEqual(negative_ram.decision, AdmissionDecision.DEFER)
        self.assertIn(ReasonCode.RAM_UNKNOWN, [r.code for r in negative_ram.reasons])

        over_total = AdmissionGate(TIMING).admit(
            generic, _raw(0.0, available_ram_bytes=64 * GIB), 0.0, RESOLVED_A
        )
        self.assertEqual(over_total.decision, AdmissionDecision.DEFER)

        bool_cpu = AdmissionGate(TIMING).admit(
            generic, _raw(0.0, cpu_percent=True), 0.0, RESOLVED_A
        )
        self.assertIn(ReasonCode.SAMPLE_INVALID, [r.code for r in bool_cpu.reasons])

        stale = AdmissionGate(TIMING).admit(gpu_job, _raw(0.0), 100.0, RESOLVED_A)
        self.assertEqual(stale.decision, AdmissionDecision.DEFER)
        self.assertIn(ReasonCode.SAMPLE_STALE, [r.code for r in stale.reasons])

        raw_without_time = _raw(0.0)
        del raw_without_time["sampled_at"]
        undated = AdmissionGate(TIMING).admit(
            generic, raw_without_time, 0.0, RESOLVED_A
        )
        self.assertNotEqual(undated.decision, AdmissionDecision.ADMIT)
        self.assertIn(ReasonCode.SAMPLE_UNDATED, [r.code for r in undated.reasons])

        future = AdmissionGate(TIMING).admit(generic, _raw(50.0), 0.0, RESOLVED_A)
        self.assertIn(ReasonCode.SAMPLE_UNDATED, [r.code for r in future.reasons])

        not_mapping = AdmissionGate(TIMING).admit(generic, None, 0.0, RESOLVED_A)
        self.assertNotEqual(not_mapping.decision, AdmissionDecision.ADMIT)

        unmeasured = WorkItem(OperationCost(name="op", ram_bytes=None, vram_bytes=0))
        rejected = AdmissionGate(TIMING).admit(unmeasured, _raw(0.0), 0.0, RESOLVED_A)
        self.assertEqual(rejected.decision, AdmissionDecision.REJECT)
        self.assertIn(ReasonCode.UNMEASURED_COST, [r.code for r in rejected.reasons])

    # {
    #   "責務": "test_time_backwards_does_not_relax: 時刻が逆行しても緩和されないことを試験する",
    #   "処理": "t=100で保留したあと、t=50に平常の観測を与え、決定が変わらないことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_time_backwards_does_not_relax(self) -> None:
        gate = AdmissionGate(TIMING)
        item = WorkItem(_cost(), kind=WorkKind.OPTIONAL_LEARNING)
        first = gate.admit(item, _raw(100.0, queue_wait_ms=20000.0), 100.0, RESOLVED_A)
        self.assertEqual(first.decision, AdmissionDecision.DEFER)
        second = gate.admit(item, _raw(50.0), 50.0, RESOLVED_A)
        self.assertEqual(second.decision, AdmissionDecision.DEFER)
        self.assertIn(ReasonCode.HELD_BY_COOLDOWN, [r.code for r in second.reasons])

    # {
    #   "責務": "test_cooldown_boundary_is_exact: 緩和はcooldownちょうどで許し、その直前では許さないことを試験する",
    #   "処理": "apply_admissionにDEFERの記録を与え、cooldown直前と直後で結果を比べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_cooldown_boundary_is_exact(self) -> None:
        prev = AdmissionRecord(AdmissionDecision.DEFER, 0.0)
        held, changed, is_held = apply_admission(
            prev, AdmissionDecision.ADMIT, 9.999, 10.0
        )
        self.assertEqual(
            (held.decision, changed, is_held), (AdmissionDecision.DEFER, False, True)
        )
        relaxed, changed, is_held = apply_admission(
            prev, AdmissionDecision.ADMIT, 10.0, 10.0
        )
        self.assertEqual(
            (relaxed.decision, changed, is_held), (AdmissionDecision.ADMIT, True, False)
        )

    # {
    #   "責務": "test_hard_limit_rejects_regardless_of_sample: 硬い上限を超える操作は観測によらず拒否されることを試験する",
    #   "処理": "RAMの上限を超える操作を、平常の観測で判定する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_hard_limit_rejects_regardless_of_sample(self) -> None:
        item = WorkItem(_cost(ram=64 * GIB))
        event = AdmissionGate(TIMING).admit(item, _raw(0.0), 0.0, RESOLVED_A)
        self.assertEqual(event.decision, AdmissionDecision.REJECT)
        self.assertIn(ReasonCode.OVER_HARD_LIMIT, [r.code for r in event.reasons])

    # {
    #   "責務": "test_contract_violations_raise: 契約外の設定・識別子・時刻を拒否することを試験する",
    #   "処理": "負のcooldown、非有限の鮮度、不正な場面名、不正な種別、非有限の時刻を与える",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_contract_violations_raise(self) -> None:
        with self.assertRaises(ValueError):
            PressureTiming(cooldown_s=-1.0)
        with self.assertRaises(ValueError):
            PressureTiming(max_sample_age_s=math.inf)
        with self.assertRaises(ValueError):
            WorkItem(_cost(), scene="../secret")
        with self.assertRaises(ValueError):
            WorkItem(_cost(), kind="bogus")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            AdmissionGate(TIMING).admit(
                WorkItem(_cost()), _raw(0.0), math.nan, RESOLVED_A
            )

    # {
    #   "責務": "test_tracked_operations_are_bounded: 操作ごとの記録が上限を超えないことを試験する",
    #   "処理": "上限より多い操作名を順に判定し、記録の件数が上限以下であることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_tracked_operations_are_bounded(self) -> None:
        gate = AdmissionGate(TIMING)
        for index in range(MAX_TRACKED_OPERATIONS + 20):
            item = WorkItem(_cost(name=f"op{index:04d}"))
            gate.admit(item, _raw(0.0), 0.0, RESOLVED_A)
        self.assertLessEqual(len(gate._records), MAX_TRACKED_OPERATIONS)


if __name__ == "__main__":
    unittest.main()
