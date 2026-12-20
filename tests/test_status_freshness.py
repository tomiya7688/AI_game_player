import unittest

from tools.status_freshness import check_status_freshness

DOC = "**確認日：2026-12-01。統合ソース基準：`abcdef1234`。** 本文"


# {
#   "責務": {"_fake_git": "git実行を差し替える関数を作る"},
#   "処理": ["log引数にはHEAD日時、rev-list引数にはコミット数を返す"],
#   "引数": {"head": "HEADの日時文字列", "count": "コミット数の文字列。Noneなら基準が解決できない"},
#   "戻り値": {"callable": "GitRunner互換の関数"}
# }
def _fake_git(head: str | None, count: str | None):
    def run(args: list[str]) -> str | None:
        return head if args[0] == "log" else count

    return run


# {
#   "責務": {"StatusFreshnessTest": "実装状況の鮮度検査の閾値前後・基準が無い場合・形式不正を確かめる試験"},
#   "フィールド": {}
# }
class StatusFreshnessTest(unittest.TestCase):
    def test_age_boundary(self):
        ok = check_status_freshness(DOC, _fake_git("2026-12-22T00:00:00+09:00", "0"))
        self.assertTrue(ok.ok)
        stale = check_status_freshness(DOC, _fake_git("2026-12-23T00:00:00+09:00", "0"))
        self.assertFalse(stale.ok)

    def test_commit_boundary(self):
        head = "2026-12-02T00:00:00+09:00"
        self.assertTrue(check_status_freshness(DOC, _fake_git(head, "400")).ok)
        self.assertFalse(check_status_freshness(DOC, _fake_git(head, "401")).ok)

    def test_unresolvable_base_uses_age_only(self):
        head = "2026-12-02T00:00:00+09:00"
        self.assertTrue(check_status_freshness(DOC, _fake_git(head, None)).ok)
        late = "2026-12-30T00:00:00+09:00"
        self.assertFalse(check_status_freshness(DOC, _fake_git(late, None)).ok)

    def test_malformed_document_or_head_fails(self):
        head = "2026-12-02T00:00:00+09:00"
        self.assertFalse(check_status_freshness("見出しなし", _fake_git(head, "0")).ok)
        self.assertFalse(check_status_freshness(DOC, _fake_git(None, "0")).ok)
        self.assertFalse(check_status_freshness(DOC, _fake_git("x", "0")).ok)
