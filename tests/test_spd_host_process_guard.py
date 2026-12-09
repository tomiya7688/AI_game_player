"""プロセスグループの番人（#962）の試験。実際のプロセスを起動するので、Linuxでだけ動かす。"""

import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from ai_game_player import spd_host_process
from ai_game_player.spd_host_process import (
    _GUARDS,
    group_has_live_members,
    start_process_group,
    stop_process_group,
)

SRC = Path(__file__).resolve().parent.parent / "src"
# 持ち主のふりをする子プロセス。グループを起動し、そのpidを出した後で、自分をSIGKILLで殺す（正常な停止を経ない死）。
OWNER = """
import os, signal, sys
from pathlib import Path
from ai_game_player.spd_host_process import start_process_group
p = start_process_group(["sh", "-c", "sleep 300 & sleep 300"], {"PATH": os.environ["PATH"]}, Path(sys.argv[1]))
print(p.pid, flush=True)
os.kill(os.getpid(), signal.SIGKILL)
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only")
class ProcessGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name) / "log.txt"
        self.pgids = []

    def tearDown(self):
        for pgid in self.pgids:  # 試験が失敗しても、残った子を止める
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        self.tmp.cleanup()

    def wait_until(self, condition, timeout_s=10.0):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.05)
        return condition()

    def test_stop_leaves_no_live_member_of_the_group(self):
        process = start_process_group(
            ["sh", "-c", "sleep 300 & sleep 300"],
            {"PATH": os.environ["PATH"]},
            self.log,
        )
        self.pgids.append(process.pid)
        self.assertTrue(self.wait_until(lambda: group_has_live_members(process.pid)))
        self.assertTrue(stop_process_group(process, grace_s=0.5))
        self.assertFalse(group_has_live_members(process.pid))
        self.assertNotIn(process, _GUARDS)  # 正常に止まったら番人も終わらせている

    def test_leader_exited_but_grandchild_alive_is_not_reported_stopped_until_gone(
        self,
    ):
        process = start_process_group(
            ["sh", "-c", "sleep 300 & exit 0"], {"PATH": os.environ["PATH"]}, self.log
        )
        self.pgids.append(process.pid)
        self.assertTrue(
            self.wait_until(lambda: process.poll() is not None)
        )  # リーダーだけ先に終わる
        self.assertTrue(
            group_has_live_members(process.pid)
        )  # 孫のsleepがまだ動いている
        self.assertTrue(stop_process_group(process, grace_s=0.5))
        self.assertFalse(group_has_live_members(process.pid))

    def test_normal_stop_ends_the_watchdog_without_killing(self):
        process = start_process_group(
            ["sh", "-c", "sleep 300"], {"PATH": os.environ["PATH"]}, self.log
        )
        self.pgids.append(process.pid)
        guard = _GUARDS[process]
        self.assertTrue(stop_process_group(process, grace_s=0.5))
        self.assertEqual(
            guard.wait(timeout=5), 0
        )  # 「b」で正常に終わった（SIGKILLで殺されていない）

    def test_a_child_that_ignores_sigterm_is_killed_after_the_grace(self):
        process = start_process_group(
            ["sh", "-c", "trap '' TERM; sleep 300"],
            {"PATH": os.environ["PATH"]},
            self.log,
        )
        self.pgids.append(process.pid)
        self.assertTrue(self.wait_until(lambda: group_has_live_members(process.pid)))
        self.assertTrue(stop_process_group(process, grace_s=0.2))
        self.assertFalse(group_has_live_members(process.pid))

    def test_failed_watchdog_start_stops_the_group_it_was_about_to_guard(self):
        seen = []

        def fail_after_recording(pgid):
            seen.append(pgid)  # 番人が守るはずだったグループ
            raise OSError("no watchdog")

        with mock.patch.object(
            spd_host_process, "_start_watchdog", side_effect=fail_after_recording
        ):
            with self.assertRaises(OSError):
                start_process_group(
                    ["sh", "-c", "sleep 300"], {"PATH": os.environ["PATH"]}, self.log
                )
        self.pgids.append(seen[0])
        self.assertTrue(self.wait_until(lambda: not group_has_live_members(seen[0])))

    def test_owner_death_takes_its_process_group_down(self):
        owner = subprocess.Popen(
            [sys.executable, "-c", OWNER, str(self.log)],
            stdout=subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "PYTHONPATH": str(SRC)},
            text=True,
        )
        pgid = int(owner.stdout.readline())

        self.pgids.append(pgid)
        self.assertTrue(self.wait_until(lambda: group_has_live_members(pgid)))
        owner.stdout.close()
        owner.wait(timeout=10)  # 持ち主は正常な停止を経ずに死んだ
        self.assertTrue(
            self.wait_until(lambda: not group_has_live_members(pgid)),
            "番人がグループを止めなかった",
        )


if __name__ == "__main__":
    unittest.main()
