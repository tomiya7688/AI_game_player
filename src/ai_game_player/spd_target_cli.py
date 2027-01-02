"""対象のテンプレートを覚えて保存し、画面の中の位置を調べる起動口。画面の取得も入力もしない。

テンプレートはゲームの画面の一部なので、保存ファイルは利用者の手元に置き、リポジトリへ入れない。
"""

import argparse
import dataclasses
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import NoReturn

from ai_game_player.bounded_file import read_regular_file
from ai_game_player.spd_adapter import MAX_PNG_BYTES
from ai_game_player.spd_hud_failure import SpdHudFailure
from ai_game_player.spd_hud_glyphs import Pixels
from ai_game_player.spd_hud_image import decode_png
from ai_game_player.spd_target_finder import (
    SpdTargetFailure,
    SpdTargetFailureKind,
    SpdTargetFinder,
)


# {
#   "責務": {"_Parser": "引数の誤りを、終了せずに型つきの失敗にする"},
#   "フィールド": {}
# }
class _Parser(argparse.ArgumentParser):
    # {
    #   "責務": {"error": "引数の誤りを失敗として送出する"},
    #   "処理": ["invalid_configの失敗にする"],
    #   "引数": {"message": "argparseの説明"},
    #   "戻り値": [],
    #   "エラー": {"SpdTargetFailure": "invalid_config"}
    # }
    def error(self, message: str) -> NoReturn:
        raise SpdTargetFailure(SpdTargetFailureKind.INVALID_CONFIG, message)


# {
#   "責務": {"_rect": "x,y,幅,高さの文字列を4つの整数にする"},
#   "処理": ["カンマで分けて整数にし、4個かを確かめる"],
#   "引数": {"text": "矩形の指定"},
#   "戻り値": {"rect": "(x, y, 幅, 高さ)"},
#   "エラー": {"ValueError": "形が不正"}
# }
def _rect(text: str) -> tuple[int, int, int, int]:
    x, y, width, height = (int(part) for part in text.split(","))
    return x, y, width, height


# {
#   "責務": {"_parse": "起動口の引数を解析する"},
#   "処理": ["learnとfindの共通引数を定義し、learnには矩形を足す"],
#   "引数": {"argv": "引数の一覧（Noneは実行時の引数）"},
#   "戻り値": {"args": "解析結果"},
#   "エラー": {"SpdTargetFailure": "invalid_config"}
# }
def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _Parser(
        prog="python -m ai_game_player.spd_target_cli",
        description="画面の対象を覚えて探します。",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("learn", "find"):
        sub = commands.add_parser(command)
        sub.add_argument(
            "--templates", required=True, type=Path, help="テンプレートの保存ファイル"
        )
        sub.add_argument("--screen", required=True, type=Path, help="画面のPNG")
        sub.add_argument("--name", required=True, help="対象名")
        if command == "learn":
            sub.add_argument("--rect", required=True, type=_rect, help="x,y,幅,高さ")
    return parser.parse_args(argv)


# {
#   "責務": {"_read_screen": "画面のPNGを上限つきで読んで復号する"},
#   "処理": ["通常ファイルを上限まで読み、復号の関数へ渡す"],
#   "引数": {"path": "PNGの場所", "decode": "復号の関数"},
#   "戻り値": {"pixels": "画面の画素"},
#   "エラー": {"SpdTargetFailure": "file_error", "SpdHudFailure": "復号の失敗"}
# }
def _read_screen(path: Path, decode: Callable[[bytes], Pixels]) -> Pixels:
    try:
        png = read_regular_file(path, max_bytes=MAX_PNG_BYTES)
    except (OSError, ValueError) as error:
        raise SpdTargetFailure(
            SpdTargetFailureKind.FILE_ERROR,
            f"画面を読み込めません: {type(error).__name__}",
        ) from error
    return decode(png)


# {
#   "責務": {"main": "learnかfindを実行する"},
#   "処理": ["learnは保存ファイルがあれば読み、1件を覚えて保存する", "findは候補をJSONで標準出力へ出す", "失敗は種類の名前を標準エラーへ出す"],
#   "引数": {"argv": "引数の一覧", "decode": "PNGの復号の関数"},
#   "戻り値": {"code": "成功は0、失敗は1"}
# }
def main(
    argv: Sequence[str] | None = None, decode: Callable[[bytes], Pixels] = decode_png
) -> int:
    try:
        args = _parse(argv)
        if args.command == "learn":
            # 壊れた保存ファイルは上書きしないよう、存在するなら必ず読めることを先に確かめる
            exists = os.path.lexists(args.templates)
            finder = (
                SpdTargetFinder.load(args.templates) if exists else SpdTargetFinder()
            )
            finder.learn(args.name, _read_screen(args.screen, decode), *args.rect)
            finder.save(args.templates)
        else:
            finder = SpdTargetFinder.load(args.templates)
            candidates = finder.find(_read_screen(args.screen, decode), args.name)
            print(json.dumps([dataclasses.asdict(c) for c in candidates]))
    except (SpdTargetFailure, SpdHudFailure) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
