"""merge gateの共通の型と合否判定。gh呼出しを持たず、GraphQL経路とREST経路で共有する。"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_DISPLAYED_TEXT_LENGTH = 2000
GIT_SHA1_HEX_LENGTH = 40
GIT_SHA256_HEX_LENGTH = 64
PR_HEAD_SHA_PATTERN = re.compile(
    rf"^(?:[0-9a-f]{{{GIT_SHA1_HEX_LENGTH}}}|[0-9a-f]{{{GIT_SHA256_HEX_LENGTH}}})$",
    re.IGNORECASE,
)
# 任意のAIレビューappが投稿するcheck(GitHub Actionsのworkflowではない)。必須checkではなく
# (doc/main保護方針.md)、無料枠切れではskippingになるため、その結果だけを許容する。失敗はmergeを止める。
ADVISORY_REVIEW_CHECK_NAMES = frozenset({"CodeRabbit", "Sourcery review"})


# {
#   "責務": {"PullRequestSnapshot": "CI・review確認の対象PRについて、merge前に検証した状態を一組で保持する"},
#   "フィールド": {"state": "GitHubが返したPR状態。merge gateではOPENだけを受け入れる", "mergeable": "GitHubが返した競合状態。merge gateではMERGEABLEだけを受け入れる", "head_sha": "CIとreview確認を固定するPR先端commitのSHA", "head_ref": "push Workflow Runを同名branchのrunだけに限定するPR head branch名", "is_draft": "GitHubが返したDraft状態。merge gateではFalseだけを受け入れる"}
# }
@dataclass(frozen=True)
class PullRequestSnapshot:
    state: str
    mergeable: str
    head_sha: str
    head_ref: str = ""
    is_draft: bool = False


# {
#   "責務": {"UnresolvedReviewThread": "mergeを止めたinline review指摘を、修正場所と投稿内容が分かる形で保持する"},
#   "フィールド": {"path": "指摘対象ファイルのリポジトリ内パス", "line": "指摘行。GitHubが行番号を返さない場合はNone", "author": "指摘を投稿したGitHub利用者名", "body": "未解決thread内の最初のreviewコメント本文", "url": "利用者が指摘を開くためのGitHub URL"}
# }
@dataclass(frozen=True)
class UnresolvedReviewThread:
    path: str
    line: int | None
    author: str
    body: str
    url: str


# {
#   "責務": {"MergeGateError": "PR状態・CI・reviewを安全に確認できずmergeを中止した理由をCLIへ伝える"},
#   "フィールド": {"args": "RuntimeErrorが保持する、利用者の次の確認を決める停止理由"}
# }
class MergeGateError(RuntimeError):
    pass


# {
#   "責務": {"_validate_snapshot": "取得元(gh pr view・REST)に共通のmerge前条件を確認する"},
#   "処理": ["1: 型を確認する, 2: OPEN・非Draft・MERGEABLE・有効なhead SHAでなければ停止する"],
#   "引数": {"入力": "state: PR状態, mergeability: 競合状態, head_sha: 先端commit, head_ref: head branch名, is_draft: Draftか"},
#   "戻り値": {"結果": "PullRequestSnapshot: 検証済みの状態"}
# }
def _validate_snapshot(
    state: object,
    mergeability: object,
    head_sha: object,
    head_ref: object,
    is_draft: object,
) -> PullRequestSnapshot:
    if (
        not isinstance(state, str)
        or not isinstance(mergeability, str)
        or not isinstance(head_sha, str)
    ):
        raise MergeGateError(
            "Pull request state lookup omitted state, mergeability, or head commit."
        )
    if not isinstance(head_ref, str) or not head_ref.strip():
        raise MergeGateError(
            "Pull request state lookup omitted the head branch; PR merge was stopped."
        )
    if state != "OPEN":
        raise MergeGateError(
            f"Pull request state is {state!r}, not OPEN; PR merge was stopped."
        )
    if not isinstance(is_draft, bool):
        raise MergeGateError(
            "Pull request state lookup omitted the draft status; PR merge was stopped."
        )
    if is_draft:
        raise MergeGateError(
            "Pull request is a draft; mark it ready for review on GitHub before running the merge gate "
            "(this tool does not change draft status). PR merge was stopped."
        )
    if mergeability != "MERGEABLE":
        raise MergeGateError(
            f"Pull request mergeability is {mergeability!r}, not MERGEABLE; PR merge was stopped."
        )
    if PR_HEAD_SHA_PATTERN.fullmatch(head_sha) is None:
        raise MergeGateError(
            "Pull request head commit is missing or invalid; PR merge was stopped."
        )

    return PullRequestSnapshot(state, mergeability, head_sha, head_ref, is_draft)


# {
#   "責務": {"_evaluate_status_checks": "取得元に共通のcheck合否判定を行う"},
#   "処理": ["1: 空・不正形を停止する, 2: 任意AIレビューのskipping以外のpass以外を停止する"],
#   "引数": {"入力": "response_data: name・state・bucket・workflowを持つcheck配列"},
#   "戻り値": {"結果": "list[dict[str, object]]: 検証済み一覧"}
# }
def _evaluate_status_checks(response_data: object) -> list[dict[str, object]]:
    if not isinstance(response_data, list):
        raise MergeGateError(
            "Pull request status check lookup returned an unexpected JSON shape."
        )
    if not response_data:
        raise MergeGateError(
            "GitHub reported no status checks; PR merge was stopped because CI is unverified."
        )

    invalid_checks: list[str] = []
    advisory_skipped: list[str] = []
    validated_checks: list[dict[str, object]] = []
    for check in response_data:
        if not isinstance(check, dict):
            raise MergeGateError(
                "Pull request status check lookup returned an invalid check entry."
            )
        check_name = check.get("name")
        check_state = check.get("state")
        check_bucket = check.get("bucket")
        if (
            not isinstance(check_name, str)
            or not isinstance(check_state, str)
            or not isinstance(check_bucket, str)
        ):
            raise MergeGateError(
                "Pull request status check entry omitted its name, state, or bucket."
            )
        validated_checks.append(check)
        if check_bucket == "pass":
            continue
        # Actionsのjobが同じ名前を使えるため、workflowが空のapp checkだけを対象にする。
        # workflow欄の欠落や文字列以外は信用しない。
        if (
            check_name in ADVISORY_REVIEW_CHECK_NAMES
            and check_bucket == "skipping"
            and check.get("workflow") == ""
        ):
            advisory_skipped.append(f"{check_name}: {check_bucket} ({check_state})")
            continue
        invalid_checks.append(f"{check_name}: {check_bucket} ({check_state})")

    if invalid_checks:
        details = "; ".join(invalid_checks)
        raise MergeGateError(
            "Every status check must pass; pending, failed, cancelled, skipped, and unknown checks "
            f"block merge. Current non-passing checks: {details}"
        )

    if advisory_skipped:
        print(
            "[INFO] Optional AI review checks did not run (for example, free quota exhausted): "
            + "; ".join(advisory_skipped),
            flush=True,
        )
        passed_count = len(validated_checks) - len(advisory_skipped)
        if passed_count == 0:
            raise MergeGateError(
                "Only optional AI review checks were reported; CI is unverified and merge was stopped."
            )
        print(
            f"[OK] All {passed_count} other reported status checks passed.", flush=True
        )
        return validated_checks
    print(
        f"[OK] All {len(validated_checks)} reported status checks passed.", flush=True
    )
    return validated_checks


# {
#   "責務": {"_decode_review_thread_page": "GraphQL応答の1ページを検証し、未解決指摘とpagination状態を取り出す"},
#   "処理": ["1: repositoryとPRが取得でき、PR stateがOPENであることを確認する", "2: 各threadの解決状態を確認し、未解決threadの位置・投稿者・本文・URLを検証する", "3: 次ページ有無とcursorの型を確認して検証済み情報を返す"],
#   "引数": {"入力": "response_data: gh api graphqlが返した1ページ分のJSON値"},
#   "戻り値": {"結果": "tuple[list[UnresolvedReviewThread], bool, str | None]: 未解決指摘、次ページ有無、次ページcursor"},
#   "エラー": ["MergeGateError: GraphQLエラー、必須項目欠落、または想定外のJSON形状"]
# }
def _decode_review_thread_page(
    response_data: object,
) -> tuple[list[UnresolvedReviewThread], bool, str | None]:
    if not isinstance(response_data, dict) or response_data.get("errors"):
        raise MergeGateError(
            "GitHub review-thread API returned an error; PR merge was stopped."
        )

    data = response_data.get("data")
    if not isinstance(data, dict):
        raise MergeGateError(
            "GitHub review-thread API omitted response data; PR merge was stopped."
        )
    repository_data = data.get("repository")
    if not isinstance(repository_data, dict):
        raise MergeGateError(
            "GitHub review-thread API could not resolve the repository; PR merge was stopped."
        )
    pull_request_data = repository_data.get("pullRequest")
    if not isinstance(pull_request_data, dict):
        raise MergeGateError(
            "GitHub review-thread API could not resolve the pull request; PR merge was stopped."
        )
    if pull_request_data.get("state") != "OPEN":
        raise MergeGateError(
            "GitHub review-thread API did not confirm an open pull request; PR merge was stopped."
        )

    thread_connection = pull_request_data.get("reviewThreads")
    if not isinstance(thread_connection, dict):
        raise MergeGateError(
            "GitHub review-thread API omitted the thread list; PR merge was stopped."
        )
    thread_nodes = thread_connection.get("nodes")
    page_info = thread_connection.get("pageInfo")
    if not isinstance(thread_nodes, list) or not isinstance(page_info, dict):
        raise MergeGateError(
            "GitHub review-thread API returned an invalid thread page; PR merge was stopped."
        )

    unresolved_threads: list[UnresolvedReviewThread] = []
    for thread in thread_nodes:
        if not isinstance(thread, dict) or not isinstance(
            thread.get("isResolved"), bool
        ):
            raise MergeGateError(
                "GitHub review-thread API returned an invalid thread status; PR merge was stopped."
            )
        if thread["isResolved"]:
            continue

        path = thread.get("path")
        line = thread.get("line")
        if line is None:
            line = thread.get("originalLine")
        if not isinstance(path, str) or (
            line is not None and not isinstance(line, int)
        ):
            raise MergeGateError(
                "GitHub returned an unresolved thread without a valid location."
            )

        comments = thread.get("comments")
        comment_nodes = comments.get("nodes") if isinstance(comments, dict) else None
        if (
            not isinstance(comment_nodes, list)
            or not comment_nodes
            or not isinstance(comment_nodes[0], dict)
        ):
            raise MergeGateError(
                "GitHub returned an unresolved thread without its review comment content."
            )
        first_comment = comment_nodes[0]
        body = first_comment.get("body")
        comment_url = first_comment.get("url")
        author_data = first_comment.get("author")
        author = author_data.get("login") if isinstance(author_data, dict) else None
        if (
            not isinstance(body, str)
            or not isinstance(comment_url, str)
            or not isinstance(author, str)
        ):
            raise MergeGateError(
                "GitHub returned an unresolved review comment with incomplete details."
            )
        unresolved_threads.append(
            UnresolvedReviewThread(path, line, author, body, comment_url)
        )

    has_next_page = page_info.get("hasNextPage")
    end_cursor = page_info.get("endCursor")
    if not isinstance(has_next_page, bool):
        raise MergeGateError(
            "GitHub review-thread API omitted pagination status; PR merge was stopped."
        )
    if end_cursor is not None and not isinstance(end_cursor, str):
        raise MergeGateError(
            "GitHub review-thread API returned an invalid pagination cursor; PR merge was stopped."
        )
    return unresolved_threads, has_next_page, end_cursor
