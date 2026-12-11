"""新しく追加された設計書に「賢者ミスクへの寄与」節があるかを確認するツールです。

この文書は、設計書が根本目標の人間に近さの判定基準へ紐づいているかを、既存の文書を壊さずに確認します。
対象は`git diff --diff-filter=A`で今回の差分に追加された`doc/design/*.md`だけです。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# 確認する見出しです。設計書の中でこの見出しの節が必要です。
REQUIRED_HEADING = "## 賢者ミスクへの寄与"
# 節の見出しの深さです（## は2）。これより深い見出しは節の中の小見出しとして扱います。
REQUIRED_LEVEL = 2
# 節の本文として認める最低の文字数です（空の見出しや一語だけの記入を防ぎます）。
MIN_BODY_CHARACTERS = 20
# 対象とする設計書の場所です。
DESIGN_DIRECTORY = "doc/design"
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


def purpose_section_errors(path: Path) -> list[str]:
    """設計書1件を読み、「賢者ミスクへの寄与」節が十分に書かれているかを返します。

    処理: 見出しを順に読み、見出しと一致する節の本文を集めて、文字数を数えます。
    引数: path は確認する設計書のパスです。
    戻り値: 問題の説明の一覧です。問題がなければ空の一覧を返します。
    副作用: ファイルを読むだけで、書き込みはしません。
    エラー: 読めないファイルは例外を上へ伝えます。
    補足: 見出しの階層は問いません。本文は、同じ深さか浅い次の見出しまでの行です。小見出しは本文に含みます。
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    body: list[str] | None = None
    found = False
    in_fence = False
    for line in lines:
        # コードブロックの中の「#」行は見出しではないので、節の境界として読みません。
        if FENCE.match(line):
            in_fence = not in_fence
        heading = None if in_fence else HEADING.match(line)
        if heading and (body is None or len(heading.group(1)) <= REQUIRED_LEVEL):
            if body is not None:
                break
            if line.strip() == REQUIRED_HEADING:
                found = True
                body = []
            continue
        if body is not None:
            body.append(line)
    if not found:
        return [f"{path}: 「{REQUIRED_HEADING}」の節がありません。"]
    text = "".join("".join(body or []).split())
    if len(text) < MIN_BODY_CHARACTERS:
        return [
            f"{path}: 「{REQUIRED_HEADING}」の本文が短すぎます（{MIN_BODY_CHARACTERS}文字以上）。"
        ]
    return []


def added_design_documents(base: str, root: Path) -> list[Path]:
    """基準の版と比べて今回の差分で追加された設計書の一覧を返します。

    処理: git diff --diff-filter=A で doc/design 配下の追加ファイルを取り出します。
    引数: base は比較する基準の版（例: origin/main）、root はリポジトリの場所です。
    戻り値: 追加された設計書のパス一覧です。
    副作用: git を読み取り専用で実行します。
    エラー: git が失敗した場合は RuntimeError を送出します。
    補足: 基準の版が取れない環境では、呼び出し側で明示的に扱ってください。
    """
    top = _git(["rev-parse", "--show-toplevel"], root).strip()
    listed = _git(
        [
            "diff",
            "-z",
            "--name-only",
            "--diff-filter=A",
            f"{base}...HEAD",
            "--",
            DESIGN_DIRECTORY,
        ],
        root,
    )
    # -z は改行でなくNULで区切るため、日本語のファイル名もそのまま読めます。
    return [Path(top) / name for name in listed.split("\0") if name.endswith(".md")]


def _git(arguments: list[str], cwd: Path) -> str:
    """git を読み取り専用で1回実行し、標準出力を返します。

    処理: git を引数の一覧で起動し、終了コードを確認して、出力をOSの既定文字コードに依らずUTF-8で読みます。
    引数: arguments は git に渡す引数、cwd は実行する場所です。
    戻り値: 標準出力の文字列です。
    副作用: リポジトリを読むだけで、書き込みはしません。
    エラー: 終了コードが0でない場合と、標準出力がUTF-8でない場合は RuntimeError を送出します。
    補足: シェルを使わないため、ファイル名が命令として解釈されることはありません。
    """
    completed = subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        reason = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {arguments[0]} に失敗しました: {reason}")
    try:
        return completed.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise RuntimeError(
            f"git {arguments[0]} の出力をUTF-8で読めません: {error}"
        ) from error


def main(argv: list[str] | None = None) -> int:
    """コマンドラインから、追加された設計書を確認します。

    処理: 基準の版との差分で追加された設計書を集め、各設計書の節を確認します。
    引数: argv は引数の一覧です。省略時は標準の引数を使います。
    戻り値: 問題がなければ0、問題があれば1を返します。
    副作用: 問題を標準エラー出力へ書きます。
    エラー: git が失敗した場合は、理由を出して2を返します。
    補足: 対象の設計書がない差分は成功扱いです。
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="origin/main", help="比較する基準の版")
    parser.add_argument("--root", default=".", help="リポジトリの場所")
    args = parser.parse_args(argv)
    try:
        documents = added_design_documents(args.base, Path(args.root).resolve())
    except RuntimeError as error:
        print(f"[ERROR] {error}", file=sys.stderr)
        return 2
    errors = [
        message
        for document in documents
        for message in purpose_section_errors(document)
    ]
    for message in errors:
        print(f"[ERROR] {message}", file=sys.stderr)
    if errors:
        print(
            "書き方は doc/根本目標.md の「人間に近さの判定基準」を見てください。",
            file=sys.stderr,
        )
        return 1
    print(
        f"OK: 追加された設計書 {len(documents)} 件に「賢者ミスクへの寄与」節があります。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
