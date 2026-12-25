"""利用者がゲームごとに内容を確認して許可した表示を保存・読込する（Issue #504）。

使い方:
    python -m ai_game_player.safety_vocabulary allow --game-dir <dir> --label <表示>
    python -m ai_game_player.safety_vocabulary show --game-dir <dir>
    python -m ai_game_player.safety_vocabulary revoke --game-dir <dir> --label <表示>
    python -m ai_game_player.safety_vocabulary allow-menu --game-dir <dir> --label <文言>
    python -m ai_game_player.safety_vocabulary revoke-menu --game-dir <dir> --label <文言>
"""

import argparse
import json
import re
import sys
from pathlib import Path

from ai_game_player.atomic_json import stage_json_write
from ai_game_player.semantic_risk import SemanticRiskLexicon, approval_key

FILE_NAME = "safety_vocabulary.json"
SCHEMA = "safety-vocabulary/v1"
# 検出順の番号から作るIDは画面ごとに指す対象が変わるため、許可の根拠にできない。
UNSTABLE_ACTION_ID = re.compile(r"(bright-region|ocr)-\d+")


# {
#   "責務": "_read: 保存済みの許可を読み、形式が違えば拒否する",
#   "処理": ["ファイルが無ければ空を返し、schemaと各項目の型を確かめる"],
#   "引数": ["game_directory: ゲームディレクトリ"],
#   "戻り値": ["list[dict]: 許可の一覧"]
# }
def _read(game_directory: Path) -> list[dict[str, str]]:
    path = Path(game_directory) / FILE_NAME
    if not path.exists():
        return []
    value = json.loads(path.read_text(encoding="utf-8"))
    entries = value.get("approved") if isinstance(value, dict) else None
    if (
        not isinstance(value, dict)
        or value.get("schema") != SCHEMA
        or not isinstance(entries, list)
        or not all(
            isinstance(entry, dict)
            and isinstance(entry.get("label"), str)
            and entry["label"].strip()
            and isinstance(entry.get("action_id", ""), str)
            for entry in entries
        )
    ):
        raise ValueError(f"invalid safety vocabulary: {path}")
    return entries


# {
#   "責務": "_save: 許可の一覧を一時ファイルから置き換えて保存する",
#   "処理": ["原子的に書き込む"],
#   "引数": [
#     "game_directory: ゲームディレクトリ",
#     "entries: 許可の一覧",
#     "menu_labels: メニュー項目の宣言"
#   ],
#   "戻り値": []
# }
def _save(
    game_directory: Path, entries: list[dict[str, str]], menu_labels: list[str]
) -> None:
    staged = stage_json_write(
        Path(game_directory) / FILE_NAME,
        {"schema": SCHEMA, "approved": entries, "menu_labels": menu_labels},
    )
    try:
        staged.publish()
    finally:
        staged.discard()


# {
#   "責務": "_read_menu: 保存済みのメニュー項目の宣言を読み、形式が違えば拒否する",
#   "処理": ["ファイルが無いか項目が無ければ空を返し、文字列の一覧かを確かめる"],
#   "引数": ["game_directory: ゲームディレクトリ"],
#   "戻り値": ["list[str]: 宣言した文言"]
# }
def _read_menu(game_directory: Path) -> list[str]:
    _read(game_directory)
    path = Path(game_directory) / FILE_NAME
    if not path.exists():
        return []
    labels = json.loads(path.read_text(encoding="utf-8")).get("menu_labels", [])
    if not isinstance(labels, list) or not all(
        isinstance(label, str) and label.strip() for label in labels
    ):
        raise ValueError(f"invalid safety vocabulary: {path}")
    return labels


# {
#   "責務": "load_menu_labels: 評価器が照合するメニュー項目の集合を返す",
#   "処理": ["保存済みの宣言を正規化する"],
#   "引数": ["game_directory: ゲームディレクトリ"],
#   "戻り値": ["frozenset[str]: 正規化した文言"]
# }
def load_menu_labels(game_directory: Path) -> frozenset[str]:
    return frozenset(map(approval_key, _read_menu(game_directory)))


# {
#   "責務": "allow_menu: この文言はメニュー項目である、という利用者の宣言を保存する",
#   "処理": ["空・長すぎる文言と問いの目印を含む文言を拒否し、重複を除いて保存する"],
#   "引数": ["game_directory: ゲームディレクトリ", "label: 画面の文言"],
#   "戻り値": []
# }
def allow_menu(game_directory: Path, label: str) -> None:
    lexicon = SemanticRiskLexicon.load()
    if not approval_key(label) or lexicon.label_state(label) == "too_long":
        raise ValueError("label must not be empty or too long")
    if lexicon.is_question(label):
        raise ValueError("a question cannot be declared as a menu item")
    if approval_key(label) not in load_menu_labels(game_directory):
        labels = [*_read_menu(game_directory), label]
        _save(game_directory, _read(game_directory), labels)


# {
#   "責務": "revoke_menu: 指定したメニュー項目の宣言を取り消す",
#   "処理": ["正規化後に一致する宣言を除いて保存する"],
#   "引数": ["game_directory: ゲームディレクトリ", "label: 画面の文言"],
#   "戻り値": ["bool: 取り消した場合True"]
# }
def revoke_menu(game_directory: Path, label: str) -> bool:
    labels = _read_menu(game_directory)
    kept = [item for item in labels if approval_key(item) != approval_key(label)]
    if len(kept) == len(labels):
        return False
    _save(game_directory, _read(game_directory), kept)
    return True


# {
#   "責務": "load_approvals: 評価器が照合する許可の集合を返す",
#   "処理": ["保存済みの許可を正規化する"],
#   "引数": ["game_directory: ゲームディレクトリ"],
#   "戻り値": ["frozenset: (正規化した表示, action_idまたはNone)"]
# }
def load_approvals(game_directory: Path) -> frozenset[tuple[str, str | None]]:
    return frozenset(
        (approval_key(entry["label"]), entry.get("action_id") or None)
        for entry in _read(game_directory)
    )


# {
#   "責務": "allow: 利用者が確認した表示を許可に加える。危険・曖昧・広すぎる指定は拒否する",
#   "処理": [
#     "空・長すぎる表示、危険句、曖昧語を拒否する",
#     "要素種別だけの表示は安定したaction_idを必須にする",
#     "重複を除いて保存する"
#   ],
#   "引数": ["game_directory: ゲームディレクトリ", "label: 画面の表示", "action_id: 対象を限定する候補ID"],
#   "戻り値": []
# }
def allow(game_directory: Path, label: str, action_id: str | None = None) -> None:
    lexicon = SemanticRiskLexicon.load()
    key = approval_key(label)
    if not key:
        raise ValueError("label must not be empty")
    state = lexicon.label_state(label)
    if state in {"ambiguous", "too_long"} or lexicon.categories(
        f"{action_id or ''} {label}"
    ):
        raise ValueError("risky, ambiguous or too long labels cannot be approved")
    if key in lexicon.data["generic_labels"] and not action_id:
        raise ValueError("an element type label requires --action-id")
    if action_id and UNSTABLE_ACTION_ID.fullmatch(action_id):
        raise ValueError("this action_id changes between screens")
    entry = {"label": label, **({"action_id": action_id} if action_id else {})}
    entries = _read(game_directory)
    if (key, action_id) not in load_approvals(game_directory):
        _save(game_directory, [*entries, entry], _read_menu(game_directory))


# {
#   "責務": "revoke: 指定した許可を取り消す",
#   "処理": ["表示とaction_idが一致する許可を除いて保存する"],
#   "引数": ["game_directory: ゲームディレクトリ", "label: 画面の表示", "action_id: 候補ID"],
#   "戻り値": ["bool: 取り消した場合True"]
# }
def revoke(game_directory: Path, label: str, action_id: str | None = None) -> bool:
    entries = _read(game_directory)
    kept = [
        entry
        for entry in entries
        if (approval_key(entry["label"]), entry.get("action_id") or None)
        != (approval_key(label), action_id)
    ]
    if len(kept) == len(entries):
        return False
    _save(game_directory, kept, _read_menu(game_directory))
    return True


# {
#   "責務": "main: 利用者の明示操作で許可を表示・追加・取消する",
#   "処理": ["引数を解析して各操作を呼ぶ"],
#   "引数": ["argv: コマンド引数。省略時は実行時の引数"],
#   "戻り値": ["int: 成功は0、拒否や対象なしは1"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ai_game_player.safety_vocabulary")
    parser.add_argument(
        "command",
        choices=("show", "allow", "revoke", "allow-menu", "revoke-menu"),
    )
    parser.add_argument("--game-dir", type=Path, required=True)
    parser.add_argument("--label")
    parser.add_argument("--action-id")
    arguments = parser.parse_args(argv)
    if arguments.command == "show":
        sys.stdout.reconfigure(errors="backslashreplace")
        value = {
            "approved": _read(arguments.game_dir),
            "menu_labels": _read_menu(arguments.game_dir),
        }
        print(json.dumps(value, ensure_ascii=False))
        return 0
    if arguments.label is None:
        parser.error("--label is required")
    try:
        if arguments.command == "allow-menu":
            allow_menu(arguments.game_dir, arguments.label)
            return 0
        if arguments.command == "revoke-menu":
            return int(not revoke_menu(arguments.game_dir, arguments.label))
        if arguments.command == "allow":
            allow(arguments.game_dir, arguments.label, arguments.action_id)
            return 0
        return int(not revoke(arguments.game_dir, arguments.label, arguments.action_id))
    except ValueError as error:
        print(f"refused: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
