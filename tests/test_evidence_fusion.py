"""Issue #554: 証拠の統合と衝突・再観測の判定の試験。"""

import unittest

from ai_game_player.evidence_fusion import (
    ContributionReason,
    FailureReason,
    FusionFailure,
    FusionInput,
    FusionPolicy,
    FusionStatus,
    NextStep,
    fuse_evidence,
)
from ai_game_player.method_reliability import (
    MethodEvidence,
    MethodKey,
    MethodReliabilityProfile,
    MethodReliabilityTable,
    ReliabilityKind,
    TaskCategory,
)

GENERATION = 5


# {
#   "責務": {"_method": "試験用の手法キーを作る"},
#   "処理": ["手法IDだけを変えたキーを返す"],
#   "引数": {"method_id": "手法ID"},
#   "戻り値": {"MethodKey": "手法キー"}
# }
def _method(method_id: str) -> MethodKey:
    return MethodKey(method_id, "v1", "local")


# {
#   "責務": {"_profile": "試験用の信頼度プロファイルを作る"},
#   "処理": ["校正の指定があれば実測値と校正版を付ける"],
#   "引数": {"method_id": "手法ID", "reliability": "信頼度", "task": "問題種別", "calibrated": "校正済みにするか"},
#   "戻り値": {"MethodReliabilityProfile": "プロファイル"}
# }
def _profile(
    method_id: str,
    reliability: float = 1.0,
    task: TaskCategory = TaskCategory.TEXT,
    calibrated: bool = False,
) -> MethodReliabilityProfile:
    extra = {}
    if calibrated:
        extra = {
            "measured_reliability": reliability,
            "sample_count": 10,
            "calibration_id": "cal-1",
        }
    return MethodReliabilityProfile(_method(method_id), task, reliability, **extra)


# {
#   "責務": {"_table": "試験用の信頼度表を作る"},
#   "処理": ["指定が無ければ手法a〜dを信頼度1にする"],
#   "引数": {"profiles": "プロファイル列"},
#   "戻り値": {"MethodReliabilityTable": "信頼度表"}
# }
def _table(*profiles: MethodReliabilityProfile) -> MethodReliabilityTable:
    return MethodReliabilityTable(
        "table-1", profiles or tuple(_profile(name) for name in "abcd")
    )


# {
#   "責務": {"_input": "試験用の入力を1件作る"},
#   "処理": ["固定の場面と取得時刻で証拠を作り、値と組にする"],
#   "引数": {"evidence_id": "参照ID", "method_id": "手法ID", "value": "値", "score": "自己申告値", "consistency": "時間の一貫性", "dangerous": "危険フラグ", "evidence_fields": "証拠の上書き項目"},
#   "戻り値": {"FusionInput": "入力"}
# }
def _input(
    evidence_id: str,
    method_id: str,
    value: str,
    score: float | None = 0.6,
    consistency: float | None = None,
    dangerous: bool = False,
    **evidence_fields: object,
) -> FusionInput:
    fields = {
        "task": TaskCategory.TEXT,
        "game_id": "game",
        "scene_id": "scene",
        "frame_generation": GENERATION,
        "turn": 1,
        "captured_at_ns": 100,
    }
    fields.update(evidence_fields)
    evidence = MethodEvidence(evidence_id, _method(method_id), score=score, **fields)
    return FusionInput(evidence, value, consistency, dangerous)


# {
#   "責務": {"_fuse": "試験用の既定値で統合する"},
#   "処理": ["表と方針の指定が無ければ既定を使う"],
#   "引数": {"inputs": "入力列", "table": "信頼度表", "policy": "採用条件", "failures": "失敗列"},
#   "戻り値": {"FusionResult": "統合結果"}
# }
def _fuse(*inputs, table=None, policy=None, failures=()):
    return fuse_evidence(
        inputs,
        table=table or _table(),
        policy=policy or FusionPolicy("policy-1"),
        current_frame_generation=GENERATION,
        failures=failures,
    )


# {
#   "責務": {"EvidenceFusionTest": "設計書の受入条件を確かめる"},
#   "フィールド": {}
# }
class EvidenceFusionTest(unittest.TestCase):
    # {
    #   "責務": {"_reasons": "参照IDごとの扱いの理由を取り出す"},
    #   "処理": ["contributionsを辞書にする"],
    #   "引数": {"self": "試験", "result": "統合結果"},
    #   "戻り値": {"dict": "参照IDから理由への対応"}
    # }
    def _reasons(self, result):
        return {item.evidence_id: item.reason for item in result.contributions}

    # {
    #   "責務": {"test_fully_correlated_inputs_do_not_add": "同じ相関IDの2件は点数が増えないことを確かめる"},
    #   "処理": ["同じ相関IDの0.6を2件統合し、現行の式の値と比べる"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_fully_correlated_inputs_do_not_add(self):
        result = _fuse(
            _input("e1", "a", "x", correlation_id="same"),
            _input("e2", "b", "x", correlation_id="same"),
        )
        current_formula = 1 - (1 - 0.6 * 1.0) * (1 - 0.6 * 1.0)
        self.assertAlmostEqual(current_formula, 0.84)
        self.assertEqual(result.score, 0.6)
        self.assertLess(result.score, current_formula)
        self.assertEqual(result.ranking[0].group_count, 1)
        self.assertEqual(
            self._reasons(result),
            {"e1": ContributionReason.COUNTED, "e2": ContributionReason.CORRELATED},
        )

    # {
    #   "責務": {"test_independent_groups_strengthen": "独立した2グループの一致が強まることを確かめる"},
    #   "処理": ["別の手法の0.6を2件統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_independent_groups_strengthen(self):
        result = _fuse(_input("e1", "a", "x"), _input("e2", "b", "x"))
        self.assertEqual(result.score, 0.84)
        self.assertEqual(result.ranking[0].group_count, 2)
        self.assertEqual(result.status, FusionStatus.ACCEPTED)
        self.assertEqual(result.next_step, NextStep.ACCEPT)
        self.assertFalse(result.conflict)
        self.assertEqual(result.policy_version, "policy-1")
        self.assertEqual(result.table_version, "table-1")

    # {
    #   "責務": {"test_task_changes_weights": "問いの種類で勝つ手法が変わることを確かめる"},
    #   "処理": ["同じ手法の組を数値・icon・sceneの問いで統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_task_changes_weights(self):
        methods = ("numeric_ocr", "template", "vlm")
        winners = {
            TaskCategory.NUMERIC: "numeric_ocr",
            TaskCategory.ICON: "template",
            TaskCategory.SCENE: "vlm",
        }
        table = _table(
            *(
                _profile(name, 0.9 if name == winner else 0.3, task)
                for task, winner in winners.items()
                for name in methods
            )
        )
        for task, winner in winners.items():
            with self.subTest(task=task):
                result = _fuse(
                    *(_input(name, name, name, 1.0, task=task) for name in methods),
                    table=table,
                )
                self.assertEqual(result.value, winner)

    # {
    #   "責務": {"test_conflict_is_kept": "接戦は再観測、大差は採用しつつ衝突の事実を残すことを確かめる"},
    #   "処理": ["点差の小さい組と大きい組を統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_conflict_is_kept(self):
        close = _fuse(_input("e1", "a", "x", 0.8), _input("e2", "b", "y", 0.75))
        self.assertEqual(close.status, FusionStatus.CONFLICT)
        self.assertEqual(close.next_step, NextStep.REOBSERVE)
        self.assertEqual((close.value, close.score), ("x", 0.8))
        self.assertTrue(close.conflict)
        wide = _fuse(_input("e1", "a", "x", 0.9), _input("e2", "b", "y", 0.2))
        self.assertEqual(wide.status, FusionStatus.ACCEPTED)
        self.assertTrue(wide.conflict)

    # {
    #   "責務": {"test_failures_and_no_evidence": "失敗の4理由が残り、票が無ければfallbackになることを確かめる"},
    #   "処理": ["入力なしで4件の失敗を渡し、並び順も確かめる"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_failures_and_no_evidence(self):
        failures = (
            FusionFailure(_method("d"), FailureReason.DEPENDENCY_MISSING),
            FusionFailure(_method("c"), FailureReason.TIMEOUT),
            FusionFailure(_method("b"), FailureReason.ERROR),
            FusionFailure(_method("a"), FailureReason.NO_RESULT),
        )
        result = _fuse(failures=failures)
        self.assertEqual(result.status, FusionStatus.NO_EVIDENCE)
        self.assertEqual(result.next_step, NextStep.FALLBACK)
        self.assertIsNone(result.value)
        self.assertIsNone(result.score)
        self.assertFalse(result.calibrated_support)
        self.assertEqual(result.failures, tuple(reversed(failures)))
        self.assertEqual(
            [item["reason"] for item in result.to_dict()["failures"]],
            ["no_result", "error", "timeout", "dependency_missing"],
        )

    # {
    #   "責務": {"test_unknown_reliability_and_no_score": "不明とscoreなしが強さ0になることを確かめる"},
    #   "処理": ["表に無い手法、scoreなし、score0の入力だけを統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_unknown_reliability_and_no_score(self):
        result = _fuse(
            _input("e1", "other", "x"),
            _input("e2", "a", "y", None),
            _input("e3", "b", "z", 0.0),
        )
        self.assertEqual(
            self._reasons(result),
            {
                "e1": ContributionReason.UNKNOWN_RELIABILITY,
                "e2": ContributionReason.NO_SCORE,
                "e3": ContributionReason.ZERO_STRENGTH,
            },
        )
        self.assertEqual([item.strength for item in result.contributions], [0] * 3)
        self.assertEqual(
            result.contributions[0].reliability_kind, ReliabilityKind.UNKNOWN
        )
        self.assertEqual(result.next_step, NextStep.FALLBACK)
        self.assertFalse(result.conflict)

    # {
    #   "責務": {"test_group_tie_does_not_vote": "グループ内で値が割れて同点なら投票しないことを確かめる"},
    #   "処理": ["同点の2値と弱い3件目を同じグループで統合し、同値の同点は投票することも確かめる"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_group_tie_does_not_vote(self):
        result = _fuse(
            _input("e1", "a", "x", correlation_id="g"),
            _input("e2", "b", "y", correlation_id="g"),
            _input("e3", "c", "x", 0.1, correlation_id="g"),
            _input("e4", "d", "z", 0.0, correlation_id="g"),
        )
        self.assertEqual(
            self._reasons(result),
            {
                "e1": ContributionReason.GROUP_TIE,
                "e2": ContributionReason.GROUP_TIE,
                "e3": ContributionReason.GROUP_TIE,
                "e4": ContributionReason.ZERO_STRENGTH,
            },
        )
        self.assertEqual(result.ranking, ())
        self.assertEqual(result.status, FusionStatus.NO_EVIDENCE)
        self.assertTrue(result.conflict)
        same = _fuse(
            _input("e2", "b", "x", correlation_id="g"),
            _input("e1", "a", "x", correlation_id="g"),
        )
        self.assertEqual(self._reasons(same)["e1"], ContributionReason.COUNTED)
        self.assertEqual(self._reasons(same)["e2"], ContributionReason.CORRELATED)

    # {
    #   "責務": {"test_stale_is_excluded_but_kept": "古い世代が点数に入らず理由付きで残ることを確かめる"},
    #   "処理": ["現在と古い世代の入力を統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_stale_is_excluded_but_kept(self):
        result = _fuse(
            _input("e1", "a", "x"),
            _input("e2", "b", "y", 1.0, frame_generation=GENERATION - 1),
        )
        stale = result.contributions[1]
        self.assertEqual(stale.reason, ContributionReason.STALE)
        self.assertIsNone(stale.correlation_id)
        self.assertEqual(stale.strength, 0)
        self.assertEqual([item.value for item in result.ranking], ["x"])
        self.assertEqual(result.score, 0.6)
        self.assertFalse(result.conflict)

    # {
    #   "責務": {"test_low_temporal_consistency_lowers_strength": "一貫性が低いと強さが下がることを確かめる"},
    #   "処理": ["一貫性0.5の入力を統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_low_temporal_consistency_lowers_strength(self):
        result = _fuse(_input("e1", "a", "x", 0.8, consistency=0.5))
        self.assertEqual(result.contributions[0].strength, 0.4)
        self.assertEqual(result.contributions[0].temporal_consistency, 0.5)
        self.assertEqual(result.status, FusionStatus.LOW_EVIDENCE)

    # {
    #   "責務": {"test_boundaries_and_two_conflicts": "閾値と点差の境界、衝突の事実と状態の違いを確かめる"},
    #   "処理": ["閾値と点差が等しい組と、点数不足で値が割れた組を統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_boundaries_and_two_conflicts(self):
        edge = _fuse(_input("e1", "a", "x", 0.7), _input("e2", "b", "y", 0.5))
        self.assertEqual(edge.status, FusionStatus.ACCEPTED)
        self.assertTrue(edge.conflict)
        low = _fuse(_input("e1", "a", "x", 0.6), _input("e2", "b", "y", 0.1))
        self.assertEqual(low.status, FusionStatus.LOW_EVIDENCE)
        self.assertEqual(low.next_step, NextStep.REOBSERVE)
        self.assertTrue(low.conflict)

    # {
    #   "責務": {"test_noisy_weak_inputs_do_not_flip_result": "強い入力1件に弱い雑音が3件混ざっても結果が変わらないことを確かめる"},
    #   "処理": ["強い入力だけの統合結果を基準にし、弱い別値の3件を足して、値・点数・衝突・ranking を比べる"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_noisy_weak_inputs_do_not_flip_result(self):
        strong = _input("e1", "a", "x", 0.9)
        baseline = _fuse(strong)
        noisy = _fuse(
            strong,
            _input("e2", "b", "y", 0.2),
            _input("e3", "c", "z", 0.15),
            _input("e4", "d", "w", 0.1),
        )
        self.assertEqual(noisy.status, FusionStatus.ACCEPTED)
        self.assertEqual(noisy.value, "x")
        self.assertEqual(noisy.score, baseline.score)
        self.assertTrue(noisy.conflict)
        self.assertEqual(
            sorted(item.value for item in noisy.ranking), ["w", "x", "y", "z"]
        )

    # {
    #   "責務": {"test_calibrated_support_requirement": "校正の要求がuncalibratedとacceptedを分けることを確かめる"},
    #   "処理": ["未校正の混在と全件校正済みを、校正必須の方針で統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_calibrated_support_requirement(self):
        policy = FusionPolicy("strict", require_calibrated_support=True)
        table = _table(
            _profile("a", calibrated=True),
            _profile("b", calibrated=True),
        )
        first = _input("e1", "a", "x", 0.8, calibration_id="cal-s")
        mixed = _fuse(first, _input("e2", "b", "x", 0.8), table=table, policy=policy)
        self.assertEqual(mixed.status, FusionStatus.UNCALIBRATED)
        self.assertEqual(mixed.next_step, NextStep.REOBSERVE)
        self.assertFalse(mixed.calibrated_support)
        calibrated = _fuse(
            first,
            _input("e2", "b", "x", 0.8, calibration_id="cal-s"),
            table=table,
            policy=policy,
        )
        self.assertEqual(calibrated.status, FusionStatus.ACCEPTED)
        self.assertTrue(calibrated.calibrated_support)
        # 信頼度の由来がcalibratedでなければ、scoreの申告だけでは校正済みにしない
        declared = _fuse(first, policy=policy)
        self.assertEqual(declared.status, FusionStatus.UNCALIBRATED)

    # {
    #   "責務": {"test_one_dangerous_input_marks_result": "弱い1件の危険が結果に残ることを確かめる"},
    #   "処理": ["安全な多数と、強さ0や古い危険な入力を統合する"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_one_dangerous_input_marks_result(self):
        safe = (_input("e1", "a", "x", 0.9), _input("e2", "b", "x", 0.9))
        self.assertFalse(_fuse(*safe).dangerous)
        for weak in (
            _input("e3", "c", "y", 0.1, dangerous=True),
            _input("e3", "c", "y", 0.0, dangerous=True),
            _input("e3", "c", "y", dangerous=True, frame_generation=0),
        ):
            result = _fuse(*safe, weak)
            self.assertTrue(result.dangerous)
            self.assertEqual(result.value, "x")

    # {
    #   "責務": {"test_input_order_does_not_matter": "順番を変えても同じ結果になることを確かめる"},
    #   "処理": ["入力と失敗を逆順や回転した順にして辞書を比べる"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_input_order_does_not_matter(self):
        inputs = (
            _input("e1", "a", "x", 0.31, correlation_id="g"),
            _input("e2", "b", "x", 0.77),
            _input("e3", "c", "y", 0.53),
            _input("e4", "d", "x", 0.13),
            _input("e5", "a", "y", 0.2, frame_generation=0),
        )
        failures = (
            FusionFailure(MethodKey("a", "v1", "local", "model"), FailureReason.ERROR),
            FusionFailure(_method("a"), FailureReason.TIMEOUT),
            FusionFailure(_method("a"), FailureReason.ERROR),
        )
        expected = _fuse(*inputs, failures=failures).to_dict()
        for shift in range(len(inputs)):
            rotated = inputs[shift:] + inputs[:shift]
            for order in (rotated, rotated[::-1]):
                actual = _fuse(*order, failures=failures[::-1]).to_dict()
                self.assertEqual(actual, expected)

    # {
    #   "責務": {"test_invalid_inputs_are_rejected": "不正な入力がValueErrorになることを確かめる"},
    #   "処理": ["混在、重複、上限超過、型違反、非有限値を順に試す"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_invalid_inputs_are_rejected(self):
        good = _input("e1", "a", "x")
        failure = FusionFailure(_method("a"), FailureReason.ERROR)
        table = _table()
        policy = FusionPolicy("p")
        kwargs = {
            "table": table,
            "policy": policy,
            "current_frame_generation": GENERATION,
        }
        cases = {
            "mixed_task": lambda: _fuse(
                good, _input("e2", "a", "x", task=TaskCategory.ICON)
            ),
            "mixed_game": lambda: _fuse(good, _input("e2", "a", "x", game_id="g2")),
            "mixed_scene": lambda: _fuse(good, _input("e2", "a", "x", scene_id="s2")),
            "duplicate_id": lambda: _fuse(good, good),
            "too_many_inputs": lambda: _fuse(
                *(_input(f"e{i}", "a", "x") for i in range(257))
            ),
            "too_many_failures": lambda: _fuse(failures=(failure,) * 257),
            "list_inputs": lambda: fuse_evidence([good], **kwargs),
            "list_failures": lambda: fuse_evidence((), failures=[], **kwargs),
            "input_type": lambda: fuse_evidence((good.evidence,), **kwargs),
            "failure_type": lambda: _fuse(failures=("error",)),
            "table_type": lambda: fuse_evidence((), **{**kwargs, "table": None}),
            "policy_type": lambda: fuse_evidence((), **{**kwargs, "policy": None}),
            "generation_bool": lambda: fuse_evidence(
                (), **{**kwargs, "current_frame_generation": True}
            ),
            "evidence_type": lambda: FusionInput("e1", "x"),
            "empty_value": lambda: FusionInput(good.evidence, ""),
            "long_value": lambda: FusionInput(good.evidence, "x" * 513),
            "value_type": lambda: FusionInput(good.evidence, 1),
            "dangerous_int": lambda: FusionInput(good.evidence, "x", dangerous=1),
            "failure_method": lambda: FusionFailure("a", FailureReason.ERROR),
            "failure_reason": lambda: FusionFailure(_method("a"), "error"),
            "policy_version": lambda: FusionPolicy(""),
            "policy_flag": lambda: FusionPolicy("p", require_calibrated_support=1),
        }
        for number in (True, float("nan"), float("inf"), 10**400, -0.1, 1.1, "1"):
            label = f"{type(number).__name__}-{str(number)[:8]}"
            cases[f"consistency-{label}"] = lambda v=number: FusionInput(
                good.evidence, "x", v
            )
            cases[f"threshold-{label}"] = lambda v=number: FusionPolicy(
                "p", accept_threshold=v
            )
            cases[f"margin-{label}"] = lambda v=number: FusionPolicy(
                "p", conflict_margin=v
            )
        for name, call in cases.items():
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    call()
        FusionInput(good.evidence, "x" * 512)

    # {
    #   "責務": {"test_maximum_load": "上限の256件が動くことを確かめる"},
    #   "処理": ["独立した256件と256件の失敗を統合する（時間は測らない）"],
    #   "引数": {"self": "試験"},
    #   "戻り値": []
    # }
    def test_maximum_load(self):
        inputs = tuple(
            _input(f"e{i:03d}", "a", f"v{i % 4}", 0.5, turn=i) for i in range(256)
        )
        failures = (FusionFailure(_method("a"), FailureReason.ERROR),) * 256
        result = _fuse(*inputs, failures=failures)
        self.assertEqual(len(result.contributions), 256)
        self.assertEqual(len(result.failures), 256)
        self.assertEqual([item.group_count for item in result.ranking], [64] * 4)
        self.assertEqual(result.status, FusionStatus.CONFLICT)


if __name__ == "__main__":
    unittest.main()
