import unittest

from ai_game_player import hint_context as hc
from ai_game_player import hint_refinement as hr

KIND = hc.HintKind
STRENGTH = hc.HintStrength
SCOPE = hc.HintScope
SOURCE = hc.HintSource
DECISION = hc.FreshnessDecision

DETECTOR = hc.HintProvenance(SOURCE.DETECTOR, "detector-1")
HOST = hc.HintProvenance(SOURCE.HOST_CONFIG, "host-1")
GENERATION = hc.HintGeneration(frame=3, snapshot=2, turn=5, action=7)
BOX = hc.BoundingBox(0, 0, 100, 100)
INSIDE = (10, 10)
OUTSIDE = (500, 500)
NOW_FRESH = 2000
VERSION = 2


# {
#   "責務": ["既定の版つきHintContextを作り、テストごとに項目と時刻を差し替えられるようにする"],
#   "処理": ["版・発行時刻・ttl・世代の既定値で HintContext を作り、items だけを引数から受け取る"],
#   "引数": ["items: 入れるHint項目の列", "version: 版番号", "issued: 発行時刻（ms）", "ttl: 有効期間（ms）", "generation: 世代"],
#   "戻り値": ["HintContext: 検証済みのHint Context"]
# }
def _context(
    items=(), *, version=VERSION, issued=1000, ttl=5000, generation=GENERATION
):
    return hc.HintContext(
        context_id="ctx-1",
        version=version,
        envelope_id="env-1",
        scene_id="scene-1",
        scene_confidence=0.9,
        issued_at_ms=issued,
        ttl_ms=ttl,
        generation=generation,
        items=tuple(items),
    )


# {
#   "責務": ["候補を作る。点と対象を省略できるようにする"],
#   "処理": ["CandidateRef を作る。point が None なら ROI 判定の対象外になる"],
#   "引数": ["candidate_id: 候補ID", "target_id: 対象ID（任意）", "point: 画面上の点（任意）"],
#   "戻り値": ["CandidateRef: 検証済みの候補"]
# }
def _cand(candidate_id, target_id=None, point=INSIDE):
    return hc.CandidateRef(candidate_id, target_id=target_id, point=point)


# {
#   "責務": ["HARDまたはSOFTの項目を作る。HARDはHOST_CONFIG出所・確信度1.0にする"],
#   "処理": ["種類ごとに必要な値を入れて HintItem を作る"],
#   "引数": ["item_id: 項目ID", "kind: 種類", "strength: 強さ", "confidence: 確信度", "fields: 追加フィールド"],
#   "戻り値": ["HintItem: 検証済みの項目"]
# }
def _item(item_id, kind, strength=STRENGTH.SOFT, confidence=0.9, **fields):
    provenance = HOST if strength is STRENGTH.HARD else DETECTOR
    return hc.HintItem(
        item_id=item_id,
        kind=kind,
        strength=strength,
        scope=SCOPE.STAGE,
        confidence=confidence,
        provenance=provenance,
        **fields,
    )


# {
#   "責務": ["鮮度が有効な条件で build_refinement_plan を呼ぶ"],
#   "処理": ["現在時刻・版・世代を有効な値に固定し、候補・安全ブロック・Context を渡す"],
#   "引数": ["candidates: 候補の列", "context: Hint Context", "safety_blocked: 安全ブロックIDの集合"],
#   "戻り値": ["RefinementPlan: 反映計画"]
# }
def _plan(candidates, context, safety_blocked=frozenset()):
    return hr.build_refinement_plan(
        candidates,
        safety_blocked=safety_blocked,
        context=context,
        now_ms=NOW_FRESH,
        expected_version=VERSION,
        current=GENERATION,
    )


# {
#   "責務": ["RefinementPlanTests: build_refinement_plan の反映・注記・要求・不変条件を試験する"],
#   "フィールド": ["なし（unittest.TestCase の試験メソッドだけを持つ）"]
# }
class RefinementPlanTests(unittest.TestCase):
    # {
    #   "責務": ["Hint Contextの鮮度が有効でない時に何も反映しないことを確かめる"],
    #   "処理": ["版違い・期限切れ・発行前・世代違い・形式版違いの各条件で、順位・提案・要求が入力のままかを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_stale_contexts_reflect_nothing(self) -> None:
        hard_exclude = _item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1")
        det = _item("det-1", KIND.DETECTOR, detector_ref="ocr-a")
        roi = _item("roi-1", KIND.ROI, STRENGTH.HARD, box=BOX)
        candidates = [_cand("c1", "t1"), _cand("c2", "t2")]
        ctx = _context([hard_exclude, det, roi])
        cases = {
            "version": dict(
                now_ms=NOW_FRESH, expected_version=VERSION + 1, current=GENERATION
            ),
            "expired": dict(now_ms=7000, expected_version=VERSION, current=GENERATION),
            "not_yet_valid": dict(
                now_ms=500, expected_version=VERSION, current=GENERATION
            ),
            "generation": dict(
                now_ms=NOW_FRESH,
                expected_version=VERSION,
                current=hc.HintGeneration(frame=4, snapshot=2, turn=5, action=7),
            ),
        }
        for name, kwargs in cases.items():
            with self.subTest(name=name):
                plan = hr.build_refinement_plan(
                    candidates, safety_blocked=frozenset(), context=ctx, **kwargs
                )
                self.assertNotEqual(plan.freshness, DECISION.ACCEPTED)
                self.assertFalse(plan.reflected)
                self.assertEqual(plan.ordered_ids, ("c1", "c2"))
                self.assertEqual(plan.demoted, {})
                self.assertEqual(plan.detector_refs, ())
                self.assertEqual(plan.roi_boxes, ())
                self.assertFalse(plan.reobserve_requested)
                self.assertFalse(plan.extra_detector_requested)

    # {
    #   "責務": ["形式版違いも反映されないことを確かめる"],
    #   "処理": ["期待する形式版を変えて鮮度を外し、何も反映されないことを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_schema_mismatch_reflects_nothing(self) -> None:
        ctx = _context([_item("det-1", KIND.DETECTOR, detector_ref="ocr-a")])
        plan = hr.build_refinement_plan(
            [_cand("c1")],
            safety_blocked=frozenset(),
            context=ctx,
            now_ms=NOW_FRESH,
            expected_version=VERSION,
            current=GENERATION,
            expected_schema_version=hc.SCHEMA_VERSION + 1,
        )
        self.assertEqual(plan.freshness, DECISION.SCHEMA_MISMATCH)
        self.assertEqual(plan.detector_refs, ())

    # {
    #   "責務": ["HARD EXCLUDEが候補を落とさず、順位を下げるだけであることを確かめる"],
    #   "処理": ["対象t1へのHARD EXCLUDEで、c1が残ったまま末尾へ回ることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_hard_exclude_keeps_candidate_but_demotes(self) -> None:
        ctx = _context([_item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1")])
        plan = _plan([_cand("c1", "t1"), _cand("c2", "t2")], ctx)
        self.assertEqual(plan.ordered_ids, ("c2", "c1"))
        self.assertEqual(plan.demoted, {"c1": "hard_exclude"})
        self.assertEqual(plan.excluded, {})

    # {
    #   "責務": ["HARD ROIの外の候補が落ちず末尾へ回ることを確かめる"],
    #   "処理": ["ROI外の点を持つc2が ordered_ids に残り、理由 hard_roi_outside で注記されることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_hard_roi_outside_is_demoted_not_dropped(self) -> None:
        ctx = _context([_item("roi-1", KIND.ROI, STRENGTH.HARD, box=BOX)])
        plan = _plan([_cand("c1", point=INSIDE), _cand("c2", point=OUTSIDE)], ctx)
        self.assertEqual(plan.ordered_ids, ("c1", "c2"))
        self.assertEqual(plan.demoted, {"c2": "hard_roi_outside"})

    # {
    #   "責務": ["低確信度のSOFT EXCLUDEが候補を消さないことを確かめる"],
    #   "処理": ["確信度0.1のSOFT EXCLUDEで、c1が ordered_ids に残ることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_low_confidence_soft_exclude_keeps_candidate(self) -> None:
        ctx = _context([_item("ex-1", KIND.EXCLUDE, target_id="t1", confidence=0.1)])
        plan = _plan([_cand("c1", "t1"), _cand("c2", "t2")], ctx)
        self.assertEqual(set(plan.ordered_ids), {"c1", "c2"})
        self.assertLess(plan.scores["c1"], plan.scores["c2"])

    # {
    #   "責務": ["SOFT PRIORITYが順位だけを変え、候補を消さないことを確かめる"],
    #   "処理": ["t2へのPRIORITYでc2が先頭になり、件数が変わらないことを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_soft_priority_orders_without_removing(self) -> None:
        ctx = _context([_item("pr-1", KIND.PRIORITY, target_id="t2", priority=90)])
        plan = _plan([_cand("c1", "t1"), _cand("c2", "t2")], ctx)
        self.assertEqual(plan.ordered_ids, ("c2", "c1"))
        self.assertEqual(plan.demoted, {})

    # {
    #   "責務": ["同点の候補が入力順を保つことを確かめる"],
    #   "処理": ["Hint項目なしで3候補を渡し、入力順のままかを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_equal_scores_keep_input_order(self) -> None:
        plan = _plan([_cand("c1"), _cand("c2"), _cand("c3")], _context())
        self.assertEqual(plan.ordered_ids, ("c1", "c2", "c3"))

    # {
    #   "責務": ["MODAL内の候補が前に出ることを確かめる"],
    #   "処理": ["modal box の内側にあるc2が先頭になり、modal_boxes に1件入ることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_modal_box_ranks_inside_candidates_first(self) -> None:
        ctx = _context([_item("md-1", KIND.MODAL, box=BOX)])
        plan = _plan([_cand("c1", point=OUTSIDE), _cand("c2", point=INSIDE)], ctx)
        self.assertEqual(plan.ordered_ids, ("c2", "c1"))
        self.assertEqual(plan.modal_boxes, (BOX,))

    # {
    #   "責務": ["MODAL内でもHARD違反の候補は末尾に残ることを確かめる"],
    #   "処理": ["modal内のc1がHARD EXCLUDEの対象なら、c1が末尾へ回ることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_modal_does_not_lift_hard_demoted_candidate(self) -> None:
        ctx = _context(
            [
                _item("md-1", KIND.MODAL, box=BOX),
                _item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1"),
            ]
        )
        plan = _plan(
            [_cand("c1", "t1", point=INSIDE), _cand("c2", "t2", point=OUTSIDE)], ctx
        )
        self.assertEqual(plan.ordered_ids, ("c2", "c1"))

    # {
    #   "責務": ["検出器の提案が重複なく並ぶことを確かめる"],
    #   "処理": ["同じdetector_refを2項目で持つContextから、重複を除いて並べ替えたタプルを得る"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_detector_refs_are_sorted_and_unique(self) -> None:
        ctx = _context(
            [
                _item("det-1", KIND.DETECTOR, detector_ref="ocr-b"),
                _item("det-2", KIND.DETECTOR, detector_ref="ocr-a"),
                _item("det-3", KIND.DETECTOR, detector_ref="ocr-a"),
            ]
        )
        plan = _plan([_cand("c1")], ctx)
        self.assertEqual(plan.detector_refs, ("ocr-a", "ocr-b"))

    # {
    #   "責務": ["ROIの箱がOCR ROIの提案として集まることを確かめる"],
    #   "処理": ["HARDとSOFTのROIがどちらも roi_boxes に入ることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_roi_boxes_are_collected(self) -> None:
        other = hc.BoundingBox(200, 200, 50, 50)
        ctx = _context(
            [
                _item("roi-1", KIND.ROI, STRENGTH.HARD, box=BOX),
                _item("roi-2", KIND.ROI, box=other),
            ]
        )
        plan = _plan([_cand("c1")], ctx)
        self.assertEqual(plan.roi_boxes, (BOX, other))

    # {
    #   "責務": ["Over-filterの閾値の直下では要求されないことを確かめる"],
    #   "処理": ["5候補中3件（0.6）がHARD違反なら reobserve を要求しないことを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_overfilter_below_threshold_does_not_request(self) -> None:
        ctx = _context([_item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1")])
        candidates = [_cand(f"c{i}", "t1" if i <= 3 else "t9") for i in range(1, 6)]
        plan = _plan(candidates, ctx)
        self.assertEqual(len(plan.demoted), 3)
        self.assertFalse(plan.reobserve_requested)
        self.assertFalse(plan.extra_detector_requested)

    # {
    #   "責務": ["Over-filterの閾値ちょうどで要求されることを確かめる"],
    #   "処理": ["5候補中4件（0.8）がHARD違反なら reobserve と extra detector を要求することを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_overfilter_at_threshold_requests_reobserve(self) -> None:
        ctx = _context([_item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1")])
        candidates = [_cand(f"c{i}", "t1" if i <= 4 else "t9") for i in range(1, 6)]
        plan = _plan(candidates, ctx)
        self.assertEqual(len(plan.demoted), 4)
        self.assertTrue(plan.reobserve_requested)
        self.assertTrue(plan.extra_detector_requested)

    # {
    #   "責務": ["全候補がHARD違反でも候補が消えず、要求されることを確かめる"],
    #   "処理": ["全候補のROI外を作り、ordered_ids が全件残り reobserve が要求されることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_all_hard_outside_keeps_every_candidate(self) -> None:
        ctx = _context([_item("roi-1", KIND.ROI, STRENGTH.HARD, box=BOX)])
        candidates = [_cand("c1", point=OUTSIDE), _cand("c2", point=OUTSIDE)]
        plan = _plan(candidates, ctx)
        self.assertEqual(set(plan.ordered_ids), {"c1", "c2"})
        self.assertTrue(plan.reobserve_requested)

    # {
    #   "責務": ["候補が残らない時に再観測が要求されることを確かめる"],
    #   "処理": ["全候補を安全ブロックにし、ordered_ids が空で reobserve が要求されることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_no_remaining_candidate_requests_reobserve(self) -> None:
        plan = _plan([_cand("c1")], _context(), safety_blocked=frozenset({"c1"}))
        self.assertEqual(plan.ordered_ids, ())
        self.assertEqual(plan.excluded, {"c1": "safety_blocked"})
        self.assertTrue(plan.reobserve_requested)

    # {
    #   "責務": ["安全ブロックがHintで覆らないことを確かめる"],
    #   "処理": ["ブロックされたc1へのPRIORITYが、c1を復活させないことを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_safety_block_cannot_be_restored_by_hint(self) -> None:
        ctx = _context([_item("pr-1", KIND.PRIORITY, target_id="t1", priority=100)])
        plan = _plan(
            [_cand("c1", "t1"), _cand("c2", "t2")],
            ctx,
            safety_blocked=frozenset({"c1"}),
        )
        self.assertEqual(plan.ordered_ids, ("c2",))
        self.assertEqual(plan.excluded, {"c1": "safety_blocked"})

    # {
    #   "責務": ["どの入力でも候補の集合が保たれ、除外は安全ブロックだけになることを確かめる"],
    #   "処理": ["HARD・SOFT・安全ブロックを組み合わせた入力で、ordered と excluded が入力を分割することを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_ids_are_partitioned_and_only_safety_is_excluded(self) -> None:
        ctx = _context(
            [
                _item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1"),
                _item("roi-1", KIND.ROI, STRENGTH.HARD, box=BOX),
                _item("pr-1", KIND.PRIORITY, target_id="t2", priority=50),
            ]
        )
        candidates = [
            _cand("c1", "t1"),
            _cand("c2", "t2", OUTSIDE),
            _cand("c3", "t3"),
            _cand("c4", "t4"),
        ]
        for blocked in (frozenset(), frozenset({"c3"}), frozenset({"c1", "c4"})):
            with self.subTest(blocked=sorted(blocked)):
                plan = _plan(candidates, ctx, safety_blocked=blocked)
                ids = {c.candidate_id for c in candidates}
                self.assertEqual(len(plan.ordered_ids), len(set(plan.ordered_ids)))
                self.assertEqual(set(plan.ordered_ids) | set(plan.excluded), ids)
                self.assertTrue(set(plan.ordered_ids).isdisjoint(plan.excluded))
                self.assertEqual(
                    set(plan.excluded.values()),
                    {"safety_blocked"} if plan.excluded else set(),
                )
                self.assertEqual(set(plan.excluded), set(blocked))

    # {
    #   "責務": ["安全ブロックとHARD違反が重なる候補が、注記と件数に入らないことを確かめる"],
    #   "処理": [
    #     "c1は安全ブロックかつHARD EXCLUDEの対象にする",
    #     "demoted と hard_demoted_count が残存候補だけを数え、excluded は安全ブロックのみであることを確かめる"
    #   ],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_safety_blocked_hard_violation_is_not_counted_as_demoted(self) -> None:
        ctx = _context([_item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1")])
        plan = _plan(
            [_cand("c1", "t1"), _cand("c2", "t2"), _cand("c3", "t1")],
            ctx,
            safety_blocked=frozenset({"c1"}),
        )
        self.assertEqual(plan.excluded, {"c1": "safety_blocked"})
        self.assertEqual(plan.demoted, {"c3": "hard_exclude"})
        self.assertEqual(plan.hard_demoted_count, 1)
        self.assertTrue(set(plan.demoted) <= set(plan.ordered_ids))
        self.assertNotIn("c1", plan.demoted)

    # {
    #   "責務": ["Traceの値が項目数とHARD注記数を返すことを確かめる"],
    #   "処理": ["項目数と demoted の件数が plan の Trace 値と一致することを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_trace_counts_match(self) -> None:
        ctx = _context(
            [
                _item("ex-1", KIND.EXCLUDE, STRENGTH.HARD, target_id="t1"),
                _item("pr-1", KIND.PRIORITY, target_id="t2", priority=10),
            ]
        )
        plan = _plan([_cand("c1", "t1"), _cand("c2", "t2")], ctx)
        self.assertEqual(plan.item_count, 2)
        self.assertEqual(plan.hard_demoted_count, len(plan.demoted))

    # {
    #   "責務": ["候補IDの重複を例外にすることを確かめる"],
    #   "処理": ["同じcandidate_idを2回渡し、HintContextErrorになることを確かめる"],
    #   "引数": ["[]"],
    #   "戻り値": ["[]"]
    # }
    def test_duplicate_candidate_id_is_rejected(self) -> None:
        with self.assertRaises(hc.HintContextError):
            _plan([_cand("c1"), _cand("c1")], _context())


if __name__ == "__main__":
    unittest.main()
