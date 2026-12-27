"""判断機のフォールバック連鎖と provider_api 登録の試験（設計書 issue-1027）。ネットワーク不要・決定論的。"""

import json
import sys
import unittest

from ai_game_player.bazaarlink_provider import (
    BAZAARLINK_DEFAULT_DATA_CLASSES,
    BazaarLinkConfig,
    BazaarLinkProvider,
    FALLBACK_ORDER,
    build_bazaarlink_registration,
)
from ai_game_player.bazaarlink_settings import BazaarLinkSettings
from ai_game_player.claude_cli_registration import (
    CLAUDE_REGISTRATION_ID,
    build_claude_cli_registration,
)
from ai_game_player.consent_store import ConsentStore
from ai_game_player.data_inventory import load_data_inventory
from ai_game_player.external_agent_registration import (
    AuthKind,
    DeploymentKind,
    ExternalAgentRegistration,
    ExternalAgentRegistry,
    ExternalAgentRequest,
    TransportKind,
)
from ai_game_player.judge_fallback import (
    BazaarLinkStage,
    ClaudeCliStage,
    JudgeFallbackChain,
    JudgeFallbackRequest,
    JudgeStageResult,
)
from ai_game_player.models import ActionDecision

KEY = "test-secret-key-12345"
HOST = "api.bazaarlink.ai"
NOW_MS = 1_000_000.0
CLS = "decision_context"
ALLOWED = ("a1", "a2")
INVENTORY = load_data_inventory()


# {
#   "責務": "OpenAI互換の応答本文を作る",
#   "処理": ["内容JSONをchoices形式に包む"],
#   "引数": {"content": "モデルが返す内容"},
#   "戻り値": {"body": "応答bytes"}
# }
def _ok_body(content) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"content": json.dumps(content)}}]}
    ).encode()


# {
#   "責務": "呼出しを数えるfake HTTPと、進められる時計",
#   "フィールド": {"calls": "呼出し一覧", "status": "返す状態", "time": "時計の値", "advance": "呼出しごとに進める秒"}
# }
class FakeNet:
    def __init__(self, status=200, body=None, raises=None, advance=0.0):
        self.calls = []
        self.status = status
        self.body = body if body is not None else _ok_body({"action_id": "a1"})
        self.raises = raises
        self.time = 100.0
        self.advance = advance

    # {
    #   "責務": "現在の時計の値を返す",
    #   "処理": ["保持している値を返す"],
    #   "引数": [],
    #   "戻り値": {"time": "秒"}
    # }
    def clock(self):
        return self.time

    def __call__(self, url, headers, body, timeout):
        self.calls.append((url, dict(headers), body, timeout))
        self.time += self.advance
        if self.raises:
            raise self.raises
        return self.status, self.body


# {
#   "責務": "Claude段の代わりの関数。決めたstatusを返し、呼出し回数を数える",
#   "フィールド": {"calls": "呼出し回数", "status": "返すstatus", "advance": "呼出しで進める時間", "net": "時計を持つFakeNet"}
# }
class FakeClaude:
    def __init__(self, net, status="ok", advance=0.0, raises=None):
        self.calls = 0
        self.status = status
        self.advance = advance
        self.net = net
        self.raises = raises

    def __call__(self, call):
        self.calls += 1
        self.net.time += self.advance
        if self.raises:
            raise self.raises
        decision = (
            ActionDecision("a2", "claude", "claude") if self.status == "ok" else None
        )
        return JudgeStageResult("claude_cli", self.status, decision)


# {
#   "責務": "同意・登録・fake部品が揃った連鎖を作る",
#   "処理": ["両段を登録しClaudeの事前確認を記録する", "設定とキーを渡す"],
#   "引数": {"grants": "同意の組", "claude_status": "Claude段のstatus", "active": "BazaarLinkが有効か", "env": "環境変数"},
#   "戻り値": {"parts": "(連鎖, net, claude, registry)"}
# }
def build(
    grants=None,
    claude_status="ok",
    active=True,
    env=None,
    net=None,
    claude_advance=0.0,
    claude_raises=None,
    claude_enabled=True,
):
    net = net or FakeNet()
    store = ConsentStore(lambda: {"grants": grants if grants is not None else []})
    registry = ExternalAgentRegistry(
        consent_lookup=store.is_granted_for_any_destination,
        policy_lookup=lambda c: INVENTORY.classes.get(c),
    )
    registry.register(build_claude_cli_registration(sys.executable, (CLS,)))
    registry.record_precheck(CLAUDE_REGISTRATION_ID, True, NOW_MS)
    registry.register(build_bazaarlink_registration((CLS,)))
    settings = BazaarLinkSettings(
        BazaarLinkConfig(enabled=active), billing_free_confirmed=active
    )
    provider = BazaarLinkProvider(
        settings.provider_config(),
        http_post=net,
        env={"BAZAARLINK_API_KEY": KEY} if env is None else env,
        clock=net.clock,
        log=lambda e: None,
    )
    claude = FakeClaude(net, claude_status, claude_advance, claude_raises)
    stages = [
        ClaudeCliStage(CLAUDE_REGISTRATION_ID, claude, enabled=lambda: claude_enabled),
        BazaarLinkStage(settings, provider),
    ]
    chain = JudgeFallbackChain(
        registry, store, stages, clock=net.clock, now_ms=lambda: NOW_MS
    )
    return chain, net, claude, registry


# decision_contextが内包し得る区分まで、宛先ごとに同意する（#226）
ONLY_CLAUDE = [
    {"data_class": name, "destination": "claude_cli"}
    for name in sorted(INVENTORY.effective_classes((CLS,)))
]
ONLY_BAZAAR = [{**grant, "destination": HOST} for grant in ONLY_CLAUDE]
BOTH = ONLY_CLAUDE + ONLY_BAZAAR


# {
#   "責務": "判断依頼を作る",
#   "処理": ["既定は区分decision_contextだけを送りたい依頼"],
#   "引数": {"net": "時計", "wanted": "送りたい区分", "extra": "追加で持つ要約の区分", "span": "期限までの秒"},
#   "戻り値": {"request": "JudgeFallbackRequest"}
# }
def req(net, wanted=(CLS,), extra=(), span=30.0, rid="r1"):
    summary = {c: {"text": "x"} for c in (CLS, *extra)}
    return JudgeFallbackRequest(rid, tuple(wanted), summary, ALLOWED, net.time + span)


# {
#   "責務": "provider_api登録と連鎖の挙動を検証する",
#   "フィールド": []
# }
class ProviderApiRegistrationTest(unittest.TestCase):
    def test_admit_provider_api_remote_direct(self):
        _, _, _, registry = build(grants=BOTH)
        decision = registry.admit(
            ExternalAgentRequest("q1", "bazaarlink", "decision", (CLS,), {"t": "x"}),
            NOW_MS,
        )
        self.assertTrue(decision.allowed, decision.reason_code)
        self.assertEqual(decision.runner_policy_args.argv, ())
        registry.release("q1", decision.lease_id)

    def test_admit_provider_api_requires_remote_direct(self):
        registration = build_bazaarlink_registration((CLS,))
        with self.assertRaises(ValueError):
            ExternalAgentRegistration(
                registration.registration_id,
                TransportKind.PROVIDER_API,
                registration.capabilities,
                registration.permission,
                auth_kind=AuthKind.ENV_VAR,
                auth_env_name="BAZAARLINK_API_KEY",
                deployment_kind=DeploymentKind.LOCAL,
            )
        with self.assertRaises(ValueError):
            ExternalAgentRegistration(
                registration.registration_id,
                TransportKind.CLI_EXEC,
                registration.capabilities,
                registration.permission,
                executable=sys.executable,
                deployment_kind=DeploymentKind.REMOTE_DIRECT,
            )

    def test_registration_env_name_only_never_value(self):
        registration = build_bazaarlink_registration((CLS,))
        for bad in ("sk-abcdef123", "lower_name", "has space", "", None):
            with self.assertRaises(ValueError, msg=str(bad)):
                ExternalAgentRegistration(
                    registration.registration_id,
                    TransportKind.PROVIDER_API,
                    registration.capabilities,
                    registration.permission,
                    auth_kind=AuthKind.ENV_VAR,
                    auth_env_name=bad,
                    deployment_kind=DeploymentKind.REMOTE_DIRECT,
                )
        with self.assertRaises(ValueError):
            ExternalAgentRegistration.from_dict(
                {**registration.to_dict(), "auth_env_name": "sk-abcdef123"}
            )
        # 往復しても値は持たず、名前だけ
        restored = ExternalAgentRegistration.from_dict(registration.to_dict())
        self.assertEqual(restored, registration)
        self.assertNotIn(KEY, json.dumps(registration.to_dict()))

    def test_registered_data_classes_are_remote_eligible(self):
        self.assertTrue(
            set(BAZAARLINK_DEFAULT_DATA_CLASSES) <= INVENTORY.remote_eligible_classes()
        )
        self.assertNotIn("knowledge", BAZAARLINK_DEFAULT_DATA_CLASSES)


# {
#   "責務": "連鎖の順序・遷移・同意・解放を検証する",
#   "フィールド": []
# }
class JudgeFallbackChainTest(unittest.TestCase):
    def test_default_disabled_no_admit_no_network(self):
        chain, net, claude, registry = build(
            grants=BOTH, active=False, claude_enabled=False
        )
        outcome = chain.run(req(net))
        self.assertIsNone(outcome.decision)
        self.assertEqual(outcome.final_stage, "demote")
        self.assertEqual(len(net.calls), 0)
        self.assertEqual(claude.calls, 0)
        self.assertEqual(registry._active, {})
        self.assertEqual(registry._calls, {})

    def test_chain_order_matches_fallback_order(self):
        chain, net, claude, _ = build(grants=BOTH, claude_status="claude_usage_limit")
        outcome = chain.run(req(net))
        self.assertEqual(
            [name for name, _ in outcome.trail],
            [n for n in FALLBACK_ORDER if n != "demote"],
        )
        self.assertEqual(outcome.final_stage, "bazaarlink")

    def test_claude_ok_skips_bazaarlink(self):
        chain, net, claude, _ = build(grants=BOTH)
        outcome = chain.run(req(net))
        self.assertEqual(outcome.final_stage, "claude_cli")
        self.assertEqual(outcome.decision.action_id, "a2")
        self.assertEqual(len(net.calls), 0)

    def test_claude_availability_failure_advances(self):
        for status in (
            "claude_not_authenticated",
            "claude_precheck_failed",
            "claude_usage_limit",
        ):
            chain, net, claude, _ = build(grants=BOTH, claude_status=status)
            outcome = chain.run(req(net))
            self.assertEqual(outcome.final_stage, "bazaarlink", status)
            self.assertEqual(outcome.decision.action_id, "a1")
            self.assertEqual(len(net.calls), 1)

    def test_claude_exception_advances_without_leaking(self):
        chain, net, claude, _ = build(
            grants=BOTH, claude_raises=RuntimeError(f"boom {KEY}")
        )
        outcome = chain.run(req(net))
        self.assertEqual(outcome.final_stage, "bazaarlink")
        self.assertNotIn(KEY, repr(outcome))

    def test_claude_timeout_and_invalid_demote_without_bazaarlink(self):
        for status in (
            "claude_timeout",
            "claude_invalid_response",
            "claude_admission_denied",
        ):
            chain, net, claude, _ = build(grants=BOTH, claude_status=status)
            outcome = chain.run(req(net))
            self.assertEqual(outcome.final_stage, "demote", status)
            self.assertEqual(len(net.calls), 0)

    def test_consent_denied_demotes_no_network(self):
        chain, net, claude, _ = build(grants=[])
        outcome = chain.run(req(net))
        self.assertEqual(outcome.final_stage, "demote")
        self.assertEqual(claude.calls, 0)
        self.assertEqual(len(net.calls), 0)
        self.assertEqual(outcome.trail, (("claude_cli", "claude_admission_denied"),))

    def test_consent_is_per_destination(self):
        chain, net, claude, _ = build(
            grants=ONLY_CLAUDE, claude_status="claude_usage_limit"
        )
        outcome = chain.run(req(net))
        self.assertEqual(outcome.final_stage, "demote")
        self.assertEqual(len(net.calls), 0)
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "no_consent"))

    def test_revoked_consent_blocks_next_chain_run(self):
        # 同意一覧を書き換えて撤回する（ConsentStore は問合せごとに読むので次の実行から効く）
        grants = list(BOTH)
        chain, net, claude, _ = build(grants=grants, claude_status="claude_usage_limit")
        first = chain.run(req(net))
        self.assertEqual(first.final_stage, "bazaarlink")
        self.assertEqual(len(net.calls), 1)

        # BazaarLink 宛先の同意だけを撤回し、Claude 宛先の同意は残す
        grants[:] = ONLY_CLAUDE
        second = chain.run(req(net))
        self.assertEqual(second.final_stage, "demote")
        self.assertEqual(second.trail[-1], ("bazaarlink", "no_consent"))
        # 撤回後の実行では通信が増えない
        self.assertEqual(len(net.calls), 1)
        self.assertEqual(claude.calls, 2)

    def test_fallback_destination_without_consent_is_not_sent(self):
        # Claude 段の宛先には同意があり、BazaarLink 段の宛先（HOST）には同意が無い
        chain, net, claude, _ = build(
            grants=ONLY_CLAUDE, claude_status="claude_not_authenticated"
        )
        outcome = chain.run(req(net))
        # 連鎖は Claude 段から BazaarLink 段へ進むが、宛先に同意が無いので送信しない
        self.assertEqual(
            [name for name, _ in outcome.trail],
            ["claude_cli", "bazaarlink"],
        )
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "no_consent"))
        self.assertEqual(outcome.final_stage, "demote")
        self.assertEqual(len(net.calls), 0)
        self.assertFalse(any(HOST in url for url, *_ in net.calls))

    def test_privacy_flag_derived_from_consent_only(self):
        seen = []
        net = FakeNet()
        chain, net, claude, _ = build(grants=ONLY_BAZAAR, net=net, claude_enabled=False)
        stage = chain._stages["bazaarlink"]
        original = stage._provider.choose

        def spy(summary, allowed, privacy, model=None, deadline=None):
            seen.append(privacy)
            return original(summary, allowed, privacy, model, deadline)

        stage._provider.choose = spy
        chain.run(req(net))
        self.assertEqual(
            seen, [{"remote_transmission_allowed": True, "data_classes": [CLS]}]
        )
        # 同意が無ければ接続口自体を呼ばない
        chain2, net2, _, _ = build(grants=[], claude_enabled=False)
        self.assertEqual(chain2.run(req(net2)).final_stage, "demote")
        self.assertEqual(len(net2.calls), 0)

    def test_judge_only_narrows_never_widens(self):
        # 同意は decision_context だけ。判断機が model_output も送りたがっても、送らない
        chain, net, claude, _ = build(grants=ONLY_BAZAAR, claude_enabled=False)
        outcome = chain.run(
            req(net, wanted=(CLS, "model_output"), extra=("model_output",))
        )
        self.assertEqual(outcome.final_stage, "bazaarlink")
        sent = json.loads(net.calls[0][2])["messages"][0]["content"]
        self.assertNotIn("model_output", json.loads(sent)["summary"])
        # 同意はあるが、判断機が希望しない区分は送らない（絞るだけ）
        both_classes = BOTH + [{"data_class": "model_output", "destination": HOST}]
        chain, net, _, _ = build(grants=both_classes, claude_enabled=False)
        chain.run(req(net, wanted=(CLS,), extra=("model_output",)))
        sent = json.loads(net.calls[0][2])["messages"][0]["content"]
        self.assertNotIn("model_output", json.loads(sent)["summary"])

    def test_billing_unconfirmed_means_no_call(self):
        net = FakeNet()
        chain, net, claude, _ = build(
            grants=BOTH, net=net, active=False, claude_enabled=False
        )
        self.assertEqual(chain.run(req(net)).final_stage, "demote")
        self.assertEqual(len(net.calls), 0)

    def test_no_key_demotes_and_releases(self):
        chain, net, claude, registry = build(
            grants=ONLY_BAZAAR, claude_enabled=False, env={}
        )
        outcome = chain.run(req(net))
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "no_key"))
        self.assertEqual(registry._active, {})

    def test_each_stage_called_at_most_once(self):
        net = FakeNet(status=429)
        chain, net, claude, _ = build(
            grants=BOTH, claude_status="claude_usage_limit", net=net
        )
        outcome = chain.run(req(net))
        self.assertEqual(claude.calls, 1)
        self.assertEqual(len(net.calls), 1)
        self.assertEqual(outcome.final_stage, "demote")
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "rate_limited"))

    def test_no_time_left_demotes(self):
        chain, net, claude, _ = build(
            grants=BOTH, claude_status="claude_usage_limit", claude_advance=30.0
        )
        outcome = chain.run(req(net, span=30.0))
        self.assertEqual(outcome.final_stage, "demote")
        self.assertEqual(len(net.calls), 0)
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "deadline_exceeded"))

    def test_late_response_discarded_in_chain(self):
        net = FakeNet(advance=50.0)
        chain, net, claude, _ = build(grants=ONLY_BAZAAR, claude_enabled=False, net=net)
        outcome = chain.run(req(net, span=30.0))
        self.assertIsNone(outcome.decision)
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "deadline_exceeded"))
        # 遅着のClaude応答も採用しない
        chain, net, claude, _ = build(grants=BOTH, claude_advance=50.0)
        outcome = chain.run(req(net, span=30.0))
        self.assertIsNone(outcome.decision)
        self.assertEqual(outcome.trail[0], ("claude_cli", "claude_timeout"))

    def test_lease_released_on_every_exit_path(self):
        cases = [
            dict(claude_status="ok"),
            dict(claude_status="claude_timeout"),
            dict(claude_status="claude_usage_limit"),
            dict(claude_raises=RuntimeError("x")),
            dict(
                claude_status="claude_usage_limit",
                net=FakeNet(raises=RuntimeError("x")),
            ),
            dict(claude_status="claude_usage_limit", net=FakeNet(advance=99.0)),
        ]
        for case in cases:
            chain, net, claude, registry = build(grants=BOTH, **case)
            chain.run(req(net, span=30.0))
            self.assertEqual(registry._active, {}, case)

    def test_paid_model_never_sent_and_free_header_present(self):
        chain, net, claude, _ = build(grants=ONLY_BAZAAR, claude_enabled=False)
        chain.run(req(net))
        url, headers, body, _ = net.calls[0]
        self.assertEqual(headers["X-Free-Fallback"], "false")
        self.assertTrue(url.startswith("https://api.bazaarlink.ai/v1/"))
        self.assertIn(json.loads(body)["model"], BazaarLinkConfig().model_allowlist)

    def test_key_and_body_never_in_log_or_trail(self):
        net = FakeNet(raises=RuntimeError(f"boom {KEY}"))
        chain, net, claude, _ = build(grants=ONLY_BAZAAR, claude_enabled=False, net=net)
        outcome = chain.run(req(net))
        self.assertNotIn(KEY, repr(outcome))
        self.assertEqual(outcome.trail[-1], ("bazaarlink", "transport_error"))

    def test_stage_names_validated(self):
        chain, net, claude, registry = build(grants=BOTH)
        stage = chain._stages["bazaarlink"]
        with self.assertRaises(ValueError):
            JudgeFallbackChain(registry, ConsentStore(lambda: {}), [stage, stage])


if __name__ == "__main__":
    unittest.main()
