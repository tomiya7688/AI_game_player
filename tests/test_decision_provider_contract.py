"""非LLMを含む型付きcandidate Decision Provider契約の試験（Issue #525）。

設計: doc/design/issue-525-decision-provider-contract.md
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ai_game_player.decision_provider_contract import (
    CandidateDecisionRequest,
    CandidateDecisionResult,
    DecisionCapability,
    DecisionContractError,
    InputModality,
    LatencyClass,
    LocalOrRemote,
    ProviderCapability,
    ProviderKind,
    to_action_decision,
    validate_result,
)
from ai_game_player.models import ActionDecision


def make_capability(
    kind: ProviderKind = ProviderKind.DETERMINISTIC,
    *,
    provider_id: str = "rule-1",
    probability: bool = False,
    calibrated: bool = False,
    capabilities: frozenset[DecisionCapability] = frozenset(
        {DecisionCapability.CANDIDATE_CHOICE}
    ),
) -> ProviderCapability:
    # {
    #   "責務": "試験用の能力宣言を作る",
    #   "処理": ["指定された種類と能力で宣言を作る", "残りは非LLMの既定値にする"],
    #   "引数": {"kind": "Providerの種類", "provider_id": "Provider識別子", "probability": "確率分布の可否", "calibrated": "校正済み確信度の可否", "capabilities": "判断の種類"},
    #   "戻り値": {"ProviderCapability": "試験用の宣言"}
    # }
    return ProviderCapability(
        provider_kind=kind,
        provider_id=provider_id,
        input_modalities=frozenset({InputModality.STRUCTURED_STATE}),
        decision_capabilities=capabilities,
        latency_class=LatencyClass.REALTIME,
        supports_probability_distribution=probability,
        supports_calibrated_confidence=calibrated,
        supports_batch=False,
        supports_parallel_questions=False,
        local_or_remote=LocalOrRemote.LOCAL,
    )


def make_request(**overrides: object) -> CandidateDecisionRequest:
    # {
    #   "責務": "試験用の判断要求を作る",
    #   "処理": ["候補3件・期限100msの既定要求を作る", "指定された項目だけ置き換える"],
    #   "引数": {"overrides": "置き換える要求の項目"},
    #   "戻り値": {"CandidateDecisionRequest": "試験用の要求"}
    # }
    values: dict[str, object] = {
        "request_id": "req-1",
        "snapshot_id": "snap-1",
        "turn_id": "turn-1",
        "decision_capability": DecisionCapability.CANDIDATE_CHOICE,
        "allowed_action_ids": ("a", "b", "c"),
        "deadline_ms": 100,
    }
    values.update(overrides)
    return CandidateDecisionRequest(**values)  # type: ignore[arg-type]


def make_result(**overrides: object) -> CandidateDecisionResult:
    # {
    #   "責務": "試験用の応答を作る",
    #   "処理": ["要求と一致する既定の応答を作る", "指定された項目だけ置き換える"],
    #   "引数": {"overrides": "置き換える応答の項目"},
    #   "戻り値": {"CandidateDecisionResult": "試験用の応答"}
    # }
    values: dict[str, object] = {
        "request_id": "req-1",
        "snapshot_id": "snap-1",
        "turn_id": "turn-1",
        "provider_id": "rule-1",
        "selected_action_id": "a",
        "confidence_calibrated": False,
        "latency_ms": 5.0,
    }
    values.update(overrides)
    return CandidateDecisionResult(**values)  # type: ignore[arg-type]


def assert_code(code: str, call) -> None:
    # {
    #   "責務": "関数が指定の拒否コードで失敗することを確かめる",
    #   "処理": ["関数を実行する", "DecisionContractErrorのcodeを比べる"],
    #   "引数": {"code": "期待する拒否コード", "call": "実行する関数"},
    #   "戻り値": []
    # }
    with pytest.raises(DecisionContractError) as info:
        call()
    assert info.value.code == code


def test_deterministic_result_without_reason_is_accepted() -> None:
    capability = make_capability()
    result = make_result()
    assert result.reason is None
    validate_result(capability, make_request(), result)


def test_classifier_result_without_reason_is_accepted() -> None:
    capability = make_capability(ProviderKind.CLASSIFIER, provider_id="clf-1")
    result = make_result(provider_id="clf-1", selected_action_id="b")
    validate_result(capability, make_request(), result)


def test_freeform_reason_is_optional_and_bounded() -> None:
    capability = make_capability()
    with_reason = make_result(reason="最も安全な候補")
    validate_result(capability, make_request(), with_reason)
    assert_code("limit_exceeded", lambda: make_result(reason="あ" * 201))


def test_probability_distribution_is_accepted_when_supported() -> None:
    capability = make_capability(
        ProviderKind.DECISION_MODEL, provider_id="dm-1", probability=True
    )
    result = make_result(
        provider_id="dm-1",
        selected_action_id="a",
        probability_by_action={"a": 0.7, "b": 0.2, "c": 0.1},
    )
    validate_result(capability, make_request(), result)


def test_probability_rejected_when_capability_lacks_it() -> None:
    capability = make_capability()
    result = make_result(probability_by_action={"a": 0.6, "b": 0.4})
    assert_code(
        "capability_mismatch",
        lambda: validate_result(capability, make_request(), result),
    )


def test_probability_key_outside_allowed_is_rejected() -> None:
    capability = make_capability(probability=True)
    result = make_result(probability_by_action={"a": 0.5, "zzz": 0.5})
    assert_code(
        "probability_key_not_allowed",
        lambda: validate_result(capability, make_request(), result),
    )


def test_nan_negative_and_over_one_probability_are_rejected() -> None:
    capability = make_capability(probability=True)
    for value in (float("nan"), -0.1, 1.5):
        result = make_result(probability_by_action={"a": value, "b": 0.5})
        assert_code(
            "probability_out_of_range",
            lambda r=result: validate_result(capability, make_request(), r),
        )


def test_probability_sum_mismatch_is_rejected() -> None:
    capability = make_capability(probability=True)
    result = make_result(probability_by_action={"a": 0.5, "b": 0.4})
    assert_code(
        "probability_sum_mismatch",
        lambda: validate_result(capability, make_request(), result),
    )


def test_boolean_probability_value_is_invalid() -> None:
    assert_code("invalid_value", lambda: make_result(probability_by_action={"a": True}))


def test_calibrated_confidence_requires_capability() -> None:
    result = make_result(confidence=0.9, confidence_calibrated=True)
    assert_code(
        "capability_mismatch",
        lambda: validate_result(make_capability(), make_request(), result),
    )
    validate_result(make_capability(calibrated=True), make_request(), result)


def test_calibrated_flag_without_confidence_is_invalid() -> None:
    assert_code("invalid_value", lambda: make_result(confidence_calibrated=True))


def test_confidence_out_of_range_is_invalid() -> None:
    assert_code("invalid_value", lambda: make_result(confidence=1.2))


def test_candidate_outside_allowed_is_rejected() -> None:
    result = make_result(selected_action_id="zzz")
    assert_code(
        "action_not_allowed",
        lambda: validate_result(make_capability(), make_request(), result),
    )


def test_stale_snapshot_is_rejected() -> None:
    result = make_result(snapshot_id="snap-old")
    assert_code(
        "stale_or_mismatched_binding",
        lambda: validate_result(make_capability(), make_request(), result),
    )


def test_mismatched_turn_is_rejected() -> None:
    result = make_result(turn_id="turn-old")
    assert_code(
        "stale_or_mismatched_binding",
        lambda: validate_result(make_capability(), make_request(), result),
    )


def test_latency_over_deadline_is_rejected() -> None:
    result = make_result(latency_ms=101.0)
    assert_code(
        "deadline_exceeded",
        lambda: validate_result(make_capability(), make_request(), result),
    )


def test_unknown_field_such_as_coordinates_is_rejected() -> None:
    data = make_result().to_dict()
    data["x"] = 10
    data["y"] = 20
    assert_code("unknown_field", lambda: CandidateDecisionResult.from_dict(data))


def test_nan_latency_is_invalid() -> None:
    assert_code("invalid_value", lambda: make_result(latency_ms=float("nan")))


def test_allowed_ids_duplicates_and_limits_are_rejected() -> None:
    assert_code("invalid_value", lambda: make_request(allowed_action_ids=("a", "a")))
    assert_code(
        "limit_exceeded",
        lambda: make_request(allowed_action_ids=tuple(f"id{i}" for i in range(257))),
    )
    assert_code("invalid_value", lambda: make_request(allowed_action_ids=()))


def test_deadline_out_of_range_is_rejected() -> None:
    assert_code("invalid_value", lambda: make_request(deadline_ms=0))
    assert_code("invalid_value", lambda: make_request(deadline_ms=60001))
    assert_code("invalid_value", lambda: make_request(deadline_ms=True))


def test_provider_id_mismatch_is_rejected() -> None:
    result = make_result(provider_id="other")
    assert_code(
        "capability_mismatch",
        lambda: validate_result(make_capability(), make_request(), result),
    )


def test_undeclared_decision_capability_is_rejected() -> None:
    request = make_request(decision_capability=DecisionCapability.SCORE)
    result = make_result()
    assert_code(
        "capability_mismatch",
        lambda: validate_result(make_capability(), request, result),
    )


def test_to_action_decision_keeps_selected_action_for_verifier() -> None:
    capability = make_capability()
    result = make_result(selected_action_id="b", reason="")
    decision = to_action_decision(capability, make_request(), result)
    assert isinstance(decision, ActionDecision)
    assert decision.action_id == "b"
    assert decision.reason == ""
    assert decision.provider == "rule-1"
    assert decision.snapshot_id == "snap-1"


def test_to_action_decision_rejects_invalid_result() -> None:
    result = make_result(selected_action_id="zzz")
    assert_code(
        "action_not_allowed",
        lambda: to_action_decision(make_capability(), make_request(), result),
    )


@pytest.mark.parametrize("kind", list(ProviderKind))
def test_provider_kind_round_trip_for_all_kinds(kind: ProviderKind) -> None:
    capability = make_capability(
        kind, provider_id=f"{kind.value}-1", probability=True, calibrated=True
    )
    assert ProviderCapability.from_dict(capability.to_dict()) == capability
    request = make_request()
    result = make_result(
        provider_id=f"{kind.value}-1",
        probability_by_action={"a": 0.5, "b": 0.5},
        confidence=0.8,
        confidence_calibrated=True,
        reason="理由",
    )
    restored = CandidateDecisionResult.from_dict(result.to_dict())
    assert restored == result
    validate_result(capability, request, restored)


def test_result_without_optional_fields_round_trips() -> None:
    result = make_result()
    data = result.to_dict()
    assert (
        "reason" not in data
        and "probability_by_action" not in data
        and "confidence" not in data
    )
    assert CandidateDecisionResult.from_dict(data) == result


def test_request_from_decision_context_uses_snapshot_and_allowed_ids() -> None:
    # 実際のDecisionContextは構築が重いため、必要な属性だけを持つ代替値で試験する。
    context = SimpleNamespace(snapshot_id="snap-9", allowed_action_ids=("x", "y"))
    request = CandidateDecisionRequest.from_decision_context(
        context,
        request_id="req-9",
        turn_id="turn-9",
        decision_capability=DecisionCapability.CANDIDATE_CHOICE,
        deadline_ms=50,
    )
    assert request.snapshot_id == "snap-9"
    assert request.allowed_action_ids == ("x", "y")
    assert request.goal == ""


def test_capability_requires_at_least_one_decision_capability() -> None:
    assert_code("invalid_value", lambda: make_capability(capabilities=frozenset()))
