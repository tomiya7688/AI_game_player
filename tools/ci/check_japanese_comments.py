"""PR差分で追加・変更されたPython宣言のコメントが日本語JSON風コメントか検査する。

判定ルール（正本: E:/projects/Json-like-comment-outs/docs/jp/SPECIFICATION.md）:
- 対象は base...head の差分で「追加された行」にある class / def の宣言行（既存宣言は対象外）。
- 宣言（デコレータがあればその先頭）の直前に、空行を挟まない連続した `#` 行を置き、
  `# ` を除いた本文が有効なJSONオブジェクトであること。
- 必須キー: クラスは 責務・フィールド、関数/メソッドは 責務・処理・引数・戻り値（戻り値なしは []）。
- コメント本文にひらがな・カタカナ・漢字が含まれること。
- 追加された通常の `#` コメントも、英字を含む場合は日本語を含むこと（noqa等の機械用指示を除く）。
除外規則:
- dunderメソッド（__init__ など）。
- 関数内に入れ子になった関数・クラス（内部の処理単位は通常コメントで書く）。
- テストファイル（test_*.py / *_test.py / conftest.py / tests/ 配下）の test* 関数と Test* クラス。
- @property で本体が return 1文だけの自明なgetter。
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass

JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
# 機械用の指示コメント（日本語を要求しない）
PRAGMA = re.compile(
    r"^#\s*(?:!|-\*-|noqa|type:|pylint:|fmt:|ruff:|pragma|mypy:|isort:|nosec|"
    r"pyright:|region|endregion|coding[:=])",
    re.IGNORECASE,
)
CLASS_KEYS = ("責務", "フィールド")
FUNC_KEYS = ("責務", "処理", "引数", "戻り値")


# {
#   "責務": {"Violation": "検査違反1件の場所と理由を保持する"},
#   "フィールド": {"path": "ファイルパス", "line": "行番号", "reason": "違反理由"}
# }
@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    reason: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.reason}"


# {
#   "責務": {"parse_added_lines": "unified=0のgit diff出力から、ファイルごとの追加行番号を集める"},
#   "処理": ["+++行でファイル名を更新する", "@@行から追加行の範囲を展開する"],
#   "引数": {"diff_text": "git diff --unified=0 の出力文字列"},
#   "戻り値": {"added": "パスから追加行番号集合への辞書"}
# }
def parse_added_lines(diff_text: str) -> dict[str, set[int]]:
    added: dict[str, set[int]] = {}
    current: str | None = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = target[2:] if target.startswith("b/") else None
            if current is not None:
                added.setdefault(current, set())
            continue
        match = HUNK.match(line)
        if match and current is not None:
            start = int(match.group(1))
            count = 1 if match.group(2) is None else int(match.group(2))
            added[current].update(range(start, start + count))
    return added


# {
#   "責務": {"is_test_file": "パスがテストファイルかを判定する"},
#   "処理": ["パス区切りを正規化する", "ファイル名とディレクトリで判定する"],
#   "引数": {"path": "リポジトリ相対パス"},
#   "戻り値": {"result": "テストファイルならTrue"}
# }
def is_test_file(path: str) -> bool:
    norm = path.replace("\\", "/")
    name = norm.rsplit("/", 1)[-1]
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or name == "conftest.py"
        or norm.startswith("tests/")
        or "/tests/" in norm
    )


# {
#   "責務": {"_comment_block": "宣言直前の連続した#行を集める"},
#   "処理": ["宣言の直前行から上へ#行が続く間さかのぼる", "行番号と本文を返す"],
#   "引数": {"lines": "ソース行のリスト", "start": "宣言（デコレータ含む）先頭の1始まりの行番号"},
#   "戻り値": {"block": "(行番号, 行文字列)のリスト。上から順"}
# }
def _comment_block(lines: list[str], start: int) -> list[tuple[int, str]]:
    block: list[tuple[int, str]] = []
    idx = start - 2  # 宣言の1行上（0始まり）
    while idx >= 0 and lines[idx].strip().startswith("#"):
        block.append((idx + 1, lines[idx].strip()))
        idx -= 1
    block.reverse()
    return block


# {
#   "責務": {"_check_block": "JSON風コメントの書式・必須キー・日本語を検査する"},
#   "処理": ["#を除いてJSONとして読む", "必須キーの有無を調べる", "日本語を含むか調べる"],
#   "引数": {
#     "path": "ファイルパス",
#     "decl_line": "宣言の行番号",
#     "name": "宣言名",
#     "is_class": "クラスならTrue",
#     "block": "宣言直前のコメント行"
#   },
#   "戻り値": {"violations": "違反のリスト"}
# }
def _check_block(
    path: str,
    decl_line: int,
    name: str,
    is_class: bool,
    block: list[tuple[int, str]],
) -> list[Violation]:
    kind = "クラス" if is_class else "関数"
    if not block:
        return [
            Violation(
                path,
                decl_line,
                f"{kind} {name}: 直前に日本語JSON風コメントがありません",
            )
        ]
    body = "\n".join(re.sub(r"^#\s?", "", text) for _, text in block)
    try:
        data = json.loads(body)
    except ValueError as exc:
        return [
            Violation(
                path,
                block[0][0],
                f"{kind} {name}: コメントが有効なJSONではありません ({exc})",
            )
        ]
    if not isinstance(data, dict):
        return [
            Violation(
                path,
                block[0][0],
                f"{kind} {name}: コメントがJSONオブジェクトではありません",
            )
        ]
    out: list[Violation] = []
    required = CLASS_KEYS if is_class else FUNC_KEYS
    missing = [key for key in required if key not in data]
    if missing:
        out.append(
            Violation(
                path, block[0][0], f"{kind} {name}: 必須キー不足 {', '.join(missing)}"
            )
        )
    # キー名ではなく責務の説明文に日本語があるかを見る
    duty = json.dumps(data.get("責務", ""), ensure_ascii=False)
    if not JAPANESE.search(duty):
        out.append(
            Violation(path, block[0][0], f"{kind} {name}: コメントに日本語がありません")
        )
    return out


# {
#   "責務": {"_is_trivial_property": "@propertyで本体がreturn1文の自明なgetterか判定する"},
#   "処理": ["関数ノードか確認する", "デコレータにpropertyがあるか見る", "本体がReturn1文か見る"],
#   "引数": {"node": "astノード"},
#   "戻り値": {"result": "自明getterならTrue"}
# }
def _is_trivial_property(node: ast.AST) -> bool:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    has_property = any(
        isinstance(d, ast.Name) and d.id == "property" for d in node.decorator_list
    )
    return has_property and len(node.body) == 1 and isinstance(node.body[0], ast.Return)


# {
#   "責務": {"_declarations": "入れ子でない class/def をastから列挙する"},
#   "処理": ["モジュール直下とクラス直下を再帰的にたどる", "関数内部は降りない"],
#   "引数": {"tree": "モジュールのast"},
#   "戻り値": {"nodes": "宣言ノードのリスト"}
# }
def _declarations(tree: ast.AST) -> list[ast.AST]:
    found: list[ast.AST] = []

    def visit(parent: ast.AST) -> None:
        for child in ast.iter_child_nodes(parent):
            if isinstance(child, ast.ClassDef):
                found.append(child)
                visit(child)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append(child)  # 関数内部には降りない
            elif isinstance(child, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                visit(child)

    visit(tree)
    return found


# {
#   "責務": {"check_source": "1ファイルのソースについて、追加行にある宣言とコメントを検査する"},
#   "処理": [
#     "astで宣言を列挙する",
#     "除外規則を適用する",
#     "宣言行が追加行なら直前コメントを検査する",
#     "追加された通常コメントの日本語を検査する"
#   ],
#   "引数": {"path": "リポジトリ相対パス", "source": "ファイル全文", "added": "追加行番号の集合"},
#   "戻り値": {"violations": "違反のリスト"}
# }
def check_source(path: str, source: str, added: set[int]) -> list[Violation]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [Violation(path, exc.lineno or 1, "構文エラーのため検査できません")]
    lines = source.splitlines()
    test_file = is_test_file(path)
    out: list[Violation] = []
    block_lines: set[int] = set()
    for node in _declarations(tree):
        is_class = isinstance(node, ast.ClassDef)
        decorators = [d.lineno for d in node.decorator_list]  # type: ignore[attr-defined]
        start = min([node.lineno, *decorators])  # type: ignore[attr-defined]
        block = _comment_block(lines, start)
        block_lines.update(num for num, _ in block)
        if node.lineno not in added:  # type: ignore[attr-defined]
            continue
        name = node.name  # type: ignore[attr-defined]
        if name.startswith("__") and name.endswith("__"):
            continue
        if test_file and (name.startswith("test") or name.startswith("Test")):
            continue
        if _is_trivial_property(node):
            continue
        out.extend(_check_block(path, node.lineno, name, is_class, block))  # type: ignore[attr-defined]
    # 追加された通常コメントは英字を含むなら日本語を要求する
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError):
        tokens = []
    for tok in tokens:
        if tok.type != tokenize.COMMENT:
            continue
        row = tok.start[0]
        if row not in added or row in block_lines or PRAGMA.match(tok.string):
            continue
        if re.search(r"[A-Za-z]", tok.string) and not JAPANESE.search(tok.string):
            out.append(Violation(path, row, "通常コメントに日本語がありません"))
    return out


# {
#   "責務": {"_git": "gitコマンドを実行して標準出力を返す"},
#   "処理": ["gitを起動する", "失敗なら例外にする"],
#   "引数": {"args": "gitへ渡す引数"},
#   "戻り値": {"stdout": "標準出力の文字列"},
#   "エラー": {"RuntimeError": "gitが非0で終了した"}
# }
def _git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失敗: {result.stderr.strip()}")
    return result.stdout


# {
#   "責務": {"main": "git差分を取得し、追加されたPython宣言のコメントを検査して終了コードを返す"},
#   "処理": ["引数を読む", "base...headの差分を取得する", "ファイルごとにcheck_sourceを呼ぶ", "違反を出力する"],
#   "引数": {"argv": "コマンドライン引数。Noneならsys.argv"},
#   "戻り値": {"code": "違反なし0、違反あり1、実行失敗2"}
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
    try:
        diff = _git(
            "diff",
            "--unified=0",
            "--no-color",
            "--diff-filter=AM",
            f"{args.base}...{args.head}",
            "--",
            "*.py",
        )
        added = parse_added_lines(diff)
        violations: list[Violation] = []
        for path, lines in sorted(added.items()):
            if lines:
                source = _git("show", f"{args.head}:{path}")
                violations.extend(check_source(path, source, lines))
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2
    for violation in violations:
        print(violation)
    print(f"日本語コメント検査: 違反 {len(violations)} 件")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
