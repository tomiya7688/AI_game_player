"""基準コミットと比べ、変更された Python ファイルの行数上限を検査する。

判定ルール（正本: doc/design/issue-955-file-size-policy.md）:
- 上限は 1000 行。
- 検査対象は `git diff --name-status <base> HEAD` で変更された `.py` ファイル（削除は対象外）。
- 次のどれかで終了コード 1:
  (a) 基準になく、上限を超えた新規ファイル。
  (b) 基準では上限以下だったが、今は上限を超えたファイル。
  (c) 基準で上限を超えていたが、行数が増えたファイル。
- それ以外は終了コード 0。
- 読み取りのみ（git show / git diff だけを使い、ファイルへ書き込まない）。
- 対象はコミット済みの HEAD。未コミットの変更は検査しない。
"""

from __future__ import annotations

import subprocess
import sys

# {
#   "責務": "行数上限の値を1か所で定める",
#   "補足": "既存の大きいファイルは分割せず、増やさないことだけを求める（歯止め）"
# }
MAX_LINES = 1000

# {
#   "責務": "基準の既定値を示す",
#   "補足": "PR の差分基準は origin/main を既定とする"
# }
DEFAULT_BASE = "origin/main"


# {
#   "責務": "git コマンドを読み取り専用で1回実行し、標準出力を文字列で返す",
#   "処理": "git を指定の引数で実行し、失敗時は例外を投げる。出力は UTF-8 として読む",
#   "引数": {"args": "git に渡す引数のリスト"},
#   "戻り値": "標準出力の文字列"
# }
def run_git(args: list[str]) -> str:
    """git を実行して標準出力を返す。"""
    completed = subprocess.run(
        ["git", "-c", "core.quotepath=off", *args],
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        message = completed.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)} が失敗しました: {message}")
    return completed.stdout.decode("utf-8", errors="replace")


# {
#   "責務": "指定の基準（コミット等）における、ファイルの行数を返す",
#   "処理": "git show で内容を取得し、行に分けて数える。そのパスが基準に無ければ None を返す",
#   "引数": {"ref": "基準のコミットや参照名", "path": "リポジトリ内の相対パス"},
#   "戻り値": "行数。基準に無い場合は None"
# }
def line_count_at(ref: str, path: str) -> int | None:
    """基準におけるファイルの行数を返す（無ければ None）。"""
    try:
        text = run_git(["show", f"{ref}:{path}"])
    except RuntimeError:
        # 基準にそのパスが無い（新規ファイル）場合に限り None とする
        return None
    return len(text.splitlines())


# {
#   "責務": "差分で変更された Python ファイルのパスを列挙する",
#   "処理": "git diff --name-status で基準と HEAD の差分を取り、削除以外の .py を返す",
#   "引数": {"base": "比較基準の参照名"},
#   "戻り値": "変更された .py ファイルの相対パスのリスト"
# }
def changed_python_files(base: str) -> list[str]:
    """基準と HEAD の間で変更された .py のパスを返す。"""
    output = run_git(["diff", "--name-status", "--no-renames", base, "HEAD"])
    paths: list[str] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        status, _, path = line.partition("\t")
        if status.startswith("D"):
            continue
        if path.endswith(".py"):
            paths.append(path)
    return paths


# {
#   "責務": "基準と今の行数から、違反の理由を判定する",
#   "処理": "新規・上限超えへの変化・上限超えの増加のいずれかなら理由を返し、そうでなければ None を返す",
#   "引数": {"base_lines": "基準の行数（無ければ None）", "current_lines": "今の行数"},
#   "戻り値": "違反の理由の文字列。違反が無ければ None"
# }
def judge(base_lines: int | None, current_lines: int) -> str | None:
    """行数の増減から違反の理由を判定する。"""
    if current_lines <= MAX_LINES:
        return None
    if base_lines is None:
        return "新規ファイルが上限を超えています"
    if base_lines <= MAX_LINES:
        return "上限以下だったファイルが上限を超えました"
    if current_lines > base_lines:
        return "上限を超えたファイルの行数が増えました"
    return None


# {
#   "責務": "基準との差分にある全 Python ファイルを検査し、違反の一覧を返す",
#   "処理": "変更ファイルごとに基準と今の行数を取り、judge で判定する",
#   "引数": {"base": "比較基準の参照名"},
#   "戻り値": "違反の説明（パスと理由と行数）のリスト"
# }
def check(base: str) -> list[str]:
    """変更された Python ファイルの行数違反を列挙する。"""
    violations: list[str] = []
    for path in changed_python_files(base):
        base_lines = line_count_at(base, path)
        current_lines = line_count_at("HEAD", path)
        if current_lines is None:
            continue
        reason = judge(base_lines, current_lines)
        if reason is not None:
            before = "新規" if base_lines is None else str(base_lines)
            violations.append(
                f"{path}: {reason}（基準 {before} 行 → 今 {current_lines} 行、上限 {MAX_LINES} 行）"
            )
    return violations


# {
#   "責務": "コマンドラインから行数検査を実行する",
#   "処理": "--base を読み、違反があれば標準エラーへ出して終了コード 1 を返す。git の失敗は 2 を返す",
#   "引数": {"argv": "コマンドライン引数のリスト（省略時は sys.argv）"},
#   "戻り値": "終了コード（0: 合格、1: 違反、2: 実行エラー）"
# }
def main(argv: list[str] | None = None) -> int:
    """コマンドラインの入口。"""
    args = list(sys.argv[1:] if argv is None else argv)
    base = DEFAULT_BASE
    if "--base" in args:
        index = args.index("--base")
        if index + 1 >= len(args):
            print("--base には基準の参照名を指定してください", file=sys.stderr)
            return 2
        base = args[index + 1]
    try:
        violations = check(base)
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 2
    for line in violations:
        print(line, file=sys.stderr)
    if violations:
        print(f"行数の検査に失敗しました（上限 {MAX_LINES} 行）", file=sys.stderr)
        return 1
    print(f"行数の検査に合格しました（基準 {base}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
