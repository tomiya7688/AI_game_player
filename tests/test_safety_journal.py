import tempfile
import unittest
from pathlib import Path

from ai_game_player.action_executor import ActionExecutor
from ai_game_player.event_journal import EventJournal, EventJournalClosedError
from ai_game_player.models import ActionCandidate
from ai_game_player.safety_guard import (
    SAFETY_JOURNAL_EVENT_TYPE,
    EmergencyStop,
    SafetyGuard,
    SafetyEvent,
    SafetyGuardConfig,
    SafetyLog,
    safety_correlation_scope,
)


# {
#   "責務": "RecordingSink: 追記された判定のevent typeと項目を記録する偽のJournal",
#   "フィールド": "calls: 追記呼出しの一覧"
# }
class RecordingSink:
    # {
    #   "責務": "__init__: 空の記録領域を作る",
    #   "処理": "calls を空リストにする",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    # {
    #   "責務": "append: 追記呼出しを記録する",
    #   "処理": "event_typeと項目を calls へ追加する",
    #   "引数": "event_type: 追記するevent種別, kwargs: envelope項目",
    #   "戻り値": "None: 記録のみ"
    # }
    def append(self, event_type: str, **kwargs: object) -> None:
        self.calls.append((event_type, kwargs))


# {
#   "責務": "FailingSink: 追記のたびに例外を投げ、Journal障害を再現する偽のJournal",
#   "フィールド": "error: 投げる例外"
# }
class FailingSink:
    # {
    #   "責務": "__init__: 投げる例外を保持する",
    #   "処理": "errorを保存する",
    #   "引数": "error: append時に投げる例外",
    #   "戻り値": ""
    # }
    def __init__(self, error: Exception) -> None:
        self.error = error

    # {
    #   "責務": "append: Journal障害として例外を投げる",
    #   "処理": "保持した例外をそのまま送出する",
    #   "引数": "event_type: 追記種別, kwargs: 追記項目",
    #   "戻り値": "",
    #   "エラー": "Exception: 保持した例外"
    # }
    def append(self, event_type: str, **kwargs: object) -> None:
        raise self.error


# {
#   "責務": "SafetyJournalTest: 拒否・許可の判定をSession Journalへ相関付けて記録する挙動を検証する",
#   "フィールド": "なし"
# }
class SafetyJournalTest(unittest.TestCase):
    # {
    #   "責務": "_guard: 対象窓を要求しない決定論的なSafetyGuardを作る",
    #   "処理": "require_targetを外した設定でSafetyGuardを作り、logだけ差し替える",
    #   "引数": "log: 判定の保存先",
    #   "戻り値": "SafetyGuard: 検証用のguard"
    # }
    def _guard(self, log: SafetyLog) -> SafetyGuard:
        config = SafetyGuardConfig(require_target=False, require_foreground=False)
        return SafetyGuard(
            config, emergency_stop=EmergencyStop(), log=log, native_validator=None
        )

    # {
    #   "責務": "test_journal_failure_keeps_allow_and_block: Journal追記が失敗しても許可と拒否の結果が変わらないことを確かめる",
    #   "処理": "同じ候補を失敗Journal付きと無しのguardで判定し、結果を比べて失敗件数を確かめる",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def test_journal_failure_keeps_allow_and_block(self) -> None:
        for error in (OSError("disk full"), EventJournalClosedError("closed")):
            plain = self._guard(SafetyLog())
            failing_log = SafetyLog(journal=FailingSink(error))
            guarded = self._guard(failing_log)
            allowed = ActionCandidate("go", "click", "GO", 10, 10)
            denied = ActionCandidate("bad", "invalid", "BAD")
            for candidate in (allowed, denied):
                expected = plain.check(candidate)
                actual = guarded.check(candidate)
                self.assertEqual(actual.allowed, expected.allowed)
                self.assertEqual(actual.code, expected.code)
            self.assertTrue(guarded.check(allowed).allowed)
            self.assertFalse(guarded.check(denied).allowed)
            self.assertEqual(failing_log.journal_failures, 4)
            self.assertEqual(failing_log.last_journal_error, type(error).__name__)

    # {
    #   "責務": "test_one_event_per_check_with_correlation: 1回の判定につき1件だけ相関付きで追記されることを確かめる",
    #   "処理": "束縛した相関情報の中で2回判定し、追記件数と項目を確かめる",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def test_one_event_per_check_with_correlation(self) -> None:
        sink = RecordingSink()
        guard = self._guard(SafetyLog(journal=sink))
        with safety_correlation_scope(
            {"assessment_id": "assess-1", "snapshot_id": "snap-1"}
        ):
            guard.check(ActionCandidate("go", "click", "GO", 10, 10))
            guard.check(ActionCandidate("bad", "invalid", "BAD"))
        self.assertEqual(len(sink.calls), 2)
        event_type, first = sink.calls[0]
        self.assertEqual(event_type, SAFETY_JOURNAL_EVENT_TYPE)
        self.assertEqual(first["status"], "allowed")
        self.assertEqual(first["snapshot_id"], "snap-1")
        self.assertEqual(first["correlation_id"], "assess-1")
        self.assertEqual(sink.calls[1][1]["status"], "blocked")
        self.assertEqual(sink.calls[1][1]["payload"]["code"], "invalid_action")

    # {
    #   "責務": "test_payload_excludes_coordinates_and_truncates_reason: 座標を記録せず理由文を上限で切ることを確かめる",
    #   "処理": "長い理由を持つ判定を記録し、payloadのキーと理由の長さを確かめる",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def test_payload_excludes_coordinates_and_truncates_reason(self) -> None:
        sink = RecordingSink()
        guard = self._guard(SafetyLog(journal=sink))
        guard.check(ActionCandidate("go", "click", "GO", 123, 456))
        payload = sink.calls[0][1]["payload"]
        assert isinstance(payload, dict)
        self.assertEqual(
            set(payload),
            {"action_id", "allowed", "code", "reason", "state", "target_pid"},
        )
        self.assertNotIn("123", str(payload))
        long_log = SafetyLog(journal=RecordingSink())
        long_log.append(SafetyEvent(0.0, "a", False, "x", "r" * 500, "active", None))
        recorded = long_log.journal.calls[0][1]["payload"]  # type: ignore[union-attr]
        assert isinstance(recorded, dict)
        self.assertEqual(len(recorded["reason"]), 200)

    # {
    #   "責務": "test_real_journal_appends_and_legacy_jsonl_unchanged: 実Journalへの追記と従来JSONLの内容が変わらないことを確かめる",
    #   "処理": "同じ判定を従来のみとJournal付きで記録し、JSONLが同一でJournalの連番が1増えることを確かめる",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def test_real_journal_appends_and_legacy_jsonl_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy_path = root / "legacy.jsonl"
            plain = self._guard(SafetyLog(legacy_path))
            plain.check(ActionCandidate("go", "click", "GO", 10, 10))
            with EventJournal(root / "journal.sqlite", session_id="s1") as journal:
                guard = self._guard(SafetyLog(root / "with.jsonl", journal=journal))
                before = journal.last_sequence
                guard.check(ActionCandidate("go", "click", "GO", 10, 10))
                self.assertEqual(journal.last_sequence, before + 1)
            left = legacy_path.read_text(encoding="utf-8").splitlines()
            right = (root / "with.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                [line.split('"timestamp": ')[0] for line in left],
                [line.split('"timestamp": ')[0] for line in right],
            )

    # {
    #   "責務": "test_executor_passes_journal_to_default_log: ActionExecutorが指定されたJournalを既定のSafetyLogへ渡すことを確かめる",
    #   "処理": "dry-runのExecutorへ偽Journalを渡して許可された候補を実行し、1件追記されることを確かめる",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def test_executor_passes_journal_to_default_log(self) -> None:
        sink = RecordingSink()
        executor = ActionExecutor(True, safety_journal=sink)
        result = executor.execute(ActionCandidate("go", "click", "GO", 10, 10))
        self.assertEqual(result.mode, "dry_run")
        self.assertEqual(len(sink.calls), 1)

    # {
    #   "責務": "test_blocked_action_still_raises_without_dispatch: 拒否時にExecutorが例外を投げ入力を送らないことを確かめる",
    #   "処理": "失敗するJournal付きExecutorで拒否候補を実行し、RuntimeErrorになることを確かめる",
    #   "引数": "",
    #   "戻り値": ""
    # }
    def test_blocked_action_still_raises_without_dispatch(self) -> None:
        class Live:
            def execute(self, candidate: ActionCandidate) -> None:
                raise AssertionError("blocked action must not reach live input")

        executor = ActionExecutor(
            False,
            Live(),
            safety_guard=self._guard(SafetyLog(journal=FailingSink(OSError("full")))),
        )
        with self.assertRaises(RuntimeError):
            executor.execute(ActionCandidate("bad", "invalid", "BAD"))


if __name__ == "__main__":
    unittest.main()
