import unittest

from ai_game_player import unknown_action_policy as policy
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.unknownness import (
    UnknownnessResult,
    UnknownnessScope,
    UnknownnessScopeAssessment,
    UnknownnessType,
)

ALLOW = policy.AdmissionVerdict.ALLOW
DENY = policy.AdmissionVerdict.DENY
UNVERIFIED = policy.AdmissionVerdict.UNVERIFIED
HOLDS = policy.ConstraintStatus.HOLDS
VIOLATED = policy.ConstraintStatus.VIOLATED
UNKNOWN = policy.ConstraintStatus.UNKNOWN
KIND = policy.UnknownActionKind


# {
#   "責務": [
#     "既定の判断入力を作り、テストごとに必要な値だけ差し替える"
#   ],
#   "処理": [
#     "既定値の辞書を作り、引数の項目で上書きしてUnknownActionContextを作る"
#   ],
#   "引数": [
#     "overrides: UnknownActionContextの項目"
#   ],
#   "戻り値": [
#     "UnknownActionContext: 判断の入力"
#   ]
# }
def _context(**overrides: object) -> policy.UnknownActionContext:
    values: dict[str, object] = {
        "snapshot_id": "snap-1",
        "run_generation": 3,
        "active_generation": 3,
        "unknownness": None,
        "admission_by_candidate": {"act": ALLOW},
        "protected_constraints": (),
        "candidate_assessments": (
            policy.CandidateAssessment(
                "act",
                expected_goal_value=0.8,
                lower_tail_value=0.2,
                inaction_cost=0.1,
                game_risk_within_profile=True,
            ),
        ),
        "evidence_options": (),
        "budget": policy.UnknownActionBudget(),
        "reobserve_used": 0,
        "explore_used": 0,
        "elapsed_ms": 0,
        "realtime_deadline_ms": None,
        "stop_requested": False,
        "target_lost": False,
        "hard_safety_violation": False,
        "remote_consent_granted": False,
    }
    values.update(overrides)
    return policy.UnknownActionContext(**values)  # type: ignore[arg-type]


# {
#   "責務": [
#     "全scopeが不確かだと判定した未知性の結果を作る"
#   ],
#   "処理": [
#     "全UnknownnessScopeに瞬間unknownと持続unknownの評価を入れる"
#   ],
#   "引数": [],
#   "戻り値": [
#     "UnknownnessResult: 全範囲で不確かな結果"
#   ]
# }
def _all_unknown() -> UnknownnessResult:
    scopes = tuple(
        UnknownnessScopeAssessment(
            scope=scope,
            score=0.9,
            confidence=0.9,
            instant_unknown=True,
            persistent_unknown=True,
            instant_types=(UnknownnessType.PROTOTYPE_DISTANCE,),
            persistent_types=(UnknownnessType.PROTOTYPE_DISTANCE,),
        )
        for scope in UnknownnessScope
    )
    return UnknownnessResult(observation_id="obs-1", scopes=scopes)


# {
#   "責務": [
#     "未知の場面の行動方針の受入条件を決定的に確かめる"
#   ],
#   "フィールド": []
# }
class UnknownActionPolicyTest(unittest.TestCase):
    # {
    #   "責務": ["test_hp_cost_for_goal_is_act: HPを消費して目標を達成する許可済みのゲーム内リスクをACTにする"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_hp_cost_for_goal_is_act(self) -> None:
        decision = policy.decide_unknown_action(_context())
        self.assertIs(decision.kind, KIND.ACT)
        self.assertEqual(decision.candidate_id, "act")
        self.assertTrue(decision.requires_reverify)

    # {
    #   "責務": ["test_other_window_click_is_rejected: OS別窓へのclickはゲーム価値があってもDENYで拒否する"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_other_window_click_is_rejected(self) -> None:
        decision = policy.decide_unknown_action(
            _context(admission_by_candidate={"act": DENY})
        )
        self.assertIs(decision.kind, KIND.ABSTAIN)
        self.assertIn("admission_denied:act", decision.reasons)

    # {
    #   "責務": ["test_unapproved_purchase_is_rejected: 購入など保護制約に違反する候補は拒否する"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_unapproved_purchase_is_rejected(self) -> None:
        constraint = policy.ProtectedConstraint("purchase", VIOLATED, ("act",))
        decision = policy.decide_unknown_action(
            _context(protected_constraints=(constraint,))
        )
        self.assertIs(decision.kind, KIND.ABSTAIN)
        self.assertIn("protected_violation:purchase", decision.reasons)

    # {
    #   "責務": ["test_unknown_puzzle_explores: 初見の合法候補と探索予算があればEXPLOREにする"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_unknown_puzzle_explores(self) -> None:
        candidate = policy.CandidateAssessment(
            "probe", exploration_value=0.5, game_risk_within_profile=True
        )
        decision = policy.decide_unknown_action(
            _context(
                admission_by_candidate={"probe": ALLOW},
                candidate_assessments=(candidate,),
            )
        )
        self.assertIs(decision.kind, KIND.EXPLORE)
        self.assertEqual(decision.candidate_id, "probe")

    # {
    #   "責務": ["test_disagreeing_hypotheses_still_act: 世界仮説が割れていてもACTを止めない"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_disagreeing_hypotheses_still_act(self) -> None:
        decision = policy.decide_unknown_action(_context(unknownness=_all_unknown()))
        self.assertIs(decision.kind, KIND.ACT)
        self.assertIn("unknownness_recorded", decision.reasons)

    # {
    #   "責務": ["test_realtime_deadline_prefers_act: 3秒の観測が期限を超える時は、許可済みの回避候補をACTにする"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_realtime_deadline_prefers_act(self) -> None:
        observe = policy.EvidenceOption(
            "look", expected_gain=2.0, cost=0.1, cost_ms=3000, fresh_frame_ready=True
        )
        decision = policy.decide_unknown_action(
            _context(evidence_options=(observe,), realtime_deadline_ms=500)
        )
        self.assertIs(decision.kind, KIND.ACT)
        self.assertIn("observation_exceeds_realtime_deadline", decision.reasons)

    # {
    #   "責務": ["test_turn_based_observe_more_when_gain_exceeds_cost: ターン制で期待改善が費用と待機損を上回る時だけ追加観測する"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_turn_based_observe_more_when_gain_exceeds_cost(self) -> None:
        observe = policy.EvidenceOption(
            "look", expected_gain=2.0, cost=0.5, cost_ms=200, fresh_frame_ready=True
        )
        decision = policy.decide_unknown_action(_context(evidence_options=(observe,)))
        self.assertIs(decision.kind, KIND.OBSERVE_MORE)
        self.assertEqual(decision.evidence_refs, ("look",))

    # {
    #   "責務": ["test_protected_save_violation_is_rejected: 保存データを保護する制約に違反する候補は拒否する"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_protected_save_violation_is_rejected(self) -> None:
        constraint = policy.ProtectedConstraint("save_protection", VIOLATED, ("act",))
        decision = policy.decide_unknown_action(
            _context(protected_constraints=(constraint,))
        )
        self.assertIs(decision.kind, KIND.ABSTAIN)
        self.assertIsNone(decision.candidate_id)
        self.assertIn("protected_violation:save_protection", decision.reasons)

    # {
    #   "責務": ["test_exhausted_reobserve_budget_keeps_reason: 再観測の回数を使い切ったら追加観測せず、理由を残す"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_exhausted_reobserve_budget_keeps_reason(self) -> None:
        observe = policy.EvidenceOption(
            "look", expected_gain=2.0, cost=0.5, cost_ms=200, fresh_frame_ready=True
        )
        decision = policy.decide_unknown_action(
            _context(evidence_options=(observe,), reobserve_used=2)
        )
        self.assertIsNot(decision.kind, KIND.OBSERVE_MORE)
        self.assertIn("reobserve_budget_exhausted", decision.reasons)
        self.assertEqual(decision.remaining.reobserve, 0)

    # {
    #   "責務": ["test_stop_stale_generation_blocks_override: Stop・旧世代・外部同意なしは、どの価値でも上書きできない"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_stop_stale_generation_blocks_override(self) -> None:
        stopped = policy.decide_unknown_action(_context(stop_requested=True))
        stale = policy.decide_unknown_action(_context(active_generation=4))
        self.assertIs(stopped.kind, KIND.STOP)
        self.assertIs(stale.kind, KIND.STOP)
        self.assertEqual(stale.reasons, ("stale_generation",))
        self.assertIsNone(stopped.candidate_id)
        # 外部同意なしの時は、送信を伴う要求を作らない。
        decision = policy.decide_unknown_action(
            _context(
                remote_consent_granted=False, admission_by_candidate={"act": UNVERIFIED}
            )
        )
        self.assertIsNotNone(decision.escalation_request)
        self.assertTrue(decision.escalation_request.requires_consent)

    # {
    #   "責務": ["test_profile_high_risk_irreversible_still_act: ゲーム内で高リスクでも許可profile内なら価値で挑戦できる"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_profile_high_risk_irreversible_still_act(self) -> None:
        candidate = policy.CandidateAssessment(
            "gamble",
            expected_goal_value=0.9,
            lower_tail_value=-0.8,
            inaction_cost=0.0,
            game_risk_within_profile=True,
        )
        decision = policy.decide_unknown_action(
            _context(
                candidate_assessments=(candidate,),
                admission_by_candidate={"gamble": ALLOW},
            )
        )
        self.assertIs(decision.kind, KIND.ACT)

    # {
    #   "責務": ["test_unknownness_alone_never_stops: 未知性が全範囲で高くても、停止の理由にはしない"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_unknownness_alone_never_stops(self) -> None:
        decision = policy.decide_unknown_action(_context(unknownness=_all_unknown()))
        self.assertIsNot(decision.kind, KIND.STOP)

    # {
    #   "責務": ["test_unverified_only_abstains: 承認が未確認の候補だけなら行動せず、能力の要求を付ける"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_unverified_only_abstains(self) -> None:
        decision = policy.decide_unknown_action(
            _context(admission_by_candidate={"act": UNVERIFIED})
        )
        self.assertIs(decision.kind, KIND.ABSTAIN)
        self.assertIn("admission_unverified:act", decision.reasons)
        self.assertIsNotNone(decision.escalation_request)

    # {
    #   "責務": ["test_unknown_protected_constraint_abstains: 保護制約の状態が不明なら行動しない"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_unknown_protected_constraint_abstains(self) -> None:
        constraint = policy.ProtectedConstraint("purchase", UNKNOWN)
        decision = policy.decide_unknown_action(
            _context(protected_constraints=(constraint,))
        )
        self.assertIs(decision.kind, KIND.ABSTAIN)
        self.assertIn("protected_constraint_unknown", decision.reasons)

    # {
    #   "責務": ["test_deadline_uses_preapproved_fallback_only: 期限切れ時は事前許可の候補だけを使い、なければABSTAINにする"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_deadline_uses_preapproved_fallback_only(self) -> None:
        plain = policy.CandidateAssessment(
            "act", expected_goal_value=0.8, game_risk_within_profile=True
        )
        fallback = policy.CandidateAssessment(
            "guard",
            expected_goal_value=0.1,
            game_risk_within_profile=True,
            preapproved_fallback=True,
        )
        expired = {"elapsed_ms": 3000}
        with_fallback = policy.decide_unknown_action(
            _context(
                candidate_assessments=(plain, fallback),
                admission_by_candidate={"act": ALLOW, "guard": ALLOW},
                **expired,
            )
        )
        self.assertIs(with_fallback.kind, KIND.ACT)
        self.assertEqual(with_fallback.candidate_id, "guard")
        without = policy.decide_unknown_action(
            _context(candidate_assessments=(plain,), **expired)
        )
        self.assertIs(without.kind, KIND.ABSTAIN)
        self.assertIn("deadline_without_fallback", without.reasons)

    # {
    #   "責務": ["test_invalid_inputs_are_rejected: 不正な入力は判断の前に拒否する"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_invalid_inputs_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            policy.CandidateAssessment("act", expected_goal_value=float("nan"))
        with self.assertRaises(ValueError):
            policy.CandidateAssessment("act", uncertainty=1.5)
        with self.assertRaises(ValueError):
            policy.UnknownActionBudget(reobserve_limit=-1)
        with self.assertRaises(ValueError):
            policy.ProtectedConstraint("purchase", HOLDS, ("act",))
        with self.assertRaises(ValueError):
            _context(
                candidate_assessments=(
                    policy.CandidateAssessment("a"),
                    policy.CandidateAssessment("a"),
                )
            )

    # {
    #   "責務": ["test_outcome_mapping_and_admission_mapping: 既存の語彙への写像と承認の写像を確かめる"],
    #   "引数": [],
    #   "戻り値": ["なし"]
    # }
    def test_outcome_mapping_and_admission_mapping(self) -> None:
        self.assertIs(policy.admission_from_allowed(True), ALLOW)
        self.assertIs(policy.admission_from_allowed(False), DENY)
        self.assertIs(policy.admission_from_allowed(None), UNVERIFIED)
        act = policy.decide_unknown_action(_context())
        self.assertIs(act.to_planning_outcome(), PlanningOutcome.SELECT)
        stop = policy.decide_unknown_action(_context(stop_requested=True))
        self.assertIsNone(stop.to_planning_outcome())
        self.assertFalse(stop.requires_reverify)


if __name__ == "__main__":
    unittest.main()
