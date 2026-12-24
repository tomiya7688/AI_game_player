"""Issue #384 の Condition List Core の試験。実時間・ネットワーク・ファイルに依存しない。"""

import json
import unittest

from ai_game_player.condition_list_evaluator import (
    ConditionState,
    SessionSignals,
    evaluate_condition_list,
)
from ai_game_player.condition_list_model import (
    ConditionAction,
    ConditionList,
    ConditionListError,
    MatchResult,
    parse_condition_list,
)


# {
#   {
#     "責務": "試験用の規則のオブジェクトを作る",
#     "引数": [
#       "rule_id: 規則の識別子",
#       "when: 条件",
#       "then: 行動（既定 COMPLETE）",
#       "extra: 任意項目"
#     ],
#     "戻り値": "規則の辞書"
#   }
# }
def _rule(rule_id, when, then="COMPLETE", **extra):
    """試験用の規則のオブジェクトを作る。"""
    rule = {"rule_id": rule_id, "when": when, "then": then}
    rule.update(extra)
    return rule


# {
#   {
#     "責務": "試験用のcondition listのJSON文字列を作る",
#     "引数": [
#       "rules: 規則の辞書の並び"
#     ],
#     "戻り値": "schema_version 1 の JSON 文字列"
#   }
# }
def _document(*rules):
    """試験用の condition list のJSON文字列を作る。"""
    return json.dumps({"schema_version": 1, "rules": list(rules)}, ensure_ascii=False)


EXTERNAL = {"kind": "matcher", "matcher_id": "ending", "deterministic": False}
DETERMINISTIC = {"kind": "matcher", "matcher_id": "ending", "deterministic": True}


# {
#   {
#     "責務": "読込（parse_condition_list）の正常系と異常系を確認する試験群",
#     "戻り値": "[]"
#   }
# }
class ParseTest(unittest.TestCase):
    # {
    #   {
    #     "責務": "正しいlistが入力順で読め、既定値が入ることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_valid_list_keeps_order_and_defaults(self):
        result = parse_condition_list(
            _document(
                _rule("exit", {"kind": "process_exited"}),
                _rule("restart", {"kind": "window_lost"}, then="RESTART_APP"),
            )
        )
        self.assertIsInstance(result, ConditionList)
        self.assertEqual([rule.rule_id for rule in result.rules], ["exit", "restart"])
        self.assertEqual(result.rules[0].priority, 500)
        self.assertTrue(result.rules[0].enabled)
        self.assertEqual(result.rules[1].then, ConditionAction.RESTART_APP)

    # {
    #   {
    #     "責務": "4種類の行動がすべて受理されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_all_actions_are_accepted(self):
        rules = [
            _rule(f"r{index}", {"kind": "manual_completion"}, then=action)
            for index, action in enumerate(
                ["COMPLETE", "STOP", "RESTART_SESSION", "RESTART_APP"]
            )
        ]
        result = parse_condition_list(_document(*rules))
        self.assertEqual(
            [rule.then for rule in result.rules],
            [
                ConditionAction.COMPLETE,
                ConditionAction.STOP,
                ConditionAction.RESTART_SESSION,
                ConditionAction.RESTART_APP,
            ],
        )

    # {
    #   {
    #     "責務": "誤りを全件まとめて報告することを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_problems_are_all_reported_at_once(self):
        with self.assertRaises(ConditionListError) as caught:
            parse_condition_list(
                _document(
                    _rule("a", {"kind": "unknown_kind"}),
                    _rule("b", {"kind": "process_exited"}, then="EXPLODE"),
                    _rule("c", {"kind": "process_exited"}),
                    _rule("c", {"kind": "process_exited"}),
                )
            )
        problems = " ".join(caught.exception.problems)
        self.assertIn("未知の条件種別", problems)
        self.assertIn("未知の行動", problems)
        self.assertIn("重複", problems)

    # {
    #   {
    #     "責務": "不正な入力がすべて拒否されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_fail_loud_cases(self):
        cases = {
            "not json": "{",
            "duplicate key": '{"schema_version": 1, "schema_version": 1, "rules": []}',
            "unknown version": '{"schema_version": 2, "rules": []}',
            "unknown top key": '{"schema_version": 1, "rules": [], "extra": 1}',
            "bool version": '{"schema_version": true, "rules": []}',
            "rules not list": '{"schema_version": 1, "rules": {}}',
            "unknown rule key": _document(
                _rule("a", {"kind": "process_exited"}, unexpected=1)
            ),
            "unknown when key": _document(
                _rule("a", {"kind": "process_exited", "extra": 1})
            ),
            "nan seconds": _document(
                _rule("a", {"kind": "elapsed_at_least", "seconds": float("nan")})
            ),
            "bool priority": _document(
                _rule("a", {"kind": "process_exited"}, priority=True)
            ),
        }
        for name, text in cases.items():
            with self.subTest(name=name), self.assertRaises(ConditionListError):
                parse_condition_list(text)

    # {
    #   {
    #     "責務": "入力サイズと規則数の上限を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_input_size_and_rule_count_limits(self):
        with self.assertRaises(ConditionListError):
            parse_condition_list(" " * 65537)
        too_many = _document(
            *[_rule(f"r{index}", {"kind": "process_exited"}) for index in range(65)]
        )
        with self.assertRaises(ConditionListError):
            parse_condition_list(too_many)
        at_limit = _document(
            *[_rule(f"r{index}", {"kind": "process_exited"}) for index in range(64)]
        )
        self.assertEqual(len(parse_condition_list(at_limit).rules), 64)


# {
#   責務: [RobustnessTest: 巨大な整数・深い入れ子・UTF-8のバイト上限・規則内の問題の収集を確認する試験群]
#   フィールド: []
# }
class RobustnessTest(unittest.TestCase):
    # {
    #   責務: [test_huge_integers_are_validation_errors_not_exceptions: 桁の多い整数が例外でなくConditionListErrorになることを確認する]
    #   処理: 400桁の整数を経過秒数・確信度・冷却秒数へ入れ、いずれも ConditionListError になることを確認する。
    #   引数: []
    #   戻り値: []
    # }
    def test_huge_integers_are_validation_errors_not_exceptions(self):
        huge = int("9" * 400)
        cases = [
            {"kind": "elapsed_at_least", "seconds": huge},
        ]
        for when in cases:
            with self.subTest(when=when):
                with self.assertRaises(ConditionListError):
                    parse_condition_list(_document(_rule("a", when)))
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(_rule("a", EXTERNAL, then="STOP", min_confidence=huge))
            )
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(_rule("a", {"kind": "process_exited"}, cooldown_seconds=huge))
            )

    # {
    #   責務: [test_deep_nesting_is_a_validation_error: 深すぎる入れ子のJSONがConditionListErrorになることを確認する]
    #   処理: 2000段の配列を含む入力を読み込み、ConditionListError になることを確認する。
    #   引数: []
    #   戻り値: []
    # }
    def test_deep_nesting_is_a_validation_error(self):
        text = '{"schema_version": 1, "rules": ' + "[" * 2000 + "]" * 2000 + "}"
        with self.assertRaises(ConditionListError):
            parse_condition_list(text)

    # {
    #   責務: [test_size_limit_counts_utf8_bytes: 上限をUTF-8のバイト数で数えることを確認する]
    #   処理: 文字数は上限以内でも、UTF-8で上限を超える入力を拒否し、ASCIIの同じ文字数の入力は受理されることを確認する。
    #   引数: []
    #   戻り値: []
    # }
    def test_size_limit_counts_utf8_bytes(self):
        base = _document(_rule("a", {"kind": "process_exited"}, display_name="名" * 80))
        padded = base + " " * (65536 - len(base))
        self.assertEqual(len(padded), 65536)
        self.assertGreater(len(padded.encode("utf-8")), 65536)
        with self.assertRaises(ConditionListError):
            parse_condition_list(padded)
        ascii_base = _document(
            _rule("a", {"kind": "process_exited"}, display_name="a" * 80)
        )
        ascii_padded = ascii_base + " " * (65536 - len(ascii_base))
        self.assertEqual(len(parse_condition_list(ascii_padded).rules), 1)

    # {
    #   責務: [test_all_independent_problems_in_one_rule_are_collected: 1つの規則内の独立した問題を全件集めることを確認する]
    #   処理: 未知の行動と未知の条件種別と不正な優先度を同じ規則に入れ、3件すべてが報告されることを確認する。
    #   引数: []
    #   戻り値: []
    # }
    def test_all_independent_problems_in_one_rule_are_collected(self):
        with self.assertRaises(ConditionListError) as caught:
            parse_condition_list(
                _document(
                    _rule(
                        "a",
                        {"kind": "unknown_kind"},
                        then="EXPLODE",
                        priority=5000,
                    )
                )
            )
        problems = " ".join(caught.exception.problems)
        self.assertIn("未知の条件種別", problems)
        self.assertIn("未知の行動", problems)
        self.assertIn("priority", problems)


# {
#   {
#     "責務": "各上限の境界値（上限ちょうどは通り、1超えは拒否）を確認する試験群",
#     "戻り値": "[]"
#   }
# }
class LimitBoundaryTest(unittest.TestCase):
    # {
    #   {
    #     "責務": "1項目の上限ちょうどは通り、1超えは拒否されることを確認する",
    #     "引数": [
    #       "field: 確認する項目名",
    #       "accepted: 通るべき値",
    #       "rejected: 拒否されるべき値",
    #       "when: 条件（省略時は process_exited）"
    #     ],
    #     "戻り値": "[]"
    #   }
    # }
    def _accepted_and_rejected(self, field, accepted, rejected, when=None):
        when = when or {"kind": "process_exited"}
        parse_condition_list(_document(_rule("a", when, **{field: accepted})))
        with self.assertRaises(ConditionListError):
            parse_condition_list(_document(_rule("a", when, **{field: rejected})))

    # {
    #   {
    #     "責務": "priority の上限と下限を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_priority_bounds(self):
        self._accepted_and_rejected("priority", 1000, 1001)
        self._accepted_and_rejected("priority", 0, -1)

    # {
    #   {
    #     "責務": "persistence_frames と release_frames の上限を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_frame_bounds(self):
        self._accepted_and_rejected("persistence_frames", 100, 101)
        self._accepted_and_rejected("release_frames", 100, 101)

    # {
    #   {
    #     "責務": "cooldown_seconds の上限を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_cooldown_bounds(self):
        self._accepted_and_rejected("cooldown_seconds", 86400.0, 86400.5)

    # {
    #   {
    #     "責務": "経過秒数と Step 数の上限を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_elapsed_and_steps_bounds(self):
        parse_condition_list(
            _document(_rule("a", {"kind": "elapsed_at_least", "seconds": 86400}))
        )
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(_rule("a", {"kind": "elapsed_at_least", "seconds": 86401}))
            )
        parse_condition_list(
            _document(_rule("a", {"kind": "steps_at_least", "steps": 1_000_000_000}))
        )
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(
                    _rule("a", {"kind": "steps_at_least", "steps": 1_000_000_001})
                )
            )

    # {
    #   {
    #     "責務": "rule_id と display_name の長さの上限を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_identifier_and_name_lengths(self):
        parse_condition_list(_document(_rule("a" * 64, {"kind": "process_exited"})))
        with self.assertRaises(ConditionListError):
            parse_condition_list(_document(_rule("a" * 65, {"kind": "process_exited"})))
        parse_condition_list(
            _document(_rule("a", {"kind": "process_exited"}, display_name="名" * 80))
        )
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(
                    _rule("a", {"kind": "process_exited"}, display_name="名" * 81)
                )
            )

    # {
    #   {
    #     "責務": "min_confidence の範囲を確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_min_confidence_bounds(self):
        self._accepted_and_rejected("min_confidence", 1.0, 1.01, when=EXTERNAL)
        self._accepted_and_rejected("min_confidence", 0.0, -0.01, when=EXTERNAL)


# {
#   {
#     "責務": "外部matcherの一回だけの一致で終了・再起動しない既定の安全条件を確認する試験群",
#     "戻り値": "[]"
#   }
# }
class FuzzyGuardTest(unittest.TestCase):
    # {
    #   {
    #     "責務": "外部matcherが一回の一致で COMPLETE / RESTART_APP を持てないことを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_external_matcher_cannot_complete_on_one_frame(self):
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(_rule("a", EXTERNAL, then="COMPLETE", persistence_frames=1))
            )
        with self.assertRaises(ConditionListError):
            parse_condition_list(
                _document(
                    _rule("a", EXTERNAL, then="RESTART_APP", persistence_frames=1)
                )
            )

    # {
    #   {
    #     "責務": "外部matcherの既定値と2回の連続確認が許可されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_external_default_and_two_frames_are_allowed(self):
        result = parse_condition_list(_document(_rule("a", EXTERNAL, then="COMPLETE")))
        self.assertEqual(result.rules[0].persistence_frames, 3)
        self.assertEqual(result.rules[0].min_confidence, 0.8)
        parse_condition_list(
            _document(_rule("a", EXTERNAL, then="COMPLETE", persistence_frames=2))
        )

    # {
    #   {
    #     "責務": "確定的matcherが一回の一致で行動できることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_deterministic_matcher_may_act_on_one_frame(self):
        result = parse_condition_list(_document(_rule("a", DETERMINISTIC)))
        self.assertEqual(result.rules[0].persistence_frames, 1)
        self.assertEqual(result.rules[0].min_confidence, 1.0)


# {
#   {
#     "責務": "信号と状態から行動を決める評価（evaluate_condition_list）を確認する試験群",
#     "戻り値": "[]"
#   }
# }
class EvaluationTest(unittest.TestCase):
    # {
    #   {
    #     "責務": "評価を1回実行し、判定と新しい状態を返す",
    #     "引数": [
    #       "document: JSON文字列",
    #       "signals: 評価時の信号",
    #       "state: 前回の状態（省略時は初期状態）",
    #       "now: 評価時刻"
    #     ],
    #     "戻り値": "(ConditionDecision, ConditionState)"
    #   }
    # }
    def _run(self, document, signals, state=None, now=0.0):
        return evaluate_condition_list(
            parse_condition_list(document),
            signals,
            state or ConditionState(),
            now,
        )

    # {
    #   {
    #     "責務": "COMPLETE と STOP が別の行動として区別されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_complete_and_stop_are_distinct(self):
        complete, _ = self._run(
            _document(_rule("a", {"kind": "manual_completion"}, then="COMPLETE")),
            SessionSignals(manual_completion=True),
        )
        stop, _ = self._run(
            _document(_rule("a", {"kind": "manual_completion"}, then="STOP")),
            SessionSignals(manual_completion=True),
        )
        self.assertIs(complete.action, ConditionAction.COMPLETE)
        self.assertIs(stop.action, ConditionAction.STOP)

    # {
    #   {
    #     "責務": "RESTART_SESSION と RESTART_APP が判定結果として返ることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_restart_actions_are_returned(self):
        for action in ("RESTART_SESSION", "RESTART_APP"):
            with self.subTest(action=action):
                decision, _ = self._run(
                    _document(_rule("a", {"kind": "window_lost"}, then=action)),
                    SessionSignals(window_lost=True),
                )
                self.assertEqual(decision.action.value, action)
                self.assertEqual(decision.rule_id, "a")

    # {
    #   {
    #     "責務": "各条件種別が対応する信号を読むことを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_each_condition_kind_reads_its_signal(self):
        cases = [
            ({"kind": "process_exited"}, SessionSignals(process_exited=True), True),
            ({"kind": "window_lost"}, SessionSignals(window_lost=False), False),
            (
                {"kind": "outcome_status", "status": "success"},
                SessionSignals(outcome_status="success"),
                True,
            ),
            (
                {"kind": "elapsed_at_least", "seconds": 30.0},
                SessionSignals(elapsed_seconds=29.9),
                False,
            ),
            (
                {"kind": "steps_at_least", "steps": 5},
                SessionSignals(step_count=5),
                True,
            ),
        ]
        for when, signals, expected in cases:
            with self.subTest(when=when):
                decision, _ = self._run(_document(_rule("a", when)), signals)
                self.assertEqual(decision.action is not None, expected)

    # {
    #   {
    #     "責務": "外部matcherの確信度と連続確認の働きを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_external_matcher_confidence_and_persistence(self):
        document = _document(_rule("a", EXTERNAL, then="COMPLETE"))
        state = ConditionState()
        low = SessionSignals(matchers={"ending": MatchResult(True, 0.5, "低い")})
        for now in (0.0, 1.0, 2.0):
            decision, state = self._run(document, low, state, now)
            self.assertIsNone(decision.action)
        high = SessionSignals(matchers={"ending": MatchResult(True, 0.9, "高い")})
        decision, state = self._run(document, high, state, 3.0)
        self.assertIsNone(decision.action)
        decision, state = self._run(document, high, state, 4.0)
        self.assertIsNone(decision.action)
        decision, state = self._run(document, high, state, 5.0)
        self.assertIs(decision.action, ConditionAction.COMPLETE)
        self.assertEqual(decision.judgements[0].confidence, 0.9)

    # {
    #   {
    #     "責務": "不成立が入ると連続確認の数がリセットされることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_match_persistence_resets_on_miss(self):
        document = _document(_rule("a", EXTERNAL, then="COMPLETE"))
        hit = SessionSignals(matchers={"ending": MatchResult(True, 0.95, "")})
        miss = SessionSignals(matchers={"ending": MatchResult(False, 0.95, "")})
        state = ConditionState()
        _, state = self._run(document, hit, state, 0.0)
        _, state = self._run(document, hit, state, 1.0)
        _, state = self._run(document, miss, state, 2.0)
        decision, state = self._run(document, hit, state, 3.0)
        self.assertIsNone(decision.action)

    # {
    #   {
    #     "責務": "解除と冷却により再発火が防がれることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_release_and_cooldown_prevent_repeated_firing(self):
        document = _document(
            _rule(
                "a",
                {"kind": "steps_at_least", "steps": 0},
                then="STOP",
                cooldown_seconds=10.0,
            )
        )
        signals = SessionSignals(step_count=1)
        decision, state = self._run(document, signals, ConditionState(), 0.0)
        self.assertIs(decision.action, ConditionAction.STOP)
        # 成立が続いても、解除されるまでは再発火しない。
        decision, state = self._run(document, signals, state, 1.0)
        self.assertIsNone(decision.action)
        # 不成立が一回あって解除されても、冷却が終わるまで発火しない。
        off = SessionSignals(step_count=None)
        decision, state = self._run(document, off, state, 2.0)
        decision, state = self._run(document, signals, state, 3.0)
        self.assertIsNone(decision.action)
        # 冷却が終わった後で成立したら再び発火する。
        decision, state = self._run(document, signals, state, 10.0)
        self.assertIs(decision.action, ConditionAction.STOP)

    # {
    #   {
    #     "責務": "同時成立時にpriorityの小さい規則が採用されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_priority_decides_simultaneous_matches(self):
        low = _rule("low", {"kind": "process_exited"}, then="STOP", priority=900)
        high = _rule("high", {"kind": "process_exited"}, then="COMPLETE", priority=10)
        signals = SessionSignals(process_exited=True)
        for order in ([low, high], [high, low]):
            with self.subTest(order=[rule["rule_id"] for rule in order]):
                decision, _ = self._run(_document(*order), signals)
                self.assertEqual(decision.rule_id, "high")
                self.assertIs(decision.action, ConditionAction.COMPLETE)
                self.assertEqual(decision.fired_rule_ids, ("high", "low"))

    # {
    #   {
    #     "責務": "priorityが同じ時は入力順で採用されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_equal_priority_uses_list_order(self):
        first = _rule("first", {"kind": "process_exited"}, then="STOP", priority=5)
        second = _rule(
            "second", {"kind": "process_exited"}, then="COMPLETE", priority=5
        )
        signals = SessionSignals(process_exited=True)
        decision, _ = self._run(_document(first, second), signals)
        self.assertEqual(decision.rule_id, "first")
        decision, _ = self._run(_document(second, first), signals)
        self.assertEqual(decision.rule_id, "second")

    # {
    #   {
    #     "責務": "判定できない信号が不成立になることを確認する（fail-closed）",
    #     "戻り値": "[]"
    #   }
    # }
    def test_missing_or_undetermined_signals_are_not_matched(self):
        cases = [
            ({"kind": "process_exited"}, SessionSignals()),
            ({"kind": "outcome_status", "status": "success"}, SessionSignals()),
            ({"kind": "elapsed_at_least", "seconds": 1.0}, SessionSignals()),
            (
                EXTERNAL,
                SessionSignals(matchers={"ending": MatchResult(None, 0.99, "")}),
            ),
            (EXTERNAL, SessionSignals()),
            (
                EXTERNAL,
                SessionSignals(
                    matchers={"ending": MatchResult(True, float("nan"), "")}
                ),
            ),
            (
                EXTERNAL,
                SessionSignals(matchers={"ending": MatchResult(True, 1.5, "")}),
            ),
        ]
        for when, signals in cases:
            with self.subTest(when=when):
                decision, _ = self._run(
                    _document(_rule("a", when, then="COMPLETE", persistence_frames=2)),
                    signals,
                )
                self.assertIsNone(decision.action)
                self.assertFalse(decision.judgements[0].matched)

    # {
    #   {
    #     "責務": "expect が false の matcher が正しく判定されることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_expect_false_matcher(self):
        when = {
            "kind": "matcher",
            "matcher_id": "ending",
            "deterministic": True,
            "expect": False,
        }
        decision, _ = self._run(
            _document(_rule("a", when, then="STOP")),
            SessionSignals(matchers={"ending": MatchResult(False, 1.0, "")}),
        )
        self.assertIs(decision.action, ConditionAction.STOP)

    # {
    #   {
    #     "責務": "無効な規則が評価されないことを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_disabled_rule_is_skipped(self):
        decision, _ = self._run(
            _document(_rule("a", {"kind": "process_exited"}, enabled=False)),
            SessionSignals(process_exited=True),
        )
        self.assertIsNone(decision.action)
        self.assertEqual(decision.judgements, ())

    # {
    #   {
    #     "責務": "根拠が200文字に切り詰められ、Journal用の値がJSONへ直列化できることを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_evidence_is_truncated_and_journal_event_is_serializable(self):
        long_text = "根" * 500
        document = _document(
            _rule("a", EXTERNAL, then="COMPLETE", persistence_frames=2)
        )
        signals = SessionSignals(
            matchers={"ending": MatchResult(True, 0.95, long_text)}
        )
        _, state = self._run(document, signals, ConditionState(), 0.0)
        decision, _ = self._run(document, signals, state, 1.0)
        self.assertEqual(len(decision.judgements[0].evidence), 200)
        event = decision.to_journal_event(now=1.5, frame_index=7)
        self.assertEqual(event["action"], "COMPLETE")
        self.assertEqual(event["rule_id"], "a")
        self.assertEqual(event["frame_index"], 7)
        json.dumps(event, ensure_ascii=False)

    # {
    #   {
    #     "責務": "非有限な時刻が拒否され、入力の状態が変わらないことを確認する",
    #     "戻り値": "[]"
    #   }
    # }
    def test_non_finite_now_is_rejected_and_state_is_not_mutated(self):
        condition = parse_condition_list(
            _document(_rule("a", {"kind": "process_exited"}))
        )
        with self.assertRaises(ValueError):
            evaluate_condition_list(
                condition, SessionSignals(), ConditionState(), float("inf")
            )
        state = ConditionState()
        _, new_state = evaluate_condition_list(
            condition, SessionSignals(process_exited=True), state, 0.0
        )
        self.assertEqual(dict(state.rules), {})
        self.assertIn("a", new_state.rules)


if __name__ == "__main__":
    unittest.main()
