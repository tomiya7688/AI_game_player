import unittest
from dataclasses import replace
from unittest.mock import patch

from ai_game_player import expected_effect as ee
from ai_game_player.change_snapshot import ObservationRef, TimingStatus
from ai_game_player.expected_effect import (
    ExpectedBranch,
    ExpectedEffectSnapshot,
    ExpectedOperation,
    ExpectedPredicate,
    ExpectedStatus,
    ForecastMetadata,
    freeze_expected,
)


# {
#   "責務": {"make_ref": "試験用の観測参照を作る（既定は時刻検証済み）"},
#   "処理": ["既定値へ指定の上書きを適用してObservationRefを生成する"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": {"ObservationRef": "観測参照"}
# }
def make_ref(**overrides):
    values = dict(
        session_id="session-1",
        target_id="target-1",
        source_id="source-1",
        source_generation=0,
        action_generation=0,
        frame_id="frame-1",
        frame_sequence=1,
        screen_id="screen-1",
        state_signature="sig-1",
        captured_ns=100,
        clock_id="clock-1",
        timing_status=TimingStatus.VERIFIED,
        scene_id=None,
        coordinate_space="screen",
        width=640,
        height=480,
    )
    values.update(overrides)
    return ObservationRef(**values)


# {
#   "責務": {"make_equals": "数値のEQUALS述語を作る"},
#   "処理": ["対象要素をsemantic_keyで指定し、値を与えて述語を生成する"],
#   "引数": {"predicate_id": "述語ID", "key": "意味キー", "value": "比較値"},
#   "戻り値": {"ExpectedPredicate": "EQUALS述語"}
# }
def make_equals(predicate_id, key, value):
    return ExpectedPredicate(
        id=predicate_id,
        element_ref=None,
        semantic_key=key,
        operation=ExpectedOperation.EQUALS,
        value=value,
    )


# {
#   "責務": {"make_freeze_args": "freeze_expectedの既定の引数を作る"},
#   "処理": ["時刻検証済みの観測と既定のIDを返す"],
#   "引数": {"before": "観測参照（省略時は既定）"},
#   "戻り値": {"dict": "freeze_expectedへ渡す引数"}
# }
def make_args(before=None, **overrides):
    args = dict(
        before=before if before is not None else make_ref(),
        snapshot_id="snap-1",
        action_id="act-1",
        predicates=[make_equals("p1", "score", 1)],
        branches=[ExpectedBranch("b1", ("p1",))],
        source_id="src-1",
        source_version="v1",
        created_ns=150,
        deadline_ns=1000,
    )
    args.update(overrides)
    return args


# {
#   "責務": {"ExpectedEffectValidationTest": "ExpectedEffect（操作前の予測の固定）の検査規則を、正常系と拒否系の両方で確かめる"},
#   "フィールド": {"試験方針": "各試験は1つの規則だけを確かめ、拒否される場合はValueErrorを期待する"}
# }
class ExpectedEffectValidationTest(unittest.TestCase):
    # {
    #   "責務": {"test_single_increase_is_specified": "単一のscore+10の予測がSPECIFIEDになることを確かめる"},
    #   "処理": ["INCREASE(low=10, high=10)の述語を1件で固定し、状態と理由を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_single_increase_is_specified(self):
        predicate = ExpectedPredicate(
            id="score-up",
            element_ref=None,
            semantic_key="score",
            operation=ExpectedOperation.INCREASE,
            low=10,
            high=10,
        )
        snap = freeze_expected(
            **make_args(
                predicates=[predicate],
                branches=[ExpectedBranch("b1", ("score-up",))],
            )
        )
        self.assertIs(snap.status, ExpectedStatus.SPECIFIED)
        self.assertEqual(snap.reasons, ())

    # {
    #   "責務": {"test_cross_branch_correlation_is_kept": "分岐の相関（分岐内AND・分岐間OR）が混ざらないことを確かめる"},
    #   "処理": ["A=(x2 AND y0)、B=(x0 AND y2)を保存し、組み替えや統合が起きないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_cross_branch_correlation_is_kept(self):
        predicates = [
            make_equals("x2", "x", 2),
            make_equals("y0", "y", 0),
            make_equals("x0", "x", 0),
            make_equals("y2", "y", 2),
        ]
        branches = [
            ExpectedBranch("A", ("x2", "y0")),
            ExpectedBranch("B", ("x0", "y2")),
        ]
        snap = freeze_expected(**make_args(predicates=predicates, branches=branches))
        self.assertEqual(len(snap.branches), 2)
        self.assertEqual(snap.branches[0].predicate_ids, ("x2", "y0"))
        self.assertEqual(snap.branches[1].predicate_ids, ("x0", "y2"))
        self.assertIsInstance(snap.branches[0], ExpectedBranch)

    # {
    #   "責務": {"test_shared_predicate_across_branches_is_allowed": "同じ述語を複数の分岐が参照できることを確かめる"},
    #   "処理": ["述語1件を2分岐で共有し、拒否されないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_shared_predicate_across_branches_is_allowed(self):
        predicates = [make_equals("p1", "score", 1), make_equals("p2", "lives", 3)]
        branches = [
            ExpectedBranch("A", ("p1", "p2")),
            ExpectedBranch("B", ("p2",)),
        ]
        snap = freeze_expected(**make_args(predicates=predicates, branches=branches))
        self.assertEqual(snap.status, ExpectedStatus.SPECIFIED)

    # {
    #   "責務": {"test_no_prediction_is_unknown": "予測が両方とも空ならUNKNOWNのno_predictionになることを確かめる"},
    #   "処理": ["述語と分岐を空で固定し、状態と理由を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_no_prediction_is_unknown(self):
        snap = freeze_expected(**make_args(predicates=[], branches=[]))
        self.assertIs(snap.status, ExpectedStatus.UNKNOWN)
        self.assertEqual(snap.reasons, ("no_prediction",))

    # {
    #   "責務": {"test_unknown_clock_keeps_predictions": "時刻が検証できない時にUNKNOWNになり、予測を捨てないことを確かめる"},
    #   "処理": ["timing_statusをUNKNOWNにし、time_unverifiedと予測の保持を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_clock_keeps_predictions(self):
        before = make_ref(
            timing_status=TimingStatus.UNKNOWN,
            clock_id=None,
            captured_ns=None,
            frame_sequence=None,
        )
        snap = freeze_expected(**make_args(before=before))
        self.assertIs(snap.status, ExpectedStatus.UNKNOWN)
        self.assertEqual(snap.reasons, ("time_unverified",))
        self.assertEqual(len(snap.predicates), 1)
        self.assertEqual(snap.before.captured_ns, None)

    # {
    #   "責務": {"test_verified_capture_after_created_is_rejected": "検証済みの取得時刻が固定時刻より後なら拒否することを確かめる"},
    #   "処理": ["captured_ns > created_nsで呼び出し、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_verified_capture_after_created_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "captured_ns"):
            freeze_expected(**make_args(before=make_ref(captured_ns=200)))

    # {
    #   "責務": {"test_wrong_before_type_is_rejected": "観測参照以外を拒否することを確かめる"},
    #   "処理": ["before=文字列で呼び出し、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_wrong_before_type_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "ObservationRef"):
            freeze_expected(**make_args(before="not-a-ref"))

    # {
    #   "責務": {"test_created_must_precede_deadline": "作成時刻と期限の前後関係を確かめる"},
    #   "処理": ["created_ns == deadline_nsで呼び出し、拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_created_must_precede_deadline(self):
        with self.assertRaisesRegex(ValueError, "before deadline"):
            freeze_expected(**make_args(created_ns=500, deadline_ns=500))

    # {
    #   "責務": {"test_invalid_numbers_are_rejected": "bool・NaN・負の許容差など不正な数値を拒否することを確かめる"},
    #   "処理": ["True、NaN、負の許容差のEQUALS述語を作り、それぞれValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_numbers_are_rejected(self):
        with self.assertRaises(ValueError):
            make_equals("p", "score", True)
        with self.assertRaises(ValueError):
            make_equals("p", "score", float("nan"))
        with self.assertRaisesRegex(ValueError, "abs_tolerance"):
            ExpectedPredicate(
                id="p",
                element_ref=None,
                semantic_key="score",
                operation=ExpectedOperation.EQUALS,
                value=1,
                abs_tolerance=-0.5,
            )

    # {
    #   "責務": {"test_presence_rejects_value": "APPEARに値を入れると拒否することを確かめる"},
    #   "処理": ["APPEARにvalueを設定し、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_presence_rejects_value(self):
        with self.assertRaisesRegex(ValueError, "must not set value"):
            ExpectedPredicate(
                id="p",
                element_ref="e1",
                semantic_key=None,
                operation=ExpectedOperation.APPEAR,
                value=1,
            )

    # {
    #   "責務": {"test_increase_range_is_checked": "INCREASEの絶対差の範囲（0<=low<=high）を確かめる"},
    #   "処理": ["low>highと負のlowを作り、それぞれValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_increase_range_is_checked(self):
        with self.assertRaisesRegex(ValueError, "low and high"):
            ExpectedPredicate(
                id="p",
                element_ref=None,
                semantic_key="score",
                operation=ExpectedOperation.INCREASE,
                low=5,
                high=1,
            )
        with self.assertRaisesRegex(ValueError, "low and high"):
            ExpectedPredicate(
                id="p",
                element_ref=None,
                semantic_key="score",
                operation=ExpectedOperation.DECREASE,
                low=-1,
                high=1,
            )

    # {
    #   "責務": {"test_equals_requires_value": "EQUALSに比較値が無いと拒否することを確かめる"},
    #   "処理": ["value=Noneで述語を作り、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_equals_requires_value(self):
        with self.assertRaisesRegex(ValueError, "EQUALS requires"):
            ExpectedPredicate(
                id="p",
                element_ref=None,
                semantic_key="score",
                operation=ExpectedOperation.EQUALS,
            )

    # {
    #   "責務": {"test_transition_requires_scene_key": "TRANSITIONがsemantic_key='scene'でなければ拒否することを確かめる"},
    #   "処理": ["semantic_key='score'のTRANSITIONを作り、ValueErrorを確かめる。'scene'なら通ることも確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_transition_requires_scene_key(self):
        with self.assertRaisesRegex(ValueError, "scene"):
            ExpectedPredicate(
                id="p",
                element_ref=None,
                semantic_key="score",
                operation=ExpectedOperation.TRANSITION,
            )
        ok = ExpectedPredicate(
            id="p",
            element_ref=None,
            semantic_key="scene",
            operation=ExpectedOperation.TRANSITION,
        )
        self.assertEqual(ok.semantic_key, "scene")

    # {
    #   "責務": {"test_predicate_needs_a_target": "element_refとsemantic_keyの両方が無い述語を拒否することを確かめる"},
    #   "処理": ["両方Noneで述語を作り、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_predicate_needs_a_target(self):
        with self.assertRaisesRegex(ValueError, "element_ref or semantic_key"):
            ExpectedPredicate(
                id="p",
                element_ref=None,
                semantic_key=None,
                operation=ExpectedOperation.UNCHANGED,
            )

    # {
    #   "責務": {"test_branch_reference_integrity": "分岐の空・重複・未定義・未使用を拒否することを確かめる"},
    #   "処理": ["重複ID、空の分岐、未定義参照、未使用の述語をそれぞれ与え、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_branch_reference_integrity(self):
        with self.assertRaisesRegex(ValueError, "at least one"):
            ExpectedBranch("A", ())
        with self.assertRaisesRegex(ValueError, "twice"):
            ExpectedBranch("A", ("p1", "p1"))
        with self.assertRaisesRegex(ValueError, "branch ids must be unique"):
            freeze_expected(
                **make_args(
                    branches=[
                        ExpectedBranch("A", ("p1",)),
                        ExpectedBranch("A", ("p1",)),
                    ]
                )
            )
        with self.assertRaisesRegex(ValueError, "undefined predicate"):
            freeze_expected(**make_args(branches=[ExpectedBranch("A", ("missing",))]))
        with self.assertRaisesRegex(ValueError, "not used"):
            freeze_expected(
                **make_args(
                    predicates=[make_equals("p1", "a", 1), make_equals("p2", "b", 1)],
                    branches=[ExpectedBranch("A", ("p1",))],
                )
            )
        with self.assertRaisesRegex(ValueError, "predicate ids must be unique"):
            freeze_expected(
                **make_args(
                    predicates=[make_equals("p1", "a", 1), make_equals("p1", "b", 1)],
                    branches=[ExpectedBranch("A", ("p1",))],
                )
            )

    # {
    #   "責務": {"test_predicate_limit_boundary": "述語の上限16件の境界（16は通り17は拒否）を確かめる"},
    #   "処理": ["16件を分岐で全部使って成立させ、17件は件数上限で拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_predicate_limit_boundary(self):
        predicates16 = [make_equals(f"p{i}", "k", i) for i in range(16)]
        branches = [
            ExpectedBranch("A", tuple(f"p{i}" for i in range(8))),
            ExpectedBranch("B", tuple(f"p{i}" for i in range(8, 16))),
        ]
        snap = freeze_expected(**make_args(predicates=predicates16, branches=branches))
        self.assertEqual(len(snap.predicates), 16)
        predicates17 = [make_equals(f"p{i}", "k", i) for i in range(17)]
        branches17 = [
            ExpectedBranch("A", tuple(f"p{i}" for i in range(9))),
            ExpectedBranch("B", tuple(f"p{i}" for i in range(9, 17))),
        ]
        with self.assertRaisesRegex(ValueError, "predicates exceed 16"):
            freeze_expected(**make_args(predicates=predicates17, branches=branches17))

    # {
    #   "責務": {"test_branch_limit_boundary": "分岐の上限8件の境界（8は通り9は拒否）を確かめる"},
    #   "処理": ["8分岐は通り、9分岐は件数上限で拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_branch_limit_boundary(self):
        predicates = [make_equals(f"p{i}", "k", i) for i in range(9)]
        eight = [ExpectedBranch(f"b{i}", (f"p{i}",)) for i in range(8)]
        snap = freeze_expected(**make_args(predicates=predicates[:8], branches=eight))
        self.assertEqual(len(snap.branches), 8)
        nine = [ExpectedBranch(f"b{i}", (f"p{i}",)) for i in range(9)]
        with self.assertRaisesRegex(ValueError, "branches exceed 8"):
            freeze_expected(**make_args(predicates=predicates, branches=nine))

    # {
    #   "責務": {"test_per_branch_reference_limit": "1分岐の参照上限16件の境界を確かめる"},
    #   "処理": ["16参照の分岐は通り、17参照は分岐の件数上限で拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_per_branch_reference_limit(self):
        predicates = [make_equals(f"p{i}", "k", i) for i in range(16)]
        ok = ExpectedBranch("A", tuple(f"p{i}" for i in range(16)))
        snap = freeze_expected(**make_args(predicates=predicates, branches=[ok]))
        self.assertEqual(len(snap.branches[0].predicate_ids), 16)
        with self.assertRaisesRegex(ValueError, "exceed 16"):
            ExpectedBranch("A", tuple(f"p{i}" for i in range(17)))

    # {
    #   "責務": {"test_forecast_distribution_is_kept": "確率A=0.9、B=0.1の分布を保持することを確かめる"},
    #   "処理": ["分布付きの来歴で固定し、分布の値が変わらず残ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_forecast_distribution_is_kept(self):
        forecast = ForecastMetadata(
            goal_id="goal-1",
            producer_version="pv-1",
            confidence=0.9,
            calibration_ref="cal-1",
            distribution=[("A", 0.9), ("B", 0.1)],
        )
        snap = freeze_expected(
            **make_args(
                predicates=[make_equals("p1", "a", 1), make_equals("p2", "b", 1)],
                branches=[ExpectedBranch("A", ("p1",)), ExpectedBranch("B", ("p2",))],
                forecast=forecast,
            )
        )
        self.assertEqual(snap.forecast.distribution, (("A", 0.9), ("B", 0.1)))

    # {
    #   "責務": {"test_forecast_distribution_is_validated": "分布の欠け・総和・校正参照の欠落を拒否することを確かめる"},
    #   "処理": ["分岐Bの欠け、総和1.1、校正参照なしのそれぞれでValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_forecast_distribution_is_validated(self):
        branches = [ExpectedBranch("A", ("p1",)), ExpectedBranch("B", ("p2",))]
        predicates = [make_equals("p1", "a", 1), make_equals("p2", "b", 1)]
        with self.assertRaisesRegex(ValueError, "cover exactly"):
            freeze_expected(
                **make_args(
                    predicates=predicates,
                    branches=branches,
                    forecast=ForecastMetadata(
                        goal_id="g",
                        producer_version="v",
                        calibration_ref="c",
                        distribution=[("A", 1.0)],
                    ),
                )
            )
        with self.assertRaisesRegex(ValueError, "sum to 1"):
            ForecastMetadata(
                goal_id="g",
                producer_version="v",
                calibration_ref="c",
                distribution=[("A", 0.9), ("B", 0.2)],
            )
        with self.assertRaisesRegex(ValueError, "calibration_ref"):
            ForecastMetadata(
                goal_id="g",
                producer_version="v",
                distribution=[("A", 0.9), ("B", 0.1)],
            )

    # {
    #   "責務": {"test_digest_is_stable_and_sensitive": "同内容のdigestは同じ、値を変えると別になることを確かめる"},
    #   "処理": ["同じ入力を2回固定して同一を確かめ、閾値を変えて別のdigestになることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_digest_is_stable_and_sensitive(self):
        first = freeze_expected(**make_args())
        second = freeze_expected(**make_args())
        self.assertEqual(first.content_digest, second.content_digest)
        changed = freeze_expected(
            **make_args(predicates=[make_equals("p1", "score", 2)])
        )
        self.assertNotEqual(first.content_digest, changed.content_digest)
        self.assertEqual(len(first.content_digest), 64)

    # {
    #   "責務": {"test_digest_size_limit_fails_closed": "digestの上限超過で部分的な結果を返さず拒否することを確かめる"},
    #   "処理": ["上限を極端に小さく差し替えて固定し、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_digest_size_limit_fails_closed(self):
        with patch.object(ee, "MAX_DIGEST_PAYLOAD_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "digest size"):
                freeze_expected(**make_args())

    # {
    #   "責務": {"test_snapshot_is_immune_to_caller_mutation": "呼び出し元が後から元のリストを変えても結果が変わらないことを確かめる"},
    #   "処理": ["述語と分岐のリストを固定後に書き換え、保持値と内容が変わらないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_snapshot_is_immune_to_caller_mutation(self):
        predicates = [make_equals("p1", "a", 1)]
        branches = [ExpectedBranch("A", ("p1",))]
        snap = freeze_expected(**make_args(predicates=predicates, branches=branches))
        digest = snap.content_digest
        predicates.append(make_equals("p2", "b", 1))
        branches.clear()
        self.assertEqual(len(snap.predicates), 1)
        self.assertEqual(len(snap.branches), 1)
        self.assertEqual(snap.content_digest, digest)
        self.assertIsInstance(snap, ExpectedEffectSnapshot)

    # {
    #   "責務": {"test_identifier_length_is_checked": "ID文字列の256バイト上限を確かめる"},
    #   "処理": ["256バイトは通り、257バイトは拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_identifier_length_is_checked(self):
        snap = freeze_expected(**make_args(snapshot_id="a" * 256))
        self.assertEqual(len(snap.snapshot_id), 256)
        with self.assertRaisesRegex(ValueError, "256 bytes"):
            freeze_expected(**make_args(snapshot_id="a" * 257))

    # {
    #   "責務": {"test_distribution_none_probability_is_rejected": "分布の確率にNoneを渡すと、TypeErrorではなくValueErrorで拒否されることを確かめる"},
    #   "処理": ["確率Noneの分布で来歴を作り、ValueErrorを確かめる。TypeErrorにならないことも確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_distribution_none_probability_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            ForecastMetadata(
                goal_id="g",
                producer_version="v",
                calibration_ref="c",
                distribution=[("A", None), ("B", 1.0)],
            )
        self.assertNotIsInstance(caught.exception, TypeError)

    # {
    #   "責務": {"test_none_confidence_and_distribution_are_allowed": "確信度と分布がNoneの来歴は従来どおり許可されることを確かめる"},
    #   "処理": ["confidence=None、distribution=Noneの来歴を作り、例外が出ないことと値を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_none_confidence_and_distribution_are_allowed(self):
        forecast = ForecastMetadata(goal_id="g", producer_version="v")
        self.assertIsNone(forecast.confidence)
        self.assertIsNone(forecast.distribution)

    # {
    #   "責務": {"test_direct_snapshot_construction_is_checked": "Snapshotを直接構築しても、可変リスト・digest不一致・status/reasons不整合が拒否されることを確かめる"},
    #   "処理": ["freeze_expectedで作った正しいSnapshotを基に、各項目を1つずつ壊してdataclasses.replaceで再構築し、ValueErrorを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_direct_snapshot_construction_is_checked(self):
        snap = freeze_expected(**make_args())
        with self.assertRaisesRegex(ValueError, "must be a tuple"):
            replace(snap, predicates=list(snap.predicates))
        with self.assertRaisesRegex(ValueError, "must be a tuple"):
            replace(snap, branches=list(snap.branches))
        with self.assertRaisesRegex(ValueError, "content_digest"):
            replace(snap, content_digest="0" * 64)
        with self.assertRaisesRegex(ValueError, "status and reasons"):
            replace(snap, status=ExpectedStatus.UNKNOWN)
        with self.assertRaisesRegex(ValueError, "status and reasons"):
            replace(snap, reasons=("time_unverified",))
        with self.assertRaisesRegex(ValueError, "ObservationRef"):
            replace(snap, before=None)

    # {
    #   "責務": {"test_direct_snapshot_matching_content_is_accepted": "内容とdigestが一致する直接構築は受け入れられることを確かめる"},
    #   "処理": ["freeze_expectedの結果と同じ値をdataclasses.replaceで再構築し、同じdigestとstatusを持つことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_direct_snapshot_matching_content_is_accepted(self):
        snap = freeze_expected(**make_args())
        rebuilt = replace(snap)
        self.assertEqual(rebuilt.content_digest, snap.content_digest)
        self.assertIs(rebuilt.status, ExpectedStatus.SPECIFIED)

    # {
    #   "責務": {"test_unknown_status_must_match_time_and_predicates": "時刻不明の理由が無いSPECIFIEDや、時刻検証済みなのにtime_unverifiedを持つ直接構築を拒否することを確かめる"},
    #   "処理": ["時刻不明のSnapshotを作り、reasonsを空にして拒否されることを確かめる。検証済みのSnapshotにtime_unverifiedを付けても拒否されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_status_must_match_time_and_predicates(self):
        unknown = freeze_expected(
            **make_args(
                before=make_ref(
                    timing_status=TimingStatus.UNKNOWN,
                    clock_id=None,
                    captured_ns=None,
                    frame_sequence=None,
                )
            )
        )
        with self.assertRaisesRegex(ValueError, "status and reasons"):
            replace(unknown, status=ExpectedStatus.SPECIFIED, reasons=())
        verified = freeze_expected(**make_args())
        with self.assertRaisesRegex(ValueError, "status and reasons"):
            replace(
                verified,
                status=ExpectedStatus.UNKNOWN,
                reasons=("time_unverified",),
            )


if __name__ == "__main__":
    unittest.main()
