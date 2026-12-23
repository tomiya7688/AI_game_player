import unittest
from dataclasses import FrozenInstanceError

from ai_game_player.change_snapshot import (
    ChangeSnapshot,
    CoverageRecord,
    CoverageStatus,
    ElementSnapshot,
    ObservationRef,
    ObservedScalar,
    SnapshotStatus,
    TimingStatus,
)
from ai_game_player.localized_change import BatchStatus, ChangeKind, compare

FULL = (0, 0, 1000, 1000)


# {
#   "責務": {"el": "手書きの要素を作る"},
#   "処理": ["既定値へ指定の値を上書きする"],
#   "引数": {"bbox": "位置", "ref": "要素ID", "fields": "上書きする項目"},
#   "戻り値": {"ElementSnapshot": "要素"}
# }
def el(bbox=(0, 0, 20, 20), ref="a", **fields):
    values = dict(
        ref=ref,
        kind="click",
        element_type="button",
        bbox=bbox,
        text=None,
        value=None,
        semantic_key=None,
        confidence=0.9,
        source="fixture",
        correlation_group=None,
    )
    values.update(fields)
    return ElementSnapshot(**values)


# {
#   "責務": {"snap": "前後いずれかの手書きSnapshotを作る"},
#   "処理": ["前後で時刻とframeを進め、coverageの状態に合わせて全体のstatusを決める"],
#   "引数": {"elements": "要素の列", "after": "後の側ならTrue", "covered": "画面全体を完全に確認したならTrue", "scalars": "数値の列", "ref_overrides": "観測参照の上書き"},
#   "戻り値": {"ChangeSnapshot": "観測"}
# }
def snap(*elements, after=False, covered=True, scalars=(), **ref_overrides):
    values = dict(
        session_id="session",
        target_id="target",
        source_id="source",
        source_generation=0,
        action_generation=0,
        frame_id="f2" if after else "f1",
        frame_sequence=2 if after else 1,
        screen_id="screen",
        state_signature="sig",
        captured_ns=200 if after else 100,
        clock_id="clock",
        timing_status=TimingStatus.VERIFIED,
        scene_id="scene",
        coordinate_space="screen",
        width=1000,
        height=1000,
    )
    values.update(ref_overrides)
    record = (
        CoverageRecord(FULL, CoverageStatus.COMPLETE, "cap", "ev", False)
        if covered
        else CoverageRecord(FULL, CoverageStatus.UNKNOWN, None, None, None)
    )
    return ChangeSnapshot(
        ref=ObservationRef(**values),
        elements=tuple(elements),
        scalars=tuple(scalars),
        coverage=(record,),
        status=SnapshotStatus.COMPLETE if covered else SnapshotStatus.UNKNOWN,
        reasons=() if covered else ("coverage_unknown",),
    )


# {
#   "責務": {"kinds": "差分の種類の列を取り出す"},
#   "処理": ["changesの順にkindを並べる"],
#   "引数": {"batch": "比較結果"},
#   "戻り値": {"list": "種類の列"}
# }
def kinds(batch):
    return [change.kind for change in batch.changes]


# {
#   "責務": {"grid": "重ならない要素を指定数だけ格子状に作る"},
#   "処理": ["40px間隔で16列に並べる"],
#   "引数": {"count": "件数", "shift": "横へずらす量", "drop": "縦へずらす量"},
#   "戻り値": {"list": "要素の列"}
# }
def grid(count, shift=0, drop=0):
    return [
        el(((i % 16) * 40 + shift, (i // 16) * 40 + drop, 20, 20), ref=f"e{i}")
        for i in range(count)
    ]


# {
#   "責務": {"LocalizedChangeTest": "設計書の受入条件を手書きfixtureで確かめる"},
#   "フィールド": {}
# }
class LocalizedChangeTest(unittest.TestCase):
    # {
    #   "責務": {"test_moved": "小さな移動がMOVEDになることを確かめる"},
    #   "処理": ["2pxずらした要素を比べ、位置・根拠・確信度・statusを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_moved(self):
        batch = compare(
            snap(el(confidence=0.9)),
            snap(el((2, 0, 20, 20), confidence=0.4), after=True),
        )
        self.assertEqual(kinds(batch), [ChangeKind.MOVED])
        change = batch.changes[0]
        self.assertEqual(change.before_bbox, (0, 0, 20, 20))
        self.assertEqual(change.after_bbox, (2, 0, 20, 20))
        self.assertEqual(change.confidence, 0.4)
        self.assertEqual(change.reason, "bbox_differs")
        self.assertEqual(change.evidence_refs, ("f1:element:a", "f2:element:a"))
        self.assertEqual(batch.status, BatchStatus.COMPLETE)
        self.assertEqual(batch.reasons, ())
        with self.assertRaises(FrozenInstanceError):
            change.kind = ChangeKind.UNKNOWN

    # {
    #   "責務": {"test_value_and_text_changed": "数値と文字の差分を確かめる"},
    #   "処理": ["scoreの100から110、StartからPauseを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_value_and_text_changed(self):
        batch = compare(
            snap(el(value=100, semantic_key="score")),
            snap(el(value=110, semantic_key="score"), after=True),
        )
        self.assertEqual(kinds(batch), [ChangeKind.VALUE_CHANGED])
        change = batch.changes[0]
        self.assertEqual((change.before_value, change.after_value), (100, 110))
        self.assertEqual(change.semantic_key, "score")

        batch = compare(snap(el(text="Start")), snap(el(text="Pause"), after=True))
        self.assertEqual(kinds(batch), [ChangeKind.TEXT_CHANGED])
        change = batch.changes[0]
        self.assertEqual((change.text_before, change.text_after), ("Start", "Pause"))

        same = compare(
            snap(el(text="Start  Game")), snap(el(text="start game"), after=True)
        )
        self.assertEqual(same.changes, ())
        self.assertEqual(same.status, BatchStatus.COMPLETE)

    # {
    #   "責務": {"test_missing_text_or_value": "片側だけの欠けを変化と断定しないことを確かめる"},
    #   "処理": ["文字と数値が片側だけの組を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_text_or_value(self):
        batch = compare(
            snap(el(text="Start", value=1, semantic_key="hp")),
            snap(el(), after=True),
        )
        self.assertEqual(kinds(batch), [ChangeKind.UNOBSERVABLE] * 2)
        self.assertEqual(batch.status, BatchStatus.PARTIAL)
        self.assertEqual(batch.reasons, ("text_unobserved", "value_unobserved"))

    # {
    #   "責務": {"test_tie_is_unknown": "同名ボタンの競合を保留し、勝者を作らないことを確かめる"},
    #   "処理": ["同じ距離の2候補と、その成分の全要素がUNKNOWNになることを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_tie_is_unknown(self):
        batch = compare(
            snap(el((10, 0, 20, 20), ref="a", text="OK")),
            snap(
                el((6, 0, 20, 20), ref="b", text="OK"),
                el((14, 0, 20, 20), ref="a", text="OK"),
                after=True,
            ),
        )
        self.assertEqual(kinds(batch), [ChangeKind.UNKNOWN] * 3)
        self.assertEqual(batch.status, BatchStatus.PARTIAL)
        self.assertEqual(batch.reasons, ("ambiguous_association",))

    # {
    #   "責務": {"test_tie_is_judged_against_the_best": "1位でない候補どうしの同点を競合にしないことを確かめる"},
    #   "処理": ["同一位置の1位と、互いに同点の2候補を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_tie_is_judged_against_the_best(self):
        batch = compare(
            snap(el((0, 0, 40, 40))),
            snap(
                el((0, 0, 40, 40), ref="b"),
                el((6, 0, 40, 40), ref="c"),
                el((0, 6, 40, 40), ref="d"),
                after=True,
            ),
        )
        self.assertEqual(kinds(batch), [ChangeKind.APPEARED] * 2)
        self.assertEqual(batch.status, BatchStatus.COMPLETE)

    # {
    #   "責務": {"test_equal_value_without_key": "意味キーが無くても同じ数値は変化なしになることを確かめる"},
    #   "処理": ["同じ数値で意味キーの無い前後を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_equal_value_without_key(self):
        batch = compare(snap(el(value=5)), snap(el(value=5), after=True))
        self.assertEqual((batch.changes, batch.status), ((), BatchStatus.COMPLETE))

    # {
    #   "責務": {"test_same_id_far_is_not_matched": "IDだけでは対応しないことを確かめる"},
    #   "処理": ["同じIDで遠い位置の要素が消失と出現になることを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_same_id_far_is_not_matched(self):
        batch = compare(
            snap(el((0, 0, 10, 10))), snap(el((80, 80, 10, 10)), after=True)
        )
        self.assertEqual(kinds(batch), [ChangeKind.DISAPPEARED, ChangeKind.APPEARED])

    # {
    #   "責務": {"test_type_mismatch_is_not_matched": "kindか型が違えば対応しないことを確かめる"},
    #   "処理": ["同じ位置でkindとelement_typeを変えて比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_type_mismatch_is_not_matched(self):
        for fields in ({"kind": "drag"}, {"element_type": "icon"}):
            batch = compare(snap(el()), snap(el(**fields), after=True))
            self.assertEqual(
                kinds(batch), [ChangeKind.DISAPPEARED, ChangeKind.APPEARED]
            )

    # {
    #   "責務": {"test_thresholds": "IoUと中心距離の閾値ちょうどを確かめる"},
    #   "処理": ["IoUが0.5の組、距離が最小辺の1/4の同名組、それを超える組を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_thresholds(self):
        batch = compare(snap(el((0, 0, 30, 10))), snap(el((10, 0, 30, 10)), after=True))
        self.assertEqual(kinds(batch), [ChangeKind.MOVED])
        # 同じ文字でもIoUが低く中心が遠い組は対応しない
        small = el((100, 100, 8, 40), text="x")
        batch = compare(snap(el((100, 100, 40, 8), text="x")), snap(small, after=True))
        self.assertEqual(kinds(batch), [ChangeKind.DISAPPEARED, ChangeKind.APPEARED])
        # IoUが0.5未満でも、同じ文字で中心距離が閾値(2px)ちょうどなら対応する
        for x, expected in ((6, ChangeKind.MOVED), (7, ChangeKind.DISAPPEARED)):
            # 幅8の正方形と、同じ中心からずらした幅24の正方形（IoUは0.5未満）
            batch = compare(
                snap(el((100, 100, 8, 8), text="x")),
                snap(el((92 + x - 4, 92, 24, 24), text="x"), after=True),
            )
            self.assertEqual(kinds(batch)[0], expected)

    # {
    #   "責務": {"test_absence_requires_coverage": "不在の証明がcoverageに依存することを確かめる"},
    #   "処理": ["完全・不明・一部の範囲で消失と出現を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_absence_requires_coverage(self):
        self.assertEqual(
            kinds(compare(snap(el()), snap(after=True))), [ChangeKind.DISAPPEARED]
        )
        self.assertEqual(
            kinds(compare(snap(), snap(el(), after=True))), [ChangeKind.APPEARED]
        )
        batch = compare(snap(el()), snap(after=True, covered=False))
        self.assertEqual(kinds(batch), [ChangeKind.UNOBSERVABLE])
        self.assertEqual(batch.status, BatchStatus.UNKNOWN)
        self.assertIn("after_unknown", batch.reasons)

        # 対象を含まないCOMPLETEな範囲だけでは不在を証明しない
        after = snap(after=True)
        narrow = CoverageRecord(
            (500, 500, 10, 10), CoverageStatus.COMPLETE, "cap", "ev", False
        )
        after = ChangeSnapshot(
            after.ref, (), (), (narrow,), SnapshotStatus.COMPLETE, ()
        )
        self.assertEqual(kinds(compare(snap(el()), after)), [ChangeKind.UNOBSERVABLE])

    # {
    #   "責務": {"test_unknown_coverage_is_not_no_op": "範囲不明の空の差分を無効操作と読めないことを確かめる"},
    #   "処理": ["同じ要素の前後をcoverage不明で比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_coverage_is_not_no_op(self):
        batch = compare(
            snap(el(), covered=False), snap(el(), after=True, covered=False)
        )
        self.assertEqual(batch.changes, ())
        self.assertEqual(batch.status, BatchStatus.UNKNOWN)

    # {
    #   "責務": {"test_preconditions": "比較の前提が崩れた組をUNKNOWNにすることを確かめる"},
    #   "処理": ["参照の各項目、時刻、順序、frameを1つずつ崩して理由を照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_preconditions(self):
        cases = [
            ({name: "other"}, f"ref_mismatch:{name}")
            for name in ("session_id", "target_id", "source_id", "clock_id")
        ]
        cases += [
            ({name: 9}, f"ref_mismatch:{name}")
            for name in ("source_generation", "action_generation")
        ]
        cases += [
            ({"coordinate_space": "window"}, "ref_mismatch:coordinate_space"),
            ({"width": 999}, "ref_mismatch:width"),
            ({"height": 999}, "ref_mismatch:height"),
            ({"captured_ns": 100}, "time_not_advanced"),
            ({"frame_sequence": 1}, "frame_order_invalid"),
            ({"frame_id": "f1"}, "frame_not_advanced"),
            ({"timing_status": TimingStatus.UNKNOWN}, "time_unverified"),
        ]
        for overrides, reason in cases:
            with self.subTest(reason=reason):
                batch = compare(snap(el()), snap(after=True, **overrides))
                self.assertEqual(batch.status, BatchStatus.UNKNOWN)
                self.assertEqual(batch.changes, ())
                self.assertIn(reason, batch.reasons)

        after = snap(after=True)
        untrusted = ChangeSnapshot(
            after.ref,
            (),
            (),
            after.coverage,
            SnapshotStatus.UNKNOWN,
            ("signature_mismatch",),
        )
        batch = compare(snap(el()), untrusted)
        self.assertEqual((batch.changes, batch.reasons), ((), ("after_untrusted",)))
        with self.assertRaises(ValueError):
            compare(snap(), None)

    # {
    #   "責務": {"test_scene": "sceneの変化と不明の扱いを確かめる"},
    #   "処理": ["異なるsceneは場面差分だけ、不明は対応付けを続けてPARTIALにする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_scene(self):
        batch = compare(snap(el()), snap(el(), after=True, scene_id="other"))
        self.assertEqual(kinds(batch), [ChangeKind.SCENE_CHANGED])
        self.assertIsNone(batch.changes[0].before_ref)
        batch = compare(snap(el()), snap(el(), after=True, scene_id=None))
        self.assertEqual(batch.changes, ())
        self.assertEqual(
            (batch.status, batch.reasons), (BatchStatus.PARTIAL, ("scene_unknown",))
        )

    # {
    #   "責務": {"test_state_scalars": "比べない状態数値の差を黙って捨てないことを確かめる"},
    #   "処理": ["要素に紐づかないscoreを変えて比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_state_scalars(self):
        old, new = (
            ObservedScalar("score", value, None, None, "state", "f")
            for value in (100, 110)
        )
        batch = compare(snap(scalars=[old]), snap(scalars=[new], after=True))
        self.assertEqual(batch.status, BatchStatus.PARTIAL)
        self.assertEqual(batch.reasons, ("state_scalars_not_compared",))

    # {
    #   "責務": {"test_capacity_boundary": "128件は完全、129件は上限超過になることを確かめる"},
    #   "処理": ["要素数と差分数の両方の境界と、超過時に不在を断定しないことを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_capacity_boundary(self):
        batch = compare(snap(*grid(128)), snap(*grid(128, 2), after=True))
        self.assertEqual(batch.status, BatchStatus.COMPLETE)
        self.assertEqual(kinds(batch), [ChangeKind.MOVED] * 128)

        batch = compare(snap(*grid(129)), snap(*grid(129, 2), after=True))
        self.assertEqual(batch.status, BatchStatus.PARTIAL)
        self.assertIn("capacity", batch.reasons)
        self.assertLessEqual(len(batch.changes), 128)
        self.assertNotIn(ChangeKind.APPEARED, kinds(batch))
        self.assertNotIn(ChangeKind.DISAPPEARED, kinds(batch))

        # 要素は上限内でも差分が129件になる場合
        batch = compare(snap(*grid(64)), snap(*grid(65, 0, 400), after=True))
        self.assertEqual(len(batch.changes), 128)
        self.assertIn("capacity", batch.reasons)
        self.assertNotIn(ChangeKind.DISAPPEARED, kinds(batch))

    # {
    #   "責務": {"test_order_is_irrelevant": "入力順を入れ替えても結果が同じことを確かめる"},
    #   "処理": ["移動・競合・超過を含む列を逆順にして比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_order_is_irrelevant(self):
        for count in (10, 129):
            olds, news = grid(count), grid(count, 2)
            self.assertEqual(
                compare(snap(*olds), snap(*news, after=True)),
                compare(snap(*olds[::-1]), snap(*news[::-1], after=True)),
            )
        twins = [el(ref="x"), el(ref="y")]
        self.assertEqual(
            compare(snap(*twins), snap(el((2, 0, 20, 20)), after=True)),
            compare(snap(*twins[::-1]), snap(el((2, 0, 20, 20)), after=True)),
        )

    # {
    #   "責務": {"test_none_and_empty_keys_are_ordered": "Noneと空文字の意味キーだけが違う要素でも順序に依存しないことを確かめる"},
    #   "処理": ["同じIDと位置の2要素を入れ替えて比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_none_and_empty_keys_are_ordered(self):
        pair = [el(semantic_key=None), el(semantic_key="")]
        self.assertEqual(
            compare(snap(*pair), snap(after=True)),
            compare(snap(*pair[::-1]), snap(after=True)),
        )


if __name__ == "__main__":
    unittest.main()
