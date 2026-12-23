"""実読取器（LiveReader）とCLI（ready_issue_cli）を、偽のAPIと偽のgitで試験します（#682）。"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools import issue_context
from tools import ready_issue_cli as cli
from tools import ready_issue_live as live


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


class _FakeApi:
    # 役割: gh api の呼出しを、パスごとの応答で置き換える（呼出し回数を記録）

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, path):
        # 引数: path（APIパス）。戻り値: 登録された応答。未登録なら例外
        self.calls.append(path)
        for key, value in self.routes.items():
            if path.startswith(key):
                if isinstance(value, Exception):
                    raise value
                return value(path) if callable(value) else value
        raise AssertionError(f"unexpected api path: {path}")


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

    def test_merged_pull_request_gives_merge_commit(self):
        events = [
            {"event": "labeled"},
            {
                "event": "cross-referenced",
                "source": {"issue": {"number": 9, "pull_request": {}}},
            },
        ]
        routes = {
            "repos/tomiya7688/AI_game_player/issues/5/timeline": events,
            "repos/tomiya7688/AI_game_player/pulls/9": {
                "merged_at": "t",
                "merge_commit_sha": MERGE,
            },
            "repos/tomiya7688/AI_game_player/issues/5": _raw_issue(5, body="x"),
        }
        dep = live.LiveReader(api=_FakeApi(routes), git=_FakeGit({})).read_dependency(5)
        self.assertEqual(MERGE, dep["merged_commit"])
        self.assertEqual([], dep["approvals"])

    def test_design_only_dependency_reads_comments(self):
        routes = {
            "repos/tomiya7688/AI_game_player/issues/6/timeline": [],
            "repos/tomiya7688/AI_game_player/issues/6/comments": [
                {"id": 77, "author_association": "MEMBER"}
            ],
            "repos/tomiya7688/AI_game_player/issues/6": _raw_issue(6, body="設計"),
        }
        dep = live.LiveReader(api=_FakeApi(routes), git=_FakeGit({})).read_dependency(6)
        self.assertIsNone(dep["merged_commit"])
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


class _FakeLive:
    # 役割: CLIの試験用の読取器（本文・依存・祖先・main を固定値で返す）

    def __init__(self, bodies, main=MAIN):
        self.bodies = bodies
        self.main = main
        self.reads = 0
        self.updated = "u"

    def read_issue(self, number):
        # 引数: number。戻り値: 本文などの辞書
        self.reads += 1
        body = self.bodies[number]
        return {
            "number": number,
            "title": f"t{number}",
            "url": f"u{number}",
            "body": body,
            "updated_at": self.updated,
        }

    def read_dependency(self, number):
        # 引数: number。依存は使わないため未対応なら例外
        raise AssertionError("no dependency expected")

    def ancestor_check(self, commit, pinned):
        # 引数: commit, pinned。依存を使わないため常に真
        return True

    def pinned_main(self):
        # 戻り値: 固定のmain SHA
        return self.main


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
    def setUp(self):
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.out = Path(tempfile.mkdtemp(dir=SCRATCH))

    def tearDown(self):
        shutil.rmtree(self.out, ignore_errors=True)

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
