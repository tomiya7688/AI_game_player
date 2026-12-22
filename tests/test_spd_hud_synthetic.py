import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from ai_game_player.spd_adapter import SpdFrame
from ai_game_player.spd_hud_glyphs import (
    REGIONS,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    extract_glyphs,
)
from ai_game_player.spd_hud_recognizer import SpdHudRecognizer
from tools import spd_hud_smoke
from tests.spd_synthetic_hud import SHAPES, draw, blank_screen, png_bytes, screen, state

ALL_DIGITS = "0123456789"


# {
#   "責務": "合成の七セグ風の字形用に、差の閾値を0にした認識部を作る",
#   "処理": ["min_marginを0にして認識部を作る。確信度の閾値は既定のまま"],
#   "引数": [],
#   "戻り値": ["SpdHudRecognizer 差の閾値0の認識部"]
# }
def lenient_recognizer():
    # 規則の変更（#944）: 既定で最良と2位の差0.15以上を求めるようになった。七セグ風の合成の字形は、
    # 0と8など1本の線だけ違う字（一致率約0.89、差約0.11）があり、実機の字（異なる字どうしは約0.67）より近い。
    # 合成の字形の読み取り・桁数・PNGの経路の試験では差の判定を外し、差の判定は tests/test_spd_hud.py で確かめる。
    return SpdHudRecognizer(min_margin=0)


class SyntheticShapesTest(unittest.TestCase):
    def test_all_ten_digits_have_distinct_shapes(self):
        # 同じ形が2文字にあると、学習で「あいまい」になり読めなくなる。試験の字形自体が区別できることを保証する
        self.assertEqual(len({tuple(SHAPES[d]) for d in ALL_DIGITS}), 10)


class SyntheticRecognitionTest(unittest.TestCase):
    def learned_all_digits(self):
        recognizer = lenient_recognizer()
        # HPの「現在/最大」に0〜9が全て出るよう、2画面で学習する
        recognizer.learn(screen("12/34", "5/10", "6"), state(6, 12, 34, 1, 5))
        recognizer.learn(screen("78/90", "0/10", "1"), state(1, 78, 90, 1, 0))
        return recognizer

    def test_every_digit_is_read_back(self):
        recognizer = self.learned_all_digits()
        for hp, ht in ((12, 34), (56, 78), (90, 21), (43, 65), (87, 9)):
            values = recognizer.recognize(screen(f"{hp}/{ht}"), 0.0).values
            self.assertEqual((values["hp"], values["ht"]), (hp, ht))
        # 全数字が学習済みなので、どの2桁も読める
        for number in range(10, 100):
            self.assertEqual(
                recognizer.recognize(screen(depth=str(number)), 0.0).values["depth"],
                number,
            )

    def test_digit_count_change_nine_to_ten(self):
        # 桁が増えても（9→10）、字ごとの切り出しなので読める。学習は1桁の画面でもよい
        recognizer = lenient_recognizer()
        recognizer.learn(screen("9/9", "0/10", "9"), state(9, 9, 9, 1, 0))
        recognizer.learn(screen("10/10", "1/10", "1"), state(1, 10, 10, 1, 1))
        recognizer.learn(screen("0/10", "0/10", "0"), state(0, 0, 10, 1, 0))
        self.assertEqual(
            recognizer.recognize(screen("9/10", depth="9"), 0.0).values["hp"], 9
        )
        ten = recognizer.recognize(screen("10/10", depth="10"), 0.0)
        self.assertEqual(
            (ten.values["hp"], ten.values["ht"], ten.values["depth"]), (10, 10, 10)
        )

    def test_glyph_count_changes_with_digit_count(self):
        self.assertEqual(len(extract_glyphs(screen("9/9"), "hp")), 3)
        self.assertEqual(len(extract_glyphs(screen("10/10"), "hp")), 5)
        self.assertEqual(len(extract_glyphs(screen(depth="10"), "depth")), 2)

    def test_text_at_the_region_edges_is_cut_without_loss(self):
        # 領域の左端・右端いっぱいに描いた字も、欠けず・はみ出さずに切り出す（座標のずれの検出）
        x0, _, x1, _ = REGIONS["hp"]
        width = x1 - x0
        for left in (0, width - 6):
            pixels = blank_screen()
            draw(pixels, "hp", "0", left=left)
            glyphs = extract_glyphs(pixels, "hp")
            self.assertEqual(len(glyphs), 1)
            self.assertEqual(
                (glyphs[0].left, len(glyphs[0].bits), len(glyphs[0].bits[0])),
                (left, 9, 6),
            )

    def test_drawing_outside_the_region_is_ignored(self):
        # 領域の外（隣の項目の位置）にある同じ色の字は、読み取りに混ざらない
        pixels = screen("20/20")
        x0, y0, x1, _ = REGIONS["hp"]
        for dy in range(9):
            pixels[y0 - 12 + dy][x1 + 5] = (215, 175, 180)
            pixels[y0 + 2 + dy][x0 - 5] = (215, 175, 180)
        self.assertEqual(len(extract_glyphs(pixels, "hp")), 5)

    def test_png_path_reads_the_same_values(self):
        try:
            data = png_bytes(screen("12/34", "5/10", "6"))
        except ImportError:
            self.skipTest("Pillow not installed")
        recognizer = self.learned_all_digits()
        frame = SpdFrame(data, SCREEN_WIDTH, SCREEN_HEIGHT, 1.0, 0.0)
        values = recognizer.recognize_frame(frame).values
        self.assertEqual(values, {"hp": 12, "ht": 34, "experience": 5, "depth": 6})


class SmokeToolTest(unittest.TestCase):
    # {
    #   "責務": "煙試験の道具の認識部を、差の閾値0のlenient_recognizerへ差し替える",
    #   "処理": ["mock.patch.objectでSpdHudRecognizerの差し替えを開始する", "テスト終了後に差し替えを戻すようcleanupへ登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        # 規則の変更（#944）: 煙試験の道具は既定の認識部を使う。合成の字形は近いため、差の閾値0の認識部へ差し替える
        patcher = mock.patch.object(
            spd_hud_smoke, "SpdHudRecognizer", lenient_recognizer
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    CASES = (
        ("12/34", "5/10", "6", 12, 34, 6, 5),
        ("78/90", "0/10", "1", 78, 90, 1, 0),
        ("12/34", "5/10", "6", 12, 34, 6, 5),
    )

    def write_pairs(self, directory):
        for number, (hp, exp, depth, h, t, d, e) in enumerate(self.CASES):
            (directory / f"{number:03d}.png").write_bytes(
                png_bytes(screen(hp, exp, depth))
            )
            truth = {"depth": d, "hp": h, "ht": t, "level": 1, "experience": e}
            (directory / f"{number:03d}.json").write_text(
                json.dumps(truth), encoding="utf-8"
            )

    def test_leave_one_out_reports_json_without_wrong_reads(self):
        try:
            png_bytes(screen())
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            self.write_pairs(directory)
            output = directory / "result.json"
            with redirect_stdout(io.StringIO()):
                code = spd_hud_smoke.main([raw, "--output", str(output)])
            result = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(
            (code, result["ok"], result["pairs"], result["wrong"]), (0, True, 3, [])
        )
        # 000と002は同じ画面なので、片方を除いても読める。001は他に無い字（7・8・9・0）を含むので棄却される
        self.assertEqual(
            result["fields"]["hp"],
            {"correct": 2, "wrong": 0, "rejected": 1, "skipped": 0},
        )

    def test_evaluate_fails_on_empty_and_all_rejected_without_pillow(self):
        self.assertFalse(spd_hud_smoke.evaluate([])["ok"])  # 組0件
        only = [("a", screen("12/34", "5/10", "6"), state(6, 12, 34, 1, 5))]
        result = spd_hud_smoke.evaluate(
            only
        )  # 1組だけでは学習に使える組が無く、全て棄却
        self.assertEqual((result["wrong"], result["ok"]), ([], False))
        same = only + [("b", screen("12/34", "5/10", "6"), state(6, 12, 34, 1, 5))]
        self.assertTrue(spd_hud_smoke.evaluate(same)["ok"])

    def test_wrong_truth_is_reported_as_a_wrong_read(self):
        try:
            png_bytes(screen())
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as raw:
            directory = Path(raw)
            self.write_pairs(directory)
            truth = json.loads((directory / "002.json").read_text(encoding="utf-8"))
            truth["hp"] = 13  # 画面は12なのに正解を13にする（実機では、セーブとのずれ）
            (directory / "002.json").write_text(json.dumps(truth), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = spd_hud_smoke.main([raw])
        self.assertEqual(code, 1)

    def test_wrong_read_details_name_file_field_and_values(self):
        good = [
            ("a", screen("12/34", "5/10", "6"), state(6, 12, 34, 1, 5))
            for _ in range(2)
        ]
        bad = good + [("c", screen("12/34", "5/10", "6"), state(6, 12, 34, 1, 5))]
        # 正解のHPだけ13にした組を足す。学習が混ざるため、読んだ値と正解の食い違いが誤読として出る
        wrong_truth = good + [
            ("c", screen("12/34", "5/10", "6"), state(6, 13, 34, 1, 5))
        ]
        result = spd_hud_smoke.evaluate(wrong_truth)
        self.assertTrue(result["wrong"])
        self.assertEqual(set(result["wrong"][0]), {"file", "field", "expected", "read"})
        self.assertTrue(spd_hud_smoke.evaluate(bad)["ok"])


if __name__ == "__main__":
    unittest.main()
