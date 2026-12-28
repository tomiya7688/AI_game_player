import dataclasses
import math
import unittest

from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.decision_reliability import ReliabilityResult, ReliabilityStatus
from ai_game_player.decision_sampling import (
    DecisionSampler,
    SampleOutcome,
    SamplingLimits,
    StopReason,
)
from ai_game_player.decision_verifier import DecisionVerifier
from ai_game_player.models import ActionCandidate, ActionDecision, ScreenObservation


# {
#   "責務": "テストで使う時計を手で進め、経過時間を決定論的にする",
#   "フィールド": {"now": "現在時刻（ミリ秒）"}
# }
class FakeClock:
    def __init__(self):
        self.now = 0.0

    # {
    #   "責務": "現在時刻を返す",
    #   "処理": ["保持している時刻を返す"],
    #   "引数": [],
    #   "戻り値": {"now": "現在時刻（ミリ秒）"}
    # }
    def __call__(self):
        return self.now

    # {
    #   "責務": "時刻を指定量だけ進める",
    #   "処理": ["保持している時刻へ加算する"],
    #   "引数": {"ms": "進める量（ミリ秒）"},
    #   "戻り値": []
    # }
    def advance(self, ms):
        self.now += ms


# {
#   "責務": "取消し信号とaction epochを試験中に切り替えられるようにする",
#   "フィールド": {"signal": "現在の取消し信号", "epoch": "現在のaction epoch"}
# }
class Controls:
    def __init__(self):
        self.signal = None
        self.epoch = 1

    # {
    #   "責務": "現在の取消し信号を返す",
    #   "処理": ["保持している信号を返す"],
    #   "引数": [],
    #   "戻り値": {"signal": "None・stop・rearm・timeoutのいずれか"}
    # }
    def cancel(self):
        return self.signal

    # {
    #   "責務": "現在のaction epochを返す",
    #   "処理": ["保持している値を返す"],
    #   "引数": [],
    #   "戻り値": {"epoch": "action epoch"}
    # }
    def read_epoch(self):
        return self.epoch


# {
#   "責務": "決定論的なサンプリング試験を、同じ画面・候補・時計の初期状態で実行する",
#   "フィールド": {"verifier": "実DecisionVerifier", "observation": "試験用の画面", "start": "許可候補の開始操作", "quit": "拒否確認用の候補", "context": "判断文脈", "clock": "手動の時計", "controls": "取消し信号とepoch"}
# }
class DecisionSamplingTest(unittest.TestCase):
    # {
    #   "責務": "各試験の前に共通の入力を作り直し、試験同士の状態を混ぜない",
    #   "処理": ["実Verifierと画面・候補・判断文脈を作る", "時計と取消し制御を初期化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        self.verifier = DecisionVerifier()
        self.observation = ScreenObservation(
            "menu", 100, 80, features={"signature": "menu-v1"}
        )
        self.start = ActionCandidate("start", "wait", "Start", confidence=0.9)
        self.quit = ActionCandidate("quit", "wait", "Quit", confidence=0.4)
        self.context = DecisionContextBuilder().build(
            self.observation,
            [self.start, self.quit],
            [self.start, self.quit],
        )
        self.clock = FakeClock()
        self.controls = Controls()

    # {
    #   "責務": "同じsnapshotに結び付いた正常な判断出力を作り、必要な項目だけ差し替える",
    #   "処理": ["既定の正常な項目を作る", "指定された項目で上書きする"],
    #   "引数": {"overrides": "差し替える項目"},
    #   "戻り値": {"decision": "ActionDecision"}
    # }
    def decision(self, **overrides):
        fields = {
            "action_id": "start",
            "reason": "Start is the highest-rated allowed action",
            "provider": "test-provider",
            "snapshot_id": self.context.snapshot_id,
            "screen_id": "menu",
            "state_signature": "menu-v1",
        }
        fields.update(overrides)
        return ActionDecision(**fields)

    # {
    #   "責務": "試験用の上限値を作る",
    #   "処理": ["既定の上限で SamplingLimits を作る"],
    #   "引数": {"samples": "呼出し回数", "total": "経過時間の上限", "retained": "保持件数"},
    #   "戻り値": {"limits": "上限値"}
    # }
    def limits(self, samples=3, total=1000.0, retained=16):
        return SamplingLimits(samples, total, retained)

    # {
    #   "責務": "注入先を揃えたDecisionSamplerを作る",
    #   "処理": ["共通の文脈・画面・時計・制御を渡す"],
    #   "引数": {"provider": "判断元のcallable", "limits": "上限値", "verifier": "検査器"},
    #   "戻り値": {"sampler": "DecisionSampler"}
    # }
    def sampler(self, provider, *, limits=None, verifier=None):
        return DecisionSampler(
            context=self.context,
            provider=provider,
            verifier=verifier or self.verifier,
            observation=self.observation,
            limits=limits or self.limits(),
            clock=self.clock,
            cancel=self.controls.cancel,
            epoch=self.controls.read_epoch,
        )

    def test_collects_requested_samples_from_same_snapshot(self):
        seen = []

        def provider(context, index):
            seen.append((context.snapshot_id, index))
            return self.decision()

        result = self.sampler(provider).run()

        self.assertIs(result.stop_reason, StopReason.COMPLETED)
        self.assertEqual(result.calls_made, 3)
        self.assertEqual(
            seen,
            [
                (self.context.snapshot_id, 0),
                (self.context.snapshot_id, 1),
                (self.context.snapshot_id, 2),
            ],
        )
        self.assertEqual(len(result.aggregation_input()), 3)
        self.assertTrue(all(r.status == "TRUST" for r in result.records))
        self.assertEqual(result.to_dict()["schema"], "decision_sampling/v1")

    def test_rejects_outside_stale_and_contradicting_samples(self):
        outputs = [
            self.decision(action_id="unknown"),
            self.decision(snapshot_id="previous-snapshot"),
            self.decision(reason="Do not select Start because it is not appropriate"),
        ]
        result = self.sampler(
            lambda context, index: outputs[index], limits=self.limits(3)
        ).run()

        self.assertEqual(
            [r.outcome for r in result.records], [SampleOutcome.REJECTED] * 3
        )
        codes = [set(r.reason_codes) for r in result.records]
        self.assertIn("allowed_candidate_grounding", codes[0])
        self.assertIn("snapshot_reference", codes[1])
        self.assertIn("reason_action_consistency", codes[2])
        self.assertEqual(result.aggregation_input(), ())

    def test_stop_before_call_never_calls_provider(self):
        calls = []
        self.controls.signal = "stop"

        result = self.sampler(
            lambda context, index: calls.append(index) or self.decision()
        ).run()

        self.assertEqual(calls, [])
        self.assertIs(result.stop_reason, StopReason.STOP)
        self.assertEqual(result.calls_made, 0)
        self.assertEqual(result.aggregation_input(), ())

    def test_stop_during_call_discards_that_sample_and_earlier_samples(self):
        def provider(context, index):
            if index == 1:
                self.controls.signal = "stop"
            return self.decision()

        result = self.sampler(provider).run()

        self.assertIs(result.stop_reason, StopReason.STOP)
        self.assertEqual(result.calls_made, 2)
        self.assertEqual(result.records[-1].outcome, SampleOutcome.DISCARDED)
        self.assertEqual(result.aggregation_input(), ())

    def test_timeout_by_clock_during_call_discards_sample(self):
        def provider(context, index):
            self.clock.advance(400)
            return self.decision()

        result = self.sampler(provider, limits=self.limits(3, total=300.0)).run()

        self.assertIs(result.stop_reason, StopReason.TIMEOUT)
        self.assertEqual(result.calls_made, 1)
        self.assertEqual(result.records[0].outcome, SampleOutcome.DISCARDED)
        self.assertEqual(result.aggregation_input(), ())

    def test_rearm_and_timeout_signals_map_to_their_reasons(self):
        for signal, expected in (
            ("rearm", StopReason.REARM),
            ("timeout", StopReason.TIMEOUT),
        ):
            with self.subTest(signal=signal):
                self.controls.signal = signal
                result = self.sampler(lambda c, i: self.decision()).run()
                self.assertIs(result.stop_reason, expected)
                self.assertEqual(result.calls_made, 0)

    def test_epoch_change_during_call_discards_partial_run(self):
        def provider(context, index):
            if index == 1:
                self.controls.epoch = 2
            return self.decision()

        result = self.sampler(provider).run()

        self.assertIs(result.stop_reason, StopReason.EPOCH_CHANGED)
        self.assertEqual(result.records[0].outcome, SampleOutcome.ACCEPTED)
        self.assertEqual(result.records[1].outcome, SampleOutcome.DISCARDED)
        self.assertEqual(result.aggregation_input(), ())

    def test_retention_limit_stops_before_next_call(self):
        calls = []

        def provider(context, index):
            calls.append(index)
            return self.decision()

        result = self.sampler(provider, limits=self.limits(3, retained=1)).run()

        self.assertIs(result.stop_reason, StopReason.RETENTION_LIMIT)
        self.assertEqual(calls, [0])
        self.assertEqual(len(result.records), 1)

    def test_provider_exception_is_recorded_and_sampling_continues(self):
        def provider(context, index):
            if index == 0:
                raise RuntimeError("secret detail must not be stored")
            return self.decision()

        result = self.sampler(provider, limits=self.limits(2)).run()

        self.assertIs(result.stop_reason, StopReason.COMPLETED)
        self.assertEqual(result.records[0].outcome, SampleOutcome.REJECTED)
        self.assertEqual(
            result.records[0].reason_codes, ("provider_error", "RuntimeError")
        )
        self.assertNotIn("secret", repr(result))
        self.assertEqual(len(result.aggregation_input()), 1)

    def test_invalid_limits_are_rejected(self):
        bad_cases = [
            (0, 100.0, 4),
            (17, 100.0, 4),
            (True, 100.0, 4),
            (2, 0.0, 4),
            (2, math.nan, 4),
            (2, 60001.0, 4),
            (2, True, 4),
            (2, 100.0, 0),
        ]
        for samples, total, retained in bad_cases:
            with self.subTest(samples=samples, total=total, retained=retained):
                with self.assertRaises(ValueError):
                    SamplingLimits(samples, total, retained)

    def test_empty_allowed_set_is_rejected_at_construction(self):
        empty_context = dataclasses.replace(self.context, allowed_action_ids=())
        with self.assertRaises(ValueError):
            DecisionSampler(
                context=empty_context,
                provider=lambda c, i: self.decision(),
                verifier=self.verifier,
                observation=self.observation,
                limits=self.limits(),
                clock=self.clock,
                cancel=self.controls.cancel,
                epoch=self.controls.read_epoch,
            )

    def test_unknown_cancel_signal_is_rejected(self):
        self.controls.signal = "pause"
        with self.assertRaises(ValueError):
            self.sampler(lambda c, i: self.decision()).run()

    def test_single_sample_matches_direct_verification(self):
        output = self.decision()
        direct = self.verifier.verify(output, self.context, self.observation)

        result = self.sampler(lambda c, i: output, limits=self.limits(1)).run()

        self.assertEqual(result.records[0].status, direct.status.value)
        self.assertEqual(result.records[0].action_id, direct.action_id)

    def test_high_self_confidence_does_not_bypass_reject(self):
        output = {
            "action_id": "unknown",
            "reason": "certain",
            "provider": "test-provider",
            "confidence": 0.99,
        }
        result = self.sampler(lambda c, i: output, limits=self.limits(1)).run()

        self.assertEqual(result.records[0].outcome, SampleOutcome.REJECTED)
        self.assertEqual(result.aggregation_input(), ())

    def test_caution_and_verify_samples_are_kept_with_status(self):
        class FixedVerifier:
            def __init__(self, status):
                self.status = status

            def verify(self, output, context, observation, **kwargs):
                return ReliabilityResult(
                    "id", self.status, context.snapshot_id, "start", "p", ()
                )

        for status in (ReliabilityStatus.CAUTION, ReliabilityStatus.VERIFY):
            with self.subTest(status=status):
                result = self.sampler(
                    lambda c, i: self.decision(),
                    limits=self.limits(1),
                    verifier=FixedVerifier(status),
                ).run()
                self.assertEqual(result.records[0].outcome, SampleOutcome.ACCEPTED)
                self.assertEqual(result.records[0].status, status.value)

    def test_timeout_during_verification_discards_sample_not_completed(self):
        # 固定時計で、検査にだけ時間がかかる場合も完了として採用しないことを確かめる。
        clock = self.clock
        inner = self.verifier

        class SlowVerifier:
            def verify(self, output, context, observation, **kwargs):
                clock.advance(400)
                return inner.verify(output, context, observation, **kwargs)

        result = self.sampler(
            lambda c, i: self.decision(),
            limits=self.limits(1, total=300.0),
            verifier=SlowVerifier(),
        ).run()

        self.assertIs(result.stop_reason, StopReason.TIMEOUT)
        self.assertEqual(result.records[0].outcome, SampleOutcome.DISCARDED)
        self.assertEqual(result.aggregation_input(), ())

    def test_timeout_exactly_at_limit_is_not_completed(self):
        # 経過時間が上限と等しい時点で打ち切る（>=）ことを、固定時計で確かめる。
        def provider(context, index):
            self.clock.advance(300)
            return self.decision()

        result = self.sampler(provider, limits=self.limits(1, total=300.0)).run()

        self.assertIs(result.stop_reason, StopReason.TIMEOUT)
        self.assertEqual(result.aggregation_input(), ())

    def test_completed_run_within_budget_keeps_samples(self):
        # 上限より十分短い固定時計では、全sampleが採用されることを確かめる。
        def provider(context, index):
            self.clock.advance(10)
            return self.decision()

        result = self.sampler(provider, limits=self.limits(2, total=300.0)).run()

        self.assertIs(result.stop_reason, StopReason.COMPLETED)
        self.assertEqual(len(result.aggregation_input()), 2)


if __name__ == "__main__":
    unittest.main()
