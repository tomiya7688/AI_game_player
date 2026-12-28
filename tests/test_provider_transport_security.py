"""Provider APIのtransport securityの試験（Issue #238）。

設計: doc/design/issue-238-transport-security.md
ネットワークは使わない。
"""

from __future__ import annotations

import copy
import io
import json
import logging
import pickle
import traceback
import unittest
from email.message import Message
from pathlib import Path
from unittest import mock

from ai_game_player.provider_transport_security import (
    AuthMode,
    DeploymentKind,
    EndpointRejected,
    RedactingLogFilter,
    SessionTokenManager,
    TransportAuthError,
    TransportAuthPolicy,
    check_endpoint_url,
    redact_text,
    redact_value,
)

try:
    import jsonschema
except ImportError:  # pragma: no cover - 開発依存が無い環境
    jsonschema = None

_SCHEMA = (
    Path(__file__).resolve().parents[1]
    / "schemas/inference_provider/v1/inference_response.schema.json"
)


# {
#   "責務": "試験で時刻を手で進める時計",
#   "フィールド": {"now": "現在の秒"}
# }
class FakeClock:
    # {
    #   "責務": "時計を初期化する",
    #   "処理": ["現在時刻を1000秒にする"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.now = 1000.0

    # {
    #   "責務": "現在時刻を返す",
    #   "処理": ["保持する秒を返す"],
    #   "引数": {},
    #   "戻り値": {"seconds": "現在の秒"}
    # }
    def __call__(self) -> float:
        return self.now


# {
#   "責務": "Bearerヘッダを作る",
#   "処理": ["値の前にschemeを付ける"],
#   "引数": {"value": "tokenの文字列"},
#   "戻り値": {"headers": "Authorizationだけの辞書"}
# }
def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


# {
#   "責務": "session tokenの発行・照合・寿命・rotationを確かめる",
#   "フィールド": {"clock": "手動の時計", "manager": "検査対象"}
# }
class SessionAuthTest(unittest.TestCase):
    # {
    #   "責務": "試験ごとの対象を作る",
    #   "処理": ["寿命60秒の管理を作る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.manager = SessionTokenManager(lifetime_seconds=60, clock=self.clock)

    # {
    #   "責務": "認証が指定の内部理由で拒否されることを確かめる",
    #   "処理": ["例外の理由と公開本文を確かめる"],
    #   "引数": {"headers": "要求ヘッダ", "reason": "期待する理由"},
    #   "戻り値": []
    # }
    def assert_rejected(self, headers: object, reason: str) -> None:
        with self.assertRaises(TransportAuthError) as caught:
            self.manager.authenticate(headers)
        self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(caught.exception.http_status, 401)
        self.assertEqual(
            caught.exception.error_body(),
            {
                "code": "auth_failed",
                "message": "authentication failed",
                "retryable": False,
            },
        )

    # {
    #   "責務": "発行前はすべて拒否することを確かめる",
    #   "処理": ["任意のtokenを送る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_before_issue(self) -> None:
        self.assert_rejected(bearer("abc"), "no_session_token")

    # {
    #   "責務": "正しいtokenだけを受け付けることを確かめる",
    #   "処理": ["発行して照合する", "scheme・ヘッダ名の大小文字を変える"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_accepts_only_issued_token(self) -> None:
        value = self.manager.issue().reveal()
        self.assertGreaterEqual(len(value), 43)
        self.manager.authenticate(bearer(value))
        self.manager.authenticate({"authorization": f"bearer {value}"})
        self.assert_rejected(bearer(value[:-1]), "token_mismatch")
        self.assert_rejected(bearer(value + "a"), "token_mismatch")

    # {
    #   "責務": "壊れたヘッダを拒否することを確かめる",
    #   "処理": ["欠落・重複・別scheme・空白・非ASCII・非文字列・型違いを送る"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_malformed_headers(self) -> None:
        value = self.manager.issue().reveal()
        self.assert_rejected({}, "missing_credentials")
        self.assert_rejected(None, "malformed_credentials")
        for header in (
            "",
            value,
            f"Basic {value}",
            f"Bearer  {value}",
            f"Bearer {value} ",
            f"Bearer {value} {value}",
            "Bearer ",
            "Bearer é",
            "Bearer " + "a" * 600,
        ):
            with self.subTest(header_length=len(header)):
                self.assert_rejected({"Authorization": header}, "malformed_credentials")
        self.assert_rejected({"Authorization": 1}, "malformed_credentials")
        duplicated = Message()
        duplicated["Authorization"] = f"Bearer {value}"
        duplicated["Authorization"] = f"Bearer {value}"
        self.assert_rejected(duplicated, "malformed_credentials")

    # {
    #   "責務": "重複と空のtokenはtokenの状態を見る前のヘッダ段階で拒否することを確かめる",
    #   "処理": ["未発行の状態で送り、理由がmalformed_credentialsになることを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_duplicate_and_empty_rejected_at_header_stage(self) -> None:
        for headers in (
            {"Authorization": "Bearer a", "authorization": "Bearer a"},
            {"Authorization": "Bearer a, Bearer a"},
            {"Authorization": "Bearer a,b"},
            {"Authorization": "Bearer "},
            {"Authorization": "Bearer"},
            {"Authorization": ""},
        ):
            with self.subTest(headers=headers):
                self.assert_rejected(headers, "malformed_credentials")

    # {
    #   "責務": "照合中にrotationと取り消しが割り込めないことを確かめる",
    #   "処理": ["比較の時点で状態のlockが保持されていることを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_comparison_is_serialized_with_rotation(self) -> None:
        value = self.manager.issue().reveal()
        locked: list[bool] = []

        def compare(left: bytes, right: bytes) -> bool:
            locked.append(self.manager._lock.locked())
            return left == right

        with mock.patch("hmac.compare_digest", side_effect=compare):
            self.manager.authenticate(bearer(value))
        self.assertEqual(locked, [True])

    # {
    #   "責務": "寿命とrotationと取り消しを確かめる",
    #   "処理": ["時計を進める", "rotation後の旧tokenを拒否する", "revoke後を拒否する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_lifetime_rotation_and_revoke(self) -> None:
        old = self.manager.issue().reveal()
        self.clock.now += 59
        self.manager.authenticate(bearer(old))
        self.clock.now += 1
        self.assert_rejected(bearer(old), "token_expired")
        new = self.manager.issue().reveal()
        self.assertNotEqual(old, new)
        self.assert_rejected(bearer(old), "token_mismatch")
        self.manager.authenticate(bearer(new))
        self.manager.revoke()
        self.assert_rejected(bearer(new), "no_session_token")

    # {
    #   "責務": "範囲外の寿命を拒否することを確かめる",
    #   "処理": ["0・負・上限超過・NaN・真偽値を渡す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_invalid_lifetime(self) -> None:
        for lifetime in (0, -1, 86401, float("nan"), float("inf"), True, "60"):
            with self.subTest(lifetime=lifetime), self.assertRaises(ValueError):
                SessionTokenManager(lifetime_seconds=lifetime)

    # {
    #   "責務": "照合中の想定外の失敗も拒否になることを確かめる",
    #   "処理": ["比較関数を失敗させる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_comparison_failure_is_fail_closed(self) -> None:
        value = self.manager.issue().reveal()
        with mock.patch("hmac.compare_digest", side_effect=RuntimeError("boom")):
            self.assert_rejected(bearer(value), "verification_failed")

    # {
    #   "責務": "tokenがrepr・書式・例外・複製から漏れないことを確かめる",
    #   "処理": ["各表現にtokenが無いことを調べる", "pickleと複製が失敗することを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_token_never_leaks(self) -> None:
        token = self.manager.issue()
        value = token.reveal()
        rendered = [repr(token), str(token), f"{token}", "%s %r" % (token, token)]
        rendered.append(repr(self.manager))
        rendered.append(repr(vars(self.manager)))
        try:
            self.manager.authenticate(bearer(value + "x"))
        except TransportAuthError:
            rendered.append(traceback.format_exc())
        for text in rendered:
            self.assertNotIn(value, text)
        for operation in (pickle.dumps, copy.copy, copy.deepcopy):
            with self.assertRaises(TypeError):
                operation(token)

    # {
    #   "責務": "公開本文がv1の応答schemaに合うことを確かめる",
    #   "処理": ["schemaのerror定義で検査する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    @unittest.skipIf(jsonschema is None, "jsonschemaが未導入")
    def test_error_body_matches_v1_schema(self) -> None:
        schema = json.loads(_SCHEMA.read_text(encoding="utf-8"))
        jsonschema.validate(
            TransportAuthError("token_mismatch").error_body(),
            schema["properties"]["error"],
        )


# {
#   "責務": "版つき認証modeの契約を確かめる",
#   "フィールド": {}
# }
class AuthPolicyTest(unittest.TestCase):
    # {
    #   "責務": "deploymentごとに許すmodeを確かめる",
    #   "処理": ["全組合せを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_mode_matrix(self) -> None:
        allowed = {
            (DeploymentKind.BUNDLED_LOCAL, AuthMode.SESSION_BEARER),
            (DeploymentKind.LOCAL_EXTERNAL, AuthMode.SESSION_BEARER),
            (DeploymentKind.LOCAL_EXTERNAL, AuthMode.EXTERNAL_BEARER),
            (DeploymentKind.LOCAL_EXTERNAL, AuthMode.NONE),
            (DeploymentKind.REMOTE_DIRECT, AuthMode.EXTERNAL_BEARER),
        }
        for kind in DeploymentKind:
            for mode in AuthMode:
                data = {
                    "schema": "kadoka.inference.transport-auth/1",
                    "mode": mode.value,
                }
                with self.subTest(kind=kind, mode=mode):
                    if (kind, mode) in allowed:
                        policy = TransportAuthPolicy.from_dict(data, kind)
                        self.assertEqual(policy.to_dict(), data)
                    else:
                        with self.assertRaises(ValueError):
                            TransportAuthPolicy.from_dict(data, kind)

    # {
    #   "責務": "未知の版・キー・modeを拒否することを確かめる",
    #   "処理": ["壊した入力を渡す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_unknown_input(self) -> None:
        schema = "kadoka.inference.transport-auth/1"
        for data in (
            None,
            {},
            {"mode": "session_bearer"},
            {"schema": schema},
            {"schema": schema[:-1] + "2", "mode": "session_bearer"},
            {"schema": schema, "mode": "anything"},
            {"schema": schema, "mode": ["session_bearer"]},
            {"schema": schema, "mode": "session_bearer", "token": "x"},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                TransportAuthPolicy.from_dict(data, DeploymentKind.BUNDLED_LOCAL)


# {
#   "責務": "logとtraceのredactionを確かめる",
#   "フィールド": {}
# }
class RedactionTest(unittest.TestCase):
    # {
    #   "責務": "試験用のtoken値を作る",
    #   "処理": ["実行時に発行する"],
    #   "引数": {},
    #   "戻り値": {"value": "token文字列"}
    # }
    def make_value(self) -> str:
        return SessionTokenManager().issue().reveal()

    # {
    #   "責務": "自由文の秘密を置き換えることを確かめる",
    #   "処理": ["Bearer・URL・代入・既知の値を調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_text_patterns(self) -> None:
        value = self.make_value()
        for text in (
            f"Authorization: Bearer {value}",
            f"BASIC {value}",
            f"Authorization: Token {value}",
            f"Cookie: a=1; b={value}",
            f"https://user:{value}@example.com/x",
            f"http://127.0.0.1/x?token={value}&a=1",
            f"api_key: {value}",
            f"X-Api-Key={value}",
            f'{{"session_token": "{value}"}}',
        ):
            with self.subTest(text=text[:20]):
                self.assertNotIn(value, redact_text(text))
        self.assertNotIn(value, redact_text(f"raw {value} end", secrets=(value,)))
        self.assertEqual(redact_text("max_tokens=10"), "max_tokens=10")

    # {
    #   "責務": "未知の認証方式でもAuthorizationの値全体が残らないことを確かめる",
    #   "処理": ["引用符・複数の値・折り返し・名前と値の組を調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_unknown_auth_scheme_is_fully_redacted(self) -> None:
        value = self.make_value()
        for text in (
            f"Authorization: Custom {value}",
            f'Authorization: Custom "{value}"',
            f'Authorization: Digest username="a", response="{value}"',
            f"Proxy-Authorization: Custom a {value}",
            f"{{'Authorization': 'Custom {value}'}}",
            f"Authorization: Custom\r\n  {value}",
            f"Cookie: a='1'; b={value}",
        ):
            with self.subTest(text=text[:30]):
                self.assertNotIn(value, redact_text(text))
        for pairs in (
            [("Authorization", f"Custom {value}")],
            (["x-api-key", value],),
            [(b"authorization", f"Custom {value}".encode())],
        ):
            with self.subTest(pairs=type(pairs).__name__):
                self.assertNotIn(value, repr(redact_value(pairs)))
        self.assertIn("next line", redact_text("Authorization: x\nnext line"))

    # {
    #   "責務": "構造化値を複製して置き換えることを確かめる",
    #   "処理": ["入れ子と循環と非秘密の値を調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_structured_values(self) -> None:
        value = self.make_value()
        source: dict[str, object] = {
            "Headers": {"AUTHORIZATION": value, "Cookie": value},
            "items": [{"sessionToken": value}, (f"Bearer {value}",)],
            "credentials_required": False,
            "max_tokens": 5,
            "note": value.encode(),
        }
        source["loop"] = source
        result = redact_value(source, secrets=(value,))
        self.assertNotIn(value, repr(result))
        self.assertEqual(result["credentials_required"], False)
        self.assertEqual(result["max_tokens"], 5)
        self.assertEqual(source["Headers"]["Cookie"], value)

    # {
    #   "責務": "log出力の本文・引数・例外から秘密が消えることを確かめる",
    #   "処理": ["handlerへfilterを付けて出力を読む"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_log_filter(self) -> None:
        value = self.make_value()
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(RedactingLogFilter(lambda: (value,)))
        logger = logging.Logger("transport-test")
        logger.addHandler(handler)
        logger.warning("header=%s", {"Authorization": f"Bearer {value}"})
        logger.warning("value %s", value)
        try:
            raise RuntimeError(value)
        except RuntimeError:
            logger.exception("failed")
        logger.warning("broken %d", value)
        output = stream.getvalue()
        self.assertNotIn(value, output)
        self.assertIn("RuntimeError", output)
        self.assertIn("<redaction failed>", output)


# {
#   "責務": "endpoint URLの検査を確かめる",
#   "フィールド": {}
# }
class EndpointTest(unittest.TestCase):
    # {
    #   "責務": "許すURLを確かめる",
    #   "処理": ["deploymentごとの正常例を調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_accepts(self) -> None:
        cases = {
            DeploymentKind.BUNDLED_LOCAL: (
                "http://127.0.0.1:8080",
                "HTTP://127.0.0.1/kadoka",
                "http://[::1]:65535",
            ),
            DeploymentKind.LOCAL_EXTERNAL: (
                "http://127.0.0.2:11434",
                "http://[0:0:0:0:0:0:0:1]/",
                "https://127.0.0.1",
                "https://LocalHost:8443",
            ),
            DeploymentKind.REMOTE_DIRECT: (
                "https://api.example.com/v1",
                "HTTPS://API.Example.COM:443",
                "https://[2001:db8::1]/v1",
                "https://192.168.1.10",
                "https://localhost.evil.example",
            ),
        }
        for kind, urls in cases.items():
            for url in urls:
                with self.subTest(kind=kind, url=url):
                    check_endpoint_url(url, kind)

    # {
    #   "責務": "どのdeploymentでも危険なURLを拒否することを確かめる",
    #   "処理": ["userinfo・文字・特殊address・数値表記・portを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_everywhere(self) -> None:
        urls = (
            "",
            "127.0.0.1:8080",
            "ftp://127.0.0.1",
            "http://",
            "http://:80",
            "http://@127.0.0.1",
            "http://:@127.0.0.1",
            "http://user:pw@127.0.0.1",
            "https://@api.example.com",
            "http://evil.example@127.0.0.1",
            "http://127.0.0.1@evil.example",
            "http://127.0.0.1\\@evil.example",
            "http://127.0.0.1\t",
            "http://127.0.0.1\n.evil.example",
            " https://api.example.com",
            "https://l\u043ecalhost",
            "http://127.0.0.%31",
            "http://[::1%251]",
            "http://[::ffff:127.0.0.1]",
            "https://[127.0.0.1]",
            "https://[::1].evil.example",
            "https://a[::1]",
            "http://0.0.0.0:8080",
            "https://0.0.0.0",
            "https://[::]",
            "https://224.0.0.1",
            "https://127.1",
            "https://2130706433",
            "https://0x7f000001",
            "https://0177.0.0.1",
            "https://0",
            "https://127.0.0.1.",
            "https://api..example.com",
            "http://127.0.0.1:0",
            "http://127.0.0.1:65536",
            "http://127.0.0.1:abc",
            "http://127.0.0.1:",
            "https://api.example.com/" + "a" * 3000,
        )
        for kind in DeploymentKind:
            for url in urls:
                with self.subTest(kind=kind, url=url[:60]):
                    with self.assertRaises(EndpointRejected):
                        check_endpoint_url(url, kind)
            with self.assertRaises(EndpointRejected):
                check_endpoint_url(None, kind)

    # {
    #   "責務": "平文HTTPと偽のloopback名を拒否することを確かめる",
    #   "処理": ["localhost系とremoteのhttpを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_plain_http_only_for_loopback_literal(self) -> None:
        for host in (
            "localhost",
            "LOCALHOST",
            "localhost.",
            "localhost.evil.example",
            "127.0.0.1.evil.example",
            "api.example.com",
            "192.168.1.10",
            "[2001:db8::1]",
        ):
            for kind in DeploymentKind:
                with self.subTest(kind=kind, host=host):
                    with self.assertRaises(EndpointRejected):
                        check_endpoint_url(f"http://{host}/", kind)

    # {
    #   "責務": "deploymentと矛盾する宛先を拒否することを確かめる",
    #   "処理": ["remoteのloopback、localの外部宛てを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_deployment_mismatch(self) -> None:
        cases = {
            DeploymentKind.REMOTE_DIRECT: (
                "http://127.0.0.1",
                "https://127.0.0.1",
                "https://[::1]",
                "https://localhost",
                "https://api.localhost",
            ),
            DeploymentKind.BUNDLED_LOCAL: (
                "https://127.0.0.1",
                "http://127.0.0.2",
            ),
            DeploymentKind.LOCAL_EXTERNAL: ("https://api.example.com",),
        }
        for kind, urls in cases.items():
            for url in urls:
                with self.subTest(kind=kind, url=url):
                    with self.assertRaises(EndpointRejected):
                        check_endpoint_url(url, kind)


if __name__ == "__main__":
    unittest.main()
