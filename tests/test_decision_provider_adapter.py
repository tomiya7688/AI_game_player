"""Decision Provider参照AdapterのEngine接続試験（Issue #526）。

固定値のFakeと手動の時計だけを使う。モデル・ネットワーク・待ち時間には依存しない。
設計: doc/design/issue-526-provider-wiring.md
"""

from __future__ import annotations

import json
import socket
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest import mock

from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.decision_provider_adapter import (
    DecisionProviderAdapter,
    journal_result_recorder,
)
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
)
from ai_game_player.decision_withheld import DecisionWithheld
from ai_game_player.engine import GamePlayerEngine
from ai_game_player.event_journal import EventJournal
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.run_control import ExecutionCancelled

FAKE_ID = "fake-decision-model"
OBSERVATION = ScreenObservation("screen", 100, 100, features={"signature": "fixed"})
CANDIDATES = [
    ActionCandidate("left", "wait", "Left", confidence=0.9),
    ActionCandidate("right", "wait", "Right", confidence=0.9),
    ActionCandidate("delete", "wait", "Delete", confidence=0.9, dangerous=True),
]


# {
#   "責務": "試験が進めた分だけ進む単調時計",
#   "フィールド": {"seconds": "現在の秒"}
# }
class ManualClock:
    def __init__(self) -> None:
        self.seconds = 0.0

    def __call__(self) -> float:
        return self.seconds


# {
#   "責務": "固定の候補と確率を返す、モデルを持たないFake Decision Model",
#   "フィールド": {
#     "selected": "返す候補ID",
#     "reason": "返す理由",
#     "clock": "応答時間を模すために進める時計",
#     "takes_seconds": "1回の呼出しで進める秒",
#     "error": "指定時に送出する例外",
#     "requests": "受け取った要求の一覧"
#   }
# }
class FixedDecisionModel:
    def __init__(
        self,
        selected: str = "right",
        *,
        reason: str | None = None,
        clock: ManualClock | None = None,
        takes_seconds: float = 0.0,
        error: BaseException | None = None,
    ) -> None:
        self.selected = selected
        self.reason = reason
        self.clock = clock
        self.takes_seconds = takes_seconds
        self.error = error
        self.requests: list[CandidateDecisionRequest] = []

    # {
    #   "責務": "要求に結び付く固定の応答を返す",
    #   "処理": ["要求を記録し、時計を進める", "例外指定があれば送出する", "固定の候補と確率を返す"],
    #   "引数": {"request": "Coreが作った要求"},
    #   "戻り値": {"CandidateDecisionResult": "固定の応答"}
    # }
    def __call__(self, request: CandidateDecisionRequest) -> CandidateDecisionResult:
        self.requests.append(request)
        if self.clock is not None:
            self.clock.seconds += self.takes_seconds
        if self.error is not None:
            raise self.error
        return CandidateDecisionResult(
            request_id=request.request_id,
            snapshot_id=request.snapshot_id,
            turn_id=request.turn_id,
            provider_id=FAKE_ID,
            selected_action_id=self.selected,
            confidence_calibrated=False,
            latency_ms=0.0,
            probability_by_action={self.selected: 1.0},
            reason=self.reason,
        )


# {
#   "責務": "判断文脈を作った後に書き換え、Verifierだけが検出できる不整合を作る",
#   "フィールド": {"rewrite": "文脈を受けて置き換えた文脈を返す関数"}
# }
class RewritingContextBuilder(DecisionContextBuilder):
    def __init__(self, rewrite) -> None:
        super().__init__()
        self.rewrite = rewrite

    # {
    #   "責務": "文脈を作って書き換える",
    #   "処理": [
    #     "親の作成結果へ書き換え関数を適用する"
    #   ],
    #   "引数": {
    #     "args": "親へ渡す位置引数",
    #     "kwargs": "親へ渡すキーワード引数"
    #   },
    #   "戻り値": {
    #     "DecisionContext": "書き換え後の文脈"
    #   }
    # }
    def build(self, *args, **kwargs):
        return self.rewrite(super().build(*args, **kwargs))


# {
#   "責務": "Fake用の能力宣言を作る",
#   "処理": ["非LLMのdecision_modelとして宣言する"],
#   "引数": {"capabilities": "扱える判断の種類"},
#   "戻り値": {"ProviderCapability": "試験用の宣言"}
# }
def make_capability(
    capabilities: frozenset[DecisionCapability] = frozenset(
        {DecisionCapability.CANDIDATE_CHOICE}
    ),
) -> ProviderCapability:
    return ProviderCapability(
        provider_kind=ProviderKind.DECISION_MODEL,
        provider_id=FAKE_ID,
        input_modalities=frozenset({InputModality.STRUCTURED_STATE}),
        decision_capabilities=capabilities,
        latency_class=LatencyClass.REALTIME,
        supports_probability_distribution=True,
        supports_calibrated_confidence=False,
        supports_batch=False,
        supports_parallel_questions=False,
        local_or_remote=LocalOrRemote.LOCAL,
    )


# {
#   "責務": "Adapterを接続したEngineの判断・拒否・保留を確かめる",
#   "フィールド": {
#     "directory": "試験ごとの保存先",
#     "clock": "手動の時計"
#   }
# }
class DecisionProviderAdapterEngineTests(unittest.TestCase):
    # {
    #   "責務": "試験ごとの保存先と時計を用意する",
    #   "処理": [
    #     "一時ディレクトリを作り、終了時に消す"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.clock = ManualClock()

    # {
    #   "責務": "固定の期限と手動の時計を持つAdapterを作る",
    #   "処理": [
    #     "未指定の期限と時計を補う"
    #   ],
    #   "引数": {
    #     "model": "Fakeの判断元",
    #     "options": "上書きする設定"
    #   },
    #   "戻り値": {
    #     "DecisionProviderAdapter": "試験対象"
    #   }
    # }
    def adapter(self, model, **options) -> DecisionProviderAdapter:
        options.setdefault("deadline_ms", 50)
        options.setdefault("clock", self.clock)
        return DecisionProviderAdapter(model, make_capability(), **options)

    # {
    #   "責務": "保存された判断traceを読む",
    #   "処理": [
    #     "ファイルが無ければ空にする"
    #   ],
    #   "引数": {
    #     "engine": "対象のEngine"
    #   },
    #   "戻り値": {
    #     "list": "traceの記録"
    #   }
    # }
    def trace_entries(self, engine: GamePlayerEngine) -> list:
        path = engine.trace.path
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def test_engine_uses_fake_model_through_verifier_without_network(self):
        model = FixedDecisionModel("right")
        adapter = self.adapter(model)
        engine = GamePlayerEngine(self.directory, provider=adapter)

        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")):
            decision = engine.step(OBSERVATION, CANDIDATES)

        self.assertEqual(("right", FAKE_ID), (decision.action_id, decision.provider))
        self.assertEqual(("left", "right"), model.requests[0].allowed_action_ids)
        self.assertIsNotNone(engine.last_reliability_result)
        self.assertEqual(engine.last_decision_context.snapshot_id, decision.snapshot_id)

    def test_empty_reason_is_accepted_and_latency_is_observed(self):
        model = FixedDecisionModel(clock=self.clock, takes_seconds=0.02)
        adapter = self.adapter(model)
        engine = GamePlayerEngine(self.directory, provider=adapter)

        decision = engine.step(OBSERVATION, CANDIDATES)

        self.assertEqual("", decision.reason)
        self.assertAlmostEqual(20.0, adapter.last_result.latency_ms)
        self.assertEqual({"right": 1.0}, adapter.last_result.probability_by_action)

    def test_probability_and_latency_reach_the_session_journal(self):
        path = self.directory / "journal.sqlite3"
        with EventJournal(path, session_id="session-1") as journal:
            adapter = self.adapter(
                FixedDecisionModel(), recorder=journal_result_recorder(journal)
            )
            GamePlayerEngine(self.directory, provider=adapter).step(
                OBSERVATION, CANDIDATES
            )

        with closing(sqlite3.connect(path)) as connection:
            events = [
                json.loads(row[0])
                for row in connection.execute("SELECT envelope_json FROM events")
            ]
        (event,) = [
            item for item in events if item["event_type"] == "decision.provider_result"
        ]
        self.assertEqual({"right": 1.0}, event["payload"]["probability_by_action"])
        self.assertEqual(0.0, event["payload"]["latency_ms"])

    def test_dangerous_candidate_is_rejected_at_the_adapter(self):
        adapter = self.adapter(FixedDecisionModel("delete"))
        engine = GamePlayerEngine(self.directory, provider=adapter)

        with self.assertRaises(DecisionContractError) as raised:
            engine.step(OBSERVATION, CANDIDATES)

        self.assertEqual("action_not_allowed", raised.exception.code)
        self.assertIsNone(adapter.last_result)
        self.assertEqual([], self.trace_entries(engine))

    def test_verifier_rejects_candidate_excluded_by_safety_hard_rule(self):
        # 要求側の許可一覧が壊れて危険候補を含んでも、Verifierが評価器の許可で止める。
        builder = RewritingContextBuilder(
            lambda context: replace(
                context,
                allowed_action_ids=(*context.allowed_action_ids, "delete"),
            )
        )
        engine = GamePlayerEngine(
            self.directory,
            provider=self.adapter(FixedDecisionModel("delete")),
            context_builder=builder,
        )

        with self.assertRaisesRegex(ValueError, "allowed_candidate_grounding"):
            engine.step(OBSERVATION, CANDIDATES)

        (entry,) = self.trace_entries(engine)
        self.assertEqual("REJECT", entry["reliability"]["status"])

    # {
    #   "責務": "判断が保留になり、非操作の記録だけが残ることを確かめる",
    #   "処理": [
    #     "stepを実行して保留の理由と記録を照合する"
    #   ],
    #   "引数": {
    #     "model": "Fakeの判断元",
    #     "reason_code": "期待する理由コード",
    #     "options": "Adapterの設定"
    #   },
    #   "戻り値": []
    # }
    def assert_withheld(self, model, reason_code: str, **options) -> None:
        engine = GamePlayerEngine(
            self.directory, provider=self.adapter(model, **options)
        )
        with self.assertRaises(DecisionWithheld) as raised:
            engine.step(OBSERVATION, CANDIDATES)
        disposition = raised.exception.disposition
        self.assertEqual((reason_code,), disposition.reason_codes)
        self.assertEqual(FAKE_ID, disposition.provider_id)
        self.assertIsNone(engine.provider.last_result)
        (entry,) = self.trace_entries(engine)
        self.assertIsNone(entry["decision"])

    def test_disabled_provider_is_never_called(self):
        model = FixedDecisionModel()

        self.assert_withheld(model, "decision_provider_disabled", enabled=False)

        self.assertEqual([], model.requests)

    def test_late_response_is_discarded(self):
        model = FixedDecisionModel(clock=self.clock, takes_seconds=0.051)

        self.assert_withheld(model, "decision_provider_deadline_exceeded")

    def test_provider_failure_is_withheld(self):
        model = FixedDecisionModel(error=RuntimeError("boom"))

        self.assert_withheld(model, "decision_provider_failed")

    def test_cancellation_is_not_converted_to_withheld(self):
        model = FixedDecisionModel(error=ExecutionCancelled("stopped"))
        engine = GamePlayerEngine(self.directory, provider=self.adapter(model))

        with self.assertRaises(ExecutionCancelled):
            engine.step(OBSERVATION, CANDIDATES)

    def test_no_allowed_candidate_does_not_call_the_provider(self):
        model = FixedDecisionModel()
        engine = GamePlayerEngine(self.directory, provider=self.adapter(model))

        with self.assertRaises(DecisionWithheld):
            engine.step(OBSERVATION, [CANDIDATES[2]])

        self.assertEqual([], model.requests)

    def test_invalid_configuration_is_rejected_before_any_decision(self):
        with self.assertRaises(DecisionContractError):
            DecisionProviderAdapter(
                FixedDecisionModel(),
                make_capability(frozenset({DecisionCapability.SCORE})),
                deadline_ms=50,
            )
        with self.assertRaises(DecisionContractError):
            self.adapter(FixedDecisionModel(), deadline_ms=0)


if __name__ == "__main__":
    unittest.main()
