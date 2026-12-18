"""tools/ci/skip_gate.py の分類・比較・集計を検証する。

テストは一時ファイルを使わず、メモリ上のテストスイートで skip を発生させる。
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "ci"))

import skip_gate  # noqa: E402

LABEL = "ubuntu-python3.14"


# {"責務": "基準値 JSON をテスト用の一時ディレクトリへ書き出す。", "処理": "バイト列をそのまま基準値ファイルとして書き、パスを返す。", "引数": {"directory": "書き出し先の一時ディレクトリ", "data": "書き出すバイト列"}, "戻り値": "書き出した基準値ファイルのパス"}
def write_baseline(directory: Path, data: bytes) -> Path:
    """基準値 JSON をテスト用の一時ディレクトリへ書き出す。

    責務: 形式の誤った基準値を load_baseline に渡せるよう、ファイルを用意する。
    処理: バイト列をそのまま baseline.json として書き、そのパスを返す。
    引数:
      directory: 書き出し先の一時ディレクトリ。
      data: 書き出すバイト列（UTF-8 以外の列も渡せるようバイト列で受ける）。
    戻り値:
      書き出した基準値ファイルのパス。
    """
    path = directory / "baseline.json"
    path.write_bytes(data)
    return path


# {"責務": "1ラベルぶんの基準値 JSON を組み立て、テスト用のバイト列にする。", "処理": "labels に label を1件だけ入れ、UTF-8 の JSON 文字列にする。", "引数": {"entry": "ラベルの値（任意の JSON 化できる値）"}, "戻り値": "UTF-8 の JSON バイト列"}
def baseline_bytes(entry: object) -> bytes:
    """1ラベルぶんの基準値 JSON を UTF-8 のバイト列にする。

    責務: 欄の一部だけ壊した基準値を、テストごとに簡潔に作る。
    処理: {"labels": {LABEL: entry}} を JSON にし、UTF-8 で符号化する。
    引数:
      entry: ラベルに入れる値。
    戻り値:
      UTF-8 の JSON バイト列。
    """
    return json.dumps({"labels": {LABEL: entry}}, ensure_ascii=False).encode("utf-8")


# {"責務": "実行中のスイートに skip を混ぜないよう、skip 用テストケースを関数内で定義して返す。", "処理": "関数内に TestCase のサブクラスを作って返す。モジュール直下だと discover が拾い CI の skip 件数を増やす。", "引数": [], "戻り値": "skip を発生させる TestCase のサブクラス"}
def make_skip_sample_case() -> type[unittest.TestCase]:
    """skip と通常成功を1件ずつ持つ、ゲート動作確認用のテストケース型を作る。

    責務: 実行中のテストスイートに skip を混ぜないよう、テストケースを関数内で定義する。
    処理: 関数内に TestCase のサブクラスを作って返す。モジュール直下に置くと discover が拾い、
          CI の skip 件数を増やすため、この形にしている。
    引数:
      なし。
    戻り値:
      skip を発生させる TestCase のサブクラス。
    """

    class SkipSample(unittest.TestCase):
        """skip と成功を1件ずつ持つ、ゲート動作確認用のテストケース。"""

        def test_tk_skip(self) -> None:
            """Tk 理由の skip を発生させる。"""
            self.skipTest("Tk desktop is unavailable: no display")

        def test_windows_skip(self) -> None:
            """Windows 理由の skip を発生させる。"""
            self.skipTest("Windows only")

        def test_passes(self) -> None:
            """成功するテストで、skip 件数に含まれないことを確かめる。"""
            self.assertTrue(True)

    return SkipSample


class TestClassifyReason(unittest.TestCase):
    """classify_reason の分類規則を確認する。"""

    def test_each_environment_category(self) -> None:
        """代表的な理由文が想定の分類になる。"""
        cases = {
            "Tk desktop is unavailable: no display name": "tk",
            "requires the Windows desktop capture API": "windows",
            "real user32 hook is available only on Windows": "windows",
            "built Native Runtime not configured": "native",
            "optional Pillow PNG encoder is unavailable": "optional_dependency",
            "jsonschema is a development dependency": "optional_dependency",
            "Pillow not installed": "optional_dependency",
            "requires the Linux Xvfb display": "linux_only",
            "something unexpected": "other",
        }
        for reason, expected in cases.items():
            with self.subTest(reason=reason):
                self.assertEqual(skip_gate.classify_reason(reason), expected)

    def test_windows_takes_priority_over_native(self) -> None:
        """Windows と native の両方を含む理由は windows に分類する。"""
        self.assertEqual(
            skip_gate.classify_reason(
                "native Win32 DLLs are available only on Windows"
            ),
            "windows",
        )


class TestCompareWithBaseline(unittest.TestCase):
    """基準値との比較と、増加・減少の判定を確認する。"""

    # {"責務": "比較用の基準値と同じ件数の現在値を用意する。", "処理": "self.baseline と self.same を作る。", "引数": [], "戻り値": []}
    def setUp(self) -> None:
        """比較用の基準値と、同じ件数の現在値を用意する。"""
        self.baseline = {"total": 3, "by_category": {"tk": 2, "windows": 1, "other": 0}}
        self.same = {"total": 3, "by_category": {"tk": 2, "windows": 1, "other": 0}}

    def test_equal_counts_have_no_problem(self) -> None:
        """件数が基準値と同じなら増加なし。"""
        self.assertEqual(skip_gate.compare_with_baseline(self.same, self.baseline), [])
        self.assertEqual(skip_gate.compare_decreases(self.same, self.baseline), [])

    def test_total_increase_is_reported(self) -> None:
        """総数が増えたら増加として報告する。"""
        current = {"total": 4, "by_category": {"tk": 2, "windows": 1, "other": 1}}
        problems = skip_gate.compare_with_baseline(current, self.baseline)
        self.assertTrue(any("総数" in problem for problem in problems))

    def test_category_increase_is_reported_even_if_total_is_equal(self) -> None:
        """総数が同じでも分類ごとに増えていれば増加として報告する。"""
        current = {"total": 3, "by_category": {"tk": 1, "windows": 1, "other": 2}}
        problems = skip_gate.compare_with_baseline(current, self.baseline)
        self.assertEqual(len(problems), 1)
        self.assertIn("other", problems[0])

    def test_decrease_is_only_a_note(self) -> None:
        """減少は失敗の材料にせず、減少の注記だけを返す。"""
        current = {"total": 2, "by_category": {"tk": 1, "windows": 1, "other": 0}}
        self.assertEqual(skip_gate.compare_with_baseline(current, self.baseline), [])
        self.assertTrue(skip_gate.compare_decreases(current, self.baseline))


class TestSummarize(unittest.TestCase):
    """summarize が全分類を含む件数を返すことを確認する。"""

    def test_all_categories_are_present_and_counted(self) -> None:
        """記録が無い分類も0で含まれ、総数が一致する。"""
        records = [
            skip_gate.SkipRecord("a", "Tk desktop", "tk"),
            skip_gate.SkipRecord("b", "Tk desktop", "tk"),
            skip_gate.SkipRecord("c", "Windows only", "windows"),
        ]
        summary = skip_gate.summarize(records)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["by_category"]["tk"], 2)
        self.assertEqual(summary["by_category"]["windows"], 1)
        self.assertEqual(summary["by_category"]["native"], 0)
        self.assertEqual(set(summary["by_category"]), set(skip_gate.CATEGORIES))


class TestRunSuite(unittest.TestCase):
    """SkipRecordingResult が実際の skip を記録することを確認する。"""

    def test_skips_are_recorded_with_category(self) -> None:
        """メモリ上のスイートで skip が2件記録され、成功テストは含まれない。"""
        suite = unittest.TestLoader().loadTestsFromTestCase(make_skip_sample_case())
        result, records = skip_gate.run_suite(suite, io.StringIO())
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(len(records), 2)
        categories = sorted(record.category for record in records)
        self.assertEqual(categories, ["tk", "windows"])
        self.assertTrue(all("SkipSample." in record.test_id for record in records))


class TestLoadBaseline(unittest.TestCase):
    """基準値ファイルの読み込みと、設定誤りの扱いを確認する。"""

    def test_committed_baseline_has_both_ci_labels(self) -> None:
        """リポジトリの基準値に unit-tests の両ラベルがあり、分類の合計が総数と一致する。"""
        baseline_path = ROOT / "tools" / "ci" / "skip_baseline.json"
        for label in ("ubuntu-python3.14", "ubuntu-python3.10"):
            with self.subTest(label=label):
                entry = skip_gate.load_baseline(baseline_path, label)
                self.assertEqual(sum(entry["by_category"].values()), entry["total"])

    def test_unknown_label_is_a_config_error(self) -> None:
        """未登録のラベルは ConfigError になる。"""
        baseline_path = ROOT / "tools" / "ci" / "skip_baseline.json"
        with self.assertRaises(skip_gate.ConfigError):
            skip_gate.load_baseline(baseline_path, "no-such-label")

    def test_missing_file_is_a_config_error(self) -> None:
        """基準値ファイルが無いと ConfigError になる。"""
        missing = ROOT / "tools" / "ci" / "does-not-exist.json"
        with self.assertRaises(skip_gate.ConfigError):
            skip_gate.load_baseline(missing, "ubuntu-python3.14")

    # {"責務": "形式の誤った基準値を書き出し、load_baseline が ConfigError を出すことを確かめる。", "処理": "一時ディレクトリに data を書き、load_baseline を呼んで ConfigError の発生を確認する。", "引数": {"data": "書き出すバイト列", "expected_in_message": "エラー文に含まれるべき語（欄名など）。空なら検査しない"}, "戻り値": []}
    def _assert_config_error(self, data: bytes, expected_in_message: str = "") -> None:
        """形式の誤った基準値で ConfigError が出ることを確かめる。

        責務: 不正な基準値が終了コード1（テスト失敗）ではなく設定エラーとして扱われることを保証する。
        処理: 一時ディレクトリに data を書き、load_baseline が ConfigError を送出することを確認する。
              expected_in_message が空でなければ、エラー文にその語が含まれることも確認する。
        引数:
          data: 書き出す基準値のバイト列。
          expected_in_message: エラー文に含まれるべき語。空なら検査しない。
        戻り値:
          なし。
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = write_baseline(Path(tmp), data)
            with self.assertRaises(skip_gate.ConfigError) as ctx:
                skip_gate.load_baseline(path, LABEL)
        if expected_in_message:
            self.assertIn(expected_in_message, str(ctx.exception))

    def test_malformed_json_is_config_error(self) -> None:
        """JSON として壊れた基準値は ConfigError になり、エラー文にファイル名が出る。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = write_baseline(Path(tmp), b"{not json")
            with self.assertRaises(skip_gate.ConfigError) as ctx:
                skip_gate.load_baseline(path, LABEL)
            self.assertIn(str(path), str(ctx.exception))

    def test_non_utf8_file_is_config_error(self) -> None:
        """UTF-8 として読めない基準値は ConfigError になる。"""
        self._assert_config_error(b"\xff\xfe\x00\x01")

    def test_top_level_list_is_config_error(self) -> None:
        """最上位がオブジェクトでない基準値は ConfigError になる。"""
        self._assert_config_error(b"[]")

    def test_labels_not_dict_is_config_error(self) -> None:
        """labels がオブジェクトでなければ ConfigError になる。"""
        self._assert_config_error(b'{"labels": []}', "labels")

    def test_entry_not_dict_is_config_error(self) -> None:
        """ラベルの値がオブジェクトでなければ ConfigError になり、ラベル名が出る。"""
        self._assert_config_error(baseline_bytes(3), LABEL)

    def test_missing_total_is_config_error(self) -> None:
        """total が無いと ConfigError になり、欄名が出る。"""
        self._assert_config_error(baseline_bytes({"by_category": {"tk": 0}}), "total")

    def test_missing_by_category_is_config_error(self) -> None:
        """by_category が無いと ConfigError になり、欄名が出る。"""
        self._assert_config_error(baseline_bytes({"total": 0}), "by_category")

    def test_negative_total_is_config_error(self) -> None:
        """total が負の数なら ConfigError になり、欄名が出る。"""
        self._assert_config_error(
            baseline_bytes({"total": -1, "by_category": {}}), "total"
        )

    def test_bool_total_is_config_error(self) -> None:
        """total が true なら ConfigError になる（bool は整数扱いしない）。"""
        self._assert_config_error(
            baseline_bytes({"total": True, "by_category": {}}), "total"
        )

    def test_non_int_category_count_is_config_error(self) -> None:
        """by_category の値が文字列なら ConfigError になり、分類名が出る。"""
        self._assert_config_error(
            baseline_bytes({"total": 1, "by_category": {"tk": "1"}}), "tk"
        )

    def test_bool_category_count_is_config_error(self) -> None:
        """by_category の値が true なら ConfigError になる。"""
        self._assert_config_error(
            baseline_bytes({"total": 1, "by_category": {"tk": True}}), "tk"
        )

    def test_negative_category_count_is_config_error(self) -> None:
        """by_category の値が負の数なら ConfigError になる。"""
        self._assert_config_error(
            baseline_bytes({"total": 1, "by_category": {"tk": -1}}), "tk"
        )

    def test_valid_baseline_returns_label_entry(self) -> None:
        """形式が正しい基準値は、指定ラベルの値をそのまま返す。"""
        entry = {"total": 2, "by_category": {"tk": 1, "other": 1}}
        with tempfile.TemporaryDirectory() as tmp:
            path = write_baseline(Path(tmp), baseline_bytes(entry))
            self.assertEqual(skip_gate.load_baseline(path, LABEL), entry)


class TestBuildReport(unittest.TestCase):
    """レポートの内容と Markdown の表示を確認する。"""

    def test_report_is_json_serializable_and_markdown_lists_skips(self) -> None:
        """レポートが JSON 化でき、Markdown に分類見出しとテスト ID が出る。"""
        baseline = {"total": 1, "by_category": {"tk": 1}}
        records = [
            skip_gate.SkipRecord("test_x.Y.test_z", "Tk desktop is unavailable", "tk")
        ]
        summary = skip_gate.summarize(records)
        report = skip_gate.build_report(
            "ubuntu-python3.14", 5, True, records, summary, [], []
        )
        json.dumps(report, ensure_ascii=False)
        markdown = skip_gate.render_markdown(report, baseline)
        self.assertIn("### tk（1件）", markdown)
        self.assertIn("test_x.Y.test_z", markdown)


if __name__ == "__main__":
    unittest.main()
