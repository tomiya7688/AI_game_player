"""画面照合の部品（spd_target_finder）の試験。合成した画面だけを使い、素材の画像は使わない。"""

import random
import unittest
from unittest import mock

from ai_game_player import spd_target_finder

from ai_game_player.spd_target_finder import (
    SpdTargetFailure,
    SpdTargetFailureKind,
    SpdTargetFinder,
)

_WIDTH = 240
_HEIGHT = 160
_BUTTON_W = 48
_BUTTON_H = 32
_BACKGROUND = (40, 40, 40)


# {
#   "責務": {"_button": "区画ごとに濃淡を変えた、決定論的な合成ボタンを作る"},
#   "処理": ["固定した乱数の種から4画素角の区画の色を作る"],
#   "引数": {"seed": "乱数の種"},
#   "戻り値": {"rows": "画素の行列"}
# }
def _button(seed: int = 1) -> list[list[tuple[int, int, int]]]:
    rng = random.Random(seed)
    cells = [[rng.randrange(256) for _ in range(_BUTTON_W // 4)] for _ in range(_BUTTON_H // 4)]
    return [[(cells[y // 4][x // 4],) * 3 for x in range(_BUTTON_W)] for y in range(_BUTTON_H)]


# {
#   "責務": {"_screen": "無地の背景にボタンを指定の位置と倍率で貼った画面を作る"},
#   "処理": ["背景を塗る", "最近傍で拡大したボタンを貼る"],
#   "引数": {"placements": "(ボタン, 左, 上, 倍率)の一覧"},
#   "戻り値": {"rows": "画素の行列"}
# }
def _screen(*placements: tuple) -> list[list[tuple[int, int, int]]]:
    rows = [[_BACKGROUND] * _WIDTH for _ in range(_HEIGHT)]
    for button, left, top, scale in placements:
        for y in range(round(_BUTTON_H * scale)):
            for x in range(round(_BUTTON_W * scale)):
                rows[top + y][left + x] = button[int(y / scale)][int(x / scale)]
    return rows


# {
#   "責務": {"SpdTargetFinderTest": "位置の発見・拒否・失敗の型を確かめる"},
#   "フィールド": {"finder": "ボタンを1つ覚えた探索器"}
# }
class SpdTargetFinderTest(unittest.TestCase):
    # {
    #   "責務": {"setUp": "元の画面からボタンを覚える"},
    #   "処理": ["ボタンを貼った画面を作り、その矩形を学習する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.finder = SpdTargetFinder(scales=(0.75, 1.0, 1.25, 1.5))
        self.finder.learn("start", _screen((_button(), 20, 16, 1.0)), 20, 16, _BUTTON_W, _BUTTON_H)

    # {
    #   "責務": {"assert_found": "候補が1件で、中心と大きさが期待どおりか確かめる"},
    #   "処理": ["件数を確かめ、2画素以内の誤差で比べる"],
    #   "引数": {"found": "候補", "center": "期待する中心", "size": "期待する大きさ"},
    #   "戻り値": []
    # }
    def assert_found(self, found: tuple, center: tuple[int, int], size: tuple[int, int]) -> None:
        self.assertEqual(len(found), 1, found)
        self.assertAlmostEqual(found[0].center_x, center[0], delta=2)
        self.assertAlmostEqual(found[0].center_y, center[1], delta=2)
        self.assertEqual((found[0].width, found[0].height), size)

    def test_moved_target(self) -> None:
        for left, top in ((20, 16), (131, 97), (77, 53), (192, 128)):
            found = self.finder.find(_screen((_button(), left, top, 1.0)), "start")
            self.assert_found(found, (left + 24, top + 16), (48, 32))
            self.assertGreater(found[0].confidence, 0.99)

    def test_scaled_target(self) -> None:
        for scale in (0.75, 1.25, 1.5):
            found = self.finder.find(_screen((_button(), 101, 63, scale)), "start")
            size = (round(48 * scale), round(32 * scale))
            self.assert_found(found, (101 + size[0] // 2, 63 + size[1] // 2), size)

    def test_absent_target(self) -> None:
        self.assertEqual(self.finder.find(_screen(), "start"), ())
        self.assertEqual(self.finder.find(_screen((_button(seed=9), 90, 60, 1.0)), "start"), ())

    def test_low_confidence_is_rejected(self) -> None:
        screen = _screen((_button(), 90, 60, 1.0))
        other = _button(seed=5)
        for y in range(_BUTTON_H):
            screen[60 + y][90 : 90 + _BUTTON_W // 2] = other[y][: _BUTTON_W // 2]
        self.assertEqual(self.finder.find(screen, "start"), ())

    def test_multiple_targets(self) -> None:
        found = self.finder.find(_screen((_button(), 10, 10, 1.0), (_button(), 150, 100, 1.0)), "start")
        centers = sorted((c.center_x, c.center_y) for c in found)
        self.assertEqual(centers, [(34, 26), (174, 116)])

    # {
    #   "責務": {"test_target_beyond_top_coarse_peaks": "粗い探索で16位より下の本物も見つけることを確かめる"},
    #   "処理": ["濃淡を狭めたボタンを覚える", "粗い区画に揃えた位置に、1画素の市松模様を重ねた偽物を20個置く", "区画からずらした位置に本物を置いて探す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_target_beyond_top_coarse_peaks(self) -> None:
        button = [[(60 + v * 135 // 255,) * 3 for v, _, _ in row] for row in _button()]
        # 市松模様は区画の和ではほぼ打ち消し合い、原寸の確信度だけを下げる
        decoy = [[(v + (60 if (x + y) % 2 else -60),) * 3 for x, (v, _, _) in enumerate(row)] for y, row in enumerate(button)]
        screen = [[_BACKGROUND] * 400 for _ in range(320)]

        # {
        #   "責務": {"paste": "画面の指定の位置へ画素を貼る"},
        #   "処理": ["行ごとに置き換える"],
        #   "引数": {"source": "貼る画素", "left": "左端", "top": "上端"},
        #   "戻り値": []
        # }
        def paste(source: list, left: int, top: int) -> None:
            for y, row in enumerate(source):
                screen[top + y][left : left + len(row)] = row

        for index in range(20):
            paste(decoy, 10 + index % 5 * 75, 10 + index // 5 * 60)
        paste(button, 162, 262)
        finder = SpdTargetFinder(scales=(1.0,))
        finder.learn("start", button, 0, 0, _BUTTON_W, _BUTTON_H)
        self.assert_found(finder.find(screen, "start"), (186, 278), (48, 32))

    # {
    #   "責務": {"test_low_threshold_reaches_coarse_search": "利用者の低い閾値が、粗い探索の候補判定にも効くことを確かめる"},
    #   "処理": ["細かい市松模様に濃淡を重ねたボタンを覚える", "市松模様は同じで濃淡だけ違う画面を、閾値0.25で探す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_low_threshold_reaches_coarse_search(self) -> None:
        # 市松模様は区画の和ではほぼ打ち消し合い、粗い探索の確信度だけが原寸より低くなる
        def textured(button: list) -> list:
            return [
                [(128 + (v - 128) * 70 // 128 + (50 if (x + y) % 2 else -50),) * 3 for x, (v, _, _) in enumerate(row)]
                for y, row in enumerate(button)
            ]

        finder = SpdTargetFinder(threshold=0.25, scales=(1.0,))
        finder.learn("start", textured(_button()), 0, 0, _BUTTON_W, _BUTTON_H)
        found = finder.find(_screen((textured(_button(seed=2)), 90, 60, 1.0)), "start")
        self.assertTrue(any(abs(c.center_x - 114) <= 2 and abs(c.center_y - 76) <= 2 for c in found), found)

    # {
    #   "責務": {"test_variance_missed_by_samples": "模様が標本点の外だけにある対象も、自分自身の画面で見つけることを確かめる"},
    #   "処理": ["無地に小さな点だけがあるボタンを覚える", "同じボタンを貼った画面で探す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_variance_missed_by_samples(self) -> None:
        for left, top in ((12, 0), (27, 3), (45, 15)):
            button = [[(90,) * 3] * _BUTTON_W for _ in range(_BUTTON_H)]
            for y in range(top, top + 3):
                button[y][left : left + 3] = [(250,) * 3] * 3
            finder = SpdTargetFinder(scales=(1.0,))
            finder.learn("start", button, 0, 0, _BUTTON_W, _BUTTON_H)
            self.assert_found(finder.find(_screen((button, 101, 63, 1.0)), "start"), (125, 79), (48, 32))

    # {
    #   "責務": {"test_oversized_scale_is_not_resized": "画面に収まらない倍率は、画像を作らずに飛ばすことを確かめる"},
    #   "処理": ["2倍では収まらない画面で探し、拡大・縮小の呼び出しを調べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_oversized_scale_is_not_resized(self) -> None:
        finder = SpdTargetFinder(scales=(1.0, 2.0))
        finder.learn("start", _button(), 0, 0, _BUTTON_W, _BUTTON_H)
        screen = [row[:60] for row in _screen((_button(), 4, 4, 1.0))[:48]]
        with mock.patch.object(spd_target_finder, "_resize", wraps=spd_target_finder._resize) as resize:
            self.assert_found(finder.find(screen, "start"), (28, 20), (48, 32))
        self.assertEqual([call.args[1] for call in resize.call_args_list], [1.0])

    def test_unknown_name(self) -> None:
        self.assertEqual(self.finder.find(_screen(), "welcome"), ())

    def test_lazy_rows_are_accepted(self) -> None:
        # {
        #   "責務": {"Rows": "添字と長さだけを持つ、遅延行の代わりを表す"},
        #   "フィールド": {"rows": "画素の行列"}
        # }
        class Rows:
            # {
            #   "責務": {"__init__": "行列を保持する"},
            #   "処理": ["引数を保持する"],
            #   "引数": {"rows": "画素の行列"},
            #   "戻り値": []
            # }
            def __init__(self, rows):
                self.rows = rows

            # {
            #   "責務": {"__len__": "行数を返す"},
            #   "処理": ["行列の長さを返す"],
            #   "引数": {},
            #   "戻り値": {"length": "行数"}
            # }
            def __len__(self):
                return len(self.rows)

            # {
            #   "責務": {"__getitem__": "y行目を返す"},
            #   "処理": ["行列の行を返す"],
            #   "引数": {"y": "行番号"},
            #   "戻り値": {"row": "画素の行"}
            # }
            def __getitem__(self, y):
                return self.rows[y]

        found = self.finder.find(Rows(_screen((_button(), 60, 40, 1.0))), "start")
        self.assert_found(found, (84, 56), (48, 32))

    def test_invalid_input(self) -> None:
        screen = _screen((_button(), 20, 16, 1.0))
        cases = [
            (("a", screen, -1, 0, 30, 30), SpdTargetFailureKind.OUT_OF_BOUNDS),
            (("a", screen, 230, 0, 30, 30), SpdTargetFailureKind.OUT_OF_BOUNDS),
            (("a", screen, 0, 0, 0, 30), SpdTargetFailureKind.INVALID_SIZE),
            (("a", screen, 100, 100, 30, 30), SpdTargetFailureKind.FLAT_TEMPLATE),
            (("", screen, 20, 16, 30, 30), SpdTargetFailureKind.INVALID_NAME),
            (("a", [], 0, 0, 30, 30), SpdTargetFailureKind.INVALID_IMAGE),
        ]
        for args, kind in cases:
            with self.assertRaises(SpdTargetFailure) as caught:
                self.finder.learn(*args)
            self.assertEqual(caught.exception.kind, kind)
        with self.assertRaises(SpdTargetFailure):
            self.finder.find([screen[0], screen[1][:-1]], "start")
        for kwargs in ({"scales": ()}, {"scales": (3.0,)}, {"scales": (1.0,) * 10}, {"threshold": 0.0}):
            with self.assertRaises(SpdTargetFailure):
                SpdTargetFinder(**kwargs)


if __name__ == "__main__":
    unittest.main()
