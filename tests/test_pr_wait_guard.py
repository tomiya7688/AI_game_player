import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools import pr_wait

HOOK = Path(__file__).resolve().parent.parent / ".claude" / "hooks" / "guard_push_batch.py"


class PushBatchGuardTest(unittest.TestCase):
    def run_hook(self, command, cwd):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        env = dict(os.environ, TMPDIR=str(cwd))
        return subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, cwd=cwd, env=env)

    def test_push_is_blocked_only_while_the_waiter_marker_exists(self):
        with tempfile.TemporaryDirectory() as raw:
            cwd = Path(raw)
            subprocess.run(["git", "init", "-q", "-b", "claude/x"], cwd=cwd, check=True)
            self.assertEqual(self.run_hook("git push -u origin claude/x", cwd).returncode, 0)
            marker = Path(raw) / "pr_wait" / "claude_x.pending"
            marker.parent.mkdir()
            marker.write_text("x")
            blocked = self.run_hook("git push -u origin claude/x", cwd)
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("pr_wait", blocked.stderr)
            self.assertEqual(self.run_hook("git status", cwd).returncode, 0)  # push以外は止めない

    def test_marker_name_matches_the_hook(self):
        self.assertEqual(pr_wait.pending_marker("claude/x").name, "claude_x.pending")


if __name__ == "__main__":
    unittest.main()
