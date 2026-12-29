"""Provider v1のHTTP Clientと参照Serverの試験（Issue #239）。

設計: doc/design/issue-239-provider-client.md
通信は127.0.0.1の一時portだけを使う。起動したserverと子processは試験の中で止める。
"""

from __future__ import annotations

import contextlib
import copy
import http.client
import io
import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path

from ai_game_player.provider_transport_security import (
    DeploymentKind,
    EndpointRejected,
    SessionTokenManager,
)
from ai_game_player.provider_v1_client import ProviderClient
from ai_game_player.provider_v1_contract import (
    ContractViolation,
    parse_json,
    validate_message,
)
from ai_game_player.provider_v1_schemas import SCHEMAS
from ai_game_player.provider_v1_server import (
    ReferenceDecisionProvider,
    ReferenceProviderServer,
)

try:
    import jsonschema
except ImportError:  # pragma: no cover - 開発依存が無い環境
    jsonschema = None

_ROOT = Path(__file__).resolve().parents[1]
_SCHEMA_DIR = _ROOT / "schemas/inference_provider/v1"
_WAIT = 10.0


# {
#   "責務": "例のdecision要求の複製を作る",
#   "処理": ["同梱の例を読む", "指定の値へ置き換える"],
#   "引数": {"request_id": "要求ID", "deadline_ms": "期限"},
#   "戻り値": {"request": "要求の辞書"}
# }
def _request(request_id: str = "req-000001", deadline_ms: int = 5000) -> dict:
    path = _SCHEMA_DIR / "examples/decision_request.json"
    request = json.loads(path.read_text(encoding="utf-8"))
    request["request_id"] = request_id
    request["constraints"]["deadline_ms"] = deadline_ms
    return request


# {
#   "責務": "cancelの合図が来るまで戻らない試験用provider",
#   "フィールド": {"started": "推論が始まった合図", "release": "戻ってよい合図", "cancel_seen": "cancelを受けた合図"}
# }
class _BlockingProvider(ReferenceDecisionProvider):
    # {
    #   "責務": "合図を初期化する",
    #   "処理": ["3つのEventを作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()
        self.cancel_seen = threading.Event()

    # {
    #   "責務": "releaseまで推論中のままにする",
    #   "処理": ["開始を知らせる", "cancelを記録する", "releaseを待つ"],
    #   "引数": {"request": "要求", "cancel": "cancelの合図"},
    #   "戻り値": {"result": "先頭の候補"}
    # }
    def infer(self, request: dict, cancel: threading.Event) -> dict:
        self.started.set()
        if cancel.wait(_WAIT):
            self.cancel_seen.set()
        self.release.wait(_WAIT)
        return super().infer(request, cancel)


# {
#   "責務": "候補にないIDを返す試験用provider",
#   "フィールド": {}
# }
class _RogueProvider(ReferenceDecisionProvider):
    # {
    #   "責務": "候補外のIDを返す",
    #   "処理": ["固定の結果を返す"],
    #   "引数": {"request": "要求", "cancel": "cancelの合図"},
    #   "戻り値": {"result": "候補外の結果"}
    # }
    def infer(self, request: dict, cancel: threading.Event) -> dict:
        return {"selected_action_id": "format-disk"}


# {
#   "責務": "serverを起動してclientを作る試験の土台",
#   "フィールド": {}
# }
class _ServerCase(unittest.TestCase):
    # {
    #   "責務": "試験用のserverを起動し、後始末を登録する",
    #   "処理": ["tokenを発行する", "一時portで起動する", "停止をcleanupへ登録する"],
    #   "引数": {"provider": "provider", "options": "serverの追加引数"},
    #   "戻り値": {"pair": "serverとtoken"}
    # }
    def start(self, provider=None, **options):
        tokens = SessionTokenManager()
        token = tokens.issue()
        server = ReferenceProviderServer(
            provider or ReferenceDecisionProvider(), tokens, **options
        )
        server.start()
        self.addCleanup(server.close)
        return server, token

    # {
    #   "責務": "serverへつなぐclientを作る",
    #   "処理": ["base URLとtokenを渡す"],
    #   "引数": {"server": "server", "token": "token"},
    #   "戻り値": {"client": "ProviderClient"}
    # }
    def client(self, server, token) -> ProviderClient:
        return ProviderClient(
            server.base_url, DeploymentKind.BUNDLED_LOCAL, lambda: token
        )


# {
#   "責務": "全endpointと失敗の扱いを実HTTPで確かめる",
#   "フィールド": {}
# }
class ProviderHttpTest(_ServerCase):
    # {
    #   "責務": "5つのendpointが往復することを確かめる",
    #   "処理": ["順に呼び、outcomeと内容を調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_all_endpoints_round_trip(self) -> None:
        server, token = self.start()
        client = self.client(server, token)
        self.assertEqual("healthy", client.health().data["status"])
        self.assertTrue(client.capabilities().data["cancellation"])
        self.assertEqual("standard-small", client.models().data["models"][0]["id"])
        result = client.infer(_request())
        self.assertEqual("success", result.outcome, result)
        self.assertEqual("move-left", result.data["result"]["selected_action_id"])
        self.assertIn("total_ms", result.data["timing"])
        self.assertEqual(
            "already_finished",
            client.cancel("req-000001", "trace-000001").data["status"],
        )
        self.assertEqual(
            "not_found", client.cancel("unknown", "trace-000001").data["status"]
        )

    # {
    #   "責務": "tokenが違えば401で拒否し、token値がlogへ出ないことを確かめる",
    #   "処理": ["別のtokenと重複ヘッダで呼ぶ", "stderrを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_auth_fails_closed_without_leaking_token(self) -> None:
        server, token = self.start()
        other = SessionTokenManager().issue()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = self.client(server, other).health()
            connection = http.client.HTTPConnection(*server.address, timeout=_WAIT)
            self.addCleanup(connection.close)
            connection.putrequest("GET", "/kadoka/v1/health")
            connection.putheader("Authorization", f"Bearer {token.reveal()}")
            connection.putheader("authorization", f"Bearer {token.reveal()}")
            connection.endheaders()
            duplicated = connection.getresponse()
            body = duplicated.read()
        self.assertEqual(("error", "auth_failed"), (result.outcome, result.error_code))
        self.assertEqual(401, duplicated.status)
        self.assertNotIn(token.reveal(), body.decode() + stderr.getvalue())
        self.assertNotIn(other.reveal(), stderr.getvalue() + repr(result))

    # {
    #   "責務": "大きさ・長さ・JSON・版・pathの不正を拒否することを確かめる",
    #   "処理": ["生の要求を送って状態とcodeを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_bad_requests(self) -> None:
        server, token = self.start(max_request_bytes=4096)
        auth = f"Authorization: Bearer {token.reveal()}\r\n"
        newer = _request()
        newer["schema"] = "kadoka.inference.request/2"
        unknown = _request()
        unknown["extra"] = 1
        inference = "POST /kadoka/v1/inference"

        # {
        #   "責務": "本文つきの要求を組み立てる",
        #   "処理": ["長さのヘッダを付ける"],
        #   "引数": {"line": "method とpath", "body": "本文"},
        #   "戻り値": {"raw": "送るbytes"}
        # }
        def raw(line: str, body: bytes) -> bytes:
            head = f"{line} HTTP/1.1\r\n{auth}Content-Length: {len(body)}\r\n\r\n"
            return head.encode() + body

        cases = [
            (raw(inference, b"{"), 400, "invalid_request"),
            (raw(inference, b'{"a":1,"a":2}'), 400, "invalid_request"),
            (raw(inference, b'{"a":NaN}'), 400, "invalid_request"),
            (raw(inference, json.dumps(unknown).encode()), 400, "invalid_request"),
            (raw(inference, json.dumps(newer).encode()), 400, "unsupported_protocol"),
            (raw("POST /kadoka/v1/inference?a=1", b"{}"), 404, "invalid_request"),
            (raw("PUT /kadoka/v1/inference", b"{}"), 405, "invalid_request"),
            (
                f"{inference} HTTP/1.1\r\n{auth}Content-Length: 9999\r\n\r\n".encode(),
                413,
                "invalid_request",
            ),
            (f"{inference} HTTP/1.1\r\n{auth}\r\n".encode(), 411, "invalid_request"),
            (
                f"{inference} HTTP/1.1\r\n{auth}Transfer-Encoding: chunked\r\n\r\n".encode(),
                400,
                "invalid_request",
            ),
        ]
        for payload, status, code in cases:
            with self.subTest(payload=payload[:80], status=status):
                with socket.create_connection(server.address, timeout=_WAIT) as sock:
                    sock.sendall(payload)
                    response = http.client.HTTPResponse(sock)
                    response.begin()
                    body = json.loads(response.read())
                self.assertEqual(status, response.status)
                self.assertEqual(code, body["error"]["code"])

    # {
    #   "責務": "server側の期限切れをtimeoutとして返すことを確かめる",
    #   "処理": ["短い期限で推論する", "枠が空くまで次を拒否することを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_deadline_and_concurrency_limit(self) -> None:
        provider = _BlockingProvider()
        self.addCleanup(provider.release.set)
        server, token = self.start(provider)
        client = self.client(server, token)
        result = client.infer(_request(deadline_ms=200))
        self.assertEqual(
            ("timeout", "deadline_exceeded"), (result.outcome, result.error_code)
        )
        self.assertTrue(provider.cancel_seen.wait(_WAIT))
        busy = client.infer(_request("req-2"))
        self.assertEqual(("error", "rate_limited"), (busy.outcome, busy.error_code))

    # {
    #   "責務": "実行中の推論をcancelできることを確かめる",
    #   "処理": ["別threadで推論する", "trace違いを拒否してからcancelする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_cancel(self) -> None:
        provider = _BlockingProvider()
        self.addCleanup(provider.release.set)
        server, token = self.start(provider)
        client = self.client(server, token)
        results = []
        worker = threading.Thread(
            target=lambda: results.append(client.infer(_request(deadline_ms=60000)))
        )
        worker.start()
        self.assertTrue(provider.started.wait(_WAIT))
        self.assertEqual(
            "not_found", client.cancel("req-000001", "other").data["status"]
        )
        self.assertEqual(
            "accepted", client.cancel("req-000001", "trace-000001").data["status"]
        )
        worker.join(_WAIT)
        self.assertEqual("cancelled", results[0].outcome)

    # {
    #   "責務": "候補外のIDをserverが拒否することを確かめる",
    #   "処理": ["不正なproviderで推論する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_server_rejects_ungrounded_action(self) -> None:
        server, token = self.start(_RogueProvider())
        result = self.client(server, token).infer(_request())
        self.assertEqual(
            ("error", "schema_violation"), (result.outcome, result.error_code)
        )

    # {
    #   "責務": "未対応の操作とmodelを区別することを確かめる",
    #   "処理": ["操作とmodelを変えて推論する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_unsupported_operation_and_model(self) -> None:
        server, token = self.start()
        client = self.client(server, token)
        request = _request()
        request["model"]["id"] = "missing"
        self.assertEqual("model_unavailable", client.infer(request).error_code)
        request = _request()
        request["operation"] = "outcome_assessment"
        request["input"] = {"outcome_context": {}}
        request["constraints"]["response_format"] = {"type": "text"}
        self.assertEqual("unsupported_operation", client.infer(request).error_code)


# {
#   "責務": "Clientの送る前の拒否と、壊れた応答の扱いを確かめる",
#   "フィールド": {}
# }
class ProviderClientTest(unittest.TestCase):
    # {
    #   "責務": "1回だけ固定の応答を返す偽serverを起動する",
    #   "処理": ["127.0.0.1の一時portで待つ", "受信後に断片を返す", "停止をcleanupへ登録する"],
    #   "引数": {"chunks": "返すbytesの列", "interval": "断片の間隔の秒"},
    #   "戻り値": {"url": "base URL"}
    # }
    def fake(self, chunks: list[bytes], interval: float = 0.0) -> str:
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        stop = threading.Event()

        # {
        #   "責務": "接続を1件処理する",
        #   "処理": ["要求を読む", "間隔を空けて断片を送る"],
        #   "引数": {},
        #   "戻り値": []
        # }
        def serve() -> None:
            with contextlib.suppress(OSError):
                connection, _ = listener.accept()
                with connection:
                    received = bytearray()
                    while b"\r\n\r\n" not in received:
                        part = connection.recv(65536)
                        if not part:
                            break
                        received.extend(part)
                    header_end = received.find(b"\r\n\r\n")
                    if header_end != -1:
                        headers = received[:header_end].decode("latin-1").lower()
                        content_length = 0
                        for line in headers.split("\r\n"):
                            if line.startswith("content-length:"):
                                with contextlib.suppress(ValueError):
                                    content_length = int(line.split(":", 1)[1].strip())
                                break
                        body_read = len(received) - (header_end + 4)
                        while body_read < content_length:
                            part = connection.recv(65536)
                            if not part:
                                break
                            body_read += len(part)
                    for chunk in chunks:
                        connection.sendall(chunk)
                        if stop.wait(interval):
                            return
                    if chunks:
                        with contextlib.suppress(OSError):
                            connection.shutdown(socket.SHUT_WR)
                    stop.wait(_WAIT if not chunks else 0)

        thread = threading.Thread(target=serve)
        thread.start()
        self.addCleanup(thread.join, _WAIT)
        self.addCleanup(listener.close)
        self.addCleanup(stop.set)
        return f"http://127.0.0.1:{listener.getsockname()[1]}"

    # {
    #   "責務": "偽serverへつなぐclientを作る",
    #   "処理": ["固定のtokenと短い期限を使う"],
    #   "引数": {"url": "base URL", "timeout_s": "期限"},
    #   "戻り値": {"client": "ProviderClient"}
    # }
    def client(self, url: str, timeout_s: float = 5.0) -> ProviderClient:
        token = SessionTokenManager().issue()
        return ProviderClient(
            url, DeploymentKind.BUNDLED_LOCAL, lambda: token, timeout_s=timeout_s
        )

    # {
    #   "責務": "redirect・壊れた応答・大きすぎる応答を拒否することを確かめる",
    #   "処理": ["偽serverの応答ごとにoutcomeを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_bad_responses_fail_closed(self) -> None:
        redirect = b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:1/\r\nContent-Length: 0\r\n\r\n"
        garbage = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}"
        huge = b"HTTP/1.1 200 OK\r\nContent-Length: 99999999\r\n\r\n"
        for payload, outcome in (
            (redirect, "transport_error"),
            (garbage, "invalid_response"),
            (huge, "invalid_response"),
            (b"nonsense\r\n\r\n", "transport_error"),
        ):
            with self.subTest(payload=payload[:40]):
                self.assertEqual(
                    outcome, self.client(self.fake([payload])).health().outcome
                )

    # {
    #   "責務": "応答が無い場合と少しずつ届く場合も合計の期限で打ち切ることを確かめる",
    #   "処理": ["無応答と遅い応答の偽serverを呼ぶ"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_total_timeout(self) -> None:
        drip = [b"HTTP/1.1 200 OK\r\n"] + [b"X: y\r\n"] * 80
        for chunks in ([], drip):
            with self.subTest(chunks=len(chunks)):
                client = self.client(self.fake(chunks, 0.1), timeout_s=0.5)
                result = client.health()
                self.assertEqual("client_timeout", result.outcome)
                self.assertLess(result.elapsed_ms, 4000)

    # {
    #   "責務": "応答の照合の不一致を拒否することを確かめる",
    #   "処理": ["別のIDと候補外の選択を返す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_response_binding(self) -> None:
        path = _SCHEMA_DIR / "examples/decision_response.json"
        base = json.loads(path.read_text(encoding="utf-8"))
        for change in (
            {"request_id": "other"},
            {"result": {"selected_action_id": "format-disk"}},
        ):
            body = json.dumps({**base, **change}).encode()
            head = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n".encode()
            with self.subTest(change=change):
                client = self.client(self.fake([head + body]))
                self.assertEqual("invalid_response", client.infer(_request()).outcome)

    # {
    #   "責務": "送る前の拒否を確かめる",
    #   "処理": ["不正なURL・要求・token・同意なしを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_before_sending(self) -> None:
        for url in (
            "http://example.com",
            "http://localhost:1",
            "http://127.0.0.1:1/x",
            "http://127.0.0.1:1?token=a",
        ):
            with self.subTest(url=url), self.assertRaises(EndpointRejected):
                self.client(url)
        closed = self.client("http://127.0.0.1:1")
        broken = _request()
        del broken["privacy"]
        self.assertEqual("rejected", closed.infer(broken).outcome)
        no_token = ProviderClient(
            "http://127.0.0.1:1", DeploymentKind.BUNDLED_LOCAL, lambda: "a\r\nb"
        )
        self.assertEqual("rejected", no_token.health().outcome)
        remote = ProviderClient(
            "https://provider.invalid",
            DeploymentKind.REMOTE_DIRECT,
            lambda: "token-value",
        )
        allowed = _request()
        allowed["privacy"]["remote_transmission_allowed"] = True
        self.assertEqual("rejected", remote.infer(allowed).outcome)

    # {
    #   "責務": "非loopbackへのbindを拒否することを確かめる",
    #   "処理": ["外部向けと名前のhostで作成する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_server_binds_loopback_only(self) -> None:
        for host in ("0.0.0.0", "::", "localhost", "192.0.2.1"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                ReferenceProviderServer(
                    ReferenceDecisionProvider(), SessionTokenManager(), host=host
                )

    # {
    #   "責務": "受け取るtokenの形を検査することを確かめる",
    #   "処理": ["短い値と禁止文字と型違いを渡す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_adopt_rejects_weak_tokens(self) -> None:
        for value in ("", "short", "a" * 42, "a" * 42 + " ", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                SessionTokenManager().adopt(value)


# {
#   "責務": "子processへのtokenの受け渡しと停止を確かめる",
#   "フィールド": {}
# }
class ProviderProcessTest(unittest.TestCase):
    # {
    #   "責務": "stdinでtokenを渡して起動し、EOFで終わることを確かめる",
    #   "処理": ["子を起動する", "tokenを書いてportを読む", "healthを呼ぶ", "stdinを閉じて終了を待つ"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_token_over_stdin(self) -> None:
        token = SessionTokenManager().issue()
        command = [sys.executable, "-m", "ai_game_player.provider_v1_server"]
        child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "PYTHONPATH": str(_ROOT / "src")},
        )
        watchdog = threading.Timer(_WAIT, child.kill)
        watchdog.start()
        try:
            child.stdin.write(token.reveal() + "\n")
            child.stdin.flush()
            port = json.loads(child.stdout.readline())["port"]
            client = ProviderClient(
                f"http://127.0.0.1:{port}",
                DeploymentKind.BUNDLED_LOCAL,
                lambda: token,
            )
            self.assertEqual("success", client.health().outcome)
            output, errors = child.communicate(timeout=_WAIT)
            self.assertEqual(0, child.returncode, errors)
            self.assertNotIn(token.reveal(), output + errors + " ".join(command))
        finally:
            watchdog.cancel()
            if child.poll() is None:
                child.kill()
                child.wait(_WAIT)


# {
#   "責務": "schemaの写しと解釈器が正本のschemaと一致することを確かめる",
#   "フィールド": {}
# }
class ContractParityTest(unittest.TestCase):
    # {
    #   "責務": "写しが正本と同じことを確かめる",
    #   "処理": ["注記のキーを除いて比較する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_copies_match_schema_files(self) -> None:
        names = {
            p.name.removesuffix(".schema.json")
            for p in _SCHEMA_DIR.glob("*.schema.json")
        }
        self.assertEqual(names - {"provider_manifest"}, set(SCHEMAS))
        for name, copy_of in SCHEMAS.items():
            path = _SCHEMA_DIR / f"{name}.schema.json"
            source = json.loads(path.read_text(encoding="utf-8"))
            for key in ("$schema", "$id", "title"):
                source.pop(key)
            self.assertEqual(source, copy_of, name)

    # {
    #   "責務": "解釈器の判定がjsonschemaと一致することを確かめる",
    #   "処理": ["例と壊した例の両方で判定を比べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    @unittest.skipUnless(jsonschema, "jsonschema is a development dependency")
    def test_interpreter_matches_jsonschema(self) -> None:
        response = json.loads(
            (_SCHEMA_DIR / "examples/decision_response.json").read_text("utf-8")
        )
        image = _request()
        image["operation"] = "text_generation"
        image["constraints"]["response_format"] = {"type": "text"}
        part = {"type": "image", "mime_type": "image/png", "sha256": "a" * 64}
        image["input"] = {"messages": [{"role": "user", "content": [part]}]}
        samples = [
            ("inference_request", _request()),
            ("inference_response", response),
            ("inference_request", image),
        ]
        mutations = [
            (0, ("request_id",), ""),
            (0, ("operation",), "other"),
            (0, ("input", "allowed_action_ids"), ["a", "a"]),
            (0, ("constraints", "deadline_ms"), True),
            (0, ("constraints", "response_format"), {"type": "text"}),
            (0, ("constraints", "response_format"), {"type": "json_schema"}),
            (0, ("context", "created_at"), 5),
            (0, ("context", "created_at"), "2026-13-01T00:00:00Z"),
            (0, ("context", "created_at"), "2026-01-01T00:00:00+24:00"),
            (0, ("context", "created_at"), "2026-01-01T00:00:00+09:99"),
            (0, ("sampling", "top_p"), 0),
            (1, ("result",), {"selected_action_id": "a", "x": 1}),
            (1, ("result",), None),
            (1, ("status",), "error"),
            (1, ("timing", "total_ms"), -1),
            (2, ("input", "messages", 0, "content", 0, "artifact_ref"), "r"),
            (2, ("input", "messages"), []),
        ]
        checker = jsonschema.Draft202012Validator.FORMAT_CHECKER
        # format検査の依存が無いと黙って通るため、先に有効なことを確かめる
        self.assertFalse(checker.conforms("2026-13-01T00:00:00Z", "date-time"))
        cases = list(samples)
        for index, path, value in mutations:
            kind, data = samples[index]
            data = copy.deepcopy(data)
            target = data
            for step in path[:-1]:
                target = target[step]
            target[path[-1]] = value
            cases.append((kind, data))
        for kind, data in cases:
            expected = jsonschema.Draft202012Validator(
                SCHEMAS[kind], format_checker=checker
            ).is_valid(data)
            with self.subTest(kind=kind, data=data):
                if expected:
                    validate_message(kind, data)
                else:
                    with self.assertRaises(ContractViolation):
                        validate_message(kind, data)

    # {
    #   "責務": "厳しいJSON解析を確かめる",
    #   "処理": ["重複キー・非有限値・不正UTF-8・深い入れ子を拒否する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_strict_json(self) -> None:
        for raw in (
            b'{"a":1,"a":1}',
            b'{"a":1e999}',
            b'{"a":Infinity}',
            b"\xff",
            b"[" * 100000,
            b'{"a":' * 100 + b"1" + b"}" * 100,
        ):
            with self.subTest(raw=raw[:20]), self.assertRaises(ContractViolation):
                parse_json(raw)


if __name__ == "__main__":
    unittest.main()
