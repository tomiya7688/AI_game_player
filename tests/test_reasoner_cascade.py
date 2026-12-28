"""Reasoner Cascade Executorの試験（Issue #560）。

設計: doc/design/issue-560-cascade-executor.md
試験は注入した偽の段と偽の時計だけを使う。実モデル・ネットワーク・GPU・実時間には触れない。
実際のDecisionVerifierを通す試験も、既存のDecisionContextBuilderで組んだ文脈だけを使う。
"""

from __future__ import annotations

import unittest

from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.decision_provider_contract import DecisionContractError
from ai_game_player.decision_verifier import DecisionVerifier, ReliabilityStatus
from ai_game_player.models import ActionCandidate, ActionDecision, ScreenObservation
from ai_game_player.reasoner_cascade import (
    REASON_ADOPTED,
    REASON_CALL_LIMIT,
    REASON_CANCELLED,
    REASON_CLOCK_REGRESSED,
    REASON_DEADLINE,
    REASON_DEFERRED,
    REASON_NO_STAGE_ACCEPTED,
    REASON_NO_STAGES,
    REASON_PROVIDER_ERROR,
    REASON_VERIFIER_ERROR,
    CascadeBudget,
    CascadeOutcome,
    CascadeStage,
    run_cascade,
)
from ai_game_player.reasoner_tier import ReasonerTier


# {
#   "責務": "試験用の単調増加する時計。進め方を試験ごとに決められる",
#   "フィールド": {"now": "現在の時刻（ms）"}
# }
class FakeClock:
    # {
    #   "責務": "時刻を初期値で作る",
    #   "処理": ["現在時刻を0に設定する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.now = 0

    # {
    #   "責務": "時計を読む。呼び出し側が渡すcallableとして使う",
    #   "処理": ["現在時刻を返す"],
    #   "引数": [],
    #   "戻り値": ["現在時刻（ms）"]
    # }
    def __call__(self) -> int:
        return self.now

    # {
    #   "責務": "時刻を進める。段の呼出しの中で時間が経つ様子を作る",
    #   "処理": ["現在時刻に指定のmsを足す"],
    #   "引数": {"ms": "進める時間（ms）"},
    #   "戻り値": []
    # }
    def advance(self, ms: int) -> None:
        self.now += ms


# {
#   "責務": "段の呼出しと検査の記録を残す。試験の結果を決定論的に確かめるために使う",
#   "フィールド": {"calls": "呼ばれた段の識別の列", "remaining": "渡された残り時間の列"}
# }
class CallLog:
    # {
    #   "責務": "空の記録を作る",
    #   "処理": ["呼出し順の記録を空にする", "残り時間の記録を空にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.remaining: list[int] = []


# {
#   "責務": "決まった出力を返す段の関数を作り、呼出しを記録する",
#   "処理": ["呼ばれたら記録する", "時計を指定のmsだけ進める", "決まった出力を返す"],
#   "引数": {
#     "name": "段の識別",
#     "output": "返す出力",
#     "clock": "進める時計",
#     "cost_ms": "1回の呼出しで進める時間（ms）",
#     "log": "呼出しの記録"
#   },
#   "戻り値": ["残り時間を受けて出力を返す関数"]
# }
def make_invoke(name, output, clock, cost_ms, log):
    def invoke(remaining_ms: int):
        log.calls.append(name)
        log.remaining.append(remaining_ms)
        clock.advance(cost_ms)
        return output

    return invoke


# {
#   "責務": "出力に対する検査結果を決まった状態で返す関数を作る",
#   "処理": ["指定の状態を返す関数を作る"],
#   "引数": {"status": "返す検査の状態"},
#   "戻り値": ["出力を受けて検査の状態を返す関数"]
# }
def fixed_verdict(status):
    def verify(output):
        return status

    return verify


# {
#   "責務": "段を1件作る。試験ごとの記述を短くするための補助",
#   "処理": ["段の型に値を詰めて返す"],
#   "引数": {
#     "tier": "段のTier",
#     "name": "段の識別（model_id）",
#     "invoke": "呼出しの関数",
#     "verify": "検査の関数",
#     "estimated_p95_ms": "推定p95（ms）。無い時はNone"
#   },
#   "戻り値": ["CascadeStage"]
# }
def stage(tier, name, invoke, verify, estimated_p95_ms=None):
    return CascadeStage(
        tier=tier,
        model_id=name,
        invoke=invoke,
        verify=verify,
        estimated_p95_ms=estimated_p95_ms,
    )


# {
#   "責務": "三段（easy・medium・hard向け）の段の並びを、決まった時間の偽の段で作る",
#   "処理": ["tier0・tier1・tier2の段を作る", "各段の出力と検査の状態を指定する"],
#   "引数": {
#     "clock": "進める時計",
#     "log": "呼出しの記録",
#     "statuses": "tier0・tier1・tier2の検査の状態の順",
#     "cost_ms": "1段の呼出しで進める時間（ms）"
#   },
#   "戻り値": ["CascadeStageの一覧"]
# }
def three_stages(clock, log, statuses, cost_ms=10):
    names = ["cheap", "medium", "heavy"]
    tiers = [ReasonerTier.TIER0, ReasonerTier.TIER1, ReasonerTier.TIER2]
    return [
        stage(
            tiers[i],
            names[i],
            make_invoke(names[i], f"out-{names[i]}", clock, cost_ms, log),
            fixed_verdict(statuses[i]),
        )
        for i in range(3)
    ]


# {
#   "責務": "偽の段と偽の時計で実行器の採用・不採用・停止の規則を試験する",
#   "フィールド": {"budget": "各試験の既定の予算"}
# }
class ReasonerCascadeTest(unittest.TestCase):
    # {
    #   "責務": "各試験の時計・記録・予算を初期化する",
    #   "処理": ["偽の時計を作る", "呼出しの記録を作る", "予算を既定値で作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.log = CallLog()
        self.budget = CascadeBudget(deadline_ms=1000, max_calls=10)

    # {
    #   "責務": "共通の引数で実行器を呼ぶ",
    #   "処理": ["偽の時計・キャンセルなしを渡して実行する"],
    #   "引数": {"stages": "段の並び", "budget": "予算（省略時は既定値）"},
    #   "戻り値": ["実行結果"]
    # }
    def run_case(
        self, stages, budget=None, cancelled=lambda: False, fallback="fallback"
    ):
        return run_cascade(
            stages,
            budget or self.budget,
            clock=self.clock,
            is_cancelled=cancelled,
            fallback_output=fallback,
        )

    def test_easy_task_exits_at_cheapest_tier_without_calling_higher_tiers(self):
        stages = three_stages(
            self.clock, self.log, [ReliabilityStatus.TRUST, None, None]
        )

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.ADOPTED)
        self.assertEqual(result.tier, ReasonerTier.TIER0)
        self.assertEqual(result.model_id, "cheap")
        self.assertEqual(result.output, "out-cheap")
        self.assertEqual(result.reason_code, REASON_ADOPTED)
        self.assertTrue(result.early_exit)
        self.assertEqual(self.log.calls, ["cheap"])
        self.assertEqual(result.calls, 1)

    def test_medium_task_switches_to_next_provider_after_cheap_verify_fails(self):
        stages = three_stages(
            self.clock,
            self.log,
            [ReliabilityStatus.VERIFY, ReliabilityStatus.TRUST, None],
        )

        result = self.run_case(stages)

        self.assertEqual(result.tier, ReasonerTier.TIER1)
        self.assertEqual(result.model_id, "medium")
        self.assertEqual(self.log.calls, ["cheap", "medium"])
        self.assertEqual(result.reason_code, REASON_ADOPTED)
        self.assertTrue(result.early_exit)
        self.assertEqual(result.attempts[0].reason_code, "verify_verify")

    def test_hard_task_reaches_top_tier_and_has_no_early_exit(self):
        stages = three_stages(
            self.clock,
            self.log,
            [
                ReliabilityStatus.REJECT,
                ReliabilityStatus.CAUTION,
                ReliabilityStatus.TRUST,
            ],
        )

        result = self.run_case(stages)

        self.assertEqual(result.tier, ReasonerTier.TIER2)
        self.assertEqual(self.log.calls, ["cheap", "medium", "heavy"])
        self.assertFalse(result.early_exit)

    def test_caution_is_never_adopted_and_falls_back(self):
        stages = three_stages(
            self.clock,
            self.log,
            [
                ReliabilityStatus.CAUTION,
                ReliabilityStatus.CAUTION,
                ReliabilityStatus.CAUTION,
            ],
        )

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.output, "fallback")
        self.assertIsNone(result.tier)
        self.assertEqual(result.reason_code, REASON_NO_STAGE_ACCEPTED)
        self.assertEqual(
            [item.reason_code for item in result.attempts],
            ["verify_caution", "verify_caution", "verify_caution"],
        )

    def test_deadline_checked_before_each_call_stops_without_calling(self):
        # 最初の段が時間を使い切るので、次の段は呼ばれない。
        stages = three_stages(
            self.clock,
            self.log,
            [ReliabilityStatus.VERIFY, ReliabilityStatus.TRUST, None],
            cost_ms=1000,
        )

        result = self.run_case(stages, CascadeBudget(deadline_ms=1000, max_calls=10))

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_DEADLINE)
        self.assertEqual(self.log.calls, ["cheap"])

    def test_output_arriving_after_deadline_during_call_is_not_adopted(self):
        # 呼出しの中で期限を超えた。検査は合格する出力でも採用しない。
        verified = []

        def verify(output):
            verified.append(output)
            return ReliabilityStatus.TRUST

        stages = [
            stage(
                ReasonerTier.TIER0,
                "slow",
                make_invoke("slow", "late", self.clock, 2000, self.log),
                verify,
            )
        ]

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.output, "fallback")
        self.assertEqual(result.reason_code, REASON_DEADLINE)
        self.assertEqual(verified, [])

    def test_output_that_passes_verify_after_deadline_is_discarded(self):
        # 検査に入った時点では期限内だが、検査の中で期限を超えた。採用しない。
        def slow_verify(output):
            self.clock.advance(900)
            return ReliabilityStatus.TRUST

        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "ok", self.clock, 200, self.log),
                slow_verify,
            )
        ]

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_DEADLINE)
        self.assertEqual(result.output, "fallback")

    def test_heavy_stage_whose_estimate_exceeds_remaining_time_is_deferred(self):
        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "x", self.clock, 10, self.log),
                fixed_verdict(ReliabilityStatus.VERIFY),
            ),
            stage(
                ReasonerTier.TIER3,
                "heavy",
                make_invoke("heavy", "y", self.clock, 10, self.log),
                fixed_verdict(ReliabilityStatus.TRUST),
                estimated_p95_ms=5000,
            ),
        ]

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.DEFERRED)
        self.assertEqual(result.reason_code, REASON_DEFERRED)
        self.assertEqual(self.log.calls, ["cheap"])
        self.assertEqual(result.output, "fallback")

    def test_stage_within_estimate_is_called_with_remaining_budget(self):
        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "x", self.clock, 100, self.log),
                fixed_verdict(ReliabilityStatus.TRUST),
                estimated_p95_ms=500,
            )
        ]

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.ADOPTED)
        self.assertEqual(self.log.remaining, [1000])

    def test_cancel_before_first_call_stops_without_calling(self):
        stages = three_stages(
            self.clock, self.log, [ReliabilityStatus.TRUST, None, None]
        )

        result = self.run_case(stages, cancelled=lambda: True)

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_CANCELLED)
        self.assertEqual(self.log.calls, [])

    def test_cancel_during_call_discards_output(self):
        flags = {"cancel": False}

        def invoke(remaining_ms):
            self.log.calls.append("cheap")
            flags["cancel"] = True
            return "out"

        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                invoke,
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        result = self.run_case(stages, cancelled=lambda: flags["cancel"])

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_CANCELLED)
        self.assertEqual(result.output, "fallback")

    def test_call_limit_stops_before_next_stage(self):
        stages = three_stages(
            self.clock,
            self.log,
            [ReliabilityStatus.VERIFY, ReliabilityStatus.VERIFY, None],
        )

        result = self.run_case(stages, CascadeBudget(deadline_ms=1000, max_calls=1))

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_CALL_LIMIT)
        self.assertEqual(self.log.calls, ["cheap"])
        self.assertEqual(result.calls, 1)

    def test_provider_exception_moves_to_next_stage(self):
        def broken(remaining_ms):
            self.log.calls.append("broken")
            raise RuntimeError("provider failed")

        stages = [
            stage(
                ReasonerTier.TIER0,
                "broken",
                broken,
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
            stage(
                ReasonerTier.TIER1,
                "medium",
                make_invoke("medium", "ok", self.clock, 10, self.log),
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
        ]

        result = self.run_case(stages)

        self.assertEqual(result.model_id, "medium")
        self.assertEqual(result.attempts[0].reason_code, REASON_PROVIDER_ERROR)

    def test_base_exception_is_not_swallowed(self):
        def interrupted(remaining_ms):
            raise KeyboardInterrupt()

        stages = [
            stage(
                ReasonerTier.TIER0,
                "interrupted",
                interrupted,
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        with self.assertRaises(KeyboardInterrupt):
            self.run_case(stages)

    def test_verifier_exception_moves_to_next_stage(self):
        def broken_verify(output):
            raise ValueError("verifier failed")

        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "x", self.clock, 10, self.log),
                broken_verify,
            ),
            stage(
                ReasonerTier.TIER1,
                "medium",
                make_invoke("medium", "y", self.clock, 10, self.log),
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
        ]

        result = self.run_case(stages)

        self.assertEqual(result.model_id, "medium")
        self.assertEqual(result.attempts[0].reason_code, REASON_VERIFIER_ERROR)

    def test_verifier_returning_non_status_is_treated_as_error(self):
        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "x", self.clock, 10, self.log),
                lambda output: "TRUST",
            )
        ]

        result = self.run_case(stages)

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.attempts[0].reason_code, REASON_VERIFIER_ERROR)

    def test_clock_regression_stops_fail_closed(self):
        class BackwardsClock:
            def __init__(self):
                self.values = iter([100, 50, 50, 50])

            def __call__(self):
                return next(self.values)

        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "x", self.clock, 0, self.log),
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        result = run_cascade(
            stages,
            self.budget,
            clock=BackwardsClock(),
            is_cancelled=lambda: False,
            fallback_output="fallback",
        )

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_CLOCK_REGRESSED)

    def test_empty_stage_list_falls_back_with_reason(self):
        result = self.run_case([])

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_NO_STAGES)
        self.assertEqual(result.output, "fallback")

    def test_rejects_out_of_order_or_duplicate_tiers(self):
        log = self.log
        ordered_wrong = [
            stage(
                ReasonerTier.TIER2,
                "heavy",
                make_invoke("heavy", "x", self.clock, 1, log),
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
            stage(
                ReasonerTier.TIER1,
                "medium",
                make_invoke("medium", "y", self.clock, 1, log),
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
        ]
        duplicate = [
            stage(
                ReasonerTier.TIER1,
                "a",
                make_invoke("a", "x", self.clock, 1, log),
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
            stage(
                ReasonerTier.TIER1,
                "b",
                make_invoke("b", "y", self.clock, 1, log),
                fixed_verdict(ReliabilityStatus.TRUST),
            ),
        ]
        for stages in (ordered_wrong, duplicate):
            with self.subTest(stages=[s.model_id for s in stages]):
                with self.assertRaises(DecisionContractError):
                    self.run_case(stages)

    def test_rejects_invalid_budget(self):
        stages = three_stages(
            self.clock, self.log, [ReliabilityStatus.TRUST, None, None]
        )
        invalid_values = [
            {"deadline_ms": 0, "max_calls": 1},
            {"deadline_ms": 1000, "max_calls": 0},
            {"deadline_ms": True, "max_calls": 1},
            {"deadline_ms": 1000, "max_calls": 10_000},
        ]
        for values in invalid_values:
            with self.subTest(values=values):
                with self.assertRaises(DecisionContractError):
                    self.run_case(stages, CascadeBudget(**values))

    def test_rejects_invalid_stage_fields(self):
        with self.assertRaises(DecisionContractError):
            CascadeStage(
                tier="tier0",
                model_id="x",
                invoke=lambda ms: None,
                verify=fixed_verdict(ReliabilityStatus.TRUST),
                estimated_p95_ms=None,
            )
        with self.assertRaises(DecisionContractError):
            stage(
                ReasonerTier.TIER0,
                "",
                lambda ms: None,
                fixed_verdict(ReliabilityStatus.TRUST),
            )


# {
#   "責務": "読まれるたびに決まった時刻の列を返す時計。列の最後の値は以後繰り返す",
#   "フィールド": {"values": "返す時刻（ms）の列", "index": "次に返す位置"}
# }
class SequenceClock:
    # {
    #   "責務": "時刻の列と読んだ位置を初期化する",
    #   "処理": ["時刻の列を保持する", "位置を0にする"],
    #   "引数": {"values": "返す時刻（ms）の列"},
    #   "戻り値": []
    # }
    def __init__(self, values) -> None:
        self.values = list(values)
        self.index = 0

    # {
    #   "責務": "時計を1回読む。実行器の clock として使う",
    #   "処理": ["位置の時刻を返す（列の終わり以降は最後の値）", "位置を1つ進める"],
    #   "引数": [],
    #   "戻り値": ["時刻（ms）"]
    # }
    def __call__(self) -> int:
        value = self.values[min(self.index, len(self.values) - 1)]
        self.index += 1
        return value


# {
#   "責務": "時刻の読取の回数と、最終段の例外後の停止理由に関する試験を行う",
#   "フィールド": {"clock": "試験ごとの偽の時計（各試験で作る）"}
# }
class CascadeClockAndFinalStageTest(unittest.TestCase):
    # {
    #   "責務": "期限をまたぐ時刻の読取で、残り時間が負にならないことを試験する",
    #   "処理": ["読取列が期限をまたぐ偽の時計を作る", "1段の実行器を呼ぶ", "渡された残り時間と結果を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_remaining_budget_is_positive_when_deadline_passes_between_reads(self):
        received = []

        def invoke(remaining_ms):
            received.append(remaining_ms)
            return "x"

        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                invoke,
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=SequenceClock([0, 999, 1001]),
            is_cancelled=lambda: False,
            fallback_output="fallback",
        )

        self.assertEqual(received, [1])
        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_DEADLINE)
        self.assertEqual(result.output, "fallback")

    # {
    #   "責務": "採用の経過が、検査の後に判定した時刻と同じ値になることを試験する",
    #   "処理": ["採用される出力の検査を通す偽の時計を作る", "実行器を呼ぶ", "経過の値を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_adopted_elapsed_uses_the_same_reading_as_the_deadline_check(self):
        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                lambda ms: "x",
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=SequenceClock([0, 0, 0, 999]),
            is_cancelled=lambda: False,
            fallback_output="fallback",
        )

        self.assertEqual(result.outcome, CascadeOutcome.ADOPTED)
        self.assertEqual(result.elapsed_ms, 999)

    # {
    #   "責務": "検査の後に時刻が逆行した出力を採用しないことを試験する",
    #   "処理": ["検査の後に逆行する偽の時計を作る", "実行器を呼ぶ", "理由と採用の有無を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_clock_regression_after_verify_prevents_adoption(self):
        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                lambda ms: "x",
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=SequenceClock([100, 100, 100, 50]),
            is_cancelled=lambda: False,
            fallback_output="fallback",
        )

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.reason_code, REASON_CLOCK_REGRESSED)

    # {
    #   "責務": "最終段で例外が起き、同時にキャンセルされた時の最終理由を試験する",
    #   "処理": ["例外の前にキャンセルを立てる段を作る", "実行器を呼ぶ", "最終理由と試行の記録を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_final_stage_exception_with_cancel_reports_cancelled(self):
        flags = {"cancel": False}

        def broken(remaining_ms):
            flags["cancel"] = True
            raise RuntimeError("provider failed")

        stages = [
            stage(
                ReasonerTier.TIER0,
                "broken",
                broken,
                fixed_verdict(ReliabilityStatus.TRUST),
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=FakeClock(),
            is_cancelled=lambda: flags["cancel"],
            fallback_output="fallback",
        )

        self.assertEqual(result.reason_code, REASON_CANCELLED)
        self.assertEqual(result.attempts[0].reason_code, REASON_PROVIDER_ERROR)

    # {
    #   "責務": "最終段の検査で例外が起き、同時に期限を超えた時の最終理由を試験する",
    #   "処理": ["検査の中で時間を進めて例外にする段を作る", "実行器を呼ぶ", "最終理由と試行の記録を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_final_stage_verifier_exception_past_deadline_reports_deadline(self):
        clock = FakeClock()

        def slow_broken(output):
            clock.advance(1000)
            raise ValueError("verifier failed")

        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                make_invoke("cheap", "x", clock, 0, CallLog()),
                slow_broken,
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=clock,
            is_cancelled=lambda: False,
            fallback_output="fallback",
        )

        self.assertEqual(result.reason_code, REASON_DEADLINE)
        self.assertEqual(result.attempts[0].reason_code, REASON_VERIFIER_ERROR)


# {
#   "責務": "実際のDecisionVerifierを通して、文脈に合う出力だけが採用されることを試験する",
#   "フィールド": {"verifier": "実際の検査器"}
# }
class CascadeWithRealVerifierTest(unittest.TestCase):
    # {
    #   "責務": "実際のDecisionVerifierを通す文脈と候補を組み立てる",
    #   "処理": ["画面と候補を作る", "文脈を既存の組み立て器で作る", "実際の検査器を用意する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.verifier = DecisionVerifier()
        self.observation = ScreenObservation(
            "menu", 100, 80, features={"signature": "menu-v1"}
        )
        self.candidate = ActionCandidate("start", "wait", "Start", confidence=0.9)
        self.context = DecisionContextBuilder().build(
            self.observation, [self.candidate], [self.candidate]
        )

    # {
    #   "責務": "文脈に合う判断、または古い文脈を指す判断を作る",
    #   "処理": ["既定の判断の項目に指定の上書きを足す", "判断を作る"],
    #   "引数": {"snapshot_id": "判断が指す文脈の識別"},
    #   "戻り値": ["ActionDecision"]
    # }
    def decision(self, snapshot_id=None):
        return ActionDecision(
            action_id="start",
            reason="Start is the highest-rated allowed action",
            provider="test-provider",
            snapshot_id=snapshot_id or self.context.snapshot_id,
            screen_id="menu",
            state_signature="menu-v1",
        )

    # {
    #   "責務": "実際の検査器を、出力と文脈を束ねた段の検査関数に変換する",
    #   "処理": ["出力を実際の検査器へ渡す", "検査の状態だけを返す"],
    #   "引数": {"context": "検査に使う文脈"},
    #   "戻り値": ["出力を受けて検査の状態を返す関数"]
    # }
    def verify_with(self, context):
        def verify(output):
            return self.verifier.verify(output, context, self.observation).status

        return verify

    def test_grounded_decision_is_adopted_through_real_verifier(self):
        clock = FakeClock()
        stages = [
            stage(
                ReasonerTier.TIER0,
                "cheap",
                lambda remaining_ms: self.decision(),
                self.verify_with(self.context),
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=clock,
            is_cancelled=lambda: False,
            fallback_output=None,
        )

        self.assertEqual(result.outcome, CascadeOutcome.ADOPTED)
        self.assertEqual(result.output.action_id, "start")

    def test_stale_snapshot_decision_is_not_adopted(self):
        clock = FakeClock()
        stages = [
            stage(
                ReasonerTier.TIER0,
                "stale-hint",
                lambda remaining_ms: self.decision(snapshot_id="old-snapshot"),
                self.verify_with(self.context),
            )
        ]

        result = run_cascade(
            stages,
            CascadeBudget(deadline_ms=1000, max_calls=5),
            clock=clock,
            is_cancelled=lambda: False,
            fallback_output="fallback",
        )

        self.assertEqual(result.outcome, CascadeOutcome.FALLBACK)
        self.assertEqual(result.output, "fallback")
        self.assertNotEqual(result.attempts[0].reason_code, REASON_ADOPTED)


if __name__ == "__main__":
    unittest.main()
