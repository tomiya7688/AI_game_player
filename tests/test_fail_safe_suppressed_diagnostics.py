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


# {
#   "責務": "任意のsnapshotを返し、保存先も持つ台帳の代役になる",
#   "フィールド": "value: snapshotが返す値, store: 保存先（書込を記録する）"
# }
class FakeLedger:
    def __init__(self, value, store=None) -> None:
        self.value = value
        self.store = store

    # {
    #   "責務": "注入した値をそのまま返す",
    #   "処理": "valueを返す",
    #   "引数": "なし",
    #   "戻り値": "value: 注入した値"
    # }
    def snapshot(self):
        return self.value


# {
#   "責務": "_release_ledgerが不正な台帳値でも例外を出さず診断を残すことを確認する",
#   "フィールド": "なし"
# }
class ReleaseLedgerGuardTest(unittest.TestCase):
    # {
    #   "責務": "target_handleが変換できなくても例外を出さず0で解放する",
    #   "処理": "target_handleを'abc'にして実行し、診断と解放時のhandle=0を確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_invalid_target_handle_falls_back_to_zero(self):
        ledger = FakeLedger(
            {"target_handle": "abc", "held_keys": {"65": 0.0}, "held_mouse": {}},
            store=type("S", (), {"write": lambda self, v: None})(),
        )
        with patch("ai_game_player.fail_safe_runtime._release_key_os") as release:
            with self.assertLogs("ai_game_player.fail_safe_runtime", "WARNING") as logs:
                _release_ledger(ledger, release_all=True, now=1.0)
        self.assertIn("site=release_ledger_target_handle", "\n".join(logs.output))
        release.assert_called_once_with(65, "mouse", 0)

    # {
    #   "責務": "snapshotがdictでないとき何も解放せず戻る",
    #   "処理": "リストを返す台帳で実行し、解放が呼ばれず診断が残ることを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_non_dict_snapshot_releases_nothing(self):
        with patch("ai_game_player.fail_safe_runtime._release_key_os") as release:
            with self.assertLogs("ai_game_player.fail_safe_runtime", "WARNING") as logs:
                _release_ledger(FakeLedger([1, 2]), release_all=True, now=1.0)
        self.assertIn("site=release_ledger_shape", "\n".join(logs.output))
        release.assert_not_called()

    # {
    #   "責務": "held_keysの値が壊れていても例外を出さず診断に残す",
    #   "処理": "値がNoneのキーと不正なキー名を含めて実行し、正常なキーは解放されることを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_corrupt_held_entries_are_recorded(self):
        ledger = FakeLedger(
            {
                "target_handle": 0,
                "held_keys": {"65": None, "xx": 1.0, "66": 0.0},
                "held_mouse": {"left": "bad"},
            },
            store=type("S", (), {"write": lambda self, v: None})(),
        )
        with patch("ai_game_player.fail_safe_runtime._release_key_os") as release:
            with self.assertLogs("ai_game_player.fail_safe_runtime", "WARNING") as logs:
                _release_ledger(ledger, release_all=True, now=1.0)
        self.assertEqual("\n".join(logs.output).count("site=release_ledger_entry"), 3)
        release.assert_called_once_with(66, "mouse", 0)

    # {
    #   "責務": "解放処理が例外を出しても次のエントリを解放する",
    #   "処理": "最初の解放を失敗させ、2件目が呼ばれ診断が残ることを確認する",
    #   "引数": "なし",
    #   "戻り値": "なし"
    # }
    def test_release_failure_continues_to_next_entry(self):
        ledger = FakeLedger(
            {"target_handle": 0, "held_keys": {"65": 0.0, "66": 0.0}, "held_mouse": {}},
            store=type("S", (), {"write": lambda self, v: None})(),
        )
        with patch(
            "ai_game_player.fail_safe_runtime._release_key_os",
            side_effect=[OSError("boom"), None],
        ) as release:
            with self.assertLogs("ai_game_player.fail_safe_runtime", "WARNING") as logs:
                _release_ledger(ledger, release_all=True, now=1.0)
        self.assertEqual(release.call_count, 2)
        self.assertIn("site=release_ledger_release", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
