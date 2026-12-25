import unittest

from ai_game_player.models import ScreenObservation
from ai_game_player.outcome_detectors import (
    ScreenDiffDetector,
    StateDeltaDetector,
    TemporalChangeDetector,
    TerminalTextDetector,
    visual_distance,
)
from ai_game_player.terminal_context import TerminalEvidenceContext


# {
#   "責務": "テスト用の画面観測を組み立てる",
#   "処理": "画面ID・サイズ・OCR文字列・特徴量を指定して ScreenObservation を生成する",
#   "引数": ["ocr: OCR文字列の一覧", "features: 特徴量の辞書"],
#   "戻り値": ["ScreenObservation: テスト用の観測"]
# }
def observation(ocr=None, features=None):
    return ScreenObservation(
        "screen", 10, 10, ocr_text=ocr or [], features=features or {}
    )


# {
#   "責務": "署名だけを持つ画面観測を組み立てる",
#   "処理": "signature特徴量を1つ持つ ScreenObservation を生成する",
#   "引数": ["signature: 画面署名"],
#   "戻り値": ["ScreenObservation: 署名付きの観測"]
# }
def signed(signature):
    return observation(features={"signature": signature})


def terminal_overlay(**overrides):
    # {
    #   "責務": "終端overlayとして確定できる文脈を作る",
    #   "処理": "overlay・ROI・Scene・2フレーム継続・高確信を持つ文脈に引数の上書きを適用する",
    #   "引数": ["overrides: 上書きするフィールド"],
    #   "戻り値": ["TerminalEvidenceContext: 強い終端の文脈"]
    # }
    values = {
        "frame_ref": "frame-3",
        "scene_id": "scene-end",
        "role": "terminal_overlay",
        "roi": (10, 10, 50, 20),
        "persistence_count": 2,
        "confidence": 0.9,
    }
    values.update(overrides)
    return TerminalEvidenceContext(**values)


class TestTerminalTextDetector(unittest.TestCase):
    def test_exact_success_line_with_overlay_context_yields_success_evidence(self):
        evidence = TerminalTextDetector().detect(
            observation(["CLEAR"]), terminal_overlay()
        )
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0].signal, "terminal")
        self.assertEqual(evidence[0].value, "success")
        self.assertEqual(evidence[0].details["matched_terms"], ["CLEAR"])
        self.assertEqual(evidence[0].confidence, 0.9)
        self.assertEqual(evidence[0].reliability, 0.95)

    def test_text_alone_without_context_is_only_a_candidate(self):
        evidence = TerminalTextDetector().detect(observation(["Stage CLEAR"]))
        self.assertEqual([item.signal for item in evidence], ["terminal_candidate"])
        self.assertEqual([item.value for item in evidence], ["success"])

    def test_japanese_failure_needs_independent_state_with_context(self):
        evidence = TerminalTextDetector().detect(
            observation(["ゲームオーバー"]),
            terminal_overlay(persistence_count=1, independent_state_evidence=True),
        )
        self.assertEqual([item.value for item in evidence], ["failure"])
        self.assertEqual([item.signal for item in evidence], ["terminal"])

    def test_success_and_failure_together_are_candidates_not_terminal(self):
        evidence = TerminalTextDetector().detect(
            observation(["GAME OVER", "VICTORY"]), terminal_overlay()
        )
        self.assertEqual([item.value for item in evidence], ["success", "failure"])
        self.assertEqual({item.signal for item in evidence}, {"terminal_candidate"})

    def test_unrelated_text_yields_no_evidence(self):
        self.assertEqual(TerminalTextDetector().detect(observation(["score 10"])), ())


class TestStateDeltaDetector(unittest.TestCase):
    def test_without_any_state_is_unknown(self):
        result = StateDeltaDetector().detect(observation(), observation())
        self.assertEqual(result.value, "unknown")
        self.assertEqual(result.confidence, 0.0)
        self.assertEqual(result.reliability, 0.9)

    def test_numeric_state_change_is_changed_with_progress_delta(self):
        before = observation(features={"score": 10})
        after = observation(features={"score": 20})
        result = StateDeltaDetector().detect(before, after)
        self.assertEqual(result.value, "changed")
        self.assertEqual(result.confidence, 0.9)
        self.assertEqual(result.details["progress_delta"], 10.0)
        self.assertEqual(
            result.details["changed_fields"],
            {"score": {"before": 10.0, "after": 20.0}},
        )

    def test_resource_change_reports_resource_delta(self):
        before = observation(features={"currency": 5})
        after = observation(features={"currency": 8})
        result = StateDeltaDetector().detect(before, after)
        self.assertEqual(result.details["resource_delta"], 3.0)

    def test_boolean_feature_is_not_numeric_state(self):
        result = StateDeltaDetector().detect(
            observation(features={"score": True}),
            observation(features={"score": False}),
        )
        self.assertEqual(result.value, "unknown")

    def test_text_only_change_is_weak_changed(self):
        result = StateDeltaDetector().detect(observation(["a"]), observation(["b"]))
        self.assertEqual(result.value, "changed")
        self.assertEqual(result.confidence, 0.55)
        self.assertEqual(result.reliability, 0.7)
        self.assertTrue(result.details["text_changed"])

    def test_element_only_change_is_weak_changed(self):
        before = observation(
            features={"detected_elements": [{"element_id": "e1", "text": "OK"}]}
        )
        after = observation(
            features={"detected_elements": [{"element_id": "e2", "text": "OK"}]}
        )
        result = StateDeltaDetector().detect(before, after)
        self.assertEqual(result.value, "changed")
        self.assertTrue(result.details["elements_changed"])

    def test_identical_state_is_stable(self):
        same = observation(["title"], features={"score": 3})
        result = StateDeltaDetector().detect(same, same)
        self.assertEqual(result.value, "stable")
        self.assertEqual(result.confidence, 0.85)
        self.assertEqual(result.reliability, 0.9)


class TestScreenDiffDetector(unittest.TestCase):
    def test_rejects_threshold_outside_unit_interval(self):
        for threshold in (0.0, -0.1, 1.5):
            with self.subTest(threshold=threshold):
                with self.assertRaisesRegex(ValueError, "between 0 and 1"):
                    ScreenDiffDetector(threshold)
        ScreenDiffDetector(1.0)

    def test_hash_distance_at_threshold_counts_as_changed(self):
        before = observation(features={"perceptual_hash": "0" * 16})
        after = observation(features={"perceptual_hash": "0" * 14 + "ff"})
        result = ScreenDiffDetector(change_threshold=0.125).detect(before, after)
        self.assertEqual(result.value, "changed")
        self.assertEqual(result.details["distance"], 0.125)
        self.assertEqual(result.details["source"], "perceptual_hash")
        self.assertEqual(result.reliability, 0.7)

    def test_hash_distance_below_threshold_is_stable(self):
        before = observation(features={"perceptual_hash": "0" * 16})
        after = observation(features={"perceptual_hash": "0" * 14 + "7f"})
        result = ScreenDiffDetector(change_threshold=0.125).detect(before, after)
        self.assertEqual(result.value, "stable")
        self.assertEqual(result.reliability, 0.8)

    def test_identical_hashes_are_stable_with_confidence_near_threshold_margin(self):
        same = observation(features={"perceptual_hash": "abcdabcdabcdabcd"})
        result = ScreenDiffDetector().detect(same, same)
        self.assertEqual(result.value, "stable")
        self.assertEqual(result.details["distance"], 0.0)
        self.assertAlmostEqual(result.confidence, 0.7 + 0.08)

    def test_signature_fallback_is_weak_evidence(self):
        changed = ScreenDiffDetector().detect(signed("a"), signed("b"))
        self.assertEqual(changed.value, "changed")
        self.assertEqual(changed.details["source"], "signature")
        self.assertEqual(changed.reliability, 0.3)
        stable = ScreenDiffDetector().detect(signed("a"), signed("a"))
        self.assertEqual(stable.value, "stable")
        self.assertEqual(stable.reliability, 0.65)

    def test_missing_features_are_unknown_with_no_distance(self):
        result = ScreenDiffDetector().detect(observation(), observation())
        self.assertEqual(result.value, "unknown")
        self.assertEqual(result.details, {"distance": None, "source": "unavailable"})
        self.assertEqual(result.confidence, 0.0)
        self.assertEqual(result.reliability, 0.5)


class TestTemporalChangeDetector(unittest.TestCase):
    def test_rejects_threshold_outside_unit_interval(self):
        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            TemporalChangeDetector(0.0)

    def test_without_followups_is_unverified(self):
        result = TemporalChangeDetector().detect(signed("a"), signed("b"))
        self.assertEqual(result.value, "unverified")
        self.assertEqual(result.details, {"samples": 0})

    def test_followups_without_visual_evidence_are_unverified(self):
        result = TemporalChangeDetector().detect(
            observation(), observation(), [observation()]
        )
        self.assertEqual(result.value, "unverified")
        self.assertEqual(result.details, {"samples": 1, "usable_samples": 0})

    def test_followups_matching_after_frame_are_persistent(self):
        result = TemporalChangeDetector().detect(
            signed("before"), signed("after"), [signed("after")] * 3
        )
        self.assertEqual(result.value, "persistent")
        self.assertEqual(result.confidence, 1.0)
        self.assertEqual(result.details["after_matches"], 3)
        self.assertEqual(result.details["before_matches"], 0)

    def test_followups_matching_before_frame_are_transient(self):
        result = TemporalChangeDetector().detect(
            signed("before"), signed("after"), [signed("before")] * 3
        )
        self.assertEqual(result.value, "transient")
        self.assertEqual(result.confidence, 1.0)

    def test_followups_matching_neither_frame_are_ambiguous(self):
        result = TemporalChangeDetector().detect(
            signed("before"), signed("after"), [signed("other")] * 2
        )
        self.assertEqual(result.value, "ambiguous")
        self.assertEqual(result.confidence, 0.35)

    def test_unusable_followups_do_not_count_as_matches(self):
        result = TemporalChangeDetector().detect(
            signed("before"),
            signed("after"),
            [signed("after"), observation()],
        )
        self.assertEqual(result.details["usable_samples"], 1)
        self.assertEqual(result.value, "persistent")


class TestVisualDistance(unittest.TestCase):
    def test_prefers_perceptual_hash_over_signature(self):
        before = observation(features={"perceptual_hash": "0" * 16, "signature": "x"})
        after = observation(features={"perceptual_hash": "0" * 16, "signature": "y"})
        self.assertEqual(visual_distance(before, after), (0.0, "perceptual_hash"))

    def test_mismatched_hash_lengths_fall_back_to_signature(self):
        before = observation(features={"perceptual_hash": "00", "signature": "x"})
        after = observation(features={"perceptual_hash": "0" * 16, "signature": "x"})
        self.assertEqual(visual_distance(before, after), (0.0, "signature"))

    def test_invalid_hex_hash_falls_back_to_signature(self):
        before = observation(features={"perceptual_hash": "z" * 16, "signature": "x"})
        after = observation(features={"perceptual_hash": "0" * 16, "signature": "y"})
        self.assertEqual(visual_distance(before, after), (1.0, "signature"))

    def test_empty_signature_is_unavailable(self):
        self.assertEqual(visual_distance(signed(""), signed("")), (None, "unavailable"))
