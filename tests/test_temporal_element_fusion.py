"""FrameWindow内の要素対応付けと統合の決定論的試験(Issue #549)。

`python tests/test_temporal_element_fusion.py --measure` で合成ノイズの計測値を出す。
"""

from __future__ import annotations

import json
import platform
import random
import statistics
import sys
import time
import tracemalloc
import unittest
from pathlib import Path

from ai_game_player.candidate_identity import iou
from ai_game_player.frame_stream import FramePacket
from ai_game_player.frame_window import FrameWindow, FrameWindowStatus
from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.temporal_element_fusion import (
    FusionMode,
    FusionPolicy,
    ReportStatus,
    TemporalElementFusion,
)

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "temporal_fusion.json").read_text("utf-8")
)


# {
#   "責務": {"_UntouchablePixels": "画素へのアクセスを失敗にする番兵"},
#   "フィールド": {}
# }
class _UntouchablePixels:
    # {
    #   "責務": {"_fail": "画素を読んだら試験を失敗させる"},
    #   "処理": ["例外を送出する"],
    #   "引数": {"args": "呼び出し引数(未使用)"},
    #   "戻り値": []
    # }
    def _fail(self, *args: object) -> None:
        raise AssertionError("pixels were read")

    __len__ = __getitem__ = __iter__ = __bytes__ = _fail


# {
#   "責務": {"_element": "fixtureの1行から検出要素を作る"},
#   "処理": ["id・矩形・confidence・source・textを割り当てる"],
#   "引数": {"row": "fixtureの要素", "kwargs": "DetectedElementの追加指定"},
#   "戻り値": {"DetectedElement": "button要素"}
# }
def _element(row: list, **kwargs: object) -> DetectedElement:
    element_id, bbox, confidence, source, text = row
    return DetectedElement(
        element_id, "button", tuple(bbox), source, confidence, text, **kwargs
    )


# {
#   "責務": {"_window": "frame_id 1からのFrameWindowを作る"},
#   "処理": ["指定の寸法と世代でpacketを並べる"],
#   "引数": {"count": "Frame数", "generations": "packetごとのsource世代", "widths": "packetごとの幅", "pixels": "bgraに入れる値"},
#   "戻り値": {"FrameWindow": "世代1のWindow"}
# }
def _window(
    count: int,
    generations: tuple[int, ...] | None = None,
    widths: tuple[int, ...] | None = None,
    pixels: object = b"",
) -> FrameWindow:
    packets = tuple(
        FramePacket(
            frame_id=i + 1,
            source_generation=generations[i] if generations else 1,
            frame=ScreenFrame(
                widths[i] if widths else 640, 480, pixels, captured_at=float(i)
            ),
        )
        for i in range(count)
    )
    status = (
        FrameWindowStatus.UNAVAILABLE
        if not packets
        else FrameWindowStatus.SINGLE
        if count == 1
        else FrameWindowStatus.WINDOW
    )
    return FrameWindow(packets, 1, "src", "scene", 1, 0.0, 0, status)


# {
#   "責務": {"_fuse": "方式を指定して統合する"},
#   "処理": ["frame_idを1から割り当てて呼び出す"],
#   "引数": {"frames": "古い順の要素tuple", "mode": "統合方式"},
#   "戻り値": {"FusionReport": "結果"}
# }
def _fuse(frames: list, mode: FusionMode = FusionMode.MAJORITY_PRESENCE):
    return TemporalElementFusion().fuse(
        _window(len(frames)),
        {i + 1: tuple(frame) for i, frame in enumerate(frames)},
        FusionPolicy("p1", mode),
    )


# {
#   "責務": {"TemporalElementFusionTest": "受入条件とGoldensを確かめる"},
#   "フィールド": {}
# }
class TemporalElementFusionTest(unittest.TestCase):
    # {
    #   "責務": {"_golden": "fixtureの1件を実行して期待値と比べる"},
    #   "処理": ["矩形は±1pxで、根拠Frame・状態・不確かさ・外れ値・対応付け失敗数を比べる"],
    #   "引数": {"name": "fixtureの名前"},
    #   "戻り値": {"FusionReport": "追加確認用の結果"}
    # }
    def _golden(self, name: str):
        case = FIXTURE[name]
        report = _fuse(
            [[_element(row) for row in frame] for frame in case["frames"]],
            FusionMode(case["mode"]),
        )
        self.assertEqual(report.status, ReportStatus.OK)
        self.assertEqual(report.policy_id, "p1")
        self.assertEqual(
            [e.element_ref for e in sorted(report.elements, key=_ref)],
            sorted(e["ref"] for e in case["expected"]),
        )
        actual = {e.element_ref: e for e in report.elements}
        for expected in case["expected"]:
            element = actual[expected["ref"]]
            for got, want in zip(element.bbox, expected["bbox"]):
                self.assertLessEqual(abs(got - want), 1, expected["ref"])
            self.assertEqual(list(element.source_frame_ids), expected["frames"])
            self.assertEqual(element.status.value, expected["status"])
            self.assertAlmostEqual(element.uncertainty, expected["uncertainty"])
            self.assertEqual(
                list(element.evidence_ref), expected["evidence"], expected["ref"]
            )
        self.assertEqual(
            [list(item) for item in report.outliers], case.get("outliers", [])
        )
        self.assertEqual(report.match_errors, case.get("match_errors", 0))
        return report

    def test_majority_two_of_three(self) -> None:
        report = self._golden("majority_two_of_three")
        first = report.elements[0]
        self.assertEqual(first.evidence_ref, ("1:a", "2:a"))
        self.assertEqual(
            first.normalized_bbox, (11 / 640, 10 / 480, 40 / 640, 20 / 480)
        )
        self.assertEqual(first.correlation_group, "ui")

    def test_text_missing_is_not_joined_without_overlap(self) -> None:
        self._golden("text_missing_without_overlap")

    def test_text_missing_with_overlap_is_joined(self) -> None:
        self._golden("text_missing_with_overlap")

    def test_bbox_outlier_excluded(self) -> None:
        self._golden("bbox_outlier")

    def test_top_two_confidence(self) -> None:
        self._golden("top_confidence_two")

    def test_best_of_burst(self) -> None:
        self._golden("best_of_burst")

    def test_median_geometry_two_disagree_is_unknown(self) -> None:
        self._golden("two_disagree")

    def test_trimmed_mean(self) -> None:
        self._golden("trimmed_mean")

    def test_duplicate_buttons_not_merged(self) -> None:
        self._golden("duplicate_buttons")

    def test_crossing_elements_unknown(self) -> None:
        self._golden("crossing_elements")

    def test_correlated_group_counts_once(self) -> None:
        report = self._golden("correlated_three_votes")
        self.assertAlmostEqual(report.elements[0].confidence, 0.6)

    def test_type_and_kind_must_match(self) -> None:
        base = _element(["a", [10, 10, 40, 20], 0.9, "ui", "OK"])
        other = _element(["a", [10, 10, 40, 20], 0.9, "ui", "OK"], kind="drag")
        self.assertEqual(len(_fuse([[base], [other]]).elements), 2)

    def test_dangerous_is_kept_even_from_outlier(self) -> None:
        row = ["a", [10, 10, 40, 20], 0.9, "ui", "OK"]
        moved = ["a", [20, 10, 40, 20], 0.9, "ui", "OK"]
        report = _fuse(
            [[_element(row)], [_element(row)], [_element(moved, dangerous=True)]]
        )
        self.assertEqual(len(report.outliers), 1)
        self.assertTrue(report.elements[0].dangerous)

    def test_scene_action_target_boundary_rejected(self) -> None:
        # Scene・Action・targetの境界はFrameWindowが切る。ここはWindow外と旧世代を混ぜない。
        row = [_element(["a", [10, 10, 40, 20], 0.9, "ui", "OK"])]
        report = TemporalElementFusion().fuse(
            _window(3, generations=(0, 1, 1)),
            {1: tuple(row), 2: tuple(row), 3: tuple(row), 99: tuple(row)},
            FusionPolicy("p1", FusionMode.MEDIAN_GEOMETRY),
        )
        self.assertEqual(report.dropped_frames, ((1, "source_generation"),))
        self.assertEqual(report.used_frames, (2, 3))
        self.assertEqual(report.elements[0].source_frame_ids, (2, 3))

    def test_geometry_mismatch_and_missing_frame_dropped(self) -> None:
        row = (_element(["a", [10, 10, 40, 20], 0.9, "ui", "OK"]),)
        report = TemporalElementFusion().fuse(
            _window(3, widths=(320, 640, 640)),
            {1: row, 3: row},
            FusionPolicy("p1", FusionMode.MAJORITY_PRESENCE),
        )
        self.assertEqual(
            report.dropped_frames, ((1, "geometry_mismatch"), (2, "no_elements"))
        )
        self.assertEqual(report.used_frames, (3,))

    def test_single_frame_passes_through(self) -> None:
        report = _fuse([[_element(["a", [10, 10, 40, 20], 0.7, "ui", "OK"])]])
        self.assertEqual(report.elements[0].status.value, "FUSED")
        self.assertEqual(report.elements[0].bbox, (10, 10, 40, 20))
        self.assertAlmostEqual(report.elements[0].confidence, 0.7)

    def test_zero_and_overflow_unknown(self) -> None:
        self.assertEqual(_fuse([[], []]).elements, ())
        self.assertEqual(_fuse([]).status, ReportStatus.UNAVAILABLE)
        many = [
            _element([f"e{i}", [i * 4, 0, 2, 2], 0.5, "ui", None]) for i in range(129)
        ]
        self.assertEqual(_fuse([many]).status, ReportStatus.OVERFLOW)
        # 全要素が不一致だと代表が増え、比較回数の上限を超える。
        frames = [
            [
                _element([f"e{i}", [i * 4, frame * 10, 2, 2], 0.5, "ui", None])
                for i in range(128)
            ]
            for frame in range(5)
        ]
        report = _fuse(frames)
        self.assertEqual(report.status, ReportStatus.OVERFLOW)
        self.assertEqual(report.elements, ())

    def test_bad_geometry_dropped(self) -> None:
        outside = _element(["out", [630, 10, 40, 20], 0.9, "ui", None])
        zero = _element(["zero", [10, 10, 40, 20], 0.9, "ui", None])
        # DetectedElementは幅0を拒否するため、検査後に壊れた入力を作る。
        object.__setattr__(zero, "bbox", (10, 10, 0, 20))
        report = _fuse([[outside, zero]])
        self.assertEqual(
            report.dropped_elements,
            (("1:out", "bad_geometry"), ("1:zero", "bad_geometry")),
        )
        self.assertEqual(report.elements, ())

    def test_invalid_arguments_rejected(self) -> None:
        policy = FusionPolicy("p1", FusionMode.BEST_OF_BURST)
        with self.assertRaises(ValueError):
            TemporalElementFusion().fuse(_window(1), {1: []}, policy)
        with self.assertRaises(ValueError):
            TemporalElementFusion().fuse(None, {}, policy)
        with self.assertRaises(ValueError):
            FusionPolicy("p1", FusionMode.BEST_OF_BURST, iou_threshold=0)

    def test_fuse_never_reads_pixels(self) -> None:
        row = (_element(["a", [10, 10, 40, 20], 0.9, "ui", "OK"]),)
        window = _window(3, pixels=_UntouchablePixels())
        policy = FusionPolicy("p1", FusionMode.MEDIAN_GEOMETRY)
        tracemalloc.start()
        try:
            report = TemporalElementFusion().fuse(
                window, {1: row, 2: row, 3: row}, policy
            )
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(report.status, ReportStatus.OK)
        # 640x480のBGRA 1枚分(約1.2MB)より十分小さいこと。
        self.assertLess(peak, 256 * 1024)


# {
#   "責務": {"_ref": "要素を参照順に並べる鍵を返す"},
#   "処理": ["element_refを取り出す"],
#   "引数": {"element": "統合要素"},
#   "戻り値": {"str": "element_ref"}
# }
def _ref(element) -> str:
    return element.element_ref


# {
#   "責務": {"_measure": "合成ノイズで単一Frameとの比較と処理時間・メモリを出す"},
#   "処理": ["固定seedで揺れ・外れ値・欠落・誤検出を作る", "正解とのIoUで改善と悪化を数える", "20要素と128要素の5Frameの時間と追加メモリを測る"],
#   "引数": [],
#   "戻り値": []
# }
def _measure() -> None:
    rng = random.Random(549)
    truth = [(20 + 120 * (i % 5), 20 + 80 * (i // 5), 60, 30) for i in range(20)]
    for mode in FusionMode:
        rng.seed(549)
        counts = dict.fromkeys(
            ("better", "worse", "same", "false_association", "recovered", "lost"), 0
        )
        for _ in range(200):
            frames = []
            for _frame in range(3):
                frame = []
                for index, (x, y, w, h) in enumerate(truth):
                    if rng.random() < 0.1:
                        continue
                    shift = 14 if rng.random() < 0.05 else 0
                    box = (x + rng.randint(-2, 2) + shift, y + rng.randint(-2, 2), w, h)
                    frame.append(
                        _element([f"t{index}", box, rng.uniform(0.5, 1), "ui", None])
                    )
                frames.append(frame)
            report = _fuse(frames, mode)
            for element in report.elements:
                ids = {ref.split(":")[1] for ref in element.evidence_ref}
                counts["false_association"] += len(ids) > 1
            for index, box in enumerate(truth):
                single = max((iou(e.bbox, box) for e in frames[-1]), default=0.0)
                fused = max(
                    (
                        iou(e.bbox, box)
                        for e in report.elements
                        if e.status.value == "FUSED"
                    ),
                    default=0.0,
                )
                if single < 0.5 <= fused:
                    counts["recovered"] += 1
                elif fused < 0.5 <= single:
                    counts["lost"] += 1
                elif fused > single + 1e-9:
                    counts["better"] += 1
                elif fused < single - 1e-9:
                    counts["worse"] += 1
                else:
                    counts["same"] += 1
        print(mode.value, counts)
    for size in (20, 128):
        frame = [
            _element([f"e{i}", [(i % 16) * 40, (i // 16) * 50, 30, 20], 0.9, "ui", "x"])
            for i in range(size)
        ]
        frames = [frame] * 5
        times = []
        for _ in range(200):
            start = time.perf_counter()
            _fuse(frames)
            times.append((time.perf_counter() - start) * 1000)
        window = _window(5)
        mapping = {i: tuple(frame) for i in range(1, 6)}
        tracemalloc.start()
        TemporalElementFusion().fuse(
            window, mapping, FusionPolicy("p1", FusionMode.MAJORITY_PRESENCE)
        )
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        q = statistics.quantiles(times, n=100)
        print(f"N={size} p50={q[49]:.2f}ms p95={q[94]:.2f}ms peak={peak / 1024:.0f}KiB")
    print(platform.python_version(), platform.processor())


if __name__ == "__main__":
    if "--measure" in sys.argv:
        _measure()
    else:
        unittest.main()
