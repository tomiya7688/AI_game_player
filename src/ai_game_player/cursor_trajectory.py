"""マウス移動の段階から、時刻つきの整数座標の列を作る（Issue #390）。

純粋な計算だけを行う。OS入力の送信は windows_input が行う。
"""

import math

from ai_game_player.input_motion_profile import Easing, InputStep, PathStyle
from ai_game_player.spd_motion import lateral_path_point

# 送った位置と読んだ位置を同じとみなす幅（px）。DPI換算の丸めを許す。
CURSOR_TOLERANCE_PX = 1
# 横ずれを距離のこの割合までに抑え、短い移動で急な曲がりを作らない。
MAX_LATERAL_RATIO = 0.2
# 経路の形ごとの (位相, 半波の数)。
_PATH_SHAPES = {
    PathStyle.GENTLE_CURVE: (math.pi / 2, 0.0),
    PathStyle.MEANDER: (0.0, 3.0),
}


# {
#   "責務": ["cursor_matches: 2つのカーソル位置が同じとみなせるかを返す"],
#   "処理": ["x・yの差がどちらもCURSOR_TOLERANCE_PX以下かを調べる"],
#   "引数": ["first: (x, y), second: (x, y)"],
#   "戻り値": ["bool: 同じとみなせるならTrue"]
# }
def cursor_matches(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return (
        abs(first[0] - second[0]) <= CURSOR_TOLERANCE_PX
        and abs(first[1] - second[1]) <= CURSOR_TOLERANCE_PX
    )


# {
#   "責務": ["ease: 時間の割合を移動の進み具合へ変換する"],
#   "処理": ["LINEARはそのまま、EASE_IN_OUTは躍度最小の5次式、EASE_OUTは2次の減速にする"],
#   "引数": ["easing: 加減速の種類, progress: 0から1の時間の割合"],
#   "戻り値": ["float: 0から1の単調な進み具合"]
# }
def ease(easing: Easing, progress: float) -> float:
    if easing is Easing.EASE_IN_OUT:
        return progress**3 * (10 - 15 * progress + 6 * progress**2)
    if easing is Easing.EASE_OUT:
        return 1 - (1 - progress) ** 2
    return progress


# {
#   "責務": ["trajectory_points: 移動の段階を、送る時刻と座標の列にする"],
#   "処理": ["更新間隔ごと（最低2点）に分け、加減速を掛けた経路上の点を丸める。横ずれは設定値と距離の割合の小さい方にし、boundsがあれば内側に収める。末尾は目標ちょうどにする"],
#   "引数": ["step: MOVE_CURSORの段階（画面座標）, bounds: 点を収める(左, 上, 右, 下)。右と下は含まない"],
#   "戻り値": ["list: (移動開始からの秒, (x, y)) の列"],
#   "エラー": ["ValueError: 移動の段階に必要な値がない"]
# }
def trajectory_points(
    step: InputStep, bounds: tuple[int, int, int, int] | None = None
) -> list[tuple[float, tuple[int, int]]]:
    start, target = step.from_xy, step.to_xy
    if (
        start is None
        or target is None
        or step.easing is None
        or step.path_style is None
        or not step.cadence_seconds
    ):
        raise ValueError("move step is missing trajectory values")
    distance = math.hypot(target[0] - start[0], target[1] - start[1])
    amplitude = min(step.lateral_deviation_px or 0.0, distance * MAX_LATERAL_RATIO)
    phase, waves = _PATH_SHAPES.get(step.path_style, (0.0, 0.0))
    if step.path_style is PathStyle.DIRECT:
        amplitude = 0.0
    count = max(2, math.ceil(step.duration_seconds / step.cadence_seconds))
    points: list[tuple[float, tuple[int, int]]] = []
    for index in range(1, count + 1):
        fraction = index / count
        x, y = lateral_path_point(
            start, target, ease(step.easing, fraction), amplitude, phase, waves
        )
        px, py = round(x), round(y)
        if bounds is not None:
            px = min(max(px, bounds[0]), bounds[2] - 1)
            py = min(max(py, bounds[1]), bounds[3] - 1)
        if index == count:
            px, py = target
        points.append((step.duration_seconds * fraction, (px, py)))
    return points
