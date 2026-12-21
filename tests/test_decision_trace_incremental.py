import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player import decision_context, journal_adapters
from ai_game_player.decision_context import DecisionTraceStore
from ai_game_player.event_journal import EventJournal
from ai_game_player.execution_receipt import ExecutionReceipt
from ai_game_player.journal_adapters import LegacyEventAdapter


# {
#   "責務": {
#     "_entry": "テスト用の計画済みtrace recordを作る"
#   },
#   "処理": [
#     "snapshot・actionごとに一意な小さなrecordを返す"
#   ],
#   "引数": {
#     "index": "手番号"
#   },
#   "戻り値": {
#     "result": "trace record"
#   }
# }
def _entry(index: int) -> dict:
    return {
        "snapshot_id": f"s{index}",
        "screen_id": "x",
        "action_id": f"a{index}",
        "decision": {"action_id": f"a{index}"},
        "execution_status": "planned",
    }


# {
#   "責務": {
#     "DecisionTraceIncrementalTest": "判断1回あたりのtrace読取り量が手数に依存しないことを検証する"
#   },
#   "フィールド": {},
#   "処理": [
#     "記録の複製回数を数え、壁時計に依存せず決定論的に検査する"
#   ]
# }
class DecisionTraceIncrementalTest(unittest.TestCase):
    # {
    #   責務: [test_per_step_conversion_count_is_constant: N手目の読取りで複製するrecordが新規分だけであることを検証する]
    #   処理: [毎手append・recent・recent_actionsを呼び、_legacy_compatible_recordの呼出回数が手ごとに一定か確認する]
    #   引数: [なし]
    #   戻り値: []
    # }
    def test_per_step_conversion_count_is_constant(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            with EventJournal(Path(directory) / "events.db") as journal:
                store = DecisionTraceStore(
                    path, LegacyEventAdapter(journal, path, "decision.trace")
                )
                original = journal_adapters._legacy_compatible_record
                per_step: list[int] = []
                for index in range(60):
                    with mock.patch.object(
                        journal_adapters, "_legacy_compatible_record", wraps=original
                    ) as spy:
                        store._append_entry(_entry(index))
                        store.recent(1)
                        store.recent_actions(5)
                        store.recent(1)
                    per_step.append(spy.call_count)
                # 同じ手の中で2回目以降の読取りは再複製しない。手数が増えても件数は同じ
                self.assertEqual(len(set(per_step[1:])), 1, per_step)

    # {
    #   責務: [test_projection_matches_full_replay: 増分投影が全件再投影と同じ結果であることを検証する]
    #   処理: [patch recordを含む履歴で、新しいstoreの全件読取りと既存storeの増分結果を比較する]
    #   引数: [なし]
    #   戻り値: []
    # }
    def test_projection_matches_full_replay(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            with EventJournal(Path(directory) / "events.db") as journal:
                adapter = LegacyEventAdapter(journal, path, "decision.trace")
                store = DecisionTraceStore(path, adapter)
                for index in range(5):
                    store._append_entry(_entry(index))
                    store.recent(1)
                store._append_entry(
                    {
                        "snapshot_id": "s2",
                        "action_id": "a2",
                        "trace_update": {"execution_status": "blocked"},
                    }
                )
                store._append_entry(_entry(5))
                incremental = store.recent(100)
                fresh = DecisionTraceStore(path, adapter).recent(100)
                self.assertEqual(incremental, fresh)
                self.assertEqual(incremental[2]["execution_status"], "blocked")
                self.assertEqual(len(incremental), 6)
                # 返した値を変更してもcacheへ影響しない
                incremental[0]["execution_status"] = "changed"
                self.assertEqual(store.recent(100)[0]["execution_status"], "planned")


# {
#   "責務": {
#     "DecisionTraceWindowTest": "直近K件だけ保持し、窓外は全件投影へ戻っても結果が変わらないことを検証する"
#   },
#   "フィールド": {
#     "WINDOW": "保持する窓の件数（テストで小さく差し替える値）",
#     "STEPS": "1回の検証で記録する手数"
#   },
#   "処理": [
#     "窓サイズを小さく差し替え、保持件数と窓外操作の結果を全件投影と比較する"
#   ]
# }
class DecisionTraceWindowTest(unittest.TestCase):
    WINDOW = 8
    STEPS = 30

    # {
    #   "責務": {
    #     "_open": "窓を小さくしたstoreを作り、STEPS件のtraceを毎手読みながら記録する"
    #   },
    #   "処理": [
    #     "窓定数を差し替えたcontext内で履歴を作り、storeとadapterを返す"
    #   ],
    #   "引数": {
    #     "directory": "一時directory",
    #     "journal": "開いたEventJournal"
    #   },
    #   "戻り値": {
    #     "result": "(store, adapter)のtuple"
    #   }
    # }
    def _open(self, directory: str, journal: EventJournal):
        path = Path(directory) / "trace.json"
        adapter = LegacyEventAdapter(journal, path, "decision.trace")
        store = DecisionTraceStore(path, adapter)
        for index in range(self.STEPS):
            store._append_entry(_entry(index))
            store.recent(1)
        return store, adapter

    # {
    #   責務: [test_window_never_exceeds_limit: 保持件数と索引が窓を超えないことを検証する]
    #   引数: [なし]
    #   戻り値: []
    # }
    def test_window_never_exceeds_limit(self) -> None:
        with mock.patch.object(decision_context, "TRACE_VIEW_WINDOW", self.WINDOW):
            with tempfile.TemporaryDirectory() as directory:
                with EventJournal(Path(directory) / "events.db") as journal:
                    store, _ = self._open(directory, journal)
                    self.assertEqual(len(store._projected_cache), self.WINDOW)
                    self.assertLessEqual(len(store._projected_index), self.WINDOW)
                    self.assertEqual(store._projected_consumed, self.STEPS)
                    kept = {id(entry) for entry in store._projected_cache}
                    self.assertTrue(
                        all(id(v) in kept for v in store._projected_index.values())
                    )

    # {
    #   責務: [test_old_trace_operations_still_succeed: 窓外の古いtraceへのreceipt・outcome・停止記録が成功することを検証する]
    #   引数: [なし]
    #   戻り値: []
    # }
    def test_old_trace_operations_still_succeed(self) -> None:
        with mock.patch.object(decision_context, "TRACE_VIEW_WINDOW", self.WINDOW):
            with tempfile.TemporaryDirectory() as directory:
                with EventJournal(Path(directory) / "events.db") as journal:
                    store, _ = self._open(directory, journal)
                    receipt = ExecutionReceipt("s0", "a0", 0, "x", "", "executed", True)
                    self.assertIs(store.record_execution_receipt(receipt), True)
                    self.assertIsNone(store.record_execution_receipt(receipt))
                    # 窓内に該当がなくても、全件投影へ戻って窓外の実操作を返す
                    found = store.recent_actions(1)
                    self.assertEqual([e["snapshot_id"] for e in found], ["s0"])
                    self.assertIs(
                        store.record_action_outcome("s0", "a0", {"status": "changed"}),
                        True,
                    )
                    self.assertIs(
                        store.mark_action_not_executed("s1", "a1", "why"), True
                    )
                    self.assertIs(
                        store.mark_action_not_executed("nope", "nope", "why"), False
                    )
                    full = {e["snapshot_id"]: e for e in store.recent(1000)}
                    self.assertEqual(
                        full["s0"]["action_outcome"], {"status": "changed"}
                    )
                    self.assertEqual(full["s0"]["execution_status"], "executed")
                    self.assertEqual(full["s1"]["execution_status"], "blocked")

    # {
    #   責務: [test_large_limit_and_old_patch_match_full_projection: limit超過と窓外patchが全件投影と一致することを検証する]
    #   引数: [なし]
    #   戻り値: []
    # }
    def test_large_limit_and_old_patch_match_full_projection(self) -> None:
        with mock.patch.object(decision_context, "TRACE_VIEW_WINDOW", self.WINDOW):
            with tempfile.TemporaryDirectory() as directory:
                with EventJournal(Path(directory) / "events.db") as journal:
                    store, adapter = self._open(directory, journal)
                    store._append_entry(
                        {
                            "snapshot_id": "s2",
                            "action_id": "a2",
                            "trace_update": {"execution_status": "blocked"},
                        }
                    )
                    store.recent(1)
                    self.assertEqual(store._projected_cache[0]["snapshot_id"], "s22")
                    reference = DecisionTraceStore(store.path, adapter)._read_full()
                    self.assertEqual(store.recent(100), reference)
                    self.assertEqual(
                        store.recent(self.WINDOW + 1), reference[-self.WINDOW - 1 :]
                    )
                    self.assertEqual(
                        store.recent(100)[2]["execution_status"], "blocked"
                    )
                    # 窓内の結果は窓外patchの影響を受けず、cacheは全件で汚れない
                    self.assertEqual(len(store._projected_cache), self.WINDOW)


if __name__ == "__main__":
    unittest.main()
