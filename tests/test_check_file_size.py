"""tools/check_file_size.py の単体テスト。

一時ディレクトリに一時 git リポジトリを作り、設計書 issue-955 の「テスト」表の5件を試験する。
ネットワークと GPU は使わない。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "check_file_size.py"
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


# {
#   "責務": "一時 git リポジトリの操作を1か所にまとめる",
#   "処理": "git を一時ディレクトリで実行し、失敗時は例外にする",
#   "引数": {"repo": "リポジトリのディレクトリ", "args": "git に渡す引数"},
#   "戻り値": "標準出力の文字列"
# }
def git(repo: Path, *args: str) -> str:
    """一時リポジトリで git を実行する。"""
    completed = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        env=GIT_ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(f"git {args} が失敗しました: {completed.stderr}")
    return completed.stdout


# {
#   "責務": "指定行数の Python ソースを作る",
#   "処理": "1行ずつ番号を付けた本文を組み立てる",
#   "引数": {"lines": "行数"},
#   "戻り値": "本文の文字列"
# }
def make_source(lines: int) -> str:
    """指定行数の Python 風テキストを返す。"""
    return "".join(f"VALUE_{i} = {i}\n" for i in range(lines))


# {
#   "責務": "リポジトリの作業ファイルを、比較用に内容のハッシュで写す",
#   "処理": ".git を除くすべてのファイルを読み、SHA256 を集める",
#   "引数": {"repo": "リポジトリのディレクトリ"},
#   "戻り値": "相対パスからハッシュへの辞書"
# }
def snapshot(repo: Path) -> dict[str, str]:
    """.git を除く全ファイルのハッシュを返す。"""
    result: dict[str, str] = {}
    for path in sorted(repo.rglob("*")):
        if path.is_file() and ".git" not in path.relative_to(repo).parts:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            result[path.relative_to(repo).as_posix()] = digest
    return result


# {
#   "責務": "設計書 #955 の受入条件（上限超過の拒否・増加の拒否・小さな変更の通過・減少の通過・読取のみ）を一時リポジトリで確かめる",
#   "フィールド": []
# }
class CheckFileSizeTest(unittest.TestCase):
    """行数検査の受入条件を一時リポジトリで確かめる。"""

    # {
    #   "責務": "各試験の前に、空の一時 git リポジトリを用意する",
    #   "処理": "一時ディレクトリを作り、git init と利用者設定を行う",
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        """一時リポジトリを作る。"""
        self._tmp = tempfile.mkdtemp(prefix="check_file_size_")
        self.repo = Path(self._tmp)
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "test")
        git(self.repo, "config", "user.email", "test@example.invalid")

    # {
    #   "責務": "一時リポジトリを片付ける",
    #   "処理": "一時ディレクトリを削除する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def tearDown(self) -> None:
        """一時ディレクトリを削除する。"""
        shutil.rmtree(self._tmp, ignore_errors=True)

    # {
    #   "責務": "ファイルを書いて1コミットを作る",
    #   "処理": "指定の内容を書き込み、git add と commit を行う",
    #   "引数": {"files": "相対パスから本文への辞書", "message": "コミット文"},
    #   "戻り値": []
    # }
    def commit(self, files: dict[str, str], message: str) -> None:
        """ファイルを書いてコミットする。"""
        for name, text in files.items():
            target = self.repo / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", message)

    # {
    #   "責務": "検査スクリプトを一時リポジトリで実行する",
    #   "処理": "基準 HEAD~1 を指定して tools/check_file_size.py を起動する",
    #   "引数": [],
    #   "戻り値": "終了コード"
    # }
    def run_check(self) -> int:
        """HEAD~1 を基準に検査し、終了コードを返す。"""
        completed = subprocess.run(
            ["python", str(SCRIPT), "--base", "HEAD~1"],
            cwd=self.repo,
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        return completed.returncode

    # {
    #   "責務": "新規の1,001行ファイルが拒否されることを確かめる",
    #   "処理": "基準に小さいファイルを置き、1,001行の新規 .py をコミットして検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_new_file_over_limit(self) -> None:
        """新規の大きいファイルは非0で終わる。"""
        self.commit({"seed.txt": "x\n"}, "base")
        self.commit({"big.py": make_source(1001)}, "add big file")
        self.assertNotEqual(self.run_check(), 0)

    # {
    #   "責務": "上限超えの既存ファイルに1行足すと拒否されることを確かめる",
    #   "処理": "1,538行の既存ファイルに1行足してコミットし、検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_growth_of_file_over_limit(self) -> None:
        """上限を超えたファイルの増加は非0で終わる。"""
        self.commit({"big.py": make_source(1538)}, "base big file")
        self.commit({"big.py": make_source(1539)}, "grow by one line")
        self.assertNotEqual(self.run_check(), 0)

    # {
    #   "責務": "上限以下の小さな変更が通ることを確かめる",
    #   "処理": "小さいファイルを基準に置き、数行だけ変えてコミットし、検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_accepts_small_change(self) -> None:
        """上限以下の変更は0で終わる。"""
        self.commit({"small.py": make_source(100)}, "base small file")
        self.commit({"small.py": make_source(105)}, "small change")
        self.assertEqual(self.run_check(), 0)

    # {
    #   "責務": "上限超えのファイルが減るだけなら通ることを確かめる",
    #   "処理": "1,538行を1,200行へ減らしてコミットし、検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_accepts_shrink_of_file_over_limit(self) -> None:
        """基準を超えていて減るだけなら0で終わる。"""
        self.commit({"big.py": make_source(1538)}, "base big file")
        self.commit({"big.py": make_source(1200)}, "shrink big file")
        self.assertEqual(self.run_check(), 0)

    # {
    #   "責務": "検査が作業ファイルとリポジトリの状態を変えないことを確かめる",
    #   "処理": "検査の前後でファイルのハッシュと git status を比べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_check_does_not_modify_repository(self) -> None:
        """検査の前後でファイルと git status が変わらない。"""
        self.commit({"big.py": make_source(1538)}, "base big file")
        self.commit({"big.py": make_source(1539)}, "grow by one line")
        before_files = snapshot(self.repo)
        before_status = git(self.repo, "status", "--porcelain")
        self.run_check()
        self.assertEqual(snapshot(self.repo), before_files)
        self.assertEqual(git(self.repo, "status", "--porcelain"), before_status)


if __name__ == "__main__":
    unittest.main()
