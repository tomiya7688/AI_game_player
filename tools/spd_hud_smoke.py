"""SPDのHUD認識の実機スモーク（CIでは実機を使わない）。実機で撮った画面（NNN.png）と正解（NNN.json）の組を1組除き評価し、結果をJSONで出す。

正解のJSONは、セーブから読んだ値: {"depth": 1, "hp": 20, "ht": 20, "level": 1, "experience": 0}。
使い方: python tools/spd_hud_smoke.py <組のあるディレクトリ> [--output result.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ai_game_player.spd_hud_image import decode_png
from ai_game_player.spd_hud_recognizer import SpdHudRecognizer
from ai_game_player.spd_save_models import SpdGameState

FIELDS = ("hp", "ht", "depth", "experience")


# {
#   責務: [load_pairs: ディレクトリの NNN.png と NNN.json の組を、名前順に読む]
#   引数: [directory: 組のあるディレクトリ] 戻り値: [list[tuple[str, 画素, SpdGameState]]]
#   エラー: [FileNotFoundError: pngに対応するjsonが無い, KeyError: jsonに必要な項目が無い, SpdHudFailure: PNGが読めない・1280×720でない]
# }
def load_pairs(directory: Path) -> list[tuple[str, object, SpdGameState]]:
    pairs = []
    for png in sorted(directory.glob("*.png")):
        truth = json.loads(png.with_suffix(".json").read_text(encoding="utf-8"))
        state = SpdGameState(
            0,
            truth["depth"],
            0,
            False,
            "",
            truth["hp"],
            truth["ht"],
            truth["level"],
            truth["experience"],
            0,
            0,
            0,
        )
        pairs.append((png.name, decode_png(png.read_bytes()), state))
    return pairs


# {
#   責務: [evaluate: 1組ずつ除いて残りで学習し、除いた1組を読んで正解と照合する。読めない項目は「棄却」、値が違えば「誤読」]
#   引数: [pairs: load_pairsの結果] 戻り値: [dict: 項目ごとの 正読・誤読・棄却の件数と、誤読の一覧]
# }
def evaluate(pairs: list[tuple[str, object, SpdGameState]]) -> dict[str, object]:
    counts = {
        field: {"correct": 0, "wrong": 0, "rejected": 0, "skipped": 0}
        for field in FIELDS
    }
    wrong: list[dict[str, object]] = []
    for index, (name, pixels, state) in enumerate(pairs):
        recognizer = SpdHudRecognizer()
        for other, (_, other_pixels, other_state) in enumerate(pairs):
            if other != index:
                recognizer.learn(other_pixels, other_state)  # type: ignore[arg-type]
        values = recognizer.recognize(pixels, 0.0).values  # type: ignore[arg-type]
        expected = {
            "hp": state.hp,
            "ht": state.ht,
            "depth": state.depth,
            "experience": state.experience,
        }
        for field in FIELDS:
            if field == "experience" and state.level != 1:
                counts[field]["skipped"] += 1  # 経験値の最大はレベル1しか測っていない
            elif field not in values:
                counts[field]["rejected"] += 1
            elif values[field] == expected[field]:
                counts[field]["correct"] += 1
            else:
                counts[field]["wrong"] += 1
                wrong.append(
                    {
                        "file": name,
                        "field": field,
                        "expected": expected[field],
                        "read": values[field],
                    }
                )
    # 合格は、組が1組以上あり、誤読が0件で、hp・ht・depthが各1件以上正しく読めること（組0件や全棄却を素通りさせない）
    read_any = all(
        counts[field]["correct"] for field in ("hp", "ht", "depth")
    )  # 主要3項目は1件以上読めること
    return {
        "pairs": len(pairs),
        "fields": counts,
        "wrong": wrong,
        "ok": bool(pairs) and not wrong and read_any,
    }


# {
#   責務: [main: 組を読み、評価を標準出力（と指定のファイル）へJSONで出す。誤読があれば終了コード1]
#   引数: [argv: コマンド行] 戻り値: [int: 終了コード]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    result = evaluate(load_pairs(args.directory))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
