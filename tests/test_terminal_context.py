import unittest

from ai_game_player.models import ScreenObservation
from ai_game_player.outcome_detectors import TerminalTextDetector
from ai_game_player.outcome_fusion import DeterministicOutcomeFusion
from ai_game_player.outcome_models import OutcomeEvidence
from ai_game_player.terminal_context import TerminalEvidenceContext


# {
#   "責務": "テスト用の画面観測を組み立てる",
#   "処理": "OCR行だけを持つ ScreenObservation を生成する",
#   "引数": ["ocr: OCR行の一覧"],
#   "戻り値": ["ScreenObservation: テスト用の観測"]
# }
def observation(ocr):
    return ScreenObservation("screen", 100, 100, ocr_text=list(ocr))


# {
#   "責務": "終端として扱える文脈を組み立てる",
#   "処理": "overlay・ROI・Scene・2フレーム継続・高確信を持つ文脈を作り、引数で上書きする",
#   "引数": ["overrides: 上書きするフィールド"],
#   "戻り値": ["TerminalEvidenceContext: 強い終端の文脈"]
# }
def strong_context(**overrides):
    values = {
        "frame_ref": "frame-3",
        "scene_id": "scene-end",
        "role": "terminal_overlay",
        "roi": (10, 10, 50, 20),
        "before_refs": ("frame-1",),
        "after_refs": ("frame-2", "frame-3"),
        "persistence_count": 2,
        "independent_state_evidence": False,
        "confidence": 0.9,
    }
    values.update(overrides)
    return TerminalEvidenceContext(**values)


# {
#   "責務": "終端語を含むが終端ではない画面の文字列を列挙する",
#   "処理": "ボタン・説明・見出し・否定文などの代表例を返す",
#   "引数": [],
#   "戻り値": ["tuple[str, ...]: 非終端の文字列"]
# }
NON_TERMINAL_LINES = (
    "CLEAR CACHE",
    "GAME OVER攻略",
    "SUCCESS rate",
    "セーブデータをクリア",
    "GAME OVERボタン",
    "終わったふりの字幕",
    "not clear",
    "continue unless you win",
    "NO GAME OVER",
)


class TestTerminalEvidenceContext(unittest.TestCase):
    def test_rejects_confidence_outside_unit_interval(self):
        with self.assertRaisesRegex(ValueError, "confidence"):
            strong_context(confidence=1.5)

    def test_rejects_negative_persistence(self):
        with self.assertRaisesRegex(ValueError, "persistence"):
            strong_context(persistence_count=-1)

    def test_rejects_malformed_roi(self):
        with self.assertRaisesRegex(ValueError, "roi"):
            strong_context(roi=(1, 2, 3))


class TestNonTerminalText(unittest.TestCase):
    def test_phrases_inside_other_text_never_yield_terminal_without_context(self):
        for line in NON_TERMINAL_LINES:
            with self.subTest(line=line):
                evidence = TerminalTextDetector().detect(observation([line]))
                self.assertFalse(any(item.signal == "terminal" for item in evidence))

    def test_phrases_inside_other_text_never_yield_terminal_even_with_strong_context(
        self,
    ):
        for line in NON_TERMINAL_LINES:
            with self.subTest(line=line):
                evidence = TerminalTextDetector().detect(
                    observation([line]), strong_context()
                )
                self.assertFalse(any(item.signal == "terminal" for item in evidence))


class TestCandidateWithoutContext(unittest.TestCase):
    def test_exact_success_line_without_context_is_only_a_candidate(self):
        evidence = TerminalTextDetector().detect(observation(["CLEAR"]))
        self.assertEqual([item.signal for item in evidence], ["terminal_candidate"])
        self.assertEqual(evidence[0].value, "success")
        self.assertEqual(evidence[0].detector, "terminal_text")

    def test_exact_japanese_failure_line_without_context_is_only_a_candidate(self):
        evidence = TerminalTextDetector().detect(observation(["ゲームオーバー"]))
        self.assertEqual([item.signal for item in evidence], ["terminal_candidate"])
        self.assertEqual(evidence[0].value, "failure")

    def test_candidate_does_not_decide_fusion_outcome(self):
        evidence = TerminalTextDetector().detect(observation(["CLEAR"]))
        event = DeterministicOutcomeFusion().fuse("advance", evidence)
        self.assertNotEqual(event.status, "success")
        self.assertNotEqual(event.status, "failure")


class TestStrongTerminal(unittest.TestCase):
    def test_overlay_with_two_frames_confirms_success(self):
        evidence = TerminalTextDetector().detect(
            observation(["VICTORY"]), strong_context()
        )
        terminal = [item for item in evidence if item.signal == "terminal"]
        self.assertEqual(len(terminal), 1)
        self.assertEqual(terminal[0].value, "success")
        self.assertEqual(terminal[0].provenance, "terminal_text/v1")
        self.assertEqual(terminal[0].detector, "terminal_text")

    def test_exact_japanese_success_line_with_symbols_confirms_success(self):
        evidence = TerminalTextDetector().detect(
            observation(["  ゲームクリア！ "]), strong_context()
        )
        self.assertEqual(
            [item.value for item in evidence if item.signal == "terminal"], ["success"]
        )

    def test_failure_needs_independent_state_support(self):
        evidence = TerminalTextDetector().detect(
            observation(["GAME OVER"]),
            strong_context(persistence_count=1, independent_state_evidence=True),
        )
        self.assertEqual(
            [item.value for item in evidence if item.signal == "terminal"], ["failure"]
        )

    def test_failure_without_independent_state_stays_unknown(self):
        evidence = TerminalTextDetector().detect(
            observation(["GAME OVER"]), strong_context()
        )
        self.assertFalse(any(item.signal == "terminal" for item in evidence))


class TestFailClosed(unittest.TestCase):
    # {
    #   "責務": "指定した画面と文脈で、終端根拠が出ないことを確認する",
    #   "処理": "検出結果にsignalがterminalの根拠が無いことを検査する",
    #   "引数": {"ocr": "OCR行の一覧", "context": "終端の文脈。無い時はNone"},
    #   "戻り値": []
    # }
    def assert_no_terminal(self, ocr, context):
        self.assertFalse(
            any(
                item.signal == "terminal"
                for item in TerminalTextDetector().detect(observation(ocr), context)
            )
        )

    def test_first_frame_only_is_unknown(self):
        self.assert_no_terminal(["VICTORY"], strong_context(persistence_count=1))

    def test_scene_missing_is_unknown(self):
        self.assert_no_terminal(["VICTORY"], strong_context(scene_id=None))

    def test_role_subtitle_is_unknown(self):
        self.assert_no_terminal(["VICTORY"], strong_context(role="subtitle"))

    def test_roi_missing_is_unknown(self):
        self.assert_no_terminal(["VICTORY"], strong_context(roi=None))

    def test_low_confidence_is_unknown(self):
        self.assert_no_terminal(["VICTORY"], strong_context(confidence=0.5))

    def test_same_source_ocr_twice_is_unknown(self):
        self.assert_no_terminal(
            ["VICTORY", "VICTORY"], strong_context(persistence_count=1)
        )

    def test_body_text_with_terminal_word_is_unknown(self):
        self.assert_no_terminal(["本文: VICTORYの条件を満たすと..."], strong_context())

    def test_conflicting_success_and_failure_is_unknown(self):
        self.assert_no_terminal(
            ["VICTORY", "GAME OVER"],
            strong_context(independent_state_evidence=True),
        )


class TestFusionTerminalSignal(unittest.TestCase):
    def test_confirmed_terminal_still_decides_fusion(self):
        evidence = TerminalTextDetector().detect(
            observation(["VICTORY"]), strong_context()
        )
        event = DeterministicOutcomeFusion().fuse("finish", evidence)
        self.assertEqual(event.status, "success")

    def test_candidate_evidence_is_not_counted_as_terminal(self):
        candidate = OutcomeEvidence(
            "terminal_text",
            "terminal_candidate",
            "success",
            0.9,
            0.95,
            "terminal_text/v1",
            {"matched_terms": ["CLEAR"]},
        )
        event = DeterministicOutcomeFusion().fuse("advance", (candidate,))
        self.assertNotEqual(event.status, "success")


if __name__ == "__main__":
    unittest.main()
