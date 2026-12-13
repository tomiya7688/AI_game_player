"""Claude CLI（haiku・effort low）の登録値と、ログイン事前確認（precheck）。

設計書: doc/design/issue-1005-claude-cli-registration.md
起動は external_agent_runner（#569）、登録と検問は external_agent_registration（#568）が行います。
この部品は、それらへ載せる値を作り、`claude auth status` の結果を登録簿へ記録するだけです。
標準出力・標準エラーの本文は、結果にも記録にも残しません（個人情報になり得るため）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import threading

from ai_game_player.external_agent_registration import (
    IMAGE_DATA_CLASS_MARKERS,
    AuthKind,
    ExternalAgentPermissionProfile,
    ExternalAgentRegistration,
    ExternalAgentRegistry,
    TransportKind,
)
from ai_game_player.external_agent_runner import (
    ExternalAgentRunner,
    RunnerPolicy,
    RunnerRequest,
)

CLAUDE_REGISTRATION_ID = "claude_cli_haiku_low"
# 判断機の出力の固定スキーマ（doc/design/issue-443-claude-cli-judge.md の「出力」と同一）
CLAUDE_JUDGE_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "preferred_categories": {"type": "array", "items": {"type": "string"}},
        "avoid_categories": {"type": "array", "items": {"type": "string"}},
        "goal_ref": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["preferred_categories", "avoid_categories", "goal_ref", "reason"],
    "additionalProperties": False,
}
# 子へ渡す環境変数の名前。個人識別情報・秘密の名前は入れない
CLAUDE_ENV_ALLOWLIST = (
    "PATH",
    "SystemRoot",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
)
CLAUDE_EXECUTABLE_NAMES = ("claude.exe", "claude")
AUTH_STATUS_ARGV = ("auth", "status")
AUTH_TIMEOUT_S = 20.0
# 登録時に固定する引数。空文字列は登録契約が拒否するため、--tools は「=」つきの1要素で空を表す
CLAUDE_FIXED_ARGS = (
    "-p",
    "--model",
    "haiku",
    "--effort",
    "low",
    "--tools=",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--strict-mcp-config",
    "--output-format",
    "json",
    "--json-schema",
)
# detailへ残す固定コード（出力の本文は残さない）
DETAIL_OK = "ok"
DETAIL_NOT_AUTHENTICATED = "claude_not_authenticated"
DETAIL_FAILED = "claude_precheck_failed"
# 通知状態
STATE_UNKNOWN = "unknown"
STATE_LOGGED_IN = "logged_in"
STATE_NOT_AUTHENTICATED = "not_authenticated"
STATE_FAILED = "failed"


# {
#   "責務": "Claude CLI（haiku・effort low）の登録値を作る。登録契約（#568）を通る値だけを返す",
#   "処理": ["画像を示すprivacy区分を拒否する", "固定引数とスキーマJSONを並べる", "読み取り専用・副作用なしのPermissionで登録を組み立てる"],
#   "引数": {"executable": "claudeの実行ファイルの絶対パス", "data_classes": "送る可能性があるprivacy区分ID"},
#   "戻り値": {"registration": "ExternalAgentRegistration"}
# }
def build_claude_cli_registration(
    executable: str,
    data_classes: tuple[str, ...] = ("decision_context_summary",),
) -> ExternalAgentRegistration:
    for name in data_classes:
        if isinstance(name, str) and any(
            marker in name for marker in IMAGE_DATA_CLASS_MARKERS
        ):
            raise ValueError("Claude CLIへ画像のprivacy区分は送れません")
    schema_json = json.dumps(
        CLAUDE_JUDGE_SCHEMA, separators=(",", ":"), ensure_ascii=True
    )
    permission = ExternalAgentPermissionProfile(
        read_only=True,
        side_effects="none",
        data_classes=data_classes,
        session_policy="ephemeral",
        max_concurrency=1,
        max_calls_per_hour=12,
        timeout_s=60.0,
    )
    return ExternalAgentRegistration(
        registration_id=CLAUDE_REGISTRATION_ID,
        transport_kind=TransportKind.CLI_EXEC,
        capabilities=frozenset({"judge"}),
        permission=permission,
        executable=executable,
        auth_kind=AuthKind.APP_ACCOUNT,
        modalities=frozenset({"text", "json"}),
        argv_template=(*CLAUDE_FIXED_ARGS, schema_json),
        env_allowlist=CLAUDE_ENV_ALLOWLIST,
        provenance="user_installed",
    )


# {
#   "責務": "claudeの実行ファイルを探し、実在する通常ファイルの絶対パスにする",
#   "処理": ["名前ごとにwhichを呼ぶ", "相対パスはresolveで絶対化する", "実在する通常ファイルだけを返す"],
#   "引数": {"which": "名前から場所を引く関数（注入可能）", "names": "探す名前の並び"},
#   "戻り値": {"path": "絶対パス。見つからなければNone"}
# }
def resolve_claude_executable(
    which: Callable[[str], str | None] = shutil.which,
    names: tuple[str, ...] = CLAUDE_EXECUTABLE_NAMES,
) -> str | None:
    for name in names:
        found = which(name)
        if not found:
            continue
        try:
            path = Path(found)
            if not path.is_absolute():
                path = path.resolve()
            if path.is_file():
                return str(path)
        except (OSError, ValueError):
            continue  # 解決できない候補は次の名前へ
    return None


# {
#   "責務": "ログイン確認1回の結果（不変）。出力の本文は持たない",
#   "フィールド": {
#     "status": "logged_in / not_authenticated / failed",
#     "recorded": "登録簿へ記録できたか（世代が変わっていたらFalse）",
#     "notify": "未ログインへ変わった時だけTrue（利用者へclaude auth loginを促す合図）"
#   }
# }
@dataclass(frozen=True)
class ClaudeAuthResult:
    status: str
    recorded: bool
    notify: bool


# {
#   "責務": "標準出力のJSONにloggedInが真偽値であることだけを検査する（本文は読まない）",
#   "処理": ["loggedInの型を調べる"],
#   "引数": {"data": "標準出力のJSONオブジェクト"},
#   "戻り値": {"code": "正しければNone。不正なら固定コード"}
# }
def _validate_auth_output(data: object) -> str | None:
    if isinstance(data, dict) and isinstance(data.get("loggedIn"), bool):
        return None
    return "logged_in_invalid"


# {
#   "責務": "claude auth status を1回起動してログイン状態を登録簿へ記録し、未ログイン通知を1回だけにする",
#   "フィールド": {
#     "_registry": "登録簿",
#     "_registration_id": "対象の登録ID",
#     "_runner": "起動部品（注入）",
#     "_workdir": "空の専用作業ディレクトリ",
#     "_status_argv": "実行ファイルの後ろに付ける引数（既定はauth status。試験でfakeへ差し替える）",
#     "_timeout_s": "起動の期限秒",
#     "_state": "通知状態（unknown/logged_in/not_authenticated/failed）",
#     "_lock": "状態を守るロック"
#   }
# }
class ClaudeAuthChecker:
    # {
    #   "責務": "確認に必要な部品を保持する",
    #   "処理": ["引数を保持する", "通知状態をunknownにする"],
    #   "引数": {"registry": "登録簿", "registration_id": "登録ID", "runner": "起動部品", "workdir": "空の専用作業ディレクトリ", "status_argv": "状態確認の引数（既定はauth statusのみ）", "timeout_s": "期限秒", "allow_custom_status_argv": "既定と違うstatus_argvを試験用に許すか（キーワード専用・既定False）"},
    #   "戻り値": [],
    #   "エラー": "status_argvが既定と違い、allow_custom_status_argvがFalseならValueError"
    # }
    def __init__(
        self,
        registry: ExternalAgentRegistry,
        registration_id: str,
        runner: ExternalAgentRunner,
        workdir: Path,
        status_argv: tuple[str, ...] = AUTH_STATUS_ARGV,
        timeout_s: float = AUTH_TIMEOUT_S,
        *,
        allow_custom_status_argv: bool = False,
    ) -> None:
        # 本番で auth status 以外の引数を渡せないよう、既定と違う引数は試験用の明示フラグがある時だけ許す
        if tuple(status_argv) != AUTH_STATUS_ARGV and not allow_custom_status_argv:
            raise ValueError(
                "status_argvは既定のauth statusのみです（試験用はallow_custom_status_argv=True）"
            )
        self._registry = registry
        self._registration_id = registration_id
        self._runner = runner
        self._workdir = Path(workdir)
        self._status_argv = status_argv
        self._timeout_s = timeout_s
        self._state = STATE_UNKNOWN
        self._lock = threading.Lock()

    # {
    #   "責務": "ログイン状態を1回確認して記録する。例外にしない（実行時の失敗はfailedで返す）",
    #   "処理": ["開始時の世代と登録を控える", "auth statusを1回だけ起動する", "loggedInの真偽だけで状態を決める", "固定コードで記録する", "通知状態を更新してnotifyを決める"],
    #   "引数": {"now_ms": "確認時刻ms"},
    #   "戻り値": {"result": "ClaudeAuthResult"}
    # }
    def check(self, now_ms: float) -> ClaudeAuthResult:
        revision = self._registry.registration_revision(self._registration_id)
        status = self._probe(revision)
        ok = status == STATE_LOGGED_IN
        detail = {
            STATE_LOGGED_IN: DETAIL_OK,
            STATE_NOT_AUTHENTICATED: DETAIL_NOT_AUTHENTICATED,
        }.get(status, DETAIL_FAILED)
        recorded = False
        if revision is not None:
            recorded = self._registry.record_precheck(
                self._registration_id, ok, now_ms, detail, revision=revision
            )
        with self._lock:
            notify = (
                status == STATE_NOT_AUTHENTICATED
                and self._state != STATE_NOT_AUTHENTICATED
            )
            self._state = status
        return ClaudeAuthResult(status=status, recorded=recorded, notify=notify)

    # {
    #   "責務": "起動して結果を3値の状態へ変える。出力の本文は読まない",
    #   "処理": ["登録から実行ファイルと環境変数名を取り出す", "RunnerPolicyを作って起動する", "okならloggedInの真偽で分ける", "それ以外はfailed"],
    #   "引数": {"revision": "開始時の世代。登録が無ければNone"},
    #   "戻り値": {"status": "logged_in / not_authenticated / failed"}
    # }
    def _probe(self, revision: int | None) -> str:
        registration = self._lookup_registration() if revision is not None else None
        if registration is None or registration.executable is None:
            return STATE_FAILED
        try:
            policy = RunnerPolicy(
                argv=(registration.executable, *self._status_argv),
                cwd=self._workdir,
                env_allowlist=registration.env_allowlist,
                timeout_s=self._timeout_s,
            )
            request = RunnerRequest(
                request_id="claude-auth-status", validator=_validate_auth_output
            )
            result = self._runner.run(policy, request)
        except Exception:  # noqa: BLE001 実行ファイル消失などで例外にせずfailedで返す
            return STATE_FAILED
        if result.status != "ok" or not isinstance(result.value, dict):
            return STATE_FAILED
        logged_in = result.value.get("loggedIn")
        if logged_in is True:
            return STATE_LOGGED_IN
        if logged_in is False:
            return STATE_NOT_AUTHENTICATED
        return STATE_FAILED

    # {
    #   "責務": "登録簿から対象の登録を公開メソッドで取り出す",
    #   "処理": ["登録簿のget_registrationを登録IDで呼ぶ"],
    #   "引数": [],
    #   "戻り値": {"registration": "登録。無ければNone"}
    # }
    def _lookup_registration(self) -> ExternalAgentRegistration | None:
        return self._registry.get_registration(self._registration_id)
