"""Ready判定を自動選択と8k packへ接続する選択器（#682）の試験です。"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools import ready_issue_selection as rs

SCRATCH = Path("E:/program_files/soft/claude/tmp")
REPO = "tomiya7688/AI_game_player"
MAIN = "a" * 40
NEW_MAIN = "b" * 40
SECTIONS = ("成果物", "入出力", "手順", "テスト", "完了条件")


# {"責務": "受入条件を満たすREADYなPacket本文を作る", "処理": ["必要な見出しと状態行を並べる"], "引数": [], "戻り値": {"result": "本文の文字列"}}
def _packet(status="READY", depends="none", gaps="none", extra=""):
    # 役割: 受入条件を満たす実装Packet本文を組み立てる（metadataと5見出し）
    lines = [
        f"Spec-Status: {status}",
        "Recommended-Agent: Luna",
        "Reasoning-Effort: high",
        f"Depends-On: {depends}",
        f"Decision-Gaps: {gaps}",
    ]
    if extra:
        lines.append(extra)
    lines.append("")
    for name in SECTIONS:
        lines += [f"## {name}", "本文", ""]
    return "\n".join(lines)


# {"責務": "Issueメタデータ1件を作る", "処理": ["open状態の固定値で辞書にする"], "引数": {"number": "Issue番号", "labels": "ラベル名の列"}, "戻り値": {"result": "メタデータの辞書"}}
def _meta(number, labels=(), title=None, updated="2026-12-24T00:00:00Z"):
    # 役割: Issueのメタデータ1件を作る（open、ラベル名の列）
    return {
        "number": number,
        "title": title or f"作業{number}",
        "state": "open",
        "labels": [{"name": name} for name in labels],
        "updated_at": updated,
    }


# {"責務": "選択器試験用の読取器", "フィールド": {"bodies": "番号ごとの本文", "deps": "番号ごとの依存", "calls": "読取の記録"}}
class _Fake:
    # 役割: 本文・依存の読取を記録し、呼び出し回数を数えるテスト用の読取器

    def __init__(self, bodies, deps=None):
        self.bodies = bodies
        self.deps = deps or {}
        self.issue_calls = []
        self.dep_calls = []

    # {"責務": "固定の本文からIssueを返す", "処理": ["本文と固定の属性を辞書にする"], "引数": {"number": "Issue番号"}, "戻り値": {"result": "Issueの辞書"}}
    def read_issue(self, number):
        # 引数: number。戻り値: 本文の辞書。呼び出し回数を記録する
        self.issue_calls.append(number)
        return {"number": number, "body": self.bodies[number], "updated_at": "u"}

    # {"責務": "偽の依存の事実を返す", "処理": ["固定の値を返すか、想定外なら失敗させる"], "引数": {"number": "Issue番号"}, "戻り値": {"result": "依存の辞書"}}
    def read_dependency(self, number):
        # 引数: number。戻り値: 依存の事実の辞書。呼び出し回数を記録する
        self.dep_calls.append(number)
        return self.deps[number]


# {"責務": "完了した依存の事実を作る", "処理": ["固定値に指定の値を重ねる"], "引数": {"number": "Issue番号", "extra": "上書きする値"}, "戻り値": {"result": "依存の辞書"}}
def _closed_dep(number, **extra):
    # 役割: 完了して閉じた依存の既定値を作る
    base = {
        "number": number,
        "title": f"依存{number}",
        "labels": [],
        "state": "closed",
        "state_reason": "completed",
        "merged_commits": (),
        "body_sha256": None,
        "approvals": [],
        "body": "",
    }
    base.update(extra)
    return base


# {"責務": "偽の読取器で選択器を呼ぶ", "処理": ["select_ready_issueを呼ぶ"], "引数": {"metadata": "Issue一覧", "fake": "偽の読取器", "kwargs": "追加の引数"}, "戻り値": {"result": "SelectionReport"}}
def _select(meta, fake, **kwargs):
    # 役割: 既定のmainと祖先判定で選択を1回実行する
    options = {"pinned_main": MAIN, "ancestor_check": lambda c, m: True}
    options.update(kwargs)
    return rs.select_ready_issue(meta, fake.read_issue, fake.read_dependency, **options)


class TestSelection(unittest.TestCase):
    def test_ready_issue_is_selected(self):
        fake = _Fake({1: _packet()})
        report = _select([_meta(1)], fake)
        self.assertEqual(1, report.selected_issue)
        self.assertEqual("SELECTED", report.completeness)

    def test_parent_issue_is_not_selected(self):
        fake = _Fake({1: _packet(), 2: _packet()})
        report = _select([_meta(1, title="親Issue 管理"), _meta(2)], fake)
        self.assertEqual(2, report.selected_issue)
        self.assertNotIn(1, fake.issue_calls)

    def test_blocked_higher_priority_is_skipped(self):
        fake = _Fake({1: _packet(status="BLOCKED"), 2: _packet()})
        report = _select([_meta(1, ["P1"]), _meta(2, ["P2"])], fake)
        self.assertEqual(2, report.selected_issue)

    def test_no_ready_issue_is_exhausted(self):
        fake = _Fake({1: "no packet"})
        report = _select([_meta(1)], fake)
        self.assertIsNone(report.selected_issue)
        self.assertEqual("EXHAUSTED", report.completeness)
        self.assertIsNone(report.next_cursor)

    def test_closed_non_merged_dependency_is_rejected(self):
        fake = _Fake({1: _packet(depends="#5")}, {5: _closed_dep(5)})
        report = _select([_meta(1)], fake)
        self.assertIsNone(report.selected_issue)
        self.assertIn("DEPENDENCY_NOT_APPROVED", " ".join(report.reasons))

    def test_open_dependency_is_rejected(self):
        dep = _closed_dep(5, state="open", state_reason=None)
        fake = _Fake({1: _packet(depends="#5")}, {5: dep})
        report = _select([_meta(1)], fake)
        self.assertIsNone(report.selected_issue)
        self.assertIn("DEPENDENCY_NOT_COMPLETED", " ".join(report.reasons))

    def test_merged_dependency_in_main_is_accepted(self):
        dep = _closed_dep(5, merged_commits=("c" * 40,))
        fake = _Fake({1: _packet(depends="#5")}, {5: dep})
        report = _select([_meta(1)], fake)
        self.assertEqual(1, report.selected_issue)

    def test_merged_dependency_not_in_main_is_rejected(self):
        dep = _closed_dep(5, merged_commits=("c" * 40,))
        fake = _Fake({1: _packet(depends="#5")}, {5: dep})
        report = _select([_meta(1)], fake, ancestor_check=lambda c, m: False)
        self.assertIsNone(report.selected_issue)
        self.assertIn("DEPENDENCY_NOT_IN_MAIN", " ".join(report.reasons))

    def test_unknown_ancestor_result_is_unverified(self):
        dep = _closed_dep(5, merged_commits=("c" * 40,))
        fake = _Fake({1: _packet(depends="#5")}, {5: dep})
        report = _select([_meta(1)], fake, ancestor_check=lambda c, m: None)
        self.assertEqual("UNVERIFIED", report.completeness)
        self.assertEqual(1, rs.exit_code_for(report, True))

    def test_parent_dependency_needs_review(self):
        dep = _closed_dep(7, title="親Issue 依存")
        fake = _Fake({1: _packet(depends="#7")}, {7: dep})
        report = _select([_meta(1)], fake)
        self.assertIsNone(report.selected_issue)
        self.assertIn("NEEDS_DEPENDENCY_REVIEW", " ".join(report.reasons))

    def test_design_dependency_needs_trusted_approval(self):
        digest = "d" * 64
        dep = _closed_dep(8, body_sha256=digest)
        body = _packet(depends="#8", extra=f"Design-Approval: 555 {digest}")
        untrusted = dict(
            dep, approvals=[{"comment_id": 555, "author_association": "NONE"}]
        )
        fake = _Fake({1: body}, {8: untrusted})
        self.assertIsNone(_select([_meta(1)], fake).selected_issue)
        trusted = dict(
            dep, approvals=[{"comment_id": 555, "author_association": "MEMBER"}]
        )
        fake = _Fake({1: body}, {8: trusted})
        self.assertEqual(1, _select([_meta(1)], fake).selected_issue)

    def test_dependency_read_once_per_run(self):
        dep = _closed_dep(50, merged_commits=("c" * 40,))
        fake = _Fake(
            {1: _packet(depends="#50"), 2: _packet(depends="#50")},
            {50: dep},
        )
        report = _select(
            [_meta(1, ["P1"]), _meta(2)], fake, ancestor_check=lambda c, m: False
        )
        self.assertEqual(1, fake.dep_calls.count(50))
        self.assertEqual(1, report.dependency_reads)

    def test_read_failure_is_unverified(self):
        def failing(number):
            raise OSError("network down")

        report = rs.select_ready_issue(
            [_meta(1)], failing, lambda n: {}, pinned_main=MAIN
        )
        self.assertEqual("UNVERIFIED", report.completeness)
        self.assertEqual(1, rs.exit_code_for(report, True))


class TestCursor(unittest.TestCase):
    # {"責務": "非READY20件の後にREADY1件がある入力を作る", "処理": ["一覧と偽の読取器を作る"], "引数": [], "戻り値": {"result": "一覧と読取器の組"}}
    def _twenty_not_ready_then_ready(self):
        # 役割: 候補20件が非Readyで21件目がReadyの一覧と本文を作る
        meta = [_meta(number) for number in range(100, 121)]
        bodies = {number: "no packet" for number in range(100, 120)}
        bodies[120] = _packet()
        return meta, bodies

    def test_limit_returns_cursor_and_next_run_selects_21st(self):
        meta, bodies = self._twenty_not_ready_then_ready()
        first = _Fake(bodies)
        report = _select(meta, first)
        self.assertEqual("INCOMPLETE_SEARCH", report.completeness)
        self.assertEqual(20, report.body_reads)
        self.assertEqual(20, report.next_cursor["next_index"])
        second = _Fake(bodies)
        report2 = _select(meta, second, cursor=report.next_cursor)
        self.assertEqual(120, report2.selected_issue)

    def test_changed_issue_makes_cursor_stale(self):
        meta, bodies = self._twenty_not_ready_then_ready()
        report = _select(meta, _Fake(bodies))
        changed = [dict(item) for item in meta]
        changed[0]["updated_at"] = "2026-12-25T00:00:00Z"
        report2 = _select(changed, _Fake(bodies), cursor=report.next_cursor)
        self.assertIn("STALE_CURSOR", report2.reasons)

    def test_changed_main_makes_cursor_stale(self):
        meta, bodies = self._twenty_not_ready_then_ready()
        report = _select(meta, _Fake(bodies))
        report2 = _select(
            meta, _Fake(bodies), cursor=report.next_cursor, pinned_main=NEW_MAIN
        )
        self.assertIn("STALE_CURSOR", report2.reasons)


class TestPackAndWrite(unittest.TestCase):
    # {"責務": "試験用の一時ディレクトリを作る", "処理": ["一時ディレクトリを用意する"], "引数": [], "戻り値": []}
    def setUp(self):
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.dir = tempfile.mkdtemp(dir=SCRATCH)

    # {"責務": "一時ディレクトリを削除する", "処理": ["ディレクトリを消す"], "引数": [], "戻り値": []}
    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_pack_within_limit_is_implementable(self):
        issue = {"number": 1, "title": "t", "url": "u"}
        text, allowed = rs.render_ready_pack(issue, "x" * 100, MAIN)
        self.assertTrue(allowed)
        self.assertIn("x" * 100, text)

    def test_oversized_body_is_truncated(self):
        issue = {"number": 1, "title": "t", "url": "u"}
        text, allowed = rs.render_ready_pack(issue, "x" * 8001, MAIN)
        self.assertFalse(allowed)
        self.assertIn("TRUNCATED", text)

    def test_atomic_write_then_current_check(self):
        manifest = {
            "main_sha": MAIN,
            "issue_updated_at": "u",
            "body_sha256": "h",
            "implementation_allowed": True,
        }
        self.assertTrue(rs.write_pack_atomic(self.dir, "pack", manifest))
        data = json.loads(
            Path(self.dir, "next_issue.manifest.json").read_text(encoding="utf-8")
        )
        self.assertTrue(rs.is_pack_current(data, MAIN, "u", "h"))
        self.assertFalse(rs.is_pack_current(data, NEW_MAIN, "u", "h"))

    def test_invalidate_removes_old_pack(self):
        rs.write_pack_atomic(self.dir, "pack", {"main_sha": MAIN})
        self.assertTrue(rs.invalidate_pack(self.dir, "api failed"))
        self.assertFalse(Path(self.dir, "next_issue.md").exists())
        data = json.loads(
            Path(self.dir, "next_issue.manifest.json").read_text(encoding="utf-8")
        )
        self.assertFalse(data["valid"])

    def test_exit_codes(self):
        report = rs.SelectionReport(1, (1,), (), "SELECTED", None, MAIN, "u", "h", 1, 0)
        self.assertEqual(0, rs.exit_code_for(report, True))
        self.assertEqual(2, rs.exit_code_for(report, False))
        limited = rs.SelectionReport(
            None, (), (), "INCOMPLETE_SEARCH", {}, MAIN, None, None, 20, 0
        )
        self.assertEqual(2, rs.exit_code_for(limited, True))


class TestDigest(unittest.TestCase):
    def test_digest_ignores_input_order_and_matches_sha256(self):
        first = [_meta(2), _meta(1)]
        second = [_meta(1), _meta(2)]
        self.assertEqual(rs._metadata_digest(first), rs._metadata_digest(second))
        self.assertEqual(64, len(rs._metadata_digest(first)))


class TestReadCounts(unittest.TestCase):
    def test_body_read_once_per_candidate_in_one_run(self):
        meta = [_meta(1), _meta(2), _meta(3)]
        fake = _Fake({1: "no packet", 2: "no packet", 3: _packet()})
        report = _select(meta, fake)
        self.assertEqual(report.selected_issue, 3)
        self.assertEqual(sorted(fake.issue_calls), [1, 2, 3])
        self.assertEqual(len(fake.issue_calls), len(set(fake.issue_calls)))
        self.assertEqual(3, report.body_reads)
        self.assertEqual(
            sum(len(b) for b in [fake.bodies[1], fake.bodies[2]]),
            report.body_bytes - len(fake.bodies[3].encode("utf-8")),
        )


if __name__ == "__main__":
    unittest.main()
