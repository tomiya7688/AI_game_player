#!/usr/bin/env python3
"""PreToolUseフック: PRの待機（tools/pr_wait.py）が走っている間の `git push` を止める。

レビューとCIが出揃う前に1件ずつpushすると、CI（約80件）とbotレビューが毎回やり直しになる。待機が終われば（DONE/FIX/TIMEOUT/STALE）
印が消えてpushできる。印は2時間で無効（待機が異常終了しても詰まらない）。緊急の迂回は、印のファイルを消す（人の判断）。
限界: フックのカレントディレクトリのブランチだけを見る。`git -C 別の場所 push`や`git -c k=v push`、別worktreeへ`cd`してのpushは見分けられず、通すことがある（既定の運用の抑止であり、完全な遮断ではない）。
"""

import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAX_AGE_SECONDS = 2 * 60 * 60

try:
    payload = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
command = (payload.get("tool_input") or {}).get("command", "")
if payload.get("tool_name") not in ("Bash", "PowerShell") or not re.search(r"\bgit\b[^\n;&|]*\bpush\b", command):
    sys.exit(0)
branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True).stdout.strip()
marker = Path(tempfile.gettempdir()) / "pr_wait" / (re.sub(r"[^A-Za-z0-9._-]", "_", branch) + ".pending")
if branch and marker.exists() and time.time() - marker.stat().st_mtime < MAX_AGE_SECONDS:
    print(
        f"ブランチ {branch} のPR待機（tools/pr_wait.py）が走っています。レビューとCIが出揃ってから1回でまとめてpushしてください。"
        "待機の終了通知（DONE/FIX/TIMEOUT/STALE）を待ちます。",
        file=sys.stderr,
    )
    sys.exit(2)
sys.exit(0)
