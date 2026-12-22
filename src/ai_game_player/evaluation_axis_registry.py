"""評価軸のレジストリ v2 を定義します。

軸・単位・producer はコードの分岐ではなく登録で追加します。登録時に版と capability を固定します。
旧6軸（v1）は builtin.* として投影し、順序と重みを v1 と一致させます。
"""

from dataclasses import dataclass
from enum import Enum

from ai_game_player.evaluation_primitives import DEFAULT_WEIGHTS, PRIMITIVES
from ai_game_player.evaluation_signals import (
    KEY_PATTERN,
    ConfidenceKind,
    EvaluationCapacityError,
    EvaluationSignalV2,
    ValidationResult,
)

# 軸の登録数の上限です。超えたら切り捨てず例外にします。
MAX_AXES = 128
# 登録済みの組み込み単位です。
BUILTIN_UNITS = (
    "cells",
    "count",
    "health_points",
    "none",
    "pixels",
    "ratio",
    "score",
    "seconds",
)
# v1 の6軸を v2 へ投影する元です。(軸名, 元の信号名, 軸の種類) の順で v1 の PRIMITIVES と一致させます。
BUILTIN_AXIS_SOURCES = (
    ("progress", "progress_delta", "BENEFIT"),
    ("survival", "survival", "BENEFIT"),
    ("resources", "resource_delta", "BENEFIT"),
    ("novelty", "novelty", "BENEFIT"),
    ("repetition", "repetition", "COST"),
    ("irreversible_loss", "irreversible_loss", "COST"),
)


# {
#   "責務": {"AxisKind": "評価軸の向きを表す"},
#   "フィールド": {"BENEFIT": "値が大きいほど良い", "COST": "値が大きいほど悪い", "NEUTRAL_MEASURE": "良し悪しを含まない測定"}
# }
class AxisKind(Enum):
    """軸の向きを表します。"""

    BENEFIT = "BENEFIT"
    COST = "COST"
    NEUTRAL_MEASURE = "NEUTRAL_MEASURE"


# {
#   "責務": {"EvaluationAxisSpecV2": "1つの評価軸の定義を不変に保持し、形式を検査する"},
#   "フィールド": {
#     "axis_id": "軸の識別子（例 builtin.progress、physics.velocity）",
#     "description": "軸の説明",
#     "kind": "軸の向き（BENEFIT・COST・NEUTRAL_MEASURE）",
#     "normalization_id": "正規化の識別子。無ければ None",
#     "source_signal_keys": "軸が使う信号の key のtuple",
#     "default_enabled": "既定で使うならTrue",
#     "goal_dependent": "目標に依存するならTrue",
#     "operator_capabilities": "演算子の capability のtuple"
#   }
# }
@dataclass(frozen=True, slots=True)
class EvaluationAxisSpecV2:
    """評価軸の定義です。生成時に形式を検査し、違反があれば ValueError にします。"""

    axis_id: str
    description: str
    kind: AxisKind
    normalization_id: str | None
    source_signal_keys: tuple[str, ...]
    default_enabled: bool
    goal_dependent: bool
    operator_capabilities: tuple[str, ...]

    def __post_init__(self) -> None:
        """軸の各項目を検査します。値は書き換えません。"""
        if not KEY_PATTERN.fullmatch(self.axis_id):
            raise ValueError("axis_id has an invalid format")
        if not isinstance(self.description, str) or not self.description:
            raise ValueError("description must be a non-empty string")
        if not isinstance(self.kind, AxisKind):
            raise ValueError("kind must be an AxisKind")
        if self.normalization_id is not None and not KEY_PATTERN.fullmatch(
            self.normalization_id
        ):
            raise ValueError("normalization_id has an invalid format")
        if type(self.source_signal_keys) is not tuple or not all(
            isinstance(key, str) and KEY_PATTERN.fullmatch(key)
            for key in self.source_signal_keys
        ):
            raise ValueError("source_signal_keys must be a tuple of valid signal keys")
        if (
            type(self.default_enabled) is not bool
            or type(self.goal_dependent) is not bool
        ):
            raise ValueError("default_enabled and goal_dependent must be bool")
        if type(self.operator_capabilities) is not tuple or not all(
            isinstance(item, str) and item for item in self.operator_capabilities
        ):
            raise ValueError(
                "operator_capabilities must be a tuple of non-empty strings"
            )


# {
#   "責務": {"ProducerSpec": "信号を作る producer の版と capability を登録時点で固定して保持する"},
#   "フィールド": {
#     "producer_id": "producer の識別子",
#     "producer_version": "登録時点の版",
#     "capabilities": "capability のtuple（較正は calibration）"
#   }
# }
@dataclass(frozen=True, slots=True)
class ProducerSpec:
    """producer の登録情報です。"""

    producer_id: str
    producer_version: str
    capabilities: tuple[str, ...]

    def __post_init__(self) -> None:
        """producer の各項目を検査します。"""
        if not KEY_PATTERN.fullmatch(self.producer_id):
            raise ValueError("producer_id has an invalid format")
        if not isinstance(self.producer_version, str) or not self.producer_version:
            raise ValueError("producer_version must be a non-empty string")
        if type(self.capabilities) is not tuple or not all(
            isinstance(item, str) and item for item in self.capabilities
        ):
            raise ValueError("capabilities must be a tuple of non-empty strings")


# {
#   "責務": {"RegistrySnapshot": "登録の一時点の状態を不変に保持する"},
#   "フィールド": {
#     "version": "登録の版番号。登録のたびに1増える",
#     "axes": "軸定義のtuple",
#     "units": "使える単位のtuple",
#     "producers": "producer 登録のtuple"
#   }
# }
@dataclass(frozen=True, slots=True)
class RegistrySnapshot:
    """レジストリの不変なスナップショットです。"""

    version: int
    axes: tuple[EvaluationAxisSpecV2, ...]
    units: tuple[str, ...]
    producers: tuple[ProducerSpec, ...]


# {
#   "責務": {"builtin_axis_specs": "v1 の6軸を builtin.* の軸定義として返す"},
#   "処理": ["BUILTIN_AXIS_SOURCES を順に読む", "各軸の定義を作る", "順序を v1 の PRIMITIVES と一致させる"],
#   "引数": [],
#   "戻り値": {"specs": "6軸の定義のtuple（v1 の順）"}
# }
def builtin_axis_specs() -> tuple[EvaluationAxisSpecV2, ...]:
    """v1 の6軸を v2 の軸定義として返します。"""
    return tuple(
        EvaluationAxisSpecV2(
            axis_id=f"builtin.{name}",
            description=f"v1 の {name} 軸",
            kind=AxisKind(kind),
            normalization_id=None,
            source_signal_keys=(source,),
            default_enabled=True,
            goal_dependent=False,
            operator_capabilities=(),
        )
        for name, source, kind in BUILTIN_AXIS_SOURCES
    )


# {
#   "責務": {"builtin_axis_weights": "builtin.* の軸ごとの重みを v1 の DEFAULT_WEIGHTS から返す"},
#   "処理": ["PRIMITIVES の順に軸名を作る", "DEFAULT_WEIGHTS から重みを引く"],
#   "引数": [],
#   "戻り値": {"weights": "軸ID から重みへの辞書"}
# }
def builtin_axis_weights() -> dict[str, float]:
    """builtin.* の重みを返します。"""
    return {f"builtin.{name}": DEFAULT_WEIGHTS[name] for name in PRIMITIVES}


# {
#   "責務": {"EvaluationAxisRegistry": "評価軸・単位・producer を登録し、不変なスナップショットを返す"},
#   "フィールド": {
#     "_axes": "軸ID から軸定義への辞書",
#     "_units": "使える単位の集合",
#     "_producers": "producer_id から登録情報への辞書",
#     "_version": "登録の版番号"
#   }
# }
class EvaluationAxisRegistry:
    """評価軸・単位・producer を登録し、不変なスナップショットを返すレジストリです。"""

    # {
    #   "責務": {"EvaluationAxisRegistry.__init__": "組み込みの6軸と単位を入れた空の登録簿を作る"},
    #   "処理": ["組み込み軸を登録する", "版を1にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        """組み込みの軸と単位を入れて初期化します。"""
        self._axes: dict[str, EvaluationAxisSpecV2] = {
            spec.axis_id: spec for spec in builtin_axis_specs()
        }
        self._units: set[str] = set(BUILTIN_UNITS)
        self._producers: dict[str, ProducerSpec] = {}
        self._version = 1

    # {
    #   "責務": {"register": "評価軸を1件登録し、登録後のスナップショットを返す"},
    #   "処理": [
    #     "型を調べる",
    #     "同じ axis_id が既にあれば拒否する",
    #     "上限を超えたら例外にする",
    #     "登録して版を1増やす"
    #   ],
    #   "引数": {"spec": "登録する軸の定義"},
    #   "戻り値": {"snapshot": "登録後の不変なスナップショット"},
    #   "エラー": {
    #     "ValueError": "axis_id が既に登録されているとき",
    #     "EvaluationCapacityError": "軸の数が上限128を超えるとき"
    #   }
    # }
    def register(self, spec: EvaluationAxisSpecV2) -> RegistrySnapshot:
        """評価軸を登録し、登録後のスナップショットを返します。"""
        if not isinstance(spec, EvaluationAxisSpecV2):
            raise TypeError("spec must be an EvaluationAxisSpecV2")
        if spec.axis_id in self._axes:
            raise ValueError(f"axis already registered: {spec.axis_id}")
        if len(self._axes) >= MAX_AXES:
            raise EvaluationCapacityError("registered axes exceed 128")
        self._axes[spec.axis_id] = spec
        self._version += 1
        return self.snapshot()

    # {
    #   "責務": {"register_unit": "使える単位を1件追加し、登録後のスナップショットを返す"},
    #   "処理": ["識別子の形式を調べる", "既にあれば拒否する", "追加して版を1増やす"],
    #   "引数": {"unit": "単位の識別子"},
    #   "戻り値": {"snapshot": "登録後の不変なスナップショット"},
    #   "エラー": {"ValueError": "形式が不正、または既に登録済みのとき"}
    # }
    def register_unit(self, unit: str) -> RegistrySnapshot:
        """単位を登録し、登録後のスナップショットを返します。"""
        if not isinstance(unit, str) or not KEY_PATTERN.fullmatch(unit):
            raise ValueError("unit has an invalid format")
        if unit in self._units:
            raise ValueError(f"unit already registered: {unit}")
        self._units.add(unit)
        self._version += 1
        return self.snapshot()

    # {
    #   "責務": {"register_producer": "producer を1件登録し、版と capability を固定する"},
    #   "処理": ["型を調べる", "同じ producer_id が既にあれば拒否する", "登録して版を1増やす"],
    #   "引数": {"spec": "登録する producer の定義"},
    #   "戻り値": {"snapshot": "登録後の不変なスナップショット"},
    #   "エラー": {"ValueError": "producer_id が既に登録されているとき"}
    # }
    def register_producer(self, spec: ProducerSpec) -> RegistrySnapshot:
        """producer を登録し、登録後のスナップショットを返します。"""
        if not isinstance(spec, ProducerSpec):
            raise TypeError("spec must be a ProducerSpec")
        if spec.producer_id in self._producers:
            raise ValueError(f"producer already registered: {spec.producer_id}")
        self._producers[spec.producer_id] = spec
        self._version += 1
        return self.snapshot()

    # {
    #   "責務": {"snapshot": "現在の登録内容を不変なスナップショットとして返す"},
    #   "処理": ["軸・単位・producer を tuple にする", "版と共に返す"],
    #   "引数": [],
    #   "戻り値": {"snapshot": "現在の不変なスナップショット"}
    # }
    def snapshot(self) -> RegistrySnapshot:
        """現在の登録内容を返します。返した値を変えても登録簿には影響しません。"""
        return RegistrySnapshot(
            version=self._version,
            axes=tuple(self._axes.values()),
            units=tuple(sorted(self._units)),
            producers=tuple(self._producers.values()),
        )


# {
#   "責務": {"evaluate_signal_contract": "信号が登録簿の単位と較正の条件を満たすかを検査する"},
#   "処理": [
#     "レジストリ本体ならスナップショットを取る",
#     "単位が登録済みかを調べる",
#     "CALIBRATED なら、同じ版で較正 capability を持つ producer が登録済みかを調べる",
#     "理由を集めて合否を返す"
#   ],
#   "引数": {
#     "signal": "検査する信号",
#     "registry": "登録簿、またはそのスナップショット"
#   },
#   "戻り値": {"result": "合否と理由を持つ ValidationResult"},
#   "エラー": {"TypeError": "registry の型が不正なとき"}
# }
def evaluate_signal_contract(
    signal: EvaluationSignalV2,
    registry: EvaluationAxisRegistry | RegistrySnapshot,
) -> ValidationResult:
    """信号の契約を検査します。信頼度の格上げは、登録された較正 producer がある時だけ認めます。"""
    if isinstance(registry, EvaluationAxisRegistry):
        snapshot = registry.snapshot()
    elif isinstance(registry, RegistrySnapshot):
        snapshot = registry
    else:
        raise TypeError(
            "registry must be an EvaluationAxisRegistry or RegistrySnapshot"
        )
    reasons: list[str] = []
    if signal.unit not in snapshot.units:
        reasons.append(f"unknown unit: {signal.unit}")
    if signal.confidence_kind is ConfidenceKind.CALIBRATED:
        calibrated = any(
            producer.producer_id == signal.producer_id
            and producer.producer_version == signal.producer_version
            and "calibration" in producer.capabilities
            for producer in snapshot.producers
        )
        if not calibrated:
            reasons.append(
                "CALIBRATED requires a registered calibration producer with the same version"
            )
    return ValidationResult(accepted=not reasons, reasons=tuple(reasons))
