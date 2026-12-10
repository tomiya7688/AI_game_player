"""おばけらしい入力の動き（ゆっくり・揺らぎ・押下時間・連打）の設定と、マウスの経路の計算。

外部コマンドは使わない。実際の送信は呼び出し側（X11Driver）が行う。
"""

from dataclasses import dataclass
import math
import random

# 設定の許容範囲。範囲外の値は拒否する。
SPEED_RANGE_PX_PER_S = (10.0, 2000.0)
WOBBLE_RANGE_PX = (0.0, 40.0)
CLICK_DELAY_RANGE_S = (0.0, 5.0)
KEY_HOLD_RANGE_S = (0.01, 2.0)
REPEAT_INTERVAL_RANGE_S = (0.05, 5.0)
# 経路の1歩の長さ（px）。これより細かくは送らない。
STEP_PX = 4.0


# {
#   責務: [MotionSettings: 入力の動きの設定（速さ・揺らぎ・クリック前の待ち・キーの押下時間と連打間隔）を保持する]
#   フィールド: [speed_px_per_s: マウスの速さ, wobble_px: 経路の横揺れの最大幅, click_delay_s: 到着からクリックまでの待ち, key_hold_s: キーの押下時間, repeat_interval_s: 連打の間隔]
#   副作用: [なし（不変）]
#   エラー: [ValueError: 範囲外、または有限でない値（__post_init__で検査）]
#   補足: [既定値は持たない。プリセットの具体値は実機で測ってから決める（設計書の段階4）]
# }
@dataclass(frozen=True)
class MotionSettings:
    speed_px_per_s: float
    wobble_px: float
    click_delay_s: float
    key_hold_s: float
    repeat_interval_s: float

    def __post_init__(self) -> None:
        # 各値が有限で、範囲内にあることを確かめる
        _check("speed_px_per_s", self.speed_px_per_s, SPEED_RANGE_PX_PER_S)
        _check("wobble_px", self.wobble_px, WOBBLE_RANGE_PX)
        _check("click_delay_s", self.click_delay_s, CLICK_DELAY_RANGE_S)
        _check("key_hold_s", self.key_hold_s, KEY_HOLD_RANGE_S)
        _check("repeat_interval_s", self.repeat_interval_s, REPEAT_INTERVAL_RANGE_S)


# {
#   責務: [_check: 1つの設定値が有限で範囲内かを確かめる]
#   引数: [name: 項目名, value: 値, bounds: (下限, 上限)]
#   戻り値: [なし]
#   エラー: [ValueError: 有限でない、または範囲外]
# }
def _check(name: str, value: float, bounds: tuple[float, float]) -> None:
    low, high = bounds
    if not math.isfinite(value) or not (low <= value <= high):
        raise ValueError(f"{name} must be within [{low}, {high}], got {value}")


# {
#   責務: [plan_mouse_path: 出発点から目標までの、揺らぎのあるマウスの経路（点の列）を計算する]
#   引数: [start: (x, y) 出発点, target: (x, y) 目標, settings: 動きの設定, rng: 乱数（再現できるよう注入する）]
#   戻り値: [(x, y)の列。先頭は出発点、末尾は目標ちょうど]
#   処理: [直線を STEP_PX ごとに分け、直線に垂直な方向へ sin で揺らす。揺れは両端で0になり、最大は wobble_px]
#   副作用: [なし（rngの状態は進む）]
#   エラー: [なし（設定は MotionSettings で検査済み）]
#   補足: [出発点と目標が同じなら、目標の1点だけを返す。rng は揺れの位相に使う]
# }
def plan_mouse_path(
    start: tuple[float, float],
    target: tuple[float, float],
    settings: MotionSettings,
    rng: random.Random,
) -> list[tuple[float, float]]:
    sx, sy = start
    tx, ty = target
    length = math.hypot(tx - sx, ty - sy)
    if length == 0.0:
        return [(tx, ty)]
    steps = max(1, math.ceil(length / STEP_PX))
    # 直線に垂直な単位ベクトル
    nx, ny = -(ty - sy) / length, (tx - sx) / length
    phase = rng.uniform(0.0, math.pi)
    path: list[tuple[float, float]] = []
    for index in range(1, steps + 1):
        t = index / steps
        # 両端（t=0と1）で揺れが0になるよう sin(π t)
        offset = settings.wobble_px * math.sin(math.pi * t + phase) * math.sin(math.pi * t)
        path.append((sx + (tx - sx) * t + nx * offset, sy + (ty - sy) * t + ny * offset))
    path[-1] = (tx, ty)
    return path
