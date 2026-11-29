"""Shattered Pixel Dungeonホストの作業領域（隔離した保存先とログ置き場）を準備する。"""

from pathlib import Path
import shutil

from ai_game_player.spd_host_commands import data_home
from ai_game_player.spd_host_config import SpdHostConfig
from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind

MARKER_NAME = ".spd_host"
SETTINGS_RELATIVE_DIR = Path(".shatteredpixel") / "shattered-pixel-dungeon"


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
#   責務: [prepare_workspace: 作業領域を、ホストの目印つきで用意し、前回の保存先を消して、設定ファイルだけを書く。
#     目印が無く空でもないディレクトリは、利用者の別のデータの可能性があるので、何も消さずに拒否する]
#   引数: [config: work_dirとseed_codeを持つ設定] 戻り値: [なし]
#   副作用: [work_dirと目印ファイルを作り、work_dir/data以下を削除して、settings.xmlを書く。work_dirの他の場所は消さない]
#   エラー: [SpdHostFailure(INVALID_CONFIG): 目印の無い、空でないwork_dir。目印・data・logsがシンボリックリンク]
# }
def prepare_workspace(config: SpdHostConfig) -> None:
    work_dir = config.work_dir
    marker = work_dir / MARKER_NAME
    if work_dir.exists():
        if not work_dir.is_dir():
            raise SpdHostFailure(
                SpdHostFailureKind.INVALID_CONFIG,
                "work_dir exists and is not a directory",
            )
        if not marker.exists() and any(work_dir.iterdir()):
            raise SpdHostFailure(
                SpdHostFailureKind.INVALID_CONFIG,
                "work_dir is not empty and has no host marker; refusing to delete anything",
            )
    for guarded in (marker, data_home(config), work_dir / "logs"):
        if guarded.is_symlink():
            raise SpdHostFailure(
                SpdHostFailureKind.INVALID_CONFIG,
                f"{guarded.name} is a symbolic link; refusing to follow it",
            )
    work_dir.mkdir(parents=True, exist_ok=True)
    marker.write_text("managed by SpdHost\n", encoding="utf-8")
    shutil.rmtree(data_home(config), ignore_errors=True)
    path = settings_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(settings_xml_text(config), encoding="utf-8")


# {
#   責務: [log_path: ホストが起動した各プロセスのログファイルの場所を返す]
#   引数: [config: work_dirを持つ設定, name: プロセスの名前（xvfb・window_manager・game）] 戻り値: [work_dir/logs配下のパス]
# }
def log_path(config: SpdHostConfig, name: str) -> Path:
    return config.work_dir / "logs" / f"{name}.log"
