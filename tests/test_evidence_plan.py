"""Issue #551: EvidencePlanの型付き契約とCheap-first policyの試験。"""

import json
import unittest
from dataclasses import replace
from time import perf_counter

from ai_game_player.action_safety import SafetyStatus
from ai_game_player.decision_reliability import ReliabilityStatus
from ai_game_player.evidence_plan import (
    EvidenceBudget,
    EvidenceNeed,
    EvidenceOption,
    EvidenceScope,
    EvidenceSignals,
    plan_evidence,
)
from ai_game_player.method_reliability import TaskCategory
from ai_game_player.planning_outcome import PlanningOutcome

SCOPE = EvidenceScope(
    task=TaskCategory.TEXT, scene_id="scene_a", roi_id="roi_1", coverage=0.9
)


# {
#   "責務": {"_clear": "全信号が安全で確かな入力を作る"},
#   "処理": ["確信度・被覆・フラグを既定の良い値にした信号を返す"],
#   "引数": [],
#   "戻り値": {"EvidenceSignals": "安定した入力"}
# }
def _clear(**changes: object) -> EvidenceSignals:
    base = EvidenceSignals(
        scope=SCOPE,
        recognition_confidence=0.95,
        candidate_margin=0.5,
        observation_noise=0.1,
        unknownness_persistent=False,
        recognition_error=False,
        frame_generation_mismatch=False,
        decision_disagreement=False,
        reliability=ReliabilityStatus.TRUST,
        safety=SafetyStatus.SAFE,
        high_risk=False,
        recent_failure=False,
    )
    return replace(base, **changes)


# {
#   "責務": {"_budget": "既定の十分な予算を作る"},
#   "処理": ["Frame数・判断回数・計算量・追加件数・時間を広めに設定する"],
#   "引数": {"max_frames": "Frame上限", "max_compute_units": "計算量上限", "max_escalations": "追加件数上限", "deadline_ms": "時間"},
#   "戻り値": {"EvidenceBudget": "予算"}
# }
def _budget(
    max_frames: int = 5,
    max_compute_units: int = 16,
    max_escalations: int = 3,
    deadline_ms: float = 1000.0,
) -> EvidenceBudget:
    return EvidenceBudget(
        max_frames=max_frames,
        max_samples=5,
        max_compute_units=max_compute_units,
        max_escalations=max_escalations,
        deadline_ms=deadline_ms,
    )


# {
#   "責務": {"_options": "各需要に対する候補の標準的な組を作る"},
#   "処理": ["非MLのframe候補・MLのframe候補・判断候補・verifier候補を並べる"],
#   "引数": [],
#   "戻り値": {"tuple": "EvidenceOptionの並び"}
# }
def _options() -> tuple[EvidenceOption, ...]:
    return (
        EvidenceOption(
            "frames_ml_3", EvidenceNeed.VISION, 3, 1, False, False, 4, 200.0
        ),
        EvidenceOption(
            "roi_refine_cheap", EvidenceNeed.VISION, 3, 1, False, True, 1, 5.0
        ),
        EvidenceOption(
            "decision_samples_3", EvidenceNeed.DECISION, 1, 3, False, False, 3, 150.0
        ),
        EvidenceOption(
            "verifier_semantic", EvidenceNeed.VERIFY, 1, 1, True, False, 4, 300.0
        ),
    )


# {
#   "責務": {"EvidencePlanTest": "EvidencePlanの需要・予算・判断の受入条件を試験する"},
#   "フィールド": {"試験メソッド": "各受入条件を1件ずつ確かめる"}
# }
class EvidencePlanTest(unittest.TestCase):
    # {
    #   "責務": {"test_easy_case_is_one_pass_early_exit": "安定した入力は1 frame・1推論で早期終了する"},
    #   "処理": ["安定した入力で計画する", "1 frame・1 sample・追加なし・早期終了を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_easy_case_is_one_pass_early_exit(self) -> None:
        result = plan_evidence(_clear(), budget=_budget(), options=_options())

        self.assertEqual(result.plan.observation_frames, 1)
        self.assertEqual(result.plan.decision_samples, 1)
        self.assertFalse(result.plan.semantic_verifier)
        self.assertEqual(result.plan.method_ids, ())
        self.assertTrue(result.plan.early_exit)
        self.assertEqual(result.plan.compute_units, 1)
        self.assertIsNone(result.decision)
        self.assertFalse(result.stop)
        self.assertEqual(result.reasons, ())

    # {
    #   "責務": {"test_vision_and_decision_choose_different_methods": "曖昧な観測と不一致な判断は、異なる追加Methodを選ぶ"},
    #   "処理": ["観測の不確実性だけの計画と判断の不一致だけの計画を作る", "選んだMethodの集合が異なり、それぞれ対応する追加だけを持つことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_vision_and_decision_choose_different_methods(self) -> None:
        vision = plan_evidence(
            _clear(recognition_confidence=0.2), budget=_budget(), options=_options()
        )
        decision = plan_evidence(
            _clear(decision_disagreement=True), budget=_budget(), options=_options()
        )

        self.assertNotEqual(vision.plan.method_ids, decision.plan.method_ids)
        self.assertIn("low_recognition_confidence", vision.reasons)
        self.assertIn("decision_disagreement", decision.reasons)
        self.assertGreater(vision.plan.observation_frames, 1)
        self.assertEqual(vision.plan.decision_samples, 1)
        self.assertGreater(decision.plan.decision_samples, 1)
        self.assertEqual(decision.plan.observation_frames, 1)

    # {
    #   "責務": {"test_high_risk_raises_required_agreement": "高リスクの行動は合意要求を最大にする"},
    #   "処理": ["既定の合意率を確かめる", "高リスクの計画で1.0になることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_high_risk_raises_required_agreement(self) -> None:
        normal = plan_evidence(_clear(), budget=_budget(), options=_options())
        risky = plan_evidence(
            _clear(high_risk=True), budget=_budget(), options=_options()
        )

        self.assertEqual(normal.plan.required_agreement, 0.6)
        self.assertEqual(risky.plan.required_agreement, 1.0)
        self.assertIn("high_risk_action", risky.reasons)
        self.assertGreater(risky.plan.decision_samples, 1)

    # {
    #   "責務": {"test_cheap_method_is_preferred": "同じ需要なら非MLの方法を先に選ぶ"},
    #   "処理": ["非MLとMLの候補が両方ある観測の需要で計画する", "非MLの候補が選ばれることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_cheap_method_is_preferred(self) -> None:
        result = plan_evidence(
            _clear(recognition_confidence=0.2), budget=_budget(), options=_options()
        )

        self.assertEqual(result.plan.method_ids, ("roi_refine_cheap",))

    # {
    #   "責務": {"test_budget_exhaustion_maps_to_abstain_observe_more_stop": "予算切れは、判断・観測・時間切れでそれぞれABSTAIN・OBSERVE_MORE・STOPになる"},
    #   "処理": ["追加件数0で判断の需要を満たせないとABSTAINになる", "観測だけ未達ならOBSERVE_MOREになる", "時間が足りないとSTOPになる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_budget_exhaustion_maps_to_abstain_observe_more_stop(self) -> None:
        abstain = plan_evidence(
            _clear(decision_disagreement=True),
            budget=_budget(max_escalations=0),
            options=_options(),
        )
        self.assertIs(abstain.decision, PlanningOutcome.ABSTAIN)
        self.assertEqual(abstain.unmet, (EvidenceNeed.DECISION,))
        self.assertTrue(abstain.budget_exhausted)
        self.assertFalse(abstain.stop)

        observe = plan_evidence(
            _clear(recognition_confidence=0.2),
            budget=_budget(max_escalations=0),
            options=_options(),
        )
        self.assertIs(observe.decision, PlanningOutcome.OBSERVE_MORE)
        self.assertEqual(observe.unmet, (EvidenceNeed.VISION,))
        self.assertEqual(observe.plan.method_ids, ())

        stop = plan_evidence(
            _clear(decision_disagreement=True),
            budget=_budget(deadline_ms=1.0),
            options=_options(),
        )
        self.assertIs(stop.decision, PlanningOutcome.ABSTAIN)
        self.assertTrue(stop.stop)
        self.assertTrue(stop.budget_exhausted)

    # {
    #   "責務": {"test_deadline_stop_counts_only_unmet_needs": "時間超過は、未達で終わった需要に対してだけ停止の根拠にする"},
    #   "処理": [
    #     "時間超過で棄却した候補が、代替で解決した需要の停止理由にならないことを確かめる",
    #     "計算量の上限で候補が入らない需要は、時間超過の根拠にしないことを確かめる",
    #     "時間以外の予算で満たせない候補は、時間超過の根拠にしないことを確かめる",
    #     "未達の需要が時間超過で候補を失った時だけstopになることを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_deadline_stop_counts_only_unmet_needs(self) -> None:
        vision_cheap_slow = EvidenceOption(
            "roi_slow_cheap", EvidenceNeed.VISION, 3, 1, False, True, 1, 20.0
        )
        vision_fast = EvidenceOption(
            "roi_fast", EvidenceNeed.VISION, 3, 1, False, False, 1, 5.0
        )
        # 1件目は時間超過で棄却され、2件目で需要は満たされる。DECISIONは候補が無く未達
        resolved_by_alternative = plan_evidence(
            _clear(recognition_confidence=0.2, decision_disagreement=True),
            budget=_budget(deadline_ms=10.0),
            options=(vision_cheap_slow, vision_fast),
        )
        self.assertIs(resolved_by_alternative.decision, PlanningOutcome.ABSTAIN)
        self.assertEqual(resolved_by_alternative.unmet, (EvidenceNeed.DECISION,))
        self.assertFalse(resolved_by_alternative.stop)

        # VISIONの候補は時間超過で棄却されるが、VISIONは計算量で採用済みの候補で満たされる
        # DECISIONの候補は計算量の上限で入らないため、時間超過の根拠にしない
        vision_slow = EvidenceOption(
            "roi_slow", EvidenceNeed.VISION, 3, 1, False, True, 1, 80.0
        )
        vision_mid = EvidenceOption(
            "roi_mid", EvidenceNeed.VISION, 3, 1, False, True, 2, 50.0
        )
        decision_small = EvidenceOption(
            "decision_small", EvidenceNeed.DECISION, 1, 3, False, False, 1, 5.0
        )
        compute_blocked = plan_evidence(
            _clear(recognition_confidence=0.2, decision_disagreement=True),
            budget=_budget(max_compute_units=3, deadline_ms=60.0),
            options=(vision_slow, vision_mid, decision_small),
        )
        self.assertEqual(compute_blocked.plan.method_ids, ("roi_mid",))
        self.assertEqual(compute_blocked.unmet, (EvidenceNeed.DECISION,))
        self.assertIs(compute_blocked.decision, PlanningOutcome.ABSTAIN)
        self.assertFalse(compute_blocked.stop)

        # フレーム数の上限を超える候補は、時間が足りなくても時間超過の根拠にしない
        frames_too_many = EvidenceOption(
            "frames_slow", EvidenceNeed.VISION, 3, 1, False, False, 1, 80.0
        )
        frames_blocked = plan_evidence(
            _clear(recognition_confidence=0.2),
            budget=_budget(max_frames=1, deadline_ms=60.0),
            options=(frames_too_many,),
        )
        self.assertEqual(frames_blocked.unmet, (EvidenceNeed.VISION,))
        self.assertIs(frames_blocked.decision, PlanningOutcome.OBSERVE_MORE)
        self.assertFalse(frames_blocked.stop)

        # 未達の需要が時間超過で候補を失った場合は、従来どおりstopになる
        timed_out = plan_evidence(
            _clear(decision_disagreement=True),
            budget=_budget(deadline_ms=1.0),
            options=_options(),
        )
        self.assertIs(timed_out.decision, PlanningOutcome.ABSTAIN)
        self.assertTrue(timed_out.stop)

    # {
    #   "責務": {"test_safety_block_adds_no_compute": "安全のBLOCKは、どの予算でも追加Evidenceを選ばない"},
    #   "処理": ["BLOCKと高リスクの計画を作る", "method_idsが空・計算量が1・判断がABSTAINであることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_safety_block_adds_no_compute(self) -> None:
        result = plan_evidence(
            _clear(
                safety=SafetyStatus.BLOCK, high_risk=True, recognition_confidence=0.1
            ),
            budget=_budget(),
            options=_options(),
        )

        self.assertEqual(result.plan.method_ids, ())
        self.assertEqual(result.plan.compute_units, 1)
        self.assertIs(result.decision, PlanningOutcome.ABSTAIN)
        self.assertEqual(result.reasons, ("safety_block",))

    # {
    #   "責務": {"test_negative_fixtures_success_noise_error_stale_generation": "成功・雑音・エラー・stale・Frame世代の不一致を、それぞれ正しい需要に分類する"},
    #   "処理": ["成功が1-passになることを確かめる", "雑音がVISIONの需要になることを確かめる", "エラーとstaleがVISIONの需要になることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_negative_fixtures_success_noise_error_stale_generation(self) -> None:
        success = plan_evidence(_clear(), budget=_budget(), options=_options())
        self.assertTrue(success.plan.early_exit)

        noisy = plan_evidence(
            _clear(observation_noise=0.8), budget=_budget(), options=_options()
        )
        self.assertIn("noisy_observation", noisy.reasons)
        self.assertIn("roi_refine_cheap", noisy.plan.method_ids)

        error = plan_evidence(
            _clear(recognition_error=True), budget=_budget(), options=_options()
        )
        self.assertIn("recognition_error", error.reasons)
        self.assertFalse(error.plan.early_exit)

        stale = plan_evidence(
            _clear(frame_generation_mismatch=True), budget=_budget(), options=_options()
        )
        self.assertIn("stale_frame", stale.reasons)
        self.assertGreater(stale.plan.observation_frames, 1)

    # {
    #   "責務": {"test_verifier_path_for_suspicious_safety": "疑わしい安全状態は意味verifierの需要になる"},
    #   "処理": ["SUSPICIOUSの計画を作る", "verifierが有効で、VERIFYの候補が選ばれることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_verifier_path_for_suspicious_safety(self) -> None:
        result = plan_evidence(
            _clear(safety=SafetyStatus.SUSPICIOUS), budget=_budget(), options=_options()
        )

        self.assertTrue(result.plan.semantic_verifier)
        self.assertEqual(result.plan.method_ids, ("verifier_semantic",))

    # {
    #   "責務": {"test_rejects_invalid_inputs": "不正な入力と候補は黙って直さずValueErrorにする"},
    #   "処理": ["bool・NaN・範囲外・不正な識別子・需要と数量の不一致・重複IDを与える", "すべてValueErrorになることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            _clear(recognition_confidence=True)
        with self.assertRaises(ValueError):
            _clear(recognition_confidence=float("nan"))
        with self.assertRaises(ValueError):
            _clear(candidate_margin=1.5)
        with self.assertRaises(ValueError):
            _clear(decision_disagreement=1)
        with self.assertRaises(ValueError):
            EvidenceScope(
                task=TaskCategory.TEXT,
                scene_id="bad id/with path",
                roi_id=None,
                coverage=0.5,
            )
        with self.assertRaises(ValueError):
            EvidenceOption("x", EvidenceNeed.VISION, 1, 1, False, True, 1, 1.0)
        with self.assertRaises(ValueError):
            EvidenceOption("x", EvidenceNeed.DECISION, 1, 1, False, True, 1, 1.0)
        with self.assertRaises(ValueError):
            EvidenceOption("x", EvidenceNeed.VERIFY, 1, 1, False, True, 1, 1.0)
        with self.assertRaises(ValueError):
            EvidenceOption("x", EvidenceNeed.VISION, 4, 1, False, True, 1, 1.0)
        with self.assertRaises(ValueError):
            EvidenceOption("x", EvidenceNeed.VISION, 3, 1, False, True, 0, 1.0)
        with self.assertRaises(ValueError):
            EvidenceBudget(
                max_frames=2,
                max_samples=1,
                max_compute_units=1,
                max_escalations=0,
                deadline_ms=1.0,
            )
        with self.assertRaises(ValueError):
            EvidenceBudget(
                max_frames=1,
                max_samples=1,
                max_compute_units=1,
                max_escalations=4,
                deadline_ms=1.0,
            )
        duplicated = (_options()[0], _options()[0])
        with self.assertRaises(ValueError):
            plan_evidence(_clear(), budget=_budget(), options=duplicated)
        with self.assertRaises(ValueError):
            plan_evidence(_clear(), budget=_budget(), options=list(_options()))  # type: ignore[arg-type]

    # {
    #   "責務": {"test_result_to_dict_is_json_serializable": "結果はJournalへ書けるJSON互換の辞書になる"},
    #   "処理": ["追加ありの結果を辞書にする", "JSONへ変換して往復できることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_result_to_dict_is_json_serializable(self) -> None:
        result = plan_evidence(
            _clear(recognition_confidence=0.2, high_risk=True),
            budget=_budget(),
            options=_options(),
        )

        loaded = json.loads(json.dumps(result.to_dict()))
        self.assertEqual(loaded["plan"]["method_ids"], list(result.plan.method_ids))
        self.assertEqual(loaded["reasons"], list(result.reasons))
        self.assertIsNone(loaded["decision"])

    # {
    #   "責務": {"test_bounded_output_for_many_options": "候補が多くても、選ぶ件数は上限を超えない"},
    #   "処理": ["256件の候補を作って計画する", "選んだ件数がエスカレーションの上限以下であることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_bounded_output_for_many_options(self) -> None:
        options = tuple(
            EvidenceOption(
                f"frame_{index}",
                EvidenceNeed.VISION,
                3,
                1,
                False,
                index % 2 == 0,
                1,
                1.0,
            )
            for index in range(256)
        )
        result = plan_evidence(
            _clear(recognition_confidence=0.1),
            budget=_budget(max_escalations=2),
            options=options,
        )

        self.assertLessEqual(len(result.plan.method_ids), 2)
        self.assertEqual(len(result.plan.method_ids), len(set(result.plan.method_ids)))

    # {
    #   "責務": {"test_plan_latency_is_recorded_not_asserted": "計画の所要時間は、試験の合否にせず件数だけを記録する"},
    #   "処理": ["同じ入力で複数回計画し、所要時間の中央値と95パーセンタイルを計算する", "結果が有限な数であることだけを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_plan_latency_is_recorded_not_asserted(self) -> None:
        samples: list[float] = []
        for _ in range(200):
            started = perf_counter()
            plan_evidence(
                _clear(recognition_confidence=0.2), budget=_budget(), options=_options()
            )
            samples.append((perf_counter() - started) * 1000.0)
        ordered = sorted(samples)
        p50 = ordered[len(ordered) // 2]
        p95 = ordered[int(len(ordered) * 0.95) - 1]

        self.assertGreaterEqual(p50, 0.0)
        self.assertGreaterEqual(p95, p50)


if __name__ == "__main__":
    unittest.main()
