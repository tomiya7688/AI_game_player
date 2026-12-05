"""Shattered Pixel Dungeonホストが起動する外部コマンドと環境変数を、副作用なしに組み立てる。"""

from collections.abc import Mapping
from pathlib import Path

from ai_game_player.spd_host_config import AUTO_DISPLAY, SpdHostConfig
from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind


# {
#   責務: [_require_resolved_display: displayが"auto"のままなら、使えないコマンド・環境を作らないよう拒否する]
#   処理: ["auto"はSpdHost.start()が空きdisplayへ確定する。確定前の設定がここへ渡されたら失敗にする]
#   引数: [config: 設定] 戻り値: [なし]
#   エラー: [SpdHostFailure(INVALID_CONFIG): displayが"auto"のまま]
# }
def _require_resolved_display(config: SpdHostConfig) -> None:
    if config.display == AUTO_DISPLAY:
        raise SpdHostFailure(
            SpdHostFailureKind.INVALID_CONFIG,
            'display "auto" must be resolved by SpdHost.start() first',
        )


# {
#   責務: [xvfb_command: 仮想ディスプレイXvfbの起動コマンドを返す]
#   引数: [config: displayと画面の大きさを持つ設定] 戻り値: [コマンドのtuple。シェルを介さず実行する]
#   エラー: [SpdHostFailure(INVALID_CONFIG): displayが"auto"のまま]
# }
def xvfb_command(config: SpdHostConfig) -> tuple[str, ...]:
    _require_resolved_display(config)
    return (
        "Xvfb",
        config.display,
        "-screen",
        "0",
        f"{config.width}x{config.height}x24",
    )


# {
#   責務: [window_manager_command: キー入力にフォーカスを与えるウィンドウマネージャの起動コマンドを返す]
#   引数: [config: 設定（現在は使わない。将来の差し替えのため受け取る）] 戻り値: [コマンドのtuple]
# }
def window_manager_command(config: SpdHostConfig) -> tuple[str, ...]:
    return ("openbox",)


# {
#   責務: [game_command: 利用者が用意したSPDのINDEV版（:desktop:debug）の起動コマンドを返す。
#     INDEV版を使う理由は、カスタムシードが勝利バッジ無しで使えるのがこの版だけのため]
#   引数: [config: SPDのチェックアウトの場所を持つ設定] 戻り値: [コマンドのtuple]
# }
def game_command(config: SpdHostConfig) -> tuple[str, ...]:
    return (
        str(config.spd_root / "gradlew"),
        "--no-daemon",
        "--console=plain",
        ":desktop:debug",
    )


# 「このチェックアウトで、ゲームが一度は描画まで起動できた」ことを残す目印のファイル（SPDのチェックアウトの中の、ビルド出力の下）。
# ビルドの出力の有無では、途中で失敗・中断したビルドを見分けられないため、ホスト自身が成功を記録する。ビルド出力を消せば目印も消える
BUILD_MARKER_PARTS = ("desktop", "build", "spd_host_ready")


# {
#   責務: [spd_is_built: このチェックアウトで、ゲームが一度は描画まで起動できたか（初回ビルドが済んだか）を返す。ホストが残した目印のファイルの有無で決める]
#   引数: [config: SPDのチェックアウトの場所を持つ設定] 戻り値: [bool]
# }
def spd_is_built(config: SpdHostConfig) -> bool:
    return Path(config.spd_root, *BUILD_MARKER_PARTS).is_file()


# {
#   責務: [mark_spd_built: ゲームが描画まで起動できた印を残す。ビルド出力のディレクトリが無い（ビルドが別の場所・存在しない）時は何もしない]
#   副作用: [ビルド出力の下に目印のファイルを作る。書けなくても起動は成功のまま（次回も長く待つだけ）]
#   引数: [config: SPDのチェックアウトの場所を持つ設定] 戻り値: [bool: 印を残せたか]
# }
def mark_spd_built(config: SpdHostConfig) -> bool:
    marker = Path(config.spd_root, *BUILD_MARKER_PARTS)
    if not marker.parent.is_dir():
        return False
    try:
        marker.write_text("ready\n", encoding="utf-8")
    except OSError:
        return False
    return True


# {
#   責務: [data_home: XDG_DATA_HOME に使う、隔離した保存先の親ディレクトリを返す]
#   引数: [config: work_dirを持つ設定] 戻り値: [work_dir配下のdataディレクトリ]
# }
def data_home(config: SpdHostConfig) -> Path:
    return config.work_dir / "data"


# {
#   責務: [host_environment: 子プロセスの環境変数を、親の環境の写しに、displayと隔離した保存先を足して作る]
#   引数: [base_env: 親の環境変数（変更しない）, config: 設定] 戻り値: [新しい辞書。DISPLAYとXDG_DATA_HOMEを上書きする]
#   エラー: [SpdHostFailure(INVALID_CONFIG): displayが"auto"のまま]
# }
def host_environment(
    base_env: Mapping[str, str], config: SpdHostConfig
) -> dict[str, str]:
    _require_resolved_display(config)
    env = dict(base_env)
    env["DISPLAY"] = config.display
    env["XDG_DATA_HOME"] = str(data_home(config))
    return env
