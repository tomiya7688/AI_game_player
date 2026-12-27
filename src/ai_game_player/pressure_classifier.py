"""資源の圧迫を反映した負荷分類（LIGHT・MODERATE・HEAVY・BLOCKED）とadmission（Issue #545）。

#544の予算と操作の実測コストを基底にし、観測中の資源の圧迫（RAM・VRAM・CPU・GPU・I/O・推論p95・キュー待ち）で格上げする。
判定は純粋関数で行い、時刻は呼出し側が注入する。圧迫の入りと出にはヒステリシスを、admissionの緩和にはcooldownを使う。
既定値（cooldown・鮮度・場面係数）はすべて仮の値で、実測ではない。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Mapping

from ai_game_player.knowledge_scope import validate_identifier
from ai_game_player.resource_budget import (
    HostFacts,
    OperationClass,
    OperationCost,
    ResolvedBudget,
    apply_hysteresis,
    classify_operation,
)

MAX_TRACKED_OPERATIONS = 256
MAX_TIMING_SECONDS = 3600.0
MAX_INFERENCE_MS = 60000.0
MAX_CPU_PERCENT = 100.0
MAX_BYTES = 1 << 50
MAX_DISK_BYTES_PER_S = 1 << 40

# 場面ごとの推論p95の許容倍率（仮の値・未測定）。未知の場面は厳しい側（realtime）として扱う。
SCENE_INFERENCE_FACTORS: dict[str, float] = {
    "realtime": 0.5,
    "default": 1.0,
    "turn_based": 4.0,
}
UNKNOWN_SCENE_FACTOR_KEY = "realtime"


# {
#   "責務": "WorkKind: 操作の種別を表す。格上げの判定に使い、操作名では判定しない",
#   "フィールド": "GENERIC/GPU_JOB/JOURNAL_IO/OPTIONAL_LEARNING: 種別の識別値"
# }
class WorkKind(str, Enum):
    """操作の種別。GPU学習・Journal I/O・Optional学習は圧迫時に後回しにする対象。"""

    GENERIC = "generic"
    GPU_JOB = "gpu_job"
    JOURNAL_IO = "journal_io"
    OPTIONAL_LEARNING = "optional_learning"


# {
#   "責務": "ReasonCode: 分類・admission の理由を固定語彙で表す",
#   "フィールド": "圧迫・未知・欠測・予算超過・保留の理由コード"
# }
class ReasonCode(str, Enum):
    """分類と決定の理由。ログと試験で完全一致の比較に使う。"""

    RAM_PRESSURE = "ram_pressure"
    RAM_UNKNOWN = "ram_unknown"
    VRAM_PRESSURE = "vram_pressure"
    VRAM_UNKNOWN = "vram_unknown"
    CPU_PRESSURE = "cpu_pressure"
    CPU_UNKNOWN = "cpu_unknown"
    GPU_PRESSURE = "gpu_pressure"
    GPU_UNKNOWN = "gpu_unknown"
    IO_PRESSURE = "io_pressure"
    IO_UNKNOWN = "io_unknown"
    INFERENCE_LATENCY = "inference_latency"
    INFERENCE_UNKNOWN = "inference_unknown"
    QUEUE_WAIT = "queue_wait"
    QUEUE_UNKNOWN = "queue_unknown"
    UNMEASURED_COST = "unmeasured_cost"
    COST_UNMEASURED = "cost_unmeasured"
    COST_OVER_BUDGET = "cost_over_budget"
    GPU_TRAINING_DISABLED = "gpu_training_disabled"
    OVER_HARD_LIMIT = "over_hard_limit"
    OVER_AVAILABLE_RAM = "over_available_ram"
    SAMPLE_INVALID = "sample_invalid"
    SAMPLE_STALE = "sample_stale"
    SAMPLE_UNDATED = "sample_undated"
    HELD_BY_COOLDOWN = "held_by_cooldown"


# {
#   "責務": "SampleStatus: 観測値の鮮度の状態を表す",
#   "フィールド": "OK/STALE/UNDATED: 有効・古すぎる・時刻が無いか未来"
# }
class SampleStatus(str, Enum):
    """観測値の鮮度。STALEとUNDATEDでは全項目を未知として扱う。"""

    OK = "ok"
    STALE = "stale"
    UNDATED = "undated"


# {
#   "責務": "AdmissionDecision: 操作を実行してよいかの決定を表す",
#   "フィールド": "ADMIT/DEFER/REJECT: 実行・後回し・拒否"
# }
class AdmissionDecision(str, Enum):
    """admissionの決定。LIGHT・MODERATEはADMIT、HEAVYはDEFER、BLOCKEDはREJECT。"""

    ADMIT = "admit"
    DEFER = "defer"
    REJECT = "reject"


# {
#   "責務": "PressureTiming: admissionの緩和の間隔と観測の鮮度上限を持つ（仮の値・未測定）",
#   "フィールド": "cooldown_s: 緩和の最短間隔（秒）, max_sample_age_s: 観測の鮮度上限（秒）"
# }
@dataclass(frozen=True, slots=True)
class PressureTiming:
    cooldown_s: float = 10.0
    max_sample_age_s: float = 5.0

    # {
    #   "責務": "__post_init__: 時間設定が有限で正の範囲にあるか検査する",
    #   "処理": "cooldownは0以上、鮮度上限は0より大きい有限値として検査する",
    #   "引数": "self: 時間設定",
    #   "戻り値": [],
    #   "エラー": "ValueError: 範囲外または非有限"
    # }
    def __post_init__(self) -> None:
        if not _is_finite_number(self.cooldown_s) or not (
            0 <= self.cooldown_s <= MAX_TIMING_SECONDS
        ):
            raise ValueError("cooldown_s must be a finite number in [0, 3600]")
        if not _is_finite_number(self.max_sample_age_s) or not (
            0 < self.max_sample_age_s <= MAX_TIMING_SECONDS
        ):
            raise ValueError("max_sample_age_s must be a finite number in (0, 3600]")


# {
#   "責務": "WorkItem: 分類対象の操作1件（実測コスト・種別・場面）を持つ",
#   "フィールド": "cost: #544の実測コスト, kind: 操作の種別, scene: 場面の識別子（未知は厳しい側）"
# }
@dataclass(frozen=True, slots=True)
class WorkItem:
    cost: OperationCost
    kind: WorkKind = WorkKind.GENERIC
    scene: str = "default"

    # {
    #   "責務": "__post_init__: 種別と場面の識別子を検査する",
    #   "処理": "kindをWorkKindへ変換して検証し、sceneを不透明な識別子として検査する",
    #   "引数": "self: 操作",
    #   "戻り値": [],
    #   "エラー": "ValueError: 契約外の種別・場面"
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.cost, OperationCost):
            raise ValueError("cost must be an OperationCost")
        WorkKind(self.kind)
        validate_identifier(self.scene, "scene")


# {
#   "責務": "ResourceSample: 検査済みの観測値を持つ。Noneは未知を表す",
#   "フィールド": "available_ram_bytes/available_vram_bytes: 空き量(bytes), cpu_percent/gpu_percent: 使用率,     disk_write_bytes_per_s: 書込み量, inference_p95_ms/queue_wait_ms: 時間ms,     status: 鮮度の状態, invalid_fields: 異常として未知にした項目名"
# }
@dataclass(frozen=True, slots=True)
class ResourceSample:
    available_ram_bytes: int | None = None
    available_vram_bytes: int | None = None
    cpu_percent: float | None = None
    gpu_percent: float | None = None
    disk_write_bytes_per_s: int | None = None
    inference_p95_ms: float | None = None
    queue_wait_ms: float | None = None
    status: SampleStatus = SampleStatus.OK
    invalid_fields: tuple[str, ...] = field(default_factory=tuple)


# {
#   "責務": "Reading: 資源1つの圧迫の評価結果を持つ",
#   "フィールド": "resource: 資源名, observed: 観測値（未知はNone）, threshold: 圧迫の境界（不明はNone）,     unknown: 未知のため安全側で圧迫扱いか, active: 圧迫中か"
# }
@dataclass(frozen=True, slots=True)
class Reading:
    resource: str
    observed: float | None
    threshold: float | None
    unknown: bool
    active: bool


# {
#   "責務": "PressureSnapshot: 観測時点の全資源の圧迫の評価を持つ",
#   "フィールド": "readings: 資源ごとの評価（RESOURCE_ORDER順）"
# }
@dataclass(frozen=True, slots=True)
class PressureSnapshot:
    readings: tuple[Reading, ...]

    # {
    #   "責務": "active_names: 圧迫中の資源名の集合を返す（次回のヒステリシスの状態）",
    #   "処理": "activeがTrueの資源名を集める。推論p95は場面係数で別に扱うため含めない",
    #   "引数": "self: 評価結果",
    #   "戻り値": "frozenset[str]: 圧迫中の資源名"
    # }
    def active_names(self) -> frozenset[str]:
        return frozenset(r.resource for r in self.readings if r.active)

    # {
    #   "責務": "reading: 資源名の評価を返す",
    #   "処理": "資源名が一致する評価を返す。無ければ未知として扱う",
    #   "引数": "self: 評価結果, resource: 資源名",
    #   "戻り値": "Reading: 評価（無い場合は未知の評価）"
    # }
    def reading(self, resource: str) -> Reading:
        for item in self.readings:
            if item.resource == resource:
                return item
        return Reading(resource, None, None, True, True)


# {
#   "責務": "Reason: 分類・決定の理由を1件の型付きの値として持つ",
#   "フィールド": "code: 理由コード, resource: 関係する資源名（無ければNone）, observed: 観測値（未知はNone）,     threshold: しきい値（不明はNone）"
# }
@dataclass(frozen=True, slots=True)
class Reason:
    code: ReasonCode
    resource: str | None = None
    observed: float | None = None
    threshold: float | None = None

    # {
    #   "責務": "to_mapping: 理由を比較できる辞書へ変換する",
    #   "処理": "Enumは値へ、数値はそのまま写す",
    #   "引数": "self: 理由",
    #   "戻り値": "dict: JSONへ変換できる辞書"
    # }
    def to_mapping(self) -> dict[str, Any]:
        return {
            "code": self.code.value,
            "resource": self.resource,
            "observed": self.observed,
            "threshold": self.threshold,
        }


# {
#   "責務": "WorkClassification: 操作1件の分類結果を持つ",
#   "フィールド": "operation_class: LIGHT/MODERATE/HEAVY/BLOCKED, reasons: 理由の列（タプル）, inference_hot: 場面の推論p95が圧迫中か（未評価はNone、次回判定のヒステリシスに使う）"
# }
@dataclass(frozen=True, slots=True)
class WorkClassification:
    operation_class: OperationClass
    reasons: tuple[Reason, ...]
    inference_hot: bool | None = None


# {
#   "責務": "AdmissionEvent: 1回のadmission判定の記録を持つ（再現と比較に使う）",
#   "フィールド": "operation: 操作名, desired: 分類から求めた決定, decision: 適用された決定,     changed: 決定が変わったか, reasons: 理由の列, at: 判定時刻（秒）"
# }
@dataclass(frozen=True, slots=True)
class AdmissionEvent:
    operation: str
    operation_class: OperationClass
    desired: AdmissionDecision
    decision: AdmissionDecision
    changed: bool
    reasons: tuple[Reason, ...]
    at: float

    # {
    #   "責務": "to_mapping: イベントを完全一致で比較できる辞書へ変換する",
    #   "処理": "Enumは値へ、理由は辞書の列へ変換する",
    #   "引数": "self: イベント",
    #   "戻り値": "dict: JSONへ変換できる辞書"
    # }
    def to_mapping(self) -> dict[str, Any]:
        return {
            "operation": self.operation,
            "operation_class": self.operation_class.value,
            "desired": self.desired.value,
            "decision": self.decision.value,
            "changed": self.changed,
            "reasons": [reason.to_mapping() for reason in self.reasons],
            "at": self.at,
        }


# {
#   "責務": "AdmissionRecord: 操作ごとの直近の決定と、その決定になった時刻を持つ",
#   "フィールド": "decision: 直近の決定, since: その決定になった時刻（秒）"
# }
@dataclass(frozen=True, slots=True)
class AdmissionRecord:
    decision: AdmissionDecision
    since: float


DECISION_BY_CLASS: dict[OperationClass, AdmissionDecision] = {
    OperationClass.LIGHT: AdmissionDecision.ADMIT,
    OperationClass.MODERATE: AdmissionDecision.ADMIT,
    OperationClass.HEAVY: AdmissionDecision.DEFER,
    OperationClass.BLOCKED: AdmissionDecision.REJECT,
}
DECISION_RANK: dict[AdmissionDecision, int] = {
    AdmissionDecision.ADMIT: 0,
    AdmissionDecision.DEFER: 1,
    AdmissionDecision.REJECT: 2,
}
RESOURCE_ORDER = ("ram", "vram", "cpu", "gpu", "io", "inference", "queue")
PRESSURE_REASONS: dict[str, tuple[ReasonCode, ReasonCode]] = {
    "ram": (ReasonCode.RAM_PRESSURE, ReasonCode.RAM_UNKNOWN),
    "vram": (ReasonCode.VRAM_PRESSURE, ReasonCode.VRAM_UNKNOWN),
    "cpu": (ReasonCode.CPU_PRESSURE, ReasonCode.CPU_UNKNOWN),
    "gpu": (ReasonCode.GPU_PRESSURE, ReasonCode.GPU_UNKNOWN),
    "io": (ReasonCode.IO_PRESSURE, ReasonCode.IO_UNKNOWN),
    "inference": (ReasonCode.INFERENCE_LATENCY, ReasonCode.INFERENCE_UNKNOWN),
    "queue": (ReasonCode.QUEUE_WAIT, ReasonCode.QUEUE_UNKNOWN),
}


# {
#   "責務": "_is_finite_number: 有限の実数（boolを除く）か判定する",
#   "処理": "型がintかfloatで、NaN・無限大でないかを見る",
#   "引数": "value: 検査値",
#   "戻り値": "bool: 有限の実数ならTrue"
# }
def _is_finite_number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


# {
#   "責務": "_unknown_sample: 全項目が未知の観測値を作る",
#   "処理": "状態だけを指定し、他の項目はすべてNoneにする",
#   "引数": "status: 鮮度の状態",
#   "戻り値": "ResourceSample: 全項目未知の観測値"
# }
def _unknown_sample(status: SampleStatus) -> ResourceSample:
    return ResourceSample(status=status)


# {
#   "責務": "sanitize_sample: 生の観測値を検査し、欠測・異常・古い値を未知にする",
#   "処理": "sampled_atが無い・未来なら全項目未知、古すぎれば全項目未知。個別の項目は型と範囲を検査し、違反は未知にして項目名を残す。空き量が総量を超える値も未知にする",
#   "引数": "raw: 生の観測値の辞書（欠けていてもよい）, now: 判定時刻（秒）, host: ホストの実測, timing: 鮮度の上限",
#   "戻り値": "ResourceSample: 検査済みの観測値"
# }
def sanitize_sample(
    raw: object,
    now: float,
    host: HostFacts,
    timing: PressureTiming,
) -> ResourceSample:
    if not isinstance(raw, Mapping):
        return _unknown_sample(SampleStatus.UNDATED)
    sampled_at = raw.get("sampled_at")
    if not _is_finite_number(sampled_at):
        return _unknown_sample(SampleStatus.UNDATED)
    age = now - float(sampled_at)
    if age < 0:
        return _unknown_sample(SampleStatus.UNDATED)
    if age > timing.max_sample_age_s:
        return _unknown_sample(SampleStatus.STALE)

    invalid: list[str] = []
    values: dict[str, Any] = {}
    int_rules = {
        "available_ram_bytes": MAX_BYTES,
        "available_vram_bytes": MAX_BYTES,
        "disk_write_bytes_per_s": MAX_DISK_BYTES_PER_S,
    }
    float_rules = {
        "cpu_percent": MAX_CPU_PERCENT,
        "gpu_percent": MAX_CPU_PERCENT,
        "inference_p95_ms": MAX_INFERENCE_MS,
        "queue_wait_ms": MAX_INFERENCE_MS,
    }
    for name, high in int_rules.items():
        value = raw.get(name)
        if value is None:
            values[name] = None
        elif type(value) is int and 0 <= value <= high:
            values[name] = value
        else:
            values[name] = None
            invalid.append(name)
    for name, high in float_rules.items():
        value = raw.get(name)
        if value is None:
            values[name] = None
        elif _is_finite_number(value) and 0 <= value <= high:
            values[name] = float(value)
        else:
            values[name] = None
            invalid.append(name)

    if (
        values["available_ram_bytes"] is not None
        and host.total_ram_bytes is not None
        and values["available_ram_bytes"] > host.total_ram_bytes
    ):
        values["available_ram_bytes"] = None
        invalid.append("available_ram_bytes")
    if (
        values["available_vram_bytes"] is not None
        and host.total_vram_bytes is not None
        and values["available_vram_bytes"] > host.total_vram_bytes
    ):
        values["available_vram_bytes"] = None
        invalid.append("available_vram_bytes")

    return ResourceSample(
        available_ram_bytes=values["available_ram_bytes"],
        available_vram_bytes=values["available_vram_bytes"],
        cpu_percent=values["cpu_percent"],
        gpu_percent=values["gpu_percent"],
        disk_write_bytes_per_s=values["disk_write_bytes_per_s"],
        inference_p95_ms=values["inference_p95_ms"],
        queue_wait_ms=values["queue_wait_ms"],
        status=SampleStatus.OK,
        invalid_fields=tuple(invalid),
    )


# {
#   "責務": "_vram_reserve_bytes: VRAMの余力をbyteで返す",
#   "処理": "総量が不明・0なら0を返す。割合の余力は総量に掛ける",
#   "引数": "resolved: 解決済み予算",
#   "戻り値": "int: 残すべきVRAMのbyte数"
# }
def _vram_reserve_bytes(resolved: ResolvedBudget) -> int:
    total = resolved.host.total_vram_bytes
    if total is None or total <= 0:
        return 0
    return int(resolved.budget.reserve_vram.resolve_bytes(total) or 0)


# {
#   "責務": "evaluate_pressure: 資源ごとの圧迫を、前回の圧迫状態とヒステリシスで判定する",
#   "処理": "RAM・VRAMは使用量と（総量−余力）を比べ、CPU・GPU・I/O・キュー待ちは観測値と上限を比べる。未知は圧迫扱いにする。GPUが無いホストのGPU・VRAMは対象外。推論p95は場面係数を含めて後で判定するため、ここでは未知のみ報告する",
#   "引数": "prev_active: 前回圧迫中の資源名, sample: 検査済みの観測値, resolved: 解決済み予算",
#   "戻り値": "PressureSnapshot: 資源ごとの評価"
# }
def evaluate_pressure(
    prev_active: frozenset[str],
    sample: ResourceSample,
    resolved: ResolvedBudget,
) -> PressureSnapshot:
    hysteresis = resolved.budget.pressure_hysteresis
    host = resolved.host
    readings: list[Reading] = []

    ram_total = host.total_ram_bytes
    if ram_total is None or sample.available_ram_bytes is None:
        readings.append(Reading("ram", None, None, True, True))
    else:
        used = float(ram_total - sample.available_ram_bytes)
        threshold = float(ram_total - resolved.ram_reserve_bytes())
        active = apply_hysteresis("ram" in prev_active, used, threshold, hysteresis)
        readings.append(Reading("ram", used, threshold, False, active))

    vram_total = host.total_vram_bytes
    if host.gpu_present is False or vram_total == 0:
        readings.append(Reading("vram", None, None, False, False))
    elif vram_total is None or sample.available_vram_bytes is None:
        readings.append(Reading("vram", None, None, True, True))
    else:
        used = float(vram_total - sample.available_vram_bytes)
        threshold = float(vram_total - _vram_reserve_bytes(resolved))
        active = apply_hysteresis("vram" in prev_active, used, threshold, hysteresis)
        readings.append(Reading("vram", used, threshold, False, active))

    readings.append(
        _percent_reading(
            "cpu",
            sample.cpu_percent,
            resolved.budget.max_cpu_percent,
            prev_active,
            hysteresis,
        )
    )
    if host.gpu_present is False:
        readings.append(Reading("gpu", None, None, False, False))
    else:
        readings.append(
            _percent_reading(
                "gpu",
                sample.gpu_percent,
                resolved.budget.max_gpu_percent,
                prev_active,
                hysteresis,
            )
        )

    disk_limit = float(resolved.budget.max_disk_write_bytes_per_s)
    if sample.disk_write_bytes_per_s is None:
        readings.append(Reading("io", None, disk_limit, True, True))
    else:
        observed = float(sample.disk_write_bytes_per_s)
        active = apply_hysteresis("io" in prev_active, observed, disk_limit, hysteresis)
        readings.append(Reading("io", observed, disk_limit, False, active))

    readings.append(
        _limit_reading(
            "inference",
            sample.inference_p95_ms,
            resolved.budget.max_inference_p95_ms,
        )
    )
    readings.append(
        _percent_reading(
            "queue",
            sample.queue_wait_ms,
            resolved.budget.max_queue_wait_ms,
            prev_active,
            hysteresis,
        )
    )
    return PressureSnapshot(readings=tuple(readings))


# {
#   "責務": "_percent_reading: 大きいほど悪い観測値1つの圧迫を、ヒステリシスつきで判定する",
#   "処理": "観測値が無ければ未知として圧迫扱い。あればヒステリシスつきで上限と比べる（使用率・キュー待ち・書込み量に共通）",
#   "引数": "name: 資源名, observed: 観測値（未知はNone）, limit: 上限, prev_active: 前回の圧迫集合, hysteresis: ヒステリシス",
#   "戻り値": "Reading: 評価"
# }
def _percent_reading(
    name: str,
    observed: float | None,
    limit: float,
    prev_active: frozenset[str],
    hysteresis: float,
) -> Reading:
    if observed is None:
        return Reading(name, None, limit, True, True)
    active = apply_hysteresis(name in prev_active, observed, limit, hysteresis)
    return Reading(name, observed, limit, False, active)


# {
#   "責務": "_limit_reading: 時間の資源の観測値を上限と並べて報告する（圧迫の判定は呼出し側で行う）",
#   "処理": "観測値が無ければ未知として報告し、あれば観測値と上限を返す。active は未判定のためFalse",
#   "引数": "name: 資源名, observed: 観測値（未知はNone）, limit: 上限",
#   "戻り値": "Reading: 評価"
# }
def _limit_reading(name: str, observed: float | None, limit: float) -> Reading:
    if observed is None:
        return Reading(name, None, limit, True, False)
    return Reading(name, observed, limit, False, False)


# {
#   "責務": "scene_factor: 場面の推論p95の許容倍率を返す",
#   "処理": "既知の場面は係数を返し、未知の場面は厳しい側（realtime）の係数を返す",
#   "引数": "scene: 場面の識別子",
#   "戻り値": "float: 許容倍率"
# }
def scene_factor(scene: str) -> float:
    return SCENE_INFERENCE_FACTORS.get(
        scene, SCENE_INFERENCE_FACTORS[UNKNOWN_SCENE_FACTOR_KEY]
    )


# {
#   "責務": "_blocked_reasons: 操作を実行できない理由を集める（空なら実行不可ではない）",
#   "処理": "未測定のコストは即BLOCKEDにする。GPU学習不可・硬い上限超過・RAMの空き量超過を見る。VRAMの空き不足は圧迫（DEFER）として扱い、ここでは拒否しない",
#   "引数": "cost: 操作の実測, resolved: 空き量を反映した予算",
#   "戻り値": "list[Reason]: 理由の列（空なら実行不可の条件は無い）"
# }
def _blocked_reasons(cost: OperationCost, resolved: ResolvedBudget) -> list[Reason]:
    if cost.ram_bytes is None or cost.vram_bytes is None:
        return [Reason(ReasonCode.UNMEASURED_COST)]
    reasons: list[Reason] = []
    vram = cost.vram_bytes
    if vram > 0 and not resolved.gpu_training_allowed:
        reasons.append(Reason(ReasonCode.GPU_TRAINING_DISABLED, "vram"))
    if (
        cost.ram_bytes > resolved.ram_limit_bytes()
        or vram > resolved.vram_limit_bytes()
    ):
        reasons.append(Reason(ReasonCode.OVER_HARD_LIMIT))
    available_ram = resolved.host.available_ram_bytes
    if available_ram is not None and cost.ram_bytes > max(
        0, available_ram - resolved.ram_reserve_bytes()
    ):
        reasons.append(
            Reason(ReasonCode.OVER_AVAILABLE_RAM, "ram", float(cost.ram_bytes))
        )
    return reasons


# {
#   "責務": "_escalation_target: 資源の圧迫が、この操作の分類をどこまで格上げするかを返す",
#   "処理": "資源ごとに、操作がその資源を使う（種別・コストで判定）場合だけ格上げ先を返す。使わない場合はNone",
#   "引数": "resource: 資源名, item: 操作, cost: 操作の実測",
#   "戻り値": "OperationClass|None: 格上げ先。対象外はNone"
# }
def _escalation_target(
    resource: str, item: WorkItem, cost: OperationCost
) -> OperationClass | None:
    kind = item.kind
    if resource == "ram":
        return OperationClass.HEAVY if (cost.ram_bytes or 0) > 0 else None
    if resource == "vram":
        if kind is WorkKind.GPU_JOB or (cost.vram_bytes or 0) > 0:
            return OperationClass.HEAVY
        return None
    if resource == "cpu":
        return OperationClass.MODERATE
    if resource == "gpu":
        if kind is WorkKind.GPU_JOB or (cost.gpu_percent or 0) > 0:
            return OperationClass.HEAVY
        return None
    if resource == "io":
        if kind is WorkKind.JOURNAL_IO or (cost.disk_write_bytes_per_s or 0) > 0:
            return OperationClass.HEAVY
        return None
    if resource == "queue":
        return OperationClass.HEAVY if kind is WorkKind.OPTIONAL_LEARNING else None
    return None


# {
#   "責務": "_cost_reason: 基底の分類がLIGHT以外になった理由を返す",
#   "処理": "未測定の項目があればCOST_UNMEASURED、それ以外の超過はCOST_OVER_BUDGET",
#   "引数": "cost: 操作の実測, level: 基底の分類",
#   "戻り値": "Reason: 理由"
# }
def _cost_reason(cost: OperationCost, level: OperationClass) -> Reason:
    unmeasured = any(
        value is None
        for value in (
            cost.cpu_percent,
            cost.gpu_percent,
            cost.inference_p95_ms,
            cost.queue_wait_ms,
            cost.disk_write_bytes_per_s,
        )
    )
    if level is OperationClass.MODERATE and unmeasured:
        return Reason(ReasonCode.COST_UNMEASURED)
    return Reason(ReasonCode.COST_OVER_BUDGET)


# {
#   "責務": "classify_work: 操作の分類を、#544の基底分類と資源の圧迫で決める",
#   "処理": "BLOCKEDの条件があればBLOCKED。無ければ#544のclassify_operationで基底を求め、圧迫中の資源をその操作が使う場合だけ格上げする。推論p95は場面係数で閾値を決め、場面ごとの前回の圧迫状態（prev_inference）でヒステリシスを適用して判定する。格下げはしない",
#   "引数": "item: 操作, resolved: 解決済み予算, snapshot: 圧迫の評価, sample: 検査済み観測値, prev_inference: 前回推論p95が圧迫中だった場面の集合",
#   "戻り値": "WorkClassification: 分類と理由（推論を評価したら inference_hot に今回の圧迫状態を入れる）"
# }
def classify_work(
    item: WorkItem,
    resolved: ResolvedBudget,
    snapshot: PressureSnapshot,
    sample: ResourceSample,
    prev_inference: frozenset[str] = frozenset(),
) -> WorkClassification:
    cost = item.cost
    effective = replace(
        resolved,
        host=replace(resolved.host, available_ram_bytes=sample.available_ram_bytes),
    )
    blocked = _blocked_reasons(cost, effective)
    if blocked:
        return WorkClassification(OperationClass.BLOCKED, tuple(blocked))

    level = classify_operation(cost, effective)
    if level is OperationClass.BLOCKED:
        return WorkClassification(
            OperationClass.BLOCKED, (Reason(ReasonCode.OVER_HARD_LIMIT),)
        )
    reasons: list[Reason] = []
    if level is not OperationClass.LIGHT:
        reasons.append(_cost_reason(cost, level))

    for name in RESOURCE_ORDER:
        if name == "inference":
            continue
        reading = snapshot.reading(name)
        if not reading.active:
            continue
        target = _escalation_target(name, item, cost)
        if target is None:
            continue
        level = _raise(level, target)
        pressure_code, unknown_code = PRESSURE_REASONS[name]
        code = unknown_code if reading.unknown else pressure_code
        reasons.append(Reason(code, name, reading.observed, reading.threshold))

    inference_hot: bool | None = None
    if item.kind is WorkKind.OPTIONAL_LEARNING:
        limit = resolved.budget.max_inference_p95_ms
        if sample.inference_p95_ms is None:
            inference_hot = True
            level = _raise(level, OperationClass.HEAVY)
            reasons.append(
                Reason(ReasonCode.INFERENCE_UNKNOWN, "inference", None, limit)
            )
        else:
            # 場面係数込みの閾値を、同じ場面の前回の圧迫状態でヒステリシス判定する（出の閾値は閾値×(1−h)）
            threshold = limit * scene_factor(item.scene)
            inference_hot = apply_hysteresis(
                item.scene in prev_inference,
                sample.inference_p95_ms,
                threshold,
                resolved.budget.pressure_hysteresis,
            )
            if inference_hot:
                level = _raise(level, OperationClass.HEAVY)
                reasons.append(
                    Reason(
                        ReasonCode.INFERENCE_LATENCY,
                        "inference",
                        sample.inference_p95_ms,
                        threshold,
                    )
                )
    return WorkClassification(level, tuple(reasons), inference_hot)


# {
#   "責務": "_raise: 2つの分類のうち、より重い方を返す",
#   "処理": "LIGHT<MODERATE<HEAVY<BLOCKEDの順で大きい方を返す",
#   "引数": "current: 現在の分類, target: 格上げ先",
#   "戻り値": "OperationClass: 重い方"
# }
def _raise(current: OperationClass, target: OperationClass) -> OperationClass:
    order = (
        OperationClass.LIGHT,
        OperationClass.MODERATE,
        OperationClass.HEAVY,
        OperationClass.BLOCKED,
    )
    return current if order.index(current) >= order.index(target) else target


# {
#   "責務": "apply_admission: 直前の決定と要求された決定から、適用する決定を決める（純粋関数）",
#   "処理": "厳格化（ADMIT→DEFER→REJECT）は即時に適用する。緩和は直前の決定から cooldown 秒以上経った時だけ適用し、それ以外は直前の決定を保つ。時刻が逆行した経過は0とみなす",
#   "引数": "prev: 直前の記録（無ければNone）, desired: 要求された決定, now: 判定時刻（秒）, cooldown_s: 緩和の最短間隔（秒）",
#   "戻り値": "tuple[AdmissionRecord, bool, bool]: 新しい記録, 変化したか, cooldownで保留したか"
# }
def apply_admission(
    prev: AdmissionRecord | None,
    desired: AdmissionDecision,
    now: float,
    cooldown_s: float,
) -> tuple[AdmissionRecord, bool, bool]:
    if prev is None:
        return AdmissionRecord(desired, now), True, False
    if desired is prev.decision:
        return prev, False, False
    if DECISION_RANK[desired] > DECISION_RANK[prev.decision]:
        return AdmissionRecord(desired, now), True, False
    elapsed = max(0.0, now - prev.since)
    if elapsed >= cooldown_s:
        return AdmissionRecord(desired, now), True, False
    return prev, False, True


# {
#   "責務": "AdmissionGate: 観測の流れを受けて操作ごとのadmissionを決める（状態つき）",
#   "フィールド": "_timing: 時間設定, _active: 圧迫中の資源名, _inference_scenes: 推論p95が圧迫中の場面の集合（場面ごとのヒステリシス用）, _records: 操作名から直近の決定（上限つき）"
# }
class AdmissionGate:
    """圧迫の状態と操作ごとの決定を持ち、観測の流れから決定を出す。時刻は呼出し側が注入する。"""

    # {
    #   "責務": "__init__: 時間設定を受け取り、空の状態で始める",
    #   "処理": "圧迫の状態・推論の場面別の状態・決定の記録を空にする",
    #   "引数": "timing: 時間設定",
    #   "戻り値": []
    # }
    def __init__(self, timing: PressureTiming | None = None) -> None:
        self._timing = timing or PressureTiming()
        self._active: frozenset[str] = frozenset()
        self._inference_scenes: frozenset[str] = frozenset()
        self._records: dict[str, AdmissionRecord] = {}

    # {
    #   "責務": "admit: 1操作のadmission判定を行い、記録を更新する",
    #   "処理": "観測値を検査し、圧迫を評価して状態を更新する。操作を分類し、決定を緩和・厳格化の規則で適用する。観測の異常・鮮度切れは理由に残す",
    #   "引数": "item: 操作, raw: 生の観測値, now: 判定時刻（秒）, resolved: 解決済み予算",
    #   "戻り値": "AdmissionEvent: 判定の記録",
    #   "エラー": "ValueError: 判定時刻が有限でない（呼出し側の不具合）"
    # }
    def admit(
        self,
        item: WorkItem,
        raw: object,
        now: float,
        resolved: ResolvedBudget,
    ) -> AdmissionEvent:
        if not _is_finite_number(now):
            raise ValueError("now must be a finite number of seconds")
        sample = sanitize_sample(raw, now, resolved.host, self._timing)
        snapshot = evaluate_pressure(self._active, sample, resolved)
        self._active = snapshot.active_names()
        classification = classify_work(
            item, resolved, snapshot, sample, self._inference_scenes
        )
        if classification.inference_hot is not None:
            # 推論を評価した場面だけ、次回のヒステリシス用の状態を更新する（未評価の場面は変えない）
            scenes = self._inference_scenes - {item.scene}
            if classification.inference_hot:
                scenes = scenes | {item.scene}
            self._inference_scenes = frozenset(scenes)
        desired = DECISION_BY_CLASS[classification.operation_class]

        name = item.cost.name
        record, changed, held = apply_admission(
            self._records.get(name),
            desired,
            float(now),
            self._timing.cooldown_s,
        )
        self._records.pop(name, None)
        self._records[name] = record
        while len(self._records) > MAX_TRACKED_OPERATIONS:
            self._records.pop(next(iter(self._records)))

        reasons = list(classification.reasons)
        reasons.extend(_sample_reasons(sample))
        if held:
            reasons.append(Reason(ReasonCode.HELD_BY_COOLDOWN))
        return AdmissionEvent(
            operation=name,
            operation_class=classification.operation_class,
            desired=desired,
            decision=record.decision,
            changed=changed,
            reasons=tuple(reasons),
            at=float(now),
        )


# {
#   "責務": "_sample_reasons: 観測値の異常・鮮度切れを理由の列にする",
#   "処理": "鮮度の状態と、異常として未知にした項目名を理由に変換する",
#   "引数": "sample: 検査済み観測値",
#   "戻り値": "list[Reason]: 理由の列"
# }
def _sample_reasons(sample: ResourceSample) -> list[Reason]:
    reasons: list[Reason] = []
    if sample.status is SampleStatus.STALE:
        reasons.append(Reason(ReasonCode.SAMPLE_STALE))
    elif sample.status is SampleStatus.UNDATED:
        reasons.append(Reason(ReasonCode.SAMPLE_UNDATED))
    for name in sample.invalid_fields:
        reasons.append(Reason(ReasonCode.SAMPLE_INVALID, name))
    return reasons
