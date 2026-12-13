"""外部Agentの登録・検問（Issue #568）の試験。fake登録だけを使い、実在のCLIやネットワークは使わない。"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player.data_class_policy import DataClassPolicy
from ai_game_player.external_agent_registration import (
    AuthKind,
    ExternalAgentPermissionProfile,
    ExternalAgentRegistration,
    ExternalAgentRegistry,
    ExternalAgentRequest,
    TransportKind,
    _looks_like_email,
)
from ai_game_player.external_agent_runner import RunnerPolicy

HOUR_MS = 3_600_000
T0 = 1_000_000.0


# {
#   "責務": "試験用のDataClassPolicyを作る",
#   "処理": ["remoteとsensitivityだけを変えた方針を返す"],
#   "引数": {"data_class": "区分ID", "remote": "never/opt_in", "sensitivity": "low/forbidden等"},
#   "戻り値": {"policy": "DataClassPolicy"}
# }
def make_policy(
    data_class: str, remote: str = "opt_in", sensitivity: str = "low"
) -> DataClassPolicy:
    return DataClassPolicy(
        data_class=data_class,
        sensitivity=sensitivity,
        default_persistence="never" if sensitivity == "forbidden" else "off",
        default_retention_ms=None,
        remote=remote,
        contains=(),
        owner_modules=("ai_game_player.external_agent_registration",),
        implemented=True,
        description="試験用",
    )


# {
#   "責務": "試験用の登録を作る（実行ファイルはsys.executable）",
#   "処理": ["既定値の上に上書き値を載せて構築する"],
#   "引数": {"overrides": "登録・Permissionの上書き値"},
#   "戻り値": {"registration": "ExternalAgentRegistration"}
# }
def make_registration(**overrides) -> ExternalAgentRegistration:
    permission = overrides.pop(
        "permission",
        ExternalAgentPermissionProfile(
            read_only=True,
            side_effects="none",
            data_classes=("ui_metadata", "trace"),
            session_policy="ephemeral",
            max_concurrency=1,
            max_calls_per_hour=3,
            timeout_s=10.0,
        ),
    )
    values = dict(
        registration_id="fake_agent",
        transport_kind=TransportKind.CLI_EXEC,
        executable=sys.executable,
        auth_kind=AuthKind.APP_ACCOUNT,
        capabilities=frozenset({"judge"}),
        argv_template=("-c", "print(1)"),
        env_allowlist=("PATH",),
        permission=permission,
    )
    values.update(overrides)
    return ExternalAgentRegistration(**values)


# {
#   "責務": "試験用の依頼を作る",
#   "処理": ["既定値の上に上書き値を載せて構築する"],
#   "引数": {"request_id": "依頼ID", "overrides": "上書き値"},
#   "戻り値": {"request": "ExternalAgentRequest"}
# }
def make_request(request_id: str = "r1", **overrides) -> ExternalAgentRequest:
    values = dict(
        request_id=request_id,
        registration_id="fake_agent",
        capability="judge",
        data_classes=("ui_metadata",),
        payload={"summary": "盤面の要約"},
    )
    values.update(overrides)
    return ExternalAgentRequest(**values)


# {
#   "責務": "同意・方針ありのレジストリと事前確認済みの登録を用意する基底試験クラス",
#   "フィールド": {}
# }
class RegistryTestCase(unittest.TestCase):
    # {
    #   "責務": "同意あり・方針ありのレジストリと、事前確認済みの登録を用意する",
    #   "処理": ["判定関数を差し込む", "fake登録とprecheckを記録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.consent = {"ui_metadata": True, "trace": True}
        self.policies = {
            "ui_metadata": make_policy("ui_metadata"),
            "trace": make_policy("trace"),
            "secret_class": make_policy("secret_class", "never", "forbidden"),
            "local_only": make_policy("local_only", remote="never"),
        }
        self.registry = ExternalAgentRegistry(
            consent_lookup=lambda c: self.consent.get(c, False),
            policy_lookup=self.policies.get,
            precheck_ttl_ms=600_000,
        )
        self.registry.register(make_registration())
        self.registry.record_precheck("fake_agent", True, T0, "login ok")

    # {
    #   "責務": "拒否コードを確認する補助",
    #   "処理": ["admitしてallowedとコードを確かめる"],
    #   "引数": {"request": "依頼", "code": "期待するコード", "now": "現在時刻ms"},
    #   "戻り値": []
    # }
    def assert_denied(self, request, code: str, now: float = T0) -> None:
        decision = self.registry.admit(request, now)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, code)
        self.assertIsNone(decision.runner_policy_args)


# {
#   "責務": "外部Agentの検問（admit）の判定結果が期待どおりになることを試験する",
#   "フィールド": {}
# }
class AdmissionTest(RegistryTestCase):
    def test_01_normal_admit(self) -> None:
        decision = self.registry.admit(make_request(), T0)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason_code, "ok")
        args = decision.runner_policy_args
        self.assertEqual(args.argv, (sys.executable, "-c", "print(1)"))
        self.assertEqual(args.env_allowlist, ("PATH",))
        self.assertEqual(args.timeout_s, 10.0)

    def test_02_unknown_registration(self) -> None:
        self.assert_denied(
            make_request(registration_id="nobody"), "unknown_registration"
        )

    def test_03_capability_not_registered(self) -> None:
        self.assert_denied(
            make_request(capability="write"), "capability_not_registered"
        )

    def test_04_transport_unsupported(self) -> None:
        self.registry.register(
            make_registration(
                registration_id="http_agent",
                transport_kind=TransportKind.LOCAL_HTTP,
                executable=None,
                endpoint="http://127.0.0.1:8080/x",
                argv_template=(),
            )
        )
        self.registry.record_precheck("http_agent", True, T0)
        self.assert_denied(
            make_request(registration_id="http_agent"), "transport_unsupported"
        )

    def test_05_data_class_not_declared(self) -> None:
        self.assert_denied(
            make_request(data_classes=("history",)), "data_class_not_declared"
        )

    def test_06_policy_problems(self) -> None:
        # 登録側の宣言に区分を足し、policy側の問題だけを見る
        self.registry.unregister("fake_agent")
        permission = ExternalAgentPermissionProfile(
            True,
            "none",
            ("ui_metadata", "unknown_class", "secret_class", "local_only"),
            "ephemeral",
        )
        self.registry.register(make_registration(permission=permission))
        self.registry.record_precheck("fake_agent", True, T0)
        for class_id, code in (
            ("unknown_class", "data_class_not_declared"),
            ("secret_class", "data_class_forbidden"),
            ("local_only", "remote_not_allowed"),
        ):
            self.consent[class_id] = True  # 同意があっても送らない
            self.assert_denied(make_request(data_classes=(class_id,)), code)

    # {
    #   "責務": "同意が無い区分があると、同意済みの区分と混ぜてもconsent_missingで拒否されることを確かめる",
    #   "処理": ["historyも宣言した登録を作る", "ui_metadataだけ同意を外す", "同意済みのhistoryと未同意のui_metadataを含む依頼を拒否させる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_07_consent_missing(self) -> None:
        self.registry.unregister("fake_agent")
        permission = ExternalAgentPermissionProfile(
            True, "none", ("ui_metadata", "trace", "history"), "ephemeral"
        )
        self.registry.register(make_registration(permission=permission))
        self.registry.record_precheck("fake_agent", True, T0)
        self.policies["history"] = make_policy("history")
        self.consent["history"] = True
        self.consent["ui_metadata"] = False
        self.assert_denied(
            make_request(data_classes=("history", "ui_metadata")), "consent_missing"
        )
        self.assert_denied(make_request(), "consent_missing")

    def test_08_precheck_unconfirmed(self) -> None:
        self.registry.register(make_registration(registration_id="fresh"))
        self.assert_denied(
            make_request(registration_id="fresh"), "precheck_unconfirmed"
        )
        self.registry.record_precheck("fresh", False, T0, "not logged in")
        self.assert_denied(
            make_request(registration_id="fresh"), "precheck_unconfirmed"
        )

    # {
    #   "責務": "事前確認の期限切れがprecheck_staleで拒否され、同時実行枠が埋まっている場合と区別できることを確かめる",
    #   "処理": ["期限ちょうどは通り、1ms超過は拒否されることを確かめる", "timeout_sの長い登録で枠を先に埋める", "枠が埋まっていることをconcurrency_exceededで確認する", "期限切れがprecheck_staleになることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_09_precheck_stale(self) -> None:
        self.assert_denied(make_request(), "precheck_stale", now=T0 + 600_001)
        self.assertTrue(self.registry.admit(make_request("r2"), T0 + 600_000).allowed)
        # 枠が埋まった状態で期限切れを判定する（自動解放が期限切れより後になるよう長いtimeoutにする）
        self.registry.unregister("fake_agent")
        permission = ExternalAgentPermissionProfile(
            True, "none", ("ui_metadata", "trace"), "ephemeral", timeout_s=600.0
        )
        self.registry.register(make_registration(permission=permission))
        self.registry.record_precheck("fake_agent", True, T0)
        self.assertTrue(self.registry.admit(make_request("a"), T0).allowed)
        self.assert_denied(make_request("b"), "concurrency_exceeded", now=T0 + 100)
        self.assert_denied(make_request("b"), "precheck_stale", now=T0 + 600_001)

    def test_10_concurrency(self) -> None:
        self.assertTrue(self.registry.admit(make_request("a"), T0).allowed)
        self.assert_denied(make_request("b"), "concurrency_exceeded")
        self.registry.release("a")
        self.registry.release("a")  # 二重解放は何もしない
        self.assertTrue(self.registry.admit(make_request("b"), T0).allowed)

    def test_11_rate_limit(self) -> None:
        for i in range(3):
            self.assertTrue(self.registry.admit(make_request(f"c{i}"), T0 + i).allowed)
            self.registry.release(f"c{i}")
        self.assert_denied(make_request("c3"), "rate_limited", now=T0 + 10)
        # 窓の外へ出ると通る（事前確認は鮮度内に更新する）
        later = T0 + HOUR_MS + 5
        self.registry.record_precheck("fake_agent", True, later)
        self.assertTrue(self.registry.admit(make_request("c4"), later).allowed)

    def test_11b_window_is_bounded(self) -> None:
        for i in range(20):
            self.registry.admit(make_request(f"w{i}"), T0 + i)
            self.registry.release(f"w{i}")
        self.assertLessEqual(len(self.registry._calls["fake_agent"]), 3)

    def test_12_payload_rejected(self) -> None:
        for payload in (
            {"note": "連絡は someone@example.com まで"},
            {"raw": b"\x89PNG"},
            {"nested": [{"deep": bytearray(b"x")}]},
            {"screenshot": "abc"},
            {"fn": object()},
        ):
            self.assert_denied(make_request(payload=payload), "payload_rejected")

    def test_13_auto_release(self) -> None:
        self.assertTrue(self.registry.admit(make_request("a"), T0).allowed)
        # timeout_s=10 の2倍 + Runnerの停止待ち5秒 = 25秒の直前はまだ埋まっている
        self.assert_denied(make_request("b"), "concurrency_exceeded", now=T0 + 24_999)
        self.assertTrue(self.registry.admit(make_request("b"), T0 + 25_000).allowed)

    def test_17_order(self) -> None:
        # 未登録 + capability違反 + payload違反 → 未登録が先
        bad = make_request(
            registration_id="nobody",
            capability="write",
            payload={"raw": b"x"},
        )
        self.assert_denied(bad, "unknown_registration")
        # capability違反 + 区分未宣言 + payload違反 → capabilityが先
        bad = make_request(
            capability="write", data_classes=("history",), payload={"raw": b"x"}
        )
        self.assert_denied(bad, "capability_not_registered")
        # 区分未宣言 + payload違反 + 同意なし → 区分未宣言が先
        self.consent["ui_metadata"] = False
        bad = make_request(data_classes=("history",), payload={"raw": b"x"})
        self.assert_denied(bad, "data_class_not_declared")
        # 同意なし + payload違反 → 同意なしが先
        self.assert_denied(make_request(payload={"raw": b"x"}), "consent_missing")
        # payload違反 + precheck古い → payloadが先
        self.consent["ui_metadata"] = True
        self.assert_denied(
            make_request(payload={"raw": b"x"}), "payload_rejected", now=T0 + 10**9
        )
        # precheck古い + 同時実行 → precheckが先
        self.assert_denied(make_request(), "precheck_stale", now=T0 + 10**9)

    def test_disabled_registration(self) -> None:
        self.registry.set_enabled("fake_agent", False)
        self.assert_denied(make_request(), "registration_disabled")
        self.registry.set_enabled("fake_agent", True)
        self.assertTrue(self.registry.admit(make_request(), T0).allowed)

    def test_duplicate_register_and_unregister(self) -> None:
        with self.assertRaises(ValueError):
            self.registry.register(make_registration())
        self.assertTrue(self.registry.unregister("fake_agent"))
        self.registry.register(make_registration())


# {
#   "責務": "get_registrationが未登録・登録済み・解除後で正しく返すことを試験する",
#   "フィールド": {}
# }
class GetRegistrationTest(RegistryTestCase):
    # {
    #   "責務": "未登録はNone、登録済みは同じ登録、unregister後はNoneを確かめる",
    #   "処理": ["未登録IDを引く", "登録済みIDを引く", "解除して引く"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_get_registration(self) -> None:
        self.assertIsNone(self.registry.get_registration("unknown"))
        found = self.registry.get_registration("fake_agent")
        self.assertIsNotNone(found)
        self.assertEqual(found.registration_id, "fake_agent")
        self.assertTrue(self.registry.unregister("fake_agent"))
        self.assertIsNone(self.registry.get_registration("fake_agent"))


# {
#   "責務": "事前確認のdetailが文字列以外でも例外にならないことを試験する",
#   "フィールド": {}
# }
class PrecheckDetailTest(RegistryTestCase):
    # {
    #   "責務": "事前確認のdetailが文字列以外でも例外にならず、ok判定が変わらないことを確かめる",
    #   "処理": ["int・Noneのdetailを記録する", "記録で例外が出ないことを確かめる", "admitの判定がokのままか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_19_non_string_detail(self) -> None:
        for i, detail in enumerate((12345, None)):
            self.registry.record_precheck("fake_agent", True, T0, detail)
            request_id = f"d{i}"
            decision = self.registry.admit(make_request(request_id), T0 + i)
            self.assertTrue(decision.allowed)
            self.assertEqual(decision.reason_code, "ok")
            # 同時実行枠を戻す（次の判定が concurrency_exceeded にならないように）
            self.registry.release(request_id)


# {
#   "責務": "登録とリクエストの契約違反（不正な値）が拒否されることを試験する",
#   "フィールド": {}
# }
class ContractValidationTest(unittest.TestCase):
    def test_14_registration_rejections(self) -> None:
        with self.assertRaises(ValueError):
            ExternalAgentPermissionProfile(False, "none", ("trace",), "ephemeral")
        with self.assertRaises(ValueError):
            ExternalAgentPermissionProfile(True, "write", ("trace",), "ephemeral")
        with self.assertRaises(ValueError):
            ExternalAgentPermissionProfile(True, "none", ("trace",), "persistent")
        with self.assertRaises(ValueError):
            ExternalAgentPermissionProfile(True, "none", (), "ephemeral")
        with self.assertRaises(ValueError):
            make_registration(argv_template=("sk-abcdef",))
        with self.assertRaises(ValueError):
            make_registration(auth_kind="local_token_ref")
        with self.assertRaises(ValueError):
            make_registration(env_allowlist=("ANTHROPIC_API_KEY",))
        with self.assertRaises(ValueError):
            make_registration(executable="relative/claude")
        with self.assertRaises(ValueError):
            make_registration(modalities=frozenset({"text", "image"}))
        with self.assertRaises(ValueError):
            make_registration(
                transport_kind=TransportKind.LOCAL_HTTP,
                executable=None,
                argv_template=(),
                endpoint="http://example.com/x",
            )

    # {
    #   "責務": "固定のJSONを含む引数が登録でき、検問後もそのまま渡ることを確かめる",
    #   "処理": ["{を含む固定JSON引数で登録する", "依頼のpayloadに{を含めてもadmitが引数へ展開しないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_14a_fixed_json_argv(self) -> None:
        schema = '{"type":"object","properties":{"x":{"type":"string"}}}'
        registration = make_registration(argv_template=("--json-schema", schema))
        self.assertEqual(registration.argv_template[1], schema)
        registry = ExternalAgentRegistry(lambda c: True, lambda c: make_policy(c))
        registry.register(registration)
        registry.record_precheck("fake_agent", True, T0)
        decision = registry.admit(make_request(payload={"note": "{summary}"}), T0)
        self.assertTrue(decision.allowed)
        self.assertEqual(
            decision.runner_policy_args.argv,
            (sys.executable, "--json-schema", schema),
        )

    # {
    #   "責務": "provenanceが文字列でない時、TypeErrorでなくValueErrorになることを確かめる",
    #   "処理": ["コンストラクタとfrom_dictの両方へ配列などを渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_14d_provenance_not_string(self) -> None:
        for bad in ([], {}, 1, None):
            with self.assertRaises(ValueError):
                make_registration(provenance=bad)
            data = make_registration().to_dict()
            data["provenance"] = bad
            with self.assertRaises(ValueError):
                ExternalAgentRegistration.from_dict(data)

    # {
    #   "責務": "local_httpのendpointのポートが不正・範囲外ならValueError、省略と範囲内は通ることを確かめる",
    #   "処理": ["不正・範囲外のポートを拒否する", "ポート省略と範囲内を通す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_14e_endpoint_port(self) -> None:
        def build(endpoint: str) -> ExternalAgentRegistration:
            return make_registration(
                transport_kind=TransportKind.LOCAL_HTTP,
                executable=None,
                argv_template=(),
                endpoint=endpoint,
            )

        for bad in (
            "http://localhost:notaport/x",
            "http://localhost:99999/x",
            "http://localhost:0/x",
            "http://127.0.0.1:-1/x",
        ):
            with self.assertRaises(ValueError):
                build(bad)
        build("http://localhost/x")
        build("http://localhost:8080/x")

    # {
    #   "責務": "capabilities・modalitiesの要素が文字列でない時、from_dictがTypeErrorでなくValueErrorになることを確かめる",
    #   "処理": ["配列やdictを要素にした入力を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_15b_from_dict_non_string_items(self) -> None:
        data = make_registration().to_dict()
        for key in ("capabilities", "modalities"):
            for bad in ([[]], [{}], [1], [None]):
                with self.assertRaises(ValueError):
                    ExternalAgentRegistration.from_dict({**data, key: bad})

    # {
    #   "責務": "env_allowlistの名前が環境変数名の形式に合わない時、ValueErrorになることを確かめる",
    #   "処理": ["数字始まり・記号入りの名前を渡す", "ValueErrorになることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_14b_env_allowlist_format(self) -> None:
        for name in ("1PATH", "BAD-NAME", "PATH=x", "A B"):
            with self.assertRaises(ValueError):
                make_registration(env_allowlist=(name,))

    # {
    #   "責務": "env_allowlistに重複した名前があると、ValueErrorになることを確かめる",
    #   "処理": ["同じ名前を2回含む許可リストを渡す", "ValueErrorになることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_14c_env_allowlist_duplicate(self) -> None:
        with self.assertRaises(ValueError):
            make_registration(env_allowlist=("PATH", "PATH"))

    def test_15_from_dict_keys(self) -> None:
        data = make_registration().to_dict()
        self.assertEqual(ExternalAgentRegistration.from_dict(data), make_registration())
        with self.assertRaises(ValueError):
            ExternalAgentRegistration.from_dict({**data, "extra": 1})
        missing = dict(data)
        del missing["capabilities"]
        with self.assertRaises(ValueError):
            ExternalAgentRegistration.from_dict(missing)
        with self.assertRaises(ValueError):
            ExternalAgentRegistration.from_dict({**data, "api_key": "x"})
        with self.assertRaises(ValueError):
            ExternalAgentRegistration.from_dict({**data, "executable": "sk-abc"})

    def test_request_validation(self) -> None:
        with self.assertRaises(ValueError):
            make_request(request_id="bad id!")
        with self.assertRaises(ValueError):
            make_request(data_classes=())


# {
#   "責務": "capabilitiesの応答と、データ区分方針に基づく扱いが正しいことを試験する",
#   "フィールド": {}
# }
class CapabilitiesAndPolicyTest(RegistryTestCase):
    def test_16_capabilities(self) -> None:
        got = self.registry.capabilities("fake_agent", T0)
        self.assertEqual(got.capabilities, frozenset({"judge"}))
        self.assertEqual(got.modalities, frozenset({"text", "json"}))
        stale = self.registry.capabilities("fake_agent", T0 + 600_001)
        self.assertFalse(stale.capabilities)
        self.assertFalse(self.registry.capabilities("nobody", T0).capabilities)
        self.registry.register(make_registration(registration_id="fresh"))
        self.assertFalse(self.registry.capabilities("fresh", T0).capabilities)

    def test_18_runner_policy_from_args(self) -> None:
        decision = self.registry.admit(make_request(), T0)
        args = decision.runner_policy_args
        policy = RunnerPolicy(
            argv=args.argv,
            cwd=Path.cwd(),
            env_allowlist=args.env_allowlist,
            timeout_s=args.timeout_s,
        )
        self.assertEqual(policy.argv[0], sys.executable)


# {
#   "責務": "レビュー指摘への負例（payloadの固定・検査の上限・世代・時計・例外・画像・実行ファイル・lease）を試験する",
#   "フィールド": {}
# }
class ReviewHardeningTest(RegistryTestCase):
    # {
    #   "責務": "依頼の生成後に元のpayloadを変えても、検問と送信の内容が変わらないことを確かめる",
    #   "処理": ["入れ子のdict・list・setを含むpayloadで依頼を作る", "元のオブジェクトを書き換える", "依頼の中身が不変のままか、書換えが拒否されるかを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_20_payload_snapshot(self) -> None:
        inner = {"items": ["a"], "tags": {"x"}}
        payload = {"outer": inner, "list": [inner]}
        request = make_request(payload=payload)
        inner["items"].append("someone@example.com")
        inner["new"] = b"\x00"
        payload["extra"] = 1
        self.assertEqual(set(request.payload), {"outer", "list"})
        self.assertEqual(request.payload["outer"]["items"], ("a",))
        self.assertEqual(request.payload["outer"]["tags"], frozenset({"x"}))
        self.assertNotIn("new", request.payload["outer"])
        with self.assertRaises(TypeError):
            request.payload["x"] = 1  # type: ignore[index]
        self.assertTrue(self.registry.admit(request, T0).allowed)

    # {
    #   "責務": "深すぎる・多すぎるpayloadが、依頼の生成では例外にならず検問でpayload_rejectedになることを確かめる",
    #   "処理": ["深さ9の入れ子を作る", "10000ノードを超える配列と辞書を作る", "巨大なキューを作らず拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_21_payload_limits(self) -> None:
        deep: object = "x"
        for _ in range(9):
            deep = {"k": deep}
        self.assert_denied(make_request(payload={"d": deep}), "payload_rejected")
        self.assert_denied(
            make_request("r2", payload={"l": [None] * 100_001}), "payload_rejected"
        )
        self.assert_denied(
            make_request("r3", payload={f"k{i}": 1 for i in range(10_001)}),
            "payload_rejected",
        )
        # 上限内（ルートを含めて10000ノード）は通る
        self.assertTrue(
            self.registry.admit(
                make_request("r4", payload={"l": [None] * 9_998}), T0
            ).allowed
        )

    # {
    #   "責務": "子要素をキューへ積む前に上限を確認し、大きなキューを作らないことを確かめる",
    #   "処理": ["dequeのextend・appendの最大長を記録する偽物を差し込む", "巨大配列を検査する", "キューが上限を超えて育たないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_22_queue_not_grown(self) -> None:
        import ai_game_player.external_agent_registration as module

        peak = [0]

        class TrackingDeque(module.deque):  # type: ignore[name-defined, misc]
            def extend(self, items) -> None:
                super().extend(items)
                peak[0] = max(peak[0], len(self))

        with mock.patch.object(module, "deque", TrackingDeque):
            self.assertFalse(module._payload_is_clean({"l": [None] * 100_001}, False))
        self.assertLessEqual(peak[0], module.MAX_PAYLOAD_NODES)

    # {
    #   "責務": "メール様判定が@の無い巨大文字列で正規表現を使わず線形時間で終わり、従来の検出も保つことを確かめる",
    #   "処理": ["20000文字のaが短時間で終わる", "@だけを連ねた病的な入力も短時間で終わる", "メール様の正例と反例を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_23_email_detection_linear(self) -> None:
        start = time.perf_counter()
        self.assertFalse(_looks_like_email("a" * 20_000))
        self.assertFalse(_looks_like_email("a" * 20_000 + "@"))
        self.assertFalse(_looks_like_email("a@" * 10_000))
        self.assertLess(time.perf_counter() - start, 0.5)
        for text in ("x a@b.co y", "a@b.c", "連絡先: me@example.com。"):
            self.assertTrue(_looks_like_email(text), text)
        for text in ("a@b", "@b.c", "a@.c", "a@b.", "a @b.c", "a@@b.c", "abc"):
            self.assertFalse(_looks_like_email(text), text)

    # {
    #   "責務": "確認の開始後に登録が差し替わっても、古い世代の確認が新しい登録を有効にしないことを確かめる",
    #   "処理": ["確認開始時に世代を控える", "unregister→再登録する", "古い世代の確認がFalseで記録されず、新登録がprecheck_unconfirmedのままか確かめる", "世代を省略した記録は従来どおり通る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_24_precheck_revision(self) -> None:
        old_revision = self.registry.registration_revision("fake_agent")
        self.assertIsNotNone(old_revision)
        self.assertTrue(
            self.registry.record_precheck("fake_agent", True, T0, revision=old_revision)
        )
        self.registry.unregister("fake_agent")
        self.assertIsNone(self.registry.registration_revision("fake_agent"))
        self.assertFalse(
            self.registry.record_precheck("fake_agent", True, T0, revision=old_revision)
        )
        self.registry.register(make_registration())
        self.assertNotEqual(
            self.registry.registration_revision("fake_agent"), old_revision
        )
        self.assertFalse(
            self.registry.record_precheck("fake_agent", True, T0, revision=old_revision)
        )
        self.assert_denied(make_request(), "precheck_unconfirmed")
        self.assertTrue(self.registry.record_precheck("fake_agent", True, T0))
        self.assertTrue(self.registry.admit(make_request(), T0).allowed)

    # {
    #   "責務": "NaN・infの時刻を、記録ではValueError、検問ではprecheck_stale、能力問合せでは空として扱うことを確かめる",
    #   "処理": ["record_precheckへ非有限の時刻を渡す", "admitとcapabilitiesへ非有限のnowを渡す", "枠と窓が壊れないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_25_non_finite_clock(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                self.registry.record_precheck("fake_agent", True, bad)
            self.assert_denied(make_request(), "precheck_stale", now=bad)
            self.assertFalse(self.registry.capabilities("fake_agent", bad).capabilities)
        # 時計が不正でも、既存の実行中の枠は消えない
        self.assertTrue(self.registry.admit(make_request("a"), T0).allowed)
        self.assert_denied(make_request("b"), "precheck_stale", now=float("inf"))
        self.assert_denied(make_request("b"), "concurrency_exceeded", now=T0 + 1)

    # {
    #   "責務": "時刻が逆順に記録されても、期限切れの記録が窓に残らないことを確かめる",
    #   "処理": ["新しい時刻のあとに古い時刻を記録する", "古い方だけが窓から出る時刻へ進める", "窓の件数と上限判定が正しいことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_26_window_purge_reverse_order(self) -> None:
        self.assertTrue(self.registry.admit(make_request("a"), T0 + 500_000).allowed)
        self.registry.release("a")
        self.assertTrue(self.registry.admit(make_request("b"), T0).allowed)
        self.registry.release("b")
        self.assertEqual(list(self.registry._calls["fake_agent"]), [T0 + 500_000, T0])
        later = T0 + HOUR_MS + 1
        self.registry.record_precheck("fake_agent", True, later)
        self.assertTrue(self.registry.admit(make_request("c"), later).allowed)
        self.assertEqual(len(self.registry._calls["fake_agent"]), 2)
        self.registry.release("c")
        # 先頭だけの掃除なら窓が2件のまま残り、ここでrate_limitedになってしまう
        self.assertTrue(self.registry.admit(make_request("d"), later).allowed)
        self.registry.release("d")
        self.assert_denied(make_request("e"), "rate_limited", now=later)

    # {
    #   "責務": "consent_lookup・policy_lookupが例外を出しても、例外にせず拒否コードで返すことを確かめる",
    #   "処理": ["同意関数がOSErrorを出す依頼を拒否させる", "方針関数がOSErrorを出す依頼を拒否させる", "枠を消費しないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_27_lookup_exceptions(self) -> None:
        def broken(_class_id: str):
            raise OSError("読めません")

        registry = ExternalAgentRegistry(broken, self.policies.get)
        registry.register(make_registration())
        registry.record_precheck("fake_agent", True, T0)
        decision = registry.admit(make_request(), T0)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "consent_missing")
        registry = ExternalAgentRegistry(lambda c: True, broken)
        registry.register(make_registration())
        registry.record_precheck("fake_agent", True, T0)
        decision = registry.admit(make_request(), T0)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason_code, "data_class_not_declared")
        self.assertFalse(registry._active)
        self.assertFalse(registry._calls.get("fake_agent"))

    # {
    #   "責務": "画像キーが、依頼が画像区分を宣言し検査を通った時だけ許されることを確かめる",
    #   "処理": ["登録だけが画像区分を宣言する場合を拒否させる", "依頼も画像区分を宣言する場合を通す", "画像区分の同意が無ければ拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_28_image_key_needs_request_declaration(self) -> None:
        self.registry.unregister("fake_agent")
        permission = ExternalAgentPermissionProfile(
            True, "none", ("ui_metadata", "screenshot_summary"), "ephemeral"
        )
        self.registry.register(
            make_registration(
                permission=permission, modalities=frozenset({"text", "image"})
            )
        )
        self.registry.record_precheck("fake_agent", True, T0)
        self.policies["screenshot_summary"] = make_policy("screenshot_summary")
        self.consent["screenshot_summary"] = True
        payload = {"screenshot": "要約"}
        self.assert_denied(make_request(payload=payload), "payload_rejected")
        self.assertTrue(
            self.registry.admit(
                make_request(
                    "r2",
                    data_classes=("ui_metadata", "screenshot_summary"),
                    payload=payload,
                ),
                T0,
            ).allowed
        )
        self.registry.release("r2")
        self.consent["screenshot_summary"] = False
        self.assert_denied(
            make_request(
                "r3",
                data_classes=("ui_metadata", "screenshot_summary"),
                payload=payload,
            ),
            "consent_missing",
        )

    # {
    #   "責務": "実行ファイルが存在しない登録を、枠と窓を記録せずexecutable_missingで拒否することを確かめる",
    #   "処理": ["存在しない絶対パスで登録する", "admitが拒否することを確かめる", "実行中の記録と窓が空のままか確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_29_executable_missing(self) -> None:
        missing = str(Path(sys.executable).parent / "no_such_agent_binary_568")
        self.registry.register(
            make_registration(registration_id="ghost", executable=missing)
        )
        self.registry.record_precheck("ghost", True, T0)
        self.assert_denied(make_request(registration_id="ghost"), "executable_missing")
        self.assertFalse(self.registry._active)
        self.assertFalse(self.registry._calls.get("ghost"))
        # ディレクトリは通常のファイルではない
        self.registry.register(
            make_registration(
                registration_id="adir", executable=str(Path(sys.executable).parent)
            )
        )
        self.registry.record_precheck("adir", True, T0)
        self.assert_denied(make_request(registration_id="adir"), "executable_missing")

    # {
    #   "責務": "遅れたreleaseが、同じrequest_idの新しい枠を消さないことを確かめる",
    #   "処理": ["Aが許可され自動解放される", "Bが同じrequest_idで許可される", "Aのlease_idでreleaseしてもBの枠が残る", "Bのlease_idなら解放される"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_30_lease_binding(self) -> None:
        a = self.registry.admit(make_request("r1"), T0)
        self.assertTrue(a.allowed)
        self.assertTrue(a.lease_id)
        b = self.registry.admit(make_request("r1"), T0 + 25_000)
        self.assertTrue(b.allowed)
        self.assertNotEqual(a.lease_id, b.lease_id)
        self.registry.release("r1", a.lease_id)
        self.assert_denied(make_request("r2"), "concurrency_exceeded", now=T0 + 25_001)
        self.registry.release("r1", b.lease_id)
        self.assertTrue(self.registry.admit(make_request("r2"), T0 + 25_002).allowed)
        # 拒否にlease_idは付かない
        self.assertIsNone(self.registry.admit(make_request("r3"), T0 + 25_003).lease_id)

    # {
    #   "責務": "releaseで呼出し回数の窓が戻らないことを確かめる",
    #   "処理": ["上限回数まで許可とreleaseを繰り返す", "release済みでもrate_limitedになることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_31_release_keeps_rate_window(self) -> None:
        for i in range(3):
            decision = self.registry.admit(make_request(f"s{i}"), T0 + i)
            self.registry.release(f"s{i}", decision.lease_id)
        self.assert_denied(make_request("s3"), "rate_limited", now=T0 + 10)


if __name__ == "__main__":
    unittest.main()
