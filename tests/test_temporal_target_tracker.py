import json
import random
import unittest

from ai_game_player.models import DetectedElement
from ai_game_player.temporal_target_tracker import (
    ACTION_CLICK,
    ACTION_OBSERVE,
    AMBIGUITY_MARGIN,
    MAX_DETECTIONS,
    MAX_MISSED_FRAMES,
    MIN_CLICK_CONFIDENCE,
    REASON_AMBIGUOUS,
    REASON_LOST,
    REASON_LOW_CONFIDENCE,
    REASON_MOVING,
    REASON_NO_TRACK,
    REASON_SETTLING,
    REASON_STABLE,
    REASON_UNCONFIRMED,
    RESET_NON_MONOTONIC,
    RESET_TOO_MANY_DETECTIONS,
    STATUS_AMBIGUOUS,
    STATUS_LOST,
    STATUS_MOVING,
    STATUS_STABLE,
    STATUS_TENTATIVE,
    TemporalTargetTracker,
    TrackState,
    _contested_pairs,
    decide_click,
)

BUTTON = (100, 200, 80, 30)
FRAME_DT = 0.1


# {
#   "責務": {"_element": "テスト用の検出要素を作る"},
#   "処理": ["必須項目を埋めた DetectedElement を返す"],
#   "引数": {"bbox": "矩形", "element_id": "検出ID", "element_type": "種別", "text": "文字（省略可）", "confidence": "信頼度"},
#   "戻り値": {"DetectedElement": "テスト用の検出要素"}
# }
def _element(bbox, element_id="btn", element_type="button", text=None, confidence=1.0):
    return DetectedElement(element_id, element_type, bbox, "test", confidence, text)


# {
#   "責務": {"TemporalTargetTrackerTest": "Temporal Target Stabilizer の追跡・平滑化・判定を検証する"},
#   "フィールド": {}
# }
class TemporalTargetTrackerTest(unittest.TestCase):
    # {
    #   "責務": {"test_same_element_keeps_track_id": "同じ要素は連続フレームで同じtrack_idになる"},
    #   "処理": ["同じ矩形を3フレーム入れ、track_idが変わらないことを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_same_element_keeps_track_id(self):
        tracker = TemporalTargetTracker()
        ids = []
        for index in range(3):
            update = tracker.update(index + 1, index * FRAME_DT, [_element(BUTTON)])
            ids.append(update.tracks[0].track_id)
        self.assertEqual(len(set(ids)), 1)

    # {
    #   "責務": {"test_two_still_frames_are_stable_and_clickable": "静止した要素は2観測で安定し、中心をクリックできる"},
    #   "処理": ["1フレーム目は未確定で再観測、2フレーム目で安定しclickになり、点は中心であることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_two_still_frames_are_stable_and_clickable(self):
        tracker = TemporalTargetTracker()
        first = tracker.update(1, 0.0, [_element(BUTTON)])
        self.assertEqual(first.tracks[0].status, STATUS_TENTATIVE)
        self.assertEqual(decide_click(first.tracks[0]).reason, REASON_UNCONFIRMED)

        second = tracker.update(2, FRAME_DT, [_element(BUTTON)])
        state = second.tracks[0]
        self.assertEqual(state.status, STATUS_STABLE)
        decision = decide_click(state)
        self.assertEqual(decision.action, ACTION_CLICK)
        self.assertEqual(decision.reason, REASON_STABLE)
        self.assertEqual(decision.point, (140, 215))
        self.assertEqual(decision.bbox, BUTTON)

    # {
    #   "責務": {"test_animation_is_not_clicked_until_it_rests": "移動中の要素は古い位置でクリックせず、静止後にだけクリックする"},
    #   "処理": ["3px/フレームで6フレーム動かし、各フレームはobserve_moreであること。その後2フレーム静止させ、クリックされることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_animation_is_not_clicked_until_it_rests(self):
        tracker = TemporalTargetTracker()
        frame = 0
        for step in range(6):
            bbox = (BUTTON[0] + 3 * step, BUTTON[1], BUTTON[2], BUTTON[3])
            frame += 1
            update = tracker.update(frame, frame * FRAME_DT, [_element(bbox)])
            decision = decide_click(update.tracks[0])
            self.assertEqual(decision.action, ACTION_OBSERVE, step)
            self.assertIn(decision.reason, {REASON_MOVING, REASON_UNCONFIRMED}, step)
        rest = (BUTTON[0] + 15, BUTTON[1], BUTTON[2], BUTTON[3])
        decisions = []
        for _ in range(3):
            frame += 1
            update = tracker.update(frame, frame * FRAME_DT, [_element(rest)])
            decisions.append(decide_click(update.tracks[0]))
        # 平滑化値は静止後にゆっくり収束する。最後の判断は収束後のクリックで、点は最新の中心の2px以内
        self.assertEqual(decisions[-1].action, ACTION_CLICK)
        self.assertLessEqual(abs(decisions[-1].point[0] - 155), 2)
        self.assertEqual(decisions[-1].point[1], 215)

    # {
    #   "責務": {"test_velocity_is_estimated_from_monotonic_time": "速度を単調時刻の差から求める"},
    #   "処理": ["0.1秒ごとに10px動かし、速度が100px/秒に近づくことを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_velocity_is_estimated_from_monotonic_time(self):
        tracker = TemporalTargetTracker()
        update = None
        for step in range(3):
            bbox = (BUTTON[0] + 10 * step, BUTTON[1], BUTTON[2], BUTTON[3])
            update = tracker.update(step + 1, step * FRAME_DT, [_element(bbox)])
        vx, vy = update.tracks[0].velocity_px_s
        self.assertAlmostEqual(vx, 100.0, places=6)
        self.assertAlmostEqual(vy, 0.0, places=6)

    # {
    #   "責務": {"test_size_change_counts_as_motion": "大きさだけの変化も移動中として扱う"},
    #   "処理": ["同じ位置で幅を10px広げ、moving になることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_size_change_counts_as_motion(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        tracker.update(2, FRAME_DT, [_element(BUTTON)])
        grown = (BUTTON[0], BUTTON[1], BUTTON[2] + 10, BUTTON[3])
        update = tracker.update(3, 2 * FRAME_DT, [_element(grown)])
        self.assertEqual(update.tracks[0].status, STATUS_MOVING)
        self.assertEqual(decide_click(update.tracks[0]).action, ACTION_OBSERVE)

    # {
    #   "責務": {"test_disappearance_is_lost_then_dropped": "見失った要素はlostとして報告し、上限を超えたら捨てる"},
    #   "処理": ["安定後に検出を空にし、MAX_MISSED_FRAMESまでlost、その次のフレームで追跡が消えることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_disappearance_is_lost_then_dropped(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        tracker.update(2, FRAME_DT, [_element(BUTTON)])
        for missed in range(1, MAX_MISSED_FRAMES + 1):
            update = tracker.update(2 + missed, (2 + missed) * FRAME_DT, [])
            self.assertEqual(update.tracks[0].status, STATUS_LOST)
            self.assertEqual(update.tracks[0].missed_frames, missed)
            decision = decide_click(update.tracks[0])
            self.assertEqual(
                (decision.action, decision.reason), (ACTION_OBSERVE, REASON_LOST)
            )
        update = tracker.update(
            3 + MAX_MISSED_FRAMES, (3 + MAX_MISSED_FRAMES) * FRAME_DT, []
        )
        self.assertEqual(update.tracks, ())
        self.assertEqual(decide_click(None).reason, REASON_NO_TRACK)

    # {
    #   "責務": {"test_large_jump_starts_new_track": "大きく離れた検出は既存trackへ混ぜず、新しいtrackにする"},
    #   "処理": ["安定後に遠い位置へ要素が現れ、古いtrackはlost、新しいtrackはtentativeになることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_large_jump_starts_new_track(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        tracker.update(2, FRAME_DT, [_element(BUTTON)])
        far = (600, 400, 80, 30)
        update = tracker.update(3, 2 * FRAME_DT, [_element(far, element_id="far")])
        by_status = {state.status: state for state in update.tracks}
        self.assertEqual(by_status[STATUS_LOST].bbox, BUTTON)
        self.assertEqual(by_status[STATUS_TENTATIVE].bbox, far)
        self.assertNotEqual(
            by_status[STATUS_LOST].track_id, by_status[STATUS_TENTATIVE].track_id
        )

    # {
    #   "責務": {"test_type_mismatch_is_not_associated": "種別が違う要素は同じtrackにしない"},
    #   "処理": ["同じ位置で種別が違う検出を入れ、別trackになり既存trackはlostになることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_type_mismatch_is_not_associated(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        update = tracker.update(2, FRAME_DT, [_element(BUTTON, element_type="label")])
        statuses = sorted(state.status for state in update.tracks)
        self.assertEqual(statuses, sorted([STATUS_LOST, STATUS_TENTATIVE]))

    # {
    #   "責務": {"test_identical_duplicates_are_ambiguous": "同じ位置の重複検出は曖昧として、クリックしない"},
    #   "処理": ["安定後に同一矩形の検出を2つ入れ、曖昧判定になりobserve_moreになり、新しいtrackも作られないことを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_identical_duplicates_are_ambiguous(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        tracker.update(2, FRAME_DT, [_element(BUTTON)])
        update = tracker.update(
            3, 2 * FRAME_DT, [_element(BUTTON, "a"), _element(BUTTON, "b")]
        )
        self.assertEqual(len(update.tracks), 1)
        self.assertEqual(update.tracks[0].status, STATUS_AMBIGUOUS)
        decision = decide_click(update.tracks[0])
        self.assertEqual(
            (decision.action, decision.reason), (ACTION_OBSERVE, REASON_AMBIGUOUS)
        )

    # {
    #   "責務": {"test_two_separate_buttons_keep_their_identity": "離れた2つの要素はそれぞれのtrackを保つ"},
    #   "処理": ["2つの離れた要素を3フレーム入れ、各々のtrack_idと位置が変わらないことを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_two_separate_buttons_keep_their_identity(self):
        left = (10, 10, 60, 20)
        right = (300, 10, 60, 20)
        tracker = TemporalTargetTracker()
        seen = {}
        for step in range(3):
            update = tracker.update(
                step + 1,
                step * FRAME_DT,
                [_element(left, "l"), _element(right, "r")],
            )
            for state in update.tracks:
                seen.setdefault(state.bbox, set()).add(state.track_id)
        self.assertEqual(len(seen[left]), 1)
        self.assertEqual(len(seen[right]), 1)
        self.assertNotEqual(seen[left], seen[right])

    # {
    #   "責務": {"test_non_monotonic_frame_resets_tracks": "順序が崩れたフレームで全trackを捨て、古い根拠を使わない"},
    #   "処理": ["安定後にframe_idを戻して入れ、reset_reasonが付き、以前の追跡はなく、クリックされないことを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_non_monotonic_frame_resets_tracks(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        before = tracker.update(2, FRAME_DT, [_element(BUTTON)])
        update = tracker.update(1, 0.05, [_element(BUTTON)])
        self.assertEqual(update.reset_reason, RESET_NON_MONOTONIC)
        self.assertEqual(update.tracks[0].track_id, before.tracks[0].track_id + 1)
        self.assertEqual(decide_click(update.tracks[0]).action, ACTION_OBSERVE)

    # {
    #   "責務": {"test_too_many_detections_resets": "上限を超える検出は採用せず、全trackを捨てる"},
    #   "処理": ["安定後にMAX_DETECTIONS+1個の検出を入れ、tracksが空でreset_reasonが付くことを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_too_many_detections_resets(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        many = [
            _element((i, 0, 1, 1), element_id=f"e{i}")
            for i in range(MAX_DETECTIONS + 1)
        ]
        update = tracker.update(2, FRAME_DT, many)
        self.assertEqual(update.tracks, ())
        self.assertEqual(update.reset_reason, RESET_TOO_MANY_DETECTIONS)

    # {
    #   "責務": {"test_low_confidence_is_not_clicked": "信頼度が低い安定trackはクリックしない"},
    #   "処理": ["信頼度を閾値未満にして2フレーム入れ、low_confidenceのobserve_moreになることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_low_confidence_is_not_clicked(self):
        low = MIN_CLICK_CONFIDENCE / 2
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON, confidence=low)])
        update = tracker.update(2, FRAME_DT, [_element(BUTTON, confidence=low)])
        self.assertEqual(update.tracks[0].status, STATUS_STABLE)
        decision = decide_click(update.tracks[0])
        self.assertEqual(
            (decision.action, decision.reason), (ACTION_OBSERVE, REASON_LOW_CONFIDENCE)
        )

    # {
    #   "責務": {"test_unsettled_smoothed_center_blocks_click": "平滑化した中心が最新の中心から離れていればクリックしない"},
    #   "処理": ["手で作ったTrackStateで中心と矩形の差を大きくし、settlingのobserve_moreになることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_unsettled_smoothed_center_blocks_click(self):
        state = TrackState(
            track_id=1,
            element_id="btn",
            element_type="button",
            status=STATUS_STABLE,
            bbox=BUTTON,
            center=(150.0, 215.0),
            size=(80.0, 30.0),
            velocity_px_s=(0.0, 0.0),
            matched_frames=2,
            missed_frames=0,
            confidence=1.0,
            frame_id=2,
            monotonic_s=FRAME_DT,
        )
        decision = decide_click(state)
        self.assertEqual(
            (decision.action, decision.reason), (ACTION_OBSERVE, REASON_SETTLING)
        )

    # {
    #   "責務": {"test_stable_ui_needs_no_extra_frames": "静止したUIは2観測目で安定し、余分な待ちを足さない"},
    #   "処理": ["3フレーム目を待たず2フレーム目で安定になることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_stable_ui_needs_no_extra_frames(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        update = tracker.update(2, FRAME_DT, [_element(BUTTON)])
        self.assertEqual(decide_click(update.tracks[0]).action, ACTION_CLICK)

    # {
    #   "責務": {"test_contested_track_gets_no_other_candidate": "競合したtrackには競合外の候補も割り当てず、ambiguousにする"},
    #   "処理": ["4px矩形で2フレーム安定させ、同じ矩形2件と1px ずれた矩形1件を入れ、trackがambiguousになりobserve_moreになることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_contested_track_gets_no_other_candidate(self):
        small = (100, 200, 4, 4)
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(small)])
        tracker.update(2, FRAME_DT, [_element(small)])
        update = tracker.update(
            3,
            2 * FRAME_DT,
            [
                _element(small, element_id="a"),
                _element(small, element_id="b"),
                _element((101, 200, 4, 4), element_id="c"),
            ],
        )
        state = next(t for t in update.tracks if t.track_id == 1)
        self.assertEqual(state.status, STATUS_AMBIGUOUS)
        decision = decide_click(state)
        self.assertEqual(
            (decision.action, decision.reason), (ACTION_OBSERVE, REASON_AMBIGUOUS)
        )

    # {
    #   "責務": {"test_click_point_stays_inside_bbox": "丸めたクリック点が最新の矩形の外に出ない"},
    #   "処理": ["1pxの矩形で中心が右下へ丸まる場合と、4pxの矩形で中心が右端を超える場合に、点が矩形の内側へ収まることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_click_point_stays_inside_bbox(self):
        # {
        #   "責務": {"stable_state": "安定したtrackの状態を、矩形と中心を指定して作る"},
        #   "処理": ["TrackStateを安定・一致2回の値で組み立てる"],
        #   "引数": {"bbox": "最新の矩形", "center": "平滑化した中心"},
        #   "戻り値": {"TrackState": "テスト用の安定した状態"}
        # }
        def stable_state(bbox, center):
            return TrackState(
                track_id=1,
                element_id="dot",
                element_type="button",
                status=STATUS_STABLE,
                bbox=bbox,
                center=center,
                size=(float(bbox[2]), float(bbox[3])),
                velocity_px_s=(0.0, 0.0),
                matched_frames=2,
                missed_frames=0,
                confidence=1.0,
                frame_id=2,
                monotonic_s=FRAME_DT,
            )

        one_px = decide_click(stable_state((101, 201, 1, 1), (101.5, 201.5)))
        self.assertEqual((one_px.action, one_px.point), (ACTION_CLICK, (101, 201)))
        four_px = decide_click(stable_state((100, 200, 4, 4), (104.0, 202.0)))
        self.assertEqual((four_px.action, four_px.point), (ACTION_CLICK, (103, 202)))

    # {
    #   "責務": {"test_contested_pairs_matches_pairwise_definition": "競合の隣接比較が全組の比較と同じ結果になる"},
    #   "処理": ["乱数（固定シード）で候補を作り、全組を比べる定義どおりの結果と_contested_pairsの結果が一致することを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_contested_pairs_matches_pairwise_definition(self):
        rng = random.Random(402)
        for _ in range(200):
            keys = {
                (rng.randrange(6), rng.randrange(6)) for _ in range(rng.randint(0, 30))
            }
            pairs = [
                (rng.randrange(0, 26) * 0.02, track, det) for track, det in sorted(keys)
            ]
            expected = set()
            for score, track, det in pairs:
                for other_score, other_track, other_det in pairs:
                    if (other_track, other_det) == (track, det):
                        continue
                    if abs(other_score - score) < AMBIGUITY_MARGIN and (
                        other_track == track or other_det == det
                    ):
                        expected.add((track, det))
                        expected.add((other_track, other_det))
            self.assertEqual(_contested_pairs(pairs), expected)

    # {
    #   "責務": {"test_invalid_inputs_are_rejected": "不正な引数はValueErrorにする"},
    #   "処理": ["boolのframe_id、文字列の検出列、有限でない時刻、不正な矩形の検出をそれぞれ拒否することを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_invalid_inputs_are_rejected(self):
        tracker = TemporalTargetTracker()
        with self.assertRaises(ValueError):
            tracker.update(True, 0.0, [])
        with self.assertRaises(ValueError):
            tracker.update(1, 0.0, "abc")
        with self.assertRaises(ValueError):
            tracker.update(1, float("nan"), [])
        float_box = DetectedElement("bad", "button", (1.5, 2, 3, 4), "test")
        with self.assertRaises(ValueError):
            tracker.update(1, 0.0, [float_box])

    # {
    #   "責務": {"test_trace_dicts_are_json_serializable": "Traceへ残す辞書がJSONにできる"},
    #   "処理": ["追跡結果と判断をto_dictでJSON化し、主要な値が残ることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_trace_dicts_are_json_serializable(self):
        tracker = TemporalTargetTracker()
        tracker.update(1, 0.0, [_element(BUTTON)])
        update = tracker.update(2, FRAME_DT, [_element(BUTTON)])
        payload = {
            "update": update.to_dict(),
            "decision": decide_click(update.tracks[0]).to_dict(),
        }
        text = json.dumps(payload)
        self.assertIn('"status": "stable"', text)
        self.assertIn('"action": "click"', text)


if __name__ == "__main__":
    unittest.main()
