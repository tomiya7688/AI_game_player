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


def _rule(rule_id, when, then="COMPLETE", **extra):
    """試験用の規則のオブジェクトを作る。"""
    rule = {"rule_id": rule_id, "when": when, "then": then}
    rule.update(extra)
    return rule


def _document(*rules):
    """試験用の condition list のJSON文字列を作る。"""
    return json.dumps({"schema_version": 1, "rules": list(rules)}, ensure_ascii=False)


EXTERNAL = {"kind": "matcher", "matcher_id": "ending", "deterministic": False}
DETERMINISTIC = {"kind": "matcher", "matcher_id": "ending", "deterministic": True}


class ParseTest(unittest.TestCase):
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


class LimitBoundaryTest(unittest.TestCase):
    def _accepted_and_rejected(self, field, accepted, rejected, when=None):
        when = when or {"kind": "process_exited"}
        parse_condition_list(_document(_rule("a", when, **{field: accepted})))
        with self.assertRaises(ConditionListError):
            parse_condition_list(_document(_rule("a", when, **{field: rejected})))

    def test_priority_bounds(self):
        self._accepted_and_rejected("priority", 1000, 1001)
        self._accepted_and_rejected("priority", 0, -1)

    def test_frame_bounds(self):
        self._accepted_and_rejected("persistence_frames", 100, 101)
        self._accepted_and_rejected("release_frames", 100, 101)

    def test_cooldown_bounds(self):
        self._accepted_and_rejected("cooldown_seconds", 86400.0, 86400.5)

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

    def test_min_confidence_bounds(self):
        self._accepted_and_rejected("min_confidence", 1.0, 1.01, when=EXTERNAL)
        self._accepted_and_rejected("min_confidence", 0.0, -0.01, when=EXTERNAL)


class FuzzyGuardTest(unittest.TestCase):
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

    def test_external_default_and_two_frames_are_allowed(self):
        result = parse_condition_list(_document(_rule("a", EXTERNAL, then="COMPLETE")))
        self.assertEqual(result.rules[0].persistence_frames, 3)
        self.assertEqual(result.rules[0].min_confidence, 0.8)
        parse_condition_list(
            _document(_rule("a", EXTERNAL, then="COMPLETE", persistence_frames=2))
        )

    def test_deterministic_matcher_may_act_on_one_frame(self):
        result = parse_condition_list(_document(_rule("a", DETERMINISTIC)))
        self.assertEqual(result.rules[0].persistence_frames, 1)
        self.assertEqual(result.rules[0].min_confidence, 1.0)


class EvaluationTest(unittest.TestCase):
    def _run(self, document, signals, state=None, now=0.0):
        return evaluate_condition_list(
            parse_condition_list(document),
            signals,
            state or ConditionState(),
            now,
        )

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

    def test_restart_actions_are_returned(self):
        for action in ("RESTART_SESSION", "RESTART_APP"):
            with self.subTest(action=action):
                decision, _ = self._run(
                    _document(_rule("a", {"kind": "window_lost"}, then=action)),
                    SessionSignals(window_lost=True),
                )
                self.assertEqual(decision.action.value, action)
                self.assertEqual(decision.rule_id, "a")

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

    def test_disabled_rule_is_skipped(self):
        decision, _ = self._run(
            _document(_rule("a", {"kind": "process_exited"}, enabled=False)),
            SessionSignals(process_exited=True),
        )
        self.assertIsNone(decision.action)
        self.assertEqual(decision.judgements, ())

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
