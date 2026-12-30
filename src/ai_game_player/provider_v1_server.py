"""Provider API v1の参照Server（Issue #239）。

設計: doc/design/issue-239-provider-client.md
loopbackだけにbindし、認証・大きさ・schemaの順に検査する。request line・header・例外の本文はlogへ出さない。
起動: python -m ai_game_player.provider_v1_server（tokenはstdinの1行目で渡す）
"""

from __future__ import annotations

import argparse
from collections import deque
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import socket
import sys
import threading
import time

from ai_game_player.provider_transport_security import (
    SessionTokenManager,
    TransportAuthError,
)
from ai_game_player.provider_v1_contract import (
    CANCEL_PATH,
    CAPABILITIES_PATH,
    HEALTH_PATH,
    INFERENCE_PATH,
    MAX_MESSAGE_BYTES,
    MODELS_PATH,
    ContractViolation,
    encode_json,
    parse_json,
    validate_message,
)

LOOPBACK_BIND_HOSTS = ("127.0.0.1", "::1")
DEFAULT_READ_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_CONNECTIONS = 16
MAX_FINISHED_IDS = 1024
DRAIN_TIMEOUT_SECONDS = 0.5

_GET_ROUTES = {
    HEALTH_PATH: ("health", "health_response"),
    CAPABILITIES_PATH: ("capabilities", "capabilities_response"),
    MODELS_PATH: ("models", "models_response"),
}
LOGGER = logging.getLogger("ai_game_player.provider_v1_server")


# {
#   "責務": "providerが返すv1のerrorを表す",
#   "フィールド": {"code": "v1のerror code", "retryable": "再試行できるか"}
# }
class ProviderFailure(Exception):
    # {
    #   "責務": "codeと文言を保持する",
    #   "処理": ["例外を初期化する"],
    #   "引数": {"code": "error code", "message": "公開してよい文言", "retryable": "再試行可否"},
    #   "戻り値": []
    # }
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


# {
#   "責務": "契約試験用の決定論的なprovider。先頭の候補を返すだけでLLMではない",
#   "フィールド": {"provider_id": "provider名", "provider_version": "版", "model_id": "宣言するmodel名"}
# }
class ReferenceDecisionProvider:
    provider_id = "kadoka.reference"
    provider_version = "0.1.0"
    model_id = "standard-small"

    # {
    #   "責務": "healthの本文を返す",
    #   "処理": ["固定の本文を作る"],
    #   "引数": {},
    #   "戻り値": {"health": "v1の本文"}
    # }
    def health(self) -> dict:
        return {
            "schema": "kadoka.inference.health/1",
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "status": "healthy",
            "protocol_versions": [1],
        }

    # {
    #   "責務": "capabilitiesの本文を返す",
    #   "処理": ["decisionだけを宣言する"],
    #   "引数": {},
    #   "戻り値": {"capabilities": "v1の本文"}
    # }
    def capabilities(self) -> dict:
        return {
            "schema": "kadoka.inference.capabilities/1",
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "protocol_version": 1,
            "operations": ["decision"],
            "input_modalities": ["text", "json"],
            "response_formats": ["candidate_selection"],
            "streaming": False,
            "cancellation": True,
        }

    # {
    #   "責務": "model一覧の本文を返す",
    #   "処理": ["1件のmodelを宣言する"],
    #   "引数": {},
    #   "戻り値": {"models": "v1の本文"}
    # }
    def models(self) -> dict:
        model = {
            "id": self.model_id,
            "display_name": "reference (not a model)",
            "operations": ["decision"],
            "input_modalities": ["text", "json"],
            "loaded": True,
            "is_default": True,
        }
        return {
            "schema": "kadoka.inference.models/1",
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "models": [model],
        }

    # {
    #   "責務": "先頭の許可された候補を選ぶ",
    #   "処理": ["allowed_action_idsの先頭を返す"],
    #   "引数": {"request": "検査済みの要求", "cancel": "cancelの合図"},
    #   "戻り値": {"result": "decisionの結果"}
    # }
    def infer(self, request: dict, cancel: threading.Event) -> dict:
        return {"selected_action_id": request["input"]["allowed_action_ids"][0]}


# {
#   "責務": "実行中の推論1件の状態を持つ",
#   "フィールド": {"trace_id": "trace ID", "cancel": "providerへの合図", "wake": "応答を待つ側の合図", "cancelled": "cancelされたか", "responded": "応答を決めたか", "done": "providerが戻ったか", "result": "結果", "failure": "失敗"}
# }
class _Job:
    # {
    #   "責務": "状態を初期化する",
    #   "処理": ["合図と結果の欄を作る"],
    #   "引数": {"trace_id": "trace ID"},
    #   "戻り値": []
    # }
    def __init__(self, trace_id: str) -> None:
        self.trace_id = trace_id
        self.cancel = threading.Event()
        self.wake = threading.Event()
        self.cancelled = False
        self.responded = False
        self.done = False
        self.result: object = None
        self.failure: ProviderFailure | None = None


# {
#   "責務": "v1の参照serverの状態と起動・停止を管理する",
#   "フィールド": {"provider": "provider", "tokens": "token管理", "max_request_bytes": "本文の上限", "read_timeout": "要求を読み切る期限秒", "_jobs": "実行中の推論", "_finished": "終わった要求IDとtrace ID", "_lock": "状態の排他", "_httpd": "HTTP server"}
# }
class ReferenceProviderServer:
    # {
    #   "責務": "loopbackのsocketを確保する",
    #   "処理": ["bind先がloopbackのIPリテラルかを調べる", "HTTP serverを作る"],
    #   "引数": {"provider": "provider", "tokens": "token管理", "host": "bind先", "port": "port（0は一時port）", "max_request_bytes": "本文の上限", "max_concurrency": "同時推論数", "read_timeout_s": "要求を読み切る期限秒", "max_connections": "同時接続数"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        provider: ReferenceDecisionProvider,
        tokens: SessionTokenManager,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        max_request_bytes: int = MAX_MESSAGE_BYTES,
        max_concurrency: int = 1,
        read_timeout_s: float = DEFAULT_READ_TIMEOUT_SECONDS,
        max_connections: int = DEFAULT_MAX_CONNECTIONS,
    ) -> None:
        if host not in LOOPBACK_BIND_HOSTS:
            raise ValueError("bind先は127.0.0.1か::1にしてください")
        self.provider = provider
        self.tokens = tokens
        self.max_request_bytes = max_request_bytes
        self.read_timeout = read_timeout_s
        self._max_concurrency = max_concurrency
        self._jobs: dict[str, _Job] = {}
        self._finished: deque[tuple[str, str]] = deque(maxlen=MAX_FINISHED_IDS)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._httpd = _HttpServer(host, port, self, max_connections)

    # {
    #   "責務": "bindしたaddressを返す",
    #   "処理": ["socketの名前を読む"],
    #   "引数": {},
    #   "戻り値": {"address": "hostとportの組"}
    # }
    @property
    def address(self) -> tuple[str, int]:
        return self._httpd.server_address[0], self._httpd.server_address[1]

    # {
    #   "責務": "clientへ渡すbase URLを返す",
    #   "処理": ["IPv6は[]で囲む"],
    #   "引数": {},
    #   "戻り値": {"url": "base URL"}
    # }
    @property
    def base_url(self) -> str:
        host, port = self.address
        return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"

    # {
    #   "責務": "別threadで受け付けを始める",
    #   "処理": ["serve_foreverのthreadを起動する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, args=(0.05,), daemon=True
        )
        self._thread.start()

    # {
    #   "責務": "受け付けを止めて資源を閉じる",
    #   "処理": ["実行中の推論へcancelを出す", "HTTP serverを止める"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def close(self) -> None:
        with self._lock:
            for job in self._jobs.values():
                job.cancelled = True
                job.cancel.set()
                job.wake.set()
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join(self.read_timeout)
            self._thread = None
        self._httpd.server_close()

    # {
    #   "責務": "取消し要求を処理する",
    #   "処理": ["対応の有無を調べる", "IDとtraceが一致する実行中の推論へ合図を出す"],
    #   "引数": {"message": "検査済みのcancel要求"},
    #   "戻り値": {"response": "v1の本文"}
    # }
    def cancel(self, message: dict) -> dict:
        request_id = message["target_request_id"]
        key = (request_id, message["trace_id"])
        supported = self.provider.capabilities().get("cancellation") is True
        with self._lock:
            job = self._jobs.get(request_id)
            if not supported:
                status = "unsupported"
            elif job is not None and job.trace_id == key[1]:
                if job.responded or job.done:
                    status = "already_finished"
                else:
                    status = "accepted"
                    job.cancelled = True
                    job.cancel.set()
                    job.wake.set()
            else:
                status = "already_finished" if key in self._finished else "not_found"
        return {
            "schema": "kadoka.inference.cancel-response/1",
            "target_request_id": request_id,
            "status": status,
        }

    # {
    #   "責務": "検査済みの推論要求を期限つきで実行し、応答を作る",
    #   "処理": ["枠を確保する", "別threadでproviderを呼ぶ", "完了・cancel・期限を待つ", "結果を検査する"],
    #   "引数": {"request": "検査済みの要求", "received": "受信時のmonotonic秒"},
    #   "戻り値": {"response": "v1の推論応答"}
    # }
    def infer(self, request: dict, received: float) -> dict:
        try:
            job = self._admit(request)
        except ProviderFailure as failure:
            return self._error(request, received, "error", failure)
        except Exception:
            return self._error(
                request,
                received,
                "error",
                ProviderFailure("provider_error", "provider failed"),
            )
        deadline = received + request["constraints"]["deadline_ms"] / 1000
        job.wake.wait(max(0.0, deadline - time.monotonic()))
        with self._lock:
            job.responded = True
            cancelled, done = job.cancelled, job.done
        if cancelled:
            failure = ProviderFailure("cancelled", "request cancelled")
            return self._error(request, received, "cancelled", failure)
        if not done:
            job.cancel.set()
            failure = ProviderFailure("deadline_exceeded", "deadline exceeded", True)
            return self._error(request, received, "timeout", failure)
        if job.failure is not None:
            return self._error(request, received, "error", job.failure)
        return self._success(request, received, job.result)

    # {
    #   "責務": "受け付けられるかを調べてproviderのthreadを起動する",
    #   "処理": ["操作とmodelを調べる", "重複IDと同時数を調べる", "threadを起動する"],
    #   "引数": {"request": "検査済みの要求"},
    #   "戻り値": {"job": "実行中の状態。拒否はProviderFailure"}
    # }
    def _admit(self, request: dict) -> _Job:
        if request["operation"] not in self.provider.capabilities()["operations"]:
            raise ProviderFailure("unsupported_operation", "unsupported operation")
        models = self.provider.models()["models"]
        if request["model"]["id"] not in [model["id"] for model in models]:
            raise ProviderFailure("model_unavailable", "model unavailable")
        request_id = request["request_id"]
        job = _Job(request["context"]["trace_id"])
        with self._lock:
            if request_id in self._jobs:
                raise ProviderFailure("invalid_request", "duplicate request_id")
            if len(self._jobs) >= self._max_concurrency:
                raise ProviderFailure("rate_limited", "too many requests", True)
            self._jobs[request_id] = job
        threading.Thread(target=self._run, args=(request, job), daemon=True).start()
        return job

    # {
    #   "責務": "providerを呼び、戻ったら枠を空ける",
    #   "処理": ["結果か失敗を記録する", "終了IDへ移して待つ側を起こす"],
    #   "引数": {"request": "要求", "job": "実行中の状態"},
    #   "戻り値": []
    # }
    def _run(self, request: dict, job: _Job) -> None:
        try:
            job.result = self.provider.infer(request, job.cancel)
        except ProviderFailure as failure:
            job.failure = failure
        except Exception:
            job.failure = ProviderFailure("provider_error", "provider failed")
        finally:
            with self._lock:
                job.done = True
                self._jobs.pop(request["request_id"], None)
                self._finished.append((request["request_id"], job.trace_id))
            job.wake.set()

    # {
    #   "責務": "成功の応答を作り、送る前に検査する",
    #   "処理": ["応答を組み立てる", "schemaと候補を検査する", "不正ならschema_violationにする"],
    #   "引数": {"request": "要求", "received": "受信時刻", "result": "providerの結果"},
    #   "戻り値": {"response": "v1の推論応答"}
    # }
    def _success(self, request: dict, received: float, result: object) -> dict:
        response = self._envelope(request, received, "success")
        response["provider"] = {
            "provider_id": self.provider.provider_id,
            "provider_version": self.provider.provider_version,
            "protocol_version": 1,
            "model_id": request["model"]["id"],
        }
        response["result"] = result
        try:
            checked = parse_json(encode_json(response))
            validate_message("inference_response", checked)
            if request["operation"] == "decision" and (
                checked["result"]["selected_action_id"]
                not in request["input"]["allowed_action_ids"]
            ):
                raise ContractViolation("候補外です")
        except ContractViolation:
            failure = ProviderFailure("schema_violation", "invalid provider result")
            return self._error(request, received, "error", failure)
        return checked

    # {
    #   "責務": "失敗の応答を作る",
    #   "処理": ["errorを付ける"],
    #   "引数": {"request": "要求", "received": "受信時刻", "status": "応答のstatus", "failure": "失敗"},
    #   "戻り値": {"response": "v1の推論応答"}
    # }
    def _error(
        self, request: dict, received: float, status: str, failure: ProviderFailure
    ) -> dict:
        response = self._envelope(request, received, status)
        response["error"] = {
            "code": failure.code,
            "message": str(failure)[:4096] or failure.code,
            "retryable": failure.retryable,
        }
        try:
            validate_message("inference_response", response)
        except ContractViolation:
            response["error"] = {
                "code": "provider_error",
                "message": "provider failed",
                "retryable": False,
            }
        return response

    # {
    #   "責務": "応答の共通部分を作る",
    #   "処理": ["ID・操作・経過時間を入れる"],
    #   "引数": {"request": "要求", "received": "受信時刻", "status": "応答のstatus"},
    #   "戻り値": {"response": "共通部分"}
    # }
    @staticmethod
    def _envelope(request: dict, received: float, status: str) -> dict:
        return {
            "schema": "kadoka.inference.response/1",
            "request_id": request["request_id"],
            "status": status,
            "operation": request["operation"],
            "timing": {"total_ms": (time.monotonic() - received) * 1000},
        }


# {
#   "責務": "接続数を制限し、例外の本文を出さないHTTP server",
#   "フィールド": {"owner": "参照server", "_slots": "接続の枠", "daemon_threads": "接続threadを終了時に待たない", "allow_reuse_address": "使用中portの再利用をしない"}
# }
class _HttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    # {
    #   "責務": "address familyを選んでbindする",
    #   "処理": ["IPv6を判定する", "基底を初期化する"],
    #   "引数": {"host": "loopbackのIP", "port": "port", "owner": "参照server", "max_connections": "同時接続数"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        host: str,
        port: int,
        owner: ReferenceProviderServer,
        max_connections: int,
    ) -> None:
        if ":" in host:
            self.address_family = socket.AF_INET6
        self.owner = owner
        self._slots = threading.BoundedSemaphore(max_connections)
        super().__init__((host, port), _Handler)

    # {
    #   "責務": "名前解決をせずにbindする",
    #   "処理": ["TCPのbindだけを行う"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def server_bind(self) -> None:
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]

    # {
    #   "責務": "枠がある接続だけを処理する",
    #   "処理": ["枠が無ければ閉じる"],
    #   "引数": {"request": "socket", "client_address": "相手"},
    #   "戻り値": []
    # }
    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    # {
    #   "責務": "処理の後に枠を返す",
    #   "処理": ["基底の処理を呼んで枠を解放する"],
    #   "引数": {"request": "socket", "client_address": "相手"},
    #   "戻り値": []
    # }
    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    # {
    #   "責務": "処理中の例外を型名だけで記録する",
    #   "処理": ["本文とtracebackを出さない"],
    #   "引数": {"request": "socket", "client_address": "相手"},
    #   "戻り値": []
    # }
    def handle_error(self, request, client_address) -> None:
        kind = sys.exc_info()[0]
        LOGGER.warning("request failed: %s", kind.__name__ if kind else "unknown")


# {
#   "責務": "1接続の要求を認証して検査し、応答する",
#   "フィールド": {"_timer": "要求を読み切る期限のtimer", "_body_read": "本文を読み切ったか", "server_version": "Serverヘッダの名前", "sys_version": "Pythonの版を出さない"}
# }
class _Handler(BaseHTTPRequestHandler):
    server_version = "KadokaReference"
    sys_version = ""

    # {
    #   "責務": "socketの期限と全体の読取期限を設定する",
    #   "処理": ["操作ごとの期限を設定する", "期限で受信を閉じるtimerを掛ける"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setup(self) -> None:
        self.timeout = self.server.owner.read_timeout
        super().setup()
        self._body_read = False
        self._timer = threading.Timer(self.timeout, self._abort)
        self._timer.daemon = True
        self._timer.start()

    # {
    #   "責務": "timerを止めて接続を片付ける",
    #   "処理": ["timerを止める", "基底を呼ぶ"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def finish(self) -> None:
        self._timer.cancel()
        super().finish()

    # {
    #   "責務": "読取期限切れの接続を閉じる",
    #   "処理": ["socketをshutdownする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _abort(self) -> None:
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)

    # {
    #   "責務": "request lineやheaderをlogへ出さない",
    #   "処理": ["何もしない"],
    #   "引数": {"format": "書式", "args": "値"},
    #   "戻り値": []
    # }
    def log_message(self, format, *args) -> None:  # noqa: A002
        pass

    # {
    #   "責務": "解析前の失敗もJSONで返す（相手の入力を反射しない）",
    #   "処理": ["固定のinvalid_requestを返す"],
    #   "引数": {"code": "HTTP状態", "message": "使わない", "explain": "使わない"},
    #   "戻り値": []
    # }
    def send_error(self, code, message=None, explain=None) -> None:
        self._reply_error(int(code), "invalid_request")

    # {
    #   "責務": "認証・path・method・大きさ・本文の順に検査して処理する",
    #   "処理": ["認証する", "経路を選ぶ", "例外は固定のprovider_errorにする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _dispatch(self) -> None:
        received = time.monotonic()
        owner = self.server.owner
        try:
            owner.tokens.authenticate(self.headers)
        except TransportAuthError as error:
            self._send(401, {"error": error.error_body()})
            return
        if self.path not in (*_GET_ROUTES, INFERENCE_PATH, CANCEL_PATH):
            self._reply_error(404, "invalid_request")
            return
        method = "GET" if self.path in _GET_ROUTES else "POST"
        if self.command != method:
            self._reply_error(405, "invalid_request")
            return
        try:
            if method == "GET":
                self._get(owner)
            else:
                self._post(owner, received)
        except OSError:
            raise
        except Exception:
            self._reply_error(500, "provider_error")

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _dispatch

    # {
    #   "責務": "GETの本文を検査して返す",
    #   "処理": ["providerの本文を取り、schemaで検査する"],
    #   "引数": {"owner": "参照server"},
    #   "戻り値": []
    # }
    def _get(self, owner: ReferenceProviderServer) -> None:
        self._timer.cancel()
        name, kind = _GET_ROUTES[self.path]
        document = getattr(owner.provider, name)()
        validate_message(kind, document)
        self._send(200, document)

    # {
    #   "責務": "POSTの大きさと本文を検査して処理する",
    #   "処理": ["長さを調べる", "本文を読む", "JSONと版とschemaを調べる", "cancelか推論を実行する"],
    #   "引数": {"owner": "参照server", "received": "受信時刻"},
    #   "戻り値": []
    # }
    def _post(self, owner: ReferenceProviderServer, received: float) -> None:
        if self.headers.get_all("Transfer-Encoding"):
            self._reply_error(400, "invalid_request")
            return
        lengths = self.headers.get_all("Content-Length") or []
        if not lengths:
            self._reply_error(411, "invalid_request")
            return
        value = lengths[0].strip()
        if len(lengths) != 1 or not (value.isascii() and value.isdigit()):
            self._reply_error(400, "invalid_request")
            return
        if len(value) > 12 or int(value) > owner.max_request_bytes:
            self._reply_error(413, "invalid_request")
            return
        raw = self.rfile.read(int(value))
        self._timer.cancel()
        self._body_read = True
        kind = "inference_request" if self.path == INFERENCE_PATH else "cancel_request"
        try:
            if len(raw) != int(value):
                raise ContractViolation("本文が短いです")
            message = parse_json(raw)
            if kind == "inference_request" and isinstance(message, dict):
                schema = message.get("schema")
                if (
                    isinstance(schema, str)
                    and schema.startswith("kadoka.inference.request/")
                    and schema != "kadoka.inference.request/1"
                ):
                    self._reply_error(400, "unsupported_protocol")
                    return
            validate_message(kind, message)
        except ContractViolation:
            self._reply_error(400, "invalid_request")
            return
        if kind == "cancel_request":
            self._send(200, owner.cancel(message))
        else:
            self._send(200, owner.infer(message, received))

    # {
    #   "責務": "推論応答を作れない失敗を返す",
    #   "処理": ["固定の文言のerror本文を返す"],
    #   "引数": {"status": "HTTP状態", "code": "error code"},
    #   "戻り値": []
    # }
    def _reply_error(self, status: int, code: str) -> None:
        error = {"code": code, "message": code.replace("_", " "), "retryable": False}
        self._send(status, {"error": error})

    # {
    #   "責務": "JSONの応答を送り、接続を閉じる",
    #   "処理": ["ヘッダと本文を送る", "未読の本文は上限まで捨てて、応答がresetで失われないようにする"],
    #   "引数": {"status": "HTTP状態", "document": "本文"},
    #   "戻り値": []
    # }
    def _send(self, status: int, document: dict) -> None:
        body = encode_json(document)
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        if not self._body_read:
            self._drain()

    # {
    #   "責務": "未読の受信dataを上限つきで捨てる",
    #   "処理": ["送信側を閉じる", "EOF・短い期限・上限まで読む"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _drain(self) -> None:
        remaining = self.server.owner.max_request_bytes
        with contextlib.suppress(OSError):
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(DRAIN_TIMEOUT_SECONDS)
            while remaining > 0:
                chunk = self.rfile.read1(min(remaining, 65536))
                if not chunk:
                    break
                remaining -= len(chunk)


# {
#   "責務": "stdinで受けたtokenで参照serverを起動し、stdinのEOFで止める",
#   "処理": ["tokenを読む", "起動してportを出力する", "EOFを待って閉じる"],
#   "引数": {"argv": "引数"},
#   "戻り値": {"code": "終了コード。tokenが不正なら2"}
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Kadoka Provider v1 reference server")
    parser.add_argument("--host", default="127.0.0.1", choices=LOOPBACK_BIND_HOSTS)
    parser.add_argument("--port", type=int, default=0)
    options = parser.parse_args(argv)
    tokens = SessionTokenManager()
    try:
        tokens.adopt(sys.stdin.readline(1024).rstrip("\r\n"))
    except ValueError:
        print("invalid token on stdin", file=sys.stderr)
        return 2
    server = ReferenceProviderServer(
        ReferenceDecisionProvider(), tokens, host=options.host, port=options.port
    )
    try:
        server.start()
        print(json.dumps({"port": server.address[1]}), flush=True)
        while sys.stdin.read(4096):
            pass
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
