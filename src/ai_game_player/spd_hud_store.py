"""SPDのHUDの字形を、版番号つきのJSONへ保存して読み込む。

字形は利用者のゲームの画面から作るため、保存ファイルは利用者の手元に置き、リポジトリへ入れない。
"""

import json
from pathlib import Path

from ai_game_player.atomic_json import stage_json_write
from ai_game_player.bounded_file import read_regular_file
from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind
from ai_game_player.spd_hud_glyphs import REGIONS
from ai_game_player.spd_hud_recognizer import SpdHudRecognizer

MAX_HUD_TEMPLATE_FILE_BYTES = 1_048_576
MAX_HUD_GLYPHS = 512
_FILE_FORMAT = "spd_hud_glyphs"
_FILE_VERSION = 1
_CHARACTERS = frozenset("0123456789/+")
_MAX_HEIGHT = max(y1 - y0 for _, y0, _, y1 in REGIONS.values())
_MAX_WIDTH = max(x1 - x0 for x0, _, x1, _ in REGIONS.values())


# {
#   "責務": "字形の保存ファイルの失敗を作る",
#   "処理": ["invalid_template_fileの失敗にする"],
#   "引数": {"detail": "説明"},
#   "戻り値": {"failure": "SpdHudFailure"}
# }
def _failure(detail: str) -> SpdHudFailure:
    return SpdHudFailure(SpdHudFailureKind.INVALID_TEMPLATE_FILE, detail)


# {
#   "責務": "同じ項目名が2回あるJSONを拒否する",
#   "処理": ["辞書にした件数が組の数と同じかを確かめる"],
#   "引数": {"pairs": "(項目名, 値)の一覧"},
#   "戻り値": {"result": "辞書"},
#   "エラー": ["ValueError: 項目名が重複"]
# }
def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


# {
#   "責務": "認識部が覚えた字形を保存する",
#   "処理": ["字が1つも無い・多すぎる場合は拒否する", "全件に読込側と同じ検査をかけ、不正なら何も書かずに失敗する", "一時ファイルへ書き、大きさが上限内の時だけ置き換える"],
#   "引数": {"recognizer": "学習済みの認識部", "path": "保存先"},
#   "戻り値": [],
#   "エラー": ["SpdHudFailure: invalid_template_file"]
# }
def save_hud_templates(recognizer: SpdHudRecognizer, path: Path) -> None:
    entries = recognizer.templates.entries()
    if not 0 < len(entries) <= MAX_HUD_GLYPHS:
        raise _failure(f"字形は1個以上{MAX_HUD_GLYPHS}個以下にします")
    document = {
        "format": _FILE_FORMAT,
        "version": _FILE_VERSION,
        "glyphs": [
            {
                "char": char,
                "top": top,
                "rows": ["".join(map(str, row)) for row in bits],
            }
            for char, top, bits in entries
        ],
    }
    try:
        for entry in document["glyphs"]:
            _glyph(entry)
        staged = stage_json_write(Path(path), document)
        try:
            if staged.temporary_path.stat().st_size > MAX_HUD_TEMPLATE_FILE_BYTES:
                raise _failure("保存ファイルが大きすぎます")
            staged.publish()
        finally:
            staged.discard()
    except (OSError, TypeError, ValueError) as error:
        raise _failure(f"保存できません: {type(error).__name__}") from error


# {
#   "責務": "保存ファイルの1字を検査して、(文字, 上端, 形)にする",
#   "処理": ["項目名、文字、行の長さと内容、HUDの領域に収まる大きさを確かめる"],
#   "引数": {"entry": "JSONの1件"},
#   "戻り値": {"glyph": "(文字, 上端, 形)"},
#   "エラー": ["ValueError・TypeError: 形式の誤り"]
# }
def _glyph(entry: object) -> tuple[str, int, tuple[tuple[int, ...], ...]]:
    if not isinstance(entry, dict) or set(entry) != {"char", "top", "rows"}:
        raise ValueError("unexpected glyph fields")
    char, top, rows = entry["char"], entry["top"], entry["rows"]
    if char not in _CHARACTERS or type(top) is not int:
        raise ValueError("unexpected character or top")
    if not isinstance(rows, list) or not rows or not 0 <= top <= _MAX_HEIGHT - len(rows):
        raise ValueError("unexpected height")
    if not all(isinstance(row, str) and set(row) <= {"0", "1"} for row in rows):
        raise ValueError("unexpected row")
    width = len(rows[0])
    if not 0 < width <= _MAX_WIDTH or any(len(row) != width for row in rows):
        raise ValueError("unexpected width")
    return char, top, tuple(tuple(int(bit) for bit in row) for row in rows)


# {
#   "責務": "保存ファイルを読み、字形を覚えた認識部を作る。一部だけは読まない",
#   "処理": ["上限つきで通常ファイルを読む", "重複キー・形式・版・件数を確かめる", "全件を検査してから採用する"],
#   "引数": {"path": "保存ファイル"},
#   "戻り値": {"recognizer": "SpdHudRecognizer"},
#   "エラー": ["SpdHudFailure: invalid_template_file"]
# }
def load_hud_templates(path: Path) -> SpdHudRecognizer:
    try:
        payload = read_regular_file(Path(path), max_bytes=MAX_HUD_TEMPLATE_FILE_BYTES)
        data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
        if (
            not isinstance(data, dict)
            or set(data) != {"format", "version", "glyphs"}
            or data["format"] != _FILE_FORMAT
            or type(data["version"]) is not int
            or data["version"] != _FILE_VERSION
            or not isinstance(data["glyphs"], list)
            or not 0 < len(data["glyphs"]) <= MAX_HUD_GLYPHS
        ):
            raise ValueError("unexpected format, version or glyph count")
        glyphs = [_glyph(entry) for entry in data["glyphs"]]
    except (OSError, TypeError, ValueError, RecursionError) as error:
        raise _failure(f"保存ファイルを読めません: {type(error).__name__}") from error
    recognizer = SpdHudRecognizer()
    for char, top, bits in glyphs:
        recognizer.templates.add(char, top, bits)
    return recognizer
