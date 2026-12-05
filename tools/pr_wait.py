"""PRのhead1つにつき1本だけ待機し、CIとレビューが出揃ってから、判定1行と要約を1回だけ出す。

通知（subscribe_pr_activity）を使わず、これを `run_in_background` で1本走らせて終了通知だけを待つ。途中の経過は出さない。
- 同じPR・同じheadの待機が既にあれば、`DUPLICATE`を出して即終了（二重の待機を機械的に防ぐ）。
- headが動いたら、`STALE`を出して終了（古いheadの結果を読まない）。
- 待機中は、`<一時ディレクトリ>/pr_wait/<ブランチ>.pending`を置く。`.claude/hooks/guard_push_batch.py`が、これがある間のpushを止める
  （レビューが出揃う前に1件ずつpushしてCIを回し直すのを防ぐ）。終了時に消す。
- 判定: `DONE`（CI全成功・未解決スレッド0）、`FIX`（CI失敗または未解決スレッドあり。詳細は`pr_digest.py`の要約）、`TIMEOUT`。

使い方: python3 tools/pr_wait.py <PR番号> [--repo owner/name] [--review-grace 600] [--poll 30] [--max 3300]
終了コード: 0=DONE, 1=FIX, 2=TIMEOUT, 3=DUPLICATE, 4=STALE
"""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_REPO = "tomiya7688/AI_game_player"
FAILED = {"failure", "timed_out", "action_required", "startup_failure"}
STATE_DIR = Path(tempfile.gettempdir()) / "pr_wait"
QUIET_SECONDS = 120  # CI完了後、レビューコメント数がこの間変わらなければ「出揃った」とみなす


def api(path: str):
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:200])
    return json.loads(out.stdout)


def pending_marker(branch: str) -> Path:
    return STATE_DIR / (re.sub(r"[^A-Za-z0-9._-]", "_", branch) + ".pending")


def snapshot(repo: str, number: int, head: str) -> dict:
    runs = api(f"repos/{repo}/commits/{head}/check-runs?per_page=100")["check_runs"]
    threads = api(f"repos/{repo}/pulls/{number}/ccr/review_threads")
    return {
        "incomplete": sum(1 for r in runs if r["status"] != "completed"),
        "failed": [r["name"] for r in runs if r.get("conclusion") in FAILED],
        "total": len(runs),
        "unresolved": sum(1 for t in threads if not t.get("resolved")),
        "comments": sum(len(t.get("comment_ids", [])) for t in threads),
    }


def run(args: argparse.Namespace) -> int:
    pr = api(f"repos/{args.repo}/pulls/{args.number}")
    head, branch = pr["head"]["sha"], pr["head"]["ref"]
    STATE_DIR.mkdir(exist_ok=True)
    lock = open(STATE_DIR / f"{args.number}-{head[:12]}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(f"DUPLICATE: PR {args.number} head {head[:7]} の待機は既に走っています。何もしません。")
        return 3
    marker = pending_marker(branch)
    marker.write_text(f"{head}\n{time.time()}\n", encoding="utf-8")
    try:
        start = time.monotonic()
        last_comments, last_change = -1, time.monotonic()
        while time.monotonic() - start < args.max:
            time.sleep(args.poll)
            if api(f"repos/{args.repo}/pulls/{args.number}")["head"]["sha"] != head:
                print(f"STALE: PR {args.number} の head が {head[:7]} から動きました。新しい head で待機し直してください。")
                return 4
            snap = snapshot(args.repo, args.number, head)
            if snap["comments"] != last_comments:
                last_comments, last_change = snap["comments"], time.monotonic()
            ci_done = snap["incomplete"] == 0 and snap["total"] > 0
            reviews_settled = (
                time.monotonic() - last_change >= QUIET_SECONDS or time.monotonic() - start >= args.review_grace
            )
            if ci_done and reviews_settled:
                verdict = "FIX" if snap["failed"] or snap["unresolved"] else "DONE"
                print(f"{verdict}: head {head[:7]} CI {snap['total']}件 失敗 {snap['failed'] or 0} 未解決スレッド {snap['unresolved']}")
                digest = subprocess.run(
                    [sys.executable, "tools/pr_digest.py", str(args.number), "--repo", args.repo, "--bots"],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                print(digest.stdout[-3000:])
                return 0 if verdict == "DONE" else 1
        print(f"TIMEOUT: head {head[:7]} は {args.max} 秒で出揃いませんでした。")
        return 2
    finally:
        marker.unlink(missing_ok=True)
        fcntl.flock(lock, fcntl.LOCK_UN)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--review-grace", type=int, default=600)
    parser.add_argument("--poll", type=int, default=30)
    parser.add_argument("--max", type=int, default=3300)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
