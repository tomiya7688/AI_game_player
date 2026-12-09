"""設計書の「賢者ミスクへの寄与」節の確認ツールを検査するテストです。"""

from __future__ import annotations

import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools.check_design_purpose import REQUIRED_HEADING, main, purpose_section_errors


class PurposeSectionTest(unittest.TestCase):
    """節の有無と本文の長さの判定を確認します。"""

    def _write(self, text: str) -> Path:
        """一時ファイルへ設計書の本文を書きます。

        処理: 一時ディレクトリに設計書を作ります。
        引数: text は設計書の本文です。
        戻り値: 作成したファイルのパスです。
        副作用: 一時ディレクトリにファイルを作ります。テスト終了時に消えます。
        エラー: 書き込みに失敗した場合は例外を伝えます。
        補足: 一時ディレクトリは呼び出し元がまとめて片付けます。
        """
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "issue-1-sample.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_accepts_a_section_with_enough_text(self):
        path = self._write(
            f"# 設計\n\n## 要約\n\n短い要約。\n\n{REQUIRED_HEADING}\n\n"
            "人間に近さの「画面だけを見る」を前に進めます。\n\n## 次\n\n続き\n"
        )
        self.assertEqual(purpose_section_errors(path), [])

    def test_reports_a_missing_section(self):
        path = self._write("# 設計\n\n## 要約\n\n本文です。本文です。本文です。\n")
        errors = purpose_section_errors(path)
        self.assertEqual(len(errors), 1)
        self.assertIn("節がありません", errors[0])

    def test_reports_an_empty_or_too_short_section(self):
        path = self._write(f"# 設計\n\n{REQUIRED_HEADING}\n\n基盤\n\n## 次\n\n本文\n")
        errors = purpose_section_errors(path)
        self.assertEqual(len(errors), 1)
        self.assertIn("短すぎ", errors[0])

    def test_body_ends_at_the_next_heading_even_when_deeper(self):
        path = self._write(
            f"# 設計\n\n{REQUIRED_HEADING}\n\n### 小見出し\n\n"
            "人間に近さの観点を、画面だけを見る形で前に進めます。\n"
        )
        self.assertEqual(purpose_section_errors(path), [])

    def test_a_heading_inside_a_code_fence_does_not_end_the_section(self):
        path = self._write(
            f"# 設計\n\n{REQUIRED_HEADING}\n\n```\n# 例\n```\n\n"
            "人間に近さの「結果から学ぶ」を、失敗の記録で前に進めます。\n"
        )
        self.assertEqual(purpose_section_errors(path), [])


class MainTest(unittest.TestCase):
    """差分から設計書を集めて終了コードを返す流れを、一時的なgitリポジトリで確認します。"""

    def _repo(self) -> Path:
        """基準の版と追加ファイルを持つ一時的なgitリポジトリを作ります。

        処理: 空のコミットを基準にし、doc/design に日本語名の設計書を追加して、もう一つコミットします。
        引数: なし。
        戻り値: リポジトリのパスです。
        副作用: 一時ディレクトリに git リポジトリを作ります。
        エラー: git が使えない場合は例外を伝えます。
        補足: 基準は origin/main の代わりに HEAD~1 を使います。
        """
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        env_run = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(
            [*env_run, "-C", str(root), "commit", "-q", "--allow-empty", "-m", "base"],
            check=True,
        )
        (root / "doc" / "design").mkdir(parents=True)
        return root

    def _commit_design(self, root: Path, name: str, text: str) -> None:
        """設計書を1件追加してコミットします。

        処理: doc/design/<name> へ本文を書き、git add と commit を行います。
        引数: root はリポジトリ、name は設計書のファイル名、text は本文です。
        戻り値: なし。
        副作用: リポジトリに1コミット追加します。
        エラー: git が失敗した場合は CalledProcessError を伝えます。
        補足: 日本語のファイル名で、引用符付きの出力になる場合を含めます。
        """
        (root / "doc" / "design" / name).write_text(text, encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.invalid",
                "-C",
                str(root),
                "commit",
                "-q",
                "-m",
                "add",
            ],
            check=True,
        )

    def _run(self, root: Path) -> tuple[int, str]:
        """main を実行し、終了コードと標準エラーを返します。

        処理: 基準を HEAD~1 にして main を呼びます。
        引数: root はリポジトリです。
        戻り値: (終了コード, 標準エラーの文字列) の組です。
        副作用: 標準出力と標準エラーを捕まえます。
        エラー: main の例外は伝えます。
        補足: 基準を変えると追加ファイルの集まりが変わるため、呼び出し側で HEAD~1 を指定します。
        """
        error = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(error):
            code = main(["--base", "HEAD~1", "--root", str(root)])
        return code, error.getvalue()

    def test_passes_when_the_added_japanese_named_document_has_the_section(self):
        root = self._repo()
        self._commit_design(
            root,
            "issue-1-日本語の名前.md",
            f"# 設計\n\n{REQUIRED_HEADING}\n\n人間に近さの「画面だけを見る」観点を、画面の観測だけで前に進めます。\n",
        )
        self.assertEqual(self._run(root)[0], 0)

    def test_fails_with_exit_1_when_the_japanese_named_document_lacks_the_section(self):
        root = self._repo()
        self._commit_design(
            root, "issue-2-日本語の名前.md", "# 設計\n\n本文だけです。\n"
        )
        code, error = self._run(root)
        self.assertEqual(code, 1)
        self.assertIn("日本語の名前.md", error)

    def test_exit_2_when_git_cannot_be_read(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        error = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(error):
            code = main(["--base", "HEAD", "--root", str(root)])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
