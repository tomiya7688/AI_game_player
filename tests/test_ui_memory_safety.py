import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_recognition import (
    KnownUiDetector,
    UiPrototype,
    UiRecognitionMemory,
)

# {
#   "責務": "Issue #501の反例（位置変化・同輝度の別機能・偶然の一致・否定例）を決定的な合成画面で検証する。",
#   "処理": ["保存位置からずれた画面、同じ輝度の別操作、否定例、旧データを作って照合結果を確かめる"]
# }


# {
#   "責務": "指定した位置に明るい矩形を置いた、決定的な合成画面を作る。",
#   "処理": ["背景を塗り、bbox内を明るい色で塗る"],
#   "引数": {
#     "width": "画面の幅",
#     "height": "画面の高さ",
#     "bbox": "明るく塗る矩形（左、上、幅、高さ）",
#     "value": "矩形の輝度",
#     "background": "背景の輝度"
#   },
#   "戻り値": {
#     "ScreenFrame": "合成画面"
#   }
# }
def make_frame(width=20, height=12, bbox=(4, 3, 8, 4), value=255, background=0):
    pixels = bytearray(
        bytes((background, background, background, 255)) * (width * height)
    )
    left, top, region_width, region_height = bbox
    for y in range(top, top + region_height):
        for x in range(left, left + region_width):
            offset = (y * width + x) * 4
            pixels[offset : offset + 4] = bytes((value, value, value, 255))
    return ScreenFrame(width, height, bytes(pixels))


# {
#   "責務": "試験用の検出要素（button）を作る。",
#   "処理": ["固定の信頼度と文字で要素を作る"],
#   "引数": {
#     "bbox": "要素の位置（画素単位）",
#     "text": "要素の文字"
#   },
#   "戻り値": {
#     "DetectedElement": "試験用の要素"
#   }
# }
def element(bbox=(4, 3, 8, 4), text="START"):
    return DetectedElement("e", "button", bbox, "generic", 0.95, text)


# {
#   "責務": "UI記憶の位置再照合と横断昇格の安全条件を、反例を含めて検証する。",
#   "フィールド": {
#     "試験": "unittest.TestCaseの試験メソッド群。状態は持たない"
#   },
#   "処理": ["位置変化・曖昧な画面・未知ゲーム・同輝度の別操作・否定例・旧データを個別に試験する"]
# }
class UiMemorySafetyTest(unittest.TestCase):
    def test_moved_ui_is_redetected_near_saved_position(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            memory.record("game-a", make_frame(), element())
            moved = make_frame(bbox=(6, 4, 8, 4))
            found = memory.detect_game(moved, "game-a")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].bbox, (6, 4, 8, 4))

    def test_uniform_screen_is_not_confirmed_as_known_ui(self):
        # 同じ見た目が近傍に複数あると位置を決められないため、確定しない（fail-closed）
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            memory.record("game-a", make_frame(), element())
            uniform = make_frame(bbox=(0, 0, 20, 12), value=255, background=255)
            self.assertEqual(memory.detect_game(uniform, "game-a"), [])

    def test_unknown_game_has_no_false_positive(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            memory.record("game-a", make_frame(), element())
            self.assertEqual(KnownUiDetector(memory, "game-c").detect(make_frame()), [])

    def test_same_brightness_different_transition_is_not_promoted(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            memory.record("game-a", frame, element(), transition_id="menu->play")
            memory.record("game-b", frame, element(), transition_id="menu->quit")
            self.assertEqual(memory.promote_cross_game(), [])

    def test_same_brightness_without_transition_is_not_promoted(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            memory.record("game-a", frame, element())
            memory.record("game-b", frame, element())
            self.assertEqual(memory.promote_cross_game(), [])

    def test_shared_transition_is_promoted_and_transferred_when_moved(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            memory.record("game-a", frame, element(), transition_id="menu->play")
            memory.record("game-b", frame, element(), transition_id="menu->play")
            prototypes = memory.promote_cross_game()
            self.assertEqual(len(prototypes), 1)
            self.assertEqual(prototypes[0].validation, "transition_shared_v1")
            transferred = memory.detect_prototypes(make_frame(bbox=(6, 4, 8, 4)))
            self.assertEqual(len(transferred), 1)
            self.assertEqual(transferred[0].bbox, (6, 4, 8, 4))

    def test_hard_negative_with_same_appearance_blocks_promotion(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            memory.record("game-a", frame, element(), transition_id="menu->play")
            memory.record("game-b", frame, element(), transition_id="menu->play")
            memory.record(
                "game-c",
                frame,
                element(),
                sample_kind="hard_negative",
                transition_id="menu->quit",
            )
            self.assertEqual(memory.promote_cross_game(), [])

    def test_hard_negative_in_a_shared_game_blocks_promotion(self):
        # 否定例が昇格対象の遷移と同じゲーム・同じ遷移にある場合も、見た目単位で昇格を止める
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(Path(directory) / "ui_memory.json")
            frame = make_frame()
            memory.record("game-a", frame, element(), transition_id="menu->play")
            memory.record("game-b", frame, element(), transition_id="menu->play")
            memory.record(
                "game-a",
                frame,
                element(),
                sample_kind="hard_negative",
                transition_id="menu->play",
            )
            self.assertEqual(memory.promote_cross_game(), [])

    def test_legacy_prototype_loads_but_is_not_transferred(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ui_memory.json"
            legacy = {
                "samples": [],
                "prototypes": [
                    {
                        "prototype_id": "prototype-old",
                        "visual_id": "f" * 16,
                        "element_type": "button",
                        "bbox_norm": [0.2, 0.25, 0.4, 0.33],
                        "source_games": ["game-a", "game-b"],
                        "confidence": 0.9,
                        "text": None,
                    }
                ],
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            memory = UiRecognitionMemory(path)
            prototypes = memory.prototypes()
            self.assertEqual(len(prototypes), 1)
            self.assertIsNone(prototypes[0].validation)
            self.assertEqual(
                memory.detect_prototypes(make_frame(bbox=(4, 3, 8, 4))), []
            )

    def test_prototype_from_dict_accepts_missing_validation(self):
        value = UiPrototype(
            "p", "f" * 16, "button", (0.1, 0.1, 0.2, 0.2), ("a", "b"), 0.5
        ).to_dict()
        value.pop("validation")
        self.assertIsNone(UiPrototype.from_dict(value).validation)


if __name__ == "__main__":
    unittest.main()
