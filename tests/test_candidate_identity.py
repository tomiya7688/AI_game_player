import time
import unittest

from ai_game_player.candidate_identity import (
    MAX_CANDIDATES,
    REASON_AMBIGUOUS,
    REASON_CAPACITY,
    REASON_COLLISION,
    REASON_INVALID,
    REASON_OK,
    MergeContext,
)
from ai_game_player.candidate_merger import CandidateMerger
from ai_game_player.models import ActionCandidate, DetectedElement


def button(action_id, x, y, kind="click", label="OK", bbox=None):
    return ActionCandidate(
        action_id, kind, label, x, y, bbox=bbox or (x - 10, y - 10, 20, 20)
    )


class CandidateIdentityTest(unittest.TestCase):
    def test_same_id_at_different_positions_is_collision_and_yields_no_executable_candidate(
        self,
    ):
        report = CandidateMerger().merge_detailed(
            [button("b", 20, 20)], [button("b", 300, 300)]
        )
        self.assertEqual(report.candidates, ())
        self.assertEqual(len(report.collisions), 2)
        self.assertEqual(report.reason, REASON_COLLISION)

    def test_same_id_with_different_kind_is_collision(self):
        report = CandidateMerger().merge_detailed(
            [button("b", 20, 20)], [button("b", 20, 20, kind="key")]
        )
        self.assertEqual(report.candidates, ())
        self.assertEqual(report.reason, REASON_COLLISION)

    def test_different_ids_same_bbox_and_label_merge_and_keep_origin_ids(self):
        report = CandidateMerger().merge_detailed(
            [button("a", 50, 50)], [button("ocr-0", 50, 50)]
        )
        self.assertEqual(len(report.candidates), 1)
        self.assertEqual(report.sources, (("automation", "ocr"),))
        self.assertEqual(report.origin_ids, (("a", "ocr-0"),))
        self.assertEqual(report.reason, REASON_OK)

    def test_same_text_at_different_positions_stays_independent(self):
        report = CandidateMerger().merge_detailed(
            [button("a", 20, 20)], [button("ocr-0", 400, 400)]
        )
        self.assertEqual(len(report.candidates), 2)

    def test_same_id_and_same_target_still_merges(self):
        report = CandidateMerger().merge_detailed(
            [button("a", 50, 50)], [button("a", 52, 50)]
        )
        self.assertEqual(len(report.candidates), 1)
        self.assertEqual(report.origin_ids, (("a",),))

    def test_generation_mismatch_rejects_incoming_candidate(self):
        context = MergeContext(generations={"automation": 1, "ocr": 2})
        report = CandidateMerger().merge_detailed(
            [button("a", 50, 50)], [button("ocr-0", 50, 50)], context=context
        )
        self.assertEqual([c.action_id for c in report.candidates], ["a"])
        self.assertEqual(report.rejected[0][1], REASON_AMBIGUOUS)
        self.assertEqual(report.reason, REASON_AMBIGUOUS)

    def test_coordinate_space_mismatch_is_not_merged(self):
        context = MergeContext(
            coordinate_spaces={"automation": "window", "ocr": "screen"}
        )
        report = CandidateMerger().merge_detailed(
            [button("a", 50, 50)], [button("ocr-0", 50, 50)], context=context
        )
        self.assertEqual(len(report.candidates), 1)
        self.assertEqual(len(report.rejected), 1)

    def test_label_conflict_with_overlapping_boxes_is_not_merged(self):
        start = DetectedElement("s", "text", (0, 0, 100, 40), "ocr", 0.8, "START")
        quit_ = DetectedElement("q", "text", (0, 0, 100, 40), "ocr", 0.8, "QUIT")
        self.assertEqual(
            len(CandidateMerger().merge_detailed([], [start, quit_]).candidates), 2
        )

    def test_candidates_without_coordinates_are_kept_separately(self):
        keys = [ActionCandidate("w", "key", "W"), ActionCandidate("s", "key", "S")]
        self.assertEqual(len(CandidateMerger().merge_detailed(keys, []).candidates), 2)

    def test_nan_coordinates_are_rejected(self):
        bad = [
            ActionCandidate("nan", "click", "N", float("nan"), 1),
        ]
        report = CandidateMerger().merge_detailed(bad, [])
        self.assertEqual(report.candidates, ())
        self.assertEqual({reason for _c, reason in report.rejected}, {REASON_INVALID})
        self.assertEqual(report.reason, REASON_INVALID)

    def test_collision_uses_merged_origin_ids_and_keeps_them_in_report(self):
        report = CandidateMerger().merge_detailed(
            [button("a", 20, 20), button("x", 300, 300)], [button("x", 20, 20)]
        )
        self.assertEqual(report.candidates, ())
        self.assertEqual(report.reason, REASON_COLLISION)
        self.assertIn(("a", "x"), report.collision_origin_ids)
        self.assertEqual(len(report.collision_sources), 2)

    def test_huge_integer_coordinate_is_rejected_not_raised(self):
        huge = ActionCandidate("h", "click", "H", 10**400, 1)
        report = CandidateMerger().merge_detailed([huge], [])
        self.assertEqual(report.candidates, ())
        self.assertEqual(report.reason, REASON_INVALID)

    def test_over_capacity_is_held_as_unknown(self):
        many = [button(f"c{i}", i * 30, 0) for i in range(MAX_CANDIDATES + 1)]
        report = CandidateMerger().merge_detailed(many, [])
        self.assertEqual(report.candidates, ())
        self.assertEqual(report.reason, REASON_CAPACITY)

    def test_comparisons_stay_bounded_at_capacity(self):
        many = [button(f"c{i}", i * 30, 0) for i in range(MAX_CANDIDATES)]
        started = time.perf_counter()
        report = CandidateMerger().merge_detailed(many[:64], many[64:])
        self.assertLessEqual(
            report.comparisons, MAX_CANDIDATES * (MAX_CANDIDATES - 1) // 2
        )
        self.assertLess(time.perf_counter() - started, 1.0)

    def test_merge_with_sources_hides_collisions_from_legacy_callers(self):
        merged = CandidateMerger().merge_with_sources(
            [button("b", 20, 20)], [button("b", 300, 300)]
        )
        self.assertEqual(merged, [])

    # {
    #   "責務": {
    #     "test_issue_853_disjoint_rects_are_not_merged_by_proximity": "矩形が重ならない候補は中心が近くても統合されないことを確認する"
    #   },
    #   "処理": [
    #     "中心が近い重ならない2矩形を統合へ渡す",
    #     "別候補として残ることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_issue_853_disjoint_rects_are_not_merged_by_proximity(self) -> None:
        from ai_game_player.candidate_merger import CandidateMerger
        from ai_game_player.models import ActionCandidate

        first = ActionCandidate("a", "click", "OK", 10, 10, 0.9, False, (0, 0, 10, 10))
        second = ActionCandidate(
            "b", "click", "OK", 20, 10, 0.9, False, (15, 0, 10, 10)
        )
        report = CandidateMerger(proximity=20).merge_detailed([first, second], [])
        assert len(report.candidates) == 2

    # {
    #   "責務": {
    #     "test_issue_853_incoming_is_checked_against_all_group_members": "新候補が統合済みグループの全メンバーと照合されることを確認する"
    #   },
    #   "処理": [
    #     "同じ世代の2候補でグループを作る",
    #     "グループのメンバーと世代が食い違う新候補を渡す",
    #     "統合されず曖昧として保留されることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_issue_853_incoming_is_checked_against_all_group_members(self) -> None:
        from ai_game_player.candidate_identity import MergeContext, REASON_AMBIGUOUS
        from ai_game_player.candidate_merger import CandidateMerger
        from ai_game_player.models import ActionCandidate

        rep = ActionCandidate("a", "click", "", 10, 10, 0.9, False, (0, 0, 10, 10))
        same = ActionCandidate("b", "click", "", 10, 10, 0.5, False, (0, 0, 10, 10))
        other_gen = ActionCandidate(
            "c", "click", "", 10, 10, 0.5, False, (0, 0, 10, 10)
        )
        ctx = MergeContext(generations={"automation": 1, "ocr": 1, "image": 2})
        report = CandidateMerger().merge_detailed([rep, same], [], [other_gen], ctx)
        assert report.reason == REASON_AMBIGUOUS

    # {
    #   "責務": {
    #     "test_issue_853_chain_member_difference_blocks_merge": "連鎖的に近い候補でも途中のメンバーと別物なら統合されないことを確認する"
    #   },
    #   "処理": [
    #     "一定間隔で並ぶ候補を順に統合する",
    #     "食い違うメンバーのある候補が拒否され、origin_idsに含まれないことを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_issue_853_chain_member_difference_blocks_merge(self) -> None:
        from ai_game_player.candidate_merger import CandidateMerger
        from ai_game_player.models import ActionCandidate

        items = [
            ActionCandidate(
                f"id{i}", "click", "OK", 5 + x, 5, 0.9, False, (x, 0, 10, 10)
            )
            for i, x in enumerate((0, 5, 10))
        ]
        report = CandidateMerger(iou_threshold=0.3).merge_detailed(items, [])
        assert len(report.candidates) + len(report.rejected) >= 2
        assert all("id2" not in ids for ids in report.origin_ids)
        assert [c.action_id for c, _ in report.rejected] == ["id2"]

    # {
    #   "責務": {
    #     "test_issue_853_zero_iou_threshold_keeps_disjoint_rects_apart": "重なり率の閾値が0でも重ならない矩形は別候補になることを確認する"
    #   },
    #   "処理": [
    #     "iou_threshold=0で統合を実行する",
    #     "別候補として残ることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_issue_853_zero_iou_threshold_keeps_disjoint_rects_apart(self) -> None:
        from ai_game_player.candidate_merger import CandidateMerger
        from ai_game_player.models import ActionCandidate

        first = ActionCandidate("a", "click", "OK", 5, 5, 0.9, False, (0, 0, 10, 10))
        second = ActionCandidate("b", "click", "OK", 50, 5, 0.9, False, (40, 0, 10, 10))
        report = CandidateMerger(iou_threshold=0).merge_detailed([first, second], [])
        assert len(report.candidates) == 2

    # {
    #   "責務": {
    #     "test_issue_853_comparisons_stay_within_pair_limit_at_capacity": "候補数が上限でも比較回数がMAX_PAIR_COMPARISONS以内に収まることを確認する"
    #   },
    #   "処理": [
    #     "上限件数の候補を統合する",
    #     "比較回数が上限以内であることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_issue_853_comparisons_stay_within_pair_limit_at_capacity(self) -> None:
        from ai_game_player.candidate_identity import (
            MAX_CANDIDATES,
            MAX_PAIR_COMPARISONS,
        )
        from ai_game_player.candidate_merger import CandidateMerger
        from ai_game_player.models import ActionCandidate

        items = [
            ActionCandidate(f"id{i}", "click", "", 10, 10, 0.9, False, (0, 0, 10, 10))
            for i in range(MAX_CANDIDATES)
        ]
        report = CandidateMerger().merge_detailed(items, [])
        assert report.comparisons <= MAX_PAIR_COMPARISONS

    # {
    #   "責務": {
    #     "test_merge_context_from_features_maps_capture_metadata": "観測のcapture情報が指定した入力元の座標系・Frame・世代へ写ることを確認する"
    #   },
    #   "処理": [
    #     "capture_regionとcapture_metadataを持つfeaturesを渡す",
    #     "ocrとimageにだけ同じ値が入り、automationには入らないことを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_merge_context_from_features_maps_capture_metadata(self) -> None:
        from ai_game_player.candidate_identity import merge_context_from_features

        features = {
            "capture_region": {"coordinate_space": "window"},
            "capture_metadata": {"frame_id": "src:0:7", "source_generation": 3},
        }
        ctx = merge_context_from_features(features)
        assert ctx.coordinate_spaces == {"ocr": "window", "image": "window"}
        assert ctx.frame_refs == {"ocr": "src:0:7", "image": "src:0:7"}
        assert ctx.generations == {"ocr": 3, "image": 3}
        only_image = merge_context_from_features(features, ("image",))
        assert only_image.frame_refs == {"image": "src:0:7"}

    # {
    #   "責務": {
    #     "test_merge_context_from_features_ignores_unreadable_values": "読めない値や型の違う値は文脈へ入らず、食い違い判定の対象にならないことを確認する"
    #   },
    #   "処理": [
    #     "欠損・空文字・bool・文字列の世代を含むfeaturesを渡す",
    #     "空のMergeContextが返ることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_merge_context_from_features_ignores_unreadable_values(self) -> None:
        from ai_game_player.candidate_identity import (
            MergeContext,
            merge_context_from_features,
        )

        assert merge_context_from_features({}) == MergeContext()
        bad = {
            "capture_region": {"coordinate_space": ""},
            "capture_metadata": {"frame_id": 5, "source_generation": True},
        }
        assert merge_context_from_features(bad) == MergeContext()
        assert (
            merge_context_from_features(
                {"capture_region": "x", "capture_metadata": ["y"]}
            )
            == MergeContext()
        )

    # {
    #   "責務": {
    #     "test_merge_passes_context_to_identity_check": "merge と merge_with_sources が文脈を統合判定へ渡すことを確認する"
    #   },
    #   "処理": [
    #     "同じ位置の2候補に別世代の文脈を付けて統合へ渡す",
    #     "文脈なしでは統合され、文脈ありでは食い違う候補が保留されることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_merge_passes_context_to_identity_check(self) -> None:
        from ai_game_player.candidate_identity import MergeContext
        from ai_game_player.candidate_merger import CandidateMerger
        from ai_game_player.models import ActionCandidate

        auto = ActionCandidate("a", "click", "", 10, 10, 0.9, False, (0, 0, 10, 10))
        ocr = ActionCandidate("b", "click", "", 10, 10, 0.5, False, (0, 0, 10, 10))
        ctx = MergeContext(generations={"automation": 1, "ocr": 2})
        merger = CandidateMerger()
        assert merger.merge_with_sources([auto], [ocr]) == [
            (auto, ("automation", "ocr"))
        ]
        # 世代が食い違うOCR候補は統合されず保留され、自動操作候補だけが残る
        assert merger.merge_with_sources([auto], [ocr], None, ctx) == [
            (auto, ("automation",))
        ]
        assert merger.merge([auto], [ocr], None, ctx) == [auto]

    # {
    #   "責務": {
    #     "test_withheld_candidates_are_described_but_not_registered": "衝突候補は理由つきで返り、判断用の保存先へ登録されないことを確認する"
    #   },
    #   "処理": [
    #     "同じIDで離れた2候補を観測更新へ渡す",
    #     "保留一覧に2件あり、許可候補と保存先には無いことを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_withheld_candidates_are_described_but_not_registered(self) -> None:
        import json
        from unittest.mock import MagicMock

        from ai_game_player.application_workflow import ApplicationWorkflowService
        from ai_game_player.models import ScreenObservation

        composition = MagicMock()
        composition.explain_actions.return_value = []
        memory = MagicMock()
        service = ApplicationWorkflowService(MagicMock(), composition, memory)
        values = [
            {"action_id": "b", "kind": "click", "x": 20, "y": 20},
            {"action_id": "b", "kind": "click", "x": 300, "y": 300},
        ]
        prepared = service.update_observation(
            ScreenObservation("s", 640, 480), json.dumps(values)
        )
        assert prepared.candidates == []
        assert [entry["reason"] for entry in prepared.withheld] == [
            "collision/same_id_different_target"
        ] * 2
        assert prepared.withheld[0]["sources"] == ["automation"]
        memory.update.assert_called_once()
        assert memory.update.call_args.args[1] == []

    # {
    #   "責務": {
    #     "test_capacity_overflow_is_described_as_one_entry": "候補数の上限超過は理由つきの1件として表示されることを確認する"
    #   },
    #   "処理": [
    #     "上限を超える候補を統合する",
    #     "容量超過の1件が返ることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_capacity_overflow_is_described_as_one_entry(self) -> None:
        from ai_game_player.candidate_identity import (
            MAX_CANDIDATES,
            REASON_CAPACITY,
            describe_withheld,
        )

        many = [button(f"id{i}", 20, 20) for i in range(MAX_CANDIDATES + 1)]
        entries = describe_withheld(CandidateMerger().merge_detailed(many, []))
        assert [entry["reason"] for entry in entries] == [REASON_CAPACITY]
        assert entries[0]["action_id"] is None

    # {
    #   "責務": {
    #     "test_ground_pair_rejects_invalid_thresholds": "ground_pairが不正なproximity・iou_thresholdをValueErrorで拒否する"
    #   },
    #   "処理": [
    #     "負数・float・bool・文字列のproximityを拒否することを確認する",
    #     "範囲外・NaN・bool・文字列のiou_thresholdを拒否することを確認する",
    #     "境界値（0と1）は受け付けることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_ground_pair_rejects_invalid_thresholds(self) -> None:
        from ai_game_player.candidate_identity import CandidateIdentity, ground_pair

        left = CandidateIdentity("a", "click", (0, 0, 10, 10), (5, 5), "ocr")
        right = CandidateIdentity("b", "click", (0, 0, 10, 10), (5, 5), "ocr")
        for proximity in (-1, 1.5, True, "20", None):
            with self.assertRaises(ValueError, msg=repr(proximity)):
                ground_pair(left, right, proximity=proximity)  # type: ignore[arg-type]
        for threshold in (-0.1, 1.1, float("nan"), True, "0.5", None):
            with self.assertRaises(ValueError, msg=repr(threshold)):
                ground_pair(left, right, iou_threshold=threshold)  # type: ignore[arg-type]
        ground_pair(left, right, proximity=0, iou_threshold=0)
        ground_pair(left, right, proximity=0, iou_threshold=1)

    # {
    #   "責務": {
    #     "test_invalid_bbox_types_are_rejected_as_invalid_geometry": "型契約外のbboxが例外にならずinvalid_geometryで拒否される"
    #   },
    #   "処理": [
    #     "valid_bboxが非数値・None・float・boolを含む矩形でFalseを返すことを確認する",
    #     "merge_detailedが文字列・None・float・boolを含むbboxや非数値の座標を拒否することを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_invalid_bbox_types_are_rejected_as_invalid_geometry(self) -> None:
        from ai_game_player.candidate_identity import valid_bbox

        self.assertTrue(valid_bbox((0, 0, 10, 10)))
        for bbox in (
            (0, 0, "10", 10),
            (0, None, 10, 10),
            (0.0, 0.0, 10.0, 10.0),
            (0, 0, True, 10),
            (0, 0, 10),
            5,
        ):
            self.assertFalse(valid_bbox(bbox), repr(bbox))  # type: ignore[arg-type]
        # ActionCandidate自身の検証をすり抜けた不正値を再現するため、生成後に差し替える
        bad_candidates = []
        for action_id, field_name, value in (
            ("s", "bbox", (0, 0, "10", 10)),
            ("n", "bbox", (0, None, 10, 10)),
            ("t", "x", "5"),
        ):
            candidate = ActionCandidate(action_id, "click", "L", 5, 5)
            object.__setattr__(candidate, field_name, value)
            bad_candidates.append(candidate)
        for candidate in bad_candidates:
            report = CandidateMerger().merge_detailed([candidate], [])
            self.assertEqual(report.candidates, ())
            self.assertEqual(report.rejected, ((candidate, REASON_INVALID),))
            self.assertEqual(report.reason, REASON_INVALID)

    # {
    #   "責務": {
    #     "test_incoming_matching_multiple_groups_merges_into_first_only": "1候補が複数グループとSAMEでも最初のグループにだけ統合する現在の挙動を固定する"
    #   },
    #   "処理": [
    #     "互いにDIFFERENTな自動操作候補2件と、両方とSAMEになる文字認識候補を用意する",
    #     "文字認識候補が先頭グループだけに統合され、2件目は別候補のまま残ることを確認する"
    #   ],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_incoming_matching_multiple_groups_merges_into_first_only(self) -> None:
        first = ActionCandidate("a1", "click", "A", 10, 10, bbox=(0, 0, 20, 20))
        second = ActionCandidate("a2", "click", "B", 20, 10, bbox=(10, 0, 20, 20))
        incoming = ActionCandidate("o1", "click", "", 15, 10, bbox=(5, 0, 20, 20))
        report = CandidateMerger().merge_detailed([first, second], [incoming])
        self.assertEqual(report.candidates, (first, second))
        self.assertEqual(report.origin_ids, (("a1", "o1"), ("a2",)))
        self.assertEqual(report.sources, (("automation", "ocr"), ("automation",)))
        self.assertEqual(report.collisions, ())
        self.assertEqual(report.reason, REASON_OK)


if __name__ == "__main__":
    unittest.main()
