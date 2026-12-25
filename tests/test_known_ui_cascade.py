import tempfile
import unittest
from pathlib import Path

from ai_game_player.known_ui_cascade import (
    KnownUiCascade,
    UiCascadeReference,
    brightness_fingerprint,
    fingerprint_similarity,
)
from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_recognition import UiRecognitionMemory

# 16x16の領域。4x4格子の中心画素はx,y とも 2, 6, 10, 14 になる。
BBOX = (0, 0, 16, 16)
FINGERPRINT_POINTS = {2, 6, 10, 14}


# {
#   "責務": "輝度の関数で決まるテスト用の灰色の画面を作る",
#   "処理": "各画素の輝度を関数で求め、BGRA byte列のScreenFrameを組み立てる",
#   "引数": ["width: 幅", "height: 高さ", "brightness_at: (x, y)から輝度0〜255を返す関数"],
#   "戻り値": ["ScreenFrame: テスト用の画面"]
# }
def gray_frame(width, height, brightness_at):
    pixels = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            value = brightness_at(x, y)
            offset = (y * width + x) * 4
            pixels[offset : offset + 4] = bytes([value, value, value, 255])
    return ScreenFrame(width, height, bytes(pixels))


# {
#   "責務": "左が明るく右へ向かって暗くなる基準の画面を作る",
#   "処理": "x座標に比例して輝度を下げた灰色画面を gray_frame で作る",
#   "引数": ["shift: 横方向に読むずらし量（画素）"],
#   "戻り値": ["ScreenFrame: 16x16の基準画面"]
# }
def gradient_frame(shift=0):
    return gray_frame(16, 16, lambda x, y: 255 - 16 * min(x + shift, 15))


class TestKnownUiCascade(unittest.TestCase):
    def test_fingerprint_matches_existing_ui_recognition_memory(self):
        frame = gradient_frame()
        with tempfile.TemporaryDirectory() as directory:
            memory = UiRecognitionMemory(
                Path(directory) / "memory.json", fingerprint_grid=4
            )
            expected = memory._fingerprint(frame, BBOX)
        self.assertEqual(brightness_fingerprint(frame, BBOX, 4), expected)

    def test_region_hash_of_whole_frame_equals_existing_hash(self):
        frame = gradient_frame()
        hasher = PerceptualHasher()
        self.assertEqual(hasher.hash_region(frame, (0, 0, 16, 16)), hasher.hash(frame))

    def test_translated_known_ui_matches_without_exact_fingerprint(self):
        reference_frame = gradient_frame()
        reference = UiCascadeReference(
            fingerprint=brightness_fingerprint(reference_frame, BBOX),
            dhash=PerceptualHasher().hash_region(reference_frame, BBOX),
        )
        decision = KnownUiCascade().decide(gradient_frame(shift=1), BBOX, reference)
        self.assertEqual((decision.status, decision.reason), ("match", "dhash_accept"))
        self.assertEqual(decision.stages[0].name, "fingerprint")
        self.assertGreaterEqual(decision.stages[0].score, 0.8)

    def test_hard_negative_with_same_fingerprint_is_rejected_by_dhash(self):
        reference_frame = gradient_frame()

        def hard_negative(x, y):
            # 格子の中心画素だけ参照と同じにし、それ以外の画素の輝度の向きを反転する。
            if x in FINGERPRINT_POINTS and y in FINGERPRINT_POINTS:
                return 255 - 16 * x
            return 255 - 16 * (15 - x)

        candidate = gray_frame(16, 16, hard_negative)
        reference = UiCascadeReference(
            fingerprint=brightness_fingerprint(reference_frame, BBOX),
            dhash=PerceptualHasher().hash_region(reference_frame, BBOX),
        )
        self.assertEqual(brightness_fingerprint(candidate, BBOX), reference.fingerprint)
        decision = KnownUiCascade().decide(candidate, BBOX, reference)
        self.assertEqual(
            (decision.status, decision.reason), ("no_match", "dhash_reject")
        )
        self.assertEqual(decision.stages[0].score, 1.0)
        self.assertLessEqual(decision.stages[1].score, 0.75)

    def test_ambiguous_dhash_is_undecided_and_recorded_as_ssim_not_implemented(self):
        reference_frame = gradient_frame()
        reference = UiCascadeReference(
            fingerprint=brightness_fingerprint(reference_frame, BBOX),
            dhash=PerceptualHasher().hash_region(reference_frame, BBOX),
        )

        def flip_top_row(x, y):
            # dHashの先頭行だけ向きを反転し、類似度を境界の中間（0.875）にする。
            if y == 0:
                return 255 - 16 * (15 - x)
            return 255 - 16 * x

        decision = KnownUiCascade().decide(
            gray_frame(16, 16, flip_top_row), BBOX, reference
        )
        self.assertEqual(
            (decision.status, decision.reason), ("undecided", "ssim_not_implemented")
        )
        self.assertEqual(
            [stage.decision for stage in decision.stages],
            ["pass", "ambiguous", "not_implemented"],
        )
        self.assertAlmostEqual(decision.stages[1].score, 0.875)

    def test_brightness_mismatch_stops_at_fingerprint_stage(self):
        reference_frame = gradient_frame()
        reference = UiCascadeReference(
            fingerprint=brightness_fingerprint(reference_frame, BBOX)
        )
        inverted = gray_frame(16, 16, lambda x, y: 16 * min(x, 15))
        decision = KnownUiCascade().decide(inverted, BBOX, reference)
        self.assertEqual(
            (decision.status, decision.reason), ("no_match", "fingerprint_below_min")
        )
        self.assertEqual(len(decision.stages), 1)

    def test_missing_dhash_reference_is_undecided_not_match(self):
        frame = gradient_frame()
        reference = UiCascadeReference(fingerprint=brightness_fingerprint(frame, BBOX))
        decision = KnownUiCascade().decide(frame, BBOX, reference)
        self.assertEqual(
            (decision.status, decision.reason), ("undecided", "no_perceptual_reference")
        )
        self.assertEqual(decision.stages[-1].decision, "skipped")

    def test_invalid_region_is_undecided(self):
        frame = gradient_frame()
        reference = UiCascadeReference(fingerprint=brightness_fingerprint(frame, BBOX))
        for bbox in [(0, 0, 0, 4), (10, 10, 16, 4), (-1, 0, 4, 4)]:
            with self.subTest(bbox=bbox):
                decision = KnownUiCascade().decide(frame, bbox, reference)
                self.assertEqual(
                    (decision.status, decision.reason), ("undecided", "invalid_region")
                )

    def test_reference_rejects_malformed_values(self):
        with self.assertRaises(ValueError):
            UiCascadeReference(fingerprint="abc")
        with self.assertRaises(ValueError):
            UiCascadeReference(fingerprint="0" * 16, dhash="xyz")
        with self.assertRaises(ValueError):
            UiCascadeReference(fingerprint="0" * 16, grid=1)

    def test_fingerprint_similarity_handles_length_mismatch(self):
        self.assertEqual(fingerprint_similarity("0000", "00000"), 0.0)
        self.assertEqual(fingerprint_similarity("ffff", "ffff"), 1.0)


if __name__ == "__main__":
    unittest.main()
