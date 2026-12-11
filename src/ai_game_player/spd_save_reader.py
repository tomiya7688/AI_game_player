"""SPDのセーブ（gzip圧縮のJSON）を読み取り専用で読み、型つきの値にする。ファイルを書き換えない。"""

import gzip
import io
import json
import zlib
from pathlib import Path
from typing import Any

from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_models import SpdGameState, SpdLevelState, SpdMob, SpdRunRecord

MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_COMPRESSED_BYTES = 16 * 1024 * 1024
SUPPORTED_VERSION_PREFIX = "v4."
# game.datとdepth*.datの整数のversion（Game.versionCode）。実機で読めたv4.0.3-INDEVの値だけを対応とする。
SUPPORTED_VERSION_CODES = frozenset({932})


# {
#   責務: [load_json: gzip圧縮のJSONを、解凍後の大きさを制限して読む。無効化された（1バイト以下の）ファイルは区別して通知する]
#   引数: [path: 読むファイル] 戻り値: [JSONの最上位の辞書]
#   エラー: [SpdSaveFailure: NOT_FOUND・INVALIDATED・UNREADABLE・TOO_LARGE・INVALID_FORMAT]
# }
def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_COMPRESSED_BYTES + 1)
    except FileNotFoundError as error:
        raise SpdSaveFailure(SpdSaveFailureKind.NOT_FOUND, f"{path.name} not found") from error
    except OSError as error:
        raise SpdSaveFailure(SpdSaveFailureKind.UNREADABLE, f"{path.name}: {error}") from error
    if len(raw) > MAX_COMPRESSED_BYTES:
        raise SpdSaveFailure(SpdSaveFailureKind.TOO_LARGE, f"{path.name} is too large")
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
#   責務: [_optional_text: 無ければNone、あれば文字列。nullを含む文字列以外は、無いものとして扱わず形式の誤りにする]
#   引数: [source: 辞書, key: キー, where: 説明用の場所] 戻り値: [strまたはNone] エラー: [SpdSaveFailure(INVALID_FORMAT)]
# }
def _optional_text(source: dict[str, Any], key: str, where: str) -> str | None:
    if key not in source:
        return None
    return _text(source, key, where)


# {
#   責務: [_check_version_code: game.datやdepth*.datの整数のversionが、対応する版コードか確かめる。無い・整数でない・未対応は失敗にする]
#   引数: [source: 辞書] 戻り値: [なし] エラー: [SpdSaveFailure(INVALID_FORMAT・UNSUPPORTED_VERSION)]
# }
def _check_version_code(source: dict[str, Any]) -> None:
    code = _integer(source, "version", "save")
    if code not in SUPPORTED_VERSION_CODES:
        raise SpdSaveFailure(SpdSaveFailureKind.UNSUPPORTED_VERSION, f"version code {code}")


# {
#   責務: [_check_version: rankings.datの記録の版の文字列があれば、対応する版か確かめる。無ければ確かめない（キーが無い版もあるため）]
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
    _check_version_code(data)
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


# {
#   責務: [read_level_state: depth*.datから、1つの階の地形・敵・アイテムの山の位置を読む。欠けた項目・型違いは補わず失敗にする]
#   引数: [path: depth*.datのパス] 戻り値: [SpdLevelState]
#   エラー: [SpdSaveFailure: NOT_FOUND・INVALIDATED・UNREADABLE・INVALID_FORMAT（mapの長さがwidth×heightと違う等）・UNSUPPORTED_VERSION・TOO_LARGE]
# }
def read_level_state(path: Path) -> SpdLevelState:
    level = load_json(path).get("level")
    if not isinstance(level, dict):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "level is not an object")
    _check_version_code(level)
    width = _integer(level, "width", "level")
    height = _integer(level, "height", "level")
    terrain = level.get("map")
    if (
        width <= 0
        or height <= 0
        or not isinstance(terrain, list)
        or len(terrain) != width * height
        or not all(type(cell) is int for cell in terrain)
    ):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "level.map does not match width x height")
    mobs = level.get("mobs")
    heaps = level.get("heaps")
    if not isinstance(mobs, list) or not all(isinstance(m, dict) for m in mobs):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "level.mobs is not a list of objects")
    if not isinstance(heaps, list) or not all(isinstance(h, dict) for h in heaps):
        raise SpdSaveFailure(SpdSaveFailureKind.INVALID_FORMAT, "level.heaps is not a list of objects")
    return SpdLevelState(
        width=width,
        height=height,
        terrain=tuple(terrain),
        mobs=tuple(SpdMob(_text(m, "__className", "mob"), _integer(m, "pos", "mob")) for m in mobs),
        heap_positions=tuple(_integer(h, "pos", "heap") for h in heaps),
    )
