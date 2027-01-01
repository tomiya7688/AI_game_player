"""GraphQLが使えない環境(Claude Codeクラウド)向けに、merge前の確認材料をRESTだけで読む。

判定基準はfinish_pr_merge側と共通で、ここは取得と形の検証だけを行う。mergeは行わない。
取得できない・形が想定外・一覧が欠けている場合はすべてRestGateErrorで停止する。
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import quote

PAGE_SIZE = 100
MAX_PAGES = 100
MAX_CHECK_RUNS = 1000
ACTIONS_APP_SLUG = "github-actions"
# REST mergeable_stateのうち`gh pr merge`が通常のmergeを試みる状態。blocked・behind・dirty・
# draft・unknownは、bypass権限があってもここで停止する。
MERGEABLE_STATES = frozenset({"clean", "unstable", "has_hooks"})
# gh pr checksの分類(state→bucket)と同じ対応。表に無い値はpendingとし、passにしない。
BUCKETS = {
    "success": "pass",
    "skipped": "skipping",
    "neutral": "skipping",
    "error": "fail",
    "failure": "fail",
    "timed_out": "fail",
    "action_required": "fail",
    "cancelled": "cancel",
}


# {
#   "責務": {"RestGateError": "RESTで確認材料を完全に取得できずmergeを中止する理由を伝える"},
#   "フィールド": {"値": "args: 停止理由"}
# }
class RestGateError(RuntimeError):
    pass


# {
#   "責務": {"RestPullRequest": "一つのPRのsnapshot・check・review threadをREST APIから読む"},
#   "フィールド": {"値": "base_path: repos/OWNER/REPOSITORY形式のAPI path, number: PR番号, read_json: endpointをGETしてJSON値を返す関数, _required_checks: base branchごとに一度だけ読む必須checkの(context, app ID)集合"}
# }
class RestPullRequest:
    # {
    #   "責務": {"__init__": "対象PRと読み取り関数を保持する"},
    #   "処理": ["対象PRと読み取り関数を保持する"],
    #   "引数": {"入力": "owner: 所有者, repository: リポジトリ名, number: PR番号, read_json: GETしてJSONを返す関数"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        owner: str,
        repository: str,
        number: int,
        read_json: Callable[[str], object],
    ) -> None:
        self.base_path = f"repos/{owner}/{repository}"
        self.number = number
        self.read_json = read_json
        self._required_checks: dict[str, set[tuple[str, int | None]]] = {}

    # {
    #   "責務": {"read_snapshot": "gh pr viewと同じ項目をREST PR応答から取り出す"},
    #   "処理": ["1: PR番号・state・merged・draft・mergeable・head・baseの型を検証する, 2: 未計算(null)のmergeableはUNKNOWNとし、呼び出し側で停止させる"],
    #   "引数": {"入力": "なし"},
    #   "戻り値": {"結果": "dict[str, object]: state, mergeable, mergeable_state, head_sha, head_ref, base_ref, is_draft"}
    # }
    def read_snapshot(self) -> dict[str, object]:
        data = self.read_json(f"{self.base_path}/pulls/{self.number}")
        if not isinstance(data, dict) or data.get("number") != self.number:
            raise RestGateError(
                "REST pull request lookup returned an unexpected shape."
            )
        head, base = data.get("head"), data.get("base")
        state, merged = data.get("state"), data.get("merged")
        mergeable, mergeable_state = data.get("mergeable"), data.get("mergeable_state")
        if (
            not isinstance(head, dict)
            or not isinstance(base, dict)
            or not isinstance(head.get("sha"), str)
            or not isinstance(head.get("ref"), str)
            or not isinstance(base.get("ref"), str)
            or not base["ref"]
            or not isinstance(state, str)
            or not isinstance(merged, bool)
            or not isinstance(mergeable_state, str)
            or not (mergeable is None or isinstance(mergeable, bool))
        ):
            raise RestGateError(
                "REST pull request lookup omitted state, mergeability, or head/base."
            )
        return {
            "state": "MERGED" if merged else state.upper(),
            "mergeable": {True: "MERGEABLE", False: "CONFLICTING", None: "UNKNOWN"}[
                mergeable
            ],
            "mergeable_state": mergeable_state,
            "head_sha": head["sha"],
            "head_ref": head["ref"],
            "base_ref": base["ref"],
            "is_draft": data.get("draft"),
        }

    # {
    #   "責務": {"_read_list": "配列を返すendpointを全ページ読む"},
    #   "処理": ["1: 100件未満のページまで読む, 2: 配列でない応答と上限超過は停止する"],
    #   "引数": {"入力": "path: query文字列を持たないendpoint"},
    #   "戻り値": {"結果": "list[dict]: 全要素"}
    # }
    def _read_list(self, path: str) -> list[dict]:
        items: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            data = self.read_json(f"{path}?per_page={PAGE_SIZE}&page={page}")
            if not isinstance(data, list) or any(
                not isinstance(item, dict) for item in data
            ):
                raise RestGateError(
                    f"REST list lookup returned an invalid page: {path}"
                )
            items.extend(data)
            if len(data) < PAGE_SIZE:
                return items
        raise RestGateError(f"REST list exceeded {MAX_PAGES} pages: {path}")

    # {
    #   "責務": {"_read_counted": "total_count付きの一覧を欠落なく全ページ読む"},
    #   "処理": ["1: 件数の変動・不足ページ・head SHA不一致・1000件以上を停止する"],
    #   "引数": {"入力": "path: endpoint, key: 配列のkey, head_sha: 対象commit"},
    #   "戻り値": {"結果": "list[dict]: 全要素"}
    # }
    def _read_counted(self, path: str, key: str, head_sha: str) -> list[dict]:
        items: list[dict] = []
        expected: int | None = None
        page = 1
        while True:
            data = self.read_json(f"{path}?per_page={PAGE_SIZE}&page={page}")
            if not isinstance(data, dict):
                raise RestGateError(f"REST {key} lookup did not return an object.")
            count, entries = data.get("total_count"), data.get(key)
            if (
                type(count) is not int
                or not 0 <= count < MAX_CHECK_RUNS
                or not isinstance(entries, list)
                or (expected is not None and count != expected)
                or len(entries) != min(PAGE_SIZE, count - len(items))
                or any(not isinstance(entry, dict) for entry in entries)
                # combined statusは応答全体にcommit SHAを持つ。
                or (key == "statuses" and data.get("sha") != head_sha)
            ):
                raise RestGateError(
                    f"REST {key} list is incomplete, truncated, or changed while reading."
                )
            expected = count
            items.extend(entries)
            if len(items) == count:
                return items
            page += 1

    # {
    #   "責務": {"_read_required_checks": "base branchのrulesetと旧branch protectionから必須checkを集める"},
    #   "処理": ["1: 適用ruleを全ページ読む, 2: branch情報の必須contextを加える, 3: 形が不正なら停止する"],
    #   "引数": {"入力": "base_ref: PRのbase branch名"},
    #   "戻り値": {"結果": "set[tuple[str, int | None]]: context名と指定app ID(指定なしはNone)"}
    # }
    def _read_required_checks(self, base_ref: str) -> set[tuple[str, int | None]]:
        if base_ref in self._required_checks:
            return self._required_checks[base_ref]
        branch_path = quote(base_ref, safe="")
        required: set[tuple[str, int | None]] = set()
        try:
            for rule in self._read_list(
                f"{self.base_path}/rules/branches/{branch_path}"
            ):
                if rule["type"] != "required_status_checks":
                    continue
                for check in rule["parameters"]["required_status_checks"]:
                    required.add((check["context"], check.get("integration_id")))
            branch = self.read_json(f"{self.base_path}/branches/{branch_path}")
            if not isinstance(branch, dict) or not isinstance(
                branch["protected"], bool
            ):
                raise RestGateError("REST branch lookup returned an unexpected shape.")
            if branch["protected"]:
                legacy = branch["protection"]["required_status_checks"]
                if legacy["enforcement_level"] != "off":
                    for check in legacy["checks"]:
                        app_id = check.get("app_id")
                        required.add(
                            (check["context"], None if app_id == -1 else app_id)
                        )
                    named = {context for context, _ in required}
                    required.update(
                        (context, None)
                        for context in legacy["contexts"]
                        if context not in named
                    )
        except (KeyError, TypeError) as error:
            raise RestGateError(
                "Required status check rules are unreadable."
            ) from error
        if any(not isinstance(context, str) for context, _ in required):
            raise RestGateError("Required status check rules are unreadable.")
        self._required_checks[base_ref] = required
        return required

    # {
    #   "責務": {"read_checks": "head commitのcheck runとcommit statusをgh pr checksと同じ形で返す"},
    #   "処理": ["1: check-runs(latest)とcombined statusを全件読み、gh pr checksと同じbucketへ分類する, 2: 必須checkで未報告のものをpending(EXPECTED)として加える"],
    #   "引数": {"入力": "head_sha: 固定したPR head, base_ref: 必須checkを決めるbase branch"},
    #   "戻り値": {"結果": "list[dict[str, object]]: name, state, bucket, workflowを持つ一覧"}
    # }
    def read_checks(self, head_sha: str, base_ref: str) -> list[dict[str, object]]:
        commit_path = f"{self.base_path}/commits/{head_sha}"
        checks: list[dict[str, object]] = []
        reported: set[tuple[str, int | None]] = set()
        seen_ids: set[int] = set()
        for run in self._read_counted(
            f"{commit_path}/check-runs", "check_runs", head_sha
        ):
            run_id, name = run.get("id"), run.get("name")
            status, conclusion = run.get("status"), run.get("conclusion")
            app = run.get("app")
            slug = app.get("slug") if isinstance(app, dict) else None
            if (
                type(run_id) is not int
                or run_id in seen_ids
                or run.get("head_sha") != head_sha
                or not isinstance(name, str)
                or not isinstance(status, str)
                or (status == "completed" and not isinstance(conclusion, str))
                or not isinstance(slug, str)
                or not slug
                or type(app.get("id")) is not int
            ):
                raise RestGateError("REST check run entry is incomplete or ambiguous.")
            seen_ids.add(run_id)
            state = conclusion if status == "completed" else status
            checks.append(
                {
                    "name": name,
                    "state": state.upper(),
                    "bucket": BUCKETS.get(state, "pending"),
                    # app checkだけが空。任意AIレビューのskipping判定に使う。
                    "workflow": slug if slug == ACTIONS_APP_SLUG else "",
                }
            )
            reported.update({(name, app["id"]), (name, None)})
        for status_entry in self._read_counted(
            f"{commit_path}/status", "statuses", head_sha
        ):
            context, state = status_entry.get("context"), status_entry.get("state")
            if not isinstance(context, str) or not isinstance(state, str):
                raise RestGateError("REST commit status entry is incomplete.")
            checks.append(
                {
                    "name": context,
                    "state": state.upper(),
                    "bucket": BUCKETS.get(state, "pending"),
                    "workflow": "",
                }
            )
            reported.add((context, None))
        for context, _ in sorted(
            self._read_required_checks(base_ref) - reported, key=str
        ):
            checks.append({"name": context, "state": "EXPECTED", "bucket": "pending"})
        return checks

    # {
    #   "責務": {"read_unresolved_threads": "CCRのreview thread一覧から未解決threadを欠落なく返す"},
    #   "処理": ["1: ccr/review_threadsを読み、各threadの形を検証する, 2: REST review commentを全ページ読み、どのthreadにも含まれないcommentがあれば一覧の打ち切りとみなして停止する, 3: 未解決threadの最初のcommentから投稿者・本文・URLを取り出す"],
    #   "引数": {"入力": "なし"},
    #   "戻り値": {"結果": "list[tuple[str, int | None, str, str, str]]: path, line, author, body, url"}
    # }
    def read_unresolved_threads(
        self,
    ) -> list[tuple[str, int | None, str, str, str]]:
        threads = self.read_json(
            f"{self.base_path}/pulls/{self.number}/ccr/review_threads"
        )
        if not isinstance(threads, list):
            raise RestGateError("Review thread lookup returned an unexpected shape.")
        covered: set[int] = set()
        for thread in threads:
            ids = thread.get("comment_ids") if isinstance(thread, dict) else None
            if (
                not isinstance(ids, list)
                or not ids
                or any(type(item) is not int for item in ids)
                or not isinstance(thread.get("resolved"), bool)
                or not isinstance(thread.get("path"), str)
                or not (thread.get("line") is None or type(thread["line"]) is int)
            ):
                raise RestGateError("Review thread entry is incomplete or ambiguous.")
            covered.update(ids)

        comments = {
            comment.get("id"): comment
            for comment in self._read_list(
                f"{self.base_path}/pulls/{self.number}/comments"
            )
        }
        if not comments.keys() <= covered:
            raise RestGateError(
                "Review thread list does not cover every review comment; it may be truncated."
            )

        unresolved = []
        for thread in threads:
            if thread["resolved"]:
                continue
            comment = comments.get(thread["comment_ids"][0], {})
            user = comment.get("user")
            author = user.get("login") if isinstance(user, dict) else None
            body, url = comment.get("body"), comment.get("html_url")
            line = thread["line"]
            if line is None:
                line = comment.get("original_line")
            if (
                not isinstance(author, str)
                or not isinstance(body, str)
                or not isinstance(url, str)
                or not (line is None or type(line) is int)
            ):
                raise RestGateError(
                    "An unresolved review thread has incomplete comment details."
                )
            unresolved.append((thread["path"], line, author, body, url))
        return unresolved
