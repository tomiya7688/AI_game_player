"""SPDのセーブ（gzip圧縮のJSON）を読み取り専用で読み、型つきの値にする。ファイルを書き換えない。"""

import gzip
import io
import json
import zlib
from pathlib import Path
from typing import Any

from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_models import SpdGameState, SpdRunRecord

MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_COMPRESSED_BYTES = 16 * 1024 * 1024
SUPPORTED_VERSION_PREFIX = "v4."


# {
#   責務: [load_json: gzip圧縮のJSONを、解凍後の大きさを制限して読む。無効化された（1バイト以下の）ファイルは区別して通知する]
#   引数: [path: 読むファイル] 戻り値: [JSONの最上位の辞書]
#   エラー: [SpdSaveFailure: NOT_FOUND・INVALIDATED・UNREADABLE・TOO_LARGE・INVALID_FORMAT]
# }
def load_json(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_COMPRESSED_BYTES:
            raise SpdSaveFailure(SpdSaveFailureKind.TOO_LARGE, f"{path.name} is too large")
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
    except (OSError, EOFError, zlib.error) as error:
        raise SpdSaveFailure(SpdSaveFailureKind.UNREADABLE, f"{path.name} is not valid gzip: {error}") from error
    if len(text) > MAX_DECOMPRESSED_BYTES:
        raise SpdSaveFailure(SpdSaveFailureKind.TOO_LARGE, f"{path.name} is too large")
    try:
        value = json.loads(text.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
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
#   責務: [_optional_text: 無ければNone、あれば文字列。文字列以外は、無いものとして扱わず形式の誤りにする]
#   引数: [source: 辞書, key: キー, where: 説明用の場所] 戻り値: [strまたはNone] エラー: [SpdSaveFailure(INVALID_FORMAT)]
# }
def _optional_text(source: dict[str, Any], key: str, where: str) -> str | None:
    if key not in source or source[key] is None:
        return None
    return _text(source, key, where)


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
#   責務: [read_latest_record: rankings.datのうち、直近の対局の記録を読む。recordsはスコア順に並ぶため（Rankings.javaでsortされる）、
#     末尾ではなく、直近の記録の添字を示すlatestで選ぶ。日課（daily）の記録はrecordsに入らない]
#   引数: [path: rankings.datのパス] 戻り値: [SpdRunRecord]
#   エラー: [SpdSaveFailure: NOT_FOUND（まだ終わっていない可能性）・UNREADABLE・INVALID_FORMAT（記録が空、latestが無い・範囲外、必須項目の欠け）・UNSUPPORTED_VERSION]
# }
def read_latest_record(path: Path) -> SpdRunRecord:
    data = load_json(path)
    records = data.get("records")
    if not isinstance(records, list) or not records:
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "records has no usable entry")
    latest = _integer(data, "latest", "rankings")
    if not 0 <= latest < len(records) or not isinstance(records[latest], dict):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "latest does not point to a record")
    record = records[latest]
    _check_version(record)
    win = record.get("win")
    if type(win) is not bool:
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "record.win is not a boolean")
    return SpdRunRecord(
        win=win,
        depth=_integer(record, "depth", "record"),
        level=_integer(record, "level", "record"),
        score=_integer(record, "score", "record"),
        cause=_optional_text(record, "cause", "record"),
        custom_seed=_optional_text(record, "custom_seed", "record"),
        hero_class=_text(record, "class", "record"),
        version=_text(record, "version", "record"),
    )
