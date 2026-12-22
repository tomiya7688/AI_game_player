"""PR作業の状態確認をまとめる読取専用スクリプト（#895 第2段）。

使い方: python tools/pr_workflow.py status|threads <PR> [--repo owner/name]
返信・resolveは行わない。終了コードは成功0・失敗1・引数誤り2。
"""

import argparse
import json
import re
import subprocess
import sys

try:
    from tools import pr_digest
except ImportError:  # スクリプトとして直接実行された場合
    import pr_digest

DEFAULT_REPO = "tomiya7688/AI_game_player"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
THREADS_QUERY = (
    "query($owner:String!,$name:String!,$number:Int!,$after:String){"
    "repository(owner:$owner,name:$name){pullRequest(number:$number){"
    "reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}"
    "nodes{isResolved path line comments(first:1){nodes{author{login} body}}}}}}}"
)
MAX_PAGES = 30


# {"責務": "gh graphqlの読取クエリを実行しJSONで返す", "処理": "gh api graphqlを呼び出し出力をJSONに変換する", "引数": ["args: ghへ渡す引数の一覧"], "戻り値": ["JSONの辞書"]}
def run_gh(args):
    output = subprocess.check_output(
        ["gh", *args], text=True, encoding="utf-8", timeout=120
    )
    return json.loads(output)


# {"責務": "PRの全レビュースレッドを取得する", "処理": "ページ単位で読取クエリを繰り返し全件を集める。次ページがあるのにendCursorが空なら、同じページを繰り返さず即座に失敗する", "引数": ["repo: owner/name", "number: PR番号", "runner: gh実行関数（試験で差し替える）"], "戻り値": ["スレッドの辞書の一覧"], "エラー": ["次ページがあるのにendCursorが空: ValueError（pagination is incomplete: endCursor is empty）", "ページ上限到達まで終わらない: ValueError（pagination is incomplete: reviewThreads）"]}
def fetch_threads(repo, number, runner=run_gh):
    owner, name = repo.split("/", 1)
    threads = []
    after = None
    for _ in range(MAX_PAGES):
        args = [
            "api",
            "graphql",
            "-f",
            f"query={THREADS_QUERY}",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
            "-F",
            f"number={number}",
        ]
        if after:
            args += ["-f", f"after={after}"]
        data = runner(args)["data"]["repository"]["pullRequest"]["reviewThreads"]
        threads.extend(data["nodes"])
        if not data["pageInfo"]["hasNextPage"]:
            return threads
        after = data["pageInfo"]["endCursor"]
        # 次ページがあるのに位置が空だと同じ先頭ページを取り続けるため、ここで止める
        if not after:
            raise ValueError("pagination is incomplete: endCursor is empty")
    raise ValueError("pagination is incomplete: reviewThreads")


# {"責務": "未解決スレッドだけを取り出す", "処理": "isResolvedがfalseのものを残す", "引数": ["threads: スレッドの一覧"], "戻り値": ["未解決スレッドの一覧"]}
def unresolved(threads):
    return [t for t in threads if not t.get("isResolved")]


# {"責務": "スレッド1件を安全な1行にする", "処理": "先頭コメントの最初の1行から制御文字とメールアドレスを除いて整形する", "引数": ["thread: スレッド"], "戻り値": ["表示用の1行"]}
def format_thread(thread):
    comments = (thread.get("comments") or {}).get("nodes") or []
    first = comments[0] if comments else {}
    author = (first.get("author") or {}).get("login") or "ghost"
    body = (first.get("body") or "").strip().splitlines()
    text = EMAIL.sub("<email>", pr_digest.safe_text(body[0] if body else ""))
    return f"{pr_digest.safe_text(thread.get('path'))}:{thread.get('line')} {pr_digest.safe_text(author)} {text[:90]}"


# {"責務": "statusの出力行を作る", "処理": "pr_digestの要約へ未解決スレッド数を足す", "引数": ["repo: owner/name", "number: PR番号", "runner: gh実行関数"], "戻り値": ["出力行の一覧"]}
def status_lines(repo, number, runner=run_gh):
    lines = pr_digest.digest(repo, number)[0]
    open_threads = unresolved(fetch_threads(repo, number, runner))
    return [*lines, f"  unresolved_threads={len(open_threads)}"]


# {"責務": "threadsの出力行を作る", "処理": "未解決スレッドを1行ずつ整形する", "引数": ["repo: owner/name", "number: PR番号", "runner: gh実行関数"], "戻り値": ["出力行の一覧"]}
def thread_lines(repo, number, runner=run_gh):
    open_threads = unresolved(fetch_threads(repo, number, runner))
    return [f"unresolved={len(open_threads)}", *map(format_thread, open_threads)]


# {"責務": "コマンドラインの入口", "処理": "引数を解析しサブコマンドを実行して終了コードを返す", "引数": ["argv: 引数の一覧（省略時はsys.argv）"], "戻り値": ["終了コード（成功0・失敗1・引数誤り2）"]}
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "threads"])
    parser.add_argument("number", type=int)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return 2 if error.code else 0
    build = status_lines if args.command == "status" else thread_lines
    try:
        lines = build(args.repo, args.number)
    except (
        subprocess.SubprocessError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
    ) as error:
        print(f"#{args.number} ERROR: {pr_digest.safe_text(error)}")
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
