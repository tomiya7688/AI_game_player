import unittest

from tools.status_freshness import check_status_freshness

DOC = "**確認日：2026-12-01。統合ソース基準：`abcdef1234`。** 本文"


# {
#   "責務": {"_fake_git": "git実行を差し替える関数を作る"},
#   "処理": ["log引数にはHEAD日時、rev-parseには浅い取得か、rev-listにはコミット数を返す"],
#   "引数": {"base_exists": "基準コミットが存在するか", "head": "HEADの日時文字列", "count": "コミット数の文字列。Noneなら基準が解決できない", "shallow": "is-shallow-repositoryの出力。Noneなら取得失敗"},
#   "戻り値": {"callable": "GitRunner互換の関数"}
# }
def _fake_git(
    head: str | None,
    count: str | None,
    shallow: str | None = "false",
    base_exists: bool = True,
):
    def run(args: list[str]) -> str | None:
        if args[0] == "log":
            return head
        if args[0] == "rev-parse":
            return shallow
        if args[0] == "cat-file":
            return "" if base_exists else None
        return count

    return run


# {
#   "責務": {"StatusFreshnessTest": "実装状況の鮮度検査の閾値前後・基準が無い場合・形式不正を確かめる試験"},
#   "フィールド": {}
# }
class StatusFreshnessTest(unittest.TestCase):
    # 確認日2026-12-01に対し、HEADが21日後（12-22）は通り、22日後（12-23）は失敗する境界を確かめる
    def test_age_boundary(self):
        ok = check_status_freshness(DOC, _fake_git("2026-12-22T00:00:00+09:00", "0"))
        self.assertTrue(ok.ok)
        stale = check_status_freshness(DOC, _fake_git("2026-12-23T00:00:00+09:00", "0"))
        self.assertFalse(stale.ok)

    def test_commit_boundary(self):
        head = "2026-12-02T00:00:00+09:00"
        self.assertTrue(check_status_freshness(DOC, _fake_git(head, "400")).ok)
        self.assertFalse(check_status_freshness(DOC, _fake_git(head, "401")).ok)

    # 基準が存在せず浅い取得の時だけ、日数のみで判定してnoticeを残す
    def test_shallow_clone_without_base_uses_age_only_with_notice(self):
        head = "2026-12-02T00:00:00+09:00"
        result = check_status_freshness(DOC, _fake_git(head, None, "true", False))
        self.assertTrue(result.ok)
        self.assertNotEqual(result.notice, "")
        late = "2026-12-30T00:00:00+09:00"
        self.assertFalse(
            check_status_freshness(DOC, _fake_git(late, None, "true", False)).ok
        )

    # 基準が存在するのに数えられない場合は、浅い取得でも失敗にする
    def test_rev_list_failure_with_existing_base_fails(self):
        head = "2026-12-02T00:00:00+09:00"
        for count in (None, "abc", ""):
            for shallow in ("true", "false", None):
                result = check_status_freshness(DOC, _fake_git(head, count, shallow))
                self.assertFalse(result.ok)
                self.assertEqual(result.notice, "")

    # 基準が無くても浅い取得でなければ（false・取得失敗）失敗にする
    def test_missing_base_outside_shallow_fails(self):
        head = "2026-12-02T00:00:00+09:00"
        for shallow in ("false", None):
            result = check_status_freshness(DOC, _fake_git(head, None, shallow, False))
            self.assertFalse(result.ok)
            self.assertEqual(result.notice, "")

    def test_malformed_document_or_head_fails(self):
        head = "2026-12-02T00:00:00+09:00"
        self.assertFalse(check_status_freshness("見出しなし", _fake_git(head, "0")).ok)
        self.assertFalse(check_status_freshness(DOC, _fake_git(None, "0")).ok)
        self.assertFalse(check_status_freshness(DOC, _fake_git("x", "0")).ok)

    # git log の末尾Z（UTC）は、Python 3.10でも解釈して閾値内なら通す
    def test_utc_z_suffix_passes_within_threshold(self):
        for head in ("2026-12-22T00:00:00Z", "2026-12-22T00:00:00z"):
            with self.subTest(head=head):
                self.assertTrue(check_status_freshness(DOC, _fake_git(head, "0")).ok)

    # 末尾Zの時刻でも、確認日からの日数の上限は従来どおり判定する
    def test_utc_z_suffix_still_fails_beyond_age_limit(self):
        result = check_status_freshness(DOC, _fake_git("2026-12-23T00:00:00Z", "0"))
        self.assertFalse(result.ok)
        self.assertTrue(any("確認日がHEADより" in p for p in result.problems))

    # +09:00 などZ以外の表記は、Z対応の追加後も従来どおり通る
    def test_non_z_offset_unchanged(self):
        self.assertTrue(
            check_status_freshness(DOC, _fake_git("2026-12-22T00:00:00+09:00", "0")).ok
        )

    # 解釈できない文字列は従来どおり「HEADの日時を解釈できません」で失敗する
    def test_unparseable_head_message_unchanged(self):
        for head in ("x", "2026-12-22Tzz"):
            with self.subTest(head=head):
                result = check_status_freshness(DOC, _fake_git(head, "0"))
                self.assertFalse(result.ok)
                self.assertEqual(result.problems, ("HEADの日時を解釈できません",))
