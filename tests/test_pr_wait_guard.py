import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import argparse
from unittest import mock

from tools import pr_wait

HOOK = (
    Path(__file__).resolve().parent.parent / ".claude" / "hooks" / "guard_push_batch.py"
)


class PushBatchGuardTest(unittest.TestCase):
    # {
    #   "責務": {"run_hook": "pushのフックを、指定のコマンドを入力にして実行する"},
    #   "処理": ["コマンドをJSONの入力にする", "文字コードをUTF-8にそろえてフックを実行する"],
    #   "引数": {"command": "フックへ渡すコマンド文字列", "cwd": "フックを実行するリポジトリ"},
    #   "戻り値": {"completed": "終了コードと出力を持つ実行結果"}
    # }
    def run_hook(self, command, cwd):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        # 日本語の出力を、親と子の環境設定に左右されずに読めるようにする
        env = dict(os.environ, TMPDIR=str(cwd), PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, str(HOOK)],
            input=payload,
            capture_output=True,
            encoding="utf-8",
            cwd=cwd,
            env=env,
        )

    def test_push_is_blocked_only_while_the_waiter_marker_exists(self):
        with tempfile.TemporaryDirectory() as raw:
            cwd = Path(raw)
            subprocess.run(["git", "init", "-q", "-b", "claude/x"], cwd=cwd, check=True)
            self.assertEqual(
                self.run_hook("git push -u origin claude/x", cwd).returncode, 0
            )
            marker = Path(raw) / "pr_wait" / "claude_x.pending"
            marker.parent.mkdir()
            marker.write_text("x")
            blocked = self.run_hook("git push -u origin claude/x", cwd)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("pr_wait", blocked.stderr)
            self.assertEqual(
                self.run_hook("git status", cwd).returncode, 0
            )  # push以外は止めない

    def test_marker_name_matches_the_hook(self):
        self.assertEqual(pr_wait.pending_marker("claude/x").name, "claude_x.pending")


class WaiterTest(unittest.TestCase):
    ARGS = argparse.Namespace(number=7, repo="o/r", review_grace=0, poll=0, max=5)
    SNAP = {
        "incomplete": 0,
        "failed": [],
        "total": 3,
        "unresolved": 0,
        "changes_requested": 0,
        "comments": 0,
    }

    def run_waiter(self, head_after, snap):
        pr = {"head": {"sha": "a" * 40, "ref": "claude/x"}}
        moved = {"head": {"sha": head_after, "ref": "claude/x"}}
        with (
            tempfile.TemporaryDirectory() as raw,
            mock.patch.object(pr_wait, "STATE_DIR", Path(raw)),
        ):
            with (
                mock.patch.object(pr_wait, "api", side_effect=[pr, moved, moved]),
                mock.patch.object(pr_wait, "snapshot", return_value=snap),
                mock.patch.object(
                    pr_wait.subprocess,
                    "run",
                    return_value=mock.Mock(returncode=0, stdout="digest"),
                ),
            ):
                code = pr_wait.run(self.ARGS)
            return code, list(Path(raw).glob("*.pending"))

    def test_done_fix_and_stale_clean_up_the_marker(self):
        self.assertEqual(self.run_waiter("a" * 40, self.SNAP), (0, []))
        self.assertEqual(self.run_waiter("a" * 40, dict(self.SNAP, failed=["x"]))[0], 1)
        self.assertEqual(self.run_waiter("b" * 40, self.SNAP), (4, []))

    # {
    #   "責務": {"test_second_waiter_for_the_same_head_is_refused": "同じHEADの2つ目の待機が拒否されることを検証する"},
    #   "処理": ["待機のロックを先に取る", "待機を起動して終了コード3を確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_second_waiter_for_the_same_head_is_refused(self):
        pr = {"head": {"sha": "a" * 40, "ref": "claude/x"}}
        with (
            tempfile.TemporaryDirectory() as raw,
            mock.patch.object(pr_wait, "STATE_DIR", Path(raw)),
        ):
            with (
                open(Path(raw) / f"o_r-7-{'a' * 12}.lock", "w") as held,
                mock.patch.object(pr_wait, "api", return_value=pr),
            ):
                self.assertTrue(pr_wait.try_lock(held))
                self.assertEqual(pr_wait.run(self.ARGS), 3)


if __name__ == "__main__":
    unittest.main()
