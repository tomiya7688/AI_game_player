from pathlib import Path
import math
import tempfile
import types
import unittest
from unittest import mock

from ai_game_player.decision_context import CandidateDecisionContext
from ai_game_player.event_journal import EventJournal, EventJournalError
from ai_game_player.live_unknownness import (
    LiveUnknownnessAdapter,
    LiveUnknownnessAvailability,
    build_live_evidence,
)
from ai_game_player.models import ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.unknownness import UnknownnessScope, UnknownnessType
from test_execution_outcome_attribution import SequenceProvider, Source, observation


# {
#   "責務": "frame: 実観測と同じcapture_metadataを持つ観測を作る",
#   "処理": ["Frame IDと観測元世代を入れた観測を返す"],
#   "引数": {"frame_id": "Frame ID", "generation": "観測元世代"},
#   "戻り値": {"ScreenObservation": "判断に使える観測"}
# }
def frame(frame_id, generation=1, screen_id="game", source_id="src"):
    # 既存の試験観測と同じsignature・stateを持たせ、Decision Reliabilityを通す
    base = observation("before")
    return ScreenObservation(
        screen_id,
        base.width,
        base.height,
        features={
            **base.features,
            "capture_metadata": {
                "frame_id": frame_id,
                "source_id": source_id,
                "source_generation": generation,
                "monotonic_ns": 1000,
            },
        },
    )


# {
#   "責務": "candidate: 認識確信度と評価器の不一致を指定した候補の判断文脈を作る",
#   "処理": ["CandidateDecisionContextを既定値で組み立てる"],
#   "引数": {"action_id": "候補ID", "label": "表示名", "confidence": "認識確信度", "conflict": "評価器の不一致"},
#   "戻り値": {"CandidateDecisionContext": "候補"}
# }
def candidate(action_id, label="OK", confidence=0.95, conflict=False, evaluations=()):
    return CandidateDecisionContext(
        action_id=action_id,
        kind="key",
        label=label,
        recognition_confidence=confidence,
        allowed=True,
        evaluations=evaluations,
        utility_score=0.0,
        utility_confidence=0.0,
        evaluator_conflict=conflict,
        knowledge=(),
        uncertainty=(),
    )


# {
#   "責務": "context: 候補列を持つ判断文脈を作る（Adapterが読む項目だけを持つ）",
#   "処理": ["候補の列を持つ名前空間を返す"],
#   "引数": {"candidates": "候補の列"},
#   "戻り値": {"SimpleNamespace": "candidatesを持つ判断文脈"}
# }
def context(*candidates):
    return types.SimpleNamespace(candidates=tuple(candidates))


# {
#   "責務": "LiveUnknownnessAdapterTests: Adapterの判定・再送・区切り・例外の扱いを確認する",
#   "フィールド": []
# }
class LiveUnknownnessAdapterTests(unittest.TestCase):
    # {
    #   "責務": "adapter: 時計を指定したAdapterを作る",
    #   "処理": ["時刻を変えられる関数を使う"],
    #   "引数": {"clock": "時刻の関数", "monitor": "任意のMonitor"},
    #   "戻り値": {"LiveUnknownnessAdapter": "試験用Adapter"}
    # }
    def adapter(self, clock=None, monitor=None):
        now = [0.0]
        self._now = now
        if clock is None:
            # 時刻は試験から書き換えられるよう、共有の値を読む
            def clock():
                return now[0]

        return LiveUnknownnessAdapter(monitor=monitor, clock=clock)

    # {
    #   "責務": "run: 1 Frameを判定してスナップショットを返す",
    #   "処理": ["Adapter.observeへ引数を渡す"],
    #   "引数": {"adapter": "対象", "frame_id": "Frame ID", "confidence": "認識確信度", "epoch": "実行世代", "screen": "画面ID", "generation": "観測元世代"},
    #   "戻り値": {"LiveUnknownnessSnapshot": "判定結果"}
    # }
    def run_frame(
        self,
        adapter,
        frame_id,
        confidence=0.95,
        epoch=1,
        screen="game",
        generation=1,
        conflict=False,
    ):
        return adapter.observe(
            observation=frame(frame_id, generation, screen),
            evaluation=context(
                candidate("a", confidence=confidence, conflict=conflict)
            ),
            knowledge=None,
            epoch=epoch,
            scene_ref=screen,
        )

    def test_high_confidence_frames_are_assessed_without_unknown(self):
        adapter = self.adapter()
        for index in range(3):
            snapshot = self.run_frame(adapter, f"f{index}", confidence=0.99)
            self.assertEqual(
                snapshot.availability, LiveUnknownnessAvailability.ASSESSED
            )
            self.assertFalse(snapshot.result.instant_unknown)
            self.assertFalse(snapshot.result.persistent_unknown)

    def test_one_misread_frame_is_not_persistent(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.99)
        bad = self.run_frame(adapter, "f1", confidence=0.05)
        self.assertTrue(bad.result.instant_unknown)
        self.assertFalse(bad.result.persistent_unknown)
        after = self.run_frame(adapter, "f2", confidence=0.99)
        self.assertFalse(after.result.persistent_unknown)

    def test_two_consecutive_unknown_frames_persist_until_two_clear_frames(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05)
        second = self.run_frame(adapter, "f1", confidence=0.05)
        self.assertTrue(second.result.persistent_unknown)
        self.assertEqual(
            second.result.persistent_scopes, (UnknownnessScope.PERCEPTUAL,)
        )
        # 解除には低いscoreが2回必要。1回目では持続が残る
        self.assertTrue(
            self.run_frame(adapter, "f2", confidence=0.99).result.persistent_unknown
        )
        self.assertFalse(
            self.run_frame(adapter, "f3", confidence=0.99).result.persistent_unknown
        )

    def test_same_frame_resend_reuses_result_without_second_evaluation(self):
        adapter = self.adapter()
        with mock.patch.object(
            adapter.monitor, "evaluate", wraps=adapter.monitor.evaluate
        ) as evaluate:
            first = self.run_frame(adapter, "f0", confidence=0.05)
            again = self.run_frame(adapter, "f0", confidence=0.05)
        self.assertEqual(evaluate.call_count, 1)
        self.assertEqual(again.availability, LiveUnknownnessAvailability.REUSED)
        self.assertEqual(again.result, first.result)

    def test_scene_change_resets_hysteresis(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05)
        self.assertTrue(
            self.run_frame(adapter, "f1", confidence=0.05).result.persistent_unknown
        )
        moved = self.run_frame(adapter, "f2", confidence=0.05, screen="menu")
        self.assertFalse(moved.result.persistent_unknown)

    def test_epoch_change_resets_hysteresis(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05, epoch=1)
        restarted = self.run_frame(adapter, "f1", confidence=0.05, epoch=2)
        self.assertFalse(restarted.result.persistent_unknown)

    def test_source_generation_change_resets_hysteresis(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05, generation=1)
        switched = self.run_frame(adapter, "f1", confidence=0.05, generation=2)
        self.assertFalse(switched.result.persistent_unknown)

    def test_long_gap_resets_hysteresis(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05)
        self._now[0] = 500.0
        later = self.run_frame(adapter, "f1", confidence=0.05)
        self.assertFalse(later.result.persistent_unknown)

    def test_source_id_change_resets_hysteresis(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05)
        replaced = adapter.observe(
            observation=frame("f1", source_id="other"),
            evaluation=context(candidate("a", confidence=0.05)),
            knowledge=None,
            epoch=1,
            scene_ref="game",
        )
        self.assertFalse(replaced.result.persistent_unknown)

    def test_unassessed_observations_do_not_extend_the_sample_gap(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05)
        for index, now in enumerate((100.0, 200.0)):
            self._now[0] = now
            adapter.observe(
                observation=frame(f"n{index}"),
                evaluation=None,
                knowledge=None,
                epoch=1,
                scene_ref="game",
            )
        later = self.run_frame(adapter, "f1", confidence=0.05)
        self.assertFalse(later.result.persistent_unknown)

    def test_resolved_disagreement_clears_persistent_action_unknown(self):
        adapter = self.adapter()

        def observe(frame_id, conflict):
            return adapter.observe(
                observation=frame(frame_id),
                evaluation=context(
                    candidate("a", conflict=conflict, evaluations=("x", "y"))
                ),
                knowledge=None,
                epoch=1,
                scene_ref="game",
            ).result

        observe("f0", True)
        self.assertIn(UnknownnessScope.ACTION, observe("f1", True).persistent_scopes)
        observe("f2", False)
        self.assertNotIn(
            UnknownnessScope.ACTION, observe("f3", False).persistent_scopes
        )

    def test_journal_types_merge_persistent_and_instant(self):
        adapter = self.adapter()
        self.run_frame(adapter, "f0", confidence=0.05)
        self.run_frame(adapter, "f1", confidence=0.05)
        mixed = self.run_frame(adapter, "f2", confidence=0.99, conflict=True)
        self.assertEqual(
            sorted(mixed.journal_payload()["types"]),
            sorted(
                [
                    UnknownnessType.LOW_RECOGNITION_CONFIDENCE.value,
                    UnknownnessType.EVALUATOR_DISAGREEMENT.value,
                ]
            ),
        )

    def test_truncation_keeps_each_scope_and_records_lost_scope(self):
        many = context(
            *(candidate(f"a{i}", label=f"L{i}", conflict=i == 9) for i in range(10))
        )
        evidence, reason = build_live_evidence(many, 4)
        self.assertIn(UnknownnessScope.ACTION, {item.scope for item in evidence})
        self.assertEqual(len(evidence), 4)
        self.assertEqual(reason, "evidence_truncated")
        _, reason = build_live_evidence(many, 1)
        self.assertEqual(reason, "evidence_truncated:unassessed=action")
        with self.assertRaises(ValueError):
            build_live_evidence(many, -1)

    def test_missing_capture_metadata_is_not_assessed_and_monitor_is_not_called(self):
        adapter = self.adapter()
        with mock.patch.object(adapter.monitor, "evaluate") as evaluate:
            snapshot = adapter.observe(
                observation=observation("x"),
                evaluation=context(candidate("a", confidence=0.05)),
                knowledge=None,
                epoch=1,
                scene_ref="game",
            )
        evaluate.assert_not_called()
        self.assertEqual(
            snapshot.availability, LiveUnknownnessAvailability.NOT_ASSESSED
        )
        self.assertIsNone(snapshot.result)
        self.assertEqual(snapshot.reason, "capture_metadata_unavailable")

    def test_missing_decision_context_is_not_treated_as_safe(self):
        adapter = self.adapter()
        snapshot = adapter.observe(
            observation=frame("f0"),
            evaluation=None,
            knowledge=None,
            epoch=1,
            scene_ref="game",
        )
        self.assertEqual(
            snapshot.availability, LiveUnknownnessAvailability.NOT_ASSESSED
        )
        self.assertIsNone(snapshot.result)

    def test_non_finite_confidence_is_ignored_and_not_counted_as_clear(self):
        adapter = self.adapter()
        snapshot = self.run_frame(adapter, "f0", confidence=math.nan)
        self.assertEqual(
            snapshot.availability, LiveUnknownnessAvailability.NOT_ASSESSED
        )
        self.assertIsNone(snapshot.result)

    def test_correlated_ocr_duplicates_count_as_one_vote(self):
        adapter = self.adapter()
        duplicated = context(
            *(candidate(f"a{i}", label="START", confidence=0.05) for i in range(5))
        )
        snapshot = adapter.observe(
            observation=frame("f0"),
            evaluation=duplicated,
            knowledge=None,
            epoch=1,
            scene_ref="game",
        )
        self.assertEqual(len(snapshot.evidence_refs), 1)
        self.assertAlmostEqual(snapshot.result.scopes[0].score, 0.95)

    def test_evaluator_disagreement_is_action_scope_evidence(self):
        adapter = self.adapter()
        snapshot = self.run_frame(adapter, "f0", confidence=0.99, conflict=True)
        self.assertIn(UnknownnessScope.ACTION, snapshot.result.instant_scopes)

    def test_evidence_is_bounded_per_frame(self):
        adapter = LiveUnknownnessAdapter(clock=lambda: 0.0, max_evidence=4)
        many = context(
            *(candidate(f"a{i}", label=f"L{i}", confidence=0.9) for i in range(10))
        )
        snapshot = adapter.observe(
            observation=frame("f0"),
            evaluation=many,
            knowledge=None,
            epoch=1,
            scene_ref="game",
        )
        self.assertEqual(len(snapshot.evidence_refs), 4)
        self.assertEqual(snapshot.reason, "evidence_truncated")

    def test_journal_payload_keeps_scope_risk_source_and_generation_only(self):
        adapter = self.adapter()
        snapshot = self.run_frame(adapter, "f0", confidence=0.05, generation=7)
        payload = snapshot.journal_payload()
        self.assertEqual(payload["schema"], "unknownness.result/v1")
        self.assertEqual(payload["source_generation"], 7)
        self.assertEqual(payload["sources"], ["live_recognition"])
        self.assertNotIn("explanation", str(payload))
        self.assertNotIn("evidence", payload)

    def test_invalid_epoch_and_clock_are_rejected(self):
        with self.assertRaises(ValueError):
            self.run_frame(self.adapter(), "f0", epoch=-1)
        with self.assertRaises(ValueError):
            self.run_frame(LiveUnknownnessAdapter(clock=lambda: math.inf), "f0")
        with self.assertRaises(ValueError):
            LiveUnknownnessAdapter(max_sample_gap_seconds=0)
        with self.assertRaises(ValueError):
            LiveUnknownnessAdapter(max_sample_gap_seconds=math.inf)
        with self.assertRaises(ValueError):
            LiveUnknownnessAdapter(max_evidence=0)


# {
#   "責務": "LiveUnknownnessPipelineTests: 実DecisionPipelineに接続したとき、入力と既存の経路が変わらないことを確認する",
#   "フィールド": []
# }
class LiveUnknownnessPipelineTests(unittest.TestCase):
    # {
    #   "責務": "live: 代役のbackendとJournalを持つ実Pipelineを作る",
    #   "処理": ["一時Journalを作り、操作の入力を数える代役backendを差し込む"],
    #   "引数": {"source": "観測元", "arguments": "DecisionPipelineへ追加する引数"},
    #   "戻り値": {"tuple": "pipeline・backend・Journal追記のspy"}
    # }
    def live(self, source, **arguments):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        journal = EventJournal(Path(directory.name) / "session.sqlite3")
        spy = mock.patch.object(journal, "append", wraps=journal.append)
        appended = spy.start()
        self.addCleanup(spy.stop)
        pipeline = DecisionPipeline(
            source,
            Path(directory.name),
            SequenceProvider(["a"] * 20),
            event_journal=journal,
            **arguments,
        )
        self.addCleanup(pipeline.close)
        backend = _CountingBackend()
        pipeline.executor.dry_run = False
        pipeline.executor.live_executor = backend
        return pipeline, backend, appended

    def test_observation_without_capture_metadata_leaves_input_unchanged(self):
        source = Source()
        pipeline, backend, appended = self.live(source)
        pipeline.run_and_execute()
        self.assertEqual(backend.sent, ["a"])
        self.assertEqual(
            pipeline.last_live_unknownness.availability,
            LiveUnknownnessAvailability.NOT_ASSESSED,
        )
        payloads = [
            call.kwargs["payload"]
            for call in appended.call_args_list
            if call.args[0] == "unknownness.result"
        ]
        self.assertEqual(payloads[0]["reason"], "capture_metadata_unavailable")

    def test_real_frame_is_observed_once_and_input_still_sent(self):
        source = Source()
        source.observation = frame("f0")
        pipeline, backend, appended = self.live(source)
        pipeline.run_and_execute()
        self.assertEqual(backend.sent, ["a"])
        self.assertEqual(
            pipeline.last_live_unknownness.availability,
            LiveUnknownnessAvailability.ASSESSED,
        )
        self.assertFalse(pipeline.last_live_unknownness.result.instant_unknown)

    def test_observer_failure_does_not_stop_the_input(self):
        source = Source()
        source.observation = frame("f0")
        pipeline, backend, appended = self.live(source)
        with mock.patch.object(
            pipeline.live_unknownness, "observe", side_effect=RuntimeError("boom")
        ):
            pipeline.run_and_execute()
        self.assertEqual(backend.sent, ["a"])
        failures = [
            call.kwargs["payload"]
            for call in appended.call_args_list
            if call.args[0] == "unknownness.failure"
        ]
        self.assertEqual(failures, [{"error_type": "RuntimeError"}])

    def test_real_journal_write_failure_does_not_block_required_records(self):
        source = Source()
        source.observation = frame("f0")
        pipeline, backend, appended = self.live(source)
        journal = pipeline.event_journal
        # 未知観測の2種類だけSQLiteの実エラーにする
        journal._connection.execute(
            "CREATE TRIGGER deny_unknownness BEFORE INSERT ON events "
            "WHEN NEW.envelope_json LIKE '%unknownness.%' "
            "BEGIN SELECT RAISE(ABORT, 'denied'); END"
        )
        pipeline.run_and_execute()
        self.assertEqual(backend.sent, ["a"])
        attempted = [call.args[0] for call in appended.call_args_list]
        self.assertIn("unknownness.result", attempted)
        self.assertIn("unknownness.failure", attempted)
        journal.append("required.after", payload={})

    def test_required_append_failure_still_latches_the_journal(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with EventJournal(Path(directory.name) / "session.sqlite3") as journal:
            journal._connection.execute(
                "CREATE TRIGGER deny_all BEFORE INSERT ON events "
                "BEGIN SELECT RAISE(ABORT, 'denied'); END"
            )
            with self.assertRaises(EventJournalError):
                journal.append("required.event", payload={})
            journal._connection.execute("DROP TRIGGER deny_all")
            with self.assertRaisesRegex(EventJournalError, "unhealthy"):
                journal.append("required.event", payload={})

    def test_disabled_observer_records_nothing(self):
        source = Source()
        source.observation = frame("f0")
        pipeline, backend, appended = self.live(source, live_unknownness_enabled=False)
        pipeline.run_and_execute()
        self.assertEqual(backend.sent, ["a"])
        self.assertIsNone(pipeline.live_unknownness)
        self.assertIsNone(pipeline.last_live_unknownness)


# {
#   "責務": "_CountingBackend: 実入力の代わりに送信回数を数える",
#   "フィールド": {"sent": "送った操作IDの一覧"}
# }
class _CountingBackend:
    # {
    #   "責務": "__init__: 送信記録を空にする",
    #   "処理": ["一覧を作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self):
        self.sent = []

    # {
    #   "責務": "execute: 送信を記録して実入力成功を返す",
    #   "処理": ["操作IDを追記する"],
    #   "引数": {"candidate": "実行候補"},
    #   "戻り値": {"ExecutionResult": "live成功"}
    # }
    def execute(self, candidate):
        from ai_game_player.action_executor import ExecutionResult

        self.sent.append(candidate.action_id)
        return ExecutionResult(candidate.action_id, True, "live", "sent")


if __name__ == "__main__":
    unittest.main()
