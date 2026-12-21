"""unittest の skip 件数を集計し、基準値より増えたら CI を失敗させるゲート。

設計の正本: doc/design/issue-951-skip-count.md

使い方（リポジトリ直下で実行する）:
  PYTHONPATH=src:. python tools/ci/skip_gate.py --label ubuntu-python3.14 \
      --json-out build/skip-report/ubuntu-python3.14.json \
      --markdown-out build/skip-report/ubuntu-python3.14.md

終了コード:
  0: テストが全て成功し、skip 件数が基準値以内
  1: テストに失敗またはエラーがある
  2: skip 件数（総数または分類ごと）が基準値より増えた
  3: 設定エラー（基準値ファイルやラベルが無い、または基準値の形式が不正）
"""

from __future__ import annotations

import argparse
import json
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, TextIO

# 出力と基準値で使う分類の並び順（表示順と判定順を揃える）
CATEGORIES: tuple[str, ...] = (
    "tk",
    "windows",
    "native",
    "optional_dependency",
    "linux_only",
    "other",
)

# 理由文の語で分類する規則。上から順に判定し、最初に当たった分類を採用する。
# 大文字小文字を区別する（"Tk" と "Windows" などの固有名詞を想定）。
_CLASSIFY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tk", ("Tk",)),
    ("windows", ("Windows", "Win32", "user32", "CreateFileW")),
    ("native", ("native", "Native", "DLL")),
    (
        "optional_dependency",
        (
            "optional",
            "not installed",
            "development dependency",
            "dependency",
            "is required",
        ),
    ),
    ("linux_only", ("Linux", "Xvfb")),
)

DEFAULT_BASELINE = Path(__file__).resolve().with_name("skip_baseline.json")


# {"責務": "基準値ファイルの欠落やラベルの未登録など、ゲートを判定できない設定の誤りを表す。", "フィールド": {}}
class ConfigError(Exception):
    """基準値ファイルの欠落やラベルの未登録など、ゲートを判定できない設定の誤りを表す。"""


# {"責務": "1件の skip の対象テスト・理由・分類を保持する。", "フィールド": {"test_id": "テストの完全名", "reason": "skip の理由文", "category": "classify_reason が返す分類名"}}
@dataclass(frozen=True)
class SkipRecord:
    """1件の skip を表す。

    責務: skip されたテストの ID、理由、分類を保持する。
    フィールド:
      test_id: テストの完全名。
      reason: skip の理由文。
      category: classify_reason が返す分類名。
    """

    test_id: str
    reason: str
    category: str


# {"責務": "skip 理由文を環境別の分類名へ変換する。", "処理": "_CLASSIFY_RULES を上から順に見て最初に一致した分類を返す。一致が無ければ other。", "引数": {"reason": "unittest が返した skip の理由文"}, "戻り値": "CATEGORIES に含まれる分類名"}
def classify_reason(reason: str) -> str:
    """skip 理由文を環境別の分類名へ変換する。

    責務: 理由文から、どの環境で本来動くテストかを示す分類を決める。
    処理: _CLASSIFY_RULES を上から順に見て、最初に一致した分類を返す。一致が無ければ other。
    引数:
      reason: unittest が返した skip の理由文。
    戻り値:
      CATEGORIES に含まれる分類名。
    """
    for category, keywords in _CLASSIFY_RULES:
        if any(keyword in reason for keyword in keywords):
            return category
    return "other"


# {"責務": "skip されたテストを SkipRecord として蓄積する TextTestResult。", "フィールド": {"skip_records": "addSkip で追加された SkipRecord の一覧"}}
class SkipRecordingResult(unittest.TextTestResult):
    """skip されたテストを SkipRecord として蓄積する TextTestResult。

    責務: 通常の結果出力に加えて、skip の ID・理由・分類を後で集計できるように保持する。
    フィールド:
      skip_records: addSkip で追加された SkipRecord の一覧。
    """

    def __init__(self, stream: TextIO, descriptions: bool, verbosity: int) -> None:
        """結果オブジェクトを初期化する。

        責務: TextTestResult の初期化と skip 記録の空リスト作成を行う。
        処理: 親クラスを初期化し、skip_records を空にする。
        引数:
          stream: 結果を書き出す先。
          descriptions: テストの説明文を表示するか。
          verbosity: 出力の詳細度。
        戻り値:
          なし。
        """
        super().__init__(stream, descriptions, verbosity)
        self.skip_records: list[SkipRecord] = []

    # {"責務": "skip を親クラスへ通知し、件数集計用の記録を残す。", "処理": "親の addSkip を呼び、test.id() と分類を SkipRecord にして追加する。", "引数": {"test": "skip されたテストケース", "reason": "skip の理由文"}, "戻り値": []}
    def addSkip(self, test: unittest.case.TestCase, reason: str) -> None:
        """skip を親クラスへ通知し、同時に SkipRecord を追加する。

        責務: unittest が skip を報告した時に、件数集計用の記録を残す。
        処理: 親の addSkip を呼び、test.id() と分類を SkipRecord にして追加する。
        引数:
          test: skip されたテストケース（モジュール単位の skip では擬似オブジェクト）。
          reason: skip の理由文。
        戻り値:
          なし。
        """
        super().addSkip(test, reason)
        self.skip_records.append(
            SkipRecord(
                test_id=test.id(), reason=reason, category=classify_reason(reason)
            )
        )


# {"責務": "テストを実行し、結果と skip の一覧を返す。", "処理": "SkipRecordingResult を使う TextTestRunner で suite を実行する。", "引数": {"suite": "実行するテストスイート", "stream": "進捗と結果の出力先"}, "戻り値": "(結果オブジェクト, SkipRecord の一覧) の組"}
def run_suite(
    suite: unittest.TestSuite, stream: TextIO
) -> tuple[unittest.TestResult, list[SkipRecord]]:
    """テストスイートを実行し、結果と skip の一覧を返す。

    責務: テストを実行し、skip の集計元となる記録を取り出す。
    処理: SkipRecordingResult を使う TextTestRunner で suite を実行する。
    引数:
      suite: 実行するテストスイート。
      stream: 進捗と結果を書き出す先（CI ログに出る）。
    戻り値:
      (結果オブジェクト, SkipRecord の一覧) の組。
    """
    runner = unittest.TextTestRunner(
        stream=stream, verbosity=2, resultclass=SkipRecordingResult
    )
    result = runner.run(suite)
    return result, list(getattr(result, "skip_records", []))


# {"責務": "unit-tests ジョブと同じ規則でテストを集める。", "処理": "TestLoader.discover を pattern=test*.py、top-level を start_dir として呼ぶ。", "引数": {"start_dir": "テストを探すディレクトリ"}, "戻り値": "発見したテストの unittest.TestSuite"}
def discover_suite(start_dir: Path) -> unittest.TestSuite:
    """start_dir 配下の test*.py を `python -m unittest discover -s <start_dir>` と同じ規則で集める。

    責務: CI の unit-tests ジョブが実行する対象と同じテスト集合を作る。
    処理: TestLoader.discover を pattern=test*.py で呼ぶ。top-level は start_dir とする。
    引数:
      start_dir: テストを探すディレクトリ（既定は tests）。
    戻り値:
      発見したテストを含む unittest.TestSuite。
    """
    return unittest.TestLoader().discover(str(start_dir), pattern="test*.py")


# {"責務": "skip の一覧を総数と分類別件数にまとめる。", "処理": "CATEGORIES の全分類を0で初期化し、総数と分類別件数を加算する。", "引数": {"records": "SkipRecord の一覧"}, "戻り値": "{total, by_category} の辞書"}
def summarize(records: Iterable[SkipRecord]) -> dict[str, Any]:
    """skip の一覧を総数と分類別件数にまとめる。

    責務: 基準値と比較する件数データを作る。
    処理: 総数を数え、CATEGORIES の全分類を0で初期化してから件数を加算する。
    引数:
      records: SkipRecord の一覧。
    戻り値:
      {"total": 総数, "by_category": {分類名: 件数}} の辞書。
    """
    by_category: dict[str, int] = {category: 0 for category in CATEGORIES}
    total = 0
    for record in records:
        total += 1
        by_category[record.category] = by_category.get(record.category, 0) + 1
    return {"total": total, "by_category": by_category}


# {"責務": "件数が0以上の整数（bool を除く）であることを確かめ、違えば設定エラーにする。", "処理": "値が int かつ bool でなく、0以上なら何もしない。違えば ConfigError を送出する。", "引数": {"value": "検査する値", "where": "エラー文に出す項目名（ラベルと欄名）", "path": "基準値ファイルのパス"}, "戻り値": []}
def _require_count(value: Any, where: str, path: Path) -> None:
    """件数が0以上の整数（bool を除く）であることを確かめる。

    責務: 基準値の件数が比較に使える値かを、比較の前に判定する。
    処理: 値が int かつ bool でなく、0以上なら何もしない。違えば ConfigError を送出する。
    引数:
      value: 検査する値。
      where: エラー文に出す項目名（例: ubuntu-python3.14 の total）。
      path: 基準値ファイルのパス（エラー文に出す）。
    戻り値:
      なし。
    """
    # bool は int の部分型なので、先に除外しないと true が 1 として通ってしまう。
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(
            f"基準値の {where} は0以上の整数である必要があります（実際: {value!r}）: {path}"
        )


# {"責務": "基準値ファイルから指定ラベルの基準値を読み、形式を検査する。", "処理": "JSON を UTF-8 で読む。読めない・形式が不正なら ConfigError にする。最上位が dict、labels が dict、対象ラベルが dict で total と by_category があり、件数が0以上の整数であることを確かめて labels[label] を返す。", "引数": {"path": "基準値 JSON のパス", "label": "実行環境のラベル"}, "戻り値": "{total, by_category} を含む基準値の辞書"}
def load_baseline(path: Path, label: str) -> dict[str, Any]:
    """基準値ファイルから指定ラベルの基準値を読み、形式を検査する。

    責務: CI 実行環境（ラベル）に対応する基準値を取り出し、設定誤りを終了コード3の対象にする。
    処理: JSON を UTF-8 で読む。読めない・形式が不正なら ConfigError にする。
          最上位が dict、labels が dict、対象ラベルが dict で total と by_category があり、
          件数が0以上の整数であることを確かめてから labels[label] を返す。
          JSON のオブジェクトキーは常に文字列なので、キーの型は検査しない。
    引数:
      path: 基準値 JSON のパス。
      label: 実行環境のラベル（例: ubuntu-python3.14）。
    戻り値:
      {"total": int, "by_category": {...}} を含む基準値の辞書。
    """
    if not path.is_file():
        raise ConfigError(f"基準値ファイルがありません: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ConfigError(
            f"基準値ファイルを JSON（UTF-8）として読めません: {path}（{error}）"
        ) from error
    if not isinstance(data, dict):
        raise ConfigError(
            f"基準値ファイルの最上位はオブジェクトである必要があります: {path}"
        )
    labels = data.get("labels", {})
    if not isinstance(labels, dict):
        raise ConfigError(f"基準値の labels はオブジェクトである必要があります: {path}")
    if label not in labels:
        raise ConfigError(
            f"基準値にラベルがありません: {label}（登録済み: {sorted(labels)}）"
        )
    entry = labels[label]
    if not isinstance(entry, dict):
        raise ConfigError(f"基準値 {label} はオブジェクトである必要があります: {path}")
    if "total" not in entry:
        raise ConfigError(f"基準値 {label} に total がありません: {path}")
    _require_count(entry["total"], f"{label} の total", path)
    if "by_category" not in entry:
        raise ConfigError(f"基準値 {label} に by_category がありません: {path}")
    by_category = entry["by_category"]
    if not isinstance(by_category, dict):
        raise ConfigError(
            f"基準値 {label} の by_category はオブジェクトである必要があります: {path}"
        )
    for category, count in by_category.items():
        _require_count(count, f"{label} の by_category.{category}", path)
    return entry


# {"責務": "現在の件数を基準値と比べ、増えた項目の説明を返す。", "処理": "総数と各分類を基準値と比べ、現在の方が多い項目だけ文にする。減少は含めない。", "引数": {"current": "summarize の戻り値", "baseline": "load_baseline の戻り値"}, "戻り値": "増加した項目の説明文の一覧。無ければ空リスト"}
def compare_with_baseline(
    current: dict[str, Any], baseline: dict[str, Any]
) -> list[str]:
    """現在の件数を基準値と比べ、増えた項目の説明を返す。

    責務: skip の増加を検知し、失敗理由を人が読める文にする。
    処理: 総数と各分類を基準値と比べ、現在の方が多い項目だけ文にする。減少は含めない。
    引数:
      current: summarize の戻り値。
      baseline: load_baseline の戻り値。
    戻り値:
      増加した項目の説明文の一覧。増加が無ければ空リスト。
    """
    problems: list[str] = []
    base_total = int(baseline.get("total", 0))
    if current["total"] > base_total:
        problems.append(
            f"skip 総数が基準値 {base_total} から {current['total']} に増えました"
        )
    base_categories = baseline.get("by_category", {})
    for category in CATEGORIES:
        base_count = int(base_categories.get(category, 0))
        cur_count = int(current["by_category"].get(category, 0))
        if cur_count > base_count:
            problems.append(
                f"分類 {category} の skip が基準値 {base_count} から {cur_count} に増えました"
            )
    return problems


# {"責務": "基準値より減った項目を返し、基準値の更新を促す材料にする。", "処理": "総数と各分類で、現在の方が少ない項目を文にする。失敗にはしない。", "引数": {"current": "summarize の戻り値", "baseline": "load_baseline の戻り値"}, "戻り値": "減少した項目の説明文の一覧"}
def compare_decreases(current: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    """基準値より減った項目を返す（基準値を下げる案内用。失敗にはしない）。

    責務: skip が減ったことを知らせ、基準値の更新を促す材料を作る。
    処理: 総数と各分類で、現在の方が少ない項目を文にする。
    引数:
      current: summarize の戻り値。
      baseline: load_baseline の戻り値。
    戻り値:
      減少した項目の説明文の一覧。
    """
    notes: list[str] = []
    base_total = int(baseline.get("total", 0))
    if current["total"] < base_total:
        notes.append(
            f"skip 総数が基準値 {base_total} から {current['total']} に減りました。基準値の更新を検討してください"
        )
    base_categories = baseline.get("by_category", {})
    for category in CATEGORIES:
        base_count = int(base_categories.get(category, 0))
        cur_count = int(current["by_category"].get(category, 0))
        if cur_count < base_count:
            notes.append(
                f"分類 {category} の skip が基準値 {base_count} から {cur_count} に減りました"
            )
    return notes


# {"責務": "実行結果・件数・判定を1つの辞書にまとめる。", "処理": "実行件数、成否、分類別件数、skip の一覧、判定結果を辞書へ詰める。", "引数": {"label": "実行環境のラベル", "tests_run": "実行したテスト数", "ok": "テストが全て成功したか", "records": "SkipRecord の一覧", "summary": "summarize の戻り値", "problems": "増加の説明文の一覧", "notes": "減少の説明文の一覧"}, "戻り値": "JSON 化できるレポートの辞書"}
def build_report(
    label: str,
    tests_run: int,
    ok: bool,
    records: list[SkipRecord],
    summary: dict[str, Any],
    problems: list[str],
    notes: list[str],
) -> dict[str, Any]:
    """CI 用の JSON レポートの内容を組み立てる。

    責務: 実行結果・件数・判定を1つの辞書にまとめ、artifact として保存できる形にする。
    処理: 実行件数、テスト成否、分類別件数、skip の一覧、判定結果を辞書へ詰める。
    引数:
      label: 実行環境のラベル。
      tests_run: 実行したテスト数。
      ok: テストが全て成功したか。
      records: SkipRecord の一覧。
      summary: summarize の戻り値。
      problems: 増加の説明文の一覧。
      notes: 減少の説明文の一覧。
    戻り値:
      JSON 化できるレポートの辞書。
    """
    return {
        "label": label,
        "tests_run": tests_run,
        "tests_ok": ok,
        "skip_total": summary["total"],
        "skip_by_category": summary["by_category"],
        "skips": [
            {
                "test_id": record.test_id,
                "category": record.category,
                "reason": record.reason,
            }
            for record in records
        ],
        "increased": problems,
        "decreased": notes,
    }


# {"責務": "レポートを GitHub Step Summary 用の Markdown にする。", "処理": "現在と基準値の件数表を作り、分類ごとに skip したテストと理由を並べる。", "引数": {"report": "build_report の戻り値", "baseline": "比較に使った基準値"}, "戻り値": "Markdown の文字列"}
def render_markdown(report: dict[str, Any], baseline: dict[str, Any]) -> str:
    """レポートを GitHub Step Summary 用の Markdown にする。

    責務: 環境ごとの skip 件数と、分類別の skip 一覧を人が確認できる形にする。
    処理: 件数表（現在・基準値）を作り、分類ごとに skip したテストと理由を並べる。
    引数:
      report: build_report の戻り値。
      baseline: 比較に使った基準値。
    戻り値:
      Markdown の文字列。
    """
    base_categories = baseline.get("by_category", {})
    lines = [
        f"## skip 件数（{report['label']}）",
        "",
        f"- 実行テスト数: {report['tests_run']}",
        f"- テスト結果: {'成功' if report['tests_ok'] else '失敗'}",
        f"- skip 総数: {report['skip_total']}（基準値: {baseline.get('total', 0)}）",
        "",
        "| 分類 | 現在 | 基準値 |",
        "| --- | ---: | ---: |",
    ]
    for category in CATEGORIES:
        lines.append(
            f"| {category} | {report['skip_by_category'].get(category, 0)} | {base_categories.get(category, 0)} |"
        )
    for problem in report["increased"]:
        lines.append(f"\n- 増加: {problem}")
    for note in report["decreased"]:
        lines.append(f"\n- 減少（基準値の更新を検討）: {note}")
    for category in CATEGORIES:
        items = [record for record in report["skips"] if record["category"] == category]
        if not items:
            continue
        lines.extend(["", f"### {category}（{len(items)}件）", ""])
        for item in items:
            lines.append(f"- `{item['test_id']}`: {item['reason']}")
    return "\n".join(lines) + "\n"


# {"責務": "レポートの JSON と Markdown をファイルへ書く。", "処理": "指定された出力先の親ディレクトリを作り、UTF-8 で書く。None の出力先は書かない。", "引数": {"report": "build_report の戻り値", "markdown": "render_markdown の戻り値", "json_out": "JSON の出力先", "markdown_out": "Markdown の出力先"}, "戻り値": []}
def write_outputs(
    report: dict[str, Any],
    markdown: str,
    json_out: Path | None,
    markdown_out: Path | None,
) -> None:
    """レポートの JSON と Markdown をファイルへ書く。

    責務: CI の artifact と Step Summary の元になるファイルを作る。
    処理: 指定された出力先の親ディレクトリを作り、JSON と Markdown を UTF-8 で書く。
    引数:
      report: build_report の戻り値。
      markdown: render_markdown の戻り値。
      json_out: JSON の出力先。None なら書かない。
      markdown_out: Markdown の出力先。None なら書かない。
    戻り値:
      なし。
    """
    if json_out is not None:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if markdown_out is not None:
        markdown_out.parent.mkdir(parents=True, exist_ok=True)
        markdown_out.write_text(markdown, encoding="utf-8")


# {"責務": "CI から渡されるラベルと出力先のコマンドライン引数を読む。", "処理": "argparse で各オプションを定義し、解析結果を返す。", "引数": {"argv": "引数の一覧。None なら sys.argv"}, "戻り値": "解析済みの argparse.Namespace"}
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """コマンドライン引数を読む。

    責務: CI から渡される実行環境ラベルや出力先を受け取る。
    処理: argparse で各オプションを定義し、解析結果を返す。
    引数:
      argv: 引数の一覧。None なら sys.argv を使う。
    戻り値:
      解析済みの argparse.Namespace。
    """
    parser = argparse.ArgumentParser(
        description="unittest の skip 件数を集計し、増加を検知する。"
    )
    parser.add_argument(
        "--label", required=True, help="基準値のラベル（例: ubuntu-python3.14）"
    )
    parser.add_argument(
        "--baseline", type=Path, default=DEFAULT_BASELINE, help="基準値 JSON のパス"
    )
    parser.add_argument(
        "--start-dir", type=Path, default=Path("tests"), help="テストを探すディレクトリ"
    )
    parser.add_argument(
        "--json-out", type=Path, default=None, help="JSON レポートの出力先"
    )
    parser.add_argument(
        "--markdown-out", type=Path, default=None, help="Markdown レポートの出力先"
    )
    return parser.parse_args(argv)


# {"責務": "テスト実行・集計・基準値比較を行い、終了コードとして結果を返す。", "処理": "テストを実行し件数を基準値と比べ、レポートを書いてから判定する。テスト失敗は1、skip 増加は2を返す。", "引数": {"argv": "コマンドライン引数の一覧。None なら sys.argv"}, "戻り値": "終了コード（0・1・2・3）"}
def main(argv: list[str] | None = None) -> int:
    """テスト実行・集計・基準値比較を行い、終了コードを返す。

    責務: CI のエントリポイントとして、テスト結果と skip 増加を終了コードで示す。
    処理: テストを実行し、件数を基準値と比べ、レポートを書き出してから判定する。
          テスト失敗は 1、skip 増加は 2 を優先順で返す。
    引数:
      argv: コマンドライン引数の一覧。None なら sys.argv を使う。
    戻り値:
      終了コード（0・1・2・3）。
    """
    args = parse_args(argv)
    try:
        baseline = load_baseline(args.baseline, args.label)
    except ConfigError as error:
        print(f"skip_gate: {error}", file=sys.stderr)
        return 3

    suite = discover_suite(args.start_dir)
    result, records = run_suite(suite, sys.stderr)
    summary = summarize(records)
    problems = compare_with_baseline(summary, baseline)
    notes = compare_decreases(summary, baseline)
    ok = result.wasSuccessful()
    report = build_report(
        args.label, result.testsRun, ok, records, summary, problems, notes
    )
    markdown = render_markdown(report, baseline)
    write_outputs(report, markdown, args.json_out, args.markdown_out)

    print(
        f"skip_gate[{args.label}]: ran={result.testsRun} skipped={summary['total']} baseline={baseline.get('total', 0)}"
    )
    for problem in problems:
        print(f"skip_gate: 増加: {problem}", file=sys.stderr)
    for note in notes:
        print(f"skip_gate: 減少（基準値の更新を検討）: {note}")

    if not ok:
        return 1
    if problems:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
