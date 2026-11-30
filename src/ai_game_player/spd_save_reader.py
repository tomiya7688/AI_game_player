"""SPDのセーブ（gzip圧縮のJSON）を読み取り専用で読み、型つきの値にする。ファイルを書き換えない。"""

import gzip
import io
import json
from pathlib import Path
from typing import Any

from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_models import SpdGameState, SpdRunRecord

MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
SUPPORTED_VERSION_PREFIX = "v4."


# {
#   責務: [load_json: gzip圧縮のJSONを、解凍後の大きさを制限して読む。無効化された（1バイト以下の）ファイルは区別して通知する]
#   引数: [path: 読むファイル] 戻り値: [JSONの最上位の辞書]
#   エラー: [SpdSaveFailure: NOT_FOUND・INVALIDATED・UNREADABLE・TOO_LARGE・INVALID_FORMAT]
# }
def load_json(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError as error:
        raise SpdSaveFailure(SpdSaveFailureKind.NOT_FOUND, f"{path.name} not found") from error
    except OSError as error:
        raise SpdSaveFailure(SpdSaveFailureKind.UNREADABLE, f"{path.name}: {error}") from error
    if len(raw) <= 1:
        raise SpdSaveFailure(SpdSaveFailureKind.INVALIDATED, f"{path.name} is {len(raw)} byte(s)")
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            text = stream.read(MAX_DECOMPRESSED_BYTES + 1)
    except (OSError, EOFError) as error:
        raise SpdSaveFailure(SpdSaveFailureKind.UNREADABLE, f"{path.name} is not valid gzip: {error}") from error
    if len(text) > MAX_DECOMPRESSED_BYTES:
        raise SpdSaveFailure(SpdSaveFailureKind.TOO_LARGE, f"{path.name} is too large")
    try:
        value = json.loads(text.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise SpdSaveFailure(SpdSaveFailureKind.UNREADABLE, f"{path.name} is not valid JSON") from error
    if not isinstance(value, dict):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, f"{path.name} is not an object")
    return value


# {
#   責務: [_integer: 真の整数だけを返す。真偽値・小数・文字列・欠落は、補わず形式の誤りにする]
#   引数: [source: 辞書, key: キー, where: 説明用の場所] 戻り値: [int] エラー: [SpdSaveFailure(INVALID_FORMAT)]
# }
def _integer(source: dict[str, Any], key: str, where: str) -> int:
    value = source.get(key)
    if type(value) is not int:
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, f"{where}.{key} is not an integer")
    return value


# {
#   責務: [_text: 文字列だけを返す。欠落・他の型は形式の誤りにする]
#   引数: [source: 辞書, key: キー, where: 説明用の場所] 戻り値: [str] エラー: [SpdSaveFailure(INVALID_FORMAT)]
# }
def _text(source: dict[str, Any], key: str, where: str) -> str:
    value = source.get(key)
    if not isinstance(value, str):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, f"{where}.{key} is not a string")
    return value


# {
#   責務: [_check_version: 版の文字列があれば、対応する版か確かめる。無ければ確かめない（キーが無い版もあるため）]
#   引数: [source: 辞書] 戻り値: [なし] エラー: [SpdSaveFailure(UNSUPPORTED_VERSION)]
# }
def _check_version(source: dict[str, Any]) -> None:
    version = source.get("version")
    if isinstance(version, str) and not version.startswith(SUPPORTED_VERSION_PREFIX):
        raise SpdSaveFailure(SpdSaveFailureKind.UNSUPPORTED_VERSION, f"version {version[:20]!r}")


# {
#   責務: [read_game_state: game.datからゲームの状態を読む。欠けた項目は補わず、形式の誤りとして通知する]
#   引数: [path: game.datのパス] 戻り値: [SpdGameState]
#   エラー: [SpdSaveFailure: NOT_FOUND・INVALIDATED（死亡後など）・UNREADABLE・INVALID_FORMAT・UNSUPPORTED_VERSION・TOO_LARGE]
# }
def read_game_state(path: Path) -> SpdGameState:
    data = load_json(path)
    _check_version(data)
    hero = data.get("hero")
    if not isinstance(hero, dict):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "hero is not an object")
    inventory = hero.get("inventory")
    if not isinstance(inventory, list):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "hero.inventory is not a list")
    amulet = data.get("amuletObtained")
    if type(amulet) is not bool:
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "amuletObtained is not a boolean")
    return SpdGameState(
        seed=_integer(data, "seed", "game"),
        depth=_integer(data, "depth", "game"),
        score=_integer(data, "score", "game"),
        amulet_obtained=amulet,
        hero_class=_text(hero, "class", "hero"),
        hp=_integer(hero, "HP", "hero"),
        ht=_integer(hero, "HT", "hero"),
        level=_integer(hero, "lvl", "hero"),
        experience=_integer(hero, "exp", "hero"),
        strength=_integer(hero, "STR", "hero"),
        position=_integer(hero, "pos", "hero"),
        inventory_size=len(inventory),
    )


# {
#   責務: [read_latest_record: rankings.datの記録のうち、最後の1件（直近の対局）を読む。記録が無ければ、対局は終わっていない]
#   引数: [path: rankings.datのパス] 戻り値: [SpdRunRecord]
#   エラー: [SpdSaveFailure: NOT_FOUND（まだ終わっていない可能性）・UNREADABLE・INVALID_FORMAT（記録が空を含む）・UNSUPPORTED_VERSION]
# }
def read_latest_record(path: Path) -> SpdRunRecord:
    data = load_json(path)
    records = data.get("records")
    if not isinstance(records, list) or not records or not isinstance(records[-1], dict):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "records has no usable entry")
    record = records[-1]
    _check_version(record)
    win = record.get("win")
    if type(win) is not bool:
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "record.win is not a boolean")
    custom_seed = record.get("custom_seed", "")
    return SpdRunRecord(
        win=win,
        depth=_integer(record, "depth", "record"),
        level=_integer(record, "level", "record"),
        score=_integer(record, "score", "record"),
        cause=_text(record, "cause", "record") if "cause" in record else "",
        custom_seed=custom_seed if isinstance(custom_seed, str) else "",
        hero_class=_text(record, "class", "record"),
        version=_text(record, "version", "record"),
    )
