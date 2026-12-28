import math
import unittest

from ai_game_player import hint_context as hc
from ai_game_player import screen_condition_model

KIND = hc.HintKind
STRENGTH = hc.HintStrength
SCOPE = hc.HintScope
SOURCE = hc.HintSource
DECISION = hc.FreshnessDecision

DETECTOR = hc.HintProvenance(SOURCE.DETECTOR, "detector-1")
HOST = hc.HintProvenance(SOURCE.HOST_CONFIG, "host-1")
FRIEND = hc.HintProvenance(SOURCE.FRIEND_UTTERANCE, "chat-1")
GENERATION = hc.HintGeneration(frame=3, snapshot=2, turn=5, action=7)


# {
#   "責務": [
#     "既定の版つきHint項目を作り、テストごとに必要な項目だけを差し替える"
#   ],
#   "処理": [
#     "既定値の辞書を作り、引数の項目で上書きしてHintItemを作る"
#   ],
#   "引数": [
#     "overrides: HintItemの項目"
#   ],
#   "戻り値": [
#     "HintItem: 検証済みのHint項目"
#   ]
# }
def _item(**overrides: object) -> hc.HintItem:
    values: dict[str, object] = {
        "item_id": "item-1",
        "kind": KIND.INCLUDE,
        "strength": STRENGTH.SOFT,
        "scope": SCOPE.STAGE,
        "confidence": 0.9,
        "provenance": DETECTOR,
        "target_id": "btn-a",
    }
    values.update(overrides)
    return hc.HintItem(**values)


# {
#   "責務": [
#     "既定の版つきHint Contextを作り、テストごとに必要な項目だけを差し替える"
#   ],
#   "処理": [
#     "既定値の辞書を作り、引数の項目で上書きしてHintContextを作る"
#   ],
#   "引数": [
#     "overrides: HintContextの項目"
#   ],
#   "戻り値": [
#     "HintContext: 検証済みのHint Context"
#   ]
# }
def _context(**overrides: object) -> hc.HintContext:
    values: dict[str, object] = {
        "context_id": "ctx-1",
        "version": 4,
        "envelope_id": "env-1",
        "scene_id": "scene-1",
        "scene_confidence": 0.8,
        "issued_at_ms": 1_000,
        "ttl_ms": 500,
        "generation": GENERATION,
        "items": (),
    }
    values.update(overrides)
    return hc.HintContext(**values)


# {
#   "責務": [
#     "テスト用の候補参照を作る"
#   ],
#   "処理": [
#     "candidate_idと任意の対象・点からCandidateRefを作る"
#   ],
#   "引数": [
#     "candidate_id: 候補の識別子",
#     "target_id: 対象の識別子（任意）",
#     "point: 画面上の点（任意）"
#   ],
#   "戻り値": [
#     "CandidateRef: 候補参照"
#   ]
# }
def _cand(
    candidate_id: str,
    target_id: str | None = None,
    point: tuple[int, int] | None = None,
) -> hc.CandidateRef:
    return hc.CandidateRef(candidate_id, target_id, point)


# {
#   "責務": ["不正な入力が HintContextError で拒否されることを検査する共通の土台"],
#   "フィールド": [],
#   "処理": ["factoryを呼び、HintContextErrorが出ることを確かめる"],
#   "引数": ["factory: 不正な値で構築する関数"],
#   "戻り値": ["[]"]
# }
class _RejectingTestCase(unittest.TestCase):
    # {
    #   "責務": ["assertRejected: factoryがHintContextErrorを出すことを検査する"],
    #   "処理": ["assertRaisesでfactoryを呼び、例外の型を確かめる"],
    #   "引数": ["factory: 不正な値で構築する関数"],
    #   "戻り値": ["[]"]
    # }
    def assertRejected(self, factory) -> None:
        with self.assertRaises(hc.HintContextError):
            factory()


# {
#   "責務": ["型・範囲・組み合わせの不正がHintContextErrorで拒否されることを検査する"],
#   "フィールド": [],
#   "処理": ["不正な値ごとにHintContextErrorが出ることを確かめる"]
# }
class HintContextTypeTest(_RejectingTestCase):
    def test_every_kind_has_required_field_table_entry(self) -> None:
        self.assertEqual(set(hc._REQUIRED_FIELDS), set(KIND))

    def test_item_limit_accepts_max_and_rejects_over(self) -> None:
        items = tuple(_item(item_id=f"item-{i}") for i in range(hc.MAX_ITEMS))
        self.assertEqual(len(_context(items=items).items), hc.MAX_ITEMS)
        over = items + (_item(item_id="item-over"),)
        self.assertRejected(lambda: _context(items=over))

    def test_duplicate_item_id_is_rejected(self) -> None:
        self.assertRejected(lambda: _context(items=(_item(), _item())))

    def test_items_must_be_tuple(self) -> None:
        self.assertRejected(lambda: _context(items=[_item()]))

    def test_text_length_bounds_follow_screen_condition_model(self) -> None:
        self.assertEqual(hc.MAX_TEXT_LENGTH, screen_condition_model.MAX_HINT_LENGTH)
        self.assertEqual(hc.MIN_TEXT_LENGTH, screen_condition_model.MIN_HINT_LENGTH)
        ok = _item(
            kind=KIND.TEXT_EXPECTATION, target_id=None, text="a" * hc.MAX_TEXT_LENGTH
        )
        self.assertEqual(len(ok.text), hc.MAX_TEXT_LENGTH)
        self.assertRejected(
            lambda: _item(kind=KIND.TEXT_EXPECTATION, target_id=None, text="a")
        )
        self.assertRejected(
            lambda: _item(
                kind=KIND.TEXT_EXPECTATION,
                target_id=None,
                text="a" * (hc.MAX_TEXT_LENGTH + 1),
            )
        )

    def test_confidence_rejects_nan_infinite_out_of_range_and_bool(self) -> None:
        for bad in (math.nan, math.inf, -0.1, 1.5, True):
            with self.subTest(value=bad):
                self.assertRejected(lambda bad=bad: _item(confidence=bad))

    def test_priority_and_version_reject_bool(self) -> None:
        self.assertRejected(lambda: _item(kind=KIND.PRIORITY, priority=True))
        self.assertRejected(lambda: _context(version=True))

    def test_ttl_bounds(self) -> None:
        self.assertRejected(lambda: _context(ttl_ms=0))
        self.assertRejected(lambda: _context(ttl_ms=hc.MAX_TTL_MS + 1))
        self.assertEqual(
            _context(ttl_ms=hc.MAX_TTL_MS).expires_at_ms, 1_000 + hc.MAX_TTL_MS
        )

    def test_bounding_box_bounds_and_contains_edges(self) -> None:
        self.assertRejected(lambda: hc.BoundingBox(0, 0, 0, 10))
        self.assertRejected(lambda: hc.BoundingBox(-1, 0, 10, 10))
        self.assertRejected(lambda: hc.BoundingBox(hc.MAX_COORDINATE, 0, 1, 1))
        box = hc.BoundingBox(10, 20, 30, 40)
        self.assertTrue(box.contains((10, 20)))
        self.assertTrue(box.contains((39, 59)))
        self.assertFalse(box.contains((40, 20)))
        self.assertFalse(box.contains((10, 60)))

    def test_id_pattern_rejects_bad_values(self) -> None:
        for bad in ("", " a", "a b", "-x", "x" * 129):
            with self.subTest(value=bad):
                self.assertRejected(lambda bad=bad: _item(target_id=bad))

    def test_provenance_source_must_be_enum(self) -> None:
        self.assertRejected(lambda: hc.HintProvenance("detector", "d-1"))

    def test_generation_rejects_negative_and_bool(self) -> None:
        self.assertRejected(
            lambda: hc.HintGeneration(frame=-1, snapshot=0, turn=0, action=0)
        )
        self.assertRejected(
            lambda: hc.HintGeneration(frame=True, snapshot=0, turn=0, action=0)
        )

    def test_required_fields_per_kind_are_enforced(self) -> None:
        for kind, fields in hc._REQUIRED_FIELDS.items():
            if not fields:
                continue
            with self.subTest(kind=kind.value):
                overrides: dict[str, object] = {
                    "kind": kind,
                    "target_id": None,
                    "scope": SCOPE.STAGE,
                }
                if kind is KIND.GOAL_REF:
                    overrides["scope"] = SCOPE.GOAL
                self.assertRejected(lambda overrides=overrides: _item(**overrides))


# {
#   "責務": ["Soft/Hardの区別と、HintがSafety・Hard制約を覆せないことを検査する"],
#   "フィールド": [],
#   "処理": ["Hard規則・Soft規則・友達の発言の扱いを候補列で確かめる"]
# }
class HintSoftHardTest(_RejectingTestCase):
    def test_hard_roi_outside_excludes_and_inside_is_kept(self) -> None:
        roi = _item(
            item_id="roi",
            kind=KIND.ROI,
            strength=STRENGTH.HARD,
            confidence=1.0,
            provenance=HOST,
            target_id=None,
            box=hc.BoundingBox(0, 0, 100, 100),
        )
        result = hc.apply_hints(
            [
                _cand("in", point=(10, 10)),
                _cand("out", point=(200, 10)),
                _cand("unknown"),
            ],
            safety_blocked=frozenset(),
            context=_context(items=(roi,)),
        )
        self.assertEqual(result.excluded, {"out": "hard_roi_outside"})
        self.assertEqual(result.ordered_ids, ("in", "unknown"))

    def test_hard_exclude_by_target_is_applied(self) -> None:
        exclude = _item(
            item_id="ex",
            kind=KIND.EXCLUDE,
            strength=STRENGTH.HARD,
            confidence=1.0,
            provenance=HOST,
            target_id="danger",
        )
        result = hc.apply_hints(
            [_cand("a", target_id="danger"), _cand("b", target_id="safe")],
            safety_blocked=frozenset(),
            context=_context(items=(exclude,)),
        )
        self.assertEqual(result.excluded, {"a": "hard_exclude"})
        self.assertEqual(result.ordered_ids, ("b",))

    def test_low_confidence_soft_exclude_does_not_remove_legal_candidate(self) -> None:
        soft_exclude = _item(
            item_id="weak",
            kind=KIND.EXCLUDE,
            strength=STRENGTH.SOFT,
            confidence=0.1,
            target_id="btn-a",
        )
        result = hc.apply_hints(
            [_cand("a", target_id="btn-a"), _cand("b", target_id="btn-b")],
            safety_blocked=frozenset(),
            context=_context(items=(soft_exclude,)),
        )
        self.assertEqual(result.excluded, {})
        self.assertIn("a", result.ordered_ids)
        self.assertLess(result.scores["a"], result.scores["b"])

    def test_soft_include_cannot_restore_safety_blocked_candidate(self) -> None:
        include = _item(
            item_id="inc", kind=KIND.INCLUDE, confidence=1.0, target_id="blocked"
        )
        result = hc.apply_hints(
            [_cand("blocked", target_id="blocked")],
            safety_blocked=frozenset({"blocked"}),
            context=_context(items=(include,)),
        )
        self.assertEqual(result.excluded, {"blocked": "safety_blocked"})
        self.assertEqual(result.ordered_ids, ())

    def test_soft_include_cannot_restore_hard_excluded_candidate(self) -> None:
        exclude = _item(
            item_id="ex",
            kind=KIND.EXCLUDE,
            strength=STRENGTH.HARD,
            confidence=1.0,
            provenance=HOST,
            target_id="x",
        )
        include = _item(item_id="inc", kind=KIND.INCLUDE, confidence=1.0, target_id="x")
        result = hc.apply_hints(
            [_cand("c", target_id="x")],
            safety_blocked=frozenset(),
            context=_context(items=(exclude, include)),
        )
        self.assertEqual(result.excluded, {"c": "hard_exclude"})

    def test_soft_priority_orders_without_removing(self) -> None:
        priority = _item(
            item_id="p",
            kind=KIND.PRIORITY,
            confidence=1.0,
            target_id="hi",
            priority=80,
        )
        result = hc.apply_hints(
            [_cand("lo", target_id="lo"), _cand("hi", target_id="hi")],
            safety_blocked=frozenset(),
            context=_context(items=(priority,)),
        )
        self.assertEqual(result.ordered_ids, ("hi", "lo"))
        self.assertEqual(result.excluded, {})

    def test_equal_scores_keep_input_order(self) -> None:
        result = hc.apply_hints(
            [_cand("first"), _cand("second")],
            safety_blocked=frozenset(),
            context=_context(),
        )
        self.assertEqual(result.ordered_ids, ("first", "second"))

    def test_friend_utterance_cannot_be_hard(self) -> None:
        self.assertRejected(
            lambda: _item(
                kind=KIND.EXCLUDE,
                strength=STRENGTH.HARD,
                confidence=1.0,
                provenance=FRIEND,
                target_id="x",
            )
        )

    def test_friend_utterance_cannot_promote_goal(self) -> None:
        self.assertRejected(
            lambda: _item(
                kind=KIND.GOAL_REF,
                scope=SCOPE.GOAL,
                goal_plan_ref="goal-1",
                target_id=None,
                provenance=FRIEND,
            )
        )

    def test_friend_soft_suggestion_is_kept_as_soft_only(self) -> None:
        item = _item(
            item_id="chat", kind=KIND.INCLUDE, provenance=FRIEND, confidence=0.9
        )
        self.assertEqual(item.strength, STRENGTH.SOFT)

    def test_hard_source_must_be_host_or_rule(self) -> None:
        self.assertRejected(
            lambda: _item(
                kind=KIND.ROI,
                strength=STRENGTH.HARD,
                confidence=1.0,
                provenance=DETECTOR,
                target_id=None,
                box=hc.BoundingBox(0, 0, 1, 1),
            )
        )

    def test_hard_kind_must_be_deterministic(self) -> None:
        self.assertRejected(
            lambda: _item(
                strength=STRENGTH.HARD,
                confidence=1.0,
                provenance=HOST,
                kind=KIND.INCLUDE,
            )
        )

    def test_low_confidence_hard_is_rejected(self) -> None:
        self.assertRejected(
            lambda: _item(
                kind=KIND.EXCLUDE,
                strength=STRENGTH.HARD,
                confidence=hc.LOW_CONFIDENCE_THRESHOLD - 0.01,
                provenance=HOST,
                target_id="x",
            )
        )

    def test_goal_scope_requires_goal_plan_ref(self) -> None:
        self.assertRejected(
            lambda: _item(scope=SCOPE.GOAL, target_id=None, text="goal text")
        )

    def test_goal_ref_requires_goal_scope(self) -> None:
        self.assertRejected(
            lambda: _item(
                kind=KIND.GOAL_REF,
                scope=SCOPE.STAGE,
                goal_plan_ref="goal-1",
                target_id=None,
            )
        )

    def test_candidate_ids_must_be_unique(self) -> None:
        self.assertRejected(
            lambda: hc.apply_hints(
                [_cand("a"), _cand("a")], safety_blocked=frozenset(), context=_context()
            )
        )


# {
#   "責務": ["版・時刻・世代・形式版の鮮度検査が古い・違う文書を拒否することを検査する"],
#   "フィールド": [],
#   "処理": ["正常な文書と、各拒否理由の文書を判定して結果を比べる"]
# }
class HintFreshnessTest(_RejectingTestCase):
    # {
    #   "責務": ["_check: 既定の期待値でcheck_freshnessを呼び、判定結果を返す"],
    #   "処理": ["既定の版と世代を入れ、引数で差し替えてcheck_freshnessへ渡す"],
    #   "引数": ["context: 判定するHintContext", "now_ms: 評価時刻（ms）", "overrides: 期待値の差し替え"],
    #   "戻り値": ["FreshnessDecision: 判定結果"]
    # }
    def _check(
        self, context: hc.HintContext, now_ms: int = 1_100, **overrides: object
    ) -> DECISION:
        values: dict[str, object] = {"expected_version": 4, "current": GENERATION}
        values.update(overrides)
        return hc.check_freshness(context, now_ms=now_ms, **values)

    def test_accepts_fresh_matching_context(self) -> None:
        self.assertEqual(self._check(_context()), DECISION.ACCEPTED)

    def test_rejects_schema_mismatch(self) -> None:
        self.assertEqual(
            self._check(_context(schema_version=2)), DECISION.SCHEMA_MISMATCH
        )

    def test_rejects_version_mismatch(self) -> None:
        self.assertEqual(
            self._check(_context(), expected_version=5), DECISION.VERSION_MISMATCH
        )

    def test_rejects_not_yet_valid(self) -> None:
        self.assertEqual(self._check(_context(), now_ms=999), DECISION.NOT_YET_VALID)

    def test_expiry_is_exclusive_at_boundary(self) -> None:
        context = _context()
        self.assertEqual(self._check(context, now_ms=1_499), DECISION.ACCEPTED)
        self.assertEqual(self._check(context, now_ms=1_500), DECISION.EXPIRED)

    def test_rejects_generation_mismatch_for_each_field(self) -> None:
        context = _context()
        for name, value in (("frame", 4), ("snapshot", 3), ("turn", 6), ("action", 8)):
            with self.subTest(field=name):
                changed = hc.HintGeneration(**{**GENERATION.__dict__, name: value})
                self.assertEqual(
                    self._check(context, current=changed), DECISION.GENERATION_MISMATCH
                )

    def test_expiry_is_checked_before_generation(self) -> None:
        changed = hc.HintGeneration(frame=9, snapshot=9, turn=9, action=9)
        self.assertEqual(
            self._check(_context(), now_ms=2_000, current=changed), DECISION.EXPIRED
        )

    def test_freshness_rejects_non_int_now(self) -> None:
        with self.assertRaises(hc.HintContextError):
            hc.check_freshness(
                _context(), now_ms=1.5, expected_version=4, current=GENERATION
            )


if __name__ == "__main__":
    unittest.main()
