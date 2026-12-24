import unittest

from ai_game_player.click_target_resolver import (
    MAX_EXCLUSIONS,
    REASON_INVALID_EXCLUSION,
    REASON_INVALID_REGION,
    REASON_NO_SAFE_POINT,
    REASON_NO_TARGET,
    REASON_OUTSIDE_CLIENT_AREA,
    REASON_REGION_TOO_SMALL,
    REASON_TOO_MANY_EXCLUSIONS,
    STATUS_BLOCKED,
    STATUS_LEGACY_XY,
    STATUS_RESOLVED,
    resolve_candidate_click,
    resolve_click_point,
)
from ai_game_player.models import ActionCandidate

BUTTON = (10, 20, 100, 40)
CENTER = (60, 40)
SEEDS = range(40)


# {
#   "責務": {"_candidate": "テスト用の操作候補を作る"},
#   "処理": ["必須項目を埋めた ActionCandidate を返す"],
#   "引数": {"bbox": "領域（省略可）", "x": "x座標（省略可）", "y": "y座標（省略可）"},
#   "戻り値": {"ActionCandidate": "テスト用の操作候補"}
# }
def _candidate(bbox=None, x=None, y=None):
    return ActionCandidate("action", "click", "label", x=x, y=y, bbox=bbox)


# {
#   "責務": {"ClickTargetResolverTest": "操作点の解決が中央固定にならず、安全側に倒れることを試験する"},
#   "フィールド": {},
#   "補足": "乱数は seed を明示して決定論的に検査する"
# }
class ClickTargetResolverTest(unittest.TestCase):
    # {
    #   "責務": {"test_bbox_is_not_collapsed_to_center": "bbox を持つ候補が中央一点へ縮退しないことを確かめる"},
    #   "処理": ["多数の seed で解決し、中央以外の点が現れ、全部が中央にはならないことを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_bbox_is_not_collapsed_to_center(self):
        points = [resolve_click_point(BUTTON, seed=seed).point for seed in SEEDS]
        self.assertTrue(all(point is not None for point in points))
        self.assertGreater(len(set(points)), 10)
        self.assertFalse(all(point == CENTER for point in points))

    # {
    #   "責務": {"test_point_keeps_margin_from_region_edge": "操作点が領域の縁から margin_px 以上内側にあることを確かめる"},
    #   "処理": ["seed を変えて解決し、各点の x と y が縁の内側の範囲に入ることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_point_keeps_margin_from_region_edge(self):
        x, y, width, height = BUTTON
        for seed in SEEDS:
            result = resolve_click_point(BUTTON, seed=seed, margin_px=3)
            self.assertEqual(result.status, STATUS_RESOLVED)
            px, py = result.point
            self.assertTrue(x + 3 <= px < x + width - 3)
            self.assertTrue(y + 3 <= py < y + height - 3)

    # {
    #   "責務": {"test_same_input_and_seed_give_same_result": "同じ入力と seed から同じ結果が得られることを確かめる"},
    #   "処理": ["同じ入力で2回解決し、結果と辞書化した値が一致することを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_same_input_and_seed_give_same_result(self):
        first = resolve_click_point(BUTTON, seed=7)
        second = resolve_click_point(BUTTON, seed=7)
        self.assertEqual(first, second)
        self.assertEqual(first.to_dict(), second.to_dict())

    # {
    #   "責務": {"test_exclusion_is_avoided": "除外矩形に重なる点を選ばないことを確かめる"},
    #   "処理": ["左側の大部分を除外し、解決した点が除外の外にあることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_exclusion_is_avoided(self):
        bbox = (0, 0, 50, 20)
        exclusion = (0, 0, 40, 20)
        for seed in SEEDS:
            result = resolve_click_point(bbox, seed=seed, exclusions=[exclusion])
            self.assertEqual(result.status, STATUS_RESOLVED)
            px, _ = result.point
            self.assertGreaterEqual(px, 40 + 3)

    # {
    #   "責務": {"test_full_coverage_has_no_safe_point": "全面が除外された領域では点を返さないことを確かめる"},
    #   "処理": ["領域全体を覆う除外で解決し、blocked と no_safe_point を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_full_coverage_has_no_safe_point(self):
        result = resolve_click_point(BUTTON, seed=1, exclusions=[BUTTON])
        self.assertEqual(result.status, STATUS_BLOCKED)
        self.assertEqual(result.reason, REASON_NO_SAFE_POINT)
        self.assertIsNone(result.point)

    # {
    #   "責務": {"test_region_too_small_is_blocked": "縁を除くと内側が無くなる領域を止めることを確かめる"},
    #   "処理": ["幅5の領域を margin 3 で解決し、region_too_small の blocked を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_region_too_small_is_blocked(self):
        result = resolve_click_point((0, 0, 5, 5), seed=1, margin_px=3)
        self.assertEqual(result.reason, REASON_REGION_TOO_SMALL)
        self.assertEqual(result.status, STATUS_BLOCKED)
        self.assertIsNone(result.point)

    # {
    #   "責務": {"test_invalid_region_is_blocked": "不正な bbox を安全側で止めることを確かめる"},
    #   "処理": ["幅0、bool の値、None を渡し、いずれも invalid_region の blocked になることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_invalid_region_is_blocked(self):
        for bbox in [(0, 0, 0, 10), (0, 0, True, 10), None]:
            result = resolve_click_point(bbox, seed=1)
            self.assertEqual(result.reason, REASON_INVALID_REGION)
            self.assertEqual(result.status, STATUS_BLOCKED)

    # {
    #   "責務": {"test_region_outside_client_area_is_blocked": "領域が client area からはみ出すときに止めることを確かめる"},
    #   "処理": ["はみ出す領域は blocked にし、内側に収まる領域は resolved にすることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_region_outside_client_area_is_blocked(self):
        client = (0, 0, 100, 100)
        outside = resolve_click_point((90, 0, 20, 10), seed=1, client_area=client)
        self.assertEqual(outside.reason, REASON_OUTSIDE_CLIENT_AREA)
        inside = resolve_click_point(BUTTON, seed=1, client_area=(0, 0, 200, 200))
        self.assertEqual(inside.status, STATUS_RESOLVED)

    # {
    #   "責務": {"test_exclusion_limits": "除外矩形の上限と不正な除外を止めることを確かめる"},
    #   "処理": ["上限ちょうどは解決し、上限超過は too_many_exclusions、不正な除外は invalid_exclusion になることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_exclusion_limits(self):
        far = [(1000 + index * 10, 0, 1, 1) for index in range(MAX_EXCLUSIONS)]
        self.assertEqual(
            resolve_click_point(BUTTON, seed=1, exclusions=far).status, STATUS_RESOLVED
        )
        too_many = far + [(2000, 0, 1, 1)]
        result = resolve_click_point(BUTTON, seed=1, exclusions=too_many)
        self.assertEqual(result.reason, REASON_TOO_MANY_EXCLUSIONS)
        invalid = resolve_click_point(BUTTON, seed=1, exclusions=[(0, 0, 0, 5)])
        self.assertEqual(invalid.reason, REASON_INVALID_EXCLUSION)

    # {
    #   "責務": {"test_argument_type_errors_raise": "呼出し側の設定ミスを ValueError で知らせることを確かめる"},
    #   "処理": ["bool の seed、文字列の seed、負の margin_px で ValueError になることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_argument_type_errors_raise(self):
        with self.assertRaises(ValueError):
            resolve_click_point(BUTTON, seed=True)
        with self.assertRaises(ValueError):
            resolve_click_point(BUTTON, seed="1")
        with self.assertRaises(ValueError):
            resolve_click_point(BUTTON, seed=1, margin_px=-1)

    # {
    #   "責務": {"test_legacy_xy_candidate_is_kept": "bbox の無い旧形式の候補は x/y をそのまま互換として返すことを確かめる"},
    #   "処理": ["x/y だけの候補を解決し、legacy_xy で同じ点が返ることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_legacy_xy_candidate_is_kept(self):
        result = resolve_candidate_click(_candidate(x=5, y=6), seed=1)
        self.assertEqual(result.status, STATUS_LEGACY_XY)
        self.assertEqual(result.point, (5, 6))
        self.assertIsNone(result.region)

    # {
    #   "責務": {"test_candidate_without_target_is_blocked": "座標も領域も無い候補を止めることを確かめる"},
    #   "処理": ["x/y も bbox も無い候補を解決し、no_target の blocked になることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_candidate_without_target_is_blocked(self):
        result = resolve_candidate_click(_candidate(), seed=1)
        self.assertEqual(result.reason, REASON_NO_TARGET)
        self.assertEqual(result.status, STATUS_BLOCKED)

    # {
    #   "責務": {"test_candidate_with_bbox_uses_region": "bbox を持つ候補は領域から点を決め、中央 x/y を使わないことを確かめる"},
    #   "処理": ["中央の x/y と bbox を持つ候補を解決し、region が bbox と一致し、点が領域の内側にあることを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_candidate_with_bbox_uses_region(self):
        result = resolve_candidate_click(_candidate(bbox=BUTTON, x=60, y=40), seed=3)
        self.assertEqual(result.status, STATUS_RESOLVED)
        self.assertEqual(result.region, BUTTON)
        px, py = result.point
        self.assertTrue(10 + 3 <= px < 110 - 3)
        self.assertTrue(20 + 3 <= py < 60 - 3)

    # {
    #   "責務": {"test_result_records_region_and_point": "記録用の辞書に領域と解決点と再現情報が入ることを確かめる"},
    #   "処理": ["解決結果を辞書にし、必要な項目がすべて含まれ、点と領域の値が一致することを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_result_records_region_and_point(self):
        result = resolve_click_point(BUTTON, seed=5, margin_px=2)
        record = result.to_dict()
        for key in [
            "status",
            "reason",
            "point",
            "region",
            "inner",
            "seed",
            "margin_px",
        ]:
            self.assertIn(key, record)
        self.assertEqual(record["region"], BUTTON)
        self.assertEqual(record["inner"], (12, 22, 96, 36))
        self.assertEqual(record["seed"], 5)
        self.assertEqual(record["margin_px"], 2)


if __name__ == "__main__":
    unittest.main()
