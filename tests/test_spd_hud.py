import io
import sys
import unittest
from unittest import mock

from ai_game_player.spd_adapter import SpdFrame
from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind
from ai_game_player.spd_hud_glyphs import (
    REGIONS,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    extract_glyphs,
    is_foreground,
)
from ai_game_player.spd_hud_image import decode_png
from ai_game_player.spd_hud_recognizer import SpdHudRecognizer
from ai_game_player.spd_hud_templates import SpdGlyphTemplates
from ai_game_player.spd_save_check import SpdFieldVerdict, compare_state
from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind
from ai_game_player.spd_save_freshness import SpdSaveFreshness
from ai_game_player.spd_save_models import SpdGameState

# 試験用の架空の字形（実機の素材ではない）。文字ごとに形が違えばよい。幅6・高さ9の0/1の行列。
SHAPES = {
    "0": [
        "111111",
        "100001",
        "100001",
        "100001",
        "100001",
        "100001",
        "100001",
        "100001",
        "111111",
    ],
    "1": [
        "001100",
        "011100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "001100",
        "011110",
    ],
    "2": [
        "111111",
        "000001",
        "000001",
        "111111",
        "100000",
        "100000",
        "100000",
        "100000",
        "111111",
    ],
    "3": [
        "111111",
        "000001",
        "000001",
        "011111",
        "000001",
        "000001",
        "000001",
        "000001",
        "111111",
    ],
    "/": [
        "000001",
        "000011",
        "000110",
        "000100",
        "001100",
        "001000",
        "011000",
        "010000",
        "100000",
    ],
    "+": [
        "000000",
        "001000",
        "001000",
        "111110",
        "001000",
        "001000",
        "000000",
        "000000",
        "000000",
    ],
}
BACKGROUND = {"hp": (150, 40, 50), "exp": (242, 213, 136), "depth": (0, 0, 0)}
TEXT = {"hp": (215, 175, 180), "exp": (168, 169, 115), "depth": (205, 210, 200)}


def blank_screen():
    return [[(0, 0, 0)] * SCREEN_WIDTH for _ in range(SCREEN_HEIGHT)]


def draw(pixels, field, text, top_offset=2):
    x0, y0, x1, y1 = REGIONS[field]
    for y in range(y0, y1):
        for x in range(x0, x1):
            pixels[y][x] = (
                BACKGROUND[field] if field != "exp" or x < x0 + 20 else (15, 16, 13)
            )
    x = x0 + 40 if field != "depth" else x0 + 3
    for char in text:
        for dy, row in enumerate(SHAPES[char]):
            for dx, bit in enumerate(row):
                if bit == "1":
                    pixels[y0 + top_offset + dy][x + dx] = TEXT[field]
        x += 8
    return pixels


def screen(hp="20/20", exp="0/10", depth="1"):
    pixels = blank_screen()
    for field, text in (("hp", hp), ("exp", exp), ("depth", depth)):
        draw(pixels, field, text)
    return pixels


def state(depth=1, hp=20, ht=20, level=1, experience=0):
    return SpdGameState(
        1, depth, 0, False, "WARRIOR", hp, ht, level, experience, 10, 0, 0
    )


class SpdHudTest(unittest.TestCase):
    def learned(self):
        recognizer = SpdHudRecognizer()
        self.assertEqual(
            recognizer.learn(screen("12/20", "2/10", "3"), state(3, 12, 20, 1, 2)),
            ["hp", "depth", "exp"],
        )
        self.assertEqual(
            recognizer.learn(screen("30/30", "1/10", "1"), state(1, 30, 30, 1, 1)),
            ["hp", "depth", "exp"],
        )
        return recognizer

    def test_extract_glyphs_splits_by_dark_columns(self):
        glyphs = extract_glyphs(screen("20/20"), "hp")
        self.assertEqual(len(glyphs), 5)
        self.assertEqual({(len(g.bits), len(g.bits[0])) for g in glyphs}, {(9, 6)})

    def test_exp_bar_fill_does_not_merge_with_text(self):
        # 経験値バーの黄色い塗り（赤が緑より大きい）は前景にならず、数字がつながらない。輝度の閾値なら塗りも前景になる
        pixels = screen("20/20", "0/10")
        x0, y0, x1, y1 = REGIONS["exp"]
        self.assertEqual(len(extract_glyphs(pixels, "exp")), 4)
        self.assertTrue(
            all(pixels[y0 + 1][x] == (242, 213, 136) for x in range(x0, x0 + 20))
        )

    def test_recognizes_learned_values_with_full_confidence(self):
        recognition = self.learned().recognize(screen("21/30", "2/10", "3"), 5.5)
        self.assertEqual(
            recognition.values, {"hp": 21, "ht": 30, "experience": 2, "depth": 3}
        )
        self.assertTrue(all(c == 1.0 for c in recognition.confidences.values()))
        self.assertEqual(
            (recognition.captured_at, recognition.source), (5.5, "glyph-template")
        )

    def test_unlearned_glyph_omits_only_that_field(self):
        recognizer = SpdHudRecognizer()
        recognizer.learn(screen("20/20", "0/10", "1"), state())
        recognition = recognizer.recognize(
            screen("23/20", "0/10", "1"), 0.0
        )  # 3は未学習
        self.assertNotIn("hp", recognition.values)
        self.assertNotIn("ht", recognition.values)
        self.assertEqual(recognition.values, {"experience": 0, "depth": 1})

    def test_shield_plus_makes_hp_unreadable(self):
        recognition = self.learned().recognize(
            screen("12+2/20"), 0.0
        )  # 「+」は学習しないので読めない
        self.assertNotIn("hp", recognition.values)
        self.assertEqual(recognition.values["experience"], 0)

    # {
    #   "責務": "盾の値を与えて学習した認識部を返す試験用の補助",
    #   "処理": ["通常の学習済みの認識部を作る", "盾の画面を盾の値2で学習する"],
    #   "引数": [],
    #   "戻り値": ["SpdHudRecognizer"]
    # }
    def shield_learned(self):
        recognizer = self.learned()
        # 盾の値を与えた学習で「+」を含む字形を覚える
        self.assertEqual(
            recognizer.learn(screen("13+2/20"), state(1, 13, 20, 1, 0), shield=2),
            ["hp", "depth", "exp"],
        )
        return recognizer

    def test_shield_is_read_as_a_separate_value(self):
        recognition = self.shield_learned().recognize(screen("13+2/20"), 0.0)
        self.assertEqual(
            (
                recognition.values["hp"],
                recognition.values["ht"],
                recognition.values["shield"],
            ),
            (13, 20, 2),
        )
        self.assertEqual(
            recognition.confidences["shield"], recognition.confidences["hp"]
        )

    def test_no_shield_has_no_shield_value(self):
        recognition = self.shield_learned().recognize(screen("13/20"), 0.0)
        self.assertEqual((recognition.values["hp"], recognition.values["ht"]), (13, 20))
        self.assertNotIn("shield", recognition.values)

    def test_learn_without_shield_does_not_learn_shield_screen(self):
        recognizer = SpdHudRecognizer()
        learned = recognizer.learn(screen("13+2/20"), state(1, 13, 20, 1, 0))
        self.assertNotIn("hp", learned)
        self.assertNotIn("+", recognizer._templates.characters())

    def test_learn_with_shield_skips_when_glyph_count_differs(self):
        recognizer = SpdHudRecognizer()
        learned = recognizer.learn(screen("13/20"), state(1, 13, 20, 1, 0), shield=2)
        self.assertNotIn("hp", learned)
        self.assertNotIn("+", recognizer._templates.characters())

    def test_compare_state_uses_hp_of_shield_screen(self):
        recognition = self.shield_learned().recognize(screen("13+2/20"), 0.0)
        verdicts = compare_state(state(1, 13, 20, 1, 0), recognition.values, fresh=True)
        self.assertEqual(verdicts["hp"], SpdFieldVerdict.MATCH)

    def test_learn_skips_label_that_does_not_match_glyph_count(self):
        recognizer = SpdHudRecognizer()
        learned = recognizer.learn(screen("12+2/20"), state(1, 12, 20, 1, 0))
        self.assertEqual(learned, ["depth", "exp"])

    def test_learn_fresh_learns_only_when_the_save_is_fresh(self):
        recognizer = SpdHudRecognizer()
        freshness = SpdSaveFreshness()
        freshness.mark_saved(100)
        self.assertEqual(
            recognizer.learn_fresh(screen(), state(), freshness, 100),
            ["hp", "depth", "exp"],
        )
        freshness.note_input()  # 操作を送ったので、セーブは古い
        stale = SpdHudRecognizer()
        with self.assertRaises(SpdSaveFailure) as raised:
            stale.learn_fresh(screen(), state(), freshness, 100)
        self.assertIs(raised.exception.kind, SpdSaveFailureKind.STALE)
        self.assertEqual(
            stale.recognize(screen(), 0.0).values, {}
        )  # 何も学習されていない

    def test_learn_fresh_rejects_a_changed_save_file_even_without_input(self):
        recognizer = SpdHudRecognizer()
        freshness = SpdSaveFreshness()
        freshness.mark_saved(100)
        with self.assertRaises(SpdSaveFailure) as raised:
            recognizer.learn_fresh(screen(), state(), freshness, 101)
        self.assertIn("changed", raised.exception.detail)

    def test_learn_skips_experience_above_level_one(self):
        recognizer = SpdHudRecognizer()
        self.assertEqual(recognizer.learn(screen(), state(level=2)), ["hp", "depth"])

    def test_low_confidence_is_rejected(self):
        recognizer = self.learned()
        pixels = screen("20/20")
        x0, y0, _, _ = REGIONS["hp"]
        pixels[y0 + 2][x0 + 40] = (0, 0, 0)  # 最初の字の1画素が欠ける
        self.assertNotIn("hp", recognizer.recognize(pixels, 0.0).values)
        loose = SpdHudRecognizer(
            min_confidence=0.9
        )  # 閾値を下げれば、1画素の欠けは許容される
        loose.learn(screen("20/20"), state())
        self.assertEqual(loose.recognize(pixels, 0.0).values["hp"], 20)

    def test_different_vertical_position_is_not_matched(self):
        recognizer = self.learned()
        pixels = blank_screen()
        draw(pixels, "hp", "12/20", top_offset=4)
        self.assertNotIn("hp", recognizer.recognize(pixels, 0.0).values)

    def test_empty_regions_return_no_values(self):
        recognition = self.learned().recognize(blank_screen(), 0.0)
        self.assertEqual((recognition.values, recognition.confidences), ({}, {}))

    def test_templates_report_characters_and_match(self):
        templates = SpdGlyphTemplates()
        glyphs = extract_glyphs(screen("20/20"), "hp")
        self.assertFalse(templates.learn(glyphs, "20/2"))
        self.assertTrue(templates.learn(glyphs, "20/20"))
        self.assertEqual(templates.characters(), {"2", "0", "/"})
        self.assertEqual(templates.match(glyphs[0]), ("2", 1.0))

    def test_recognition_values_feed_compare_state(self):
        recognition = self.learned().recognize(screen("12/20", "2/10", "3"), 0.0)
        verdicts = compare_state(state(3, 12, 20, 1, 2), recognition.values, fresh=True)
        self.assertEqual(verdicts["hp"], SpdFieldVerdict.MATCH)
        self.assertEqual(verdicts["depth"], SpdFieldVerdict.MATCH)
        wrong = compare_state(state(3, 13, 20, 1, 2), recognition.values, fresh=True)
        self.assertEqual(wrong["hp"], SpdFieldVerdict.MISMATCH)

    def test_same_shape_learned_as_two_characters_is_ambiguous(self):
        templates = SpdGlyphTemplates()
        glyphs = extract_glyphs(screen("20/20"), "hp")
        templates.learn(glyphs, "20/20")
        templates.learn([glyphs[0]], "7")  # 同じ形に別の文字
        self.assertEqual(templates.match(glyphs[0]), (None, 0.0))
        self.assertEqual(templates.match(glyphs[1])[0], "0")

    def test_foreground_boundaries(self):
        self.assertFalse(is_foreground("hp", 0, 140))
        self.assertTrue(is_foreground("hp", 0, 141))
        self.assertTrue(is_foreground("exp", 151, 141))  # 差10は前景
        self.assertFalse(is_foreground("exp", 152, 141))  # 差11は除く
        self.assertFalse(is_foreground("depth", 100, 141))

    def test_confidence_at_threshold_is_accepted_and_above_is_rejected(self):
        x0, y0, _, _ = REGIONS["hp"]
        broken = screen("20/20")
        broken[y0 + 2][x0 + 40] = (
            0,
            0,
            0,
        )  # 最初の字（6×9=54画素）の1画素が欠け、一致率は53/54
        at_threshold = SpdHudRecognizer(min_confidence=53 / 54)
        at_threshold.learn(screen("20/20"), state())
        self.assertEqual(at_threshold.recognize(broken, 0.0).values["hp"], 20)
        above = SpdHudRecognizer(min_confidence=0.99)
        above.learn(screen("20/20"), state())
        self.assertNotIn("hp", above.recognize(broken, 0.0).values)

    def test_two_digit_depth_is_read(self):
        recognizer = SpdHudRecognizer()
        recognizer.learn(screen(depth="1"), state(depth=1))
        self.assertEqual(
            recognizer.recognize(screen(depth="11"), 0.0).values["depth"], 11
        )

    def test_pixels_of_wrong_size_are_rejected(self):
        recognizer = self.learned()
        for bad in (
            [],
            [[(0, 0, 0)] * 10 for _ in range(10)],
            [[(0, 0, 0)] * SCREEN_WIDTH] * (SCREEN_HEIGHT - 1),
        ):
            for call in (
                lambda: recognizer.recognize(bad, 0.0),
                lambda: recognizer.learn(bad, state()),
            ):
                with self.assertRaises(SpdHudFailure) as raised:
                    call()
                self.assertEqual(raised.exception.kind, SpdHudFailureKind.SIZE_MISMATCH)

    def test_ragged_rows_in_a_region_are_rejected(self):
        recognizer = self.learned()
        for field in REGIONS:
            ragged = screen()
            row = REGIONS[field][1] + 3
            for bad_row in (
                [],
                [(0, 0, 0)] * REGIONS[field][2],
                [(0, 0, 0)] * (SCREEN_WIDTH + 1),
            ):  # 空・領域の右端までしかない・長すぎる
                ragged[row] = bad_row
                self.assert_size_rejected(recognizer, ragged)

    def assert_size_rejected(self, recognizer, pixels):
        for call in (
            lambda: recognizer.recognize(pixels, 0.0),
            lambda: recognizer.learn(pixels, state()),
        ):
            with self.assertRaises(SpdHudFailure) as raised:
                call()
            self.assertEqual(raised.exception.kind, SpdHudFailureKind.SIZE_MISMATCH)

    def test_missing_pillow_is_a_typed_failure(self):
        with mock.patch.dict(sys.modules, {"PIL": None}):
            with self.assertRaises(SpdHudFailure) as raised:
                decode_png(b"")
        self.assertEqual(raised.exception.kind, SpdHudFailureKind.PILLOW_MISSING)

    def test_invalid_min_confidence_rejected(self):
        for value in (0, -0.1, 1.1):
            with self.assertRaises(ValueError):
                SpdHudRecognizer(value)

    def test_decode_png_roundtrip_and_failures(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        pixels = screen("12/20", "2/10", "3")
        image = Image.new("RGB", (SCREEN_WIDTH, SCREEN_HEIGHT))
        image.putdata([p for row in pixels for p in row])
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        recognizer = self.learned()
        frame = SpdFrame(buffer.getvalue(), SCREEN_WIDTH, SCREEN_HEIGHT, 7.0, 0.1)
        self.assertEqual(recognizer.recognize_frame(frame).values["hp"], 12)
        self.assertEqual(
            recognizer.learn_frame(frame, state(3, 12, 20, 1, 2)),
            ["hp", "depth", "exp"],
        )
        small = io.BytesIO()
        Image.new("RGB", (10, 10)).save(small, "PNG")
        with self.assertRaises(SpdHudFailure) as size:
            decode_png(small.getvalue())
        self.assertEqual(size.exception.kind, SpdHudFailureKind.SIZE_MISMATCH)
        with self.assertRaises(SpdHudFailure) as broken:
            decode_png(b"not a png")
        self.assertEqual(broken.exception.kind, SpdHudFailureKind.IMAGE_UNREADABLE)


if __name__ == "__main__":
    unittest.main()
