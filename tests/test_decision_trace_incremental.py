import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player import journal_adapters
from ai_game_player.decision_context import DecisionTraceStore
from ai_game_player.event_journal import EventJournal
from ai_game_player.journal_adapters import LegacyEventAdapter


# {
#   責務: [_entry: テスト用の計画済みtrace recordを作る]
#   処理: [snapshot・actionごとに一意な小さなrecordを返す]
#   引数: [index: 手番号]
#   戻り値: [dict: trace record]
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
#   責務: [DecisionTraceIncrementalTest: 判断1回あたりのtrace読取り量が手数に依存しないことを検証する]
#   処理: [記録の複製回数を数え、壁時計に依存せず決定論的に検査する]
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


if __name__ == "__main__":
    unittest.main()
