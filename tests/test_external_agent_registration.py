"""外部Agentの登録・検問（Issue #568）の試験。fake登録だけを使い、実在のCLIやネットワークは使わない。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from ai_game_player.data_class_policy import DataClassPolicy
from ai_game_player.external_agent_registration import (
    AuthKind,
    ExternalAgentPermissionProfile,
    ExternalAgentRegistration,
    ExternalAgentRegistry,
    ExternalAgentRequest,
    TransportKind,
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

    def test_07_consent_missing(self) -> None:
        self.consent["ui_metadata"] = False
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

    def test_09_precheck_stale(self) -> None:
        self.assert_denied(make_request(), "precheck_stale", now=T0 + 600_001)
        self.assertTrue(self.registry.admit(make_request("r2"), T0 + 600_000).allowed)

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
        # timeout_s=10 の2倍 = 20秒の直前はまだ埋まっている
        self.assert_denied(make_request("b"), "concurrency_exceeded", now=T0 + 19_999)
        self.assertTrue(self.registry.admit(make_request("b"), T0 + 20_000).allowed)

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
            make_registration(argv_template=("--prompt={user}",))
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


if __name__ == "__main__":
    unittest.main()
