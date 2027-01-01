"""GraphQLが使えない環境のREST経路を、偽のghで検証する。networkは使わない。"""

from __future__ import annotations

import copy
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from subprocess import CompletedProcess
from unittest.mock import patch

from tools import finish_pr_merge

URL = "https://github.com/owner/repo/pull/7"
HEAD = "a" * 40
MERGE_SHA = "b" * 40
GRAPHQL_REFUSAL = "HTTP 403: GitHub GraphQL is not available from Claude Code sessions"


# {
#   "責務": {"FakeGh": "endpointごとの応答を返し、merge呼出しを記録する偽のgh"},
#   "フィールド": {"値": "pull・runs・statuses・threads・comments・rules: REST応答の元データ, merges: merge引数"}
# }
class FakeGh:
    # {
    #   "責務": {"__init__": "すべて合格する初期応答を作る"},
    #   "処理": ["すべて合格する初期応答を作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.pull = {
            "number": 7,
            "state": "open",
            "merged": False,
            "draft": False,
            "mergeable": True,
            "mergeable_state": "clean",
            "head": {"sha": HEAD, "ref": "topic"},
            "base": {"ref": "main"},
        }
        self.runs = [self.run(1, "unit")]
        self.statuses: list[dict] = []
        self.threads: list[dict] = []
        self.comments: list[dict] = []
        self.rules = [
            {
                "type": "required_status_checks",
                "parameters": {
                    "required_status_checks": [
                        {"context": "unit", "integration_id": 15368}
                    ]
                },
            }
        ]
        self.branch = {"protected": False}
        self.merges: list[list[str]] = []
        self.failing: str | None = None
        self.next_head: str | None = None

    # {
    #   "責務": {"run": "成功したcheck runを作る"},
    #   "処理": ["成功したcheck runを作る"],
    #   "引数": {"入力": "run_id: ID, name: check名, overrides: 置換項目"},
    #   "戻り値": {"結果": "dict: check run"}
    # }
    @staticmethod
    def run(run_id: int, name: str, **overrides: object) -> dict:
        return {
            "id": run_id,
            "name": name,
            "head_sha": HEAD,
            "status": "completed",
            "conclusion": "success",
            "app": {"id": 15368, "slug": "github-actions"},
            **overrides,
        }

    # {
    #   "責務": {"__call__": "_run_ghの代わりに引数から応答を返す"},
    #   "処理": ["_run_ghの代わりに引数から応答を返す"],
    #   "引数": {"入力": "arguments: gh引数, timeout_seconds: 未使用"},
    #   "戻り値": {"結果": "CompletedProcess[str]: 応答"}
    # }
    def __call__(
        self, arguments: list[str], timeout_seconds: int
    ) -> CompletedProcess[str]:
        if arguments[0] == "pr":
            return CompletedProcess(arguments, 1, "", GRAPHQL_REFUSAL)
        if arguments[2] == "PUT":
            self.merges.append(arguments)
            self.pull.update(state="closed", merged=True, merge_commit_sha=MERGE_SHA)
            return CompletedProcess(arguments, 0, "{}", "")
        endpoint = arguments[3]
        if self.failing and self.failing in endpoint:
            return CompletedProcess(arguments, 1, "", "HTTP 404: Not Found")
        path, _, query = endpoint.removeprefix("repos/owner/repo/").partition("?")
        page = int(query.rpartition("page=")[2] or 1) if query else 1
        window = slice((page - 1) * 100, page * 100)
        if path == "pulls/7":
            body: object = copy.deepcopy(self.pull)
            if self.next_head:
                self.pull["head"]["sha"] = self.next_head
        elif path.endswith("/check-runs"):
            body = {"total_count": len(self.runs), "check_runs": self.runs[window]}
        elif path.endswith("/status"):
            body = {
                "sha": HEAD,
                "total_count": len(self.statuses),
                "statuses": self.statuses[window],
            }
        elif path == "pulls/7/ccr/review_threads":
            body = self.threads
        elif path == "pulls/7/comments":
            body = self.comments[window]
        elif path == "rules/branches/main":
            body = self.rules[window]
        elif path == "branches/main":
            body = self.branch
        else:
            raise AssertionError(endpoint)
        return CompletedProcess(arguments, 0, json.dumps(body), "")


# {
#   "責務": {"FinishPullRequestRestTests": "REST経路の合格条件と安全停止を確認する"},
#   "フィールド": {"値": "gh: 偽のgh"}
# }
class FinishPullRequestRestTests(unittest.TestCase):
    # {
    #   "責務": {"setUp": "workflow検証と待機を置き換える"},
    #   "処理": ["workflow検証と待機を置き換える"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.gh = FakeGh()
        clock = [0.0]
        for target, replacement in (
            ("_run_gh", self.gh),
            ("_require_workflow_runs", lambda *arguments: None),
            ("_sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds)),
            ("_monotonic", lambda: clock[0]),
        ):
            patcher = patch(f"tools.finish_pr_merge.{target}", replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    # {
    #   "責務": {"invoke": "merge gateを実行する"},
    #   "処理": ["merge gateを実行する"],
    #   "引数": {},
    #   "戻り値": {"結果": "tuple[int, str]: 終了codeと出力"}
    # }
    def invoke(self) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = finish_pr_merge.main([URL])
        return code, output.getvalue()

    # {
    #   "責務": {"assert_stopped": "mergeせず停止し理由を表示することを確認する"},
    #   "処理": ["mergeせず停止し理由を表示することを確認する"],
    #   "引数": {"入力": "expected: 出力に含まれる文"},
    #   "戻り値": []
    # }
    def assert_stopped(self, expected: str) -> None:
        code, output = self.invoke()
        self.assertEqual(3, code, output)
        self.assertIn(expected, output)
        self.assertEqual([], self.gh.merges)

    def test_merges_with_pinned_head_sha(self) -> None:
        self.gh.runs.append(
            self.gh.run(
                2, "CodeRabbit", conclusion="neutral", app={"id": 1, "slug": "bot"}
            )
        )
        code, output = self.invoke()
        self.assertEqual(0, code, output)
        self.assertEqual(
            [
                "api",
                "--method",
                "PUT",
                "repos/owner/repo/pulls/7/merge",
                "-f",
                "merge_method=merge",
                "-f",
                f"sha={HEAD}",
            ],
            self.gh.merges[0],
        )

    def test_other_failure_does_not_fall_back(self) -> None:
        with patch(
            "tools.finish_pr_merge._run_gh",
            return_value=CompletedProcess([], 1, "", "HTTP 403: forbidden"),
        ) as run_gh:
            code, _ = self.invoke()
        self.assertEqual(3, code)
        self.assertEqual(1, run_gh.call_count)

    def test_non_passing_checks_stop(self) -> None:
        cases = {
            "failure": {"conclusion": "failure"},
            "skipped": {"conclusion": "skipped"},
            "stale": {"conclusion": "stale"},
            "never finishes": {"status": "queued", "conclusion": None},
        }
        for label, overrides in cases.items():
            with self.subTest(label):
                self.gh.runs = [self.gh.run(1, "unit", **overrides)]
                self.assert_stopped("merge")

    def test_failing_status_and_failure_beyond_first_page_stop(self) -> None:
        self.gh.statuses = [{"context": "lint", "state": "failure"}]
        self.assert_stopped("lint: fail")
        self.gh.statuses = []
        self.gh.runs = [self.gh.run(i, "unit") for i in range(1, 101)]
        self.gh.runs.append(self.gh.run(101, "late", conclusion="failure"))
        self.assert_stopped("late: fail")

    def test_missing_required_check_stops(self) -> None:
        self.gh.runs = [self.gh.run(1, "other")]
        self.assert_stopped("did not finish in time")
        self.gh.runs = [self.gh.run(1, "unit", app={"id": 2, "slug": "x"})]
        self.assert_stopped("did not finish in time")

    def test_missing_legacy_required_check_stops(self) -> None:
        self.gh.branch = {
            "protected": True,
            "protection": {
                "required_status_checks": {
                    "enforcement_level": "everyone",
                    "contexts": ["legacy"],
                    "checks": [],
                }
            },
        }
        self.assert_stopped("did not finish in time")

    def test_no_checks_stop(self) -> None:
        self.gh.runs, self.gh.rules = [], []
        self.assert_stopped("no status checks")

    def test_unreadable_information_stops(self) -> None:
        for endpoint in (
            "check-runs",
            "/status",
            "review_threads",
            "pulls/7/comments",
            "rules/branches",
            "branches/main",
        ):
            with self.subTest(endpoint):
                self.gh.failing = endpoint
                self.assert_stopped("HTTP 404")

    def test_unresolved_thread_stops(self) -> None:
        self.gh.threads = [
            {"resolved": False, "path": "a.py", "line": None, "comment_ids": [11]}
        ]
        self.gh.comments = [
            {
                "id": 11,
                "body": "fix this",
                "html_url": "https://example.invalid/11",
                "user": {"login": "reviewer"},
                "original_line": 4,
            }
        ]
        self.assert_stopped("a.py:4 (@reviewer)")

    def test_truncated_thread_list_stops(self) -> None:
        self.gh.comments = [{"id": 11}]
        self.assert_stopped("truncated")

    def test_pull_request_conditions_stop(self) -> None:
        cases = {
            "draft": {"draft": True},
            "UNKNOWN": {"mergeable": None},
            "CONFLICTING": {"mergeable": False},
            "behind": {"mergeable_state": "behind"},
            "dirty": {"mergeable_state": "dirty"},
            "'unknown'": {"mergeable_state": "unknown"},
            "CLOSED": {"state": "closed"},
        }
        original = dict(self.gh.pull)
        for expected, overrides in cases.items():
            with self.subTest(expected):
                self.gh.pull = {**original, **overrides}
                self.assert_stopped(expected)

    def test_blocked_with_pending_check_merges_after_checks_pass(self) -> None:
        self.gh.pull["mergeable_state"] = "blocked"
        self.gh.runs = [self.gh.run(1, "unit", status="in_progress", conclusion=None)]

        # {
        #   "責務": {"finish_checks": "待機中にcheckを成功させ、PRをcleanにする"},
        #   "処理": ["待機中にcheckを成功させ、PRをcleanにする"],
        #   "引数": {"入力": "seconds: 未使用"},
        #   "戻り値": []
        # }
        def finish_checks(seconds: float) -> None:
            self.gh.runs = [self.gh.run(1, "unit")]
            self.gh.pull["mergeable_state"] = "clean"

        with patch("tools.finish_pr_merge._sleep", finish_checks):
            code, output = self.invoke()
        self.assertEqual(0, code, output)
        self.assertEqual(1, len(self.gh.merges))

    def test_still_blocked_before_merge_stops(self) -> None:
        self.gh.pull["mergeable_state"] = "blocked"
        self.assert_stopped("merge state is 'blocked'")

    def test_changed_head_stops(self) -> None:
        self.gh.next_head = "c" * 40
        self.assert_stopped("head changed")


if __name__ == "__main__":
    unittest.main()
