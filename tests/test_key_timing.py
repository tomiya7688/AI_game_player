import ctypes
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player import windows_input
from ai_game_player.fail_safe_runtime import InputLedger
from ai_game_player.key_timing import (
    KeyPlan,
    KeyTimingProfile,
    parse_key_label,
    plan_key_action,
)
from ai_game_player.models import ActionCandidate
from ai_game_player.windows_input import SPECIAL_KEYS, WindowsInputExecutor

KNOWN = frozenset(SPECIAL_KEYS)
CTRL, SHIFT, RIGHT, S = 0x11, 0x10, 0x27, ord("s")


# {
#   "責務": ["FakeClock: sleepで進む単調時計"],
#   "フィールド": ["now: 現在秒, hooks: 指定時刻を過ぎたら1回呼ぶ関数"]
# }
class FakeClock:
    def __init__(self):
        self.now = 100.0
        self.hooks = []

    # {
    #   "責務": ["time: 偽の現在秒を返す"],
    #   "処理": ["保持している秒を返す"],
    #   "引数": [],
    #   "戻り値": ["float: 現在秒"]
    # }
    def time(self):
        return self.now

    # {
    #   "責務": ["sleep: 時計を進め、期限に達したhookを実行する"],
    #   "処理": ["実時間は待たない"],
    #   "引数": ["seconds: 進める秒"],
    #   "戻り値": []
    # }
    def sleep(self, seconds):
        self.now += seconds
        for hook in list(self.hooks):
            if self.now >= hook[0]:
                self.hooks.remove(hook)
                hook[1]()


# {
#   "責務": ["FakeUser32: 実OSへ送らずキー事象と時刻を記録する"],
#   "フィールド": ["events: (vk, flags, 時刻), failures: 失敗させる(vk, flags)"]
# }
class FakeUser32:
    def __init__(self, clock):
        self.clock = clock
        self.events = []
        self.failures = set()

    # {
    #   "責務": ["VkKeyScanW: 文字を仮想キーにする"],
    #   "処理": ["文字コードをそのまま返す"],
    #   "引数": ["character: 1文字"],
    #   "戻り値": ["int: 仮想キー"]
    # }
    def VkKeyScanW(self, character):
        return ord(character)

    # {
    #   "責務": ["keybd_event: キー事象を記録する"],
    #   "処理": ["失敗指定なら例外、それ以外は時刻つきで記録する"],
    #   "引数": ["virtual_key: キー, _scan: 未使用, flags: 押下か解放, _extra: 未使用"],
    #   "戻り値": []
    # }
    def keybd_event(self, virtual_key, _scan, flags, _extra):
        if (virtual_key, flags) in self.failures:
            raise RuntimeError("fake key event failed")
        self.events.append((virtual_key, flags, round(self.clock.now - 100.0, 3)))


# {
#   "責務": ["MemoryStore: 台帳をメモリに保持する"],
#   "フィールド": ["data: 台帳の内容"]
# }
class MemoryStore:
    def __init__(self):
        self.data = {}

    # {
    #   "責務": ["read: 台帳の複製を返す"],
    #   "処理": ["dataを複製する"],
    #   "引数": [],
    #   "戻り値": ["dict: 台帳"]
    # }
    def read(self):
        return self.data.copy()

    # {
    #   "責務": ["write: 台帳を置き換える"],
    #   "処理": ["値を複製して保存する"],
    #   "引数": ["value: 台帳"],
    #   "戻り値": []
    # }
    def write(self, value):
        self.data = value.copy()


# {
#   "責務": ["fake_windows: Windows APIをfakeへ差し替える"],
#   "処理": ["os.nameとctypes.windllを一時的に置き換える"],
#   "引数": ["user32: fake"],
#   "戻り値": ["context manager"]
# }
@contextmanager
def fake_windows(user32):
    with (
        patch.object(windows_input.os, "name", "nt"),
        patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True),
    ):
        yield


# {
#   "責務": ["make: fake時計とledgerを持つExecutorを作る"],
#   "処理": ["対象検証は差し替える"],
#   "引数": ["kwargs: Executorへ追加する引数"],
#   "戻り値": ["tuple: (executor, user32, clock, ledger)"]
# }
def make(**kwargs):
    clock = FakeClock()
    user32 = FakeUser32(clock)
    ledger = InputLedger(
        Path("unused-ledger.json"), store=MemoryStore(), clock=clock.time
    )
    executor = WindowsInputExecutor(
        window_handle=1,
        input_ledger=ledger,
        clock=clock.time,
        sleep=clock.sleep,
        **kwargs,
    )
    executor._verify_target_identity = lambda: None
    return executor, user32, clock, ledger


# {
#   "責務": ["key: 試験用のkey Actionを作る"],
#   "処理": ["ActionCandidateを組み立てる"],
#   "引数": ["label: キーlabel, hold: 押下秒"],
#   "戻り値": ["ActionCandidate: key Action"]
# }
def key(label, hold=None):
    return ActionCandidate("k", "key", label, hold_seconds=hold)


# {
#   "責務": ["pairs: 記録から時刻を除く"],
#   "処理": ["(キー, flags)の列にする"],
#   "引数": ["user32: fake"],
#   "戻り値": ["list: キー事象"]
# }
def pairs(user32):
    return [(vk, flags) for vk, flags, _ in user32.events]


# {
#   "責務": ["ProfileAndPlanTest: 時間の上限とlabelの解析を確かめる"],
#   "フィールド": []
# }
class ProfileAndPlanTest(unittest.TestCase):
    def test_profile_rejects_out_of_range_values(self):
        for field, value in (
            ("tap_seconds", 0.0),
            ("inter_key_seconds", -0.1),
            ("repeat_interval_seconds", float("nan")),
            ("max_hold_seconds", 3.0),
            ("max_repeat_count", 0),
            ("max_repeat_count", True),
            ("max_action_seconds", 6.0),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                KeyTimingProfile(**{field: value})

    def test_zero_hold_uses_tap_and_limits_are_rejected_not_clamped(self):
        profile = KeyTimingProfile()
        for hold in (None, 0.0):
            plan = plan_key_action(
                "A", hold, profile, hold_ttl_seconds=1.0, known_keys=KNOWN
            )
            self.assertEqual(plan.press_seconds, profile.tap_seconds)
        for hold, ttl, count in (
            (1.1, 2.0, 1),
            (0.8, 0.5, 1),
            (0.1, 1.0, 21),
            (0.5, 1.0, 4),
            (0.1, 1.0, 0),
        ):
            with (
                self.subTest(hold=hold, ttl=ttl, count=count),
                self.assertRaises(ValueError),
            ):
                plan_key_action(
                    "A",
                    hold,
                    profile,
                    hold_ttl_seconds=ttl,
                    known_keys=KNOWN,
                    repeat_count=count,
                )

    def test_chord_press_leaves_margin_before_modifier_ttl(self):
        profile = KeyTimingProfile()
        with self.assertRaises(ValueError):
            plan_key_action(
                "CTRL+S", 0.95, profile, hold_ttl_seconds=1.0, known_keys=KNOWN
            )
        plan = plan_key_action(
            "CTRL+S", 0.9, profile, hold_ttl_seconds=1.0, known_keys=KNOWN
        )
        self.assertEqual(plan.press_seconds, 0.9)

    def test_dangerous_and_unknown_chords_are_rejected_in_any_order(self):
        for label in (
            "ALT+TAB",
            "TAB+ALT",
            "ALT+F4",
            "F4+ALT",
            "ALT+SHIFT+TAB",
            "CTRL+ALT+DELETE",
            "ALT+CTRL+A",
            "CTRL+ESC",
            "WIN+R",
            "CTRL+LWIN",
            "CTRL+F12",
            "F12",
            "CTRL+F5",
            "CTRL+SHIFT",
            "CTRL+",
            "CTRL+A+B",
            "CTRL+CTRL+A",
            "A+B",
            "WIN",
            "LWIN",
            "rwin",
            "WINDOWS",
            "PageDown",
            "F5",
            "+1",
        ):
            with self.subTest(label=label), self.assertRaises(ValueError):
                parse_key_label(label, KNOWN)

    def test_chord_parts_are_normalized(self):
        self.assertEqual(
            parse_key_label("shift + ctrl + S", KNOWN), (("CTRL", "SHIFT"), "s")
        )
        self.assertEqual(parse_key_label("+", KNOWN), ((), "+"))


# {
#   "責務": ["ExecutionTest: 偽のAPIと時計でキーの実行と解放を確かめる"],
#   "フィールド": []
# }
class ExecutionTest(unittest.TestCase):
    def test_tap_has_nonzero_press_duration_and_clears_ledger(self):
        executor, user32, _, ledger = make()
        with fake_windows(user32):
            executor._execute_key(key("RIGHT"))
        self.assertEqual(user32.events, [(RIGHT, 0, 0.0), (RIGHT, 2, 0.05)])
        self.assertEqual(ledger.snapshot()["held_keys"], {})
        self.assertEqual(
            [event for event, _, _ in executor.last_key_trace], ["down", "up"]
        )

    def test_explicit_hold_and_rejection_before_any_dispatch(self):
        executor, user32, _, _ = make()
        with fake_windows(user32):
            executor._execute_key(key("RIGHT", 0.5))
            self.assertEqual(user32.events[1][2], 0.5)
            user32.events.clear()
            with self.assertRaises(ValueError):
                executor._execute_key(key("RIGHT", 1.5))
        self.assertEqual(user32.events, [])
        self.assertFalse(executor.has_held_inputs)

    def test_inter_key_interval_is_applied_between_actions(self):
        executor, user32, _, _ = make(
            key_timing=KeyTimingProfile(inter_key_seconds=0.3)
        )
        with fake_windows(user32):
            executor._execute_key(key("RIGHT"))
            executor._execute_key(key("RIGHT"))
        self.assertAlmostEqual(user32.events[2][2] - user32.events[1][2], 0.3, places=3)

    def test_repeat_uses_bounded_cadence(self):
        executor, user32, _, _ = make()
        with fake_windows(user32):
            executor._run_key_plan(KeyPlan((), "RIGHT", 0.05, 3, 0.2))
        self.assertEqual(pairs(user32), [(RIGHT, 0), (RIGHT, 2)] * 3)
        self.assertEqual(
            [at for _, flags, at in user32.events if flags == 0], [0.0, 0.25, 0.5]
        )

    def test_chord_presses_modifiers_first_and_releases_in_reverse(self):
        executor, user32, _, ledger = make()
        with fake_windows(user32):
            executor._execute_key(key("SHIFT+CTRL+S"))
        self.assertEqual(
            pairs(user32),
            [(CTRL, 0), (SHIFT, 0), (S, 0), (S, 2), (SHIFT, 2), (CTRL, 2)],
        )
        self.assertEqual(ledger.snapshot()["held_keys"], {})

    def test_admission_rejection_and_send_failure_release_pressed_modifiers(self):
        calls = []

        def admit():
            calls.append(1)
            if len(calls) == 3:
                raise RuntimeError("expired")

        executor, user32, _, ledger = make(input_admission=admit)
        with fake_windows(user32), self.assertRaisesRegex(RuntimeError, "expired"):
            executor._execute_key(key("CTRL+SHIFT+S"))
        self.assertEqual(pairs(user32), [(CTRL, 0), (SHIFT, 0), (SHIFT, 2), (CTRL, 2)])
        self.assertEqual(ledger.snapshot()["held_keys"], {})

        executor, user32, _, ledger = make()
        user32.failures = {(S, 0)}
        with fake_windows(user32), self.assertRaisesRegex(RuntimeError, "fake key"):
            executor._execute_key(key("CTRL+S"))
        self.assertEqual(pairs(user32), [(CTRL, 0), (CTRL, 2)])
        self.assertFalse(executor.has_held_inputs)

    def test_failed_release_does_not_block_other_releases(self):
        executor, user32, _, ledger = make()
        user32.failures = {(S, 2)}
        with fake_windows(user32), self.assertRaisesRegex(RuntimeError, "fake key"):
            executor._execute_key(key("CTRL+S"))
        self.assertEqual(pairs(user32), [(CTRL, 0), (S, 0), (CTRL, 2)])
        self.assertEqual(executor._held_keys, {S})
        self.assertEqual(list(ledger.snapshot()["held_keys"]), [str(S)])

    def test_stop_reason_survives_release_failure(self):
        stopped = []
        executor, user32, clock, _ = make(stop_checker=lambda: bool(stopped))
        user32.failures = {(RIGHT, 2)}
        clock.hooks.append((100.1, lambda: stopped.append(1)))
        with (
            fake_windows(user32),
            self.assertRaisesRegex(RuntimeError, "interrupted") as caught,
        ):
            executor._execute_key(key("RIGHT", 0.5))
        self.assertIn("fake key", str(caught.exception.__cause__))
        self.assertEqual(executor._held_keys, {RIGHT})

    def test_changed_target_pid_stops_the_next_repeat(self):
        for interval in (0.2, 0.0):
            with self.subTest(interval=interval):
                pid = [7]
                executor, user32, clock, _ = make(window_process_id=7)
                del executor._verify_target_identity

                def process_id(_handle, pointer, pid=pid):
                    ctypes.cast(
                        pointer, ctypes.POINTER(ctypes.c_ulong)
                    ).contents.value = pid[0]
                    return 1

                user32.IsWindow = lambda _handle: 1
                user32.GetWindowThreadProcessId = process_id
                clock.hooks.append((100.04, lambda pid=pid: pid.__setitem__(0, 8)))
                with (
                    fake_windows(user32),
                    patch.object(windows_input, "configure_user32_prototypes"),
                    self.assertRaisesRegex(RuntimeError, "different process"),
                ):
                    executor._run_key_plan(KeyPlan((), "RIGHT", 0.05, 3, interval))
                self.assertEqual(pairs(user32), [(RIGHT, 0), (RIGHT, 2)])

    def test_stop_or_lease_expiry_during_hold_leaves_no_key_held(self):
        for reason in ("stop button", "lease expired"):
            with self.subTest(reason=reason):
                stopped = []
                executor, user32, clock, ledger = make(
                    stop_checker=lambda: bool(stopped)
                )
                clock.hooks.append((100.2, lambda: stopped.append(1)))
                with (
                    fake_windows(user32),
                    self.assertRaisesRegex(RuntimeError, "interrupted"),
                ):
                    executor._execute_key(key("CTRL+RIGHT", 0.9))
                self.assertEqual(pairs(user32)[2:], [(RIGHT, 2), (CTRL, 2)])
                self.assertLess(user32.events[-1][2], 0.3)
                self.assertFalse(executor.has_held_inputs)
                self.assertEqual(ledger.snapshot()["held_keys"], {})

    def test_external_release_all_during_hold_is_not_released_twice(self):
        executor, user32, clock, _ = make()
        clock.hooks.append((100.2, lambda: executor.release_all()))
        with fake_windows(user32):
            executor._execute_key(key("RIGHT", 0.5))
        self.assertEqual(pairs(user32), [(RIGHT, 0), (RIGHT, 2)])

    def test_stop_during_repeat_interval_sends_no_further_press(self):
        stopped = []
        executor, user32, clock, _ = make(stop_checker=lambda: bool(stopped))
        clock.hooks.append((100.1, lambda: stopped.append(1)))
        with fake_windows(user32), self.assertRaisesRegex(RuntimeError, "interrupted"):
            executor._run_key_plan(KeyPlan((), "RIGHT", 0.05, 5, 0.2))
        self.assertEqual(pairs(user32), [(RIGHT, 0), (RIGHT, 2)])


if __name__ == "__main__":
    unittest.main()
