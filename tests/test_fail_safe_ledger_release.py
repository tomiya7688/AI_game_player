import ctypes
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player import fail_safe_runtime, windows_input
from ai_game_player.fail_safe_runtime import (
    AtomicJsonStore,
    FailSafeRuntime,
    InputLedger,
    _release_ledger,
    run_external_watchdog,
)
from ai_game_player.windows_input import WindowsInputExecutor


# {
#   "責務": "実OSへ送らずに入力呼出しを記録するuser32の代役",
#   "フィールド": "events: 呼出し記録, post_result: PostMessageWの戻り値, on_press: 押下の直前に呼ぶ処理"
# }
class FakeUser32:
    def __init__(self, post_result: int = 1) -> None:
        self.events: list[tuple] = []
        self.post_result = post_result
        self.on_press = None

    # {
    #   "責務": "対象windowを有効と答える", "処理": "常に1を返す",
    #   "引数": "handle: HWND", "戻り値": "int: 1"
    # }
    def IsWindow(self, handle):
        return 1

    # {
    #   "責務": "message送信を記録する", "処理": "記録して設定値を返す",
    #   "引数": "handle: HWND, message: 種別, wparam: 値, lparam: 値", "戻り値": "int: 成否"
    # }
    def PostMessageW(self, handle, message, wparam, lparam):
        if message in (0x0100, 0x0201) and self.on_press:
            self.on_press()
        self.events.append(("post", message))
        return self.post_result

    # {
    #   "責務": "キー入力を記録する", "処理": "押下なら割込み処理を先に呼んで記録する",
    #   "引数": "key: 仮想キー, scan: 未使用, flags: 0は押下, extra: 未使用", "戻り値": "なし"
    # }
    def keybd_event(self, key, scan, flags, extra):
        if flags == 0 and self.on_press:
            self.on_press()
        self.events.append(("key", key, flags))

    # {
    #   "責務": "マウス入力を記録する", "処理": "押下なら割込み処理を先に呼んで記録する",
    #   "引数": "flags: 種別, x: 未使用, y: 未使用, data: 未使用, extra: 未使用", "戻り値": "なし"
    # }
    def mouse_event(self, flags, x, y, data, extra):
        if flags == 0x0002 and self.on_press:
            self.on_press()
        self.events.append(("mouse", flags))


# {
#   "責務": "user32を代役に差し替え、実OSへの入力を防ぐ",
#   "処理": "ctypes.windllを差し替える", "引数": "user32: 代役", "戻り値": "差替え区間"
# }
@contextmanager
def fake_os(user32):
    with patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True):
        yield


# {
#   "責務": "OS解放の本体だけをWindowsとして実行し、台帳lockのOS判定は変えない",
#   "処理": "呼出しの間だけos.nameをntにする", "引数": "function: OS解放関数", "戻り値": "包んだ関数"
# }
def _as_windows(function):
    # {
    #   "責務": "os.nameを差し替えて呼ぶ", "処理": "差替え区間で実行する",
    #   "引数": "args: 元の引数", "戻り値": "なし"
    # }
    def call(*args):
        with patch.object(fail_safe_runtime.os, "name", "nt"):
            function(*args)

    return call


# {
#   "責務": "Issue #1092の4項目を代役のOS呼出しで再現し、押下が台帳から消えないことを確認する",
#   "フィールド": "なし"
# }
class LedgerReleaseTest(unittest.TestCase):
    # {
    #   "責務": "一時directoryの台帳pathを用意する", "処理": "作成して後片付けを登録する",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "input_ledger.json"

    # {
    #   "責務": "PostMessageWが0を返す解放は台帳に残り、次に成功すれば消えることを確認する",
    #   "処理": "window_messageの台帳を失敗と成功の順で解放する", "引数": "なし", "戻り値": "なし"
    # }
    def test_failed_post_message_keeps_entries(self):
        ledger = InputLedger(self.path)
        ledger.configure(target_handle=123, input_mode="window_message")
        ledger.hold_key(65, 10.0)
        ledger.hold_mouse("left", 10.0)
        user32 = FakeUser32(post_result=0)
        with (
            fake_os(user32),
            patch.object(
                fail_safe_runtime,
                "_release_key_os",
                _as_windows(fail_safe_runtime._release_key_os),
            ),
            patch.object(
                fail_safe_runtime,
                "_release_mouse_os",
                _as_windows(fail_safe_runtime._release_mouse_os),
            ),
        ):
            _release_ledger(ledger, release_all=True, now=0.0)
            self.assertIn("65", ledger.snapshot()["held_keys"])
            self.assertIn("left", ledger.snapshot()["held_mouse"])
            user32.post_result = 1
            _release_ledger(ledger, release_all=True, now=0.0)
        self.assertEqual(ledger.snapshot()["held_keys"], {})
        self.assertEqual(ledger.snapshot()["held_mouse"], {})

    # {
    #   "責務": "読取と書込の間に別の台帳が追加した項目が失われないことを確認する",
    #   "処理": "1回目の読取の直後に別threadで追加を始め、両方の項目が残ることを見る",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_concurrent_update_is_not_lost(self):
        other = InputLedger(self.path)
        thread = threading.Thread(target=other.hold_key, args=(66, 10.0))

        class InterleavingStore(AtomicJsonStore):
            # {
            #   "責務": "読取直後に別の更新を割り込ませる", "処理": "初回だけthreadを開始して少し待つ",
            #   "引数": "なし", "戻り値": "dict: 割込み前の値"
            # }
            def read(self):
                value = super().read()
                if thread.ident is None:
                    thread.start()
                    thread.join(0.1)
                return value

        InputLedger(self.path, store=InterleavingStore(self.path)).hold_key(65, 10.0)
        thread.join(2.0)
        self.assertEqual(set(other.snapshot()["held_keys"]), {"65", "66"})

    # {
    #   "責務": "停止後のwatchdogが失敗した解放を再試行して台帳を空にすることを確認する",
    #   "処理": "停止状態のleaseを置き、解放が2回失敗してから成功する代役で監視を実行する",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_stopped_watchdog_retries_until_released(self):
        AtomicJsonStore(self.root / "lease.json").write(
            {"state": "emergency_stop", "epoch": "e"}
        )
        InputLedger(self.path).hold_key(65, 10.0)
        with patch.object(
            fail_safe_runtime,
            "_release_key_os",
            side_effect=[OSError("a"), OSError("b"), None],
        ) as release:
            with patch.object(fail_safe_runtime, "_RELEASE_SETTLE_SECONDS", 0.05):
                self.assertEqual(run_external_watchdog(self.root), 0)
        self.assertEqual(release.call_count, 3)
        self.assertEqual(InputLedger(self.path).snapshot()["held_keys"], {})

    # {
    #   "責務": "解放が失敗し続けても上限で終了し、項目が残ることを確認する",
    #   "処理": "上限を短くして常に失敗する代役で監視を実行する", "引数": "なし", "戻り値": "なし"
    # }
    def test_stopped_watchdog_retry_is_bounded(self):
        AtomicJsonStore(self.root / "lease.json").write({"state": "safe_idle"})
        InputLedger(self.path).hold_key(65, 10.0)
        with patch.object(
            fail_safe_runtime, "_release_key_os", side_effect=OSError("stuck")
        ):
            with patch.object(fail_safe_runtime, "_RELEASE_RETRY_LIMIT_SECONDS", 0.2):
                self.assertEqual(run_external_watchdog(self.root), 0)
        self.assertIn("65", InputLedger(self.path).snapshot()["held_keys"])

    # {
    #   "責務": "記録と押下の間のwatchdog解放で項目が消えないことを全押下経路で確認する",
    #   "処理": "押下呼出しの直前に別の台帳で全件解放を割り込ませ、項目が残ることを見る",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_release_between_record_and_press_keeps_entry(self):
        cases = [
            ("mouse", lambda e: e._key_down(65), "held_keys"),
            ("window_message", lambda e: e._key_down(65), "held_keys"),
            ("mouse", lambda e: e._mouse_down("left"), "held_mouse"),
        ]
        for mode, press, field in cases:
            with self.subTest(mode=mode, field=field):
                ledger = InputLedger(self.path)
                ledger.clear()
                user32 = FakeUser32()
                user32.on_press = lambda: _release_ledger(
                    InputLedger(self.path), release_all=True, now=0.0
                )
                executor = WindowsInputExecutor(
                    window_handle=123, input_mode=mode, input_ledger=ledger
                )
                with (
                    fake_os(user32),
                    patch.object(
                        windows_input, "_user32_with_prototypes", lambda: user32
                    ),
                ):
                    with patch.object(fail_safe_runtime, "_release_key_os"):
                        with patch.object(fail_safe_runtime, "_release_mouse_os"):
                            press(executor)
                self.assertTrue(ledger.snapshot()[field])

    # {
    #   "責務": "window_messageクリックの押下でも割込み解放で項目が消えないことを確認する",
    #   "処理": "解放messageを失敗させ、押下直前の割込み後も項目が残ることを見る",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_post_click_record_survives_interleaved_release(self):
        ledger = InputLedger(self.path)
        user32 = FakeUser32()

        # {
        #   "責務": "割込み解放の後、以後の送信を失敗させる", "処理": "全件解放を呼び戻り値を0にする",
        #   "引数": "なし", "戻り値": "なし"
        # }
        def interrupt() -> None:
            with patch.object(fail_safe_runtime, "_release_mouse_os"):
                _release_ledger(InputLedger(self.path), release_all=True, now=0.0)
            user32.on_press = None

        user32.on_press = interrupt
        executor = WindowsInputExecutor(
            window_handle=123, input_mode="window_message", input_ledger=ledger
        )
        original = user32.PostMessageW
        user32.PostMessageW = lambda h, m, w, lp: original(h, m, w, lp) and m != 0x0202
        with patch.object(windows_input, "_user32_with_prototypes", lambda: user32):
            with self.assertRaises(RuntimeError):
                executor._post_click(0)
        self.assertIn("left", ledger.snapshot()["held_mouse"])

    # {
    #   "責務": "残件があるcloseはwatchdogを強制終了せず、残件が無ければ終了することを確認する",
    #   "処理": "代役watchdogを差してcloseし、stopの呼出し有無を見る", "引数": "なし", "戻り値": "なし"
    # }
    def test_close_leaves_watchdog_while_inputs_remain(self):
        for held, expected in ((True, []), (False, ["stop"])):
            with self.subTest(held=held):
                runtime = FailSafeRuntime(self.root, external_watchdog=False)
                calls: list[str] = []
                runtime._watchdog = SimpleNamespace(stop=lambda: calls.append("stop"))
                if held:
                    runtime.ledger.hold_key(65, 10.0)
                runtime.close()
                self.assertEqual(calls, expected)
                runtime.ledger.clear()


if __name__ == "__main__":
    unittest.main()
