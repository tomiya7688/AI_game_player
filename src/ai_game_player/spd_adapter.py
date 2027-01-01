"""SPDの画面（PNG）を観測として返し、クリック・キー・待ちを操作として受けるAdapter。"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
import struct
import time

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind
from ai_game_player.spd_hud_glyphs import Pixels
from ai_game_player.spd_hud_image import decode_png
from ai_game_player.spd_ui_layout import SpdUiLayout
from ai_game_player.spd_screen_driver import SpdScreenDriver
from ai_game_player.spd_target_finder import SpdTargetFailure, SpdTargetFinder

MAX_WAIT_SECONDS = 30.0
MAX_PNG_BYTES = 16_777_216
CAPTURE_ATTEMPTS = 3
PNG_END = b"IEND\xaeB`\x82"
CAPTURE_RETRY_SECONDS = 0.2


# {
#   "責務": {"SpdFrame": "取得した1枚の画面。PNG本体は保存せず呼び出し側が評価に使う"},
#   "フィールド": {"png": "PNGのbytes", "width/height": "PNGの大きさ", "captured_at": "monotonic取得時刻", "elapsed_s": "取得にかかった秒"}
# }
@dataclass(frozen=True)
class SpdFrame:
    png: bytes
    width: int
    height: int
    captured_at: float
    elapsed_s: float


# {
#   "責務": {"SpdAction": "操作1つ。kindはclick・key・waitのいずれかで、clickとkeyのnameは座標表の操作名"},
#   "フィールド": {"kind": "種類", "name": "操作名（waitでは空）", "seconds": "waitの秒（それ以外は0）"}
# }
@dataclass(frozen=True)
class SpdAction:
    kind: str
    name: str = ""
    seconds: float = 0.0


# {
#   "責務": {"SpdClickRoute": "クリックする点の決め方。値は記録に残す文言"},
#   "フィールド": {"SCREEN": "画面で見つけた対象の中心", "FIXED_TABLE": "固定の座標表"}
# }
class SpdClickRoute(str, Enum):
    SCREEN = "画面から見つけた操作"
    FIXED_TABLE = "固定表による操作"


# {
#   "責務": {"SpdClickRecord": "送ったクリック1回の記録"},
#   "フィールド": {"route": "点の決め方（route.valueが記録の文言）", "x/y": "クリックした画面座標"}
# }
@dataclass(frozen=True)
class SpdClickRecord:
    route: SpdClickRoute
    x: int
    y: int


# {
#   "責務": {"SpdScreenInputAdapter": "画面を取り、操作を送る。クリックの位置は画面から探し、固定の座標表は退避に使う。未確認の操作と、画面の大きさが前提と違う観測は拒否する"},
#   "フィールド": {"_driver": "画面取得・入力の担当（SpdScreenDriver。現在の実装はX11Driver）", "_capture_attempts": "画面取得の最大試行回数", "_layout": "座標表", "_finder": "画面から対象を探す部品（Noneなら固定表だけを使う）", "_allow_fixed_fallback": "見つからない時に固定表を使うか", "_decode": "PNGのbytesを画素の行列にする関数（試験で差し替える）", "_clock/_sleeper": "時計（試験で差し替える）"}
# }
class SpdScreenInputAdapter:
    # {
    #   "責務": {"__init__": "取得・入力の担当と座標表を受け取る"},
    #   "処理": ["試行回数を検査し、受け取った部品を保持する"],
    #   "引数": {
    #     "driver": "画面取得・入力の担当",
    #     "layout": "座標表",
    #     "clock": "時計（既定はtime.monotonic）",
    #     "sleeper": "待つ関数（既定はtime.sleep）",
    #     "capture_attempts": "画面取得の最大試行回数（既定3）",
    #     "finder": "対象を探す部品（既定Noneは固定表を使う）",
    #     "allow_fixed_fallback": "finderで見つからない時に固定表を使うか（既定False）",
    #     "decode": "PNGのbytesを画素の行列にする関数（既定はdecode_png。試験で差し替える）"
    #   },
    #   "戻り値": [],
    #   "エラー": {"ValueError": "capture_attemptsが1未満"}
    # }
    def __init__(
        self,
        driver: SpdScreenDriver,
        layout: SpdUiLayout,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        capture_attempts: int = CAPTURE_ATTEMPTS,
        finder: SpdTargetFinder | None = None,
        allow_fixed_fallback: bool = False,
        decode: Callable[[bytes], Pixels] = decode_png,
    ) -> None:
        if capture_attempts < 1:
            raise ValueError("capture_attempts must be at least 1")
        self._capture_attempts = capture_attempts
        self._driver = driver
        self._layout = layout
        self._finder = finder
        self._allow_fixed_fallback = allow_fixed_fallback
        self._decode = decode
        self._clock = clock
        self._sleeper = sleeper

    # {
    #   "責務": {"observe": "画面を1枚取り、大きさが座標表の前提と一致することを確かめて、取得時間つきで返す。一時的な取得失敗（retryable）だけ、最大capture_attempts回まで間隔を空けて再試行する"},
    #   "処理": ["_observe_onceを呼び、再試行できる失敗なら0.2秒待って繰り返す。最後の試行の失敗はそのまま送出する"],
    #   "引数": {},
    #   "戻り値": {"frame": "SpdFrame"},
    #   "エラー": {"SpdAdapterFailure": "CAPTURE_FAILED。再試行しても失敗、または恒久的な失敗（大きさの不一致・過大なPNG・TOOL_MISSING）は即時"}
    # }
    def observe(self) -> SpdFrame:
        for attempt in range(1, self._capture_attempts + 1):
            try:
                return self._observe_once()
            except SpdAdapterFailure as failure:
                if not failure.retryable or attempt == self._capture_attempts:
                    raise
                self._sleeper(CAPTURE_RETRY_SECONDS)
        raise AssertionError("unreachable")

    # {
    #   "責務": {"_observe_once": "画面を1回だけ取り、大きさなどを検査して返す。途切れたPNGは再試行できる失敗にする"},
    #   "処理": ["取得→大きさ上限→24バイト未満・終端（IEND）欠け=途切れ（再試行可）→画面の大きさの一致、の順に検査する"],
    #   "引数": {},
    #   "戻り値": {"frame": "SpdFrame"},
    #   "エラー": {"SpdAdapterFailure": "CAPTURE_FAILED"}
    # }
    def _observe_once(self) -> SpdFrame:
        start = self._clock()
        png = self._driver.capture_png()
        end = self._clock()
        if len(png) > MAX_PNG_BYTES:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.CAPTURE_FAILED, "PNG is too large"
            )
        if len(png) < 24:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.CAPTURE_FAILED, "PNG is truncated", retryable=True
            )
        if not png.endswith(PNG_END):
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.CAPTURE_FAILED,
                "PNG has no end marker",
                retryable=True,
            )
        width, height = struct.unpack(">II", png[16:24])
        if (width, height) != (self._layout.width, self._layout.height):
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.CAPTURE_FAILED,
                f"screen is {width}x{height}, layout expects {self._layout.width}x{self._layout.height}",
            )
        return SpdFrame(png, width, height, end, end - start)

    # {
    #   "責務": {"act": "操作を実行する。確認済みの操作名だけを送り、未確認・未知は何も送らずに拒否する"},
    #   "処理": ["種類と操作名を検査し、clickは_locateで決めた点を押し、keyはキーを送り、waitは待つ"],
    #   "引数": {"action": "操作"},
    #   "戻り値": {"record": "clickはSpdClickRecord、key・waitはNone"},
    #   "副作用": ["入力を送る。finderがある時のclickは直前に画面を取得する"],
    #   "エラー": {"SpdAdapterFailure": "UNCONFIRMED_OPERATION・INVALID_ACTION・TARGET_NOT_FOUND・CAPTURE_FAILED・INPUT_FAILED・TOOL_MISSING"}
    # }
    def act(self, action: SpdAction) -> SpdClickRecord | None:
        if action.kind == "wait":
            if not 0 <= action.seconds <= MAX_WAIT_SECONDS:
                raise SpdAdapterFailure(
                    SpdAdapterFailureKind.INVALID_ACTION, "wait seconds out of range"
                )
            self._sleeper(action.seconds)
            return None
        if action.kind not in ("click", "key"):
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.INVALID_ACTION, f"unknown kind {action.kind!r}"
            )
        table = self._layout.clicks if action.kind == "click" else self._layout.keys
        if action.name not in table:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.INVALID_ACTION,
                f"unknown {action.kind} {action.name!r}",
            )
        if action.name not in self._layout.confirmed:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.UNCONFIRMED_OPERATION,
                f"{action.name} has not been verified on the real game",
            )
        if action.kind == "key":
            self._driver.press_key(self._layout.keys[action.name])
            return None
        record = self._locate(action.name)
        self._driver.click(record.x, record.y)
        return record

    # {
    #   "責務": {"_locate": "クリックする点を決める。入力は送らない"},
    #   "処理": ["finderが無ければ固定表。あれば今の画面を取り直して対象を探し、確信度が最大の候補の中心を返す。候補が無ければ、許可がある時だけ固定表を返す。画面の取得・復号・照合の失敗は固定表へ退避しない"],
    #   "引数": {"name": "確認済みのclick操作名"},
    #   "戻り値": {"record": "SpdClickRecord"},
    #   "副作用": ["finderがある時は画面を取得する"],
    #   "エラー": {"SpdAdapterFailure": "TARGET_NOT_FOUND・CAPTURE_FAILED・TOOL_MISSING（画面取得の道具かPillowが無い）"}
    # }
    def _locate(self, name: str) -> SpdClickRecord:
        if self._finder is not None:
            frame = self.observe()
            try:
                candidates = self._finder.find(self._decode(frame.png), name)
            except SpdHudFailure as error:
                kind = (
                    SpdAdapterFailureKind.TOOL_MISSING
                    if error.kind is SpdHudFailureKind.PILLOW_MISSING
                    else SpdAdapterFailureKind.CAPTURE_FAILED
                )
                raise SpdAdapterFailure(kind, str(error)) from error
            except SpdTargetFailure as error:
                raise SpdAdapterFailure(
                    SpdAdapterFailureKind.CAPTURE_FAILED, str(error)
                ) from error
            if candidates:
                return SpdClickRecord(
                    SpdClickRoute.SCREEN, candidates[0].center_x, candidates[0].center_y
                )
            if not self._allow_fixed_fallback:
                raise SpdAdapterFailure(
                    SpdAdapterFailureKind.TARGET_NOT_FOUND,
                    f"{name} is not on the screen",
                )
        x, y = self._layout.clicks[name]
        return SpdClickRecord(SpdClickRoute.FIXED_TABLE, x, y)
