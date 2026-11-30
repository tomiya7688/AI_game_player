"""SPDの画面（PNG）を観測として返し、クリック・キー・待ちを操作として受けるAdapter。"""

from collections.abc import Callable
from dataclasses import dataclass
import struct
import time

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_ui_layout import SpdUiLayout
from ai_game_player.spd_x11_driver import X11Driver

MAX_WAIT_SECONDS = 30.0
MAX_PNG_BYTES = 16_777_216


# {
#   責務: [SpdFrame: 取得した1枚の画面。PNG本体は保存せず呼び出し側が評価に使う]
#   フィールド: [png: PNGのbytes, width/height: PNGの大きさ, captured_at: monotonic取得時刻, elapsed_s: 取得にかかった秒]
# }
@dataclass(frozen=True)
class SpdFrame:
    png: bytes
    width: int
    height: int
    captured_at: float
    elapsed_s: float


# {
#   責務: [SpdAction: 操作1つ。kindはclick・key・waitのいずれかで、clickとkeyのnameは座標表の操作名]
#   フィールド: [kind: 種類, name: 操作名（waitでは空）, seconds: waitの秒（それ以外は0）]
# }
@dataclass(frozen=True)
class SpdAction:
    kind: str
    name: str = ""
    seconds: float = 0.0


# {
#   責務: [SpdScreenInputAdapter: 座標表に従って画面を取り、操作を送る。未確認の操作と、画面の大きさが前提と違う観測は拒否する]
#   フィールド: [_driver: X11の取得・入力, _layout: 座標表, _clock/_sleeper: 時計（試験で差し替える）]
# }
class SpdScreenInputAdapter:
    # {
    #   責務: [__init__: 取得・入力の担当と座標表を受け取る] 引数: [driver, layout, clock, sleeper] 戻り値: [なし]
    # }
    def __init__(
        self,
        driver: X11Driver,
        layout: SpdUiLayout,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self._driver = driver
        self._layout = layout
        self._clock = clock
        self._sleeper = sleeper

    # {
    #   責務: [observe: 画面を1枚取り、大きさが座標表の前提と一致することを確かめて、取得時間つきで返す]
    #   戻り値: [SpdFrame] エラー: [SpdAdapterFailure(CAPTURE_FAILED): 取得失敗・大きさの不一致]
    # }
    def observe(self) -> SpdFrame:
        start = self._clock()
        png = self._driver.capture_png()
        end = self._clock()
        if len(png) > MAX_PNG_BYTES:
            raise SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "PNG is too large")
        if len(png) < 24:
            raise SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "PNG is truncated")
        width, height = struct.unpack(">II", png[16:24])
        if (width, height) != (self._layout.width, self._layout.height):
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.CAPTURE_FAILED,
                f"screen is {width}x{height}, layout expects {self._layout.width}x{self._layout.height}",
            )
        return SpdFrame(png, width, height, end, end - start)

    # {
    #   責務: [act: 操作を実行する。確認済みの操作名だけを送り、未確認・未知は何も送らずに拒否する]
    #   引数: [action: 操作] 戻り値: [なし]
    #   エラー: [SpdAdapterFailure: UNCONFIRMED_OPERATION・INVALID_ACTION・INPUT_FAILED・TOOL_MISSING]
    # }
    def act(self, action: SpdAction) -> None:
        if action.kind == "wait":
            if not 0 <= action.seconds <= MAX_WAIT_SECONDS:
                raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_ACTION, "wait seconds out of range")
            self._sleeper(action.seconds)
            return
        if action.kind not in ("click", "key"):
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_ACTION, f"unknown kind {action.kind!r}")
        table = self._layout.clicks if action.kind == "click" else self._layout.keys
        if action.name not in table:
            raise SpdAdapterFailure(SpdAdapterFailureKind.INVALID_ACTION, f"unknown {action.kind} {action.name!r}")
        if action.name not in self._layout.confirmed:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.UNCONFIRMED_OPERATION, f"{action.name} has not been verified on the real game"
            )
        if action.kind == "click":
            x, y = self._layout.clicks[action.name]
            self._driver.click(x, y)
        else:
            self._driver.press_key(self._layout.keys[action.name])
