"""Player Input Motion Profile（操作感の時間設定）と、意味Actionの入力時間列への展開（Issue #389）。

純粋な計算だけを行う。OS入力の送信、Executorへの接続、経路の点の生成は行わない。
キーの時間は key_timing.py の KeyTimingProfile と plan_key_action を再利用する。
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from enum import Enum
import math
from typing import Protocol

from ai_game_player.key_timing import (
    ACTION_SECONDS_LIMIT_S,
    KeyTimingProfile,
    plan_key_action,
)
from ai_game_player.models import ActionCandidate
from ai_game_player.spd_motion import (
    KEY_HOLD_RANGE_S,
    SPEED_RANGE_PX_PER_S,
    WOBBLE_RANGE_PX,
)

# 設定の版。1以外は拒否する。
PROFILE_VERSION = 1
# 既定の1操作の総時間の上限（秒）。キー側の上限以上・ACTION_SECONDS_LIMIT_S以下。
DEFAULT_MAX_ACTION_SECONDS = 3.0
# 設定の許容範囲。範囲外の値は丸めずに拒否する。
TRAVEL_SECONDS_RANGE = (0.0, ACTION_SECONDS_LIMIT_S)
# Fitts則 MT = a + b * log2(1 + D / W) の係数の範囲（a は秒、b は1ビットあたりの秒）。
FITTS_A_RANGE_S = (0.0, ACTION_SECONDS_LIMIT_S)
FITTS_B_RANGE_S_PER_BIT = (0.0, 1.0)
# 実機で測る前の暫定の係数（Fitts則を有効にした時だけ使う）。
DEFAULT_FITTS_A_SECONDS = 0.1
DEFAULT_FITTS_B_SECONDS_PER_BIT = 0.15
UPDATE_CADENCE_RANGE_S = (0.01, 1.0)
DOUBLE_CLICK_INTERVAL_RANGE_S = (0.01, 1.0)
# 待機中に停止要求を確認する間隔（秒）。
STOP_CHECK_INTERVAL_S = 0.02
# 時間の計算で許す浮動小数の誤差（秒）。
_TIME_EPSILON_S = 1e-9


# {
#   "責務": ["Easing: 移動の加減速の種類を表す"],
#   "フィールド": ["LINEAR: 等速", "EASE_IN_OUT: 出だしと止まりを緩める", "EASE_OUT: 止まりを緩める"]
# }
class Easing(Enum):
    LINEAR = "linear"
    EASE_IN_OUT = "ease_in_out"
    EASE_OUT = "ease_out"


# {
#   "責務": ["PathStyle: マウス移動の経路の形を表す（点の生成は残件）"],
#   "フィールド": ["DIRECT: 直線（横ずれは0）", "GENTLE_CURVE: 緩いカーブ", "MEANDER: 滑らかな蛇行"]
# }
class PathStyle(Enum):
    DIRECT = "direct"
    GENTLE_CURVE = "gentle_curve"
    MEANDER = "meander"


# {
#   "責務": ["_check_number: 数値の設定値が有限かつ範囲内かを確かめる"],
#   "処理": ["boolと数値以外、有限でない値、範囲外を拒否する"],
#   "引数": ["name: 項目名, value: 値, bounds: (下限, 上限)"],
#   "戻り値": [],
#   "エラー": ["ValueError: 不正な型・値、範囲外"]
# }
def _check_number(name: str, value: object, bounds: tuple[float, float]) -> None:
    low, high = bounds
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not low <= value <= high
    ):
        raise ValueError(f"{name} must be within [{low}, {high}], got {value!r}")


# {
#   "責務": ["_check_enum: 設定値が指定の列挙型の値かを確かめる"],
#   "処理": ["文字列などの別型を拒否し、列挙の要素だけを受理する"],
#   "引数": ["name: 項目名, value: 値, enum_type: 列挙型"],
#   "戻り値": [],
#   "エラー": ["ValueError: 列挙型の要素ではない"]
# }
def _check_enum(name: str, value: object, enum_type: type[Enum]) -> None:
    if not isinstance(value, enum_type):
        allowed = ", ".join(member.value for member in enum_type)
        raise ValueError(f"{name} must be one of [{allowed}], got {value!r}")


# {
#   "責務": ["_check_total: 1操作の総時間が上限以内かを確かめる"],
#   "処理": ["浮動小数の誤差を許して上限と比べる"],
#   "引数": ["total_seconds: 総時間（秒）, limit_seconds: 上限（秒）"],
#   "戻り値": [],
#   "エラー": ["ValueError: 上限を超える"]
# }
def _check_total(total_seconds: float, limit_seconds: float) -> None:
    if total_seconds > limit_seconds + _TIME_EPSILON_S:
        raise ValueError(
            f"input action duration {total_seconds} exceeds {limit_seconds} seconds"
        )


# {
#   "責務": ["MouseMotionProfile: マウス移動とクリックの時間・経路の設定を保持する"],
#   "フィールド": ["speed_px_per_s: 距離から所要時間を決める速さ, min_travel_seconds: 移動の最短時間, max_travel_seconds: 移動の最長時間, easing: 加減速, path_style: 経路の形, lateral_deviation_px: 経路の横ずれの最大幅（DIRECTは0）, update_cadence_seconds: 経路を更新する間隔, click_down_seconds: クリックの押下時間, double_click_interval_seconds: 2回のクリックの間隔, fitts_enabled: Fitts則で移動時間を決めるか（既定は偽）, fitts_a_seconds: Fitts則の切片a, fitts_b_seconds_per_bit: Fitts則の傾きb（1ビットあたりの秒）"],
#   "エラー": ["ValueError: 範囲外、有限でない値、列挙でない値、最短が最長を超える、DIRECTなのに横ずれがある、fitts_enabledが真偽値でない"],
#   "補足": ["既定値は実機で測る前の暫定値。fitts_enabledが偽の時は、fitts_a_secondsとfitts_b_seconds_per_bitは使われない"]
# }
@dataclass(frozen=True)
class MouseMotionProfile:
    speed_px_per_s: float = 600.0
    min_travel_seconds: float = 0.1
    max_travel_seconds: float = 1.0
    easing: Easing = Easing.EASE_IN_OUT
    path_style: PathStyle = PathStyle.GENTLE_CURVE
    lateral_deviation_px: float = 8.0
    update_cadence_seconds: float = 0.02
    click_down_seconds: float = 0.05
    double_click_interval_seconds: float = 0.1
    fitts_enabled: bool = False
    fitts_a_seconds: float = DEFAULT_FITTS_A_SECONDS
    fitts_b_seconds_per_bit: float = DEFAULT_FITTS_B_SECONDS_PER_BIT

    # {
    #   "責務": ["__post_init__: マウスの各設定が範囲内で、互いに矛盾しないかを確かめる"],
    #   "処理": ["各値を範囲と型で検査し、最短が最長以下、最長が正、DIRECTの横ずれが0であることを要求する。Fitts則の係数も範囲で検査する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.fitts_enabled, bool):
            raise ValueError("fitts_enabled must be a bool")
        _check_number("fitts_a_seconds", self.fitts_a_seconds, FITTS_A_RANGE_S)
        _check_number(
            "fitts_b_seconds_per_bit",
            self.fitts_b_seconds_per_bit,
            FITTS_B_RANGE_S_PER_BIT,
        )
        _check_number("speed_px_per_s", self.speed_px_per_s, SPEED_RANGE_PX_PER_S)
        _check_number(
            "min_travel_seconds", self.min_travel_seconds, TRAVEL_SECONDS_RANGE
        )
        _check_number(
            "max_travel_seconds", self.max_travel_seconds, TRAVEL_SECONDS_RANGE
        )
        if (
            self.max_travel_seconds <= 0
            or self.min_travel_seconds > self.max_travel_seconds
        ):
            raise ValueError("min_travel_seconds must be within max_travel_seconds")
        _check_enum("easing", self.easing, Easing)
        _check_enum("path_style", self.path_style, PathStyle)
        _check_number(
            "lateral_deviation_px", self.lateral_deviation_px, WOBBLE_RANGE_PX
        )
        if self.path_style is PathStyle.DIRECT and self.lateral_deviation_px != 0:
            raise ValueError("direct path must have lateral_deviation_px 0")
        _check_number(
            "update_cadence_seconds",
            self.update_cadence_seconds,
            UPDATE_CADENCE_RANGE_S,
        )
        _check_number("click_down_seconds", self.click_down_seconds, KEY_HOLD_RANGE_S)
        _check_number(
            "double_click_interval_seconds",
            self.double_click_interval_seconds,
            DOUBLE_CLICK_INTERVAL_RANGE_S,
        )


# {
#   "責務": ["InputMotionProfile: マウス・キーボード・共通の上限を1つの版付きの設定にまとめる"],
#   "フィールド": ["version: 設定の版（1のみ）, mouse: マウスの設定, keyboard: キーの時間の設定（key_timingのKeyTimingProfile）, max_action_seconds: 1操作の総時間の上限"],
#   "エラー": ["ValueError: 版が違う、各設定の型が違う、上限が範囲外、キーやマウスの時間が上限を超える"],
#   "補足": ["キーの最大操作時間はこの上限以下でなければならない。マウスは移動の最長とクリック押下の合計がこの上限以下でなければならない"]
# }
@dataclass(frozen=True)
class InputMotionProfile:
    version: int = PROFILE_VERSION
    mouse: MouseMotionProfile = field(default_factory=MouseMotionProfile)
    keyboard: KeyTimingProfile = field(default_factory=KeyTimingProfile)
    max_action_seconds: float = DEFAULT_MAX_ACTION_SECONDS

    # {
    #   "責務": ["__post_init__: 版・型・共通上限と、各設定の時間の整合を確かめる"],
    #   "処理": ["版が1であることを確かめ、部分設定の型を検査し、共通上限の範囲を確かめる。キーとマウスの時間が共通上限を超えないことを要求する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if isinstance(self.version, bool) or self.version != PROFILE_VERSION:
            raise ValueError(
                f"unsupported input motion profile version: {self.version!r}"
            )
        if not isinstance(self.mouse, MouseMotionProfile):
            raise ValueError("mouse must be a MouseMotionProfile")
        if not isinstance(self.keyboard, KeyTimingProfile):
            raise ValueError("keyboard must be a KeyTimingProfile")
        _check_number(
            "max_action_seconds",
            self.max_action_seconds,
            (KEY_HOLD_RANGE_S[0], ACTION_SECONDS_LIMIT_S),
        )
        if self.keyboard.max_action_seconds > self.max_action_seconds:
            raise ValueError(
                "keyboard.max_action_seconds must not exceed max_action_seconds"
            )
        mouse_total = self.mouse.max_travel_seconds + self.mouse.click_down_seconds
        if mouse_total > self.max_action_seconds:
            raise ValueError(
                "mouse travel plus click down must not exceed max_action_seconds"
            )


# {
#   "責務": ["load_input_motion_profile: 辞書から版付きの設定を作り、未知の項目や不正な値を拒否する"],
#   "処理": ["版を1に限り、既知の項目だけを受理する。列挙は値の文字列から作り、他の値は拒否する。作った値は各dataclassの検査に通す"],
#   "引数": ["data: 設定の辞書（version・mouse・keyboard・max_action_seconds）"],
#   "戻り値": ["InputMotionProfile: 検査済みの設定"],
#   "エラー": ["ValueError: 辞書でない、未知の項目、版の不一致、不正な値"]
# }
def load_input_motion_profile(data: Mapping[str, object]) -> InputMotionProfile:
    if not isinstance(data, Mapping):
        raise ValueError("input motion profile must be a mapping")
    allowed = {"version", "mouse", "keyboard", "max_action_seconds"}
    unknown = set(data) - allowed
    if unknown:
        raise ValueError(f"unknown input motion profile keys: {sorted(unknown)}")
    kwargs: dict[str, object] = {}
    if "version" in data:
        kwargs["version"] = data["version"]
    if "max_action_seconds" in data:
        kwargs["max_action_seconds"] = data["max_action_seconds"]
    if "mouse" in data:
        kwargs["mouse"] = _mouse_from_mapping(data["mouse"])
    if "keyboard" in data:
        kwargs["keyboard"] = _keyboard_from_mapping(data["keyboard"])
    return InputMotionProfile(**kwargs)  # type: ignore[arg-type]


# {
#   "責務": ["_mouse_from_mapping: マウス設定の辞書をMouseMotionProfileにする"],
#   "処理": ["既知の項目だけを受理し、easingとpath_styleは値の文字列から列挙にする"],
#   "引数": ["data: マウス設定の辞書"],
#   "戻り値": ["MouseMotionProfile: 検査済みの設定"],
#   "エラー": ["ValueError: 辞書でない、未知の項目、不正な列挙の値"]
# }
def _mouse_from_mapping(data: object) -> MouseMotionProfile:
    if not isinstance(data, Mapping):
        raise ValueError("mouse must be a mapping")
    known = {item.name for item in fields(MouseMotionProfile)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown mouse keys: {sorted(unknown)}")
    kwargs = dict(data)
    if "easing" in kwargs:
        kwargs["easing"] = _enum_from_value("easing", kwargs["easing"], Easing)
    if "path_style" in kwargs:
        kwargs["path_style"] = _enum_from_value(
            "path_style", kwargs["path_style"], PathStyle
        )
    return MouseMotionProfile(**kwargs)  # type: ignore[arg-type]


# {
#   "責務": ["_keyboard_from_mapping: キー設定の辞書をKeyTimingProfileにする"],
#   "処理": ["既知の項目だけを受理し、KeyTimingProfileの検査に任せる"],
#   "引数": ["data: キー設定の辞書"],
#   "戻り値": ["KeyTimingProfile: 検査済みの設定"],
#   "エラー": ["ValueError: 辞書でない、未知の項目、範囲外の値"]
# }
def _keyboard_from_mapping(data: object) -> KeyTimingProfile:
    if not isinstance(data, Mapping):
        raise ValueError("keyboard must be a mapping")
    known = {item.name for item in fields(KeyTimingProfile)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown keyboard keys: {sorted(unknown)}")
    return KeyTimingProfile(**dict(data))  # type: ignore[arg-type]


# {
#   "責務": ["_enum_from_value: 文字列の値を列挙の要素にする"],
#   "処理": ["列挙の値と完全一致するものだけを受理する"],
#   "引数": ["name: 項目名, value: 文字列の値, enum_type: 列挙型"],
#   "戻り値": ["Enum: 列挙の要素"],
#   "エラー": ["ValueError: 文字列でない、または列挙にない値"]
# }
def _enum_from_value(name: str, value: object, enum_type: type[Enum]) -> Enum:
    allowed = [member.value for member in enum_type]
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{name} must be one of {allowed}, got {value!r}")
    return enum_type(value)


# {
#   "責務": ["mouse_travel_seconds: マウス移動の所要時間を距離と速さから決める"],
#   "処理": ["距離を速さで割り、最短と最長の範囲に収める。距離が0なら移動しないので0を返す"],
#   "引数": ["distance_px: 移動距離（px、0以上の有限値）, mouse: マウスの設定"],
#   "戻り値": ["float: 所要時間（秒）"],
#   "エラー": ["ValueError: 距離が負または有限でない"]
# }
def mouse_travel_seconds(distance_px: float, mouse: MouseMotionProfile) -> float:
    if (
        isinstance(distance_px, bool)
        or not math.isfinite(distance_px)
        or distance_px < 0
    ):
        raise ValueError(
            f"distance_px must be finite and non-negative, got {distance_px!r}"
        )
    if distance_px == 0:
        return 0.0
    raw = distance_px / mouse.speed_px_per_s
    return min(max(raw, mouse.min_travel_seconds), mouse.max_travel_seconds)


# {
#   "責務": ["effective_target_width: 移動方向に沿った対象の有効幅（px）を矩形から求める"],
#   "処理": ["目標点を通り移動方向の直線が矩形の内側に作る線分の長さを求める。目標点が矩形の内側（右と下は含まない）にない、方向が零、結果が正でない時は不明にする"],
#   "引数": ["bbox: (x, y, 幅, 高さ)、目標と同じ座標系, target: 目標点 (x, y), direction: 出発から目標への向き (dx, dy)"],
#   "戻り値": ["float | None: 有効幅（px）。不明ならNone"]
# }
def effective_target_width(
    bbox: tuple[int, int, int, int] | None,
    target: tuple[float, float],
    direction: tuple[float, float],
) -> float | None:
    if bbox is None:
        return None
    left, top, width, height = bbox
    if width <= 0 or height <= 0:
        return None
    if not (left <= target[0] < left + width and top <= target[1] < top + height):
        return None
    length = math.hypot(direction[0], direction[1])
    if length == 0 or not math.isfinite(length):
        return None
    unit = (direction[0] / length, direction[1] / length)
    # 各軸で、目標から矩形の縁までの符号つきの距離（移動量の単位）の範囲を求め、共通部分をとる。
    low, high = -math.inf, math.inf
    for axis in (0, 1):
        if unit[axis] == 0:
            continue
        edge_low = (bbox[axis] - target[axis]) / unit[axis]
        edge_high = (bbox[axis] + (width, height)[axis] - target[axis]) / unit[axis]
        low = max(low, min(edge_low, edge_high))
        high = min(high, max(edge_low, edge_high))
    chord = high - low
    if not math.isfinite(chord) or chord <= 0:
        return None
    return chord


# {
#   "責務": ["fitts_index_of_difficulty: 距離と有効幅から、Fitts則の難しさの指数（ビット）を求める"],
#   "処理": ["log2(1 + 距離 / 有効幅) を返す"],
#   "引数": ["distance_px: 移動距離（px、0以上）, width_px: 有効幅（px、正）"],
#   "戻り値": ["float: 難しさの指数（ビット）"],
#   "エラー": ["ValueError: 距離が負、有効幅が正でない、または有限でない"]
# }
def fitts_index_of_difficulty(distance_px: float, width_px: float) -> float:
    if (
        not math.isfinite(distance_px)
        or distance_px < 0
        or not math.isfinite(width_px)
        or width_px <= 0
    ):
        raise ValueError("distance_px must be >= 0 and width_px must be > 0")
    return math.log2(1 + distance_px / width_px)


# {
#   "責務": ["MovementTiming: 1回の移動の時間の根拠（距離・有効幅・指数・解決した時間・決め方）を保持する"],
#   "フィールド": ["distance_px: 移動距離, width_px: 有効幅（不明ならNone）, index_of_difficulty: Fitts則の指数（不明ならNone）, seconds: 解決した移動時間, source: 決め方（distance・fitts・fallback）"],
#   "補足": ["sourceは、距離比例で決めた（distance）、Fitts則で決めた（fitts）、Fitts則を有効にしたが対象の大きさが不明で距離比例に戻した（fallback）のいずれか"]
# }
@dataclass(frozen=True)
class MovementTiming:
    distance_px: float
    width_px: float | None
    index_of_difficulty: float | None
    seconds: float
    source: str


# {
#   "責務": ["mouse_travel_timing: 距離・有効幅・設定から移動時間を決め、根拠を返す"],
#   "処理": ["距離0は0秒。Fitts則が無効なら既存の距離比例にする。有効で有効幅があればMT = a + b * log2(1 + D / W)を最短と最長に収める。有効幅が無ければ距離比例に戻す"],
#   "引数": ["distance_px: 移動距離（px、0以上の有限値）, width_px: 有効幅（px）かNone, mouse: マウスの設定"],
#   "戻り値": ["MovementTiming: 解決した移動時間と根拠"],
#   "エラー": ["ValueError: 距離が負または有限でない"]
# }
def mouse_travel_timing(
    distance_px: float, width_px: float | None, mouse: MouseMotionProfile
) -> MovementTiming:
    legacy = mouse_travel_seconds(distance_px, mouse)
    if distance_px == 0:
        return MovementTiming(distance_px, width_px, None, 0.0, "distance")
    if not mouse.fitts_enabled:
        return MovementTiming(distance_px, width_px, None, legacy, "distance")
    if width_px is None or width_px <= 0:
        return MovementTiming(distance_px, None, None, legacy, "fallback")
    index = fitts_index_of_difficulty(distance_px, width_px)
    raw = mouse.fitts_a_seconds + mouse.fitts_b_seconds_per_bit * index
    seconds = min(max(raw, mouse.min_travel_seconds), mouse.max_travel_seconds)
    return MovementTiming(distance_px, width_px, index, seconds, "fitts")


# {
#   "責務": ["InputStep: 入力計画の1つの段階（開始時刻・長さ・種類・対象）を保持する"],
#   "フィールド": ["kind: 段階の種類, start_seconds: 計画の先頭からの開始秒, duration_seconds: 長さ, key: キー名（キー操作のみ）, from_xy: 移動の出発点, to_xy: 移動の目標, easing: 移動の加減速, path_style: 経路の形, cadence_seconds: 経路の更新間隔, lateral_deviation_px: 横ずれの最大幅"],
#   "補足": ["軌跡の点の列は持たない。経路の点の生成は残件"]
# }
@dataclass(frozen=True)
class InputStep:
    kind: "StepKind"
    start_seconds: float
    duration_seconds: float
    key: str | None = None
    from_xy: tuple[int, int] | None = None
    to_xy: tuple[int, int] | None = None
    easing: Easing | None = None
    path_style: PathStyle | None = None
    cadence_seconds: float | None = None
    lateral_deviation_px: float | None = None


# {
#   "責務": ["StepKind: 入力計画の段階の種類を表す"],
#   "フィールド": ["MOVE_CURSOR: マウスを目標へ動かす, MOUSE_DOWN: マウスボタンを押す, MOUSE_UP: マウスボタンを離す, KEY_DOWN: キーを押す, KEY_UP: キーを離す, HOLD: 押したまま待つ, WAIT: 押さずに待つ"]
# }
class StepKind(Enum):
    MOVE_CURSOR = "move_cursor"
    MOUSE_DOWN = "mouse_down"
    MOUSE_UP = "mouse_up"
    KEY_DOWN = "key_down"
    KEY_UP = "key_up"
    HOLD = "hold"
    WAIT = "wait"


# {
#   "責務": ["InputPlan: 意味Actionを展開した、時刻つきの入力計画を保持する"],
#   "フィールド": ["steps: 開始時刻の昇順の段階, total_seconds: 計画の総時間, movement: マウス移動の時間の根拠（移動がない時はNone）"],
#   "補足": ["各計画は押した入力を必ず離す段階で終わる"]
# }
@dataclass(frozen=True)
class InputPlan:
    steps: tuple[InputStep, ...]
    total_seconds: float
    movement: MovementTiming | None = None


# {
#   "責務": ["expand_action: 意味Action（click・double_click・key）を入力計画へ展開する"],
#   "処理": ["clickとdouble_clickはマウス移動・押下・離すの列にする。keyはkey_timingの計画を時間列にする。他の種類は拒否する"],
#   "引数": ["candidate: 意味Action, start_xy: 現在のカーソル位置（呼出し側が渡す）, profile: 入力の設定, hold_ttl_seconds: 押下台帳の自動解放までの秒, known_keys: 定義済みのキー名, repeat_count: キーの打鍵回数"],
#   "戻り値": ["InputPlan: 検査済みの入力計画"],
#   "エラー": ["ValueError: 未対応の種類、座標がない、押下が台帳の期限に達する、キーの解析失敗、総時間の上限超過"],
#   "補足": ["カーソルの位置は読まない。bboxからの点の決定は#392の結果を呼出し側が使う"]
# }
def expand_action(
    candidate: ActionCandidate,
    start_xy: tuple[float, float],
    profile: InputMotionProfile,
    *,
    hold_ttl_seconds: float,
    known_keys: frozenset[str],
    repeat_count: int = 1,
) -> InputPlan:
    if candidate.kind in ("click", "double_click"):
        return _expand_click(candidate, start_xy, profile, hold_ttl_seconds)
    if candidate.kind == "key":
        return _expand_key(
            candidate, profile, hold_ttl_seconds, known_keys, repeat_count
        )
    raise ValueError(f"unsupported action kind for input plan: {candidate.kind}")


# {
#   "責務": ["_expand_click: クリック（1回または2回）を移動・押下・離すの時間列にする"],
#   "処理": ["距離が0より大きい時だけ移動を入れる。移動の長さはmouse_travel_timingで決め、Fitts則が有効で対象の矩形があれば有効幅を求めて使う。各クリックは押下・保持・離すの順。2回目の前には2回のクリック間隔を入れる"],
#   "引数": ["candidate: click・double_click, start_xy: 出発点, profile: 入力の設定, hold_ttl_seconds: 押下台帳の期限"],
#   "戻り値": ["InputPlan: 検査済みの計画（移動の根拠を含む）"],
#   "エラー": ["ValueError: 座標がない、押下時間が台帳の期限以上、総時間が上限超過"]
# }
def _expand_click(
    candidate: ActionCandidate,
    start_xy: tuple[float, float],
    profile: InputMotionProfile,
    hold_ttl_seconds: float,
) -> InputPlan:
    if candidate.x is None or candidate.y is None:
        raise ValueError("click action requires x and y")
    mouse = profile.mouse
    # 押下の途中で台帳が自動解放すると、押したままの状態を記録できないため拒否する。
    if mouse.click_down_seconds >= hold_ttl_seconds:
        raise ValueError("click_down_seconds must be shorter than hold_ttl_seconds")
    target = (candidate.x, candidate.y)
    steps: list[InputStep] = []
    now = 0.0
    movement: MovementTiming | None = None
    distance = math.hypot(target[0] - start_xy[0], target[1] - start_xy[1])
    if distance > 0:
        # 有効幅は、Fitts則が有効な時だけ矩形から求める（無効なら求めない）。
        width = None
        if mouse.fitts_enabled:
            width = effective_target_width(
                candidate.bbox,
                target,
                (target[0] - start_xy[0], target[1] - start_xy[1]),
            )
        movement = mouse_travel_timing(distance, width, mouse)
        duration = movement.seconds
        steps.append(
            InputStep(
                kind=StepKind.MOVE_CURSOR,
                start_seconds=0.0,
                duration_seconds=duration,
                from_xy=(int(start_xy[0]), int(start_xy[1])),
                to_xy=target,
                easing=mouse.easing,
                path_style=mouse.path_style,
                cadence_seconds=mouse.update_cadence_seconds,
                lateral_deviation_px=mouse.lateral_deviation_px,
            )
        )
        now = duration
    clicks = 2 if candidate.kind == "double_click" else 1
    for index in range(clicks):
        if index > 0:
            steps.append(
                InputStep(StepKind.WAIT, now, mouse.double_click_interval_seconds)
            )
            now += mouse.double_click_interval_seconds
        steps.append(InputStep(StepKind.MOUSE_DOWN, now, 0.0))
        steps.append(InputStep(StepKind.HOLD, now, mouse.click_down_seconds))
        now += mouse.click_down_seconds
        steps.append(InputStep(StepKind.MOUSE_UP, now, 0.0))
    _check_total(now, profile.max_action_seconds)
    return InputPlan(tuple(steps), now, movement)


# {
#   "責務": ["_expand_key: キー操作（修飾キー付きを含む）を時間列にする"],
#   "処理": ["plan_key_actionで検査済みの計画を作り、打鍵ごとに修飾キーを押し、主キーを押して保持し、主キーを離し、修飾キーを逆順で離す。打鍵の間には間隔を入れる"],
#   "引数": ["candidate: key, profile: 入力の設定, hold_ttl_seconds: 台帳の期限, known_keys: 定義済みのキー名, repeat_count: 打鍵回数"],
#   "戻り値": ["InputPlan: 検査済みの計画"],
#   "エラー": ["ValueError: キーの解析失敗、禁止の組合せ、時間の上限超過"]
# }
def _expand_key(
    candidate: ActionCandidate,
    profile: InputMotionProfile,
    hold_ttl_seconds: float,
    known_keys: frozenset[str],
    repeat_count: int,
) -> InputPlan:
    key_plan = plan_key_action(
        candidate.label,
        candidate.hold_seconds,
        profile.keyboard,
        hold_ttl_seconds=hold_ttl_seconds,
        known_keys=known_keys,
        repeat_count=repeat_count,
    )
    steps: list[InputStep] = []
    now = 0.0
    for index in range(key_plan.repeat_count):
        if index > 0:
            steps.append(
                InputStep(StepKind.WAIT, now, key_plan.repeat_interval_seconds)
            )
            now += key_plan.repeat_interval_seconds
        # 修飾キーは KeyPlan が返す順（MODIFIER_ORDER）で押す。
        for modifier in key_plan.modifiers:
            steps.append(InputStep(StepKind.KEY_DOWN, now, 0.0, key=modifier))
        steps.append(InputStep(StepKind.KEY_DOWN, now, 0.0, key=key_plan.key))
        steps.append(
            InputStep(StepKind.HOLD, now, key_plan.press_seconds, key=key_plan.key)
        )
        now += key_plan.press_seconds
        steps.append(InputStep(StepKind.KEY_UP, now, 0.0, key=key_plan.key))
        # 離す順は押した順の逆にする。
        for modifier in reversed(key_plan.modifiers):
            steps.append(InputStep(StepKind.KEY_UP, now, 0.0, key=modifier))
    _check_total(now, profile.max_action_seconds)
    return InputPlan(tuple(steps), now)


# {
#   "責務": ["MotionScheduler: 計画を進める時計と待ち（試験では注入する）の契約を表す"],
#   "フィールド": ["なし（振る舞いだけを定義するProtocol）"]
# }
class MotionScheduler(Protocol):
    # {
    #   "責務": ["now: 単調な現在の秒を返す"],
    #   "処理": ["実装の時計を読んで返す"],
    #   "引数": [],
    #   "戻り値": ["float: 現在の秒"]
    # }
    def now(self) -> float: ...

    # {
    #   "責務": ["sleep: 指定秒だけ待つ"],
    #   "処理": ["実装の待ちを使う（試験では時計を進めるだけにする）"],
    #   "引数": ["seconds: 待つ秒"],
    #   "戻り値": []
    # }
    def sleep(self, seconds: float) -> None: ...

    # {
    #   "責務": ["should_stop: 停止要求があるかを返す"],
    #   "処理": ["実装の停止状態を読んで返す"],
    #   "引数": [],
    #   "戻り値": ["bool: 停止要求があればTrue"]
    # }
    def should_stop(self) -> bool: ...


# {
#   "責務": ["run_input_plan: 計画の段階を開始時刻どおりに1つずつ呼出し先へ渡す"],
#   "処理": ["段階ごとに停止要求を確かめながら待ち、開始時刻になったらemitへ渡す。押したまま止まる時は、離す段階を逆順にemitしてからFalseを返す。emitが例外を投げた時も同じく離してから例外を返す"],
#   "引数": ["plan: 入力計画, scheduler: 時計と待ち, emit: 段階を受け取る関数（実際の送信は呼出し側が行う）"],
#   "戻り値": ["bool: 全段階を渡せたらTrue、停止要求で途中で止まったらFalse"],
#   "エラー": ["emitの例外は、離す処理の後に呼出し元へ伝える"],
#   "副作用": ["scheduler.sleepとscheduler.nowを呼ぶ。送信はしない"]
# }
def run_input_plan(
    plan: InputPlan,
    scheduler: MotionScheduler,
    emit: Callable[[InputStep], None],
) -> bool:
    origin = scheduler.now()
    held: list[InputStep] = []
    completed = False
    try:
        for step in plan.steps:
            if not _wait_until(origin + step.start_seconds, scheduler):
                break
            # emitより先に記録する。emitが例外で止まっても、押した可能性のある入力を離せるようにする。
            _track_held(held, step)
            emit(step)
        else:
            completed = True
    finally:
        _release_held(held, emit)
    return completed


# {
#   "責務": ["_wait_until: 目標時刻まで、停止要求を確かめながら待つ"],
#   "処理": ["停止要求を先に確かめ、目標に達していればTrueを返す。残りが長くても STOP_CHECK_INTERVAL_S ごとに区切って待つ"],
#   "引数": ["target: 目標の時刻（scheduler.nowと同じ基準）, scheduler: 時計と待ち"],
#   "戻り値": ["bool: 目標に達したらTrue、停止要求ならFalse"]
# }
def _wait_until(target: float, scheduler: MotionScheduler) -> bool:
    while True:
        if scheduler.should_stop():
            return False
        remaining = target - scheduler.now()
        if remaining <= 0:
            return True
        scheduler.sleep(min(remaining, STOP_CHECK_INTERVAL_S))


# 押下と離す段階の対応。押下の種類から離す種類を決める。
_RELEASE_OF = {
    StepKind.KEY_DOWN: StepKind.KEY_UP,
    StepKind.MOUSE_DOWN: StepKind.MOUSE_UP,
}
_PRESS_OF = {release: press for press, release in _RELEASE_OF.items()}


# {
#   "責務": ["_track_held: 押したまま残っている入力を記録し、離した入力を消す"],
#   "処理": ["押下は末尾に追加する。離す段階は同じキーの最後の押下を消す"],
#   "引数": ["held: 押したまま残っている段階の列（変更する）, step: 今回emitした段階"],
#   "戻り値": []
# }
def _track_held(held: list[InputStep], step: InputStep) -> None:
    if step.kind in _RELEASE_OF:
        held.append(step)
        return
    press_kind = _PRESS_OF.get(step.kind)
    if press_kind is None:
        return
    for index in range(len(held) - 1, -1, -1):
        if held[index].kind is press_kind and held[index].key == step.key:
            del held[index]
            return


# {
#   "責務": ["_release_held: 押したまま残っている入力を、押した逆順で離す"],
#   "処理": ["残りを末尾から取り出し、対応する離す段階をemitする。空になるまで繰り返す"],
#   "引数": ["held: 押したまま残っている段階の列（空になる）, emit: 段階を受け取る関数"],
#   "戻り値": []
# }
def _release_held(held: list[InputStep], emit: Callable[[InputStep], None]) -> None:
    while held:
        pressed = held.pop()
        emit(
            InputStep(
                kind=_RELEASE_OF[pressed.kind],
                start_seconds=0.0,
                duration_seconds=0.0,
                key=pressed.key,
            )
        )


__all__ = [
    "DEFAULT_MAX_ACTION_SECONDS",
    "Easing",
    "InputMotionProfile",
    "InputPlan",
    "InputStep",
    "MotionScheduler",
    "MouseMotionProfile",
    "MovementTiming",
    "PathStyle",
    "PROFILE_VERSION",
    "StepKind",
    "effective_target_width",
    "expand_action",
    "fitts_index_of_difficulty",
    "load_input_motion_profile",
    "mouse_travel_seconds",
    "mouse_travel_timing",
    "run_input_plan",
]
