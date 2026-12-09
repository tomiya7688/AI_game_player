"""設計書の「賢者ミスクへの寄与」節の確認ツールを検査するテストです。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.check_design_purpose import REQUIRED_HEADING, purpose_section_errors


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


if __name__ == "__main__":
    unittest.main()
