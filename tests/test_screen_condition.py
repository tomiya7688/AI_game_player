"""Issue #385 の曖昧画面条件matcherの決定的な単体テスト。"""

import json
import unittest

from ai_game_player.condition_list_evaluator import (
    ConditionState,
    SessionSignals,
    evaluate_condition_list,
)
from ai_game_player.condition_list_model import parse_condition_list
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.models import ScreenObservation
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.screen_condition_matcher import (
    MatchProfile,
    ScreenConditionMatcher,
)
from ai_game_player.screen_condition_model import (
    MatchStatus,
    SceneCandidate,
    ScreenCondition,
    ScreenExample,
)

REFERENCE_HASH = "0f0f0f0f0f0f0f0f"
# 3bit違いの近い画面。
NEAR_HASH = "0f0f0f0f0f0f0f08"
# 全bit反転の別の画面。
FAR_HASH = "f0f0f0f0f0f0f0f0"
EXAMPLE = ScreenExample("result", REFERENCE_HASH)


# {
#   "責務": "observe: fixtureの観測を作る",
#   "処理": "OCR候補を指定した時はocr_textにも同じ文字を入れる。",
#   "引数": "texts: (文字, 確信度, x) の列, features: 追加のfeatures",
#   "戻り値": "ScreenObservation: 観測"
# }
def observe(texts=(), **features):
    if texts:
        features["ocr_candidates"] = [
            {
                "text": text,
                "confidence": conf,
                "x": x,
                "y": 0,
                "width": 10,
                "height": 10,
            }
            for text, conf, x in texts
        ]
    return ScreenObservation("s", 640, 480, [text for text, _, _ in texts], features)


# {
#   "責務": "judge: 条件を組み立てて1回判定する",
#   "処理": "既定profileのmatcherで判定する。",
#   "引数": "observation: 観測, scene: Scene候補, clues: 条件の手がかり",
#   "戻り値": "ScreenMatch: 判定結果"
# }
def judge(observation, scene=None, **clues):
    return ScreenConditionMatcher().match(
        ScreenCondition("result_screen", **clues), observation, scene
    )


# {
#   "責務": "ScreenConditionTest: 曖昧画面条件の入力契約と3値判定を確かめる試験群",
#   "フィールド": []
# }
class ScreenConditionTest(unittest.TestCase):
    def test_description_only_is_unknown(self):
        result = judge(observe([("RESULT", 0.99, 0)]), description="リザルト画面")
        self.assertIs(result.status, MatchStatus.UNKNOWN)
        self.assertEqual(result.reason, "semantic_judgement_required")
        self.assertIsNone(result.to_match_result().matched)
        self.assertEqual(result.confidence, 0.0)

    def test_example_only_tolerates_small_difference(self):
        result = judge(observe(perceptual_hash=NEAR_HASH), examples=(EXAMPLE,))
        self.assertIs(result.status, MatchStatus.MATCHED)
        self.assertGreaterEqual(result.confidence, 0.8)
        self.assertIn("example:result", result.evidence[0].provenance)

    def test_description_with_example(self):
        clues = {"description": "リザルト画面", "examples": (EXAMPLE,)}
        near = judge(observe(perceptual_hash=NEAR_HASH), **clues)
        far = judge(observe(perceptual_hash=FAR_HASH), **clues)
        self.assertIs(near.status, MatchStatus.MATCHED)
        # 自然文を評価できないため、例と違うだけでは未成立にしない
        self.assertIs(far.status, MatchStatus.UNKNOWN)

    def test_different_screen_is_not_matched(self):
        result = judge(observe(perceptual_hash=FAR_HASH), examples=(EXAMPLE,))
        self.assertIs(result.status, MatchStatus.NOT_MATCHED)
        self.assertIs(result.to_match_result().matched, False)

    def test_middle_similarity_is_unknown(self):
        result = judge(observe(perceptual_hash="0f0f0f0f0f0ff0f0"), examples=(EXAMPLE,))
        self.assertIs(result.status, MatchStatus.UNKNOWN)

    def test_unusable_hash_is_unknown(self):
        for value in (None, "zz", "0000000000000000", 5):
            result = judge(observe(perceptual_hash=value), examples=(EXAMPLE,))
            self.assertIs(result.status, MatchStatus.UNKNOWN, value)

    def test_ocr_hint(self):
        found = judge(observe([("Stage  Result", 0.95, 0)]), ocr_hints=("RESULT",))
        self.assertIs(found.status, MatchStatus.MATCHED)
        weak = judge(observe([("RESULT", 0.5, 0)]), ocr_hints=("RESULT",))
        self.assertIs(weak.status, MatchStatus.UNKNOWN)
        missing = judge(observe([("MENU", 0.99, 0)]), ocr_hints=("RESULT",))
        self.assertIs(missing.status, MatchStatus.UNKNOWN)

    def test_plain_ocr_text_without_candidates(self):
        observation = ScreenObservation("s", 640, 480, ["LOGIN"], {})
        result = judge(observation, ocr_hints=("login",))
        self.assertIs(result.status, MatchStatus.MATCHED)

    def test_roi_limits_ocr_and_ui(self):
        observation = observe(
            [("RESULT", 0.99, 500)],
            detected_elements=[
                {"element_type": "button", "confidence": 1.0, "bbox": [500, 0, 10, 10]}
            ],
        )
        result = judge(
            observation,
            ocr_hints=("RESULT",),
            ui_hints=("button",),
            roi=(0, 0, 100, 100),
        )
        self.assertIs(result.status, MatchStatus.UNKNOWN)

    def test_ui_is_supporting_evidence(self):
        elements = [
            {"element_type": "button", "confidence": 1.0, "bbox": [0, 0, 10, 10]}
        ]
        alone = judge(observe(detected_elements=elements), ui_hints=("button",))
        self.assertIs(alone.status, MatchStatus.UNKNOWN)
        # OCRだけでは0.774で不足し、UIの裏付けで閾値を超える
        both = judge(
            observe([("RESULT", 0.86, 0)], detected_elements=elements),
            ocr_hints=("RESULT",),
            ui_hints=("button",),
        )
        self.assertIs(both.status, MatchStatus.MATCHED)

    def test_scene_candidate(self):
        observation = observe()
        clues = {"scene_hints": ("ending",)}
        cases = (
            (SceneCandidate("ending", 0.9), MatchStatus.MATCHED),
            (SceneCandidate("menu", 0.9), MatchStatus.NOT_MATCHED),
            (SceneCandidate("menu", 0.5), MatchStatus.UNKNOWN),
            (None, MatchStatus.UNKNOWN),
        )
        for scene, expected in cases:
            self.assertIs(judge(observation, scene, **clues).status, expected, scene)

    def test_conflicting_evidence_is_unknown(self):
        result = judge(
            observe([("RESULT", 0.99, 0)], perceptual_hash=FAR_HASH),
            examples=(EXAMPLE,),
            ocr_hints=("RESULT",),
        )
        self.assertIs(result.status, MatchStatus.UNKNOWN)
        self.assertEqual(result.reason, "conflicting_evidence")
        self.assertEqual(
            {item.polarity.value for item in result.evidence}, {"positive", "negative"}
        )

    def test_missing_signal_blocks_not_matched(self):
        result = judge(
            observe(perceptual_hash=FAR_HASH),
            examples=(EXAMPLE,),
            ocr_hints=("RESULT",),
        )
        self.assertIs(result.status, MatchStatus.UNKNOWN)

    def test_unconfirmed_hint_blocks_not_matched(self):
        # OCRの読み落としがあり得るため、例と違うだけでは未成立にしない
        result = judge(
            observe([("MENU", 0.99, 0)], perceptual_hash=FAR_HASH),
            examples=(EXAMPLE,),
            ocr_hints=("RESULT",),
        )
        self.assertIs(result.status, MatchStatus.UNKNOWN)

    def test_profile_rejects_unsafe_thresholds(self):
        invalid = (
            {"accept_confidence": 0.0},
            {"accept_confidence": 1.1},
            {"accept_confidence": float("nan")},
            {"similar_at_least": 0.0},
            {"different_confidence": 0.0},
            {"scene_contradiction_at_least": 0.0},
            {"different_at_most": 0.9},
            {"ui_strength": -0.1},
            {"corroboration_bonus": True},
            {"version": " "},
        )
        for values in invalid:
            with self.assertRaises(ValueError, msg=values):
                MatchProfile(**values)

    def test_zero_confidence_evidence_does_not_corroborate(self):
        button = [{"element_type": "button", "confidence": 0, "bbox": [0, 0, 1, 1]}]
        observation = observe([("RESULT", 0.86, 0)], detected_elements=button)
        clues = {"ocr_hints": ("RESULT",), "ui_hints": ("button",)}
        ui_zero = judge(observation, **clues)
        self.assertIs(ui_zero.status, MatchStatus.UNKNOWN)
        clues = {"ocr_hints": ("RESULT",), "scene_hints": ("ending",)}
        scene_zero = judge(observation, SceneCandidate("ending", 0), **clues)
        self.assertIs(scene_zero.status, MatchStatus.UNKNOWN)
        ocr_zero = judge(
            observe([("RESULT", 0, 0)]),
            SceneCandidate("ending", 0.77),
            **clues,
        )
        self.assertIs(ocr_zero.status, MatchStatus.UNKNOWN)

    def test_roi_rejects_non_positive_boxes(self):
        for size in ((0, 10), (10, 0), (-10, 10), (10, -10)):
            observation = observe(
                ocr_candidates=[
                    {"text": "RESULT", "confidence": 1.0, "bbox": [50, 50, *size]}
                ]
            )
            result = judge(observation, ocr_hints=("RESULT",), roi=(0, 0, 100, 100))
            self.assertIs(result.status, MatchStatus.UNKNOWN, size)

    def test_broken_features_are_unknown(self):
        observation = ScreenObservation(
            "s",
            640,
            480,
            [],
            {
                "ocr_candidates": [1, {"text": "RESULT", "confidence": float("nan")}],
                "detected_elements": "broken",
            },
        )
        result = judge(observation, ocr_hints=("RESULT",), ui_hints=("button",))
        self.assertIs(result.status, MatchStatus.UNKNOWN)

    def test_trace_is_serializable_without_screen_text(self):
        result = judge(
            observe([("RESULT secret words", 0.99, 0)]), ocr_hints=("RESULT",)
        )
        trace = json.dumps(result.to_dict())
        self.assertIn("screen-match-v1", trace)
        self.assertNotIn("secret", trace)

    def test_example_from_frame(self):
        # 列ごとに明暗を交互にしたBGRA画面
        row = b"".join(bytes([v, v, v, 255]) for v in (200, 10) * 5)[: 9 * 4]
        frame = ScreenFrame(9, 8, row * 8)
        example = ScreenExample.from_frame("stripes", frame)
        result = judge(
            observe(perceptual_hash=example.perceptual_hash), examples=(example,)
        )
        self.assertIs(result.status, MatchStatus.MATCHED)
        # 実際の観測が作るhashと同じ方式であることを確かめる
        analyzed = judge(FrameAnalyzer().analyze(frame), examples=(example,))
        self.assertIs(analyzed.status, MatchStatus.MATCHED)
        with self.assertRaises(ValueError):
            ScreenExample.from_frame("flat", ScreenFrame(9, 8, bytes(9 * 8 * 4)))

    def test_invalid_conditions_are_rejected(self):
        invalid = (
            {},
            {"description": "  "},
            {"description": "x" * 501},
            {"ocr_hints": ("a",)},
            {"ocr_hints": ["RESULT"]},
            {"ocr_hints": ("ok",) * 17},
            {"examples": (EXAMPLE, EXAMPLE)},
            {"examples": (EXAMPLE,), "roi": (0, 0, 1, 1)},
            {"ocr_hints": ("ok",), "roi": (0, 0, 0, 1)},
        )
        for clues in invalid:
            with self.assertRaises(ValueError, msg=clues):
                ScreenCondition("c", **clues)
        with self.assertRaises(ValueError):
            SceneCandidate("menu", float("nan"))
        with self.assertRaises(ValueError):
            ScreenExample("bad", "xyz")

    def test_condition_list_confirms_over_frames(self):
        rules = parse_condition_list(
            json.dumps(
                {
                    "schema_version": 1,
                    "rules": [
                        {
                            "rule_id": "result_screen",
                            "when": {"kind": "matcher", "matcher_id": "result_screen"},
                            "then": "COMPLETE",
                        }
                    ],
                }
            )
        )
        match = judge(observe(perceptual_hash=NEAR_HASH), examples=(EXAMPLE,))
        signals = SessionSignals(matchers={"result_screen": match.to_match_result()})
        state = ConditionState()
        actions = []
        for now in range(3):
            decision, state = evaluate_condition_list(rules, signals, state, now)
            actions.append(decision.action)
        self.assertEqual(actions[:2], [None, None])
        self.assertEqual(actions[2].value, "COMPLETE")


if __name__ == "__main__":
    unittest.main()
