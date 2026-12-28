import ctypes
import os
import tempfile
import threading
import time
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
    #   "責務": "F12のキー状態を未押下と答える（プロセス内の既定の緊急停止監視も同じ代役を読むため）",
    #   "処理": "常に0を返す（押下なし）",
    #   "引数": "vk_code: 仮想キー", "戻り値": "int: 0（未押下）"
    # }
    def GetAsyncKeyState(self, vk_code):
        return 0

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

        errors: list = []
        with patch.object(threading, "excepthook", errors.append):
            # 遅いCIで取得待ちが打ち切られないよう、この試験だけ上限を延ばす。
            with patch.object(fail_safe_runtime, "_LEDGER_LOCK_TIMEOUT_SECONDS", 5.0):
                ledger = InputLedger(self.path, store=InterleavingStore(self.path))
                ledger.hold_key(65, 10.0)
                thread.join(10.0)
        self.assertEqual(errors, [])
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
    #   "責務": "期限切れの停止でRECOVERYを保存してから再試行することを確認する",
    #   "処理": "期限切れのactive leaseで監視し、2回目の解放時点のlease状態を記録する",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_recovery_is_persisted_before_retry(self):
        lease = AtomicJsonStore(self.root / "lease.json")
        lease.write(
            {
                "state": "active",
                "epoch": "e",
                "owner_pid": os.getpid(),
                "lease_expires_at": 1.0,
                "observation_at": 1.0,
                "observation_expires_at": 1.0,
            }
        )
        InputLedger(self.path).hold_key(65, 10.0)
        states: list[str] = []

        # {
        #   "責務": "1回目は失敗させ、各呼出し時点のlease状態を残す", "処理": "状態を記録する",
        #   "引数": "args: 解放引数", "戻り値": "なし", "エラー": "OSError: 1回目"
        # }
        def release(*args) -> None:
            states.append(str(lease.read().get("state")))
            if len(states) == 1:
                raise OSError("first")

        with patch.object(fail_safe_runtime, "_release_key_os", release):
            with patch.object(fail_safe_runtime, "_RELEASE_SETTLE_SECONDS", 0.05):
                self.assertEqual(run_external_watchdog(self.root), 0)
        self.assertEqual(states, ["active", "recovery_required"])

    # {
    #   "責務": "押下側がstop確認で待っていても停止側の全解放が遅れないことを確認する",
    #   "処理": "停止側が持つlockでstop確認を止めて押下させ、停止側のrelease_allのOS解放時刻を測る",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_release_all_is_not_delayed_by_blocked_press(self):
        runtime_lock = threading.Lock()
        waiting = threading.Event()

        # {
        #   "責務": "runtime lock待ちを再現する", "処理": "待ちを通知してlockを取る",
        #   "引数": "なし", "戻り値": "bool: 停止中なのでTrue"
        # }
        def stop_checker() -> bool:
            waiting.set()
            with runtime_lock:
                return True

        user32 = FakeUser32()
        times: list[float] = []
        original_key, original_mouse = user32.keybd_event, user32.mouse_event
        user32.keybd_event = lambda *a: (
            times.append(time.monotonic()),
            original_key(*a),
        )
        user32.mouse_event = lambda *a: (
            times.append(time.monotonic()),
            original_mouse(*a),
        )
        executor = WindowsInputExecutor(input_ledger=InputLedger(self.path))
        with patch.object(windows_input, "_user32_with_prototypes", lambda: user32):
            executor._key_down(65)
            executor._key_down(66)
            executor._mouse_down("left")
            executor.stop_checker = stop_checker
            times.clear()

            # {
            #   "責務": "停止される押下を行う", "処理": "押下が拒否されるのを確認する",
            #   "引数": "なし", "戻り値": "なし"
            # }
            def press() -> None:
                with self.assertRaises(RuntimeError):
                    executor._key_down(67)

            thread = threading.Thread(target=press)
            with runtime_lock:
                thread.start()
                self.assertTrue(waiting.wait(5.0))
                started = time.monotonic()
                with patch.object(windows_input, "os", SimpleNamespace(name="nt")):
                    executor.release_all()
            thread.join(10.0)
        self.assertEqual(len(times), 3)
        self.assertLess(max(times) - started, 0.3)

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

    # {
    #   "責務": "1件の解放が失敗しても残りのOS解放を全て送り、失敗分だけが残ることを確認する",
    #   "処理": "キー1件とマウスの解放を失敗させ、最初の例外の送出と送信回数と台帳を見る",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_release_all_sends_every_release_after_failure(self):
        user32 = FakeUser32()
        sent: list[int] = []

        # {
        #   "責務": "キー65の解放だけを失敗させる", "処理": "解放を記録して65なら例外",
        #   "引数": "key: 仮想キー, scan: 未使用, flags: 2は解放, extra: 未使用",
        #   "戻り値": "なし", "エラー": "OSError: キー65の解放"
        # }
        def keybd_event(key, scan, flags, extra):
            if flags == 2:
                sent.append(key)
                if key == 65:
                    raise OSError("key release failed")

        # {
        #   "責務": "マウス解放を失敗させる", "処理": "解放を記録して例外",
        #   "引数": "flags: 種別, x: 未使用, y: 未使用, data: 未使用, extra: 未使用",
        #   "戻り値": "なし", "エラー": "OSError: 解放"
        # }
        def mouse_event(flags, x, y, data, extra):
            if flags == 0x0004:
                sent.append(-1)
                raise OSError("mouse release failed")

        user32.keybd_event = keybd_event
        user32.mouse_event = mouse_event
        ledger = InputLedger(self.path)
        executor = WindowsInputExecutor(input_ledger=ledger)
        with patch.object(windows_input, "_user32_with_prototypes", lambda: user32):
            executor._key_down(65)
            executor._key_down(66)
            executor._mouse_down("left")
            with patch.object(windows_input, "os", SimpleNamespace(name="nt")):
                with (
                    self.assertLogs(
                        "ai_game_player.fail_safe_runtime", "WARNING"
                    ) as logs,
                    self.assertRaisesRegex(OSError, "key release failed"),
                ):
                    executor.release_all()
        text = "\n".join(logs.output)
        self.assertIn("message=key release failed", text)
        self.assertIn("message=mouse release failed", text)
        self.assertEqual(sorted(sent), [-1, 65, 66])
        self.assertEqual(executor._held_keys, {65})
        self.assertEqual(executor._held_mouse, {"left"})
        self.assertEqual(set(ledger.snapshot()["held_keys"]), {"65"})
        self.assertEqual(set(ledger.snapshot()["held_mouse"]), {"left"})

    # {
    #   "責務": "台帳が他threadに占有されていても停止側の排他待ちが1回だけであることを確認する",
    #   "処理": "別threadで排他区間を保持し、取得失敗の回数と全件のOS解放を見る",
    #   "引数": "なし", "戻り値": "なし"
    # }
    def test_release_all_waits_for_busy_ledger_only_once(self):
        user32 = FakeUser32()
        ledger = InputLedger(self.path)
        executor = WindowsInputExecutor(input_ledger=ledger)
        held, done = threading.Event(), threading.Event()
        failures: list[int] = []

        # {
        #   "責務": "排他区間を占有する", "処理": "取得を通知して終了指示まで待つ",
        #   "引数": "なし", "戻り値": "なし"
        # }
        def occupy() -> None:
            with ledger.transaction():
                held.set()
                done.wait(10.0)

        with patch.object(windows_input, "_user32_with_prototypes", lambda: user32):
            executor._key_down(65)
            executor._key_down(66)
            executor._mouse_down("left")
            lock = ledger._lock

            # {
            #   "責務": "取得失敗を数える", "処理": "元のlockを呼んで失敗を記録する",
            #   "引数": "timeout: 秒", "戻り値": "bool: 取得できたか"
            # }
            def acquire(timeout: float = -1) -> bool:
                acquired = lock.acquire(timeout=timeout)
                if not acquired:
                    failures.append(1)
                return acquired

            thread = threading.Thread(target=occupy)
            thread.start()
            try:
                self.assertTrue(held.wait(5.0))
                ledger._lock = SimpleNamespace(acquire=acquire, release=lock.release)
                user32.events.clear()
                with patch.object(
                    fail_safe_runtime, "_LEDGER_LOCK_TIMEOUT_SECONDS", 0.05
                ):
                    with patch.object(windows_input, "os", SimpleNamespace(name="nt")):
                        executor.release_all()
            finally:
                ledger._lock = lock
                done.set()
                thread.join(10.0)
        self.assertEqual(len(user32.events), 3)
        self.assertEqual(len(failures), 1)
        self.assertEqual(set(ledger.snapshot()["held_keys"]), {"65", "66"})

    # {
    #   "責務": "解放方法の無いボタンが台帳に残り、leftは解放されることを確認する",
    #   "処理": "leftとrightを記録し代役のOS呼出しで全件解放する", "引数": "なし", "戻り値": "なし"
    # }
    def test_unsupported_button_stays_in_ledger(self):
        ledger = InputLedger(self.path)
        ledger.hold_mouse("left", 10.0)
        ledger.hold_mouse("right", 10.0)
        user32 = FakeUser32()
        with (
            fake_os(user32),
            patch.object(
                fail_safe_runtime,
                "_release_mouse_os",
                _as_windows(fail_safe_runtime._release_mouse_os),
            ),
        ):
            _release_ledger(ledger, release_all=True, now=0.0)
        self.assertEqual(user32.events, [("mouse", 0x0004)])
        self.assertEqual(set(ledger.snapshot()["held_mouse"]), {"right"})


if __name__ == "__main__":
    unittest.main()
