import unittest
from unittest import mock

from ai_game_player.belief_contract import BeliefContext
from ai_game_player.decision_withheld import DecisionWithheld
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.observation_freshness import ObservationFreshness
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.planning_selection_guard import PlanningSelectionGuard


# {
#   "責務": "有効な元計画を束縛したPlanningSelectionGuardを作る",
#   "処理": "Run世代1・失効時刻1000・候補a1・画面s1の固定値でguardを組み立てる",
#   "引数": [],
#   "戻り値": ["PlanningSelectionGuard: テスト用のguard"]
# }
def make_guard():
    context = BeliefContext(
        "cards",
        "table",
        "session1",
        "snapshot1",
        ("frame1",),
        1,
        1,
        1,
        "capture",
        1,
        "clock1",
    )
    return PlanningSelectionGuard(
        context=context,
        belief_version=1,
        run_generation=5,
        expires_at_ns=1000,
        semantic_digest="digest",
        candidate=ActionCandidate("a1", "click", "OK", x=1, y=2),
        capture=ObservationFreshness("capture", "capture:1:1", 1, 100),
        screen_id="s1",
        signature="sig",
    )


# {
#   "責務": "新取得の実画面を表すテスト用観測を作る",
#   "処理": "capture_metadataと署名を持つScreenObservationを返す",
#   "引数": ["frame_id: 新Frame ID", "monotonic_ns: 取得時刻", "signature: 画面署名"],
#   "戻り値": ["ScreenObservation: テスト用の観測"]
# }
def make_observation(frame_id="capture:1:2", monotonic_ns=200, signature="sig"):
    metadata = {
        "frame_id": frame_id,
        "source_id": "capture",
        "source_generation": 1,
        "monotonic_ns": monotonic_ns,
    }
    return ScreenObservation(
        "s1",
        10,
        10,
        features={"capture_metadata": metadata, "signature": signature},
    )


# {
#   "責務": "semantic_stateの結果を固定したadapterの代役を作る",
#   "処理": "Mockのsemantic_stateが指定の状態を返すようにする",
#   "引数": ["state: semantic_stateが返す(digest, turn)"],
#   "戻り値": ["unittest.mock.Mock: adapterの代役"]
# }
def make_adapter(state=("digest", 1)):
    adapter = mock.Mock()
    adapter.semantic_state.return_value = state
    return adapter


class TestPlanningSelectionGuard(unittest.TestCase):
    # {
    #   "責務": "callableがDecisionWithheldを出し、結果の型と理由を検査する",
    #   "処理": "例外を捕捉し、outcome・reason・provider・snapshotを照合する",
    #   "引数": ["callable_: 検査対象の呼出し", "outcome: 期待するPlanningOutcome", "reason: 期待する唯一の理由code"],
    #   "戻り値": []
    # }
    def assertWithheld(self, callable_, outcome, reason):
        with self.assertRaises(DecisionWithheld) as raised:
            callable_()
        disposition = raised.exception.disposition
        self.assertIs(disposition.outcome, outcome)
        self.assertEqual(disposition.reason_codes, (reason,))
        self.assertEqual(disposition.provider_id, "belief_planner")
        self.assertEqual(disposition.context_snapshot_id, "snapshot1")

    def test_authority_is_kept_before_expiry_in_same_generation(self):
        guard = make_guard()
        guard.check_authority(5, 999)

    def test_authority_expires_at_exact_expiry_time(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.check_authority(5, 1000),
            PlanningOutcome.ABSTAIN,
            "planning_selection_expired_or_stale",
        )

    def test_authority_rejects_stale_generation(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.check_authority(4, 0),
            PlanningOutcome.ABSTAIN,
            "planning_selection_expired_or_stale",
        )

    def test_validate_fresh_returns_new_capture_reference(self):
        guard = make_guard()
        fresh = guard.validate_fresh(
            make_observation(),
            [guard.candidate],
            make_adapter(),
            5,
            999,
        )
        self.assertEqual(fresh, ObservationFreshness("capture", "capture:1:2", 1, 200))

    def test_validate_fresh_checks_authority_before_observation(self):
        guard = make_guard()
        adapter = make_adapter()
        self.assertWithheld(
            lambda: guard.validate_fresh(
                ScreenObservation("s1", 10, 10),
                [guard.candidate],
                adapter,
                4,
                0,
            ),
            PlanningOutcome.ABSTAIN,
            "planning_selection_expired_or_stale",
        )
        adapter.semantic_state.assert_not_called()

    def test_validate_fresh_rejects_missing_capture_metadata(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.validate_fresh(
                ScreenObservation("s1", 10, 10),
                [guard.candidate],
                make_adapter(),
                5,
                0,
            ),
            PlanningOutcome.ABSTAIN,
            "planning_fresh_reference_unavailable",
        )

    def test_validate_fresh_rejects_same_frame_or_older_capture(self):
        guard = make_guard()
        same_frame = make_observation(frame_id="capture:1:1", monotonic_ns=200)
        older = make_observation(frame_id="capture:1:2", monotonic_ns=100)
        for observation in (same_frame, older):
            with self.subTest(frame=observation.features["capture_metadata"]):
                self.assertWithheld(
                    lambda observation=observation: guard.validate_fresh(
                        observation,
                        [guard.candidate],
                        make_adapter(),
                        5,
                        0,
                    ),
                    PlanningOutcome.ABSTAIN,
                    "planning_fresh_reference_not_new",
                )

    def test_validate_fresh_requests_reobservation_when_semantic_state_changes(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.validate_fresh(
                make_observation(),
                [guard.candidate],
                make_adapter(state=("other-digest", 1)),
                5,
                0,
            ),
            PlanningOutcome.OBSERVE_MORE,
            "planning_semantic_state_changed",
        )

    def test_validate_fresh_passes_context_action_epoch_to_adapter(self):
        guard = make_guard()
        adapter = make_adapter()
        guard.validate_fresh(make_observation(), [guard.candidate], adapter, 5, 0)
        observation = adapter.semantic_state.call_args.args[0]
        self.assertEqual(observation.screen_id, "s1")
        self.assertEqual(adapter.semantic_state.call_args.args[1], 1)

    def test_validate_fresh_requests_reobservation_when_candidate_is_missing(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.validate_fresh(make_observation(), [], make_adapter(), 5, 0),
            PlanningOutcome.OBSERVE_MORE,
            "planning_candidate_changed",
        )

    def test_validate_fresh_requests_reobservation_when_candidate_is_duplicated(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.validate_fresh(
                make_observation(),
                [guard.candidate, guard.candidate],
                make_adapter(),
                5,
                0,
            ),
            PlanningOutcome.OBSERVE_MORE,
            "planning_candidate_changed",
        )

    def test_validate_fresh_requests_reobservation_when_candidate_body_differs(self):
        guard = make_guard()
        moved = ActionCandidate("a1", "click", "OK", x=9, y=2)
        self.assertWithheld(
            lambda: guard.validate_fresh(
                make_observation(), [moved], make_adapter(), 5, 0
            ),
            PlanningOutcome.OBSERVE_MORE,
            "planning_candidate_changed",
        )

    def test_validate_fresh_requests_reobservation_when_screen_id_changes(self):
        guard = make_guard()
        observation = ScreenObservation(
            "other-screen",
            10,
            10,
            features={
                "signature": "sig",
                "capture_metadata": {
                    "frame_id": "capture:1:2",
                    "source_id": "capture",
                    "source_generation": 1,
                    "monotonic_ns": 200,
                },
            },
        )
        self.assertWithheld(
            lambda: guard.validate_fresh(
                observation, [guard.candidate], make_adapter(), 5, 0
            ),
            PlanningOutcome.OBSERVE_MORE,
            "planning_screen_signature_changed",
        )

    def test_validate_fresh_requests_reobservation_when_signature_changes(self):
        guard = make_guard()
        self.assertWithheld(
            lambda: guard.validate_fresh(
                make_observation(signature="other"),
                [guard.candidate],
                make_adapter(),
                5,
                0,
            ),
            PlanningOutcome.OBSERVE_MORE,
            "planning_screen_signature_changed",
        )
