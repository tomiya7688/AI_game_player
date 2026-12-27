"""自己入力の印と入力起源の分類を、実入力もhookも使わずfakeで確かめる（Issue #557）。"""

from __future__ import annotations

import ctypes
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_game_player import fail_safe_runtime, safety_guard, windows_input
from ai_game_player.input_origin import (
    LLKHF_INJECTED,
    LLKHF_LOWER_IL_INJECTED,
    SELF_INPUT_MARKER,
    SENT_KEY_WINDOW_SECONDS,
    InputOrigin,
    SentKeyRecord,
    classify_keyboard_event,
    stop_hotkey_should_stop,
)

VK_F12 = 0x7B
VK_ESCAPE = 0x1B


# {
#   "責務": "_RecordingUser32: 送信の呼出しを引数ごと記録し、実OSへは何も送らないfake",
#   "フィールド": ["calls: (API名, 引数の列)"]
# }
class _RecordingUser32:
    # {
    #   "責務": "__init__: 空の記録を作る",
    #   "処理": "callsを初期化する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    # {
    #   "責務": "keybd_event: キー送信を記録する",
    #   "処理": "引数を保存する",
    #   "引数": ["args: APIへ渡された値"],
    #   "戻り値": []
    # }
    def keybd_event(self, *args: object) -> None:
        self.calls.append(("keybd_event", args))

    # {
    #   "責務": "mouse_event: マウス送信を記録する",
    #   "処理": "引数を保存する",
    #   "引数": ["args: APIへ渡された値"],
    #   "戻り値": []
    # }
    def mouse_event(self, *args: object) -> None:
        self.calls.append(("mouse_event", args))

    # {
    #   "責務": "PostMessageW: window message送信を記録する",
    #   "処理": "引数を保存して成功を返す",
    #   "引数": ["args: APIへ渡された値"],
    #   "戻り値": "int: 成功値"
    # }
    def PostMessageW(self, *args: object) -> int:
        self.calls.append(("PostMessageW", args))
        return 1


# {
#   "責務": "_extra_value: fakeが受けた第4・5引数の整数値を取り出す",
#   "処理": "c_size_tなら中身を返す",
#   "引数": ["value: APIへ渡された値"],
#   "戻り値": "int: dwExtraInfoの値"
# }
def _extra_value(value: object) -> int:
    return value.value if isinstance(value, ctypes.c_size_t) else int(value)  # type: ignore[call-overload]


# {
#   "責務": "ClassificationTests: 起源の分類と停止方針を検証する",
#   "フィールド": []
# }
class ClassificationTests(unittest.TestCase):
    # {
    #   "責務": "test_classification_table: 物理・自己・他者・偽装・不明の各組合せを確かめる",
    #   "処理": "表の各行を分類し、停止するかも比べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_classification_table(self):
        marker = SELF_INPUT_MARKER
        physical, own = InputOrigin.USER_PHYSICAL, InputOrigin.SELF_INJECTED
        other, unknown = InputOrigin.OTHER_INJECTED, InputOrigin.UNKNOWN
        lower = LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED
        rows = (
            (0, 0, False, physical),
            # AIが直近に同じキーを送っていても、物理入力は物理と判定する。
            (0, 0, True, physical),
            (LLKHF_INJECTED, marker, True, own),
            (LLKHF_INJECTED, 0, True, other),
            (LLKHF_INJECTED, marker + 1, True, other),
            (lower, marker, True, other),
            (LLKHF_LOWER_IL_INJECTED, marker, True, other),
            # 印の偽装: 自分が送っていない、または注入flagと矛盾する。
            (LLKHF_INJECTED, marker, False, unknown),
            (0, marker, True, unknown),
            (None, marker, True, unknown),
            (LLKHF_INJECTED, None, True, unknown),
            (True, marker, True, unknown),
            (-1, marker, True, unknown),
            (LLKHF_INJECTED, -1, True, unknown),
        )
        for flags, extra, sent, expected in rows:
            with self.subTest(flags=flags, extra=extra, sent=sent):
                origin = classify_keyboard_event(flags, extra, recently_sent=sent)
                self.assertIs(origin, expected)
                self.assertIs(stop_hotkey_should_stop(origin), expected is not own)

    # {
    #   "責務": "test_sent_record_expires: 送信記録が対象キーと有効期間内だけ有効なことを確かめる",
    #   "処理": "偽の時計を進めて照会する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_sent_record_expires(self):
        now = [10.0]
        record = SentKeyRecord(clock=lambda: now[0])
        self.assertFalse(record.recently_sent(VK_F12))
        record.note(VK_F12)
        self.assertTrue(record.recently_sent(VK_F12))
        self.assertFalse(record.recently_sent(VK_ESCAPE))
        now[0] += SENT_KEY_WINDOW_SECONDS + 0.001
        self.assertFalse(record.recently_sent(VK_F12))

    # {
    #   "責務": "test_marker_is_safe_constant: 印が非0の32bit正値で、ペン・タッチ署名帯でないことを確かめる",
    #   "処理": "値の範囲を比べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_marker_is_safe_constant(self):
        self.assertGreater(SELF_INPUT_MARKER, 0)
        self.assertLessEqual(SELF_INPUT_MARKER, 0x7FFFFFFF)
        self.assertNotEqual(SELF_INPUT_MARKER & 0xFFFFFF00, 0xFF515700)


# {
#   "責務": "MarkedDispatchTests: 全てのグローバル送信経路が印を付け、message経路は全体入力を使わないことを検証する",
#   "フィールド": ["user32: 送信を記録するfake", "sent: このtestだけの送信記録"]
# }
class MarkedDispatchTests(unittest.TestCase):
    # {
    #   "責務": "setUp: fake user32と送信記録を差し替える",
    #   "処理": "windows_inputとfail_safe_runtimeの参照先をfakeにする",
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        self.user32 = _RecordingUser32()
        self.sent = SentKeyRecord()
        fake_ctypes = SimpleNamespace(
            windll=SimpleNamespace(user32=self.user32), c_size_t=ctypes.c_size_t
        )
        for target, name, value in (
            (windows_input, "_user32_with_prototypes", lambda: self.user32),
            (windows_input, "SENT_KEYS", self.sent),
            (fail_safe_runtime, "SENT_KEYS", self.sent),
            (fail_safe_runtime, "ctypes", fake_ctypes),
            (fail_safe_runtime, "os", SimpleNamespace(name="nt")),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # {
    #   "責務": "test_ai_f12_is_recognized_as_own_input: AIが送るF12とESCは自己入力、同じキーの物理入力は停止と判定する",
    #   "処理": "executorが実際に渡した印と送信記録を分類へ通す",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_ai_f12_is_recognized_as_own_input(self):
        executor = windows_input.WindowsInputExecutor()
        for virtual_key in (VK_F12, VK_ESCAPE):
            self.user32.calls.clear()
            executor._key_down(virtual_key)
            executor._key_up(virtual_key)
            self.assertEqual(len(self.user32.calls), 2)
            for _api, args in self.user32.calls:
                origin = classify_keyboard_event(
                    LLKHF_INJECTED,
                    _extra_value(args[3]),
                    recently_sent=self.sent.recently_sent(virtual_key),
                )
                self.assertIs(origin, InputOrigin.SELF_INJECTED)
                self.assertFalse(stop_hotkey_should_stop(origin))
            physical = classify_keyboard_event(
                0, 0, recently_sent=self.sent.recently_sent(virtual_key)
            )
            self.assertTrue(stop_hotkey_should_stop(physical))

    # {
    #   "責務": "test_mouse_and_fail_safe_release_are_marked: マウス送信と緊急解放にも印が付くことを確かめる",
    #   "処理": "executorのマウス操作とfail-safeの解放関数を呼び、最後の引数を比べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mouse_and_fail_safe_release_are_marked(self):
        executor = windows_input.WindowsInputExecutor()
        executor._mouse_down("left")
        executor._mouse_up("left")
        fail_safe_runtime._release_key_os(VK_F12, "mouse", 0)
        fail_safe_runtime._release_mouse_os("left", "mouse", 0)
        self.assertEqual(
            [_extra_value(args[-1]) for _api, args in self.user32.calls],
            [SELF_INPUT_MARKER] * 4,
        )
        self.assertTrue(self.sent.recently_sent(VK_F12))

    # {
    #   "責務": "test_window_message_uses_no_global_input: window_message方式のF12が全体の入力APIを使わないことを確かめる",
    #   "処理": "押下・解放の呼出し先と送信記録を調べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_window_message_uses_no_global_input(self):
        executor = windows_input.WindowsInputExecutor(123, "window_message")
        executor._key_down(VK_F12)
        executor._key_up(VK_F12)
        self.assertEqual(
            [api for api, _args in self.user32.calls], ["PostMessageW"] * 2
        )
        self.assertFalse(self.sent.recently_sent(VK_F12))


# {
#   "責務": "StopKeyBoundaryTests: hook未配線の間はF12のdenyを維持し、現行monitorがESCを監視しないことを検証する",
#   "フィールド": []
# }
class StopKeyBoundaryTests(unittest.TestCase):
    # {
    #   "責務": "test_f12_stays_denied_until_monitor_can_tell_origin: 現行のF12監視は起源を見ないためF12のdenyが残ることを確かめる",
    #   "処理": "監視が参照するキーと、拒否一覧を調べる",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_f12_stays_denied_until_monitor_can_tell_origin(self):
        polled: list[int] = []
        user32 = SimpleNamespace(
            GetAsyncKeyState=lambda key: polled.append(key) or 0x8000
        )
        with (
            patch.object(safety_guard, "os", SimpleNamespace(name="nt")),
            patch.object(
                safety_guard,
                "ctypes",
                SimpleNamespace(windll=SimpleNamespace(user32=user32)),
            ),
        ):
            self.assertTrue(safety_guard.EmergencyStopMonitor._windows_f12_pressed())
        # 監視はF12の非同期キー状態だけを見るので、ESCは対象外で、F12は起源を区別できない。
        self.assertEqual(polled, [VK_F12])
        self.assertIn("F12", safety_guard.SafetyGuard.DENIED_KEY_LABELS)
        self.assertNotIn("ESC", safety_guard.SafetyGuard.DENIED_KEY_LABELS)


if __name__ == "__main__":
    unittest.main()
