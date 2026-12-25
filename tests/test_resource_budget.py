"""ResourceBudget・Preset解決・保存読込・操作分類の試験（Issue #544）。

一時ファイルは環境変数 AI_GAME_PLAYER_TEST_TMP があればその下に作る（Cドライブを避けるため）。
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
import tempfile
import time
import unittest
from pathlib import Path

from ai_game_player.resource_budget import (
    GIB,
    HARD_MAX_CPU_PERCENT,
    HARD_RESERVE_RAM_ABSOLUTE_FLOOR,
    MIB,
    PRESET_BUDGETS,
    SCHEMA_VERSION,
    UNKNOWN_TOTAL_RAM_FALLBACK_BYTES,
    HostFacts,
    OperationClass,
    OperationCost,
    Preset,
    ResourceAmount,
    ResourceBudget,
    apply_hysteresis,
    classify_operation,
    dominant_bottleneck,
    load_budget,
    resolve_budget,
    save_budget,
)

TEST_TMP = os.environ.get("AI_GAME_PLAYER_TEST_TMP") or None
FULL_HOST = HostFacts(
    total_ram_bytes=32 * GIB,
    available_ram_bytes=16 * GIB,
    total_vram_bytes=8 * GIB,
    gpu_present=True,
)
NO_VRAM_HOST = HostFacts(
    total_ram_bytes=32 * GIB, available_ram_bytes=16 * GIB, total_vram_bytes=0
)


# {
#   "責務": "ResourceBudgetTest: 予算・Preset・保存・分類の受入条件を試験する",
#   "フィールド": []
# }
class ResourceBudgetTest(unittest.TestCase):
    # {
    #   "責務": "_tmp_dir: 試験ごとの一時ディレクトリを作る",
    #   "処理": "環境変数の場所があればその下に、なければ既定の一時領域に作り、後始末を登録する",
    #   "引数": [],
    #   "戻り値": "Path: 一時ディレクトリ"
    # }
    def _tmp_dir(self) -> Path:
        directory = tempfile.TemporaryDirectory(dir=TEST_TMP)
        self.addCleanup(directory.cleanup)
        return Path(directory.name)

    # {
    #   "責務": "test_amount_rejects_contract_violations: 資源量の契約外の値を拒否する",
    #   "処理": "負のbyte、bool、0、1超の割合、未知のkindを試す",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_amount_rejects_contract_violations(self) -> None:
        for kind, value in (
            ("absolute", -1),
            ("absolute", True),
            ("absolute", 1.5),
            ("ratio", 0),
            ("ratio", 1.5),
            ("ratio", math.nan),
            ("ratio", True),
            ("bytes", 1),
        ):
            with self.subTest(kind=kind, value=value), self.assertRaises(ValueError):
                ResourceAmount(kind, value)

    # {
    #   "責務": "test_amount_resolves_absolute_and_ratio: 絶対値と割合をbyteへ変換する",
    #   "処理": "absoluteはそのまま、ratioは総量に掛け、総量不明はNoneになることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_amount_resolves_absolute_and_ratio(self) -> None:
        self.assertEqual(
            ResourceAmount("absolute", 5 * MIB).resolve_bytes(None), 5 * MIB
        )
        self.assertEqual(ResourceAmount("ratio", 0.5).resolve_bytes(8 * GIB), 4 * GIB)
        self.assertIsNone(ResourceAmount("ratio", 0.5).resolve_bytes(None))

    # {
    #   "責務": "test_budget_rejects_out_of_range_values: 予算の範囲外・型違いを拒否する",
    #   "処理": "既定予算から1項目ずつ壊した値を作り、ValueErrorになることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_budget_rejects_out_of_range_values(self) -> None:
        base = PRESET_BUDGETS[Preset.BALANCED]
        bad_values = {
            "max_cpu_percent": 0.0,
            "max_gpu_percent": math.inf,
            "max_inference_p95_ms": 60001.0,
            "max_queue_wait_ms": -1.0,
            "max_disk_write_bytes_per_s": -1,
            "training_priority": 0,
            "pressure_hysteresis": 0.5,
            "schema_version": 2,
        }
        for name, value in bad_values.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                dataclasses.replace(base, **{name: value})
        with self.assertRaises(ValueError):
            dataclasses.replace(base, training_priority=True)
        with self.assertRaises(ValueError):
            dataclasses.replace(base, max_ram=0.5)

    # {
    #   "責務": "test_budget_and_host_are_immutable: 予算と実測値が後から書き換わらないことを確かめる",
    #   "処理": "属性へ代入し、FrozenInstanceErrorになることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_budget_and_host_are_immutable(self) -> None:
        with self.assertRaises(dataclasses.FrozenInstanceError):
            PRESET_BUDGETS[Preset.AUTO].training_priority = 1  # type: ignore[misc]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            FULL_HOST.total_ram_bytes = 1  # type: ignore[misc]

    # {
    #   "責務": "test_host_facts_reject_negative_values: 実測値の負の数や範囲外を拒否する",
    #   "処理": "RAM・VRAMの負数、GPU有無の非bool、使用率の範囲外を試す",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_host_facts_reject_negative_values(self) -> None:
        with self.assertRaises(ValueError):
            HostFacts(total_ram_bytes=-1)
        with self.assertRaises(ValueError):
            HostFacts(total_vram_bytes=True)
        with self.assertRaises(ValueError):
            HostFacts(gpu_present="yes")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            HostFacts(cpu_percent=101.0)

    # {
    #   "責務": "test_save_and_load_round_trip: 保存した予算を読み直すと同じ値になる",
    #   "処理": "Balancedを保存して読み、版・出所・理由を確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_save_and_load_round_trip(self) -> None:
        path = self._tmp_dir() / "budget.json"
        budget = PRESET_BUDGETS[Preset.BALANCED]
        save_budget(path, budget)
        result = load_budget(path)
        self.assertEqual(result.budget, budget)
        self.assertEqual((result.source, result.reason), ("file", "loaded"))
        self.assertEqual(
            json.loads(path.read_text(encoding="utf-8"))["schema_version"],
            SCHEMA_VERSION,
        )

    # {
    #   "責務": "test_load_missing_returns_default_without_creating_file: 無いファイルは既定値を返し、作らない",
    #   "処理": "存在しないパスを読み、Auto既定とmissingの理由、ファイルが無いことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_load_missing_returns_default_without_creating_file(self) -> None:
        path = self._tmp_dir() / "absent.json"
        result = load_budget(path)
        self.assertEqual(result.budget, PRESET_BUDGETS[Preset.AUTO])
        self.assertEqual((result.source, result.reason), ("default", "missing"))
        self.assertFalse(path.exists())

    # {
    #   "責務": "test_load_invalid_files_fall_back_and_keep_file: 壊れた・版違い・大きすぎるファイルは既定値に戻し、上書きしない",
    #   "処理": "不正JSON、版違い、未知の項目、64KiB超を順に読み、ファイル内容が変わらないことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_load_invalid_files_fall_back_and_keep_file(self) -> None:
        directory = self._tmp_dir()
        good = {
            "schema_version": SCHEMA_VERSION,
            "budget": PRESET_BUDGETS[Preset.BALANCED].to_mapping(),
        }
        wrong_version = dict(good, schema_version=99)
        extra_key = {
            "schema_version": SCHEMA_VERSION,
            "budget": dict(good["budget"], unknown_field=1),
        }
        cases = {
            "broken.json": "{not json",
            "version.json": json.dumps(wrong_version),
            "extra.json": json.dumps(extra_key),
            "huge.json": " " * (64 * 1024 + 1),
        }
        for name, content in cases.items():
            path = directory / name
            path.write_text(content, encoding="utf-8")
            with self.subTest(name=name):
                result = load_budget(path)
                self.assertEqual(result.budget, PRESET_BUDGETS[Preset.AUTO])
                self.assertEqual((result.source, result.reason), ("default", "invalid"))
                self.assertEqual(path.read_text(encoding="utf-8"), content)

    # {
    #   "責務": "test_from_mapping_rejects_missing_and_unknown_keys: 欠落・未知の項目を拒否する",
    #   "処理": "保存辞書から1項目を消す、または余分な項目を足して、ValueErrorを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_from_mapping_rejects_missing_and_unknown_keys(self) -> None:
        mapping = PRESET_BUDGETS[Preset.AUTO].to_mapping()
        missing = dict(mapping)
        del missing["training_priority"]
        with self.assertRaises(ValueError):
            ResourceBudget.from_mapping(missing)
        with self.assertRaises(ValueError):
            ResourceBudget.from_mapping(dict(mapping, extra=1))
        bad_amount = dict(mapping, max_ram={"kind": "ratio"})
        with self.assertRaises(ValueError):
            ResourceBudget.from_mapping(bad_amount)

    # {
    #   "責務": "test_unknown_or_zero_vram_falls_back_to_no_gpu: VRAMが不明・0・GPU無しなら安全な既定値でGPU学習を不可にする",
    #   "処理": "Performanceを選んでも、VRAM不明・0・GPU無しでgpu_training_allowedが偽、VRAM上限が0になることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_or_zero_vram_falls_back_to_no_gpu(self) -> None:
        unknown = HostFacts(total_ram_bytes=32 * GIB, available_ram_bytes=16 * GIB)
        absent = HostFacts(
            total_ram_bytes=32 * GIB, total_vram_bytes=4 * GIB, gpu_present=False
        )
        for host, reason in (
            (unknown, "gpu_training_disabled:vram_unknown"),
            (NO_VRAM_HOST, "gpu_training_disabled:vram_zero"),
            (absent, "gpu_training_disabled:gpu_absent"),
        ):
            with self.subTest(reason=reason):
                resolved = resolve_budget(Preset.PERFORMANCE, host)
                self.assertFalse(resolved.gpu_training_allowed)
                self.assertEqual(resolved.vram_limit_bytes(), 0)
                self.assertIn(reason, resolved.diagnostics)

    # {
    #   "責務": "test_hardware_precedes_preset: ハードウェアの可否がPresetとユーザー上書きより優先することを確かめる",
    #   "処理": "VRAM 0の環境でPerformanceとVRAM上限の上書きを与えてもGPU学習が不可のままなことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_hardware_precedes_preset(self) -> None:
        resolved = resolve_budget(
            Preset.PERFORMANCE,
            NO_VRAM_HOST,
            {"max_vram": ResourceAmount("ratio", 0.9)},
        )
        self.assertFalse(resolved.gpu_training_allowed)
        self.assertEqual(resolved.vram_limit_bytes(), 0)
        self.assertEqual(dict(resolved.sources)["max_vram"], "user")

    # {
    #   "責務": "test_user_override_beats_preset_within_hard_limits: 利用者の上書きがPresetに勝つが硬い上限は外せないことを確かめる",
    #   "処理": "上書きが出所userになること、CPU 100と予約RAM 1%が硬い上限へ丸められ診断に残ることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_user_override_beats_preset_within_hard_limits(self) -> None:
        resolved = resolve_budget(
            Preset.PERFORMANCE,
            FULL_HOST,
            {
                "max_cpu_percent": 100.0,
                "reserve_ram": ResourceAmount("ratio", 0.01),
                "training_priority": 2,
            },
        )
        sources = dict(resolved.sources)
        self.assertEqual(sources["training_priority"], "user")
        self.assertEqual(sources["max_inference_p95_ms"], "preset")
        self.assertEqual(resolved.budget.max_cpu_percent, HARD_MAX_CPU_PERCENT)
        self.assertEqual(resolved.budget.reserve_ram, ResourceAmount("ratio", 0.10))
        self.assertIn("hard_cap_applied:max_cpu_percent", resolved.diagnostics)
        self.assertIn("hard_floor_applied:reserve_ram", resolved.diagnostics)

    # {
    #   "責務": "test_absolute_reserve_floor_cannot_be_disabled: 絶対値の予約RAMを0にしてもOS下限が残ることを確かめる",
    #   "処理": "予約RAMを0 byteにして解決し、下限の2GiBへ丸められることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_absolute_reserve_floor_cannot_be_disabled(self) -> None:
        resolved = resolve_budget(
            Preset.PERFORMANCE,
            FULL_HOST,
            {"reserve_ram": ResourceAmount("absolute", 0)},
        )
        self.assertEqual(
            resolved.budget.reserve_ram.value, HARD_RESERVE_RAM_ABSOLUTE_FLOOR
        )
        self.assertEqual(resolved.ram_reserve_bytes(), HARD_RESERVE_RAM_ABSOLUTE_FLOOR)

    # {
    #   "責務": "test_override_rejects_unknown_and_wrong_types: 未知の項目・型違いの上書きを拒否する",
    #   "処理": "存在しない項目、版の上書き、割合の代わりに数値を渡した場合にValueErrorを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_override_rejects_unknown_and_wrong_types(self) -> None:
        with self.assertRaises(ValueError):
            resolve_budget(Preset.AUTO, FULL_HOST, {"no_such_field": 1})
        with self.assertRaises(ValueError):
            resolve_budget(Preset.AUTO, FULL_HOST, {"schema_version": 2})
        with self.assertRaises(ValueError):
            resolve_budget(Preset.AUTO, FULL_HOST, {"max_ram": 0.5})

    # {
    #   "責務": "test_unknown_total_ram_uses_fallback: RAM総量が不明なら仮の安全な上限を使い、診断に残す",
    #   "処理": "総量不明で解決し、上限が仮の4GiBになり、診断が付くことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_total_ram_uses_fallback(self) -> None:
        resolved = resolve_budget(Preset.AUTO, HostFacts(total_vram_bytes=0))
        self.assertEqual(resolved.ram_limit_bytes(), UNKNOWN_TOTAL_RAM_FALLBACK_BYTES)
        self.assertIn("ram_total_unknown:fallback_4GiB", resolved.diagnostics)

    # {
    #   "責務": "test_classify_unknown_and_blocked_cases: 未測定や使えない資源の操作をBLOCKEDにすることを確かめる",
    #   "処理": "VRAM未測定、VRAM使用でGPU不可、RAM未測定、空きRAM不足の4件を分類する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_classify_unknown_and_blocked_cases(self) -> None:
        resolved = resolve_budget(Preset.AUTO, FULL_HOST)
        no_gpu = resolve_budget(Preset.AUTO, NO_VRAM_HOST)
        cases = (
            (OperationCost("unknown_vram", 1 * MIB, None), resolved),
            (OperationCost("gpu_job", 1 * MIB, 1 * GIB), no_gpu),
            (OperationCost("unknown_ram", None, 0), resolved),
            (OperationCost("too_big_ram", 20 * GIB, 0), resolved),
        )
        for cost, budget in cases:
            with self.subTest(name=cost.name):
                self.assertIs(classify_operation(cost, budget), OperationClass.BLOCKED)
        tight = HostFacts(
            total_ram_bytes=32 * GIB,
            available_ram_bytes=2 * GIB,
            total_vram_bytes=8 * GIB,
        )
        self.assertIs(
            classify_operation(
                OperationCost(
                    "needs_free_ram",
                    1 * GIB,
                    0,
                    cpu_percent=1.0,
                    gpu_percent=0.0,
                    inference_p95_ms=1.0,
                    queue_wait_ms=1.0,
                    disk_write_bytes_per_s=0,
                ),
                resolve_budget(Preset.AUTO, tight),
            ),
            OperationClass.BLOCKED,
        )

    # {
    #   "責務": "test_classify_light_moderate_heavy: 使用率と上限超えに応じて分類が段階的に変わることを確かめる",
    #   "処理": "小さい操作はLIGHT、未測定の項目はMODERATE、RAM使用率が閾値を超えるとHEAVY、推論p95が上限を超えるとHEAVYになることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_classify_light_moderate_heavy(self) -> None:
        resolved = resolve_budget(Preset.AUTO, FULL_HOST)
        light = OperationCost(
            "ewma_update",
            1 * MIB,
            0,
            cpu_percent=1.0,
            gpu_percent=0.0,
            inference_p95_ms=1.0,
            queue_wait_ms=1.0,
            disk_write_bytes_per_s=1,
        )
        self.assertIs(classify_operation(light, resolved), OperationClass.LIGHT)
        unmeasured_cpu = OperationCost("unmeasured", 1 * MIB, 0)
        self.assertIs(
            classify_operation(unmeasured_cpu, resolved), OperationClass.MODERATE
        )
        # 空きRAMが多い環境で、RAM上限の半分を超える操作はHEAVYになる（予約RAMは空きから引く）。
        roomy = HostFacts(
            total_ram_bytes=32 * GIB,
            available_ram_bytes=30 * GIB,
            total_vram_bytes=8 * GIB,
        )
        ram_heavy = OperationCost(
            "dataset_window",
            9 * GIB,
            0,
            cpu_percent=1.0,
            gpu_percent=0.0,
            inference_p95_ms=1.0,
            queue_wait_ms=1.0,
            disk_write_bytes_per_s=1,
        )
        self.assertIs(
            classify_operation(ram_heavy, resolve_budget(Preset.AUTO, roomy)),
            OperationClass.HEAVY,
        )
        slow = OperationCost(
            "slow_model",
            1 * MIB,
            0,
            cpu_percent=1.0,
            gpu_percent=0.0,
            inference_p95_ms=5000.0,
            queue_wait_ms=1.0,
            disk_write_bytes_per_s=1,
        )
        self.assertIs(classify_operation(slow, resolved), OperationClass.HEAVY)

    # {
    #   "責務": "test_bottleneck_identifies_dominant_resource: 上限に最も近い資源を返す",
    #   "処理": "余裕ありはNone、VRAM超過はvram、未知の資源名はValueError、上限0で使用中はvramになることを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_bottleneck_identifies_dominant_resource(self) -> None:
        resolved = resolve_budget(Preset.AUTO, FULL_HOST)
        self.assertIsNone(dominant_bottleneck({"cpu": 1.0, "ram": 1.0}, resolved))
        vram_limit = float(resolved.vram_limit_bytes())
        self.assertEqual(
            dominant_bottleneck({"vram": vram_limit * 1.2, "cpu": 10.0}, resolved),
            "vram",
        )
        self.assertEqual(
            dominant_bottleneck(
                {"vram": 1.0}, resolve_budget(Preset.AUTO, NO_VRAM_HOST)
            ),
            "vram",
        )
        with self.assertRaises(ValueError):
            dominant_bottleneck({"power": 1.0}, resolved)

    # {
    #   "責務": "test_hysteresis_prevents_flapping: 境界付近で圧迫状態が振動しないことを確かめる",
    #   "処理": "上限直下・上限直上・解除境界直上・解除境界未満の順に状態を渡し、入る・残る・出るが正しいことを確かめる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_hysteresis_prevents_flapping(self) -> None:
        self.assertFalse(apply_hysteresis(False, 99.0, 100.0, 0.1))
        self.assertTrue(apply_hysteresis(False, 100.0, 100.0, 0.1))
        self.assertTrue(apply_hysteresis(True, 95.0, 100.0, 0.1))
        self.assertFalse(apply_hysteresis(True, 89.0, 100.0, 0.1))

    # {
    #   "責務": "test_resolve_and_classify_overhead: 解決と分類の時間が仮の上限内に収まることを確かめる",
    #   "処理": "1000回の解決と分類を測り、p95が5ms未満であることを確かめる。実機での測定ではない",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_resolve_and_classify_overhead(self) -> None:
        cost = OperationCost(
            "probe",
            1 * MIB,
            0,
            cpu_percent=1.0,
            gpu_percent=0.0,
            inference_p95_ms=1.0,
            queue_wait_ms=1.0,
            disk_write_bytes_per_s=1,
        )
        samples: list[float] = []
        for _ in range(1000):
            started = time.perf_counter()
            classify_operation(cost, resolve_budget(Preset.BALANCED, FULL_HOST))
            samples.append(time.perf_counter() - started)
        samples.sort()
        p95 = samples[int(len(samples) * 0.95) - 1]
        self.assertLess(p95, 0.005)


if __name__ == "__main__":
    unittest.main()
