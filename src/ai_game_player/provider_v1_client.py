"""Provider API v1のHTTP Client（Issue #239）。

設計: doc/design/issue-239-provider-client.md
proxyとredirectを使わず、合計の期限を持ち、迷う応答は拒否する。tokenはヘッダだけに入れる。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import contextlib
import http.client
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from ai_game_player.provider_transport_security import (
    DeploymentKind,
    EndpointRejected,
    SessionToken,
    check_endpoint_url,
)
from ai_game_player.provider_v1_contract import (
    CANCEL_PATH,
    CAPABILITIES_PATH,
    ERROR_CODES,
    HEALTH_PATH,
    INFERENCE_PATH,
    MAX_MESSAGE_BYTES,
    MODELS_PATH,
    ContractViolation,
    encode_json,
    parse_json,
    validate_message,
)

DEFAULT_TIMEOUT_SECONDS = 10.0
DEADLINE_MARGIN_SECONDS = 1.0

_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{1,512}")


# {
#   "責務": "1回の呼出しの結果を持つ",
#   "フィールド": {"outcome": "結果の種類（設計書の表）", "data": "schemaを通った本文かNone", "error_code": "v1のerror codeか拒否の理由", "elapsed_ms": "経過時間"}
# }
@dataclass(frozen=True)
class ProviderResult:
    outcome: str
    data: dict | None = None
    error_code: str | None = None
    elapsed_ms: float = 0.0


# {
#   "責務": "v1の全endpointを呼ぶ",
#   "フィールド": {"_url": "検査済みbase URLの分解", "_kind": "配置の種類", "_token_provider": "tokenを返す関数", "_timeout": "推論以外の期限秒", "_authorizer": "remote送信の可否を返す関数"}
# }
class ProviderClient:
    # {
    #   "責務": "接続先と認証の取得元を検査して保持する",
    #   "処理": ["endpoint URLを検査する", "path・query・fragmentを拒否する"],
    #   "引数": {"base_url": "base URL", "kind": "配置の種類", "token_provider": "tokenを返す関数", "timeout_s": "推論以外の期限秒", "remote_authorizer": "remote_directの推論要求を許すかを返す関数"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        base_url: str,
        kind: DeploymentKind,
        token_provider: Callable[[], SessionToken | str],
        *,
        timeout_s: float = DEFAULT_TIMEOUT_SECONDS,
        remote_authorizer: Callable[[dict], bool] | None = None,
    ) -> None:
        check_endpoint_url(base_url, kind)
        parts = urlsplit(base_url)
        if parts.path not in ("", "/") or "?" in base_url or "#" in base_url:
            raise EndpointRejected("base_url_must_be_origin")
        self._url = parts
        self._kind = DeploymentKind(kind)
        self._token_provider = token_provider
        self._timeout = timeout_s
        self._authorizer = remote_authorizer

    # {
    #   "責務": "healthを取得する",
    #   "処理": ["GETして検査する"],
    #   "引数": {},
    #   "戻り値": {"ProviderResult": "結果"}
    # }
    def health(self) -> ProviderResult:
        return self._call("GET", HEALTH_PATH, None, "health_response", self._timeout)

    # {
    #   "責務": "capabilitiesを取得する",
    #   "処理": ["GETして検査する"],
    #   "引数": {},
    #   "戻り値": {"ProviderResult": "結果"}
    # }
    def capabilities(self) -> ProviderResult:
        return self._call(
            "GET", CAPABILITIES_PATH, None, "capabilities_response", self._timeout
        )

    # {
    #   "責務": "model一覧を取得する",
    #   "処理": ["GETして検査する"],
    #   "引数": {},
    #   "戻り値": {"ProviderResult": "結果"}
    # }
    def models(self) -> ProviderResult:
        return self._call("GET", MODELS_PATH, None, "models_response", self._timeout)

    # {
    #   "責務": "推論を1回実行し、応答を要求と照合する",
    #   "処理": ["要求を検査する", "remote送信の可否を調べる", "送る", "ID・操作・model・候補を照合する"],
    #   "引数": {"request": "v1の推論要求"},
    #   "戻り値": {"ProviderResult": "結果"}
    # }
    def infer(self, request: dict) -> ProviderResult:
        try:
            body = encode_json(request)
            sent = parse_json(body)
            validate_message("inference_request", sent)
            if len(body) > MAX_MESSAGE_BYTES:
                raise ContractViolation("要求が大きすぎます")
        except ContractViolation:
            return ProviderResult("rejected", error_code="invalid_request")
        if self._kind is DeploymentKind.REMOTE_DIRECT and not self._may_send(sent):
            return ProviderResult("rejected", error_code="remote_not_authorized")
        deadline = sent["constraints"]["deadline_ms"] / 1000
        result = self._call(
            "POST",
            INFERENCE_PATH,
            body,
            "inference_response",
            deadline + DEADLINE_MARGIN_SECONDS,
        )
        data = result.data
        if data is None:
            return result
        if not self._bound(sent, data):
            return replace(
                result,
                outcome="invalid_response",
                data=None,
                error_code="schema_violation",
            )
        status = data["status"]
        if status == "success":
            return result
        return replace(result, outcome=status, error_code=data["error"]["code"])

    # {
    #   "責務": "実行中の推論の取消しを依頼する",
    #   "処理": ["要求を検査して送る", "対象IDを照合する"],
    #   "引数": {"request_id": "対象の要求ID", "trace_id": "対象のtrace ID"},
    #   "戻り値": {"ProviderResult": "結果"}
    # }
    def cancel(self, request_id: str, trace_id: str) -> ProviderResult:
        message = {
            "schema": "kadoka.inference.cancel-request/1",
            "target_request_id": request_id,
            "trace_id": trace_id,
        }
        try:
            validate_message("cancel_request", message)
            body = encode_json(message)
        except ContractViolation:
            return ProviderResult("rejected", error_code="invalid_request")
        result = self._call("POST", CANCEL_PATH, body, "cancel_response", self._timeout)
        if result.data and result.data["target_request_id"] != request_id:
            return ProviderResult("invalid_response", error_code="schema_violation")
        return result

    # {
    #   "責務": "remoteへ送ってよいかをfail-closedで判定する",
    #   "処理": ["要求の許可flagと区分を調べる", "呼び出し側の判定を調べる"],
    #   "引数": {"request": "検査済みの要求"},
    #   "戻り値": {"allowed": "送ってよければTrue"}
    # }
    def _may_send(self, request: dict) -> bool:
        privacy = request["privacy"]
        if self._authorizer is None or not privacy["data_classes"]:
            return False
        if privacy["remote_transmission_allowed"] is not True:
            return False
        try:
            return self._authorizer(request) is True
        except Exception:
            return False

    # {
    #   "責務": "推論応答が送った要求のものかを照合する",
    #   "処理": ["IDと操作を比べる", "成功ならmodelと候補を比べる"],
    #   "引数": {"request": "送った要求", "response": "検査済みの応答"},
    #   "戻り値": {"bound": "一致すればTrue"}
    # }
    @staticmethod
    def _bound(request: dict, response: dict) -> bool:
        if (response["request_id"], response["operation"]) != (
            request["request_id"],
            request["operation"],
        ):
            return False
        if response["status"] != "success":
            return True
        if response["provider"]["model_id"] != request["model"]["id"]:
            return False
        return request["operation"] != "decision" or (
            response["result"]["selected_action_id"]
            in request["input"]["allowed_action_ids"]
        )

    # {
    #   "責務": "1回のHTTP往復を合計の期限つきで行う",
    #   "処理": ["tokenを検査する", "接続する", "期限でsocketを閉じるtimerを掛ける", "上限まで読む", "状態と本文を解釈する"],
    #   "引数": {"method": "HTTP method", "path": "path", "body": "本文かNone", "kind": "応答のschema名", "timeout": "合計の期限秒"},
    #   "戻り値": {"ProviderResult": "結果。例外は外へ出さない"}
    # }
    def _call(
        self, method: str, path: str, body: bytes | None, kind: str, timeout: float
    ) -> ProviderResult:
        try:
            token = self._token_provider()
            if isinstance(token, SessionToken):
                token = token.reveal()
            if not isinstance(token, str) or not _TOKEN.fullmatch(token):
                raise ValueError
        except Exception:
            return ProviderResult("rejected", error_code="no_token")
        headers = {"Authorization": f"Bearer {token}", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        started = time.monotonic()
        expired = threading.Event()
        timer = None
        connection = None
        failure = None
        status, raw = 0, b""
        try:
            connection = self._connect(timeout)
            connection.connect()
            sock = connection.sock

            # {
            #   "責務": "期限切れで通信を打ち切る",
            #   "処理": ["印を付けてsocketを閉じる"],
            #   "引数": {},
            #   "戻り値": []
            # }
            def abort() -> None:
                expired.set()
                with contextlib.suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

            timer = threading.Timer(
                max(0.0, timeout - (time.monotonic() - started)), abort
            )
            timer.start()
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            status = response.status
            raw = response.read(MAX_MESSAGE_BYTES + 1)
        except TimeoutError:
            failure = "client_timeout"
        except socket.timeout:
            failure = "client_timeout"
        except (OSError, http.client.HTTPException, ValueError):
            failure = "transport_error"
        finally:
            if timer is not None:
                timer.cancel()
            if connection is not None:
                connection.close()
        elapsed = (time.monotonic() - started) * 1000
        if expired.is_set():
            failure = "client_timeout"
        if failure is not None:
            return ProviderResult(failure, elapsed_ms=elapsed)
        return self._interpret(status, raw, kind, elapsed)

    # {
    #   "責務": "接続objectを作る。送信箇所はここだけ",
    #   "処理": ["httpsは証明書を検証する", "環境のproxyを使わない"],
    #   "引数": {"timeout": "socket操作の期限秒"},
    #   "戻り値": {"connection": "HTTPConnection"}
    # }
    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        host, port = self._url.hostname, self._url.port
        if self._url.scheme == "https":
            return http.client.HTTPSConnection(
                host, port, timeout=timeout, context=ssl.create_default_context()
            )
        return http.client.HTTPConnection(host, port, timeout=timeout)

    # {
    #   "責務": "状態と本文をfail-closedで解釈する",
    #   "処理": ["redirectと大きすぎる本文を拒否する", "200はschemaで検査する", "他はerror本文を検査する"],
    #   "引数": {"status": "HTTP状態", "raw": "本文", "kind": "schema名", "elapsed": "経過ms"},
    #   "戻り値": {"ProviderResult": "結果"}
    # }
    @staticmethod
    def _interpret(
        status: int, raw: bytes, kind: str, elapsed: float
    ) -> ProviderResult:
        if 300 <= status < 400:
            return ProviderResult(
                "transport_error", error_code="redirect_refused", elapsed_ms=elapsed
            )
        invalid = ProviderResult(
            "invalid_response", error_code="schema_violation", elapsed_ms=elapsed
        )
        if len(raw) > MAX_MESSAGE_BYTES:
            return invalid
        try:
            data = parse_json(raw)
            if status == 200:
                validate_message(kind, data)
                return ProviderResult("success", data, elapsed_ms=elapsed)
        except ContractViolation:
            return invalid
        error = data.get("error") if isinstance(data, dict) else None
        code = error.get("code") if isinstance(error, dict) else None
        if not isinstance(code, str) or code not in ERROR_CODES:
            return invalid
        return ProviderResult("error", error_code=code, elapsed_ms=elapsed)
