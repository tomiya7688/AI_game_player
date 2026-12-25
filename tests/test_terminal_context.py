import tempfile
import unittest
from pathlib import Path

from ai_game_player.engine import GamePlayerEngine
from ai_game_player.execution_receipt import ExecutionReceipt
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.models import ActionCandidate
from ai_game_player.screen_capture import ScreenFrame

from ai_game_player.models import ScreenObservation
from ai_game_player.outcome_detectors import TerminalTextDetector
from ai_game_player.outcome_fusion import DeterministicOutcomeFusion, OutcomeDetector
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


# {
#   "責務": "本番のOCR結果形式（features の ocr_results）で画面観測を組み立てる",
#   "処理": "1行のOCR結果（文字・bbox・確信度・frame_id）と、任意の状態・署名を持つ観測を作る",
#   "引数": {
#     "screen_id": "Sceneの識別子",
#     "text": "OCR行の文字",
#     "bbox": "文字の矩形 (x, y, 幅, 高さ)",
#     "state": "構造化状態。無ければNone",
#     "frame_id": "フレームID",
#     "confidence": "OCRの確信度"
#   },
#   "戻り値": "ScreenObservation: 本番形式の観測"
# }
def production_observation(
    screen_id, text, bbox, *, state=None, frame_id="frame", confidence=0.95
):
    features = {
        "signature": f"{screen_id}|{text}|{state}",
        "ocr_results": [
            {
                "text": text,
                "bbox": list(bbox),
                "confidence": confidence,
                "source": "ocr",
                "model": "test-model",
                "frame_id": frame_id,
            }
        ],
    }
    if state is not None:
        features["state"] = state
    return ScreenObservation(screen_id, 320, 200, [text], features)


CENTER = (100, 80, 120, 40)
CORNER = (5, 5, 60, 20)


class TestProductionTerminal(unittest.TestCase):
    def test_centered_success_with_state_change_is_confirmed(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = production_observation("menu", "VICTORY", CENTER, state={"progress": 2})
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertEqual(event.status, "success")
        terminal = [item for item in event.evidence if item.signal == "terminal"]
        self.assertEqual(terminal[0].details["context"]["role"], "scene_center")

    def test_centered_failure_with_state_change_is_confirmed(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = production_observation(
            "menu", "GAME OVER", CENTER, state={"progress": 2}
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertEqual(event.status, "failure")

    def test_centered_success_with_second_frame_is_confirmed_without_state(self):
        before = production_observation("menu", "PLAYING", CORNER)
        after = production_observation("menu", "VICTORY", CENTER, frame_id="frame-2")
        followup = production_observation("menu", "VICTORY", CENTER, frame_id="frame-3")
        event = OutcomeDetector().detect(before, "finish", after, (followup,))
        self.assertEqual(event.status, "success")

    def test_single_frame_without_state_change_stays_unknown(self):
        before = production_observation("menu", "PLAYING", CORNER)
        after = production_observation("menu", "VICTORY", CENTER)
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertNotEqual(event.status, "success")
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))

    def test_failure_without_state_change_stays_unknown(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 2}
        )
        after = production_observation(
            "menu", "GAME OVER", CENTER, state={"progress": 2}
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertNotEqual(event.status, "failure")

    def test_corner_text_is_not_a_scene_centre_terminal(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = production_observation("menu", "VICTORY", CORNER, state={"progress": 2})
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))

    def test_button_text_is_never_terminal_in_production(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = production_observation(
            "menu", "CLEAR CACHE", CENTER, state={"progress": 2}
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))

    def test_second_frame_on_other_scene_does_not_count(self):
        before = production_observation("menu", "PLAYING", CORNER)
        after = production_observation("menu", "VICTORY", CENTER)
        followup = production_observation("other", "VICTORY", CENTER)
        event = OutcomeDetector().detect(before, "finish", after, (followup,))
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))

    def test_text_without_ocr_results_fails_closed(self):
        before = ScreenObservation(
            "menu", 320, 200, ["PLAYING"], {"state": {"progress": 1}}
        )
        after = ScreenObservation(
            "menu", 320, 200, ["VICTORY"], {"state": {"progress": 2}}
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))

    def test_result_without_bbox_fails_closed(self):
        after = ScreenObservation(
            "menu",
            320,
            200,
            ["VICTORY"],
            {
                "state": {"progress": 2},
                "ocr_results": [{"text": "VICTORY", "confidence": 0.95}],
            },
        )
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))


class TestEngineTerminal(unittest.TestCase):
    def test_engine_path_confirms_centered_terminal_with_state_change(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = production_observation("menu", "VICTORY", CENTER, state={"progress": 2})
        candidates = [ActionCandidate("advance", "click", "ADVANCE", 50, 50, 0.9)]
        with tempfile.TemporaryDirectory() as directory:
            engine = GamePlayerEngine(Path(directory))
            first = engine.step(before, candidates)
            receipt = ExecutionReceipt(
                first.snapshot_id,
                first.action_id,
                0,
                before.screen_id,
                str(before.features.get("signature", "")),
                "executed",
                True,
            )
            engine.record_execution_receipt(before, receipt)
            engine.complete_execution_observation(after, 0)
            engine.step(after, candidates)
            trace = engine.trace.recent()
        self.assertEqual(trace[0]["action_outcome"]["status"], "success")


# {
#   "責務": "単語単位のOCR結果を、同じ行の単語を含む観測として組み立てる",
#   "処理": "単語ごとのOCR項目（文字・bbox・確信度・提供元）を ocr_results に入れた観測を作る",
#   "引数": {
#     "screen_id": "Sceneの識別子",
#     "words": "単語の一覧。各要素は (文字, bbox, 提供元)",
#     "state": "構造化状態。無ければNone"
#   },
#   "戻り値": "ScreenObservation: 単語単位の本番形式の観測"
# }
def word_observation(screen_id, words, *, state=None):
    results = [
        {
            "text": text,
            "bbox": list(bbox),
            "confidence": 0.9,
            "source": source,
            "model": "test-model",
            "frame_id": "frame",
        }
        for text, bbox, source in words
    ]
    features = {"signature": f"{screen_id}|{words}|{state}", "ocr_results": results}
    if state is not None:
        features["state"] = state
    return ScreenObservation(
        screen_id, 320, 200, [text for text, _, _ in words], features
    )


class TestWordLevelOcr(unittest.TestCase):
    def test_words_on_one_row_join_into_a_terminal_line(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = word_observation(
            "menu",
            [
                ("GAME", (100, 80, 60, 40), "tesseract"),
                ("OVER", (165, 80, 70, 40), "tesseract"),
            ],
            state={"progress": 2},
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertEqual(event.status, "failure")

    def test_stage_clear_split_into_words_is_success(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = word_observation(
            "menu",
            [
                ("STAGE", (100, 80, 70, 40), "tesseract"),
                ("CLEAR", (175, 80, 80, 40), "tesseract"),
            ],
            state={"progress": 2},
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertEqual(event.status, "success")

    def test_adjacent_words_that_form_a_button_label_stay_non_terminal(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = word_observation(
            "menu",
            [
                ("CLEAR", (100, 80, 80, 40), "tesseract"),
                ("CACHE", (185, 80, 60, 40), "tesseract"),
            ],
            state={"progress": 2},
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))


class TestDuplicateOcr(unittest.TestCase):
    def test_same_text_at_same_place_from_two_providers_counts_once(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = word_observation(
            "menu",
            [("VICTORY", CENTER, "tesseract"), ("VICTORY", CENTER, "other-ocr")],
            state={"progress": 2},
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertEqual(event.status, "success")

    def test_duplicate_does_not_hide_a_real_conflict(self):
        before = production_observation(
            "menu", "PLAYING", CORNER, state={"progress": 1}
        )
        after = word_observation(
            "menu",
            [
                ("VICTORY", CENTER, "tesseract"),
                ("VICTORY", CENTER, "other-ocr"),
                ("GAME OVER", (100, 140, 120, 30), "tesseract"),
            ],
            state={"progress": 2},
        )
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))


# {
#   "責務": "標準のTesseract Adapterと同じく recognize だけを持つ偽のOCRを表す",
#   "フィールド": {"text": "認識結果として返す文字"}
# }
class FakeStandardOcr:
    def __init__(self, text):
        self.text = text

    # {
    #   "責務": "固定の文字を1件返す（標準経路のrecognizeの代わり）",
    #   "処理": "文字が VICTORY なら中央、それ以外は角の矩形で1件の候補を返す",
    #   "引数": {"frame": "解析する画面（使わない）"},
    #   "戻り値": "list[dict]: 座標付きのOCR候補1件"
    # }
    def recognize(self, frame):
        x, y, width, height = CENTER if self.text == "VICTORY" else CORNER
        return [
            {
                "text": self.text,
                "x": x,
                "y": y,
                "width": width,
                "height": height,
                "confidence": 0.9,
            }
        ]


class TestStandardOcrPath(unittest.TestCase):
    # {
    #   "責務": "偽のOCRを使い、標準経路のFrameAnalyzerでObservationを作る",
    #   "処理": "黒い画面を作り、FrameAnalyzerで解析する",
    #   "引数": {"text": "偽のOCRが返す文字", "screen_id": "Scene ID"},
    #   "戻り値": "ScreenObservation: 標準経路の観測"
    # }
    def analyze(self, text, screen_id="menu"):
        frame = ScreenFrame(320, 200, bytes(320 * 200 * 4))
        return FrameAnalyzer(ocr=FakeStandardOcr(text)).analyze(frame, screen_id)

    def test_standard_recognizer_observation_carries_ocr_results(self):
        observation_value = self.analyze("VICTORY")
        results = observation_value.features["ocr_results"]
        self.assertEqual(results[0]["text"], "VICTORY")
        self.assertEqual(
            results[0]["bbox"], [CENTER[0], CENTER[1], CENTER[2], CENTER[3]]
        )
        self.assertEqual(results[0]["source"], "FakeStandardOcr")
        self.assertAlmostEqual(results[0]["confidence"], 0.9)

    def test_standard_path_confirms_centred_terminal_on_second_frame(self):
        before = self.analyze("PLAYING")
        after = self.analyze("VICTORY")
        followup = self.analyze("VICTORY")
        event = OutcomeDetector().detect(before, "finish", after, (followup,))
        self.assertEqual(event.status, "success")

    def test_standard_path_single_frame_without_state_stays_unknown(self):
        before = self.analyze("PLAYING")
        after = self.analyze("VICTORY")
        event = OutcomeDetector().detect(before, "finish", after)
        self.assertFalse(any(item.signal == "terminal" for item in event.evidence))


if __name__ == "__main__":
    unittest.main()
