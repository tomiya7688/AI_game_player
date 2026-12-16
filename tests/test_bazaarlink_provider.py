"""BazaarLink接続口の試験（設計書 issue-1017 のテスト表）。実ネットワークは使わない。"""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from ai_game_player.bazaarlink_provider import (
    FALLBACK_ORDER,
    FREE_MODEL_ALLOWLIST,
    BazaarLinkConfig,
    BazaarLinkProvider,
    registration_descriptor,
)

KEY = "test-secret-key-12345"
CONSENT = {"remote_transmission_allowed": True}
ALLOWED = ("a1", "a2")


# {
#   "責務": "OpenAI互換の応答本文を作る",
#   "処理": ["内容JSONをchoices形式に包む"],
#   "引数": {"content": "モデルが返す内容（辞書か文字列）"},
#   "戻り値": {"body": "応答bytes"}
# }
def _ok_body(content) -> bytes:
    text = content if isinstance(content, str) else json.dumps(content)
    return json.dumps({"choices": [{"message": {"content": text}}]}).encode()


# {
#   "責務": "呼出しを記録するfake HTTP",
#   "フィールド": {"calls": "呼出し引数の一覧", "status": "返す状態", "body": "返す本文", "raises": "投げる例外"}
# }
class FakeHttp:
    def __init__(self, status=200, body=None, raises=None, on_call=None):
        self.calls = []
        self.status = status
        self.body = body if body is not None else _ok_body({"action_id": "a1"})
        self.raises = raises
        self.on_call = on_call

    # {
    #   "責務": "HttpPostの形で呼ばれ、記録して設定どおり返す",
    #   "処理": ["記録", "任意の副作用", "例外か結果を返す"],
    #   "引数": {"url": "宛先", "headers": "ヘッダ", "body": "本文", "timeout": "秒"},
    #   "戻り値": {"result": "(状態, 本文)"}
    # }
    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(headers), body, timeout))
        if self.on_call:
            self.on_call()
        if self.raises:
            raise self.raises
        return self.status, self.body


# {
#   "責務": "有効なBazaarLinkProviderをfake部品で作る",
#   "処理": ["有効設定・キー付き環境・fake HTTPを渡す"],
#   "引数": {"http": "fake HTTP", "enabled": "有効か", "env": "環境変数", "clock": "時計", "logs": "ログ入れ物"},
#   "戻り値": {"provider": "BazaarLinkProvider"}
# }
def _make(http, enabled=True, env=None, clock=None, logs=None, **config):
    return BazaarLinkProvider(
        BazaarLinkConfig(enabled=enabled, **config),
        http_post=http,
        env={"BAZAARLINK_API_KEY": KEY} if env is None else env,
        clock=clock,
        log=(logs.append if logs is not None else (lambda entry: None)),
    )


# {
#   "責務": "BazaarLinkProviderの無効化・同意・通信・降格の挙動をfake部品で検証する",
#   "フィールド": []
# }
class BazaarLinkProviderTest(unittest.TestCase):
    def test_disabled_by_default_makes_no_network_call(self):
        http = FakeHttp()
        provider = BazaarLinkProvider(
            http_post=http, env={"BAZAARLINK_API_KEY": KEY}, log=lambda e: None
        )
        result = provider.choose({}, ALLOWED, CONSENT)
        self.assertEqual(result.status, "disabled")
        self.assertEqual(len(http.calls), 0)
        self.assertIs(BazaarLinkConfig().enabled, False)
        explicit_false = _make(http, enabled=False)
        self.assertEqual(explicit_false.choose({}, ALLOWED, CONSENT).status, "disabled")
        self.assertEqual(len(http.calls), 0)

    def test_no_consent_no_call(self):
        http = FakeHttp()
        provider = _make(http)
        for privacy in (None, {}, {"remote_transmission_allowed": False}):
            self.assertEqual(provider.choose({}, ALLOWED, privacy).status, "no_consent")
        self.assertEqual(len(http.calls), 0)

    def test_missing_key_disables_and_never_logs_key(self):
        http = FakeHttp()
        logs = []
        provider = _make(http, env={}, logs=logs)
        self.assertEqual(provider.choose({}, ALLOWED, CONSENT).status, "no_key")
        self.assertEqual(len(http.calls), 0)
        self.assertNotIn(KEY, json.dumps(logs))

    def test_key_never_in_exception_or_log(self):
        http = FakeHttp(raises=RuntimeError(f"boom {KEY}"))
        logs = []
        provider = _make(http, logs=logs)
        result = provider.choose({"x": 1}, ALLOWED, CONSENT)
        self.assertEqual(result.status, "transport_error")
        self.assertNotIn(KEY, repr(result))
        self.assertNotIn(KEY, json.dumps(logs))
        self.assertTrue(logs)
        # ログは時刻・モデルID・結果・バイト数だけ
        self.assertEqual(set(logs[0]), {"time", "model", "result", "bytes"})
        self.assertNotIn("allowed_action_ids", json.dumps(logs))
        with self.assertRaises(ValueError) as ctx:
            BazaarLinkConfig.from_dict({"api_key": KEY})
        self.assertNotIn(KEY, str(ctx.exception))

    def test_non_allowlisted_model_rejected(self):
        http = FakeHttp()
        provider = _make(http)
        result = provider.choose({}, ALLOWED, CONSENT, model="openai/gpt-4o")
        self.assertEqual(result.status, "model_rejected")
        self.assertEqual(len(http.calls), 0)
        # 設定の許可リストへ足しても、無料と確認済みの6件の外は通らない
        widened = _make(
            http,
            model="openai/gpt-4o",
            model_allowlist=FREE_MODEL_ALLOWLIST + ("openai/gpt-4o",),
        )
        self.assertEqual(widened.choose({}, ALLOWED, CONSENT).status, "model_rejected")
        self.assertEqual(len(http.calls), 0)
        self.assertEqual(len(FREE_MODEL_ALLOWLIST), 6)

    def test_paid_fallback_disabled_on_every_request(self):
        http = FakeHttp()
        provider = _make(http)
        for model in FREE_MODEL_ALLOWLIST[:2]:
            provider.choose({}, ALLOWED, CONSENT, model=model)
        self.assertEqual(len(http.calls), 2)
        for url, headers, body, _ in http.calls:
            self.assertEqual(headers["X-Free-Fallback"], "false")
            self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
            self.assertEqual(url, "https://api.bazaarlink.ai/v1/chat/completions")
            self.assertNotIn(KEY.encode(), body)

    def test_rate_limit_demotes_without_retry(self):
        http = FakeHttp(status=429, body=b"{}")
        provider = _make(http)
        self.assertEqual(provider.choose({}, ALLOWED, CONSENT).status, "rate_limited")
        self.assertEqual(len(http.calls), 1)
        # 毎分の上限は通信前に止める
        now = [0.0]
        http2 = FakeHttp()
        limited = _make(http2, clock=lambda: now[0], rpm=2)
        self.assertEqual(limited.choose({}, ALLOWED, CONSENT).status, "ok")
        self.assertEqual(limited.choose({}, ALLOWED, CONSENT).status, "ok")
        self.assertEqual(limited.choose({}, ALLOWED, CONSENT).status, "rate_limited")
        self.assertEqual(len(http2.calls), 2)
        now[0] = 61.0
        self.assertEqual(limited.choose({}, ALLOWED, CONSENT).status, "ok")
        # 1日の上限
        http3 = FakeHttp()
        daily = _make(http3, clock=lambda: now[0], rpm=100, daily_units=1)
        self.assertEqual(daily.choose({}, ALLOWED, CONSENT).status, "ok")
        now[0] += 120.0
        self.assertEqual(daily.choose({}, ALLOWED, CONSENT).status, "rate_limited")
        self.assertEqual(len(http3.calls), 1)

    def test_late_response_after_deadline_discarded(self):
        now = [0.0]
        http = FakeHttp(on_call=lambda: now.__setitem__(0, 10.0))
        provider = _make(http, clock=lambda: now[0])
        result = provider.choose({}, ALLOWED, CONSENT, deadline=5.0)
        self.assertEqual(result.status, "deadline_exceeded")
        self.assertIsNone(result.decision)
        self.assertLessEqual(http.calls[0][3], 5.0)
        # 期限が既に過ぎていれば呼ばない
        before = len(http.calls)
        self.assertEqual(
            provider.choose({}, ALLOWED, CONSENT, deadline=5.0).status,
            "deadline_exceeded",
        )
        self.assertEqual(len(http.calls), before)

    def test_invalid_response_discarded(self):
        bodies = [
            b"not json",
            _ok_body("not json"),
            _ok_body("[1]"),
            _ok_body({"action_id": "a1", "extra": 1}),
            _ok_body({"action_id": "a1", "reason": 5}),
            _ok_body({"action_id": 7}),
            b'{"choices": []}',
        ]
        for body in bodies:
            http = FakeHttp(body=body)
            result = _make(http).choose({}, ALLOWED, CONSENT)
            self.assertEqual(result.status, "invalid_response", body)
            self.assertIsNone(result.decision)
        good = _make(
            FakeHttp(body=_ok_body({"action_id": "a2", "reason": "r"}))
        ).choose({}, ALLOWED, CONSENT)
        self.assertEqual(good.status, "ok")
        self.assertEqual(good.decision.action_id, "a2")
        self.assertTrue(good.decision.provider.startswith("bazaarlink:"))

    def test_action_id_outside_candidates_rejected(self):
        http = FakeHttp(body=_ok_body({"action_id": "evil", "reason": "x"}))
        result = _make(http).choose({}, ALLOWED, CONSENT)
        self.assertEqual(result.status, "invalid_response")
        self.assertIsNone(result.decision)

    def test_registration_descriptor_matches_568_contract(self):
        descriptor = registration_descriptor(("ui_summary",))
        self.assertEqual(descriptor["transport_kind"], "provider_api")
        self.assertEqual(descriptor["deployment_kind"], "remote_direct")
        self.assertIs(descriptor["privacy"]["may_transmit_off_device"], True)
        self.assertNotIn(KEY, json.dumps(descriptor))
        self.assertEqual(FALLBACK_ORDER, ("claude_cli", "bazaarlink", "demote"))

    def test_default_http_via_loopback_server(self):
        seen = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers["Content-Length"])
                seen["path"] = self.path
                seen["free"] = self.headers["X-Free-Fallback"]
                seen["body"] = self.rfile.read(length)
                payload = _ok_body({"action_id": "a1", "reason": "ok"})
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            provider = BazaarLinkProvider(
                BazaarLinkConfig(
                    enabled=True, base_url=f"http://127.0.0.1:{server.server_port}/v1"
                ),
                env={"BAZAARLINK_API_KEY": KEY},
                log=lambda e: None,
            )
            result = provider.choose({"s": 1}, ALLOWED, CONSENT)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(result.status, "ok")
        self.assertEqual(seen["path"], "/v1/chat/completions")
        self.assertEqual(seen["free"], "false")

    def test_non_loopback_http_base_url_rejected(self):
        http = FakeHttp()
        provider = _make(http, base_url="http://example.com/v1")
        self.assertEqual(
            provider.choose({}, ALLOWED, CONSENT).status, "transport_error"
        )
        self.assertEqual(len(http.calls), 0)


if __name__ == "__main__":
    unittest.main()
