"""実読取器（LiveReader）とCLI（ready_issue_cli）を、偽のAPIと偽のgitで試験します（#682）。"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools import issue_context
from tools import ready_issue_cli as cli
from tools import ready_issue_live as live


# {"責務": "受入条件を満たすREADYなPacket本文を作る", "処理": ["必要な見出しと状態行を並べる"], "引数": [], "戻り値": {"result": "本文の文字列"}}
def _packet():
    # 役割: 受入条件を満たす実装Packet本文（依存なし）を作る
    lines = [
        "Spec-Status: READY",
        "Recommended-Agent: Luna",
        "Reasoning-Effort: high",
        "Depends-On: none",
        "Decision-Gaps: none",
        "",
    ]
    for name in ("成果物", "入出力", "手順", "テスト", "完了条件"):
        lines += [f"## {name}", "本文", ""]
    return "\n".join(lines)


# {"責務": "Issueメタデータ1件を作る", "処理": ["open状態の固定値で辞書にする"], "引数": {"number": "Issue番号", "labels": "ラベル名の列"}, "戻り値": {"result": "メタデータの辞書"}}
def _meta(number, labels=()):
    # 役割: Issueのメタデータ1件（open、ラベル名の列）を作る
    return {
        "number": number,
        "title": f"作業{number}",
        "state": "open",
        "labels": [{"name": n} for n in labels],
        "updated_at": "2026-12-24T00:00:00Z",
    }


SCRATCH = Path("E:/program_files/soft/claude/tmp")
MAIN = "a" * 40
MERGE = "c" * 40


# {"責務": "gh apiの呼出しをパスごとの応答に置き換える", "フィールド": {"routes": "経路と応答", "calls": "呼出しの記録"}}
class _FakeApi:
    # 役割: gh api の呼出しを、パスごとの応答で置き換える（呼出し回数を記録）

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, path):
        # 引数: path（APIパス）。戻り値: 登録された応答。未登録なら例外
        self.calls.append(path)
        for key, value in self.routes.items():
            exact = path == key or path.startswith(key + "?")
            if exact or (key == "repos/" and path.startswith(key)):
                if isinstance(value, Exception):
                    raise value
                return value(path) if callable(value) else value
        raise AssertionError(f"unexpected api path: {path}")


# {"責務": "閉じる宣言のPRを1ページで返すGraphQLの偽物を作る", "処理": ["固定の応答を返す関数を作る"], "引数": {"nodes": "PRのnodeの列"}, "戻り値": {"result": "偽のgraphql関数"}}
def _closing(nodes=()):
    # 役割: 閉じる宣言のPRを1ページで返すGraphQLの偽物を作る
    connection = {
        "nodes": list(nodes),
        "pageInfo": {"hasNextPage": False, "endCursor": None},
    }
    issue = {"closedByPullRequestsReferences": connection}
    return lambda query, variables: {"data": {"repository": {"issue": issue}}}


# {"責務": "gitの呼出しを引数ごとの結果に置き換える", "フィールド": {"table": "引数の接頭辞と結果", "calls": "呼出しの記録"}}
class _FakeGit:
    # 役割: git の呼出しを、引数ごとの (終了コード, 出力) で置き換える

    def __init__(self, table):
        self.table = table
        self.calls = []

    def __call__(self, args):
        # 引数: args（git引数の列）。戻り値: (終了コード, 出力)
        self.calls.append(list(args))
        for prefix, result in self.table.items():
            if list(args[: len(prefix)]) == list(prefix):
                return result
        raise AssertionError(f"unexpected git: {args}")


# {"責務": "RESTのIssue応答の最小形を作る", "処理": ["固定値に指定の値を重ねる"], "引数": {"number": "Issue番号", "body": "本文", "state": "状態", "state_reason": "閉じた理由", "extra": "追加の項目"}, "戻り値": {"result": "応答の辞書"}}
def _raw_issue(number, body="", state="closed", state_reason="completed", **extra):
    # 役割: REST の issues/{n} 応答の最小形を作る
    raw = {
        "number": number,
        "title": f"依存{number}",
        "html_url": f"u{number}",
        "state": state,
        "state_reason": state_reason,
        "labels": [],
        "body": body,
        "updated_at": "u",
    }
    raw.update(extra)
    return raw


class TestLiveReader(unittest.TestCase):
    def test_read_issue_maps_fields(self):
        api = _FakeApi({"repos/": _raw_issue(5, body="本文")})
        reader = live.LiveReader(api=api, git=_FakeGit({}))
        issue = reader.read_issue(5)
        self.assertEqual("本文", issue["body"])
        self.assertEqual("completed", issue["state_reason"])

    def test_read_issue_rejects_pull_request(self):
        api = _FakeApi({"repos/": _raw_issue(5, pull_request={"url": "x"})})
        with self.assertRaises(ValueError):
            live.LiveReader(api=api, git=_FakeGit({})).read_issue(5)

    # {"責務": "偽のPRとtimelineから依存#5の事実を読む", "処理": ["経路を組み立てる", "read_dependencyを呼ぶ"], "引数": {"pulls": "PR番号からhead・参照元・headのリポジトリ・merge済みかへの辞書", "closing": "閉じる宣言のnode"}, "戻り値": {"result": "依存の辞書"}}
    def _dependency(self, pulls, closing=()):
        # 引数: pulls（番号から(head, 参照元リポジトリ, merged)）、closing（閉じる宣言のnode）。戻り値: 依存#5の事実
        repo = "repos/tomiya7688/AI_game_player"
        events = [{"event": "labeled"}]
        routes = {}
        for number, (ref, source, head_repo, merged) in pulls.items():
            events.append(
                {
                    "event": "cross-referenced",
                    "source": {
                        "issue": {
                            "number": number,
                            "pull_request": {},
                            "repository_url": f"https://api.github.com/repos/{source}",
                        }
                    },
                }
            )
            routes[f"{repo}/pulls/{number}"] = {
                "merged_at": "t" if merged else None,
                "merge_commit_sha": f"{number:040d}",
                "head": {"ref": ref, "repo": {"full_name": head_repo}},
            }
        routes[f"{repo}/issues/5/timeline"] = events
        routes[f"{repo}/issues/5/comments"] = []
        routes[f"{repo}/issues/5"] = _raw_issue(5, body="x")
        reader = live.LiveReader(
            api=_FakeApi(routes), git=_FakeGit({}), graphql=_closing(closing)
        )
        return reader.read_dependency(5)

    def test_only_implementation_branch_pull_is_evidence(self):
        own = "tomiya7688/AI_game_player"
        dep = self._dependency(
            {
                959: ("claude/issue-941-spd-recovery", own, own, True),
                960: ("claude/issue-50-other", own, own, True),
                1088: ("claude/issue-5-packet-parser", own, own, True),
                1089: ("codex/issue-5-fix", own, own, True),
            }
        )
        self.assertEqual((f"{1088:040d}", f"{1089:040d}"), dep["merged_commits"])

    def test_unrelated_fork_and_foreign_pulls_are_ignored(self):
        own = "tomiya7688/AI_game_player"
        dep = self._dependency(
            {
                959: ("claude/issue-941-spd-recovery", own, own, True),
                10: ("claude/issue-5-x", own, "someone/fork", True),
                11: ("claude/issue-5-x", "someone/other", own, True),
            }
        )
        self.assertEqual((), dep["merged_commits"])
        self.assertFalse(dep["has_unmerged_implementation"])

    def test_unmerged_implementation_pull_is_not_evidence(self):
        own = "tomiya7688/AI_game_player"
        dep = self._dependency({12: ("claude/issue-5-x", own, own, False)})
        self.assertEqual((), dep["merged_commits"])
        self.assertTrue(dep["has_unmerged_implementation"])

    def test_closing_reference_is_evidence_only_from_own_repository(self):
        own = "tomiya7688/AI_game_player"
        nodes = [
            {
                "number": n,
                "merged": True,
                "mergeCommit": {"oid": oid},
                "repository": {"nameWithOwner": name},
            }
            for n, oid, name in ((3, MERGE, own.lower()), (4, MAIN, "a/b"))
        ]
        self.assertEqual((MERGE,), self._dependency({}, nodes)["merged_commits"])

    def test_closing_reference_errors_and_endless_pages_are_refused(self):
        endless = {
            "nodes": [],
            "pageInfo": {"hasNextPage": True, "endCursor": "x"},
        }
        for response in (
            {"errors": [{"message": "x"}]},
            {"data": {"repository": {"issue": None}}},
            {
                "data": {
                    "repository": {"issue": {"closedByPullRequestsReferences": endless}}
                }
            },
        ):
            reader = live.LiveReader(
                api=_FakeApi({}), git=_FakeGit({}), graphql=lambda q, v: response
            )
            with self.assertRaises((ValueError, TypeError)):
                reader._closing_pulls(5)

    def test_non_list_page_is_refused(self):
        reader = live.LiveReader(
            api=_FakeApi({"x": {"message": "Not Found"}}), git=_FakeGit({})
        )
        with self.assertRaises(ValueError):
            reader._all_pages("x")

    def test_design_only_dependency_reads_comments(self):
        routes = {
            "repos/tomiya7688/AI_game_player/issues/6/timeline": [],
            "repos/tomiya7688/AI_game_player/issues/6/comments": [
                {"id": 77, "author_association": "MEMBER"}
            ],
            "repos/tomiya7688/AI_game_player/issues/6": _raw_issue(6, body="設計"),
        }
        dep = live.LiveReader(
            api=_FakeApi(routes), git=_FakeGit({}), graphql=_closing()
        ).read_dependency(6)
        self.assertEqual((), dep["merged_commits"])
        self.assertEqual(
            [{"comment_id": 77, "author_association": "MEMBER"}], dep["approvals"]
        )
        self.assertEqual(64, len(dep["body_sha256"]))

    def test_incomplete_pagination_is_refused(self):
        full_page = [{"event": "labeled"}] * 100
        routes = {"repos/tomiya7688/AI_game_player/issues/7/timeline": full_page}
        reader = live.LiveReader(api=_FakeApi(routes), git=_FakeGit({}))
        with self.assertRaises(ValueError):
            reader._all_pages("repos/tomiya7688/AI_game_player/issues/7/timeline")

    def test_ancestor_check_maps_exit_codes(self):
        git = _FakeGit({("merge-base",): (0, "")})
        reader = live.LiveReader(api=_FakeApi({}), git=git)
        self.assertTrue(reader.ancestor_check(MERGE, MAIN))
        git.table = {("merge-base",): (1, "")}
        self.assertFalse(reader.ancestor_check(MERGE, MAIN))
        git.table = {("merge-base",): (128, "")}
        self.assertIsNone(reader.ancestor_check(MERGE, MAIN))

    def test_ancestor_check_rejects_bad_sha_without_git(self):
        git = _FakeGit({})
        self.assertIsNone(
            live.LiveReader(api=_FakeApi({}), git=git).ancestor_check("zz", MAIN)
        )
        self.assertEqual([], git.calls)

    def test_pinned_main_requires_fetch_and_sha(self):
        ok = _FakeGit({("fetch",): (0, ""), ("rev-parse",): (0, MAIN + "\n")})
        self.assertEqual(MAIN, live.LiveReader(api=_FakeApi({}), git=ok).pinned_main())
        bad = _FakeGit({("fetch",): (1, "")})
        with self.assertRaises(ValueError):
            live.LiveReader(api=_FakeApi({}), git=bad).pinned_main()


# {"責務": "CLI試験用の読取器", "フィールド": {"bodies": "番号ごとの本文", "main": "main SHA", "reads": "読取回数", "updated": "更新時刻"}}
class _FakeLive:
    # 役割: CLIの試験用の読取器（本文・依存・祖先・main を固定値で返す）

    def __init__(self, bodies, main=MAIN):
        self.bodies = bodies
        self.main = main
        self.reads = 0
        self.updated = "u"

    # {"責務": "固定の本文からIssueを返す", "処理": ["本文と固定の属性を辞書にする"], "引数": {"number": "Issue番号"}, "戻り値": {"result": "Issueの辞書"}}
    def read_issue(self, number):
        # 引数: number。戻り値: 本文などの辞書
        self.reads += 1
        body = self.bodies[number]
        return {
            "number": number,
            "title": f"t{number}",
            "url": f"u{number}",
            "state": "open",
            "body": body,
            "updated_at": self.updated,
        }

    # {"責務": "偽の依存の事実を返す", "処理": ["固定の値を返すか、想定外なら失敗させる"], "引数": {"number": "Issue番号"}, "戻り値": {"result": "依存の辞書"}}
    def read_dependency(self, number):
        # 引数: number。依存は使わないため未対応なら例外
        raise AssertionError("no dependency expected")

    # {"責務": "祖先判定を常に真で返す", "処理": ["真を返す"], "引数": {"commit": "commit", "pinned": "main SHA"}, "戻り値": {"result": "真"}}
    def ancestor_check(self, commit, pinned):
        # 引数: commit, pinned。依存を使わないため常に真
        return True

    # {"責務": "固定のmain SHAを返す", "処理": ["保持した値を返す"], "引数": [], "戻り値": {"result": "main SHA"}}
    def pinned_main(self):
        # 戻り値: 固定のmain SHA
        return self.main


# {"責務": "CLIの試験用の依存束を作る", "処理": ["偽の関数をCliDepsにまとめる"], "引数": {"out": "出力先", "reader": "偽の読取器", "metadata": "Issue一覧", "claimed": "占有番号", "has_claim": "着手コメント判定"}, "戻り値": {"result": "CliDeps"}}
def _deps(out, reader, metadata, claimed=(), has_claim=lambda n: False):
    # 役割: CLIの試験用の依存束を作る
    return cli.CliDeps(
        fetch_metadata=lambda: metadata,
        fetch_claimed=lambda: set(claimed),
        has_claim=has_claim,
        reader=reader,
        out_dir=out,
    )


class TestCli(unittest.TestCase):
    # {"責務": "試験用の一時ディレクトリを作る", "処理": ["一時ディレクトリを用意する"], "引数": [], "戻り値": []}
    def setUp(self):
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.out = Path(tempfile.mkdtemp(dir=SCRATCH))

    # {"責務": "一時ディレクトリを削除する", "処理": ["ディレクトリを消す"], "引数": [], "戻り値": []}
    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

    # {"責務": "書かれたmanifestを読む", "処理": ["JSONとして読む"], "引数": [], "戻り値": {"result": "manifestの辞書"}}
    def _manifest(self):
        return json.loads(
            (self.out / "next_issue.manifest.json").read_text(encoding="utf-8")
        )

    def test_selected_writes_pack_and_exits_zero(self):
        reader = _FakeLive({1: _packet()})
        code = cli.run(None, None, 8000, deps=_deps(self.out, reader, [_meta(1)]))
        self.assertEqual(0, code)
        self.assertTrue((self.out / "next_issue.md").exists())
        self.assertTrue(self._manifest()["valid"])

    def test_issue_not_ready_is_do_not_implement_and_invalidates_old_pack(self):
        (self.out / "next_issue.md").write_text("old", encoding="utf-8")
        reader = _FakeLive({1: "no packet"})
        code = cli.run(1, None, 8000, deps=_deps(self.out, reader, [_meta(1)]))
        self.assertEqual(2, code)
        self.assertFalse((self.out / "next_issue.md").exists())
        self.assertFalse(self._manifest()["valid"])

    def test_api_failure_exits_one_and_removes_old_pack(self):
        (self.out / "next_issue.md").write_text("old", encoding="utf-8")

        class Broken(_FakeLive):
            # {"責務": "固定のmain SHAを返す", "処理": ["保持した値を返す"], "引数": [], "戻り値": {"result": "main SHA"}}
            def pinned_main(self):
                raise ValueError("network down")

        code = cli.run(None, None, 8000, deps=_deps(self.out, Broken({}), []))
        self.assertEqual(1, code)
        self.assertFalse((self.out / "next_issue.md").exists())

    def test_incomplete_search_writes_cursor_and_next_run_continues(self):
        meta = [_meta(n) for n in range(100, 121)]
        bodies = {n: "no packet" for n in range(100, 120)}
        bodies[120] = _packet()
        self.assertEqual(
            2, cli.run(None, None, 8000, deps=_deps(self.out, _FakeLive(bodies), meta))
        )
        cursor_file = self.out / "next_issue.cursor.json"
        self.assertEqual(
            20, json.loads(cursor_file.read_text(encoding="utf-8"))["next_index"]
        )
        code = cli.run(
            None, str(cursor_file), 8000, deps=_deps(self.out, _FakeLive(bodies), meta)
        )
        self.assertEqual(0, code)

    def test_changed_issue_before_write_invalidates_pack(self):
        class Changing(_FakeLive):
            # {"責務": "固定の本文からIssueを返す", "処理": ["本文と固定の属性を辞書にする"], "引数": {"number": "Issue番号"}, "戻り値": {"result": "Issueの辞書"}}
            def read_issue(self, number):
                result = super().read_issue(number)
                if self.reads >= 2:
                    result["updated_at"] = "changed"
                return result

        code = cli.run(
            None, None, 8000, deps=_deps(self.out, Changing({1: _packet()}), [_meta(1)])
        )
        self.assertEqual(2, code)
        self.assertFalse(self._manifest()["valid"])

    def test_unexpected_error_exits_one_and_invalidates_pack(self):
        (self.out / "next_issue.md").write_text("old", encoding="utf-8")

        class Broken(_FakeLive):
            # {"責務": "固定のmain SHAを返す", "処理": ["保持した値を返す"], "引数": [], "戻り値": {"result": "main SHA"}}
            def pinned_main(self):
                raise AttributeError("unexpected shape")

        code = cli.run(None, None, 8000, deps=_deps(self.out, Broken({}), []))
        self.assertEqual(1, code)
        self.assertFalse((self.out / "next_issue.md").exists())
        self.assertFalse(self._manifest()["valid"])

    def test_claim_appearing_before_write_invalidates_pack(self):
        answers = iter([False, True])
        deps = _deps(
            self.out,
            _FakeLive({1: _packet()}),
            [_meta(1)],
            has_claim=lambda n: next(answers),
        )
        self.assertEqual(2, cli.run(None, None, 8000, deps=deps))
        self.assertFalse((self.out / "next_issue.md").exists())
        self.assertFalse(self._manifest()["valid"])

    def test_claims_do_not_shift_cursor_position(self):
        meta = [_meta(n) for n in range(100, 122)]
        bodies = {n: "no packet" for n in range(100, 121)}
        bodies[121] = _packet()
        cli.run(None, None, 8000, deps=_deps(self.out, _FakeLive(bodies), meta))
        cursor_file = str(self.out / "next_issue.cursor.json")
        # 次の起動までに読了済みの2件が占有されても、21件目以降を飛ばさない
        deps = _deps(self.out, _FakeLive(bodies), meta, claimed=(100, 101))
        self.assertEqual(0, cli.run(None, cursor_file, 8000, deps=deps))
        self.assertEqual(121, self._manifest()["issue"])

    def test_claimed_candidate_is_skipped(self):
        meta = [_meta(1, ["P1"]), _meta(2)]
        reader = _FakeLive({1: _packet(), 2: _packet()})
        code = cli.run(
            None,
            None,
            8000,
            deps=_deps(self.out, reader, meta, has_claim=lambda n: n == 1),
        )
        self.assertEqual(0, code)
        self.assertEqual(
            2,
            json.loads(
                (self.out / "next_issue.manifest.json").read_text(encoding="utf-8")
            )["issue"],
        )

    def test_truncated_body_is_not_implementable(self):
        reader = _FakeLive({1: _packet() + "x" * 9000})
        code = cli.run(None, None, 8000, deps=_deps(self.out, reader, [_meta(1)]))
        self.assertEqual(2, code)
        self.assertFalse(self._manifest()["implementation_allowed"])

    def test_issue_context_main_delegates_to_ready_cli(self):
        original = cli.default_deps
        cli.default_deps = lambda: _deps(
            self.out, _FakeLive({1: _packet()}), [_meta(1)]
        )
        try:
            self.assertEqual(0, issue_context.main(["--ready"]))
        finally:
            cli.default_deps = original


if __name__ == "__main__":
    unittest.main()
