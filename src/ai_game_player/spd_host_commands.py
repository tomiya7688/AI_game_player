"""Shattered Pixel Dungeonホストが起動する外部コマンドと環境変数を、副作用なしに組み立てる。"""

from collections.abc import Mapping
from pathlib import Path

from ai_game_player.spd_host_config import SpdHostConfig

SETTINGS_RELATIVE_DIR = Path(".shatteredpixel") / "shattered-pixel-dungeon"


# {
#   責務: [xvfb_command: 仮想ディスプレイXvfbの起動コマンドを返す]
#   引数: [config: displayと画面の大きさを持つ設定] 戻り値: [コマンドのtuple。シェルを介さず実行する]
# }
def xvfb_command(config: SpdHostConfig) -> tuple[str, ...]:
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


# {
#   責務: [data_home: XDG_DATA_HOME に使う、隔離した保存先の親ディレクトリを返す]
#   引数: [config: work_dirを持つ設定] 戻り値: [work_dir配下のdataディレクトリ]
# }
def data_home(config: SpdHostConfig) -> Path:
    return config.work_dir / "data"


# {
#   責務: [settings_path: ゲームが読む設定ファイルの場所を返す。保存先はXDG_DATA_HOMEで隔離される]
#   引数: [config: 設定] 戻り値: [settings.xmlのパス]
# }
def settings_path(config: SpdHostConfig) -> Path:
    return data_home(config) / SETTINGS_RELATIVE_DIR / "settings.xml"


# {
#   責務: [settings_xml_text: ホストが決める設定だけを持つsettings.xmlの本文を返す。
#     introを偽にするのは、チュートリアル中は空腹が進まず、勝敗の検証ができないため。
#     version等の他のキーは書かず、ゲームが初回起動の流れで補う]
#   引数: [config: seed_codeを持つ設定。書式は設定の検査で保証済み] 戻り値: [XMLの文字列]
# }
def settings_xml_text(config: SpdHostConfig) -> str:
    entries = []
    if config.seed_code is not None:
        entries.append(f'<entry key="custom_seed">{config.seed_code}</entry>')
    entries.append('<entry key="intro">false</entry>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">\n'
        "<properties>\n" + "\n".join(entries) + "\n</properties>\n"
    )


# {
#   責務: [host_environment: 子プロセスの環境変数を、親の環境の写しに、displayと隔離した保存先を足して作る]
#   引数: [base_env: 親の環境変数（変更しない）, config: 設定] 戻り値: [新しい辞書。DISPLAYとXDG_DATA_HOMEを上書きする]
# }
def host_environment(
    base_env: Mapping[str, str], config: SpdHostConfig
) -> dict[str, str]:
    env = dict(base_env)
    env["DISPLAY"] = config.display
    env["XDG_DATA_HOME"] = str(data_home(config))
    return env
