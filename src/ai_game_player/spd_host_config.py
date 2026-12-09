"""Shattered Pixel Dungeonホストの設定。利用者が用意したビルドのパスと、隔離する保存先を指定する。"""

from dataclasses import dataclass
from pathlib import Path
import re

from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind
from ai_game_player.spd_hud_glyphs import SCREEN_HEIGHT, SCREEN_WIDTH

AUTO_DISPLAY = "auto"
DISPLAY_PATTERN = re.compile(r"^:[0-9]{1,3}$")
SEED_CODE_PATTERN = re.compile(r"^[A-Z]{3}-[A-Z]{3}-[A-Z]{3}$")
# HUD認識（spd_hud_*）の座標は絶対座標で、他の画面の大きさは読めないため、HUD側の大きさ1つに固定する（Issue #945）。
# 値を二重に持たないよう、HUD認識の定数をそのまま使う
SUPPORTED_WIDTH, SUPPORTED_HEIGHT = SCREEN_WIDTH, SCREEN_HEIGHT
MAX_TIMEOUT_SECONDS = 600.0
DEFAULT_READY_MARKER = "[Controllers] added manager"


# {
#   責務: [SpdHostConfig: ホストが起動・終了・隔離に使う値を不変の設定として検査する。ゲーム本体・素材は含まない]
#   フィールド: [spd_root: 利用者がcloneしたSPDのチェックアウト（gradlewがある場所）,
#     work_dir: 保存先・ログを置く隔離ディレクトリ。ホストの目印があるか空のものだけ使う,
#     display: Xvfbのdisplay（例 ":90"）。"auto"なら起動時に空きを探して割り当てる, width/height: 画面の大きさ。HUD認識の座標が1280×720の絶対座標なので、1280×720以外は拒否する,
#     seed_code: 固定するシードコード（例 "ABC-DEF-GHI"）。Noneならランダム,
#     startup_timeout_s: 描画の準備を待つ上限秒（ビルド済みの時。Xvfbの待機にも使う）,
#     first_build_timeout_s: SPDが未ビルドに見える時の、ゲームの描画待ちの上限秒。Noneなら startup_timeout_s と同じ（従来どおり）,
#     stop_grace_s: 停止要求から強制停止までの猶予秒,
#     use_window_manager: キー入力のためにウィンドウマネージャ（openbox）を動かすか,
#     ready_marker: ゲームの描画が初期化されたことを示すログの文字列]
# }
@dataclass(frozen=True)
class SpdHostConfig:
    spd_root: Path
    work_dir: Path
    display: str = ":90"
    width: int = SUPPORTED_WIDTH
    height: int = SUPPORTED_HEIGHT
    seed_code: str | None = None
    startup_timeout_s: float = 120.0
    stop_grace_s: float = 10.0
    use_window_manager: bool = True
    ready_marker: str = DEFAULT_READY_MARKER
    first_build_timeout_s: float | None = None  # 既存の位置引数の順序を変えないよう、最後に置く

    # {
    #   責務: [__post_init__: 値の範囲と書式を検査し（画面の大きさはHUD認識の対応する1280×720のみ許す）、不正なら起動前に型つきの失敗にする]
    #   処理: [全フィールドを検査し（first_build_timeout_sはNoneも許す）、違反を集めて1つの失敗にまとめる。画面の大きさは、HUD認識が対応する値（既定の1280×720）だけを許す]
    #   引数: [なし（フィールドを検査する）] 戻り値: [なし]
    #   エラー: [SpdHostFailure(INVALID_CONFIG): 書式・範囲の違反]
    # }
    def __post_init__(self) -> None:
        problems = []
        if not isinstance(self.spd_root, Path) or not isinstance(self.work_dir, Path):
            problems.append("spd_root and work_dir must be Path")
        if not isinstance(self.display, str) or not (
            self.display == AUTO_DISPLAY or DISPLAY_PATTERN.match(self.display)
        ):
            problems.append("display must look like ':90' or be 'auto'")
        for name, supported in (("width", SUPPORTED_WIDTH), ("height", SUPPORTED_HEIGHT)):
            value = getattr(self, name)
            if type(value) is not int or value != supported:
                problems.append(
                    f"{name} must be {supported} (HUD recognition supports only "
                    f"{SUPPORTED_WIDTH}x{SUPPORTED_HEIGHT}; see Issue #945)"
                )
        if self.seed_code is not None and (
            not isinstance(self.seed_code, str)
            or not SEED_CODE_PATTERN.match(self.seed_code)
        ):
            problems.append("seed_code must look like 'ABC-DEF-GHI'")
        for name in ("startup_timeout_s", "stop_grace_s", "first_build_timeout_s"):
            value = getattr(self, name)
            if value is None and name == "first_build_timeout_s":
                continue
            if type(value) not in (int, float) or not 0 < value <= MAX_TIMEOUT_SECONDS:
                problems.append(f"{name} must be in (0, {MAX_TIMEOUT_SECONDS}]")
        first_build = self.first_build_timeout_s
        if (
            type(first_build) in (int, float)
            and type(self.startup_timeout_s) in (int, float)
            and first_build < self.startup_timeout_s
        ):
            problems.append("first_build_timeout_s must not be shorter than startup_timeout_s")
        if not isinstance(self.ready_marker, str) or not self.ready_marker.strip():
            problems.append("ready_marker must be a non-empty string")
        if problems:
            raise SpdHostFailure(SpdHostFailureKind.INVALID_CONFIG, "; ".join(problems))
