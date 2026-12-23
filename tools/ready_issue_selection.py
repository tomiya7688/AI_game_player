"""Ready判定（#681）を使い、着手してよいIssueを1件選んで8k packへ入れる選択器です。

設計: doc/design/issue-682-ready-selection.md
I/Oは注入された読取関数だけで行い、ネットワークやgitを直接呼びません。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from tools.issue_context import REPO, key as priority_key, select_issue
from tools.spec_readiness import parse_packet

# {"責務":{"SCHEMA_CURSOR":"cursorのJSON形式の版"}}
SCHEMA_CURSOR = "ready-issue-cursor-v1"

# {"責務":{"SCHEMA_MANIFEST":"pack manifestのJSON形式の版"}}
SCHEMA_MANIFEST = "ready-issue-manifest-v1"

# {"責務":{"MAX_BODY_READS":"1起動で読める候補本文の上限件数（既存の仕様値）"}}
MAX_BODY_READS = 20

# {"責務":{"MAX_DEPENDENCY_READS":"1起動で読める依存Issueの上限件数。候補1件の依存数の上限も兼ねる"}}
MAX_DEPENDENCY_READS = 20

# {"責務":{"PACK_LIMIT":"Context Packの上限文字数（トークン数ではない）"}}
PACK_LIMIT = 8000

# {"責務":{"TRUSTED_ASSOCIATIONS":"承認コメントを数えてよい作者関係（GitHubのauthor_association）"}}
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER"})

# {"責務":{"APPROVAL":"候補本文の Design-Approval: <comment_id> <sha256> 行を捉える"}}
APPROVAL = re.compile(r"^Design-Approval:\s*([1-9][0-9]*)\s+([0-9a-f]{64})\s*$", re.M)

# {"責務":{"PARENT_TITLE":"Parent判定に使う題名の語（issue_context.select_issueと同じ語）"}}
PARENT_TITLE = re.compile(r"\bparent\b|親Issue", re.IGNORECASE)

# {"責務":{"PARENT_BODY":"本文中の Issue-Type: Parent 行を捉える"}}
PARENT_BODY = re.compile(r"^Issue-Type:\s*Parent\s*$", re.IGNORECASE | re.MULTILINE)


# {"責務":"選択結果を不変の値として保持する",
#  "フィールド":{"selected_issue":"選ばれたIssue番号。選ばれなければNone",
#    "examined_ids":"本文を読んだ番号（出現順）",
#    "reasons":"不採用・状態の理由（固定の接頭辞付き）",
#    "completeness":"SELECTED・EXHAUSTED・INCOMPLETE_SEARCH・UNVERIFIEDのいずれか",
#    "next_cursor":"続きから読むためのcursor。続きがなければNone",
#    "main_sha":"判定に使ったmainのSHA","issue_updated_at":"選んだIssueの更新時刻",
#    "body_sha256":"選んだ本文のSHA-256","body_reads":"本文の読取回数",
#    "dependency_reads":"依存の読取回数"}}
@dataclass(frozen=True)
class SelectionReport:
    selected_issue: int | None
    examined_ids: tuple[int, ...]
    reasons: tuple[str, ...]
    completeness: str
    next_cursor: dict | None
    main_sha: str
    issue_updated_at: str | None
    body_sha256: str | None
    body_reads: int
    dependency_reads: int
    body_bytes: int = 0


# {"責務":"上限到達を探索の打切りとして伝える例外",
#  "フィールド":"なし"}
class _BudgetExceeded(Exception):
    pass


# {"責務":"読取関数の失敗を、検証不能の理由として伝える例外",
#  "フィールド":"なし"}
class _Unverified(Exception):
    pass


# {"責務":"依存・本文の読取を1起動内で数え、同じ番号は1回だけ読む",
#  "フィールド":{"_read_issue":"本文の読取関数","_read_dependency":"依存の読取関数",
#    "_issues":"読取済みの本文の辞書","_dependencies":"読取済みの依存の辞書",
#    "body_reads":"本文の読取回数","dependency_reads":"依存の読取回数"}}
class _Reader:
    # {"責務":"読取関数と上限を受け取る",
    #  "処理":["読取関数を保存する","上限と空のキャッシュを用意する"],
    #  "引数":{"read_issue":"本文の読取関数","read_dependency":"依存の読取関数"},
    #  "戻り値":[]}
    def __init__(self, read_issue, read_dependency):
        self._read_issue = read_issue
        self._read_dependency = read_dependency
        self._issues = {}
        self._dependencies = {}
        self.body_reads = 0
        self.dependency_reads = 0
        self.body_bytes = 0

    # {"責務":"候補本文を1件読む（上限内で、読取済みならキャッシュを返す）",
    #  "処理":["キャッシュにあれば返す","上限に達していれば_BudgetExceededを投げる","読取関数を1回呼ぶ"],
    #  "引数":{"number":"Issue番号"},
    #  "戻り値":{"issue":"読取関数が返した辞書"},
    #  "エラー":"上限超過はBudgetExceeded、読取失敗はUnverifiedを投げる"}
    def issue(self, number):
        if number in self._issues:
            return self._issues[number]
        if self.body_reads >= MAX_BODY_READS:
            raise _BudgetExceeded("body")
        self.body_reads += 1
        try:
            value = self._read_issue(number)
        except Exception as exc:
            raise _Unverified(f"READ_FAILED:{type(exc).__name__}:#{number}") from exc
        self._issues[number] = value
        self.body_bytes += len((value.get("body") or "").encode("utf-8"))
        return value

    # {"責務":"本文を読んだ番号を、読んだ順に返す",
    #  "処理":["キャッシュのキーを読んだ順に並べる"],
    #  "引数":[],
    #  "戻り値":{"numbers":"本文を読んだ番号のタプル"}}
    def examined(self):
        return tuple(self._issues.keys())

    # {"責務":"依存Issueの事実を1件読む（上限内で、読取済みならキャッシュを返す）",
    #  "処理":["キャッシュにあれば返す","上限に達していれば_BudgetExceededを投げる","読取関数を1回呼ぶ"],
    #  "引数":{"number":"依存Issueの番号"},
    #  "戻り値":{"dependency":"読取関数が返した辞書"},
    #  "エラー":"上限超過はBudgetExceeded、読取失敗はUnverifiedを投げる"}
    def dependency(self, number):
        if number in self._dependencies:
            return self._dependencies[number]
        if self.dependency_reads >= MAX_DEPENDENCY_READS:
            raise _BudgetExceeded("dependency")
        self.dependency_reads += 1
        try:
            value = self._read_dependency(number)
        except Exception as exc:
            raise _Unverified(f"READ_FAILED:{type(exc).__name__}:#{number}") from exc
        self._dependencies[number] = value
        return value


# {"責務":"Issue本文のSHA-256を16進文字列で返す",
#  "処理":["UTF-8で符号化する","SHA-256の16進数を返す"],
#  "引数":{"text":"本文"},
#  "戻り値":{"digest":"64文字の16進数"}}
def _sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# {"責務":"Issue一覧の正規化済みダイジェストを作り、cursorの一致判定に使う",
#  "処理":["番号の昇順に並べる","number・title・state・ラベル名・updated_atだけを残す","ラベル名は並べ替えてJSONにし、SHA-256を取る"],
#  "引数":{"metadata":"Issueメタデータの一覧"},
#  "戻り値":{"digest":"一覧のSHA-256の16進数"}}
def _metadata_digest(metadata):
    rows = []
    for issue in sorted(metadata, key=lambda item: item["number"]):
        rows.append(
            {
                "number": issue["number"],
                "title": issue["title"],
                "state": issue.get("state"),
                "labels": sorted(label["name"] for label in issue.get("labels", [])),
                "updated_at": issue.get("updated_at"),
            }
        )
    text = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256_text(text)


# {"責務":"cursorが今回の一覧・リポジトリ・mainに一致するかを確かめ、開始位置を返す",
#  "処理":["cursorがNoneなら0を返す","schema・repository・main・digest・next_indexが一致すれば、その位置を返す","一致しなければSTALE_CURSORを理由にして0を返す"],
#  "引数":{"cursor":"前回のnext_cursor（dictまたはNone）","repository":"リポジトリ名","pinned_main":"判定基準のmain SHA","digest":"今回の一覧のダイジェスト","total":"候補の件数","reasons":"理由を追加する一覧"},
#  "戻り値":{"start":"読み始める候補の位置"}}
def _start_index(cursor, repository, pinned_main, digest, total, reasons):
    if cursor is None:
        return 0
    index = cursor.get("next_index") if isinstance(cursor, dict) else None
    if (
        isinstance(cursor, dict)
        and cursor.get("schema") == SCHEMA_CURSOR
        and cursor.get("repository") == repository
        and cursor.get("main_sha") == pinned_main
        and cursor.get("ordered_metadata_digest") == digest
        and isinstance(index, int)
        and not isinstance(index, bool)
        and 0 <= index <= total
    ):
        return index
    reasons.append("STALE_CURSOR")
    return 0


# {"責務":"本文の承認行（Design-Approval）を、見出しより前から1件読む",
#  "処理":["最初の「## 」見出しより前だけを対象にする","承認行の comment_id と sha256 を返す"],
#  "引数":{"body":"候補Issueの本文"},
#  "戻り値":{"approval":"(comment_id文字列, sha256) の組、無ければNone"}}
def _declared_approval(body):
    head = body.split("\n## ", 1)[0]
    match = APPROVAL.search(head)
    if match is None:
        return None
    return match.group(1), match.group(2)


# {"責務":"依存Issueが Parent（親Issue）かどうかを、題名・ラベル・本文から判定する",
#  "処理":["題名がParent語に一致すれば真","ラベル名に parent があれば真","本文に Issue-Type: Parent があれば真"],
#  "引数":{"dependency":"依存Issueの辞書"},
#  "戻り値":{"parent":"Parentかどうか"}}
def _is_parent_like(dependency):
    if PARENT_TITLE.search(dependency.get("title") or ""):
        return True
    if any(
        str(x.get("name", "")).lower() == "parent" for x in dependency.get("labels", [])
    ):
        return True
    return PARENT_BODY.search(dependency.get("body") or "") is not None


# {"責務":"1件の依存が候補の着手条件を満たすかを判定する",
#  "処理":["Parentなら確認が必要と返す","closedかつcompletedでなければ不採用","実装PRのmerge commitがあれば全てが祖先であることを確かめる","実装PRが未mergeだけなら不採用にする","無ければ、候補の承認行が信頼された承認と本文digestに一致するかを見る"],
#  "引数":{"dependency":"依存の事実","approval":"候補の承認行（組またはNone）","pinned_main":"判定基準のmain SHA","ancestor_check":"祖先判定関数またはNone"},
#  "戻り値":{"verdict":"OK・NEEDS_DEPENDENCY_REVIEW・NOT_SATISFIED・UNVERIFIEDのいずれか","reason":"理由（OKは空文字）"},
#  "エラー":"祖先判定が使えない時はUNVERIFIEDを返す"}
def _dependency_verdict(dependency, approval, pinned_main, ancestor_check):
    if _is_parent_like(dependency):
        return "NEEDS_DEPENDENCY_REVIEW", "PARENT_DEPENDENCY"
    if (
        dependency.get("state") != "closed"
        or dependency.get("state_reason") != "completed"
    ):
        return "NOT_SATISFIED", "DEPENDENCY_NOT_COMPLETED"
    commits = dependency.get("merged_commits") or ()
    if commits:
        if ancestor_check is None:
            return "UNVERIFIED", "ANCESTOR_CHECK_UNAVAILABLE"
        # 複数の実装PRがある場合、1件でもmainに無ければ成果は揃っていない
        for commit in commits:
            contained = ancestor_check(commit, pinned_main)
            if contained is None:
                return "UNVERIFIED", "ANCESTOR_CHECK_UNKNOWN"
            if not contained:
                return "NOT_SATISFIED", "DEPENDENCY_NOT_IN_MAIN"
        return "OK", ""
    if dependency.get("has_unmerged_implementation"):
        return "NOT_SATISFIED", "DEPENDENCY_PR_NOT_MERGED"
    if approval is None:
        return "NOT_SATISFIED", "DEPENDENCY_NOT_APPROVED"
    comment_id, digest = approval
    if dependency.get("body_sha256") != digest:
        return "NOT_SATISFIED", "DEPENDENCY_DIGEST_MISMATCH"
    for approved in dependency.get("approvals", []):
        if (
            str(approved.get("comment_id")) == comment_id
            and approved.get("author_association") in TRUSTED_ASSOCIATIONS
        ):
            return "OK", ""
    return "NOT_SATISFIED", "DEPENDENCY_NOT_APPROVED"


# {"責務":"1件の候補を読み、着手できるかを判定する",
#  "処理":["本文を読みparse_packetで判定する","READYでなければ理由を残して終わる","依存の数が上限を超えれば不採用にする","依存を1件ずつ判定し、1つでも満たさなければ不採用にする"],
#  "引数":{"number":"候補のIssue番号","reader":"_Reader","pinned_main":"判定基準のmain SHA","ancestor_check":"祖先判定関数またはNone","reasons":"理由を追加する一覧"},
#  "戻り値":{"issue":"着手可能なら読んだ本文の辞書、不可ならNone"},
#  "エラー":"上限超過はBudgetExceeded、検証不能はUnverifiedを投げる"}
def _judge(number, reader, pinned_main, ancestor_check, reasons):
    issue = reader.issue(number)
    body = issue.get("body") or ""
    report = parse_packet(body)
    if not report.executable:
        reasons.append(f"NOT_READY:#{number}:{report.status}")
        return None
    if len(report.dependencies) > MAX_DEPENDENCY_READS:
        reasons.append(f"TOO_MANY_DEPENDENCIES:#{number}")
        return None
    approval = _declared_approval(body)
    for dep_number in report.dependencies:
        if dep_number == number:
            reasons.append(f"DEPENDENCY_SELF:#{number}")
            return None
        dependency = reader.dependency(dep_number)
        verdict, reason = _dependency_verdict(
            dependency, approval, pinned_main, ancestor_check
        )
        if verdict == "UNVERIFIED":
            raise _Unverified(f"{reason}:#{dep_number}")
        if verdict != "OK":
            reasons.append(f"{verdict}:#{number}:#{dep_number}:{reason}")
            return None
    return issue


# {"責務":"候補一覧から、読取の範囲内で着手可能なIssueを1件選ぶ",
#  "処理":["作業Issueを優先順に並べる","cursorを検証して開始位置を決める","占有中の候補は位置を保ったまま読み飛ばす","候補を順に判定し、最初の着手可能Issueで止める","上限に達したら続きの位置を返す","最後まで見たら全件終了として返す"],
#  "引数":{"metadata":"Issueメタデータの一覧","read_issue":"本文の読取関数","read_dependency":"依存の読取関数","cursor":"前回のnext_cursor（任意）","pinned_main":"判定基準のmain SHA","repository":"リポジトリ名","claimed":"占有中のIssue番号の集合","ancestor_check":"祖先判定関数（任意）"},
#  "戻り値":{"report":"SelectionReport"}}
def select_ready_issue(
    metadata,
    read_issue,
    read_dependency,
    *,
    cursor=None,
    pinned_main,
    repository=REPO,
    claimed=frozenset(),
    ancestor_check=None,
):
    candidates = sorted(
        (item for item in metadata if select_issue([item]) is not None),
        key=priority_key,
    )
    digest = _metadata_digest(metadata)
    reasons = []
    start = _start_index(
        cursor, repository, pinned_main, digest, len(candidates), reasons
    )
    reader = _Reader(read_issue, read_dependency)
    index = start
    try:
        while index < len(candidates):
            number = candidates[index]["number"]
            # 占有は読み飛ばすだけにし、cursorの位置を占有の増減でずらさない
            if number in claimed:
                index += 1
                continue
            issue = _judge(number, reader, pinned_main, ancestor_check, reasons)
            if issue is not None:
                return _report(
                    reader,
                    pinned_main,
                    reasons,
                    "SELECTED",
                    selected=issue,
                    next_cursor=None,
                )
            index += 1
    except _BudgetExceeded:
        cursor_out = _cursor(repository, pinned_main, digest, index)
        return _report(
            reader, pinned_main, reasons, "INCOMPLETE_SEARCH", next_cursor=cursor_out
        )
    except _Unverified as exc:
        reasons.append(str(exc))
        return _report(reader, pinned_main, reasons, "UNVERIFIED")
    return _report(reader, pinned_main, reasons, "EXHAUSTED", next_cursor=None)


# {"責務":"cursorのJSON辞書を作る",
#  "処理":["schema・repository・main・digest・next_indexを入れる"],
#  "引数":{"repository":"リポジトリ名","pinned_main":"main SHA","digest":"一覧のダイジェスト","next_index":"次に読む候補の位置"},
#  "戻り値":{"cursor":"cursorの辞書"}}
def _cursor(repository, pinned_main, digest, next_index):
    return {
        "schema": SCHEMA_CURSOR,
        "repository": repository,
        "main_sha": pinned_main,
        "ordered_metadata_digest": digest,
        "next_index": next_index,
    }


# {"責務":"選択の終了状態からSelectionReportを組み立てる",
#  "処理":["選ばれたIssueがあれば番号・更新時刻・本文のSHA-256を入れる","読取回数を入れる"],
#  "引数":{"reader":"_Reader","pinned_main":"main SHA","reasons":"理由一覧","completeness":"終了状態","selected":"選ばれた本文の辞書（任意）","next_cursor":"続きのcursor（任意）"},
#  "戻り値":{"report":"SelectionReport"}}
def _report(
    reader, pinned_main, reasons, completeness, selected=None, next_cursor=None
):
    if selected is None:
        selected_number, updated, digest = None, None, None
    else:
        selected_number = selected["number"]
        updated = selected.get("updated_at")
        digest = _sha256_text(selected.get("body") or "")
    return SelectionReport(
        selected_issue=selected_number,
        examined_ids=reader.examined(),
        reasons=tuple(reasons),
        completeness=completeness,
        next_cursor=next_cursor,
        main_sha=pinned_main,
        issue_updated_at=updated,
        body_sha256=digest,
        body_reads=reader.body_reads,
        dependency_reads=reader.dependency_reads,
        body_bytes=reader.body_bytes,
    )


# {"責務":"選ばれたIssueの本文を、上限内の1つのpackにする",
#  "処理":["番号・題名・URL・main SHA・本文のSHA-256を先頭に書く","本文全体が上限内なら本文を入れて implementation_allowed を真にする","上限を超えるなら本文を入れず TRUNCATED と原Issue参照を書き、偽を返す"],
#  "引数":{"issue":"番号・題名・URLを持つ辞書","body":"本文全体","main_sha":"判定基準のmain SHA","max_chars":"上限文字数（トークン数ではない）"},
#  "戻り値":{"text":"packの本文","implementation_allowed":"実装に使ってよいかどうか"}}
def render_ready_pack(issue, body, main_sha, max_chars=PACK_LIMIT):
    header = "\n".join(
        [
            "# Ready Issue Pack",
            "",
            f"Issue: #{issue['number']} — {issue['title']}",
            f"Source of Truth: {issue['url']}",
            f"Main: {main_sha}",
            f"Body-SHA256: {_sha256_text(body)}",
            "",
        ]
    )
    if len(body) + len(header) <= max_chars:
        return header + body + "\n", True
    notice = (
        "[TRUNCATED: 本文が上限を超えたため実装に使えません。"
        "原Issueの本文を読んでください。]"
    )
    return header + notice + "\n", False


# {"責務":"manifestを読み取り可能なJSONとして書く",
#  "処理":["辞書をJSON文字列にする","UTF-8で書く"],
#  "引数":{"path":"書込先","data":"manifestの辞書"},
#  "戻り値":[]}
def _write_manifest(path, data):
    text = json.dumps(
        {"schema": SCHEMA_MANIFEST, **data},
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    path.write_text(text + "\n", encoding="utf-8")


# {"責務":"packを無効化する（manifestをvalid=falseにし、旧packを削除する）",
#  "処理":["manifestをvalid=falseで書く","旧packの削除を試す","削除の成否を返す"],
#  "引数":{"out_dir":"出力先ディレクトリ","reason":"無効化の理由"},
#  "戻り値":{"removed":"旧packを削除できたかどうか"},
#  "エラー":"manifestが書けない場合はOSErrorを投げる"}
def invalidate_pack(out_dir, reason):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _write_manifest(
        out / "next_issue.manifest.json", {"valid": False, "reason": reason}
    )
    try:
        (out / "next_issue.md").unlink(missing_ok=True)
    except OSError:
        return False
    return True


# {"責務":"packを一時ファイル経由で書き、検証後に置き換える",
#  "処理":["manifestをvalid=falseにして旧packを無効にする","一時ファイルに書いて読み戻し、一致を確かめる","os.replaceで置き換え、manifestをvalid=trueにする"],
#  "引数":{"out_dir":"出力先ディレクトリ","text":"packの本文","manifest":"manifestに入れる値の辞書（valid以外）"},
#  "戻り値":{"written":"置き換えが完了したかどうか"},
#  "エラー":"途中で失敗したらOSErrorを投げ、呼び出し側は旧packを使わない"}
def write_pack_atomic(out_dir, text, manifest):
    out = Path(out_dir)
    invalidate_pack(out, "refresh in progress")
    temp = out / "next_issue.md.tmp"
    temp.write_text(text, encoding="utf-8")
    if temp.read_text(encoding="utf-8") != text:
        raise OSError("temporary pack verification failed")
    os.replace(temp, out / "next_issue.md")
    _write_manifest(out / "next_issue.manifest.json", {**manifest, "valid": True})
    return True


# {"責務":"manifestが現在のmain・Issue更新・本文と一致し、packを使ってよいかを判定する",
#  "処理":["validがTrueかを見る","main SHA・更新時刻・本文SHA-256の一致を見る"],
#  "引数":{"manifest":"読み込んだmanifestの辞書","main_sha":"現在のmain SHA","issue_updated_at":"現在のIssue更新時刻","body_sha256":"現在の本文SHA-256"},
#  "戻り値":{"current":"packを使ってよいかどうか"}}
def is_pack_current(manifest, main_sha, issue_updated_at, body_sha256):
    return (
        manifest.get("valid") is True
        and manifest.get("main_sha") == main_sha
        and manifest.get("issue_updated_at") == issue_updated_at
        and manifest.get("body_sha256") == body_sha256
    )


# {"責務":"選択結果と pack の状態から終了コードを決める",
#  "処理":["UNVERIFIEDは1","SELECTEDかつpackが実装可能なら0","それ以外は2"],
#  "引数":{"report":"SelectionReport","implementation_allowed":"packが実装に使えるかどうか"},
#  "戻り値":{"code":"終了コード（0・1・2）"}}
def exit_code_for(report, implementation_allowed):
    if report.completeness == "UNVERIFIED":
        return 1
    if report.completeness == "SELECTED" and implementation_allowed:
        return 0
    return 2
