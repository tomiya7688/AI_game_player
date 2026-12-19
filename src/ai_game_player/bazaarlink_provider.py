"""BazaarLink（OpenAI互換）フォールバック接続口。

設計書: doc/design/issue-1017-bazaarlink-openai-compatible-fallback.md
既定は無効。有効化・同意・APIキー・無料モデルの許可リスト・上限のすべてを満たした時だけ呼びます。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
import logging
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ai_game_player.external_agent_registration import (
    AuthKind,
    DeploymentKind,
    ExternalAgentPermissionProfile,
    ExternalAgentRegistration,
    TransportKind,
)
from ai_game_player.models import ActionDecision

# 公式で確認した値（2026-12-16）。上限は公式の食い違いのため低い方を採用する
DEFAULT_BASE_URL = "https://api.bazaarlink.ai/v1"
API_KEY_ENV_NAME = "BAZAARLINK_API_KEY"
BAZAARLINK_REGISTRATION_ID = "bazaarlink"
# 登録が宣言する送信区分の推奨値（利用者が同意した範囲で絞られる。画像・knowledgeは含めない）
BAZAARLINK_DEFAULT_DATA_CLASSES = ("decision_context",)
FREE_MODEL_ALLOWLIST = (
    "deepseek/deepseek-flash-free",
    "qwen/qwen3.7-flash",
    "stealth/glyph-cluster",
    "reflection/beam-contributor",
    "nvidia/nemotron-3.5-lightning-free",
    "deepseek/deepseek-v4-flash-0731free",
)
DEFAULT_RPM = 10
DEFAULT_DAILY_UNITS = 50
DEFAULT_TIMEOUT_S = 20.0
MAX_RESPONSE_BYTES = 1_000_000
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ALLOWED_RESPONSE_FIELDS = frozenset(
    {"action_id", "reason", "snapshot_id", "screen_id", "state_signature"}
)
# 結果の種類（ログと戻り値に使う固定コード）
RESULT_CODES = (
    "ok",
    "disabled",
    "no_consent",
    "no_key",
    "model_rejected",
    "rate_limited",
    "deadline_exceeded",
    "invalid_response",
    "transport_error",
    "no_candidates",
)
# 判断機のフォールバック順（#443）。Claude CLI -> BazaarLink -> 降格
FALLBACK_ORDER = ("claude_cli", "bazaarlink", "demote")

LOGGER = logging.getLogger("ai_game_player.bazaarlink")

# 戻り値は (HTTPステータス, 本文bytes)
HttpPost = Callable[[str, Mapping[str, str], bytes, float], tuple[int, bytes]]


# {
#   "責務": "BazaarLinkの設定（非秘密）。既定は無効",
#   "フィールド": {
#     "enabled": "有効フラグ。既定False",
#     "base_url": "ベースURL",
#     "model": "使うモデルID（許可リスト内のみ）",
#     "model_allowlist": "無料と確認済みのモデルID",
#     "rpm": "毎分の上限回数",
#     "daily_units": "1日の上限回数",
#     "timeout_s": "1回の通信の最大秒数"
#   }
# }
@dataclass(frozen=True)
class BazaarLinkConfig:
    enabled: bool = False
    base_url: str = DEFAULT_BASE_URL
    model: str = FREE_MODEL_ALLOWLIST[0]
    model_allowlist: tuple[str, ...] = FREE_MODEL_ALLOWLIST
    rpm: int = DEFAULT_RPM
    daily_units: int = DEFAULT_DAILY_UNITS
    timeout_s: float = DEFAULT_TIMEOUT_S

    # {
    #   "責務": "辞書（設定ファイル）から設定を作る。秘密に当たるキーは受け付けない",
    #   "処理": ["未知キーと秘密名のキーを拒否", "型を調べて構築する"],
    #   "引数": {"data": "設定辞書"},
    #   "戻り値": {"config": "BazaarLinkConfig"}
    # }
    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> BazaarLinkConfig:
        known = {
            "enabled",
            "base_url",
            "model",
            "model_allowlist",
            "rpm",
            "daily_units",
            "timeout_s",
        }
        unknown = set(data) - known
        if unknown:
            raise ValueError("設定に未知のキーがあります（APIキーは設定に書けません）")
        values = dict(data)
        if "model_allowlist" in values:
            values["model_allowlist"] = tuple(values["model_allowlist"])  # type: ignore[arg-type]
        return cls(**values)  # type: ignore[arg-type]


# {
#   "責務": "1回の呼出し結果。降格の理由を固定コードで持つ",
#   "フィールド": {"status": "RESULT_CODESのいずれか", "decision": "okの時だけ検証済みの判断。ほかはNone"}
# }
@dataclass(frozen=True)
class BazaarLinkResult:
    status: str
    decision: ActionDecision | None = None


# {
#   "責務": "リダイレクトを追わない。キーを別のホストへ送らないため",
#   "フィールド": {}
# }
class _NoRedirect(HTTPRedirectHandler):
    # {
    #   "責務": "リダイレクトを拒否する",
    #   "処理": ["Noneを返して追従しない"],
    #   "引数": {"req": "要求", "fp": "応答", "code": "状態", "msg": "文言", "headers": "ヘッダ", "newurl": "転送先"},
    #   "戻り値": {"request": "常にNone"}
    # }
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


# {
#   "責務": "標準ライブラリでHTTP POSTする既定の通信部。例外はステータスへ直し、本文は返さない失敗は例外にする",
#   "処理": ["リダイレクト無しのopenerで送る", "HTTPErrorは状態と本文を返す", "本文は上限バイトまで読む"],
#   "引数": {"url": "宛先", "headers": "ヘッダ", "body": "本文", "timeout": "秒"},
#   "戻り値": {"result": "(状態コード, 本文bytes)"}
# }
def _default_http_post(
    url: str, headers: Mapping[str, str], body: bytes, timeout: float
) -> tuple[int, bytes]:
    request = Request(url, data=body, headers=dict(headers), method="POST")
    opener = build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            return int(response.status), response.read(MAX_RESPONSE_BYTES)
    except HTTPError as exc:
        return int(exc.code), exc.read(MAX_RESPONSE_BYTES)


# {
#   "責務": "ベースURLがhttpsか、テスト用のループバックhttpかを調べる",
#   "処理": ["スキームとホストを調べる", "認証情報入りURLを拒否する"],
#   "引数": {"base_url": "調べるURL"},
#   "戻り値": {"ok": "許すURLならTrue"}
# }
def _base_url_is_safe(base_url: str) -> bool:
    try:
        parts = urlsplit(base_url)
        host = parts.hostname
    except ValueError:
        return False
    if parts.username or parts.password or not host:
        return False
    return parts.scheme == "https" or (
        parts.scheme == "http" and host in LOOPBACK_HOSTS
    )


# {
#   "責務": "#568の登録契約に合わせた、BazaarLink接続口の宣言を作る（Kadokaが直接HTTPSで呼ぶ）",
#   "処理": ["transport_kind=provider_api・deployment_kind=remote_directを固定する", "外部送信をtrueと宣言する", "APIキーの値は含めず、環境変数名だけを書く"],
#   "引数": {"data_classes": "送るprivacy区分ID（呼び出し側が列挙する）"},
#   "戻り値": {"descriptor": "登録宣言の辞書"}
# }
def registration_descriptor(data_classes: tuple[str, ...]) -> dict[str, object]:
    return {
        "registration_id": BAZAARLINK_REGISTRATION_ID,
        "transport_kind": "provider_api",
        "deployment_kind": "remote_direct",
        "capabilities": ["decision"],
        "privacy": {
            "may_transmit_off_device": True,
            "data_classes": list(data_classes),
        },
        "auth": {"kind": "env_var", "auth_env_name": API_KEY_ENV_NAME},
    }


# {
#   "責務": "BazaarLink接続口の登録値（#568の契約）を作る。provider_api・remote_direct・env_varで、キーの値は持たない",
#   "処理": ["読取専用・副作用なしのPermissionを作る", "回数の上限は1日の上限（DEFAULT_DAILY_UNITS）以内にする", "環境変数名だけを持つ登録を組み立てる"],
#   "引数": {"data_classes": "送るprivacy区分ID（利用者が同意した範囲の内側。1件以上）", "timeout_s": "1回の最大秒数"},
#   "戻り値": {"registration": "ExternalAgentRegistration"}
# }
def build_bazaarlink_registration(
    data_classes: tuple[str, ...],
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ExternalAgentRegistration:
    permission = ExternalAgentPermissionProfile(
        read_only=True,
        side_effects="none",
        data_classes=data_classes,
        session_policy="ephemeral",
        max_concurrency=1,
        max_calls_per_hour=DEFAULT_DAILY_UNITS,
        timeout_s=timeout_s,
    )
    return ExternalAgentRegistration(
        registration_id=BAZAARLINK_REGISTRATION_ID,
        transport_kind=TransportKind.PROVIDER_API,
        capabilities=frozenset({"decision"}),
        permission=permission,
        auth_kind=AuthKind.ENV_VAR,
        modalities=frozenset({"text", "json"}),
        provenance="bundled",
        deployment_kind=DeploymentKind.REMOTE_DIRECT,
        auth_env_name=API_KEY_ENV_NAME,
    )


# {
#   "責務": "BazaarLinkへ無料枠のモデルだけで判断を問い合わせる接続口。失敗は例外にせず降格コードで返す",
#   "フィールド": {
#     "_config": "設定",
#     "_http_post": "通信部（テストで差し替える）",
#     "_env": "環境変数の辞書（テストで差し替える）",
#     "_clock": "秒を返す時計（上限と期限の計算用）",
#     "_log": "ログ関数（記録は時刻・モデルID・結果・バイト数だけ）",
#     "_minute": "直近60秒の呼出し時刻",
#     "_day": "直近24時間の呼出し時刻"
#   }
# }
class BazaarLinkProvider:
    # {
    #   "責務": "設定と差し替え可能な部品を受け取る",
    #   "処理": ["保持する", "呼出し記録の入れ物を用意する"],
    #   "引数": {"config": "設定", "http_post": "通信部。省略で標準ライブラリ", "env": "環境変数。省略でos.environ", "clock": "時計。省略でtime.monotonic", "log": "ログ関数。省略でlogging"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        config: BazaarLinkConfig | None = None,
        http_post: HttpPost | None = None,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], float] | None = None,
        log: Callable[[dict[str, object]], None] | None = None,
    ) -> None:
        self._config = config or BazaarLinkConfig()
        self._http_post = http_post or _default_http_post
        self._env = env if env is not None else os.environ
        self._clock = clock or time.monotonic
        self._log = log or self._default_log
        self._minute: deque[float] = deque()
        self._day: deque[float] = deque()

    # {
    #   "責務": "ログを標準loggingへ出す（本文・キーを含まない辞書だけを受ける）",
    #   "処理": ["JSONにして情報レベルで記録する"],
    #   "引数": {"entry": "記録する辞書"},
    #   "戻り値": []
    # }
    @staticmethod
    def _default_log(entry: dict[str, object]) -> None:
        LOGGER.info(json.dumps(entry, ensure_ascii=False))

    # {
    #   "責務": "呼出しの事実だけを記録する（時刻・モデルID・結果の種類・要約のバイト数）",
    #   "処理": ["プロンプト本文・応答本文・キーを含めない辞書を作って渡す"],
    #   "引数": {"model": "モデルID", "status": "結果の種類", "size": "送った要約のバイト数"},
    #   "戻り値": []
    # }
    def _record(self, model: str, status: str, size: int) -> None:
        self._log(
            {"time": time.time(), "model": model, "result": status, "bytes": size}
        )

    # {
    #   "責務": "毎分・1日の上限内か調べ、内なら今回の呼出しを数える",
    #   "処理": ["古い記録を捨てる", "どちらかが上限ならFalse", "数えてTrue"],
    #   "引数": {"now": "現在の秒"},
    #   "戻り値": {"ok": "呼んでよいならTrue"}
    # }
    def _take_quota(self, now: float) -> bool:
        while self._minute and now - self._minute[0] >= 60.0:
            self._minute.popleft()
        while self._day and now - self._day[0] >= 86_400.0:
            self._day.popleft()
        if len(self._minute) >= self._config.rpm:
            return False
        if len(self._day) >= self._config.daily_units:
            return False
        self._minute.append(now)
        self._day.append(now)
        return True

    # {
    #   "責務": "応答本文から判断を取り出して検証する。候補外のaction_idや形式不備は捨てる",
    #   "処理": ["OpenAI互換のchoices[0].message.contentを取り出す", "JSON辞書か・未知の項目が無いか調べる", "action_idが候補内の文字列か・reasonが文字列か調べる"],
    #   "引数": {"body": "応答本文bytes", "allowed": "実行を許す候補ID", "model": "モデルID"},
    #   "戻り値": {"decision": "検証済みの判断。不正ならNone"}
    # }
    @staticmethod
    def _parse_decision(
        body: bytes, allowed: frozenset[str], model: str
    ) -> ActionDecision | None:
        try:
            outer = json.loads(body.decode("utf-8"))
            content = outer["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except (UnicodeDecodeError, ValueError, KeyError, IndexError, TypeError):
            return None
        if not isinstance(parsed, dict) or set(parsed) - ALLOWED_RESPONSE_FIELDS:
            return None
        action_id = parsed.get("action_id")
        reason = parsed.get("reason", "")
        if not isinstance(action_id, str) or action_id not in allowed:
            return None
        if not isinstance(reason, str):
            return None
        refs = []
        for name in ("snapshot_id", "screen_id", "state_signature"):
            value = parsed.get(name)
            if value is not None and not isinstance(value, str):
                return None
            refs.append(value)
        return ActionDecision(
            action_id, reason, f"bazaarlink:{model}", refs[0], refs[1], refs[2]
        )

    # {
    #   "責務": "判断を1回問い合わせる。無効・同意なし・キーなし・許可外・上限・期限超過・不正応答は降格コードで返す",
    #   "処理": ["有効フラグ・同意・キー・許可リストを順に確認（ネットワーク前）", "上限を数える", "X-Free-Fallback: falseを付けて1回だけPOST（再試行しない）", "429等の非2xxは降格", "期限を過ぎた応答は捨てる", "応答を検証して返す"],
    #   "引数": {"summary": "送る要約（画像・個人情報を含めない）", "allowed_action_ids": "選べる候補ID", "privacy": "要求のprivacy辞書（remote_transmission_allowed）", "model": "モデルID。省略で設定の値", "deadline": "時計の絶対秒での期限。省略で通信上限秒のみ"},
    #   "戻り値": {"result": "BazaarLinkResult"}
    # }
    def choose(
        self,
        summary: Mapping[str, object],
        allowed_action_ids: tuple[str, ...],
        privacy: Mapping[str, object] | None,
        model: str | None = None,
        deadline: float | None = None,
    ) -> BazaarLinkResult:
        config = self._config
        chosen = model if model is not None else config.model
        if config.enabled is not True:
            return BazaarLinkResult("disabled")
        if not isinstance(privacy, Mapping) or (
            privacy.get("remote_transmission_allowed") is not True
        ):
            self._record(chosen, "no_consent", 0)
            return BazaarLinkResult("no_consent")
        key = self._env.get(API_KEY_ENV_NAME, "")
        if not isinstance(key, str) or not key.strip():
            self._record(chosen, "no_key", 0)
            return BazaarLinkResult("no_key")
        if chosen not in config.model_allowlist or chosen not in FREE_MODEL_ALLOWLIST:
            self._record(chosen, "model_rejected", 0)
            return BazaarLinkResult("model_rejected")
        if not allowed_action_ids:
            return BazaarLinkResult("no_candidates")
        if not _base_url_is_safe(config.base_url):
            self._record(chosen, "transport_error", 0)
            return BazaarLinkResult("transport_error")
        now = self._clock()
        if deadline is not None and now >= deadline:
            self._record(chosen, "deadline_exceeded", 0)
            return BazaarLinkResult("deadline_exceeded")
        if not self._take_quota(now):
            self._record(chosen, "rate_limited", 0)
            return BazaarLinkResult("rate_limited")
        prompt = json.dumps(
            {
                "instruction": "allowed_action_idsから1つ選び、action_idとreasonをJSONだけで返す",
                "summary": summary,
                "allowed_action_ids": list(allowed_action_ids),
            },
            ensure_ascii=False,
        )
        body = json.dumps(
            {
                "model": chosen,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": 256,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key.strip()}",
            # 無料枠を超えた時に有料へ切り替わるのを、毎回止める
            "X-Free-Fallback": "false",
        }
        timeout = config.timeout_s
        if deadline is not None:
            timeout = max(0.001, min(timeout, deadline - now))
        url = config.base_url.rstrip("/") + "/chat/completions"
        try:
            status, response_body = self._http_post(url, headers, body, timeout)
        except Exception:
            # 例外文にキー等が入りうるので、内容は捨てて種類だけ返す
            self._record(chosen, "transport_error", len(body))
            return BazaarLinkResult("transport_error")
        if deadline is not None and self._clock() > deadline:
            self._record(chosen, "deadline_exceeded", len(body))
            return BazaarLinkResult("deadline_exceeded")
        if status == 429:
            self._record(chosen, "rate_limited", len(body))
            return BazaarLinkResult("rate_limited")
        if not 200 <= status < 300:
            self._record(chosen, "transport_error", len(body))
            return BazaarLinkResult("transport_error")
        decision = self._parse_decision(
            response_body, frozenset(allowed_action_ids), chosen
        )
        if decision is None:
            self._record(chosen, "invalid_response", len(body))
            return BazaarLinkResult("invalid_response")
        self._record(chosen, "ok", len(body))
        return BazaarLinkResult("ok", decision)
