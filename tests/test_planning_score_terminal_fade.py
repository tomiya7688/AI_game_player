"""終了表示のfade途中を得点評価に使わないことを、描画済み画素と偽OCRで検査する。"""

from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib

from ai_game_player.game_2048_board import (
    MINIMUM_BOARD_CONFIDENCE,
    Game2048BoardRecognizer,
)
from ai_game_player.screen_capture import ScreenFrame
from tools import compare_2048_windows_planning as comparison
from tools.reference_game_2048_source import SOURCE_LOCK_PATH


FIXTURES = Path(__file__).parent / "fixtures/2048/terminal-fade"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))


# {
#   責務: [load_frame: 描画資料をhash照合して復元する]
#   処理: [zlibを展開し、manifestのSHA256と寸法でScreenFrameを作る]
#   引数: [name: mid-fadeまたはsettled]
#   戻り値: [ScreenFrame: 復元した画面]
# }
def load_frame(name):
    metadata = MANIFEST["frames"][name]
    pixels = zlib.decompress((FIXTURES / f"{name}.bgra.zlib").read_bytes())
    assert sha256(pixels).hexdigest() == metadata["bgra_sha256"]
    return ScreenFrame(metadata["width"], metadata["height"], pixels)


# {
#   責務: [HeaderOcr: 文書解析ではSCOREを見落とし、局所領域だけを読める実OCRの挙動を代替する]
#   フィールド: [modes: 呼ばれた解析mode]
# }
class HeaderOcr:
    def __init__(self):
        self.modes = []

    # {
    #   責務: [recognize: modeごとの固定候補を返す]
    #   処理: [text_blockは描画資料のSCOREラベル位置、数字行は切出し中央の752を返す]
    #   引数: [frame: 解析画素, mode: 解析mode]
    #   戻り値: [list: OCR候補]
    # }
    def recognize(self, frame, *, mode="document"):
        self.modes.append(mode)
        if mode == "document":
            return []
        if mode == "text_block":
            # ラベル探索の切出しは(414, 35)起点の3倍拡大。
            box = {"x": 285, "y": 249, "width": 90, "height": 24}
            return [{"text": "SCORE", "confidence": 0.95, **box}]
        box = {
            "x": frame.width * 0.3,
            "y": frame.height * 0.3,
            "width": frame.width * 0.4,
            "height": frame.height * 0.4,
        }
        return [{"text": "752", "confidence": 0.93, **box}]


# {
#   責務: [source_of: 評価captureを指定順に返すepisodeを作る]
#   処理: [呼出しごとに次のframeを返し、回数を数える]
#   引数: [names: 返すframe名の順]
#   戻り値: [tuple: (episode, 取得したframe名の記録)]
# }
def source_of(*names):
    taken = []
    frames = iter(names)

    def capture():
        name = next(frames)
        taken.append(name)
        return load_frame(name), {"status": "fresh_evaluation_frame"}

    source = SimpleNamespace(capture_evaluation_frame=capture)
    return SimpleNamespace(source=source), taken


class TerminalFadeScoreTests(unittest.TestCase):
    def test_board_is_below_the_floor_only_while_the_overlay_is_fading(self):
        commit = json.loads(SOURCE_LOCK_PATH.read_text(encoding="utf-8"))["commit"]
        self.assertEqual(MANIFEST["source_commit"], commit)
        mid = Game2048BoardRecognizer().recognize(load_frame("mid-fade"))
        self.assertTrue(mid is None or mid.confidence < MINIMUM_BOARD_CONFIDENCE)
        settled = Game2048BoardRecognizer().recognize(load_frame("settled"))
        self.assertGreaterEqual(settled.confidence, MINIMUM_BOARD_CONFIDENCE)

    def test_terminal_mid_fade_frame_is_replaced_once_after_the_fade(self):
        episode, taken = source_of("mid-fade", "settled")
        with patch.object(comparison.time, "sleep") as sleep:
            result = comparison.evaluate_visible_score(
                episode, HeaderOcr(), terminal=True
            )
        sleep.assert_called_once_with(comparison.GAME_OVER_FADE_SETTLE_SECONDS)
        self.assertEqual(taken, ["mid-fade", "settled"])
        self.assertEqual(result["value"], 752)
        self.assertEqual(result["confidence"], 0.93)
        self.assertEqual(
            result["frame_sha256"], MANIFEST["frames"]["settled"]["bgra_sha256"]
        )
        rejected = result["capture"]["unsettled_terminal_frame"]
        self.assertEqual(
            rejected["frame_sha256"], MANIFEST["frames"]["mid-fade"]["bgra_sha256"]
        )
        self.assertLess(rejected["board_confidence"], MINIMUM_BOARD_CONFIDENCE)

    def test_still_unrecognized_frame_stays_unavailable_without_more_retries(self):
        episode, taken = source_of("mid-fade", "mid-fade")
        ocr = HeaderOcr()
        with patch.object(comparison.time, "sleep") as sleep:
            result = comparison.evaluate_visible_score(episode, ocr, terminal=True)
        sleep.assert_called_once()
        self.assertEqual(len(taken), 2)
        self.assertIsNone(result["value"])
        self.assertEqual(result["confidence"], 0)
        self.assertNotIn("text_block", ocr.modes)

    def test_settled_or_non_terminal_frame_is_captured_once(self):
        for name, terminal in (("settled", True), ("mid-fade", False)):
            with self.subTest(name=name, terminal=terminal):
                episode, taken = source_of(name)
                with patch.object(comparison.time, "sleep") as sleep:
                    result = comparison.evaluate_visible_score(
                        episode, HeaderOcr(), terminal=terminal
                    )
                sleep.assert_not_called()
                self.assertEqual(taken, [name])
                self.assertNotIn("unsettled_terminal_frame", result["capture"])


if __name__ == "__main__":
    unittest.main()
