"""キー操作（tap・hold・chord・repeat）の時間の上限と実行計画（Issue #391）。

OS入力は行わない。計画の実行は WindowsInputExecutor が行う。
"""

from dataclasses import dataclass
import math

from ai_game_player.spd_motion import KEY_HOLD_RANGE_S, REPEAT_INTERVAL_RANGE_S

# 設定の許容範囲。範囲外の値は丸めずに拒否する。
INTER_KEY_RANGE_S = (0.0, 2.0)
ACTION_SECONDS_LIMIT_S = 5.0
REPEAT_COUNT_LIMIT = 100
# chordは先に押した修飾キーの台帳期限が主キーの解放前に切れないよう、この秒数を残す。
CHORD_TTL_MARGIN_S = 0.1
# 修飾キーは押す順をこの並びに固定する。
MODIFIER_ORDER = ("CTRL", "SHIFT", "ALT")
_WINDOWS_KEYS = frozenset({"WIN", "WINDOWS", "LWIN", "RWIN"})
# OSや緊急停止に奪われる組合せ。順序に依存しないよう集合で照合する。
_DENIED_CHORDS = (
    frozenset({"ALT", "TAB"}),
    frozenset({"ALT", "ESC"}),
    frozenset({"ALT", "ESCAPE"}),
    frozenset({"ALT", "F4"}),
    frozenset({"CTRL", "ESC"}),
    frozenset({"CTRL", "ESCAPE"}),
    frozenset({"CTRL", "ALT"}),
    frozenset({"F12"}),
)


# {
#   "責務": ["KeyTimingProfile: キー操作の既定の時間と上限を保持する"],
#   "フィールド": ["tap_seconds: tapの押下時間, inter_key_seconds: キー操作どうしの最小間隔, repeat_interval_seconds: repeatの離してから次に押すまでの時間, max_hold_seconds: 1打の押下時間の上限, max_repeat_count: repeat回数の上限, max_action_seconds: 1操作の総時間の上限"],
#   "エラー": ["ValueError: 有限でない、または範囲外の値"],
#   "補足": ["既定値は実機で測る前の暫定値"]
# }
@dataclass(frozen=True)
class KeyTimingProfile:
    tap_seconds: float = 0.05
    inter_key_seconds: float = 0.05
    repeat_interval_seconds: float = 0.1
    max_hold_seconds: float = 1.0
    max_repeat_count: int = 20
    max_action_seconds: float = 1.5

    # {
    #   "責務": ["__post_init__: 全ての値が範囲内かを確かめる"],
    #   "処理": ["時間は有限かつ範囲内、回数は範囲内の整数、tapは上限以下を要求する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        _check("tap_seconds", self.tap_seconds, KEY_HOLD_RANGE_S)
        _check("inter_key_seconds", self.inter_key_seconds, INTER_KEY_RANGE_S)
        _check(
            "repeat_interval_seconds",
            self.repeat_interval_seconds,
            REPEAT_INTERVAL_RANGE_S,
        )
        _check("max_hold_seconds", self.max_hold_seconds, KEY_HOLD_RANGE_S)
        _check_count("max_repeat_count", self.max_repeat_count, REPEAT_COUNT_LIMIT)
        _check(
            "max_action_seconds",
            self.max_action_seconds,
            (KEY_HOLD_RANGE_S[0], ACTION_SECONDS_LIMIT_S),
        )
        if self.tap_seconds > self.max_hold_seconds:
            raise ValueError("tap_seconds must not exceed max_hold_seconds")


# {
#   "責務": ["KeyPlan: 検査済みの1操作の時間構造を保持する"],
#   "フィールド": ["modifiers: 押す順の修飾キー名, key: 主キー名またはlabel, press_seconds: 1打の押下時間, repeat_count: 打つ回数, repeat_interval_seconds: 打鍵の間隔"]
# }
@dataclass(frozen=True)
class KeyPlan:
    modifiers: tuple[str, ...]
    key: str
    press_seconds: float
    repeat_count: int
    repeat_interval_seconds: float


# {
#   "責務": ["parse_key_label: labelを修飾キーと主キーに分け、危険な組合せを拒否する"],
#   "処理": ["1: 修飾キーを含まないlabelは単独キーとし、WIN系と未定義の複数文字は拒否する", "2: WIN系、主キーの欠落や複数、未定義の主キー名、禁止の組合せを拒否する"],
#   "引数": ["label: Actionのkey label, known_keys: 定義済みのキー名"],
#   "戻り値": ["tuple: (押す順の修飾キー名, 主キー名)"],
#   "エラー": ["ValueError: 解決できない、または禁止のchord"]
# }
def parse_key_label(
    label: str, known_keys: frozenset[str]
) -> tuple[tuple[str, ...], str]:
    tokens = [token.strip().upper() for token in label.split("+")]
    present = {token for token in tokens if token}
    if len(tokens) < 2 or not present & (set(MODIFIER_ORDER) | _WINDOWS_KEYS):
        _reject_denied(present)
        # 修飾キーのない「A+B」は、先頭の1文字だけを送らないよう拒否する。
        if len(tokens) > 1 and all(tokens):
            raise ValueError(f"unsupported key chord: {label}")
        name = label.strip()
        # 未定義の名前は、先頭の1文字だけを送らないよう拒否する。
        if present & _WINDOWS_KEYS or (
            len(name) > 1 and name.upper() not in known_keys
        ):
            raise ValueError(f"unsupported key label: {label}")
        return (), name or label
    if present & _WINDOWS_KEYS or not all(tokens) or len(present) != len(tokens):
        raise ValueError(f"unsupported key chord: {label}")
    _reject_denied(present)
    bases = [token for token in tokens if token not in MODIFIER_ORDER]
    if len(bases) != 1 or not (bases[0] in known_keys or len(bases[0]) == 1):
        raise ValueError(f"unsupported key chord: {label}")
    base = bases[0]
    # 1文字の主キーは小文字で解決し、VkKeyScanWのShift状態に左右されないようにする。
    key = base if base in known_keys else base.lower()
    return tuple(name for name in MODIFIER_ORDER if name in present), key


# {
#   "責務": ["plan_key_action: 意味Actionの指定から上限内のKeyPlanを作る"],
#   "処理": ["1: holdが未指定か0ならtapの押下時間を使う", "2: 押下時間をProfileの上限と台帳TTL（chordは余裕を引いた値）で検査する", "3: repeat回数と総時間を検査する。丸めずに拒否する"],
#   "引数": ["label: key label, hold_seconds: 明示の押下時間, profile: 時間の設定, hold_ttl_seconds: 台帳の自動解放までの秒, known_keys: 定義済みのキー名, repeat_count: 打つ回数"],
#   "戻り値": ["KeyPlan: 検査済みの計画"],
#   "エラー": ["ValueError: chordまたは時間が上限に反する"]
# }
def plan_key_action(
    label: str,
    hold_seconds: float | None,
    profile: KeyTimingProfile,
    *,
    hold_ttl_seconds: float,
    known_keys: frozenset[str],
    repeat_count: int = 1,
) -> KeyPlan:
    modifiers, key = parse_key_label(label, known_keys)
    press = float(hold_seconds or 0.0) or profile.tap_seconds
    ttl_limit = hold_ttl_seconds - CHORD_TTL_MARGIN_S if modifiers else hold_ttl_seconds
    limit = min(profile.max_hold_seconds, ttl_limit)
    if not math.isfinite(press) or press < 0 or press > limit:
        raise ValueError(
            f"key press duration must be within {limit} seconds, got {press}"
        )
    _check_count("repeat_count", repeat_count, profile.max_repeat_count)
    total = press * repeat_count + profile.repeat_interval_seconds * (repeat_count - 1)
    if total > profile.max_action_seconds:
        raise ValueError(
            f"key action duration {total} exceeds {profile.max_action_seconds} seconds"
        )
    return KeyPlan(modifiers, key, press, repeat_count, profile.repeat_interval_seconds)


# {
#   "責務": ["_reject_denied: 禁止の組合せを含むキー集合を拒否する"],
#   "処理": ["禁止集合のいずれかが部分集合なら例外にする"],
#   "引数": ["keys: 大文字のキー名の集合"],
#   "戻り値": [],
#   "エラー": ["ValueError: 禁止の組合せ"]
# }
def _reject_denied(keys: set[str]) -> None:
    if any(denied <= keys for denied in _DENIED_CHORDS):
        raise ValueError(f"OS/reserved key chord is denied: {'+'.join(sorted(keys))}")


# {
#   "責務": ["_check: 時間の値が有限で範囲内かを確かめる"],
#   "処理": ["boolと非数値と範囲外を拒否する"],
#   "引数": ["name: 項目名, value: 値, bounds: (下限, 上限)"],
#   "戻り値": [],
#   "エラー": ["ValueError: 不正な値"]
# }
def _check(name: str, value: float, bounds: tuple[float, float]) -> None:
    low, high = bounds
    if isinstance(value, bool) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be within [{low}, {high}], got {value}")


# {
#   "責務": ["_check_count: 回数が1以上上限以下の整数かを確かめる"],
#   "処理": ["boolと整数以外と範囲外を拒否する"],
#   "引数": ["name: 項目名, value: 値, limit: 上限"],
#   "戻り値": [],
#   "エラー": ["ValueError: 不正な値"]
# }
def _check_count(name: str, value: int, limit: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= limit:
        raise ValueError(f"{name} must be an integer within [1, {limit}], got {value}")
