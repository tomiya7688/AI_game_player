import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from tools import pr_workflow


# {"責務": "GraphQL応答の試験用ページを作る", "処理": "スレッド一覧とページ情報を応答の形に包む", "引数": ["nodes: スレッド一覧", "more: 次ページの有無", "cursor: 次ページの位置"], "戻り値": ["応答の辞書"]}
def page(nodes, more=False, cursor=None):
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "reviewThreads": {
                        "pageInfo": {"hasNextPage": more, "endCursor": cursor},
                        "nodes": nodes,
                    }
                }
            }
        }
    }


# {"責務": "試験用のスレッドを作る", "処理": "解決状態と先頭コメントを持つ辞書を返す", "引数": ["resolved: 解決済みか", "body: コメント本文", "login: 投稿者"], "戻り値": ["スレッドの辞書"]}
def thread(resolved, body="修正してください\n詳細", login="bot"):
    return {
        "isResolved": resolved,
        "path": "src/a.py",
        "line": 3,
        "comments": {"nodes": [{"author": {"login": login}, "body": body}]},
    }


# {"責務": "スレッド取得とフィルタの試験", "フィールド": []}
class FetchThreadsTest(unittest.TestCase):
    def test_follows_pagination(self):
        pages = [page([thread(True)], True, "c1"), page([thread(False)])]
        calls = []

        def runner(args):
            calls.append(args)
            return pages[len(calls) - 1]

        result = pr_workflow.fetch_threads("o/r", 1, runner)
        self.assertEqual(len(result), 2)
        self.assertIn("after=c1", calls[1])

    def test_empty_cursor_with_next_page_fails_at_once(self):
        calls = []

        def runner(args):
            calls.append(args)
            return page([thread(False)], True, None)

        with self.assertRaisesRegex(ValueError, "endCursor is empty"):
            pr_workflow.fetch_threads("o/r", 1, runner)
        self.assertEqual(len(calls), 1)

    def test_unresolved_filters(self):
        got = pr_workflow.unresolved([thread(True), thread(False)])
        self.assertEqual(len(got), 1)


# {"責務": "スレッド整形と出力行の試験", "フィールド": []}
class FormatTest(unittest.TestCase):
    def test_masks_email_and_control_chars(self):
        line = pr_workflow.format_thread(thread(False, "連絡 a@b.com \x1b[31m"))
        self.assertNotIn("a@b.com", line)
        self.assertNotIn("\x1b", line)
        self.assertTrue(line.startswith("src/a.py:3 bot "))

    def test_thread_lines(self):
        def runner(args):
            return page([thread(True), thread(False)])

        lines = pr_workflow.thread_lines("o/r", 1, runner)
        self.assertEqual(lines[0], "unresolved=1")
        self.assertEqual(len(lines), 2)

    def test_status_lines_adds_count(self):
        with patch.object(
            pr_workflow.pr_digest, "digest", return_value=(["#1 t"], [], "s", "b")
        ):
            lines = pr_workflow.status_lines("o/r", 1, lambda a: page([thread(False)]))
        self.assertEqual(lines, ["#1 t", "  unresolved_threads=1"])


# {"責務": "終了コードの試験", "フィールド": []}
class MainTest(unittest.TestCase):
    # {"責務": "mainを実行して終了コードと出力を返す", "処理": "標準出力を取り込みながらmainを呼ぶ", "引数": ["argv: 引数の一覧"], "戻り値": ["終了コードと出力のタプル"]}
    def run_main(self, argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = pr_workflow.main(argv)
        return code, out.getvalue()

    def test_success_exit_zero(self):
        with patch.object(pr_workflow, "thread_lines", return_value=["unresolved=0"]):
            code, out = self.run_main(["threads", "5"])
        self.assertEqual((code, out.strip()), (0, "unresolved=0"))

    def test_failure_exit_one(self):
        error = subprocess.CalledProcessError(1, "gh")
        with patch.object(pr_workflow, "status_lines", side_effect=error):
            code, out = self.run_main(["status", "5"])
        self.assertEqual(code, 1)
        self.assertIn("ERROR", out)

    def test_bad_args_exit_two(self):
        with redirect_stdout(io.StringIO()), patch("sys.stderr", io.StringIO()):
            self.assertEqual(pr_workflow.main(["bogus", "x"]), 2)


if __name__ == "__main__":
    unittest.main()
