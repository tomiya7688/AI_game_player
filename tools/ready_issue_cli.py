"""Ready選択器を CLI から実行し、8k pack・cursor・終了コードを作ります。

設計: doc/design/issue-682-ready-selection.md
issue_context.main の --ready / --cursor から呼ばれます。既定の挙動は変えません。
"""

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from tools import issue_context
from tools import ready_issue_selection as rs
from tools.ready_issue_live import LiveReader

# {"責務":{"OUT_DIR":"packとmanifestとcursorを置くディレクトリ（issue_context.OUT の親）"}}
OUT_DIR = Path(".codex")

# {"責務":{"CLAIM_ROUNDS":"占有コメントの確認で候補を外し直す上限回数"}}
CLAIM_ROUNDS = 5


# {"責務":"CLI実行に必要な外部の読取関数を1つにまとめる",
#  "フィールド":{"fetch_metadata":"open Issueの一覧を返す関数","fetch_claimed":"占有中の番号の集合を返す関数",
#    "has_claim":"Issue番号の着手コメントを確かめる関数","reader":"LiveReaderの実体",
#    "out_dir":"出力ディレクトリ"}}
@dataclass(frozen=True)
class CliDeps:
    fetch_metadata: object
    fetch_claimed: object
    has_claim: object
    reader: object
    out_dir: Path


# {"責務":"本番用の外部読取関数を組み立てる",
#  "処理":["issue_context の一覧・占有・着手コメントの関数を使う","LiveReader を作る"],
#  "引数":[],
#  "戻り値":{"deps":"CliDeps"}}
def default_deps():
    return CliDeps(
        fetch_metadata=issue_context.fetch_issues,
        fetch_claimed=issue_context.fetch_claimed_issue_numbers,
        has_claim=issue_context.has_claim_comment,
        reader=LiveReader(),
        out_dir=OUT_DIR,
    )


# {"責務":"cursorファイルを読み、無効なJSONは空のcursorとして扱う（選択器がSTALE_CURSORにする）",
#  "処理":["パスが無ければNoneを返す","JSONとして読めなければ空の辞書を返す"],
#  "引数":{"path":"cursorファイルのパス（Noneなら指定なし）"},
#  "戻り値":{"cursor":"cursorの辞書、指定なしならNone"}}
def _load_cursor(path):
    if path is None:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# {"責務":"Issueを候補に含めたまま、占有コメントがあるものを外して選び直す",
#  "処理":["候補を選ぶ","着手コメントがあれば占有集合に加えて選び直す（上限まで）","選んだ結果を返す"],
#  "引数":{"metadata":"Issue一覧","reader":"LiveReader","pinned_main":"main SHA","cursor":"前回のcursor","claimed":"占有集合","deps":"CliDeps"},
#  "戻り値":{"report":"SelectionReport"}}
def _select_with_claims(metadata, pinned_main, cursor, claimed, deps):
    report = None
    for round_number in range(CLAIM_ROUNDS):
        report = rs.select_ready_issue(
            metadata,
            deps.reader.read_issue,
            deps.reader.read_dependency,
            cursor=cursor if round_number == 0 else None,
            pinned_main=pinned_main,
            claimed=frozenset(claimed),
            ancestor_check=deps.reader.ancestor_check,
        )
        if report.selected_issue is None or not deps.has_claim(report.selected_issue):
            return report
        claimed.add(report.selected_issue)
    return rs.SelectionReport(
        None,
        report.examined_ids,
        report.reasons + ("CLAIM_ROUNDS_EXCEEDED",),
        "UNVERIFIED",
        None,
        pinned_main,
        None,
        None,
        report.body_reads,
        report.dependency_reads,
        report.body_bytes,
    )


# {"責務":"選ばれたIssueが、選択後に本文・更新時刻・mainのまま変わっていないかを確かめる",
#  "処理":["Issueを読み直す","更新時刻・本文SHA-256・mainを比べる"],
#  "引数":{"report":"選択結果","pinned_main":"選択時のmain SHA","deps":"CliDeps"},
#  "戻り値":{"body":"変化がなければ読み直した本文、変化があればNone"}}
def _recheck(report, pinned_main, deps):
    fresh = deps.reader.read_issue(report.selected_issue)
    digest = hashlib.sha256(fresh["body"].encode("utf-8")).hexdigest()
    if (
        fresh["updated_at"] != report.issue_updated_at
        or digest != report.body_sha256
        or deps.reader.pinned_main() != pinned_main
    ):
        return None
    return fresh


# {"責務":"選択結果に応じてpackやcursorを書き、終了コードを返す",
#  "処理":["SELECTEDなら本文を再確認してpackを書く","INCOMPLETE_SEARCHならcursorを書き、旧packを無効にする","それ以外は旧packを無効にする"],
#  "引数":{"report":"SelectionReport","pinned_main":"main SHA","max_chars":"pack上限","deps":"CliDeps","issue_number":"--issue の値（無ければNone）"},
#  "戻り値":{"code":"終了コード"}}
def _finish(report, pinned_main, max_chars, deps, issue_number):
    out = deps.out_dir
    if report.completeness == "SELECTED":
        fresh = _recheck(report, pinned_main, deps)
        if fresh is None:
            rs.invalidate_pack(out, "RECHECK_CHANGED")
            print(
                "RECHECK_CHANGED: 選択後に本文・更新時刻・mainが変わったため、packを無効にしました。"
            )
            return 2
        text, allowed = rs.render_ready_pack(
            {"number": fresh["number"], "title": fresh["title"], "url": fresh["url"]},
            fresh["body"],
            pinned_main,
            max_chars=max_chars,
        )
        rs.write_pack_atomic(
            out,
            text,
            {
                "status": "SELECTED",
                "issue": fresh["number"],
                "main_sha": pinned_main,
                "issue_updated_at": fresh["updated_at"],
                "body_sha256": report.body_sha256,
                "implementation_allowed": allowed,
            },
        )
        return rs.exit_code_for(report, allowed)
    rs.invalidate_pack(out, report.completeness)
    if report.completeness == "INCOMPLETE_SEARCH":
        (out / "next_issue.cursor.json").write_text(
            json.dumps(report.next_cursor, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    elif report.completeness == "EXHAUSTED" and issue_number is not None:
        print(
            f"DO_NOT_IMPLEMENT: #{issue_number} はREADYではないため実装に使えません。"
        )
    return rs.exit_code_for(report, False)


# {"責務":"CLIの1回の実行を行い、結果の要約を表示する",
#  "処理":["main のSHAを取り、一覧と占有を取る","--issueなら対象だけに絞る","選択し、結果に応じて書く","失敗は旧packを無効にして終了コード1にする"],
#  "引数":{"issue_number":"--issue の値（無ければNone）","cursor_path":"--cursor のパス（無ければNone）","max_chars":"pack上限文字数","deps":"CliDeps（省略時は本番用）"},
#  "戻り値":{"code":"終了コード（0: 実装可能、1: 検証不能、2: 実装不可・続きあり）"},
#  "エラー":"外部の失敗は捕まえて終了コード1にする"}
def run(issue_number, cursor_path, max_chars, deps=None):
    deps = deps or default_deps()
    try:
        pinned_main = deps.reader.pinned_main()
        metadata = deps.fetch_metadata()
        if issue_number is not None:
            metadata = [item for item in metadata if item["number"] == issue_number]
        claimed = set(deps.fetch_claimed())
        cursor = _load_cursor(cursor_path)
        report = _select_with_claims(metadata, pinned_main, cursor, claimed, deps)
        code = _finish(report, pinned_main, max_chars, deps, issue_number)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        rs.invalidate_pack(deps.out_dir, "REFRESH_FAILED")
        print(f"[ERROR] Ready選択を更新できませんでした: {exc}")
        print("旧packは無効にしました。前のpackを使ってはいけません。")
        return 1
    print(
        f"completeness={report.completeness} selected={report.selected_issue} "
        f"body_reads={report.body_reads} body_bytes={report.body_bytes} "
        f"dependency_reads={report.dependency_reads}"
    )
    if report.reasons:
        print("reasons=" + ";".join(report.reasons))
    return code
