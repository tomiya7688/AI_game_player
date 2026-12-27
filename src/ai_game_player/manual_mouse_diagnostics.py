"""手動マウス操作を検出して入力を止めた時の診断（Issue #1192）。

判定は windows_input が行う。ここは記録するだけで、停止の条件を変えない。
記録するのは座標と経過時間だけで、タイトル・PID・パスは含めない。
"""

import ctypes
from typing import Any

MANUAL_MOUSE_MESSAGE = "手動のマウス操作を検出したためクリックを送信しませんでした。"


# {
#   "責務": ["ManualMouseDetected: 手動操作の検出による停止と、その診断を運ぶ"],
#   "フィールド": ["input_diagnostics: 検出時の座標と経過時間のJSON化できるdict"]
# }
class ManualMouseDetected(RuntimeError):
    # {
    #   "責務": ["__init__: 固定の文言と診断を保持する"],
    #   "処理": ["文言は分類と利用者表示のため変えず、診断は属性にだけ持つ"],
    #   "引数": ["input_diagnostics: build_diagnosticsの戻り値"],
    #   "戻り値": []
    # }
    def __init__(self, input_diagnostics: dict[str, Any]) -> None:
        super().__init__(MANUAL_MOUSE_MESSAGE)
        self.input_diagnostics = input_diagnostics


# {
#   "責務": ["CursorSendRecord: 1回のクリックで直近に送ったカーソル位置を覚える"],
#   "フィールド": ["planned_count: 移動の点の総数", "sent_count: 送れた点の数", "point: 直近に送った点", "previous: その1つ前の位置", "sent_at: 直近の送信時刻", "readback: 直近の送信直後に読んだ位置（読めなければNone）", "button_at: このクリック内または直前のクリックで最後にボタン入力を送った時刻"]
# }
class CursorSendRecord:
    # {
    #   "責務": ["__init__: 未送信の状態にする"],
    #   "処理": ["件数を0、位置と時刻をNoneにする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.planned_count = 0
        self.sent_count = 0
        self.point: tuple[int, int] | None = None
        self.previous: tuple[int, int] | None = None
        self.sent_at: float | None = None
        self.readback: tuple[int, int] | None = None
        self.button_at: float | None = None

    # {
    #   "責務": ["record: 送信1件を覚える"],
    #   "処理": ["送信数を増やし、点・直前の位置・時刻・直後の読み値を置き換える"],
    #   "引数": ["previous: 送る前の位置, point: 送った点, sent_at: 送信時刻, readback: 直後に読んだ位置"],
    #   "戻り値": []
    # }
    def record(
        self,
        previous: tuple[int, int],
        point: tuple[int, int],
        sent_at: float,
        readback: tuple[int, int] | None,
    ) -> None:
        self.sent_count += 1
        self.previous, self.point = previous, point
        self.sent_at, self.readback = sent_at, readback


# {
#   "責務": ["try_read_cursor: 診断用にカーソル位置を読む"],
#   "処理": ["GetCursorPosが失敗しても例外を出さずNoneにし、入力の流れを変えない"],
#   "引数": ["user32: user32"],
#   "戻り値": ["tuple | None: (x, y) 画面座標"]
# }
def try_read_cursor(user32: Any) -> tuple[int, int] | None:
    point = (ctypes.c_long * 2)()
    try:
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
    except Exception:
        return None
    return int(point[0]), int(point[1])


# {
#   "責務": ["last_input_age_ms: OSが最後に入力を受けてからの時間を読む"],
#   "処理": ["GetLastInputInfoとGetTickCountの差を32bitで取る。SetCursorPosがこの時刻を更新するかは未確認のため、ms_since_sendと合わせて手掛かりにする"],
#   "引数": ["user32: user32"],
#   "戻り値": ["int | None: ミリ秒。読めなければNone"]
# }
def last_input_age_ms(user32: Any) -> int | None:
    info = (ctypes.c_uint * 2)(ctypes.sizeof(ctypes.c_uint) * 2, 0)
    try:
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        now = getattr(ctypes, "windll").kernel32.GetTickCount()
    except Exception:
        return None
    return (int(now) - int(info[1])) & 0xFFFFFFFF


# {
#   "責務": ["build_diagnostics: 検出時の状況をJSON化できるdictにする"],
#   "処理": ["座標は対象ウィンドウがあれば左上からの相対にする。位置を読み直すが、判定には使わない"],
#   "引数": ["user32: user32, sends: 送信の記録, stage: moveまたはpre_click, expected: あるべき位置, actual: 判定に使った読み値, rect: 開始時の矩形, now: 現在の時刻"],
#   "戻り値": ["dict: 診断"]
# }
def build_diagnostics(
    user32: Any,
    sends: CursorSendRecord,
    *,
    stage: str,
    expected: tuple[int, int],
    actual: tuple[int, int],
    rect: tuple[int, int, int, int] | None,
    now: float,
) -> dict[str, Any]:
    left, top = (rect[0], rect[1]) if rect is not None else (0, 0)

    def relative(point: tuple[int, int] | None) -> list[int] | None:
        return None if point is None else [point[0] - left, point[1] - top]

    return {
        "stage": stage,
        "coordinates": "screen" if rect is None else "window",
        "sent_count": sends.sent_count,
        "planned_count": sends.planned_count,
        "expected": relative(expected),
        "actual": relative(actual),
        "delta": [actual[0] - expected[0], actual[1] - expected[1]],
        "reread": relative(try_read_cursor(user32)),
        "previous": relative(sends.previous),
        "readback_after_send": relative(sends.readback),
        "ms_since_send": None
        if sends.sent_at is None
        else round((now - sends.sent_at) * 1000.0, 1),
        "ms_since_own_button": None
        if sends.button_at is None
        else round((now - sends.button_at) * 1000.0, 1),
        "last_input_age_ms": last_input_age_ms(user32),
    }
