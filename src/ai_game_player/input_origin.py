"""自己送信入力の印と、キーボードイベントの入力起源の分類（Issue #557）。

windows_input と fail_safe_runtime の両方が使うため、このモジュールはどちらも import しない。
低レベルキーボードhook（Issue #556）は未配線で、現在の停止判定はこの分類を使っていない。
"""

from __future__ import annotations

import threading
import time
from enum import Enum
from typing import Callable

# keybd_event / mouse_event の dwExtraInfo に付ける固定の印（ASCIIで"KDKA"）。
# 32bitの正の値にし、0とペン・タッチ由来の署名帯（0xFF5157xx）を避ける。秘密ではなく偽装できる。
SELF_INPUT_MARKER = 0x4B444B41

# KBDLLHOOKSTRUCT.flags のビット。
LLKHF_LOWER_IL_INJECTED = 0x02
LLKHF_INJECTED = 0x10

# 送信記録を自己入力の裏付けとして認める秒数。hook配送の遅れを見込んだ暫定値で、実機では未測定。
SENT_KEY_WINDOW_SECONDS = 1.0


# {
#   "責務": "InputOrigin: キーボードイベントの入力起源を型で表す",
#   "フィールド": ["USER_PHYSICAL: 注入でない利用者の入力", "SELF_INJECTED: 自分が送ったと確認できた注入", "OTHER_INJECTED: 他者の注入", "UNKNOWN: 判定できない、または矛盾する"]
# }
class InputOrigin(str, Enum):
    USER_PHYSICAL = "user_physical"
    SELF_INJECTED = "self_injected"
    OTHER_INJECTED = "other_injected"
    UNKNOWN = "unknown"


# {
#   "責務": "SentKeyRecord: このprocessが直近に送った仮想キーを保持し、印の偽装を見分ける材料にする",
#   "フィールド": ["_clock: 単調時計", "_window_seconds: 記録を有効とする秒数", "_sent_at: 仮想キーごとの最終送信時刻", "_lock: 送信threadと監視threadの排他"]
# }
class SentKeyRecord:
    # {
    #   "責務": "__init__: 時計と有効期間を保持する",
    #   "処理": "引数を保存し、空の記録を作る",
    #   "引数": ["clock: 単調時計", "window_seconds: 記録を有効とする秒数"],
    #   "戻り値": []
    # }
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        window_seconds: float = SENT_KEY_WINDOW_SECONDS,
    ) -> None:
        self._clock = clock
        self._window_seconds = window_seconds
        self._sent_at: dict[int, float] = {}
        self._lock = threading.Lock()

    # {
    #   "責務": "note: 仮想キーを送る直前に記録する",
    #   "処理": "現在時刻で上書きする。仮想キーは最大256種なので記録は増え続けない",
    #   "引数": ["virtual_key: 送る仮想キー"],
    #   "戻り値": []
    # }
    def note(self, virtual_key: int) -> None:
        with self._lock:
            self._sent_at[int(virtual_key) & 0xFF] = self._clock()

    # {
    #   "責務": "recently_sent: 仮想キーを有効期間内に送ったかを返す",
    #   "処理": "最終送信時刻からの経過を有効期間と比べる",
    #   "引数": ["virtual_key: 調べる仮想キー"],
    #   "戻り値": "bool: 有効期間内の記録があればTrue"
    # }
    def recently_sent(self, virtual_key: int) -> bool:
        with self._lock:
            sent_at = self._sent_at.get(int(virtual_key) & 0xFF)
        return sent_at is not None and self._clock() - sent_at <= self._window_seconds


# このprocessの送信記録。
SENT_KEYS = SentKeyRecord()


# {
#   "責務": "classify_keyboard_event: 低レベルキーボードイベントの入力起源を分類する",
#   "処理": ["整数でない値や負の値はUNKNOWN", "注入flagがなければUSER_PHYSICAL。ただし自分の印が付くのは矛盾なのでUNKNOWN", "注入で印がないか、低い整合性レベルからの注入ならOTHER_INJECTED", "印があっても自分の送信記録がなければUNKNOWN、あればSELF_INJECTED"],
#   "引数": ["flags: KBDLLHOOKSTRUCT.flags", "extra_info: KBDLLHOOKSTRUCT.dwExtraInfo", "recently_sent: このprocessがその仮想キーを直近に送ったか"],
#   "戻り値": "InputOrigin: 分類結果"
# }
def classify_keyboard_event(
    flags: object, extra_info: object, *, recently_sent: bool
) -> InputOrigin:
    if type(flags) is not int or type(extra_info) is not int:
        return InputOrigin.UNKNOWN
    if flags < 0 or extra_info < 0:
        return InputOrigin.UNKNOWN
    marked = extra_info == SELF_INPUT_MARKER
    if not flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED):
        return InputOrigin.UNKNOWN if marked else InputOrigin.USER_PHYSICAL
    if not marked or flags & LLKHF_LOWER_IL_INJECTED:
        return InputOrigin.OTHER_INJECTED
    return InputOrigin.SELF_INJECTED if recently_sent else InputOrigin.UNKNOWN


# {
#   "責務": "stop_hotkey_should_stop: 停止キーのイベントで停止するかを起源から決める",
#   "処理": "確認できた自己入力だけを除外し、他者の注入と不明は安全側で停止する",
#   "引数": ["origin: classify_keyboard_eventの結果"],
#   "戻り値": "bool: 停止するならTrue"
# }
def stop_hotkey_should_stop(origin: InputOrigin) -> bool:
    return origin is not InputOrigin.SELF_INJECTED
