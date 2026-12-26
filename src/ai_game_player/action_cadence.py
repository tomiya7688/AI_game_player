"""連続実行の操作間隔を、Profileと計測値から決める純粋な Policy（Issue #506）。"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from enum import Enum


# {
#   責務: [連続実行の操作間隔の既定・下限・上限を定数として保持する],
#   フィールド: [default_loop_interval_ms: 既定の操作間隔（現行の挙動）, min_loop_interval_ms: 安全上の下限（停止確認間隔と同じ）, max_loop_interval_ms: 上限, fast_realtime_interval_ms: 高速ゲーム向けの間隔, turn_based_interval_ms: ターン制向けの間隔, measurement_window_size: 計測を保持する件数の上限]
# }
DEFAULT_LOOP_INTERVAL_MS = 1000
MIN_LOOP_INTERVAL_MS = 100
MAX_LOOP_INTERVAL_MS = 60000
FAST_REALTIME_INTERVAL_MS = 200
TURN_BASED_INTERVAL_MS = 1000
MEASUREMENT_WINDOW_SIZE = 200


# {
#   "責務": "連続実行の操作間隔の選び方を表す",
#   "フィールド": {"FIXED": "指定値を使う", "TURN_BASED": "ターン制向けの固定値", "FAST_REALTIME": "高速ゲーム向けの固定値", "AUTO": "計測値があれば使い、無ければ既定へ戻す"}
# }
class CadenceProfile(str, Enum):
    """連続実行の操作間隔の選び方を表す。"""

    FIXED = "fixed"
    TURN_BASED = "turn_based"
    FAST_REALTIME = "fast_realtime"
    AUTO = "auto"


# {
#   "責務": "Policyが決めた操作間隔と、その決め方を保持する",
#   "フィールド": {"interval_ms": "連続実行の予約間隔（ミリ秒）", "source": "決め方（profile / clamped_min / clamped_max / fallback_default）"}
# }
@dataclass(frozen=True)
# {
#   "責務": "Policyが決めた操作間隔と、その決め方を保持する",
#   "フィールド": {"interval_ms": "連続実行の予約間隔（ミリ秒）", "source": "決め方（profile / clamped_min / clamped_max / fallback_default）"}
# }
class CadenceDecision:
    interval_ms: int
    source: str


# {
#   "責務": "Profileと任意の計測値から、連続実行の操作間隔を解決する",
#   "処理": ["指定値が0以下なら例外にする", "FIXEDは指定値、TURN_BASEDとFAST_REALTIMEは固定値を使う", "AUTOは計測p95があればそれを使い、無ければ既定へ戻す", "結果を下限と上限の範囲に丸める"],
#   "引数": {"profile": "間隔の選び方", "fixed_interval_ms": "FIXED時の指定値", "measured_critical_path_p95_ms": "AUTO用の計測p95（任意）"},
#   "戻り値": {"CadenceDecision": "解決した間隔と決め方"},
#   "エラー": {"ValueError": "指定値が0以下の場合"}
# }
def resolve_loop_interval_ms(
    profile: CadenceProfile,
    *,
    fixed_interval_ms: int = DEFAULT_LOOP_INTERVAL_MS,
    measured_critical_path_p95_ms: float | None = None,
) -> CadenceDecision:
    if fixed_interval_ms <= 0:
        raise ValueError("Loop interval must be positive")
    profile = CadenceProfile(profile)
    if profile is CadenceProfile.FIXED:
        requested, source = fixed_interval_ms, "profile"
    elif profile is CadenceProfile.TURN_BASED:
        requested, source = TURN_BASED_INTERVAL_MS, "profile"
    elif profile is CadenceProfile.FAST_REALTIME:
        requested, source = FAST_REALTIME_INTERVAL_MS, "profile"
    elif _is_usable_measurement(measured_critical_path_p95_ms):
        requested, source = math.ceil(measured_critical_path_p95_ms), "profile"
    else:
        return CadenceDecision(DEFAULT_LOOP_INTERVAL_MS, "fallback_default")
    if requested < MIN_LOOP_INTERVAL_MS:
        return CadenceDecision(MIN_LOOP_INTERVAL_MS, "clamped_min")
    if requested > MAX_LOOP_INTERVAL_MS:
        return CadenceDecision(MAX_LOOP_INTERVAL_MS, "clamped_max")
    return CadenceDecision(int(requested), source)


# {
#   "責務": "計測値が自動選択に使える有限の正の数か判定する",
#   "処理": ["None、NaN、無限大、0以下を不使用とする"],
#   "引数": {"value": "計測値（ミリ秒）"},
#   "戻り値": {"bool": "使える場合はTrue"}
# }
def _is_usable_measurement(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value > 0


# {
#   "責務": "連続実行の2種類の遅れ（スケジュール待ちと実効のcritical path）を有界に保持し、百分位を返す",
#   "フィールド": {"_scheduling_wait_ms": "予約時刻から実行までの遅れ（ミリ秒）の窓", "_critical_path_ms": "loop発火から次の予約までの時間（ミリ秒）の窓"}
# }
class LoopCadenceMetrics:
    def __init__(self, window_size: int = MEASUREMENT_WINDOW_SIZE) -> None:
        if window_size <= 0:
            raise ValueError("Measurement window must be positive")
        self._scheduling_wait_ms: deque[float] = deque(maxlen=window_size)
        self._critical_path_ms: deque[float] = deque(maxlen=window_size)

    # {
    #   "責務": "1回のloop周期の2種類の遅れを記録する",
    #   "処理": ["負や非数の値は記録しない", "有効な値だけを窓へ追加する"],
    #   "引数": {"scheduling_wait_ms": "予約時刻から実行までの遅れ", "critical_path_ms": "loop発火から次の予約までの時間"},
    #   "戻り値": []
    # }
    def record(self, scheduling_wait_ms: float, critical_path_ms: float) -> None:
        if _is_non_negative_finite(scheduling_wait_ms):
            self._scheduling_wait_ms.append(float(scheduling_wait_ms))
        if _is_non_negative_finite(critical_path_ms):
            self._critical_path_ms.append(float(critical_path_ms))

    # {
    #   "責務": "記録済みの2種類の遅れの百分位（p50・p95）を返す",
    #   "処理": ["各窓をnearest-rank法で集計し、件数も併記する", "件数0の百分位はNoneにする"],
    #   "引数": {},
    #   "戻り値": {"dict": "scheduling_wait と critical_path それぞれの件数・p50・p95（ミリ秒）"}
    # }
    def summary(self) -> dict[str, dict[str, float | int | None]]:
        return {
            "scheduling_wait": _summarize(self._scheduling_wait_ms),
            "critical_path": _summarize(self._critical_path_ms),
        }


# {
#   "責務": "値が0以上の有限の数か判定する",
#   "処理": ["NaN・無限大・負の値を不使用とする"],
#   "引数": {"value": "判定する値"},
#   "戻り値": {"bool": "使える場合はTrue"}
# }
def _is_non_negative_finite(value: float) -> bool:
    return math.isfinite(value) and value >= 0


# {
#   "責務": "窓の値から件数と百分位を集計する",
#   "処理": ["並べ替えてnearest-rank法でp50とp95を求める", "空の窓はNoneを返す"],
#   "引数": {"values": "集計する窓"},
#   "戻り値": {"dict": "count、p50、p95"}
# }
def _summarize(values: deque[float]) -> dict[str, float | int | None]:
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "p50": _nearest_rank(ordered, 50),
        "p95": _nearest_rank(ordered, 95),
    }


# {
#   "責務": "並べ替え済みの値から指定の百分位を求める",
#   "処理": ["順位 ceil(p/100*n) の値を返す"],
#   "引数": {"ordered": "昇順の値", "percentile": "0より大きく100以下の百分位"},
#   "戻り値": {"float | None": "百分位の値。空ならNone"}
# }
def _nearest_rank(ordered: list[float], percentile: int) -> float | None:
    if not ordered:
        return None
    rank = math.ceil(percentile / 100 * len(ordered))
    return ordered[max(rank, 1) - 1]
