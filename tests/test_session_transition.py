"""Transition Executor（Issue #386）の決定的な試験。全Adapterはfakeで、実processと実入力は使わない。"""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ai_game_player.condition_list_model import ConditionAction
from ai_game_player.event_journal import EventJournal
from ai_game_player.session_transition_executor import TransitionExecutor
from ai_game_player.session_transition_model import (
    LaunchProfile,
    ProcessRef,
    RestartBudget,
    TransitionStatus,
    WindowRef,
)

OLD = ProcessRef(10, "old")
NEW = ProcessRef(20, "new")
OLD_WINDOW = WindowRef(100, 10)
NEW_WINDOW = WindowRef(200, 20)
PROCESS_OPS = {"request_close", "wait_exit", "force_terminate", "launch"}


# {
#   "責務": "World: 全fakeを1つにまとめ、呼出し順と時刻を記録する",
#   "フィールド": {
#     "calls": "呼出し名の列",
#     "returns": "呼出し名ごとの戻り値の上書き（例外objectは送出する）",
#     "hooks": "呼出し名ごとの副作用",
#     "now": "fakeの時刻",
#     "armed": "入力を許可中か",
#     "profile": "保存済みprofile"
#   }
# }
class World:
    def __init__(self, **profile):
        self.calls = []
        self.returns = {}
        self.hooks = {}
        self.now = 0.0
        self.armed = False
        self.process = OLD
        self.window = OLD_WINDOW
        self.profile = LaunchProfile("game", **profile)
        self.records = []
        self.ended = []
        self.launched_with = None

    # {
    #   "責務": "do: 呼出しを記録して戻り値を返す",
    #   "処理": "副作用を実行し、上書きがあれば返すか送出する。",
    #   "引数": "name: 呼出し名, default: 既定の戻り値",
    #   "戻り値": "object: 戻り値"
    # }
    def do(self, name, default=True):
        self.calls.append(name)
        if name in self.hooks:
            self.hooks[name]()
        value = self.returns.get(name, default)
        if isinstance(value, BaseException):
            raise value
        return value


# {
#   "責務": "Input: InputGateのfake",
#   "フィールド": {"w": "共有する状態"}
# }
class Input:
    def __init__(self, world):
        self.w = world

    # {"責務": "disarm: 遮断を記録する", "処理": "許可を下ろす。", "引数": [], "戻り値": []}
    def disarm(self):
        self.w.do("disarm")
        self.w.armed = False

    # {"責務": "release_all: 解放を記録する", "処理": "設定値を返す。", "引数": [], "戻り値": "bool"}
    def release_all(self):
        return self.w.do("release_all")

    # {"責務": "arm: 許可を記録する", "処理": "成功時に許可を立てる。", "引数": "window: 対象", "戻り値": "bool"}
    def arm(self, window):
        ok = self.w.do("arm")
        self.w.armed = ok is True
        self.w.armed_window = window
        return ok


# {
#   "責務": "Session: SessionAdapterのfake",
#   "フィールド": {"w": "共有する状態"}
# }
class Session:
    def __init__(self, world):
        self.w = world

    # {"責務": "end: 終了を記録する", "処理": "完了扱いかを残す。", "引数": "completed: 完了か, reason: 理由", "戻り値": "bool"}
    def end(self, completed, reason):
        self.w.ended.append(completed)
        return self.w.do("end")

    # {"責務": "create: 作成を記録する", "処理": "設定値を返す。", "引数": [], "戻り値": "bool"}
    def create(self):
        return self.w.do("create")


# {
#   "責務": "Processes: ProcessAdapterのfake",
#   "フィールド": {"w": "共有する状態"}
# }
class Processes:
    def __init__(self, world):
        self.w = world

    # {"責務": "current: 対象を返す", "処理": "状態を返す。", "引数": "profile: 対象", "戻り値": "ProcessRef"}
    def current(self, profile):
        return self.w.do("current", self.w.process)

    # {"責務": "is_running: 動作中を返す", "処理": "設定値を返す。", "引数": "process: 対象", "戻り値": "bool"}
    def is_running(self, process):
        return self.w.do("is_running")

    # {"責務": "verify: 同一性を返す", "処理": "設定値を返す。", "引数": "profile: 対象, process: 対象", "戻り値": "bool"}
    def verify(self, profile, process):
        return self.w.do("verify_process")

    # {"責務": "request_close: 要求を記録する", "処理": "記録のみ。", "引数": "process: 対象", "戻り値": []}
    def request_close(self, process):
        self.w.do("request_close")

    # {"責務": "wait_exit: 終了を返す", "処理": "待ち時間を残す。", "引数": "process: 対象, timeout: 上限", "戻り値": "bool"}
    def wait_exit(self, process, timeout):
        self.w.wait_timeout = timeout
        return self.w.do("wait_exit")

    # {"責務": "force_terminate: 強制終了を記録する", "処理": "記録のみ。", "引数": "process: 対象", "戻り値": []}
    def force_terminate(self, process):
        self.w.do("force_terminate")

    # {"責務": "launch: 起動を記録する", "処理": "対象を新しい起動へ替える。", "引数": "profile: 対象, timeout: 上限", "戻り値": "ProcessRef"}
    def launch(self, profile, timeout):
        self.w.launched_with = profile
        result = self.w.do("launch", NEW)
        if result == NEW:
            self.w.process, self.w.window = NEW, NEW_WINDOW
        return result


# {
#   "責務": "Windows: WindowAdapterのfake",
#   "フィールド": {"w": "共有する状態"}
# }
class Windows:
    def __init__(self, world):
        self.w = world

    # {"責務": "current: 選択中を返す", "処理": "状態を返す。", "引数": "profile: 対象", "戻り値": "WindowRef"}
    def current(self, profile):
        return self.w.do("current_window", self.w.window)

    # {"責務": "acquire: 再取得を返す", "処理": "状態を返す。", "引数": "profile: 対象, process: 対象, timeout: 上限", "戻り値": "WindowRef"}
    def acquire(self, profile, process, timeout):
        return self.w.do("acquire", self.w.window)

    # {"責務": "verify: 同一性を返す", "処理": "設定値を返す。", "引数": "profile: 対象, process: 対象, window: 対象", "戻り値": "bool"}
    def verify(self, profile, process, window):
        return self.w.do("verify_window")


# {
#   "責務": "Store: LaunchProfileStoreとJournalのfake",
#   "フィールド": {"w": "共有する状態"}
# }
class Store:
    def __init__(self, world):
        self.w = world

    # {"責務": "load: profileを返す", "処理": "識別子を残す。", "引数": "profile_id: 識別子", "戻り値": "LaunchProfile"}
    def load(self, profile_id):
        return self.w.do("load", self.w.profile)

    # {"責務": "append: 記録する", "処理": "列へ足す。", "引数": "event_type: 種類, fields: 内容", "戻り値": []}
    def append(self, event_type, **fields):
        if "journal" in self.w.returns:
            raise self.w.returns["journal"]
        self.w.records.append((event_type, fields))


# {
#   "責務": "build: fakeを接続したExecutorを作る",
#   "処理": "共有状態とfakeの時計を渡す。",
#   "引数": "world: 共有状態, budget: 予算, journal: 記録先の差替え",
#   "戻り値": "TransitionExecutor: 試験対象"
# }
def build(world, budget=None, journal=None):
    return TransitionExecutor(
        profile_id="game",
        profiles=Store(world),
        input_gate=Input(world),
        session=Session(world),
        processes=Processes(world),
        windows=Windows(world),
        journal=journal or Store(world),
        budget=budget,
        clock=lambda: world.now,
    )


# {
#   "責務": "TransitionExecutorTest: 遷移の順序と安全条件をfakeで確認する",
#   "フィールド": "なし"
# }
class TransitionExecutorTest(unittest.TestCase):
    # {"責務": "assert_blocked: 失敗後に入力が遮断されprocess操作が無いことを確認する", "処理": "状態を照合する。", "引数": "world: 共有状態, result: 結果, reason: 理由", "戻り値": []}
    def assert_blocked(self, world, result, reason):
        self.assertEqual(TransitionStatus.FAILED_SAFE, result.status)
        self.assertEqual(reason, result.reason)
        self.assertFalse(result.input_armed)
        self.assertFalse(world.armed)

    def test_complete_and_stop_are_distinct(self):
        for action, status, completed in (
            (ConditionAction.COMPLETE, TransitionStatus.COMPLETED, True),
            (ConditionAction.STOP, TransitionStatus.STOPPED, False),
        ):
            world = World()
            result = build(world).execute(action, "done")
            self.assertEqual(status, result.status)
            self.assertEqual([completed], world.ended)
            self.assertEqual(["disarm", "release_all", "end"], world.calls)

    def test_restart_session_keeps_process(self):
        world = World()
        result = build(world).execute(ConditionAction.RESTART_SESSION, "r")
        self.assertEqual(TransitionStatus.RESTARTED, result.status)
        self.assertTrue(result.input_armed)
        self.assertEqual(OLD_WINDOW, world.armed_window)
        self.assertFalse(PROCESS_OPS & set(world.calls))
        self.assertEqual("arm", world.calls[-1])

    def test_restart_app_order_and_reacquire(self):
        world = World()
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assertEqual(TransitionStatus.RESTARTED, result.status)
        order = [
            "disarm",
            "release_all",
            "end",
            "request_close",
            "wait_exit",
            "launch",
            "acquire",
            "create",
            "arm",
        ]
        self.assertEqual(order, [name for name in world.calls if name in order])
        self.assertEqual(NEW_WINDOW, world.armed_window)
        self.assertIs(world.profile, world.launched_with)

    def test_release_or_cleanup_failure_blocks_process_operations(self):
        cases = (
            ("release_all", False, "input_release_failed"),
            ("release_all", RuntimeError("x"), "input_release_failed"),
            ("disarm", RuntimeError("x"), "input_disarm_failed"),
            ("end", False, "session_cleanup_failed"),
            ("end", RuntimeError("x"), "session_cleanup_failed"),
        )
        for name, value, reason in cases:
            for action in ConditionAction:
                with self.subTest(name=name, action=action):
                    world = World()
                    world.returns[name] = value
                    result = build(world).execute(action, "r")
                    self.assert_blocked(world, result, reason)
                    self.assertFalse(PROCESS_OPS & set(world.calls))
                    self.assertNotIn("create", world.calls)
                    self.assertIn("end", world.calls)
        world = World()
        world.returns["release_all"] = False
        build(world).execute(ConditionAction.COMPLETE, "r")
        self.assertEqual([False], world.ended)

    def test_request_takes_only_enum_and_identifier(self):
        for action, rule_id in (
            ("RESTART_APP", "r"),
            (ConditionAction.RESTART_APP, "C:/evil.exe --x"),
            (ConditionAction.RESTART_APP, None),
        ):
            world = World()
            result = build(world).execute(action, rule_id)
            self.assertEqual(TransitionStatus.REJECTED, result.status)
            self.assertEqual([], world.calls)
        world = World()
        self.assertEqual(
            TransitionStatus.NO_ACTION, build(world).execute(None, None).status
        )
        self.assertEqual([], world.calls)

    def test_unsaved_or_mismatched_profile_is_refused(self):
        for value in (None, LaunchProfile("other"), "game"):
            world = World()
            world.returns["load"] = value
            result = build(world).execute(ConditionAction.RESTART_APP, "r")
            self.assert_blocked(world, result, "launch_profile_unavailable")
            self.assertFalse(PROCESS_OPS & set(world.calls))

    def test_graceful_timeout_without_fallback_does_not_relaunch(self):
        world = World()
        world.returns["wait_exit"] = False
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "graceful_close_timeout")
        self.assertNotIn("force_terminate", world.calls)
        self.assertNotIn("launch", world.calls)

    def test_configured_force_fallback(self):
        world = World(allow_force_terminate=True)
        answers = iter((False, True))
        world.hooks["wait_exit"] = lambda: world.returns.update(wait_exit=next(answers))
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assertEqual(TransitionStatus.RESTARTED, result.status)
        self.assertLess(
            world.calls.index("force_terminate"), world.calls.index("launch")
        )

        world = World(allow_force_terminate=True)
        world.returns["wait_exit"] = False
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "force_terminate_failed")
        self.assertNotIn("launch", world.calls)

    def test_identity_is_rechecked_before_force(self):
        world = World(allow_force_terminate=True)
        world.returns["wait_exit"] = False
        world.hooks["wait_exit"] = lambda: world.returns.update(verify_process=False)
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "target_identity_mismatch")
        self.assertNotIn("force_terminate", world.calls)

    def test_foreign_process_is_not_closed(self):
        world = World()
        world.returns["verify_process"] = False
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "target_identity_mismatch")
        self.assertFalse(PROCESS_OPS & set(world.calls))

    def test_exited_process_is_only_relaunched(self):
        world = World()
        answers = iter((False,))
        world.hooks["is_running"] = lambda: world.returns.update(
            is_running=next(answers, True)
        )
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assertEqual(TransitionStatus.RESTARTED, result.status)
        self.assertNotIn("request_close", world.calls)
        self.assertIn("launch", world.calls)

    def test_failed_verification_never_arms(self):
        for action in (ConditionAction.RESTART_APP, ConditionAction.RESTART_SESSION):
            with self.subTest(action=action):
                world = World()
                # Session作成後の再検証だけを失敗させる。
                world.hooks["create"] = lambda: world.returns.update(
                    verify_window=False
                )
                result = build(world).execute(action, "r")
                self.assert_blocked(world, result, "target_verification_failed")
                self.assertNotIn("arm", world.calls)
                self.assertEqual("end", world.calls[-1])
                self.assertEqual(2, len(world.ended))

    def test_adapter_failures_stop_safely(self):
        for name, value, reason in (
            ("launch", None, "launch_failed"),
            ("launch", OSError("C:/secret/game.exe"), "adapter_error_launch"),
            ("acquire", None, "window_not_found"),
            ("is_running", None, "process_state_unknown"),
            ("create", False, "session_create_failed"),
            ("arm", False, "input_arm_failed"),
        ):
            with self.subTest(name=name, value=value):
                world = World()
                world.returns[name] = value
                executor = build(world)
                result = executor.execute(ConditionAction.RESTART_APP, "r")
                self.assert_blocked(world, result, reason)
                self.assertTrue(executor.halted)
                self.assertNotIn("secret", repr(world.records))

    def test_failure_halts_until_user_reset(self):
        world = World()
        world.returns["launch"] = None
        executor = build(world)
        executor.execute(ConditionAction.RESTART_APP, "r")
        world.calls.clear()
        world.returns.clear()
        result = executor.execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "restart_halted")
        self.assertFalse(PROCESS_OPS & set(world.calls))
        self.assertTrue(executor.reset())
        self.assertEqual(
            TransitionStatus.RESTARTED,
            executor.execute(ConditionAction.RESTART_SESSION, "r").status,
        )

    def test_window_and_total_budget(self):
        world = World()
        executor = build(world, RestartBudget(2, 100.0, 3))
        for expected in ("restarted", "restarted", "restart_budget_exhausted"):
            result = executor.execute(ConditionAction.RESTART_SESSION, "r")
            self.assertEqual(expected, result.reason)
        self.assertFalse(world.armed)
        executor.reset()
        world.now = 200.0
        result = executor.execute(ConditionAction.RESTART_SESSION, "r")
        self.assertEqual("restarted", result.reason)
        world.now = 400.0
        world.calls.clear()
        result = executor.execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "restart_budget_exhausted")
        self.assertFalse(PROCESS_OPS & set(world.calls))

    def test_overall_deadline(self):
        world = World(restart_timeout_seconds=20.0, close_timeout_seconds=50.0)
        world.hooks["wait_exit"] = lambda: setattr(world, "now", 25.0)
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "restart_timeout")
        self.assertEqual(20.0, world.wait_timeout)
        self.assertNotIn("launch", world.calls)

    def test_cancel_during_restart_never_arms(self):
        for point in ("wait_exit", "launch", "create", "verify_window"):
            with self.subTest(point=point):
                world = World()
                executor = build(world)
                world.hooks[point] = executor.cancel
                result = executor.execute(ConditionAction.RESTART_APP, "r")
                self.assertEqual(TransitionStatus.STOPPED, result.status)
                self.assertEqual("cancelled", result.reason)
                self.assertNotIn("arm", world.calls)

    def test_reentry_is_refused(self):
        world = World()
        executor = build(world)
        inner = []
        world.hooks["launch"] = lambda: inner.append(
            (executor.execute(ConditionAction.STOP, "s"), executor.reset())
        )
        executor.execute(ConditionAction.RESTART_APP, "r")
        self.assertEqual("busy", inner[0][0].reason)
        self.assertFalse(inner[0][1])

    def test_base_exception_propagates_and_halts(self):
        world = World()
        world.returns["launch"] = KeyboardInterrupt()
        executor = build(world)
        with self.assertRaises(KeyboardInterrupt):
            executor.execute(ConditionAction.RESTART_APP, "r")
        self.assertTrue(executor.halted)
        self.assertFalse(world.armed)

    def test_interrupt_during_failure_handling_halts(self):
        world = World()
        executor = build(world)
        # 停止要求の後始末は失敗状態にしないため、割込みだけが失敗状態の理由になる。
        answers = iter((True, KeyboardInterrupt()))
        world.hooks["end"] = lambda: world.returns.update(end=next(answers))
        world.hooks["create"] = executor.cancel
        with self.assertRaises(KeyboardInterrupt):
            executor.execute(ConditionAction.RESTART_SESSION, "r")
        self.assertTrue(executor.halted)
        self.assertFalse(world.armed)

    def test_interrupt_at_first_record_disarms(self):
        world = World()
        executor = build(world)
        executor.execute(ConditionAction.RESTART_SESSION, "r")
        self.assertTrue(world.armed)
        world.returns["journal"] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            executor.execute(ConditionAction.STOP, "s")
        self.assertTrue(executor.halted)
        self.assertFalse(world.armed)

    def test_interrupt_after_create_ends_new_session(self):
        for cleanup in (True, SystemExit()):
            with self.subTest(cleanup=cleanup):
                world = World()

                def interrupt(world=world, cleanup=cleanup):
                    world.returns.update(verify_window=KeyboardInterrupt(), end=cleanup)

                world.hooks["create"] = interrupt
                executor = build(world)
                with self.assertRaises(KeyboardInterrupt):
                    executor.execute(ConditionAction.RESTART_SESSION, "r")
                self.assertEqual("end", world.calls[-1])
                self.assertEqual(2, len(world.ended))
                self.assertTrue(executor.halted)
                self.assertFalse(world.armed)

    def test_deadline_after_arm_blocks_and_ends_session(self):
        world = World(restart_timeout_seconds=20.0)
        world.hooks["arm"] = lambda: setattr(world, "now", 21.0)
        result = build(world).execute(ConditionAction.RESTART_SESSION, "r")
        self.assert_blocked(world, result, "restart_timeout")
        self.assertEqual("end", world.calls[-1])

    def test_deadline_after_identity_recheck_skips_force(self):
        world = World(restart_timeout_seconds=20.0, allow_force_terminate=True)
        world.returns["wait_exit"] = False
        world.hooks["wait_exit"] = lambda: world.hooks.update(
            verify_process=lambda: setattr(world, "now", 21.0)
        )
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "restart_timeout")
        self.assertNotIn("force_terminate", world.calls)

    def test_unconfirmed_disarm_is_reported_and_recorded(self):
        world = World()
        world.returns["arm"] = RuntimeError("x")
        world.hooks["arm"] = lambda: world.returns.update(disarm=RuntimeError("x"))
        result = build(world).execute(ConditionAction.RESTART_SESSION, "r")
        self.assertEqual(TransitionStatus.FAILED_SAFE, result.status)
        self.assertEqual("input_disarm_failed", result.reason)
        records = [fields["payload"] for _, fields in world.records]
        self.assertIn(
            ("disarm", "adapter_error_arm_input"),
            [(item["phase"], item["reason"]) for item in records],
        )
        self.assertEqual("input_disarm_failed", records[-1]["reason"])
        self.assertEqual("end", world.calls[-1])

    def test_journal_failure_blocks_restart_but_not_release(self):
        world = World()
        world.returns["journal"] = RuntimeError("full")
        result = build(world).execute(ConditionAction.RESTART_APP, "r")
        self.assert_blocked(world, result, "journal_unavailable")
        self.assertFalse(result.journal_ok)
        self.assertIn("release_all", world.calls)
        self.assertFalse(PROCESS_OPS & set(world.calls))

    def test_real_event_journal_records_rule_and_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.sqlite3"
            journal = EventJournal(path, session_id="s")
            try:
                build(World(), journal=journal).execute(
                    ConditionAction.RESTART_APP, "rule_a"
                )
            finally:
                journal.close()
            with closing(sqlite3.connect(path)) as connection:
                rows = connection.execute(
                    "SELECT envelope_json FROM events ORDER BY sequence"
                ).fetchall()
        events = [json.loads(row[0]) for row in rows]
        phases = [event["payload"]["phase"] for event in events]
        self.assertEqual("requested", phases[0])
        self.assertEqual("finished", phases[-1])
        self.assertIn("launch", phases)
        self.assertEqual({"rule_a"}, {event["payload"]["rule_id"] for event in events})
        self.assertEqual(1, len({event["correlation_id"] for event in events}))

    def test_profile_rejects_invalid_values(self):
        for arguments in (
            {"profile_id": "C:/x"},
            {"profile_id": "a", "launch_timeout_seconds": float("inf")},
            {"profile_id": "a", "close_timeout_seconds": 0},
            {"profile_id": "a", "allow_force_terminate": 1},
        ):
            with self.assertRaises(ValueError):
                LaunchProfile(**arguments)


if __name__ == "__main__":
    unittest.main()
