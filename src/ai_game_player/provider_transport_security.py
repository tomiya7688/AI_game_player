"""Provider APIのtransport securityの契約と検査（Issue #238）。

設計書: doc/design/issue-238-transport-security.md
ネットワークへは接続しない。session tokenの発行・照合、認証失敗の応答、log/traceのredaction、
endpoint URLの検査だけを行い、迷う入力はすべて拒否する。HTTPサーバーとクライアントへの配線は#239。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
import hashlib
import hmac
import ipaddress
import logging
import math
import re
import secrets as secret_source
import threading
import time
import traceback
from typing import NoReturn
from urllib.parse import urlsplit

TRANSPORT_AUTH_SCHEMA = "kadoka.inference.transport-auth/1"
DEFAULT_TOKEN_LIFETIME_SECONDS = 3600
MAX_TOKEN_LIFETIME_SECONDS = 86400
TOKEN_BYTES = 32
MAX_URL_LENGTH = 2048
MAX_REDACT_DEPTH = 16
MASK = "***"

# 受け取るtokenはtoken_urlsafe(32)と同じ43文字以上の文字だけにする
_ADOPTED_TOKEN = re.compile(r"[A-Za-z0-9_-]{43,512}")
_BEARER_HEADER = re.compile(r"[Bb][Ee][Aa][Rr][Ee][Rr] ([A-Za-z0-9._~+/=-]{1,512})")
_AUTH_SCHEME = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/?#\s\"']*@")
# Authorization・Cookieは方式や引用符を解釈せず、行の残りと折り返し行を丸ごと伏せる
_HEADER_LINE = re.compile(
    r"(?i)\b((?:authorization|cookie)[\"']?[ \t]*[:=])[^\r\n]*(?:\r?\n[ \t]+[^\r\n]*)*"
)
_ASSIGNMENT = re.compile(
    r"(?i)((?:api[_-]?key|password|secret|credential|token)"
    r"[\"']?\s*[:=]\s*[\"']?)(?!bearer\b|basic\b)[^\s\"'&,;}]+"
)
_SENSITIVE_KEY_PARTS = (
    "authorization",
    "cookie",
    "apikey",
    "password",
    "secret",
    "credential",
)
_NETLOC = re.compile(
    r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)(:[0-9]+)?"
)
_NUMERIC_LABEL = re.compile(r"[0-9]+|0[xX][0-9A-Fa-f]*")


# {
#   "責務": "transportの認証方式を表す",
#   "フィールド": {"SESSION_BEARER": "起動ごとのsession token", "EXTERNAL_BEARER": "hostが用意する資格情報", "NONE": "認証なし"}
# }
class AuthMode(str, Enum):
    SESSION_BEARER = "session_bearer"
    EXTERNAL_BEARER = "external_bearer"
    NONE = "none"


# {
#   "責務": "Providerの配置の種類を表す（v1 manifestのdeployment.kindと同じ値）",
#   "フィールド": {"BUNDLED_LOCAL": "Kadokaが管理するloopbackのサービス", "LOCAL_EXTERNAL": "利用者が管理するlocal endpoint", "REMOTE_DIRECT": "remoteのendpoint"}
# }
class DeploymentKind(str, Enum):
    BUNDLED_LOCAL = "bundled_local"
    LOCAL_EXTERNAL = "local_external"
    REMOTE_DIRECT = "remote_direct"


_ALLOWED_MODES = {
    DeploymentKind.BUNDLED_LOCAL: frozenset({AuthMode.SESSION_BEARER}),
    DeploymentKind.LOCAL_EXTERNAL: frozenset(AuthMode),
    DeploymentKind.REMOTE_DIRECT: frozenset({AuthMode.EXTERNAL_BEARER}),
}


# {
#   "責務": "版つきの認証方式の宣言を持つ",
#   "フィールド": {"mode": "認証方式"}
# }
@dataclass(frozen=True)
class TransportAuthPolicy:
    mode: AuthMode

    # {
    #   "責務": "宣言の辞書を検査して復号する",
    #   "処理": ["キーがschemaとmodeだけかを調べる", "版とmodeを調べる", "配置に許すmodeかを調べる"],
    #   "引数": {"data": "宣言の辞書", "kind": "配置の種類"},
    #   "戻り値": {"TransportAuthPolicy": "検査済みの宣言。不正ならValueError"}
    # }
    @classmethod
    def from_dict(cls, data: object, kind: DeploymentKind) -> TransportAuthPolicy:
        if not isinstance(data, Mapping) or set(data) != {"schema", "mode"}:
            raise ValueError("認証の宣言はschemaとmodeだけの辞書にしてください")
        if data["schema"] != TRANSPORT_AUTH_SCHEMA:
            raise ValueError("認証の宣言の版が未対応です")
        value = data["mode"]
        if not isinstance(value, str):
            raise ValueError("modeは文字列にしてください")
        mode = AuthMode(value)
        if mode not in _ALLOWED_MODES[DeploymentKind(kind)]:
            raise ValueError("この配置では使えない認証方式です")
        return cls(mode)

    # {
    #   "責務": "宣言を辞書へ変換する",
    #   "処理": ["版とmodeを書く"],
    #   "引数": {},
    #   "戻り値": {"data": "JSONにできる辞書"}
    # }
    def to_dict(self) -> dict[str, str]:
        return {"schema": TRANSPORT_AUTH_SCHEMA, "mode": self.mode.value}


# {
#   "責務": "認証の失敗を表す。外部への応答は理由にかかわらず同じにする",
#   "フィールド": {"reason": "内部の理由コード（秘密を含めない）", "http_status": "常に401"}
# }
class TransportAuthError(Exception):
    http_status = 401

    # {
    #   "責務": "内部の理由コードを保持する",
    #   "処理": ["固定の公開文言で例外を初期化する"],
    #   "引数": {"reason": "内部の理由コード"},
    #   "戻り値": []
    # }
    def __init__(self, reason: str) -> None:
        super().__init__("authentication failed")
        self.reason = reason

    # {
    #   "責務": "v1応答のerrorに入れる本文を返す",
    #   "処理": ["固定のauth_failedを作る"],
    #   "引数": {},
    #   "戻り値": {"error": "code・message・retryableの辞書"}
    # }
    def error_body(self) -> dict[str, object]:
        return {
            "code": "auth_failed",
            "message": "authentication failed",
            "retryable": False,
        }


# {
#   "責務": "session tokenの値を、表示や複製で漏れない形で持つ",
#   "フィールド": {"_value": "token文字列"}
# }
class SessionToken:
    __slots__ = ("_value",)

    # {
    #   "責務": "token文字列を保持する",
    #   "処理": ["値を非公開の属性へ入れる"],
    #   "引数": {"value": "token文字列"},
    #   "戻り値": []
    # }
    def __init__(self, value: str) -> None:
        self._value = value

    # {
    #   "責務": "受け渡しとヘッダ作成のために値を取り出す",
    #   "処理": ["保持する値を返す"],
    #   "引数": {},
    #   "戻り値": {"value": "token文字列"}
    # }
    def reveal(self) -> str:
        return self._value

    # {
    #   "責務": "値を含まない表示を返す",
    #   "処理": ["固定文字列を返す（strと書式も同じ）"],
    #   "引数": {},
    #   "戻り値": {"text": "伏せた表示"}
    # }
    def __repr__(self) -> str:
        return "SessionToken(***)"

    # {
    #   "責務": "pickleと複製による値の持ち出しを防ぐ",
    #   "処理": ["常にTypeErrorにする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __reduce__(self) -> NoReturn:
        raise TypeError("SessionTokenは直列化と複製ができません")


# {
#   "責務": "session tokenの発行・寿命・rotation・照合を管理する",
#   "フィールド": {"_lifetime": "寿命の秒", "_clock": "monotonicの時計", "_lock": "状態の排他", "_token": "有効なtokenか無し", "_expires_at": "失効時刻"}
# }
class SessionTokenManager:
    # {
    #   "責務": "寿命と時計を検査して保持する",
    #   "処理": ["寿命が有限の1〜86400秒かを調べる", "tokenなしで始める"],
    #   "引数": {"lifetime_seconds": "寿命の秒", "clock": "monotonicの時計"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        lifetime_seconds: float = DEFAULT_TOKEN_LIFETIME_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if (
            isinstance(lifetime_seconds, bool)
            or not isinstance(lifetime_seconds, (int, float))
            or not math.isfinite(lifetime_seconds)
            or not 1 <= lifetime_seconds <= MAX_TOKEN_LIFETIME_SECONDS
        ):
            raise ValueError("tokenの寿命は1〜86400秒にしてください")
        self._lifetime = lifetime_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._token: SessionToken | None = None
        self._expires_at = 0.0

    # {
    #   "責務": "新しいtokenを発行する（rotationを兼ね、古いtokenはすぐ無効）",
    #   "処理": ["secretsで生成する", "失効時刻を設定して入れ替える"],
    #   "引数": {},
    #   "戻り値": {"SessionToken": "新しいtoken"}
    # }
    def issue(self) -> SessionToken:
        token = SessionToken(secret_source.token_urlsafe(TOKEN_BYTES))
        with self._lock:
            self._token = token
            self._expires_at = self._clock() + self._lifetime
        return token

    # {
    #   "責務": "親processから受け取ったtokenを有効にする（古いtokenはすぐ無効）",
    #   "処理": ["長さと文字を検査する", "失効時刻を設定して入れ替える"],
    #   "引数": {"value": "token文字列"},
    #   "戻り値": []
    # }
    def adopt(self, value: str) -> None:
        if not isinstance(value, str) or _ADOPTED_TOKEN.fullmatch(value) is None:
            raise ValueError("tokenの形が不正です")
        with self._lock:
            self._token = SessionToken(value)
            self._expires_at = self._clock() + self._lifetime

    # {
    #   "責務": "有効なtokenを取り消す",
    #   "処理": ["tokenを捨てる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def revoke(self) -> None:
        with self._lock:
            self._token = None
            self._expires_at = 0.0

    # {
    #   "責務": "要求ヘッダを認証する。通らない場合と判定できない場合は拒否する",
    #   "処理": ["Authorizationが1個のBearer形式かを調べる", "digestを定数時間で比べる", "寿命を調べる"],
    #   "引数": {"headers": "items()を持つ要求ヘッダ"},
    #   "戻り値": []
    # }
    def authenticate(self, headers: object) -> None:
        try:
            reason = self._rejection_reason(headers)
        except Exception:
            reason = "verification_failed"
        if reason is not None:
            raise TransportAuthError(reason)

    # {
    #   "責務": "拒否する理由を判定する",
    #   "処理": ["ヘッダを取り出す", "形式・token・寿命の順に調べる"],
    #   "引数": {"headers": "要求ヘッダ"},
    #   "戻り値": {"reason": "理由コード。認証できればNone"}
    # }
    def _rejection_reason(self, headers: object) -> str | None:
        items = getattr(headers, "items", None)
        if not callable(items):
            return "malformed_credentials"
        values = [
            value
            for name, value in items()
            if isinstance(name, str) and name.lower() == "authorization"
        ]
        if not values:
            return "missing_credentials"
        if len(values) != 1 or not isinstance(values[0], str):
            return "malformed_credentials"
        match = _BEARER_HEADER.fullmatch(values[0])
        if match is None:
            return "malformed_credentials"
        # 照合と寿命の判定はrotation・revokeと直列化する
        with self._lock:
            if self._token is None:
                return "no_session_token"
            given = hashlib.sha256(match.group(1).encode("ascii")).digest()
            expected = hashlib.sha256(self._token.reveal().encode("ascii")).digest()
            if not hmac.compare_digest(given, expected):
                return "token_mismatch"
            if not self._clock() < self._expires_at:
                return "token_expired"
        return None


# {
#   "責務": "自由文の秘密を伏せる",
#   "処理": ["既知の値を置き換える", "URLのuserinfo・認証ヘッダの行・認証scheme・代入の値を置き換える"],
#   "引数": {"text": "出力する文", "secrets": "既知の秘密の値"},
#   "戻り値": {"text": "伏せた後の文"}
# }
def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    # 長い値から置き換え、部分一致の取り残しを防ぐ
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, MASK)
    text = _URL_USERINFO.sub(rf"\1{MASK}@", text)
    text = _HEADER_LINE.sub(rf"\1{MASK}", text)
    text = _AUTH_SCHEME.sub(rf"\1 {MASK}", text)
    return _ASSIGNMENT.sub(rf"\1{MASK}", text)


# {
#   "責務": "辞書のキー名が秘密を指すかを判定する",
#   "処理": ["小文字化して区切りを除き、部分一致と末尾tokenを調べる"],
#   "引数": {"key": "キー"},
#   "戻り値": {"sensitive": "秘密ならTrue"}
# }
def _is_sensitive_key(key: object) -> bool:
    name = str(key).lower().replace("-", "").replace("_", "")
    return name.endswith("token") or any(part in name for part in _SENSITIVE_KEY_PARTS)


# {
#   "責務": "traceやlogへ出す構造化値の秘密を伏せた複製を作る（元の値は変えない）",
#   "処理": ["秘密キーの値と、秘密の名前と値の組の値を丸ごと伏せる", "dict・list・tupleをたどる", "それ以外の型は文字列化して伏せる", "循環と深すぎる値は固定文字列にする"],
#   "引数": {"value": "対象の値", "secrets": "既知の秘密の値", "_seen": "たどり中のcontainerのid"},
#   "戻り値": {"value": "伏せた後の値"}
# }
def redact_value(
    value: object, secrets: Iterable[str] = (), _seen: frozenset[int] = frozenset()
) -> object:
    known = tuple(secrets)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value, known)
    if not isinstance(value, (Mapping, list, tuple, set, frozenset)):
        return redact_text(repr(value), known)
    if id(value) in _seen or len(_seen) >= MAX_REDACT_DEPTH:
        return "<omitted>"
    seen = _seen | {id(value)}
    if isinstance(value, Mapping):
        return {
            redact_text(str(key), known): (
                MASK
                if _is_sensitive_key(key) and not isinstance(child, (bool, type(None)))
                else redact_value(child, known, seen)
            )
            for key, child in value.items()
        }
    # ("Authorization", 値)のような名前と値の組は、値を丸ごと伏せる
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[0], (str, bytes))
        and _is_sensitive_key(value[0])
        and not isinstance(value[1], (bool, type(None)))
    ):
        return [redact_value(value[0], known, seen), MASK]
    return [redact_value(child, known, seen) for child in value]


# {
#   "責務": "log recordの本文・引数・例外から秘密を伏せる（handlerへ付ける）",
#   "フィールド": {"_secrets": "既知の秘密の値を返す関数"}
# }
class RedactingLogFilter(logging.Filter):
    # {
    #   "責務": "既知の秘密の取得元を保持する",
    #   "処理": ["関数を保持する"],
    #   "引数": {"secrets": "呼ぶたびに現在の秘密の値を返す関数"},
    #   "戻り値": []
    # }
    def __init__(self, secrets: Callable[[], Iterable[str]] = tuple) -> None:
        super().__init__()
        self._secrets = secrets

    # {
    #   "責務": "recordを伏せた内容へ書き換える",
    #   "処理": ["引数の構造化値を伏せてから整形する", "例外とstackの文を伏せる", "失敗したら本文を固定文字列にする"],
    #   "引数": {"record": "log record"},
    #   "戻り値": {"keep": "常にTrue（伏せた内容を出力する）"}
    # }
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            known = tuple(self._secrets())
            if isinstance(record.args, Mapping):
                record.args = redact_value(record.args, known)
            elif record.args:
                record.args = tuple(redact_value(arg, known) for arg in record.args)
            record.msg = redact_text(record.getMessage(), known)
            record.args = None
            if record.exc_info:
                record.exc_text = "".join(
                    traceback.format_exception(*record.exc_info)
                ).rstrip()
                record.exc_info = None
            if record.exc_text:
                record.exc_text = redact_text(record.exc_text, known)
            if record.stack_info:
                record.stack_info = redact_text(record.stack_info, known)
        except Exception:
            record.msg = "<redaction failed>"
            record.args = None
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
        return True


# {
#   "責務": "endpoint URLの拒否を表す。URL本体は含めない",
#   "フィールド": {"reason": "理由コード"}
# }
class EndpointRejected(ValueError):
    # {
    #   "責務": "理由コードを保持する",
    #   "処理": ["理由コードだけで例外を初期化する"],
    #   "引数": {"reason": "理由コード"},
    #   "戻り値": []
    # }
    def __init__(self, reason: str) -> None:
        super().__init__(f"endpoint rejected: {reason}")
        self.reason = reason


# {
#   "責務": "endpoint URLが配置の種類に許されるかを検査する",
#   "処理": ["HTTP clientと解釈がずれる文字を解析前に拒否する", "scheme・authority・portを調べる", "hostを分類して配置ごとの規則を当てる"],
#   "引数": {"url": "base URL", "kind": "配置の種類"},
#   "戻り値": []
# }
def check_endpoint_url(url: object, kind: DeploymentKind) -> None:
    kind = DeploymentKind(kind)
    if not isinstance(url, str) or not 0 < len(url) <= MAX_URL_LENGTH:
        raise EndpointRejected("invalid_url")
    # urlsplitはtabや改行を黙って取り除くため、解析の前に拒否する
    if any(not "!" <= char <= "~" or char == "\\" for char in url):
        raise EndpointRejected("forbidden_character")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise EndpointRejected("invalid_url") from None
    if parts.scheme not in ("http", "https"):
        raise EndpointRejected("unsupported_scheme")
    # 空のuserinfo（"@host"）はusernameでは判定できない
    if "@" in parts.netloc:
        raise EndpointRejected("userinfo_not_allowed")
    matched = _NETLOC.fullmatch(parts.netloc)
    if matched is None or port == 0:
        raise EndpointRejected("invalid_authority")
    host = matched.group(1).lower()
    loopback, literal = _classify_host(host)
    https = parts.scheme == "https"
    localhost = host == "localhost" or host.endswith(".localhost")
    if not https and not (loopback and literal):
        raise EndpointRejected("https_required")
    if kind is DeploymentKind.BUNDLED_LOCAL:
        if https or host.strip("[]") not in ("127.0.0.1", "::1"):
            raise EndpointRejected("bundled_local_must_be_http_loopback")
    elif kind is DeploymentKind.LOCAL_EXTERNAL:
        if not (loopback or host == "localhost"):
            raise EndpointRejected("local_endpoint_must_be_loopback")
    elif not https or loopback or localhost:
        raise EndpointRejected("remote_endpoint_must_be_remote_https")


# {
#   "責務": "hostがloopbackのIPリテラルかを分類し、特殊なaddressと曖昧な表記を拒否する",
#   "処理": ["[]付きはIPv6だけを許す", "未指定・multicast・IPv4-mappedを拒否する", "IPでない数値表記を拒否する"],
#   "引数": {"host": "小文字にしたhost（IPv6は[]付き）"},
#   "戻り値": {"loopback": "loopbackならTrue", "literal": "IPリテラルならTrue"}
# }
def _classify_host(host: str) -> tuple[bool, bool]:
    bracketed = host.startswith("[")
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        # 127.1や0x7f000001は接続先がaddressになり得るため拒否する
        if bracketed or _NUMERIC_LABEL.fullmatch(host.rsplit(".", 1)[-1]):
            raise EndpointRejected("invalid_host") from None
        return False, False
    if bracketed != (address.version == 6):
        raise EndpointRejected("invalid_host")
    # IPv4-mappedのis_loopbackはPythonの版で変わるため、常に拒否する
    if (
        address.is_unspecified
        or address.is_multicast
        or getattr(address, "ipv4_mapped", None) is not None
    ):
        raise EndpointRejected("forbidden_address")
    return address.is_loopback, True
