import unittest

from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.screen_capture import ScreenFrame


# {
#   "責務": "輝度の関数で決まる灰色のテスト用画面を作る",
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


class TestPerceptualHasher(unittest.TestCase):
    def test_uniform_frame_hashes_to_all_zero_bits(self):
        frame = gray_frame(18, 16, lambda x, y: 128)
        self.assertEqual(PerceptualHasher().hash(frame), "0000000000000000")

    def test_descending_brightness_sets_every_bit(self):
        frame = gray_frame(9, 8, lambda x, y: 255 - x * 10)
        self.assertEqual(PerceptualHasher().hash(frame), "ffffffffffffffff")

    def test_ascending_brightness_clears_every_bit(self):
        frame = gray_frame(9, 8, lambda x, y: x * 10)
        self.assertEqual(PerceptualHasher().hash(frame), "0000000000000000")

    def test_single_pixel_frame_is_clamped_to_origin(self):
        frame = gray_frame(1, 1, lambda x, y: 77)
        self.assertEqual(PerceptualHasher().hash(frame), "0000000000000000")

    def test_hash_is_fixed_width_lowercase_hex(self):
        frame = gray_frame(5, 3, lambda x, y: (x * 50 + y * 7) % 256)
        value = PerceptualHasher().hash(frame)
        self.assertEqual(len(value), 16)
        self.assertEqual(value, value.lower())
        int(value, 16)

    def test_similarity_is_one_for_identical_hashes(self):
        hasher = PerceptualHasher()
        self.assertEqual(hasher.similarity("00ff00ff00ff00ff", "00ff00ff00ff00ff"), 1.0)

    def test_similarity_is_zero_for_complementary_hashes(self):
        hasher = PerceptualHasher()
        self.assertEqual(hasher.similarity("0000000000000000", "ffffffffffffffff"), 0.0)

    def test_similarity_counts_differing_bits(self):
        hasher = PerceptualHasher()
        self.assertAlmostEqual(
            hasher.similarity("0000000000000000", "0000000000000001"), 63 / 64
        )

    def test_similarity_rejects_malformed_hashes(self):
        hasher = PerceptualHasher()
        malformed = ("abc", "0" * 17, "g" * 16, "")
        for value in malformed:
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "16 hexadecimal"):
                    hasher.similarity(value, "0" * 16)
                with self.assertRaisesRegex(ValueError, "16 hexadecimal"):
                    hasher.similarity("0" * 16, value)
