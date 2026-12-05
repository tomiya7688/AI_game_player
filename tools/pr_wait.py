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
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_REPO = "tomiya7688/AI_game_player"
PASSING = {
    "success",
    "neutral",
    "skipped",
}  # 完了していて、これ以外（cancelled・failure等）は成功とみなさない
STATE_DIR = Path(tempfile.gettempdir()) / "pr_wait"
QUIET_SECONDS = (
    120  # CI完了後、レビューコメント数がこの間変わらなければ「出揃った」とみなす
)


# {
#   責務: [try_lock: ファイルの排他ロックを非ブロックで取る（Windowsはmsvcrt、それ以外はfcntl）]
#   引数: [handle: 開いたファイル] 戻り値: [bool: 取れたか]
# }
def try_lock(handle) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


# {
#   責務: [api: gh apiでGETし、JSONを返す]
#   引数: [path: REST APIのパス] 戻り値: [JSON]  エラー: [RuntimeError: ghが失敗]
# }
def api(path: str):
    out = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, timeout=60
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[:200])
    return json.loads(out.stdout)


# {
#   責務: [pending_marker: 待機中の印のファイルの場所を返す。push抑止フックが同じ名前で探す]
#   引数: [branch: ブランチ名] 戻り値: [Path]
# }
def pending_marker(branch: str) -> Path:
    return STATE_DIR / (re.sub(r"[^A-Za-z0-9._-]", "_", branch) + ".pending")


# {
#   責務: [snapshot: head1つのCIの件数・失敗名・未解決スレッド数・レビューコメント数を取る]
#   引数: [repo, number: PR番号, head: コミットSHA] 戻り値: [dict]  エラー: [RuntimeError: ghが失敗]
# }
def snapshot(repo: str, number: int, head: str) -> dict:
    runs = api(f"repos/{repo}/commits/{head}/check-runs?per_page=100")["check_runs"]
    threads = api(f"repos/{repo}/pulls/{number}/ccr/review_threads")
    reviews = api(f"repos/{repo}/pulls/{number}/reviews?per_page=100")
    issue_comments = api(f"repos/{repo}/issues/{number}/comments?per_page=100")
    latest = {
        r["user"]["login"]: r["state"]
        for r in reviews
        if r.get("user") and r["state"] != "COMMENTED"
    }
    return {
        "incomplete": sum(1 for r in runs if r["status"] != "completed"),
        "failed": [
            r["name"]
            for r in runs
            if r["status"] == "completed" and r.get("conclusion") not in PASSING
        ],
        "changes_requested": sum(
            1 for state in latest.values() if state == "CHANGES_REQUESTED"
        ),
        "total": len(runs),
        "unresolved": sum(1 for t in threads if not t.get("resolved")),
        "comments": sum(len(t.get("comment_ids", [])) for t in threads)
        + len(reviews)
        + len(issue_comments),
    }


# {
#   責務: [run: 1つのheadを待ち、CIとレビューが出揃ったら判定と要約を1回出す。待機中は印を置く]
#   処理: [1: 同じheadの待機があればDUPLICATEで終了, 2: 一定間隔で、headが動けばSTALE・CIが全件完了しレビューが出揃えば判定, 3: 一時的なgh失敗は次の周期で再試行]
#   引数: [args: コマンド行] 戻り値: [int: 終了コード]
# }
def run(args: argparse.Namespace) -> int:
    try:
        pr = api(f"repos/{args.repo}/pulls/{args.number}")
    except RuntimeError as error:
        print(f"ERROR: PRを取得できません: {error}")
        return 5
    head, branch = pr["head"]["sha"], pr["head"]["ref"]
    STATE_DIR.mkdir(mode=0o700, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9._-]", "_", args.repo)
    lock = open(
        STATE_DIR / f"{slug}-{args.number}-{head[:12]}.lock", "w", encoding="utf-8"
    )
    if not try_lock(lock):
        lock.close()
        print(
            f"DUPLICATE: PR {args.number} head {head[:7]} の待機は既に走っています。何もしません。"
        )
        return 3
    marker = pending_marker(branch)
    marker.write_text(f"{head}\n{time.time()}\n", encoding="utf-8")
    try:
        start = time.monotonic()
        last_comments, last_change, ci_done_at = -1, time.monotonic(), None
        while time.monotonic() - start < args.max:
            time.sleep(args.poll)
            try:
                if api(f"repos/{args.repo}/pulls/{args.number}")["head"]["sha"] != head:
                    print(
                        f"STALE: PR {args.number} の head が {head[:7]} から動きました。新しい head で待機し直してください。"
                    )
                    return 4
                snap = snapshot(args.repo, args.number, head)
            except RuntimeError:  # 一時的なネットワーク失敗などは次の周期で再試行する（期限は--maxで切る）
                continue
            if snap["comments"] != last_comments:
                last_comments, last_change = snap["comments"], time.monotonic()
            ci_done = snap["incomplete"] == 0 and snap["total"] > 0
            if ci_done and ci_done_at is None:
                ci_done_at = (
                    time.monotonic()
                )  # レビューの猶予は、CIが終わってから数える
            now = time.monotonic()
            reviews_settled = ci_done_at is not None and (
                now - max(last_change, ci_done_at) >= QUIET_SECONDS
                or now - ci_done_at >= args.review_grace
            )
            if ci_done and reviews_settled:
                verdict = (
                    "FIX"
                    if snap["failed"] or snap["unresolved"] or snap["changes_requested"]
                    else "DONE"
                )
                print(
                    f"{verdict}: head {head[:7]} CI {snap['total']}件 失敗 {snap['failed']} 未解決スレッド {snap['unresolved']} 変更要求 {snap['changes_requested']}"
                )
                digest = subprocess.run(  # nosec B603 - 引数は固定のスクリプトと数値のみ
                    [
                        sys.executable,
                        str(Path(__file__).with_name("pr_digest.py")),
                        str(args.number),
                        "--repo",
                        args.repo,
                        "--bots",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                print(
                    digest.stdout[-3000:]
                    if digest.returncode == 0
                    else f"(要約の取得に失敗: {digest.stderr[-300:]})"
                )
                return 0 if verdict == "DONE" else 1
        print(f"TIMEOUT: head {head[:7]} は {args.max} 秒で出揃いませんでした。")
        return 2
    finally:
        marker.unlink(missing_ok=True)
        lock.close()  # 閉じるとflockも解ける


# {
#   責務: [main: 引数を読んで待機を実行する] 引数: [argv] 戻り値: [int: 終了コード]
# }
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
