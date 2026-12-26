"""#526: 固定Fakeを使ったDecision Provider Adapterの処理時間(p50/p95)を測る。"""

import platform
import statistics
import time

from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.decision_provider_adapter import DecisionProviderAdapter
from ai_game_player.decision_provider_contract import (
    CandidateDecisionRequest,
    CandidateDecisionResult,
    DecisionCapability,
    InputModality,
    LatencyClass,
    LocalOrRemote,
    ProviderCapability,
    ProviderKind,
)
from ai_game_player.models import ActionCandidate, ScreenObservation

REPEAT = 1000
PROVIDER_ID = "benchmark-fake"


# {
#   "責務": "モデルを持たず、先頭の許可候補を固定で返す",
#   "処理": ["要求のIDを引き継いで先頭の候補を返す"],
#   "引数": {"request": "Coreが作った要求"},
#   "戻り値": {"CandidateDecisionResult": "固定の応答"}
# }
def fixed_provider(request: CandidateDecisionRequest) -> CandidateDecisionResult:
    return CandidateDecisionResult(
        request_id=request.request_id,
        snapshot_id=request.snapshot_id,
        turn_id=request.turn_id,
        provider_id=PROVIDER_ID,
        selected_action_id=request.allowed_action_ids[0],
        confidence_calibrated=False,
        latency_ms=0.0,
    )


# {
#   "責務": "候補数ごとにAdapterの1回の判断時間を測り、p50とp95を表示する",
#   "処理": ["固定の判断文脈を作る", "choose_contextを同じ回数繰り返して時間を測る", "条件と結果を表示する"],
#   "引数": [],
#   "戻り値": []
# }
def main() -> None:
    capability = ProviderCapability(
        provider_kind=ProviderKind.DECISION_MODEL,
        provider_id=PROVIDER_ID,
        input_modalities=frozenset({InputModality.STRUCTURED_STATE}),
        decision_capabilities=frozenset({DecisionCapability.CANDIDATE_CHOICE}),
        latency_class=LatencyClass.REALTIME,
        supports_probability_distribution=False,
        supports_calibrated_confidence=False,
        supports_batch=False,
        supports_parallel_questions=False,
        local_or_remote=LocalOrRemote.LOCAL,
    )
    adapter = DecisionProviderAdapter(fixed_provider, capability, deadline_ms=1000)
    observation = ScreenObservation("benchmark", 200, 200)
    print(f"{platform.platform()} Python {platform.python_version()} N={REPEAT}")
    for count in (3, 32, 256):
        candidates = [
            ActionCandidate(f"a{index}", "wait", "Wait", confidence=0.9)
            for index in range(count)
        ]
        context = DecisionContextBuilder().build(observation, candidates, candidates)
        samples = []
        for _ in range(REPEAT):
            started = time.perf_counter()
            adapter.choose_context(context)
            samples.append((time.perf_counter() - started) * 1000.0)
        cuts = statistics.quantiles(samples, n=100)
        print(f"candidates={count} p50={cuts[49]:.4f}ms p95={cuts[94]:.4f}ms")


if __name__ == "__main__":
    main()
