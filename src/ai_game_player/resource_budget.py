"""版付きResourceBudgetと、Auto・Lightweight・Balanced・Performance Presetの解決契約（Issue #544）。

予算は絶対値と割合の両方を持つ。Presetは既定値を選ぶだけで、ハードウェアの可否と
OS強制・安全の硬い上限を無効化できない。既定値はすべて仮の値で、実測ではない。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from ai_game_player.atomic_json import stage_json_write
from ai_game_player.knowledge_scope import validate_identifier

SCHEMA_VERSION = 1
MAX_BUDGET_FILE_BYTES = 64 * 1024
GIB = 1024 * 1024 * 1024
MIB = 1024 * 1024

# 総量が不明なRAMの代わりに使う、安全側の仮の上限（未測定）。
UNKNOWN_TOTAL_RAM_FALLBACK_BYTES = 4 * GIB

# 硬い上限（OS強制・安全）。Presetや上書きでは外せない。値は仮の値で未測定。
HARD_RESERVE_RAM_RATIO_FLOOR = 0.10
HARD_RESERVE_RAM_ABSOLUTE_FLOOR = 2 * GIB
HARD_RESERVE_VRAM_RATIO_FLOOR = 0.10
HARD_RESERVE_VRAM_ABSOLUTE_FLOOR = 512 * MIB
HARD_MAX_CPU_PERCENT = 90.0
HARD_MAX_GPU_PERCENT = 95.0

# 操作の分類しきい値（仮の値・未測定）。
MODERATE_UTILIZATION_RATIO = 0.25
HEAVY_UTILIZATION_RATIO = 0.50

RESOURCE_NAMES = ("ram", "vram", "cpu", "gpu", "inference", "queue", "disk")


# {
#   "責務": "Preset: 利用者が選ぶ資源の既定セットを表す。既定値の選択だけに使う",
#   "フィールド": "AUTO/LIGHTWEIGHT/BALANCED/PERFORMANCE: 各Presetの識別値"
# }
class Preset(str, Enum):
    """利用者が選ぶ資源の既定セット。Presetは既定値の選択だけに使う。"""

    AUTO = "auto"
    LIGHTWEIGHT = "lightweight"
    BALANCED = "balanced"
    PERFORMANCE = "performance"


# {
#   "責務": "OperationClass: 操作の資源区分を表す。BLOCKEDは実行しないことを表す",
#   "フィールド": "LIGHT/MODERATE/HEAVY/BLOCKED: 資源区分の識別値"
# }
class OperationClass(str, Enum):
    """操作の資源区分。BLOCKEDは実行しないことを表す。"""

    LIGHT = "light"
    MODERATE = "moderate"
    HEAVY = "heavy"
    BLOCKED = "blocked"


# {
#   "責務": "ResourceAmount: 資源量を絶対値(bytes)か総量に対する割合で表す",
#   "フィールド": "kind: absolute または ratio, value: absoluteは0以上のbyte数、ratioは0より大きく1以下の割合"
# }
@dataclass(frozen=True, slots=True)
class ResourceAmount:
    kind: str
    value: float

    # {
    #   "責務": "__post_init__: 型と範囲が契約外の資源量を作らせない",
    #   "処理": "kindを固定語彙で検査し、absoluteは整数byte、ratioは有限の割合として検査する",
    #   "引数": "self: 検査対象",
    #   "戻り値": [],
    #   "エラー": "ValueError: 契約外のkindか値"
    # }
    def __post_init__(self) -> None:
        if self.kind == "absolute":
            if type(self.value) is not int or self.value < 0:
                raise ValueError("absolute resource amount must be a non-negative int")
        elif self.kind == "ratio":
            if (
                type(self.value) not in (int, float)
                or not math.isfinite(self.value)
                or not 0 < self.value <= 1
            ):
                raise ValueError("ratio resource amount must be in (0, 1]")
        else:
            raise ValueError("resource amount kind must be absolute or ratio")

    # {
    #   "責務": "resolve_bytes: 資源量を総量を使ってbyte数へ変換する",
    #   "処理": "absoluteはそのまま返し、ratioは総量に掛けて切り捨てる。総量が不明ならNoneを返す",
    #   "引数": "total: 総量のbyte数。不明ならNone",
    #   "戻り値": "int|None: byte数。総量が無いratioはNone"
    # }
    def resolve_bytes(self, total: int | None) -> int | None:
        if self.kind == "absolute":
            return int(self.value)
        if total is None:
            return None
        return int(total * self.value)


# {
#   "責務": "ResourceBudget: 版付きの資源予算を不変の値として保持する",
#   "フィールド": "schema_version: 契約版(1のみ), max_ram/reserve_ram/max_vram/reserve_vram: 絶対値または割合の資源量,     max_cpu_percent/max_gpu_percent: 0より大きく100以下の割合, max_inference_p95_ms/max_queue_wait_ms: 時間の上限ms,     max_disk_write_bytes_per_s: 書込み量の上限, training_priority: 1が最優先の優先度, pressure_hysteresis: 0以上0.5未満"
# }
@dataclass(frozen=True, slots=True)
class ResourceBudget:
    max_ram: ResourceAmount
    reserve_ram: ResourceAmount
    max_vram: ResourceAmount
    reserve_vram: ResourceAmount
    max_cpu_percent: float
    max_gpu_percent: float
    max_inference_p95_ms: float
    max_queue_wait_ms: float
    max_disk_write_bytes_per_s: int
    training_priority: int
    pressure_hysteresis: float
    schema_version: int = SCHEMA_VERSION

    # {
    #   "責務": "__post_init__: 契約外の予算を作らせない",
    #   "処理": "版・各資源量・割合・時間・優先度・ヒステリシスの型と範囲を検査する。硬い上限の丸めは行わない",
    #   "引数": "self: 検査対象",
    #   "戻り値": [],
    #   "エラー": "ValueError: 契約外の値"
    # }
    def __post_init__(self) -> None:
        if (
            type(self.schema_version) is not int
            or self.schema_version != SCHEMA_VERSION
        ):
            raise ValueError("resource budget schema_version is unsupported")
        for name in ("max_ram", "reserve_ram", "max_vram", "reserve_vram"):
            if not isinstance(getattr(self, name), ResourceAmount):
                raise ValueError(f"{name} must be a ResourceAmount")
        _check_range(self.max_cpu_percent, "max_cpu_percent", 0, 100, open_low=True)
        _check_range(self.max_gpu_percent, "max_gpu_percent", 0, 100, open_low=True)
        _check_range(
            self.max_inference_p95_ms, "max_inference_p95_ms", 0, 60000, open_low=True
        )
        _check_range(self.max_queue_wait_ms, "max_queue_wait_ms", 0, 60000)
        _check_int(
            self.max_disk_write_bytes_per_s, "max_disk_write_bytes_per_s", 0, 1 << 40
        )
        _check_int(self.training_priority, "training_priority", 1, 9)
        _check_range(self.pressure_hysteresis, "pressure_hysteresis", 0, 0.5)
        if self.pressure_hysteresis >= 0.5:
            raise ValueError("pressure_hysteresis must be below 0.5")

    # {
    #   "責務": "to_mapping: 保存用の平らな辞書へ変換する",
    #   "処理": "資源量は{kind, value}へ、その他は値のまま写す",
    #   "引数": "self: 予算",
    #   "戻り値": "dict: JSONへ変換できる辞書"
    # }
    def to_mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, ResourceAmount):
                out[item.name] = {"kind": value.kind, "value": value.value}
            else:
                out[item.name] = value
        return out

    # {
    #   "責務": "from_mapping: 保存済みの辞書から予算を作り、未知・欠落の項目を拒否する",
    #   "処理": "項目名の集合を厳密に照合し、資源量を作ってから__post_init__で検証する",
    #   "引数": "data: 保存済みの辞書",
    #   "戻り値": "ResourceBudget: 検証済みの予算",
    #   "エラー": "ValueError: 未知・欠落の項目、型違い、契約外の値"
    # }
    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> ResourceBudget:
        names = {item.name for item in fields(cls)}
        if not isinstance(data, Mapping) or set(data) != names:
            raise ValueError("resource budget keys do not match the schema")
        amount_names = ("max_ram", "reserve_ram", "max_vram", "reserve_vram")
        kwargs: dict[str, Any] = {}
        for name in names:
            value = data[name]
            if name in amount_names:
                if not isinstance(value, Mapping) or set(value) != {"kind", "value"}:
                    raise ValueError(f"{name} must be a resource amount object")
                kwargs[name] = ResourceAmount(value["kind"], value["value"])
            else:
                kwargs[name] = value
        return cls(**kwargs)


# {
#   "責務": "_check_range: 有限の数値が範囲内にあるか検査する",
#   "処理": "boolを除外し、NaNと無限大を拒否し、下限の開閉を見る",
#   "引数": "value: 検査値, name: 項目名, low: 下限, high: 上限, open_low: 下限を含まないか",
#   "戻り値": [],
#   "エラー": "ValueError: 範囲外"
# }
def _check_range(
    value: object, name: str, low: float, high: float, open_low: bool = False
) -> None:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    below = value <= low if open_low else value < low
    if below or value > high:
        raise ValueError(f"{name} is outside the allowed range")


# {
#   "責務": "_check_int: 整数が範囲内にあるか検査する",
#   "処理": "boolを除外して整数型を確かめ、範囲を見る",
#   "引数": "value: 検査値, name: 項目名, low: 下限, high: 上限",
#   "戻り値": [],
#   "エラー": "ValueError: 整数でない、または範囲外"
# }
def _check_int(value: object, name: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an int in the allowed range")


# {
#   "責務": "PRESET_BUDGETS: Presetごとの既定予算を保持する（仮の値・未測定）",
#   "フィールド": "Auto/Lightweight/Balanced/Performance: 各Presetの既定の予算"
# }
PRESET_BUDGETS: dict[Preset, ResourceBudget] = {
    Preset.LIGHTWEIGHT: ResourceBudget(
        max_ram=ResourceAmount("ratio", 0.40),
        reserve_ram=ResourceAmount("ratio", 0.30),
        max_vram=ResourceAmount("ratio", 0.40),
        reserve_vram=ResourceAmount("ratio", 0.25),
        max_cpu_percent=50.0,
        max_gpu_percent=60.0,
        max_inference_p95_ms=500.0,
        max_queue_wait_ms=2000.0,
        max_disk_write_bytes_per_s=4 * MIB,
        training_priority=9,
        pressure_hysteresis=0.10,
    ),
    Preset.AUTO: ResourceBudget(
        max_ram=ResourceAmount("ratio", 0.50),
        reserve_ram=ResourceAmount("ratio", 0.25),
        max_vram=ResourceAmount("ratio", 0.60),
        reserve_vram=ResourceAmount("ratio", 0.20),
        max_cpu_percent=70.0,
        max_gpu_percent=80.0,
        max_inference_p95_ms=1000.0,
        max_queue_wait_ms=5000.0,
        max_disk_write_bytes_per_s=8 * MIB,
        training_priority=5,
        pressure_hysteresis=0.10,
    ),
    Preset.BALANCED: ResourceBudget(
        max_ram=ResourceAmount("ratio", 0.60),
        reserve_ram=ResourceAmount("ratio", 0.20),
        max_vram=ResourceAmount("ratio", 0.75),
        reserve_vram=ResourceAmount("ratio", 0.15),
        max_cpu_percent=80.0,
        max_gpu_percent=90.0,
        max_inference_p95_ms=2000.0,
        max_queue_wait_ms=10000.0,
        max_disk_write_bytes_per_s=16 * MIB,
        training_priority=5,
        pressure_hysteresis=0.05,
    ),
    Preset.PERFORMANCE: ResourceBudget(
        max_ram=ResourceAmount("ratio", 0.70),
        reserve_ram=ResourceAmount("ratio", 0.15),
        max_vram=ResourceAmount("ratio", 0.85),
        reserve_vram=ResourceAmount("ratio", 0.10),
        max_cpu_percent=90.0,
        max_gpu_percent=95.0,
        max_inference_p95_ms=4000.0,
        max_queue_wait_ms=20000.0,
        max_disk_write_bytes_per_s=32 * MIB,
        training_priority=3,
        pressure_hysteresis=0.05,
    ),
}


# {
#   "責務": "HostFacts: hardwareの実測値を持つ。取れない項目はNoneで未知を表す",
#   "フィールド": "total_ram_bytes/available_ram_bytes: RAMのbyte数, total_vram_bytes: VRAMのbyte数(0はVRAMなし),     gpu_present: GPUの有無(不明はNone), cpu_percent/gpu_percent: 現在の使用率"
# }
@dataclass(frozen=True, slots=True)
class HostFacts:
    total_ram_bytes: int | None = None
    available_ram_bytes: int | None = None
    total_vram_bytes: int | None = None
    gpu_present: bool | None = None
    cpu_percent: float | None = None
    gpu_percent: float | None = None

    # {
    #   "責務": "__post_init__: 負の値・非有限値で実測値を偽らない",
    #   "処理": "Noneは未知として通し、与えられた値はbyte数・割合として検査する",
    #   "引数": "self: 実測値",
    #   "戻り値": [],
    #   "エラー": "ValueError: 契約外の値"
    # }
    def __post_init__(self) -> None:
        for name in ("total_ram_bytes", "available_ram_bytes", "total_vram_bytes"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{name} must be None or a non-negative int")
        if self.gpu_present is not None and type(self.gpu_present) is not bool:
            raise ValueError("gpu_present must be None or bool")
        for name in ("cpu_percent", "gpu_percent"):
            value = getattr(self, name)
            if value is not None:
                _check_range(value, name, 0, 100)


# {
#   "責務": "ResolvedBudget: Presetと上書きとハードウェアから解決した最終予算と根拠を保持する",
#   "フィールド": "budget: 解決後の予算, preset: 選んだPreset, host: 使ったhardware実測,     sources: 項目ごとの出所(preset/user), diagnostics: 補正・未知の理由, gpu_training_allowed: GPU学習の可否"
# }
@dataclass(frozen=True, slots=True)
class ResolvedBudget:
    budget: ResourceBudget
    preset: Preset
    host: HostFacts
    gpu_training_allowed: bool
    sources: tuple[tuple[str, str], ...] = ()
    diagnostics: tuple[str, ...] = field(default_factory=tuple)

    # {
    #   "責務": "ram_limit_bytes: RAMの使用上限をbyteで返す",
    #   "処理": "総量が不明なら仮の上限を使い、診断へ残すのは解決時に行う",
    #   "引数": "self: 解決済み予算",
    #   "戻り値": "int: 使用上限のbyte数"
    # }
    def ram_limit_bytes(self) -> int:
        resolved = self.budget.max_ram.resolve_bytes(self.host.total_ram_bytes)
        return resolved if resolved is not None else UNKNOWN_TOTAL_RAM_FALLBACK_BYTES

    # {
    #   "責務": "ram_reserve_bytes: RAMの余力(reserve)をbyteで返す",
    #   "処理": "総量が不明ならOS強制の下限(絶対値)を使う。割合の余力は総量に掛ける",
    #   "引数": "self: 解決済み予算",
    #   "戻り値": "int: 残すべきRAMのbyte数"
    # }
    def ram_reserve_bytes(self) -> int:
        resolved = self.budget.reserve_ram.resolve_bytes(self.host.total_ram_bytes)
        return resolved if resolved is not None else HARD_RESERVE_RAM_ABSOLUTE_FLOOR

    # {
    #   "責務": "vram_limit_bytes: VRAMの使用上限をbyteで返す",
    #   "処理": "GPU学習が不可なら0を返し、総量が不明でも0を返す",
    #   "引数": "self: 解決済み予算",
    #   "戻り値": "int: VRAM使用上限のbyte数"
    # }
    def vram_limit_bytes(self) -> int:
        if not self.gpu_training_allowed:
            return 0
        resolved = self.budget.max_vram.resolve_bytes(self.host.total_vram_bytes)
        return resolved if resolved is not None else 0

    # {
    #   "責務": "limits: 資源名ごとの使用上限を返す",
    #   "処理": "RESOURCE_NAMES順に、各上限を数値で並べる",
    #   "引数": "self: 解決済み予算",
    #   "戻り値": "dict[str, float]: 資源名から上限値"
    # }
    def limits(self) -> dict[str, float]:
        return {
            "ram": float(self.ram_limit_bytes()),
            "vram": float(self.vram_limit_bytes()),
            "cpu": self.budget.max_cpu_percent,
            "gpu": self.budget.max_gpu_percent,
            "inference": self.budget.max_inference_p95_ms,
            "queue": self.budget.max_queue_wait_ms,
            "disk": float(self.budget.max_disk_write_bytes_per_s),
        }


# {
#   "責務": "OperationCost: 操作1件の実測コストを持つ。Noneは未測定（未知）を表す",
#   "フィールド": "name: 操作の識別子, ram_bytes/vram_bytes: 必要量(0は使わない), cpu_percent/gpu_percent: 必要な割合,     inference_p95_ms/queue_wait_ms: 時間, disk_write_bytes_per_s: 書込み量"
# }
@dataclass(frozen=True, slots=True)
class OperationCost:
    name: str
    ram_bytes: int | None
    vram_bytes: int | None
    cpu_percent: float | None = None
    gpu_percent: float | None = None
    inference_p95_ms: float | None = None
    queue_wait_ms: float | None = None
    disk_write_bytes_per_s: int | None = None

    # {
    #   "責務": "__post_init__: 操作名と測定値の型を検査する",
    #   "処理": "名前を識別子として検査し、数値はNone以外を有限・非負として検査する",
    #   "引数": "self: 測定値",
    #   "戻り値": [],
    #   "エラー": "ValueError: 契約外の名前や値"
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.name, "operation name")
        for name in ("ram_bytes", "vram_bytes", "disk_write_bytes_per_s"):
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{name} must be None or a non-negative int")
        for name in ("cpu_percent", "gpu_percent"):
            value = getattr(self, name)
            if value is not None:
                _check_range(value, name, 0, 100)
        for name in ("inference_p95_ms", "queue_wait_ms"):
            value = getattr(self, name)
            if value is not None:
                _check_range(value, name, 0, 60000)


# {
#   "責務": "resolve_budget: Preset・上書き・hardwareから最終予算を決める",
#   "処理": "Presetの既定値を取り、上書きを検証して適用し、硬い上限へ丸めて診断に残す。VRAMが0か不明ならGPU学習を不可にする",
#   "引数": "preset: 選ぶPreset, host: hardware実測, overrides: 上書きの項目名と値（任意）",
#   "戻り値": "ResolvedBudget: 解決結果と根拠",
#   "エラー": "ValueError: 未知の上書き項目、契約外の値"
# }
def resolve_budget(
    preset: Preset,
    host: HostFacts,
    overrides: Mapping[str, Any] | None = None,
) -> ResolvedBudget:
    base = PRESET_BUDGETS[Preset(preset)]
    values = {item.name: getattr(base, item.name) for item in fields(ResourceBudget)}
    sources = {name: "preset" for name in values}
    for name, value in (overrides or {}).items():
        if name not in values or name == "schema_version":
            raise ValueError(f"unknown resource budget override: {name}")
        values[name] = value
        sources[name] = "user"
    candidate = ResourceBudget(**values)
    budget, notes = _apply_hard_limits(candidate)
    diagnostics = list(notes)
    gpu_allowed = host.total_vram_bytes is not None and host.total_vram_bytes > 0
    gpu_allowed = gpu_allowed and host.gpu_present is not False
    if not gpu_allowed:
        reason = "vram_unknown" if host.total_vram_bytes is None else "vram_zero"
        if host.gpu_present is False:
            reason = "gpu_absent"
        diagnostics.append(f"gpu_training_disabled:{reason}")
    if host.total_ram_bytes is None and budget.max_ram.kind == "ratio":
        diagnostics.append("ram_total_unknown:fallback_4GiB")
    return ResolvedBudget(
        budget=budget,
        preset=Preset(preset),
        host=host,
        gpu_training_allowed=gpu_allowed,
        sources=tuple(sorted(sources.items())),
        diagnostics=tuple(diagnostics),
    )


# {
#   "責務": "_apply_hard_limits: OS強制・安全の硬い上限を予算へ適用する",
#   "処理": "資源量の下限と割合の上限を超えた値を上限へ丸め、丸めた項目を診断として返す",
#   "引数": "budget: 上書き後の予算",
#   "戻り値": "tuple[ResourceBudget, tuple[str, ...]]: 丸め後の予算と診断"
# }
def _apply_hard_limits(
    budget: ResourceBudget,
) -> tuple[ResourceBudget, tuple[str, ...]]:
    notes: list[str] = []
    changes: dict[str, Any] = {}
    reserve_ram = budget.reserve_ram
    if reserve_ram.kind == "ratio" and reserve_ram.value < HARD_RESERVE_RAM_RATIO_FLOOR:
        changes["reserve_ram"] = ResourceAmount("ratio", HARD_RESERVE_RAM_RATIO_FLOOR)
        notes.append("hard_floor_applied:reserve_ram")
    elif (
        reserve_ram.kind == "absolute"
        and reserve_ram.value < HARD_RESERVE_RAM_ABSOLUTE_FLOOR
    ):
        changes["reserve_ram"] = ResourceAmount(
            "absolute", HARD_RESERVE_RAM_ABSOLUTE_FLOOR
        )
        notes.append("hard_floor_applied:reserve_ram")
    reserve_vram = budget.reserve_vram
    if (
        reserve_vram.kind == "ratio"
        and reserve_vram.value < HARD_RESERVE_VRAM_RATIO_FLOOR
    ):
        changes["reserve_vram"] = ResourceAmount("ratio", HARD_RESERVE_VRAM_RATIO_FLOOR)
        notes.append("hard_floor_applied:reserve_vram")
    elif (
        reserve_vram.kind == "absolute"
        and reserve_vram.value < HARD_RESERVE_VRAM_ABSOLUTE_FLOOR
    ):
        changes["reserve_vram"] = ResourceAmount(
            "absolute", HARD_RESERVE_VRAM_ABSOLUTE_FLOOR
        )
        notes.append("hard_floor_applied:reserve_vram")
    if budget.max_cpu_percent > HARD_MAX_CPU_PERCENT:
        changes["max_cpu_percent"] = HARD_MAX_CPU_PERCENT
        notes.append("hard_cap_applied:max_cpu_percent")
    if budget.max_gpu_percent > HARD_MAX_GPU_PERCENT:
        changes["max_gpu_percent"] = HARD_MAX_GPU_PERCENT
        notes.append("hard_cap_applied:max_gpu_percent")
    if not changes:
        return budget, ()
    values = {item.name: getattr(budget, item.name) for item in fields(ResourceBudget)}
    values.update(changes)
    return ResourceBudget(**values), tuple(notes)


# {
#   "責務": "classify_operation: 操作の実測コストを予算と比べ、LIGHT・MODERATE・HEAVY・BLOCKEDのどれかに分類する",
#   "処理": "総量不明・GPU学習不可のVRAM使用・未測定のRAM/VRAMをBLOCKEDにする。上限超えはHEAVY。使用率が閾値を超えるとHEAVY/MODERATE。未測定の項目は最低MODERATE",
#   "引数": "cost: 操作の実測, resolved: 解決済み予算",
#   "戻り値": "OperationClass: 分類結果"
# }
def classify_operation(cost: OperationCost, resolved: ResolvedBudget) -> OperationClass:
    if cost.ram_bytes is None or cost.vram_bytes is None:
        return OperationClass.BLOCKED
    if cost.vram_bytes > 0 and not resolved.gpu_training_allowed:
        return OperationClass.BLOCKED
    if (
        cost.ram_bytes > resolved.ram_limit_bytes()
        or cost.vram_bytes > resolved.vram_limit_bytes()
    ):
        return OperationClass.BLOCKED
    available = resolved.host.available_ram_bytes
    if available is not None and cost.ram_bytes > max(
        0, available - resolved.ram_reserve_bytes()
    ):
        return OperationClass.BLOCKED
    heavy = False
    moderate = False
    for used, limit in (
        (float(cost.ram_bytes), float(resolved.ram_limit_bytes())),
        (float(cost.vram_bytes), float(resolved.vram_limit_bytes())),
    ):
        if limit > 0 and used / limit > HEAVY_UTILIZATION_RATIO:
            heavy = True
        elif limit > 0 and used / limit > MODERATE_UTILIZATION_RATIO:
            moderate = True
    checks = (
        (cost.cpu_percent, resolved.budget.max_cpu_percent),
        (cost.gpu_percent, resolved.budget.max_gpu_percent),
        (cost.inference_p95_ms, resolved.budget.max_inference_p95_ms),
        (cost.queue_wait_ms, resolved.budget.max_queue_wait_ms),
        (
            None
            if cost.disk_write_bytes_per_s is None
            else float(cost.disk_write_bytes_per_s),
            float(resolved.budget.max_disk_write_bytes_per_s),
        ),
    )
    for used, limit in checks:
        if used is None:
            moderate = True
        elif used > limit:
            heavy = True
    if heavy:
        return OperationClass.HEAVY
    if moderate:
        return OperationClass.MODERATE
    return OperationClass.LIGHT


# {
#   "責務": "dominant_bottleneck: 使用量が上限に最も近い資源を返す",
#   "処理": "資源名ごとに使用量÷上限を求め、1以上の中で最大のものを返す。上限0で使用中なら無限大として扱う",
#   "引数": "usage: 資源名から現在の使用量, resolved: 解決済み予算",
#   "戻り値": "str|None: 支配的な資源名。どれも上限未満ならNone",
#   "エラー": "ValueError: 未知の資源名"
# }
def dominant_bottleneck(
    usage: Mapping[str, float], resolved: ResolvedBudget
) -> str | None:
    limits = resolved.limits()
    worst_name: str | None = None
    worst_ratio = 1.0
    for name, value in usage.items():
        if name not in limits:
            raise ValueError(f"unknown resource name: {name}")
        limit = limits[name]
        ratio = (
            math.inf
            if limit <= 0 and value > 0
            else (0.0 if limit <= 0 else value / limit)
        )
        if ratio >= worst_ratio:
            worst_name = name
            worst_ratio = ratio
    return worst_name


# {
#   "責務": "apply_hysteresis: 圧迫状態を境界付近で振動させずに切り替える",
#   "処理": "未圧迫から入るのは値が上限以上のとき、圧迫から出るのは上限×(1-ヒステリシス)未満のときだけ",
#   "引数": "was_active: 直前の圧迫状態, value: 現在値, limit: 上限, hysteresis: 0以上0.5未満の割合",
#   "戻り値": "bool: 新しい圧迫状態"
# }
def apply_hysteresis(
    was_active: bool, value: float, limit: float, hysteresis: float
) -> bool:
    if was_active:
        return value >= limit * (1 - hysteresis)
    return value >= limit


# {
#   "責務": "LoadResult: 予算の読込結果と、既定値へ戻った理由を持つ",
#   "フィールド": "budget: 読込またはPreset既定の予算, source: file または default, reason: 固定語彙の理由"
# }
@dataclass(frozen=True, slots=True)
class LoadResult:
    budget: ResourceBudget
    source: str
    reason: str


# {
#   "責務": "save_budget: 予算を版付きJSONとして原子的に保存する",
#   "処理": "保存先と同じディレクトリの一時ファイルへ書き、公開する",
#   "引数": "path: 保存先, budget: 検証済みの予算",
#   "戻り値": [],
#   "エラー": "OSError: 保存できない, ValueError: 予算が契約外"
# }
def save_budget(path: Path, budget: ResourceBudget) -> None:
    if not isinstance(budget, ResourceBudget):
        raise ValueError("save_budget requires a ResourceBudget")
    staged = stage_json_write(
        path, {"schema_version": SCHEMA_VERSION, "budget": budget.to_mapping()}
    )
    try:
        staged.publish()
    except OSError:
        staged.discard()
        raise


# {
#   "責務": "load_budget: 保存済み予算を読み、検証できない場合は既定値へ戻す",
#   "処理": "無い・大きすぎる・壊れた・版違いのファイルは既定値(Auto)を返す。ファイルは書き換えない",
#   "引数": "path: 読込元",
#   "戻り値": "LoadResult: 予算・出所・理由"
# }
def load_budget(path: Path) -> LoadResult:
    default = PRESET_BUDGETS[Preset.AUTO]
    if not path.exists():
        return LoadResult(default, "default", "missing")
    try:
        if path.stat().st_size > MAX_BUDGET_FILE_BYTES:
            return LoadResult(default, "default", "invalid")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            return LoadResult(default, "default", "invalid")
        budget = ResourceBudget.from_mapping(data["budget"])
    except (OSError, ValueError, KeyError, TypeError):
        return LoadResult(default, "default", "invalid")
    return LoadResult(budget, "file", "loaded")
