import random
import unittest
from pathlib import Path

from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_recognition import UiRecognitionMemory, _bbox_overlap_ratio


# {
#   "責務": "全候補の指紋を作る素朴な探索（高速化前の手順）で照合結果を求める。",
#   "処理": [
#     "近傍の全候補を_fingerprintと_similarityで採点する",
#     "閾値・中心化・曖昧の順に判定する"
#   ],
#   "引数": {
#     "memory": "指紋の計算に使うUI記憶",
#     "frame": "画面",
#     "saved": "保存位置",
#     "visual_id": "参照指紋",
#     "threshold": "一致とみなす類似度"
#   },
#   "戻り値": {
#     "tuple | None": "確定した位置と類似度。確定しない時はNone"
#   }
# }
def reference_match(memory, frame, saved, visual_id, threshold):
    left, top, width, height = memory._clamp_bbox(frame, saved)
    margin_x = max(1, round(width * 0.25))
    margin_y = max(1, round(height * 0.25))
    step = max(1, min(width, height) // 8)
    candidates = {}
    for dy in sorted(set(range(-margin_y, margin_y + 1, step)) | {0}):
        for dx in sorted(set(range(-margin_x, margin_x + 1, step)) | {0}):
            candidate = memory._clamp_bbox(frame, (left + dx, top + dy, width, height))
            candidates[candidate] = memory._similarity(
                visual_id, memory._fingerprint(frame, candidate)
            )
    best = max(candidates.values())
    if best < threshold:
        return None
    plateau = [key for key, value in candidates.items() if best - value <= 1e-9]
    center = memory._plateau_center(candidates, plateau)
    for candidate, similarity in candidates.items():
        if (
            similarity >= threshold
            and best - similarity <= 0.01
            and _bbox_overlap_ratio(candidate, center) < 0.5
        ):
            return None
    return center, best


# {
#   "責務": "打ち切り付きの探索が、全候補を採点する探索と同じ結果になることを確かめる。",
#   "フィールド": {
#     "試験": "unittest.TestCaseの試験メソッド群。状態は持たない"
#   },
#   "処理": ["seed固定の乱数画面と端・小さいbbox・一様画面で結果を比べる"]
# }
class UiMemoryMatchEquivalenceTest(unittest.TestCase):
    def test_pruned_search_matches_exhaustive_search(self):
        generator = random.Random(501)
        confirmed = 0
        for case in range(1500):
            memory = UiRecognitionMemory(Path("unused.json"), 2 + case % 4)
            width, height = generator.randint(8, 64), generator.randint(8, 48)
            block = generator.choice((1, 4, 8, 16, 64))
            levels = generator.choice(((0, 255), (100, 120, 140), (200,)))
            colors = {}
            pixels = bytearray()
            for y in range(height):
                for x in range(width):
                    key = (x // block, y // block)
                    if key not in colors:
                        colors[key] = bytes(
                            [generator.choice(levels) for _ in range(3)] + [255]
                        )
                    pixels += colors[key]
            frame = ScreenFrame(width, height, bytes(pixels))
            saved = (
                generator.randrange(width),
                generator.randrange(height),
                generator.randint(1, width),
                generator.randint(1, height),
            )
            clamped = memory._clamp_bbox(frame, saved)
            visual_id = memory._fingerprint(frame, clamped)
            if case % 3 == 0:
                visual_id = "".join(
                    format(min(15, int(digit, 16) + generator.randint(0, 3)), "x")
                    for digit in visual_id
                )
            if case % 50 == 0:
                visual_id = visual_id[:-1]
            threshold = generator.choice((0.0, 0.88, 0.92, 1.0))
            expected = reference_match(memory, frame, saved, visual_id, threshold)
            confirmed += expected is not None
            self.assertEqual(
                memory._best_match(frame, saved, visual_id, threshold),
                expected,
                f"case={case}",
            )
        self.assertGreater(confirmed, 100)


if __name__ == "__main__":
    unittest.main()
