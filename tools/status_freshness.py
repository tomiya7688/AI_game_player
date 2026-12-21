"""実装状況の正本（implementation_status.md）の確認日と基準コミットが古くなっていないかを検査します。"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable

# 確認日とHEADの日付の差の上限（日）。設計書 issue-953 に理由を記載
MAX_AGE_DAYS = 21
# 基準コミットからHEADまでのコミット数の上限。設計書 issue-953 に理由を記載
MAX_COMMITS_BEHIND = 400
HEADER = re.compile(r"確認日：(\d{4}-\d{2}-\d{2})。統合ソース基準：`([0-9a-f]{7,40})`")
GitRunner = Callable[[list[str]], "str | None"]


# {
#   "責務": {"FreshnessResult": "鮮度検査の結果。okと、失敗の理由の一覧、検査を省いた事実の通知を持つ"},
#   "フィールド": {"ok": "閾値内で形式も正しければTrue", "problems": "失敗の理由（日本語）の一覧", "notice": "コミット数の検査を省略した場合の説明。省略しなければ空文字"}
# }
@dataclass(frozen=True)
class FreshnessResult:
    ok: bool
    problems: tuple[str, ...]
    notice: str = ""


# {
#   "責務": {"run_git": "gitを1回実行して標準出力を返す。失敗時はNoneにする"},
#   "処理": ["gitを実行する", "終了コードが0以外・実行不能ならNoneを返す"],
#   "引数": {"root": "リポジトリのルート", "args": "gitの引数"},
#   "戻り値": {"str | None": "標準出力。失敗時はNone"}
# }
def run_git(root: Path, args: list[str]) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except OSError:
        return None
    return completed.stdout if completed.returncode == 0 else None


# {
#   "責務": {"check_status_freshness": "文書の確認日・基準コミットを読み、日数とコミット数の閾値で古さを判定する"},
#   "処理": ["見出しの確認日と基準を正規表現で読む。読めなければ失敗", "HEADのコミット日時を取り、末尾のZ（UTC）は+00:00に直してから解釈する（Python 3.10はZを受け付けないため）。解釈できなければ失敗。日数差が上限を超えたら失敗", "コミット数を数え、上限を超えたら失敗", "数えられない時、基準コミットが存在せず浅い取得（shallow）の場合だけ日数のみで判定しnoticeに残す", "基準が存在する・浅い取得でない・git失敗（None）・数字でない出力は失敗にする"],
#   "引数": {"text": "文書の本文", "git": "git実行の関数。引数のリストから標準出力かNoneを返す", "max_age_days": "日数の上限", "max_commits": "コミット数の上限"},
#   "戻り値": {"FreshnessResult": "判定結果"}
# }
def check_status_freshness(
    text: str,
    git: GitRunner,
    max_age_days: int = MAX_AGE_DAYS,
    max_commits: int = MAX_COMMITS_BEHIND,
) -> FreshnessResult:
    match = HEADER.search(text)
    if match is None:
        return FreshnessResult(False, ("確認日と統合ソース基準を読めません",))
    problems: list[str] = []
    try:
        checked = date.fromisoformat(match.group(1))
    except ValueError:
        return FreshnessResult(False, ("確認日が日付として不正です",))
    head_time = git(["log", "-1", "--format=%cI", "HEAD"])
    if head_time is None:
        return FreshnessResult(False, ("HEADの日時を取得できません",))
    # Python 3.10のfromisoformatは末尾のZを解釈できないため、UTCの表記を+00:00に置き換える
    head_text = head_time.strip()
    if head_text[-1:] in ("Z", "z"):
        head_text = head_text[:-1] + "+00:00"
    try:
        head_date = datetime.fromisoformat(head_text).date()
    except ValueError:
        return FreshnessResult(False, ("HEADの日時を解釈できません",))
    age = (head_date - checked).days
    if age > max_age_days:
        problems.append(f"確認日がHEADより{age}日古い（上限{max_age_days}日）")
    count_text = git(["rev-list", "--count", f"{match.group(2)}..HEAD"])
    notice = ""
    if count_text is not None and count_text.strip().isdigit():
        behind = int(count_text.strip())
        if behind > max_commits:
            problems.append(f"基準からHEADまで{behind}コミット（上限{max_commits}）")
    else:
        # 基準コミットの存在を確かめる。存在するのに数えられないなら取得失敗として扱う
        base_exists = (
            git(["cat-file", "-e", f"{match.group(2)}^{{commit}}"]) is not None
        )
        shallow = git(["rev-parse", "--is-shallow-repository"])
        if not base_exists and shallow is not None and shallow.strip() == "true":
            # 浅い取得で基準コミットが無い場合だけ、日数のみで判定する
            notice = "浅い取得のためコミット数の検査を省略しました（日数のみで判定）"
        else:
            problems.append("基準からHEADまでのコミット数を取得できません")
    return FreshnessResult(not problems, tuple(problems), notice)
