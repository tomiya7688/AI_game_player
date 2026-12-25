import unittest

from ai_game_player.episode_effect_attribution import (
    AttributionStatus,
    BatchStatus,
    EpisodeKey,
    ObservedEffect,
    SentAction,
    observe_effect,
    record_action,
)
from ai_game_player.execution_receipt import ExecutionReceipt

SEC = 1_000_000_000
WINDOW = 5 * SEC
MAX_ACTIONS = 8
KEY = EpisodeKey("target-a", "session-1", "episode-1", 0)
OTHER_GENERATION = EpisodeKey("target-a", "session-1", "episode-1", 1)


# {
#   "責務": {"action": "試験用の送信済み行動を作る"},
#   "処理": "行動IDと秒単位の送信時刻からSentActionを組み立てる",
#   "引数": {"action_id": "行動ID", "sent_s": "送信時刻（秒）", "predicates": "期待の述語ID", "key": "範囲"},
#   "戻り値": "SentAction"
# }
def action(action_id, sent_s, predicates=(), key=KEY):
    return SentAction(action_id, key, sent_s * SEC, tuple(predicates))


# {
#   "責務": {"effect": "試験用の観測効果を作る"},
#   "処理": "一致・矛盾の述語IDと秒単位の観測時刻からObservedEffectを組み立てる",
#   "引数": {"matched": "一致した述語ID", "contradicted": "矛盾した述語ID", "at_s": "観測時刻（秒）", "key": "範囲"},
#   "戻り値": "ObservedEffect"
# }
def effect(matched=(), contradicted=(), at_s=0, key=KEY):
    return ObservedEffect(
        "effect-1", key, at_s * SEC, tuple(matched), tuple(contradicted)
    )


# {
#   "責務": {"run": "試験用に observe_effect を既定の窓と上限で呼ぶ"},
#   "処理": "引数をobserve_effectへ渡し、結果を返す",
#   "引数": {"eff": "観測効果", "history": "送信済み行動の列", "window_ns": "窓（ナノ秒）", "max_actions": "行動数の上限"},
#   "戻り値": "AttributionBatch"
# }
def run(eff, history, window_ns=WINDOW, max_actions=MAX_ACTIONS):
    return observe_effect(eff, history, window_ns=window_ns, max_actions=max_actions)


class TestKeyAndRecord(unittest.TestCase):
    def test_key_rejects_bad_generation_and_empty_text(self):
        with self.assertRaises(ValueError):
            EpisodeKey("t", "s", "e", -1)
        with self.assertRaises(ValueError):
            EpisodeKey("t", " ", "e", 0)
        with self.assertRaises(ValueError):
            EpisodeKey("t", "s", "e", True)

    def test_record_action_keeps_only_actually_sent_actions(self):
        sent = ExecutionReceipt(
            "snap", "click-1", 1, "screen", "sig", "executed", True, True
        )
        not_sent = ExecutionReceipt(
            "snap", "click-2", 1, "screen", "sig", "not_dispatched", False, True
        )
        blocked = ExecutionReceipt(
            "snap", "click-3", 1, "screen", "sig", "executed", True, False
        )
        self.assertIsNotNone(
            record_action(sent, KEY, 0, ["dialog"], execution_id="exec-1")
        )
        self.assertIsNone(
            record_action(not_sent, KEY, 0, ["dialog"], execution_id="exec-2")
        )
        self.assertIsNone(
            record_action(blocked, KEY, 0, ["dialog"], execution_id="exec-3")
        )

    def test_same_candidate_sent_twice_is_kept_as_two_actions(self):
        # 同じ操作候補を2回送っても、送信IDが別なら履歴の重複にならない。
        receipt = ExecutionReceipt(
            "snap", "click-1", 1, "screen", "sig", "executed", True, True
        )
        first = record_action(receipt, KEY, 1 * SEC, ["dialog"], execution_id="exec-a")
        second = record_action(receipt, KEY, 3 * SEC, ["dialog"], execution_id="exec-b")
        self.assertEqual(first.candidate_id, "click-1")
        self.assertEqual(second.candidate_id, "click-1")
        effect = ObservedEffect("effect-1", KEY, 4 * SEC, ("dialog",))
        batch = observe_effect(
            effect, [first, second], window_ns=10 * SEC, max_actions=8
        )
        self.assertEqual(len(batch.candidates), 2)

    def test_same_execution_id_twice_is_rejected(self):
        receipt = ExecutionReceipt(
            "snap", "click-1", 1, "screen", "sig", "executed", True, True
        )
        first = record_action(receipt, KEY, 1 * SEC, ["dialog"], execution_id="exec-a")
        second = record_action(receipt, KEY, 2 * SEC, ["dialog"], execution_id="exec-a")
        effect = ObservedEffect("effect-1", KEY, 4 * SEC, ("dialog",))
        with self.assertRaises(ValueError):
            observe_effect(effect, [first, second], window_ns=10 * SEC, max_actions=8)

    def test_single_string_expectation_is_rejected_not_split_into_characters(self):
        receipt = ExecutionReceipt(
            "snap", "click-1", 1, "screen", "sig", "executed", True, True
        )
        with self.assertRaises(ValueError):
            record_action(receipt, KEY, 0, "dialog", execution_id="exec-1")

    def test_sent_action_rejects_invalid_fields(self):
        with self.assertRaises(ValueError):
            SentAction("", KEY, 0, ())
        with self.assertRaises(ValueError):
            SentAction("a", KEY, -1, ())
        with self.assertRaises(ValueError):
            SentAction("a", KEY, 0, ("",))

    def test_effect_rejects_predicate_both_matched_and_contradicted(self):
        with self.assertRaises(ValueError):
            effect(matched=("p",), contradicted=("p",))

    def test_observe_effect_rejects_duplicate_action_ids_and_bad_limits(self):
        with self.assertRaises(ValueError):
            run(effect(matched=("p",)), [action("a", 0, ["p"]), action("a", 1, ["p"])])
        with self.assertRaises(ValueError):
            run(effect(matched=("p",)), [], window_ns=0)
        with self.assertRaises(ValueError):
            run(effect(matched=("p",)), [], max_actions=0)


class TestAttributionScenario(unittest.TestCase):
    def test_key_then_move_then_door_credits_only_the_predicting_action(self):
        # 鍵取得→移動→扉を開く。扉の効果は「扉を開く」の期待だけが一致する。
        history = [
            action("take-key", 0, ["key-held"]),
            action("move", 1, []),
            action("open-door", 2, ["door-open"]),
        ]
        batch = run(effect(matched=("door-open",), at_s=3), history)
        self.assertEqual(batch.status, BatchStatus.CANDIDATES)
        self.assertEqual([c.action_id for c in batch.candidates], ["open-door"])
        self.assertEqual(
            batch.candidates[0].attribution_status,
            AttributionStatus.SUPPORTED_ASSOCIATION,
        )
        self.assertEqual(batch.candidates[0].confidence_kind, "uncalibrated")
        self.assertIsNone(batch.candidates[0].score)
        self.assertEqual(
            set(batch.candidates[0].background_alternative_refs), {"take-key", "move"}
        )

    def test_button_then_dialog_two_steps_later_keeps_the_predicting_candidate(self):
        history = [
            action("press-button", 0, ["dialog-open"]),
            action("wait", 1, []),
            action("wait-2", 2, []),
        ]
        batch = run(effect(matched=("dialog-open",), at_s=2), history)
        self.assertEqual([c.action_id for c in batch.candidates], ["press-button"])
        self.assertEqual(
            batch.candidates[0].attribution_status,
            AttributionStatus.SUPPORTED_ASSOCIATION,
        )

    def test_two_actions_predicting_the_same_effect_stay_unresolved(self):
        history = [action("a", 0, ["p"]), action("b", 1, ["p"])]
        batch = run(effect(matched=("p",), at_s=2), history)
        self.assertEqual({c.action_id for c in batch.candidates}, {"a", "b"})
        self.assertTrue(
            all(
                c.attribution_status == AttributionStatus.UNRESOLVED
                for c in batch.candidates
            )
        )
        self.assertIn("multiple_candidates", batch.reasons)

    def test_clock_increase_without_action_expectation_is_unknown_not_last_action(self):
        # 無操作でも増える時計。最新の行動へ全部帰属させず、UNKNOWN にする。
        history = [action("wait", 1, []), action("late-click", 2, [])]
        batch = run(effect(matched=("clock-up",), at_s=3), history)
        self.assertEqual(batch.status, BatchStatus.UNKNOWN)
        self.assertEqual(batch.candidates, ())
        self.assertIn("no_expected_match", batch.reasons)
        self.assertEqual(set(batch.background_action_refs), {"wait", "late-click"})

    def test_effect_after_window_is_outside_window_not_no_effect(self):
        history = [action("press", 0, ["p"])]
        batch = run(effect(matched=("p",), at_s=6), history)
        self.assertEqual(batch.status, BatchStatus.UNKNOWN)
        self.assertEqual(batch.outside_window_count, 1)
        self.assertIn("outside_window", batch.reasons)

    def test_stop_or_restart_does_not_mix_old_credit_into_new_generation(self):
        history = [action("old-press", 0, ["p"], key=OTHER_GENERATION)]
        batch = run(effect(matched=("p",), at_s=1), history)
        self.assertEqual(batch.status, BatchStatus.UNKNOWN)
        self.assertIn("other_episode_excluded", batch.reasons)

    def test_conflicting_expectation_is_kept_as_conflict_and_not_supported(self):
        history = [action("press", 0, ["p", "q"])]
        batch = run(effect(matched=("p",), contradicted=("q",), at_s=1), history)
        self.assertEqual(
            batch.candidates[0].attribution_status, AttributionStatus.CONFLICT
        )
        self.assertEqual(batch.candidates[0].contradiction_refs, ("q",))

    def test_nine_actions_with_limit_eight_records_truncation_and_downgrades_support(
        self,
    ):
        # 8手なら最初の行動が切れる。切れた行動が同じ効果を予測していたかもしれないため単独支持にしない。
        # 窓は十分長くして、上限だけで切れる場合を試す。
        long_window = 20 * SEC
        history = [action("first", 0, ["p"])] + [
            action(f"w{i}", i + 1, []) for i in range(8)
        ]
        batch = run(
            effect(matched=("p",), at_s=9),
            history,
            window_ns=long_window,
            max_actions=8,
        )
        self.assertEqual(batch.truncated_action_count, 1)
        self.assertIn("truncated_history", batch.reasons)
        self.assertEqual(batch.candidates, ())

        history_exact = [action("first", 0, ["p"])] + [
            action(f"w{i}", i + 1, []) for i in range(7)
        ]
        batch = run(
            effect(matched=("p",), at_s=8),
            history_exact,
            window_ns=long_window,
            max_actions=8,
        )
        self.assertEqual(batch.truncated_action_count, 0)
        self.assertEqual(
            batch.candidates[0].attribution_status,
            AttributionStatus.SUPPORTED_ASSOCIATION,
        )

    def test_same_input_gives_the_same_result_so_repeated_calls_do_not_add_credit(self):
        history = [action("press", 0, ["p"])]
        first = run(effect(matched=("p",), at_s=1), history)
        second = run(effect(matched=("p",), at_s=1), history)
        self.assertEqual(first, second)
        self.assertEqual(len(second.candidates), 1)


if __name__ == "__main__":
    unittest.main()
