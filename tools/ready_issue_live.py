"""GitHub API と git から、Ready選択器が読む事実（本文・依存・merge commit・祖先判定）を取る実読取器です。

設計: doc/design/issue-682-ready-selection.md
API呼出し（api）と git 呼出し（git）は注入できるため、試験では偽物を使えます。
"""

import hashlib
import re
import subprocess

from tools.issue_context import REPO, gh_json

# {"責務":{"SHA_PATTERN":"完全な40桁の16進コミットSHAを捉える"}}
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")

# {"責務":{"MAX_PAGES":"1つの一覧を読むページ数の上限。超えたら未確認として止める"}}
MAX_PAGES = 10


# {"責務":"gh api を1回呼び、JSONを返す（既定の api 関数）",
#  "処理":["issue_context.gh_json で gh api を呼ぶ"],
#  "引数":{"path":"gh api に渡すAPIパス（クエリを含んでよい）"},
#  "戻り値":{"value":"JSONの値"},
#  "エラー":"gh の失敗・JSONの不正はそのまま例外を投げる"}
def gh_api(path):
    return gh_json(["api", path])


# {"責務":"git を1回呼び、終了コードと標準出力を返す（既定の git 関数）",
#  "処理":["git を引数付きで実行し、標準出力をUTF-8で読む","終了コードと出力を返す"],
#  "引数":{"args":"git に渡す引数のリスト"},
#  "戻り値":{"result":"(終了コード, 標準出力) の組"},
#  "エラー":"git が見つからない等の実行失敗はOSErrorを投げる"}
def git_run(args):
    completed = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    return completed.returncode, completed.stdout


# {"責務":"GitHubとgitから、選択器の読取関数を提供する",
#  "処理":["API呼出しとgit呼出しを受け取る","Issue本文・依存・merge commit・承認コメントを読む","祖先判定と origin/main の取得を行う"],
#  "フィールド":{"_api":"gh apiの呼出し関数","_git":"gitの呼出し関数","_repository":"リポジトリ名"}}
class LiveReader:
    # {"責務":"呼出し関数とリポジトリ名を保存する",
    #  "処理":["呼出し関数を保存する","リポジトリ名を保存する"],
    #  "引数":{"api":"gh apiの呼出し関数","git":"gitの呼出し関数","repository":"リポジトリ名"},
    #  "戻り値":[]}
    def __init__(self, api=gh_api, git=git_run, repository=REPO):
        self._api = api
        self._git = git
        self._repository = repository

    # {"責務":"Issueを1件読み、選択器が使う項目だけを辞書にする",
    #  "処理":["REST の issues/{番号} を読む","pull_request を持つ場合は検証不能として止める","本文・題名・状態・ラベル・更新時刻を返す"],
    #  "引数":{"number":"Issue番号"},
    #  "戻り値":{"issue":"number・title・url・state・state_reason・labels・body・updated_atを持つ辞書"},
    #  "エラー":"PRを読んだ場合や取得に失敗した場合はValueErrorまたは外部の例外を投げる"}
    def read_issue(self, number):
        raw = self._api(f"repos/{self._repository}/issues/{number}")
        if raw.get("pull_request") is not None:
            raise ValueError(f"#{number} is a pull request, not an Issue")
        return {
            "number": raw["number"],
            "title": raw["title"],
            "url": raw["html_url"],
            "state": raw["state"],
            "state_reason": raw.get("state_reason"),
            "labels": [{"name": label["name"]} for label in raw.get("labels", [])],
            "body": raw.get("body") or "",
            "updated_at": raw["updated_at"],
        }

    # {"責務":"一覧APIを全ページ読み、1つの配列にする",
    #  "処理":["per_page=100 で page を1から進める","100件未満のページで終える","MAX_PAGES を超えたら未完了として止める"],
    #  "引数":{"path":"ページ指定のないAPIパス"},
    #  "戻り値":{"items":"全ページの要素を連結した配列"},
    #  "エラー":"ページ上限を超えたらValueErrorを投げる（一部だけを結果にしない）"}
    def _all_pages(self, path):
        separator = "&" if "?" in path else "?"
        items = []
        for page in range(1, MAX_PAGES + 1):
            chunk = self._api(f"{path}{separator}per_page=100&page={page}")
            items.extend(chunk)
            if len(chunk) < 100:
                return items
        raise ValueError(f"pagination incomplete for {path}; refusing partial data")

    # {"責務":"Issueが merge されたPRの merge commit を探す",
    #  "処理":["タイムラインの cross-referenced のうちPRを集める","各PRの merged_at と merge_commit_sha を読む","最初に merge 済みのPRの SHA を返す"],
    #  "引数":{"number":"Issue番号"},
    #  "戻り値":{"commit":"merge commit のSHA。merge済みPRが無ければNone"},
    #  "エラー":"タイムラインや PR の取得に失敗したら例外を投げる"}
    def _merged_commit(self, number):
        events = self._all_pages(f"repos/{self._repository}/issues/{number}/timeline")
        for event in events:
            if event.get("event") != "cross-referenced":
                continue
            source = (event.get("source") or {}).get("issue") or {}
            if source.get("pull_request") is None:
                continue
            pull = self._api(f"repos/{self._repository}/pulls/{source['number']}")
            if pull.get("merged_at") and pull.get("merge_commit_sha"):
                return pull["merge_commit_sha"]
        return None

    # {"責務":"Issueの承認候補となるコメントの作者関係とIDを一覧にする",
    #  "処理":["コメント一覧を全ページ読む","IDと作者関係だけを残す"],
    #  "引数":{"number":"Issue番号"},
    #  "戻り値":{"approvals":"comment_id と author_association を持つ辞書の配列"},
    #  "エラー":"取得に失敗したら例外を投げる"}
    def _approvals(self, number):
        comments = self._all_pages(f"repos/{self._repository}/issues/{number}/comments")
        return [
            {
                "comment_id": item["id"],
                "author_association": item.get("author_association"),
            }
            for item in comments
        ]

    # {"責務":"依存Issueの事実（状態・merge commit・承認・本文のSHA-256）を読む",
    #  "処理":["Issueを読む","merge済みPRの commit を探す","無ければ承認コメントを読む","本文のSHA-256を付ける"],
    #  "引数":{"number":"依存Issueの番号"},
    #  "戻り値":{"dependency":"選択器が読む依存の辞書"},
    #  "エラー":"取得に失敗したら例外を投げる"}
    def read_dependency(self, number):
        issue = self.read_issue(number)
        commit = self._merged_commit(number)
        approvals = [] if commit else self._approvals(number)
        digest = hashlib.sha256(issue["body"].encode("utf-8")).hexdigest()
        return {
            **issue,
            "merged_commit": commit,
            "approvals": approvals,
            "body_sha256": digest,
        }

    # {"責務":"commitが pinned_main の祖先かを git で確かめる",
    #  "処理":["git merge-base --is-ancestor を実行する","終了コード0は真、1は偽、それ以外は不明（None）とする"],
    #  "引数":{"commit":"確かめる commit のSHA","pinned_main":"判定基準の main のSHA"},
    #  "戻り値":{"contained":"祖先なら真、違えば偽、確かめられなければNone"}}
    def ancestor_check(self, commit, pinned_main):
        if not SHA_PATTERN.match(commit or ""):
            return None
        code, _ = self._git(["merge-base", "--is-ancestor", commit, pinned_main])
        if code == 0:
            return True
        if code == 1:
            return False
        return None

    # {"責務":"origin/main を取得し、そのコミットSHAを返す",
    #  "処理":["git fetch origin main を実行する","git rev-parse origin/main で40桁のSHAを読む"],
    #  "引数":[],
    #  "戻り値":{"sha":"origin/main のコミットSHA"},
    #  "エラー":"取得に失敗、またはSHAが不正なら ValueError を投げる"}
    def pinned_main(self):
        code, _ = self._git(["fetch", "origin", "main"])
        if code != 0:
            raise ValueError("git fetch origin main failed")
        code, out = self._git(["rev-parse", "origin/main"])
        sha = out.strip()
        if code != 0 or not SHA_PATTERN.match(sha):
            raise ValueError("origin/main is not a commit SHA")
        return sha
