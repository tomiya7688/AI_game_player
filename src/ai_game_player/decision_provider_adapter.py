"""型付きDecision Providerを既存GamePlayerEngineのprovider引数へ接続する参照Adapter。

設計: doc/design/issue-526-provider-wiring.md
EngineとVerifierは変更しない。Adapterはchoose_contextだけを持ち、許可候補だけの要求を作って
Providerを呼び、契約検査を通った応答だけをActionDecisionへ写す。実行可否の最終判断はVerifierが行う。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from ai_game_player.decision_provider_contract import (
    CandidateDecisionRequest,
    CandidateDecisionResult,
    DecisionCapability,
    DecisionContractError,
    ProviderCapability,
    to_action_decision,
)
from ai_game_player.decision_withheld import DecisionDisposition, DecisionWithheld
from ai_game_player.models import ActionDecision
from ai_game_player.planning_outcome import PlanningOutcome
from ai_game_player.run_control import ExecutionCancelled

if TYPE_CHECKING:
    from ai_game_player.decision_context import DecisionContext
    from ai_game_player.event_journal import EventJournal


# 型付きProviderの呼出し形。要求を受けて候補IDを含む結果を返す。
CandidateProvider = Callable[[CandidateDecisionRequest], CandidateDecisionResult]
# 検査を通った結果を外部（JournalやTrace）へ渡す記録器の形。
ResultRecorder = Callable[[CandidateDecisionResult], None]


# 記録はVerifierの判定前に行うため、後で拒否される応答も残る。traceとはsnapshot_idで照合する。


# {
#   "責務": "検査を通ったProviderの応答（確率と応答時間を含む）をSession Journalへ書く記録器を作る",
#   "処理": ["応答をJSONへ変換し、decision.provider_resultイベントとして追記する関数を返す"],
#   "引数": {"journal": "現SessionのEventJournal"},
#   "戻り値": {"ResultRecorder": "Adapterのrecorderへ渡せる関数"}
# }
def journal_result_recorder(journal: EventJournal) -> ResultRecorder:
    def record(result: CandidateDecisionResult) -> None:
        journal.append(
            "decision.provider_result",
            snapshot_id=result.snapshot_id,
            turn_id=result.turn_id,
            payload=result.to_dict(),
        )

    return record


# {
#   "責務": "型付きDecision Providerをcandidate限定・期限付き・無効化可能な形でEngineの判断元にする",
#   "フィールド": {
#     "provider": "要求から結果を返す呼出し",
#     "capability": "Providerが宣言した能力",
#     "deadline_ms": "1回の判断の期限（ミリ秒）",
#     "enabled": "偽ならProviderを呼ばずに保留する",
#     "clock": "秒を返す単調時計",
#     "recorder": "検査を通った結果を受け取る任意の記録器",
#     "last_result": "直近に契約検査を通った結果（Verifierの判定前）。Adapter内で保留・契約違反になった後はNone"
#   }
# }
class DecisionProviderAdapter:
    # {
    #   "責務": "判断元・宣言・期限・無効化・時計・記録器を設定する",
    #   "処理": ["候補選択を宣言していないProviderを拒否する", "期限の範囲を確かめる", "設定を保持する"],
    #   "引数": {
    #     "provider": "型付きの判断元",
    #     "capability": "判断元の能力宣言",
    #     "deadline_ms": "応答期限（ミリ秒）",
    #     "enabled": "無効化スイッチ",
    #     "clock": "秒を返す単調時計",
    #     "recorder": "検査済みの結果の記録先"
    #   },
    #   "戻り値": [],
    #   "エラー": {"ValueError": "候補選択の未宣言、または期限が範囲外"}
    # }
    def __init__(
        self,
        provider: CandidateProvider,
        capability: ProviderCapability,
        *,
        deadline_ms: int,
        enabled: bool = True,
        clock: Callable[[], float] = time.perf_counter,
        recorder: ResultRecorder | None = None,
    ) -> None:
        if DecisionCapability.CANDIDATE_CHOICE not in capability.decision_capabilities:
            raise DecisionContractError(
                "capability_mismatch", "Providerが候補選択を宣言していません"
            )
        # 期限の型と範囲は契約型の検査に任せ、構成の誤りを判断前に止める。
        CandidateDecisionRequest(
            request_id="check",
            snapshot_id="check",
            turn_id="check",
            decision_capability=DecisionCapability.CANDIDATE_CHOICE,
            allowed_action_ids=("check",),
            deadline_ms=deadline_ms,
        )
        self.provider = provider
        self.capability = capability
        self.deadline_ms = deadline_ms
        self.enabled = enabled
        self.clock = clock
        self.recorder = recorder
        self.last_result: CandidateDecisionResult | None = None

    # {
    #   "責務": "Engineの判断要求を型付きProviderへ渡し、検査済みの判断だけを返す",
    #   "処理": [
    #     "無効または許可候補なしなら、Providerを呼ばずに保留する",
    #     "snapshotから決定的な要求を作る",
    #     "Providerを同期で呼び、時計で応答時間を測る。期限を超えた応答は捨てる",
    #     "契約検査を通してActionDecisionへ写し、結果を記録する"
    #   ],
    #   "引数": {"context": "Engineが作った判断文脈", "personality": "未使用の応答方針"},
    #   "戻り値": {"ActionDecision": "Verifierへ渡す前の判断"},
    #   "エラー": {
    #     "DecisionWithheld": "無効・許可候補なし・期限超過・Providerの失敗",
    #     "DecisionContractError": "候補外・古い応答・能力や確率の不正",
    #     "ExecutionCancelled": "停止で実行世代が失効した場合（そのまま通す）"
    #   }
    # }
    def choose_context(
        self, context: DecisionContext, personality: str = ""
    ) -> ActionDecision:
        self.last_result = None
        if not self.enabled:
            raise self._withheld("decision_provider_disabled")
        if not context.allowed_action_ids:
            raise self._withheld("decision_provider_no_allowed_action")
        request = CandidateDecisionRequest.from_decision_context(
            context,
            request_id=f"req-{context.snapshot_id}",
            turn_id=context.snapshot_id,
            decision_capability=DecisionCapability.CANDIDATE_CHOICE,
            deadline_ms=self.deadline_ms,
        )
        started = self.clock()
        try:
            result = self.provider(request)
        except (DecisionWithheld, DecisionContractError, ExecutionCancelled):
            # 保留・契約違反・停止は意味が違うので、Provider失敗へ丸めない。
            raise
        except Exception as error:
            raise self._withheld("decision_provider_failed") from error
        elapsed_ms = max(0.0, (self.clock() - started) * 1000.0)
        if not isinstance(result, CandidateDecisionResult):
            raise DecisionContractError(
                "invalid_value", "ProviderはCandidateDecisionResultを返してください"
            )
        # Providerの自己申告が短くても、観測した時間が長ければそちらを使う。
        result = replace(result, latency_ms=max(result.latency_ms, elapsed_ms))
        if result.latency_ms > self.deadline_ms:
            raise self._withheld("decision_provider_deadline_exceeded")
        decision = to_action_decision(self.capability, request, result)
        if self.recorder is not None:
            self.recorder(result)
        self.last_result = result
        return decision

    # {
    #   "責務": "操作を提案しない保留結果を、固定の理由コードで作る",
    #   "処理": ["ABSTAINの非操作結果にProvider識別子と理由を入れる"],
    #   "引数": {"reason_code": "固定の理由コード"},
    #   "戻り値": {"DecisionWithheld": "呼び出し側が送出する例外"}
    # }
    def _withheld(self, reason_code: str) -> DecisionWithheld:
        return DecisionWithheld(
            DecisionDisposition(
                PlanningOutcome.ABSTAIN, (reason_code,), self.capability.provider_id
            )
        )
