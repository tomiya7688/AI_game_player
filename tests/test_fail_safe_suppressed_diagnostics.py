import tempfile
import unittest
from pathlib import Path
from unittest.mock import ANY, patch

from ai_game_player.fail_safe_runtime import (
    AtomicJsonStore,
    FailSafeJournal,
    FailSafeRuntime,
    FailSafeState,
    InputLedger,
    _note_suppressed,
    _release_ledger,
)


# {
#   "責務": "台帳の書込だけを失敗させ、台帳保存失敗の経路を再現する",
#   "フィールド": "なし"
# }
class FailingWriteStore(AtomicJsonStore):
    # {
    #   "責務": "書込を常に失敗させる",
    #   "処理": "OSErrorを送出する。読取は親クラスへ委譲する",
    #   "引数": "value: 保存しようとした台帳",
    #   "戻り値": "なし",
    #   "エラー": "OSError: 注入した保存失敗"
    # }
    def write(self, value) -> None:
        raise OSError("injected ledger save failure")


# {
#   "責務": "arm後のrecordだけ失敗させ、停止経路の握りつぶし箇所を再現する",
#   "フィールド": "armed: 失敗注入を有効にするか"
# }
class RaisingJournal(FailSafeJournal):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.armed = False

    # {
    #   "責務": "armed時だけjournal書込を失敗させる",
    #   "処理": "armedならOSErrorを送出し、そうでなければ親クラスへ委譲する",
    #   "引数": "state: 遷移先, reason: 理由, epoch: 世代",
    #   "戻り値": "なし",
    #   "エラー": "OSError: 注入した保存失敗"
    # }
    def record(self, state, reason, epoch, **kwargs) -> None:
        if self.armed:
            raise OSError("injected journal failure")
        super().record(state, reason, epoch, **kwargs)


# {
#   "責務": "握りつぶした例外が診断記録へ残り、停止処理を失敗させないことを確認する",
#   "フィールド": "なし"
# }
class FailSafeSuppressedDiagnosticsTest(unittest.TestCase):
    # {
    #   "責務": "入力解放callbackの失敗を診断記録へ渡す",
    #   "処理": "失敗するcallbackでsafe_idleを実行し、記録関数がsite=release_callbackで呼ばれ例外が出ないことを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_release_callback_failure_is_recorded(self):
        with tempfile.TemporaryDirectory() as directory:

            def failing_release() -> None:
                raise RuntimeError("input stuck")

            runtime = FailSafeRuntime(
                Path(directory),
                release_callback=failing_release,
                external_watchdog=False,
            )
            with patch("ai_game_player.fail_safe_runtime._note_suppressed") as recorder:
                runtime.safe_idle("test")
            recorder.assert_called_once_with("release_callback", ANY)
            self.assertIsInstance(recorder.call_args.args[1], RuntimeError)
            self.assertEqual(runtime.state, FailSafeState.SAFE_IDLE)
            runtime.close()

    # {
    #   "責務": "停止時のjournal保存失敗を診断記録へ渡す",
    #   "処理": "読取不能leaseを置いてから失敗journalを有効にし、記録関数がsite=adopt_lease_unreadable_journalで呼ばれ、Recoveryと戻り値Falseが従来どおりであることを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_journal_failure_in_lease_unreadable_is_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            journal = RaisingJournal(root / "journal.json")
            runtime = FailSafeRuntime(root, journal=journal, external_watchdog=False)
            (root / "lease.json").write_text("{not json", encoding="utf-8")
            journal.armed = True
            with patch("ai_game_player.fail_safe_runtime._note_suppressed") as recorder:
                with runtime._lock:
                    adopted = runtime._honor_persisted_stop_locked()
            self.assertFalse(adopted)
            self.assertEqual(runtime.state, FailSafeState.RECOVERY_REQUIRED)
            recorder.assert_called_once_with("adopt_lease_unreadable_journal", ANY)
            runtime.close()

    # {
    #   "責務": "台帳保存失敗を診断記録へ渡し、例外を外へ出さないことを確認する",
    #   "処理": "期限切れの入力を持つ台帳を置き、保存だけ失敗させて_release_ledgerを実行し、WARNINGに site=release_ledger_save が出ることと例外が出ないことを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_ledger_save_failure_is_recorded_without_raising(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.json"
            AtomicJsonStore(path).write(
                {
                    "schema": "kadoka-input-ledger/v1",
                    "target_handle": 0,
                    "input_mode": "mouse",
                    "held_keys": {"65": 0.0},
                    "held_mouse": {},
                    "updated_at": 0.0,
                }
            )
            ledger = InputLedger(path, store=FailingWriteStore(path))
            with patch("ai_game_player.fail_safe_runtime._release_key_os"):
                with self.assertLogs(
                    "ai_game_player.fail_safe_runtime", "WARNING"
                ) as logs:
                    _release_ledger(ledger, release_all=False, now=100.0)
            text = "\n".join(logs.output)
            self.assertIn("site=release_ledger_save", text)
            self.assertIn("error=OSError", text)

    # {
    #   "責務": "記録関数が実logへsite・例外型を1行出すことを確認する",
    #   "処理": "assertLogsで出力を受け、site名と例外型名が含まれることを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_note_suppressed_writes_warning_line(self):
        with self.assertLogs("ai_game_player.fail_safe_runtime", "WARNING") as logs:
            _note_suppressed("sample_site", OSError("disk gone"))
        text = "\n".join(logs.output)
        self.assertIn("site=sample_site", text)
        self.assertIn("error=OSError", text)

    # {
    #   "責務": "診断記録自体が失敗しても例外を返さないことを確認する",
    #   "処理": "warningを失敗させ、_note_suppressedが例外を外へ出さないことを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_note_suppressed_survives_logger_failure(self):
        with patch(
            "ai_game_player.fail_safe_runtime._LOGGER.warning",
            side_effect=RuntimeError("logging broken"),
        ):
            _note_suppressed("sample_site", OSError("disk gone"))

    # {
    #   "責務": "__str__が失敗する例外でも診断記録が1件残り、例外を外へ出さないことを確認する",
    #   "処理": "__str__が例外を投げる例外型を渡し、例外が出ないことと、WARNINGに型名と固定文言が1件出ることを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_note_suppressed_records_type_when_str_fails(self):
        class UnprintableError(OSError):
            # {
            #   "責務": "__str__を失敗させ、文言取得の失敗を再現する",
            #   "処理": "__str__で RuntimeError を送出する",
            #   "引数": "なし",
            #   "戻り値": "なし",
            #   "エラー": "RuntimeError: 注入した文言取得失敗"
            # }
            def __str__(self) -> str:
                raise RuntimeError("str broken")

        with self.assertLogs("ai_game_player.fail_safe_runtime", "WARNING") as logs:
            _note_suppressed("sample_site", UnprintableError("disk gone"))
        self.assertEqual(len(logs.records), 1)
        text = "\n".join(logs.output)
        self.assertIn("site=sample_site", text)
        self.assertIn("error=UnprintableError", text)
        self.assertIn("<メッセージ取得失敗>", text)


if __name__ == "__main__":
    unittest.main()
