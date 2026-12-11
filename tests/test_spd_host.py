import os
from unittest import mock
import sys
import tempfile
import time
import unittest
import re
import logging
from pathlib import Path

from ai_game_player.spd_host import SpdHost
from ai_game_player.spd_host_commands import (
    game_command,
    host_environment,
    mark_spd_built,
    spd_is_built,
    xvfb_command,
)
from ai_game_player.spd_host_config import SpdHostConfig
from ai_game_player.spd_host_display import claim_display, display_in_use
from ai_game_player.spd_host_lock import FileLock
from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind
from ai_game_player.spd_host_process import start_process_group, stop_process_group
from ai_game_player.spd_host_workspace import (
    MARKER_NAME,
    prepare_workspace,
    settings_path,
    settings_xml_text,
)

POSIX_ONLY = unittest.skipIf(os.name == "nt", "Xvfb host runs on Linux only")


def make_config(root: Path, **changes) -> SpdHostConfig:
    values = {
        "spd_root": root / "spd",
        "work_dir": root / "work",
        "seed_code": "ABC-DEF-GHI",
    }
    values.update(changes)
    return SpdHostConfig(**values)


def process_is_running(pid: int) -> bool:
    """消滅、または親に回収されないゾンビ（Z）なら、実行中ではない。"""
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        return stat.read_text(encoding="utf-8").split()[2] != "Z"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def never_in_use(display):
    return False


class FakeProcess:
    def __init__(self, name, exit_code=None):
        self.name = name
        self.pid = 1000
        self.exit_code = exit_code

    def poll(self):
        return self.exit_code


class FakeWorld:
    """起動・停止・ディスプレイ・時計の偽物。起動と停止の順序を記録する。"""

    def __init__(
        self,
        marker="READY",
        display_ok=True,
        exits=None,
        fail_start=None,
        stuck=(),
        ready_at=None,
        reported_display=None,
        xvfb_fail_times=0,
    ):
        self.marker = marker
        self.display_ok = display_ok
        self.xvfb_fail_times = xvfb_fail_times  # 最初のn回のXvfbは準備できずに終了する（別のXサーバーが番号を取った再現）
        self.xvfb_starts = 0
        self.reported_display = reported_display  # Xvfbが報告する番号を変える（別のXサーバーが番号を取った再現）
        self.exits = exits or {}
        self.fail_start = fail_start
        self.stuck = set(stuck)
        self.started = []
        self.stopped = []
        self.envs = []
        self.cwds = {}
        self.now = 0.0
        self.ready_at = ready_at  # 秒。指定すると、その時刻になるまでゲームのログに目印を出さない（初回ビルドの遅さの再現）
        self.game_log = None

    def starter(self, command, env, log_path, cwd=None, pass_fds=()):
        name = log_path.stem
        if name == self.fail_start:
            raise OSError("no such file")
        self.started.append(name)
        self.envs.append(env)
        self.cwds[name] = cwd
        if name == "xvfb":
            self.xvfb_starts += 1
            if self.xvfb_starts <= self.xvfb_fail_times:
                return FakeProcess(name, 1)
        if name == "xvfb" and pass_fds and self.display_ok:
            # 本物のXvfbは、接続を受け付ける準備ができると番号を改行つきで書く
            number = self.reported_display or command[1].lstrip(":")
            os.write(pass_fds[0], f"{number}\n".encode("ascii"))
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if name == "game":
            self.game_log = log_path
        if name == "game" and self.marker is not None and self.ready_at is None:
            log_path.write_text(f"boot\n{self.marker}\n", encoding="utf-8")
        return FakeProcess(name, self.exits.get(name))

    def stopper(self, process, grace_s):
        self.stopped.append(process.name)
        return process.name not in self.stuck

    def display_ready(self, display):
        return self.display_ok

    def clock(self):
        return self.now

    def sleeper(self, seconds):
        self.now += seconds
        if self.ready_at is not None and self.game_log and self.now >= self.ready_at:
            self.game_log.write_text(f"boot\n{self.marker}\n", encoding="utf-8")


class ConfigTest(unittest.TestCase):
    def test_defaults_are_valid_and_bad_values_are_rejected(self):
        root = Path("/tmp/x")
        make_config(root)
        bad = [
            {"display": "90"},
            {"width": 100},
            {"width": 1920, "height": 1080},
            {"height": 1080},
            {"height": "720"},
            {"seed_code": "abc-def-ghi"},
            {"seed_code": "ABCDEFGHI"},
            {"startup_timeout_s": 0},
            {"first_build_timeout_s": 0},
            {"first_build_timeout_s": 601},
            {"startup_timeout_s": 60, "first_build_timeout_s": 30},
            {"stop_grace_s": 9999},
            {"ready_marker": " "},
            {"spd_root": "relative"},
        ]
        for changes in bad:
            with self.subTest(changes=changes):
                with self.assertRaises(SpdHostFailure) as caught:
                    make_config(root, **changes)
                self.assertIs(caught.exception.kind, SpdHostFailureKind.INVALID_CONFIG)

    def test_unsupported_resolution_failure_explains_the_reason(self):
        with self.assertRaises(SpdHostFailure) as caught:
            make_config(Path("/tmp/x"), width=1920, height=1080)
        detail = caught.exception.detail
        self.assertIn("width must be 1280", detail)
        self.assertIn("height must be 720", detail)
        self.assertIn("HUD recognition", detail)

    def test_failure_detail_is_bounded(self):
        failure = SpdHostFailure(SpdHostFailureKind.START_FAILED, "x" * 5000)
        self.assertEqual(len(failure.detail), 300)


class CommandTest(unittest.TestCase):
    # {"責務": "起動コマンドと子プロセスの環境変数が設定どおりに作られることを確かめる",
    #  "処理": ["コマンドを確かめる", "環境変数を確かめる。保存先はOSの区切り文字に依らずパスの末尾要素で比べる"],
    #  "引数": [], "戻り値": []}
    def test_commands_and_environment(self):
        config = make_config(Path("/tmp/x"))
        self.assertEqual(xvfb_command(config)[:2], ("Xvfb", ":90"))
        self.assertIn("1280x720x24", xvfb_command(config))
        self.assertEqual(game_command(config)[-1], ":desktop:debug")
        base = {"PATH": "/bin", "DISPLAY": ":0"}
        env = host_environment(base, config)
        self.assertEqual(env["DISPLAY"], ":90")
        self.assertEqual(Path(env["XDG_DATA_HOME"]).parts[-2:], ("work", "data"))
        self.assertEqual(env["PATH"], "/bin")
        self.assertEqual(base["DISPLAY"], ":0")

    def test_settings_pin_the_seed_and_leave_the_tutorial(self):
        def entries(text):
            return dict(re.findall(r'<entry key="([a-z_]+)">([^<]*)</entry>', text))

        with_seed = entries(settings_xml_text(make_config(Path("/tmp/x"))))
        self.assertEqual(with_seed, {"custom_seed": "ABC-DEF-GHI", "intro": "false"})
        without_seed = entries(
            settings_xml_text(make_config(Path("/tmp/x"), seed_code=None))
        )
        self.assertEqual(without_seed, {"intro": "false"})


class WorkspaceTest(unittest.TestCase):
    def test_prepare_marks_the_directory_and_resets_the_save_data(self):
        with tempfile.TemporaryDirectory() as raw:
            config = make_config(Path(raw))
            prepare_workspace(config)
            self.assertTrue((config.work_dir / MARKER_NAME).exists())
            stale = settings_path(config).parent / "game1" / "game.dat"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"old")
            keep = config.work_dir / "logs" / "game.log"
            keep.parent.mkdir()
            keep.write_text("keep", encoding="utf-8")
            prepare_workspace(config)
            self.assertFalse(stale.exists())
            self.assertTrue(settings_path(config).exists())
            self.assertEqual(keep.read_text(encoding="utf-8"), "keep")

    def test_a_foreign_directory_is_never_touched(self):
        with tempfile.TemporaryDirectory() as raw:
            config = make_config(Path(raw))
            config.work_dir.mkdir()
            (config.work_dir / "mine.txt").write_text("precious", encoding="utf-8")
            with self.assertRaises(SpdHostFailure) as caught:
                prepare_workspace(config)
            self.assertIs(caught.exception.kind, SpdHostFailureKind.INVALID_CONFIG)
            self.assertEqual(
                (config.work_dir / "mine.txt").read_text(encoding="utf-8"), "precious"
            )
            self.assertFalse((config.work_dir / MARKER_NAME).exists())

    def test_a_file_is_not_a_work_directory(self):
        with tempfile.TemporaryDirectory() as raw:
            config = make_config(Path(raw))
            config.work_dir.write_text("file", encoding="utf-8")
            with self.assertRaises(SpdHostFailure):
                prepare_workspace(config)

    # {"責務": "作業ディレクトリ内のシンボリックリンクを辿らず拒否することを確かめる",
    #  "処理": ["各名前を外部へのリンクにする", "Windowsで権限が無くリンクを作れないsubTestだけ飛ばす", "拒否と外部が空のままであることを確かめる"],
    #  "引数": [], "戻り値": []}
    def test_symbolic_links_are_never_followed(self):
        for link_name in ("data", MARKER_NAME, "logs"):
            with self.subTest(link=link_name):
                with tempfile.TemporaryDirectory() as raw:
                    config = make_config(Path(raw))
                    outside = Path(raw) / "outside"
                    outside.mkdir()
                    config.work_dir.mkdir()
                    (config.work_dir / MARKER_NAME).write_text("x", encoding="utf-8")
                    link = config.work_dir / link_name
                    link.unlink(missing_ok=True)
                    try:
                        link.symlink_to(outside)
                    except OSError as error:
                        # 1314はWindowsのシンボリックリンク作成権限なし。他の失敗は隠さない
                        if getattr(error, "winerror", None) != 1314:
                            raise
                        self.skipTest(f"cannot create symlink: {error}")
                    with self.assertRaises(SpdHostFailure) as caught:
                        prepare_workspace(config)
                    self.assertIs(
                        caught.exception.kind, SpdHostFailureKind.INVALID_CONFIG
                    )
                    self.assertEqual(list(outside.iterdir()), [])


@POSIX_ONLY
class HostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def host(self, world, **config_changes):
        config = make_config(self.root, **config_changes)
        return SpdHost(
            config,
            base_env={"PATH": "/bin"},
            starter=world.starter,
            stopper=world.stopper,
            display_ready=world.display_ready,
            clock=world.clock,
            sleeper=world.sleeper,
            in_use=self.in_use,
            claim_dir=self.root / "claims",
        )

    in_use = staticmethod(never_in_use)

    def failure(self, host):
        with self.assertRaises(SpdHostFailure) as caught:
            host.start()
        return caught.exception.kind

    def test_unbuilt_spd_waits_for_first_build_timeout_only_for_the_game(self):
        # 未ビルドに見える時だけ、ゲームの描画待ちを first_build_timeout_s まで延ばす。目印は10秒後に出る
        slow = {
            "ready_marker": "READY",
            "startup_timeout_s": 1.0,
            "first_build_timeout_s": 30.0,
        }
        host = self.host(FakeWorld(ready_at=10.0), **slow)
        host._is_built = lambda config: False
        self.assertEqual(
            host.start().display, ":90"
        )  # 未ビルド: 30秒まで待つので間に合う
        host.stop()
        host = self.host(FakeWorld(ready_at=10.0), **slow)
        host._is_built = lambda config: True
        self.assertIs(
            self.failure(host), SpdHostFailureKind.GAME_NOT_READY
        )  # ビルド済み: 1秒で打ち切る

    def test_display_wait_ignores_first_build_timeout(self):
        world = FakeWorld(display_ok=False)
        host = self.host(world, startup_timeout_s=1.0, first_build_timeout_s=30.0)
        self.assertIs(self.failure(host), SpdHostFailureKind.DISPLAY_NOT_READY)
        self.assertLess(world.now, 5.0)  # 30秒まで待っていない

    def make_checkout(self, config, revision="a" * 40):
        git = config.spd_root / ".git"
        (git / "refs" / "heads").mkdir(parents=True)
        (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git / "refs" / "heads" / "main").write_text(revision + "\n", encoding="utf-8")
        (config.spd_root / "desktop" / "build" / "classes").mkdir(
            parents=True
        )  # 途中で失敗したビルドの出力だけがある状態
        return git / "refs" / "heads" / "main"

    def test_build_marker_is_left_only_by_a_successful_start(self):
        config = make_config(self.root)
        self.assertFalse(
            mark_spd_built(config, None)
        )  # gitのチェックアウトでなければ版が決められず、何もしない
        self.make_checkout(config)
        self.assertFalse(spd_is_built(config))
        host = self.host(
            FakeWorld(ready_at=10.0), ready_marker="READY", startup_timeout_s=1.0
        )
        self.assertIs(
            self.failure(host), SpdHostFailureKind.GAME_NOT_READY
        )  # 起動に失敗した
        self.assertFalse(spd_is_built(config))
        host = self.host(FakeWorld(), ready_marker="READY")
        host.start()
        self.assertTrue(
            spd_is_built(config)
        )  # 起動に成功して初めて「ビルド済み」になる
        host.stop()

    def test_marker_from_an_older_spd_revision_is_not_built(self):
        config = make_config(self.root)
        ref = self.make_checkout(config, "a" * 40)
        self.assertTrue(mark_spd_built(config, "a" * 40))
        self.assertTrue(spd_is_built(config))
        ref.write_text(
            "b" * 40 + "\n", encoding="utf-8"
        )  # SPDを更新した（再ビルドが要る）
        self.assertFalse(spd_is_built(config))
        # 起動中に更新された（起動前の版 a と今の版 b が違う）時は、目印を残さない
        self.assertFalse(mark_spd_built(config, "a" * 40))
        (config.spd_root / "desktop" / "build" / "spd_host_ready").write_bytes(
            b"\xff\xfe"
        )  # 不正なUTF-8
        self.assertFalse(spd_is_built(config))

    def test_detached_head_is_a_revision_and_unwritable_marker_is_not_fatal(self):
        config = make_config(self.root)
        git = config.spd_root / ".git"
        git.mkdir(parents=True)
        (git / "HEAD").write_text("c" * 40 + "\n", encoding="utf-8")
        self.assertFalse(
            mark_spd_built(config, "c" * 40)
        )  # ビルド出力のディレクトリが無く、書けない。例外にせずFalse
        (config.spd_root / "desktop" / "build").mkdir(parents=True)
        self.assertTrue(mark_spd_built(config, "c" * 40))
        self.assertTrue(spd_is_built(config))

    def test_first_build_timeout_none_keeps_the_old_behaviour(self):
        host = self.host(
            FakeWorld(ready_at=10.0), ready_marker="READY", startup_timeout_s=1.0
        )
        host._is_built = lambda config: False
        self.assertIs(self.failure(host), SpdHostFailureKind.GAME_NOT_READY)

    def test_start_launches_in_order_and_returns_the_session(self):
        world = FakeWorld()
        host = self.host(world, ready_marker="READY")
        session = host.start()
        self.assertEqual(world.started, ["xvfb", "window_manager", "game"])
        self.assertEqual(session.display, ":90")
        self.assertTrue(str(session.data_home).endswith("work/data"))
        self.assertEqual(session.game_pid, 1000)
        self.assertTrue(all(e["DISPLAY"] == ":90" for e in world.envs))
        # gradlewはSPDのチェックアウトの中で動かす。他は作業ディレクトリを指定しない
        self.assertEqual(world.cwds["game"], self.root / "spd")
        self.assertIsNone(world.cwds["xvfb"])
        host.ensure_running()
        host.stop()
        self.assertEqual(world.stopped, ["game", "window_manager", "xvfb"])

    def test_window_manager_is_optional(self):
        world = FakeWorld()
        self.host(world, use_window_manager=False, ready_marker="READY").start()
        self.assertEqual(world.started, ["xvfb", "game"])

    def test_display_that_never_opens_fails_and_leaves_nothing_running(self):
        world = FakeWorld(display_ok=False)
        kind = self.failure(self.host(world, startup_timeout_s=1.0))
        self.assertIs(kind, SpdHostFailureKind.DISPLAY_NOT_READY)
        self.assertEqual(world.started, ["xvfb"])
        self.assertEqual(world.stopped, ["xvfb"])

    def test_xvfb_reporting_another_display_is_not_taken_as_ours(self):
        # 別のXサーバーが同じ番号を取り、報告の番号が違う場合は、準備完了と認めない
        world = FakeWorld(reported_display="91")
        kind = self.failure(self.host(world, startup_timeout_s=1.0))
        self.assertIs(kind, SpdHostFailureKind.DISPLAY_NOT_READY)
        self.assertEqual(world.stopped, ["xvfb"])

    def test_auto_takes_another_free_number_when_the_first_is_taken_by_another_x_server(
        self,
    ):
        world = FakeWorld(xvfb_fail_times=1)
        host = self.host(world, display="auto", ready_marker="READY")
        # 最初のXvfbの後、別のXサーバーが:90を取る
        host._display_in_use = lambda display: (
            display == ":90" and world.xvfb_starts >= 1
        )
        session = host.start()
        try:
            self.assertEqual(session.display, ":91")
            self.assertEqual(world.started.count("xvfb"), 2)
        finally:
            host.stop()

    def test_fixed_display_that_is_not_ready_is_not_retried(self):
        world = FakeWorld(xvfb_fail_times=1)
        kind = self.failure(self.host(world, display=":90"))
        self.assertIs(kind, SpdHostFailureKind.DISPLAY_NOT_READY)
        self.assertEqual(world.started.count("xvfb"), 1)

    def test_xvfb_that_exits_is_reported_as_display_not_ready(self):
        world = FakeWorld(display_ok=False, exits={"xvfb": 1})
        self.assertIs(
            self.failure(self.host(world)), SpdHostFailureKind.DISPLAY_NOT_READY
        )

    def test_game_that_exits_before_ready_is_a_start_failure(self):
        world = FakeWorld(marker=None, exits={"game": 3})
        self.assertIs(self.failure(self.host(world)), SpdHostFailureKind.START_FAILED)
        self.assertEqual(world.stopped, ["game", "window_manager", "xvfb"])

    def test_game_without_the_ready_marker_times_out(self):
        world = FakeWorld(marker="something else")
        kind = self.failure(
            self.host(world, ready_marker="READY", startup_timeout_s=1.0)
        )
        self.assertIs(kind, SpdHostFailureKind.GAME_NOT_READY)
        self.assertEqual(world.stopped, ["game", "window_manager", "xvfb"])

    def test_missing_executable_is_a_start_failure_and_cleans_up(self):
        world = FakeWorld(fail_start="game")
        self.assertIs(self.failure(self.host(world)), SpdHostFailureKind.START_FAILED)
        self.assertEqual(world.stopped, ["window_manager", "xvfb"])

    def test_ensure_running_reports_unexpected_exit(self):
        world = FakeWorld(marker="READY")
        host = self.host(world, ready_marker="READY")
        with self.assertRaises(SpdHostFailure) as before:
            host.ensure_running()
        self.assertIs(before.exception.kind, SpdHostFailureKind.START_FAILED)
        host.start()
        host._processes[-1][1].exit_code = 9
        with self.assertRaises(SpdHostFailure) as after:
            host.ensure_running()
        self.assertIs(after.exception.kind, SpdHostFailureKind.UNEXPECTED_EXIT)
        self.assertIn("game", after.exception.detail)

    def test_stop_tries_every_process_even_if_one_will_not_exit(self):
        world = FakeWorld(marker="READY", stuck=("window_manager",))
        host = self.host(world, ready_marker="READY")
        host.start()
        with self.assertRaises(SpdHostFailure) as caught:
            host.stop()
        self.assertIs(caught.exception.kind, SpdHostFailureKind.STOP_FAILED)
        self.assertIn("window_manager", caught.exception.detail)
        self.assertEqual(world.stopped, ["game", "window_manager", "xvfb"])
        # 止まらなかったプロセスは追跡を続け、再度のstopで止め直せる。再起動はできない
        self.assertIs(self.failure(host), SpdHostFailureKind.START_FAILED)
        world.stuck = set()
        host.stop()
        self.assertEqual(world.stopped[3:], ["window_manager"])
        host.stop()
        self.assertEqual(world.stopped[3:], ["window_manager"])

    def test_second_start_is_rejected_and_context_manager_stops_on_error(self):
        world = FakeWorld(marker="READY")
        host = self.host(world, ready_marker="READY")
        host.start()
        self.assertIs(self.failure(host), SpdHostFailureKind.START_FAILED)
        host.stop()
        with self.assertRaises(RuntimeError):
            with self.host(FakeWorld(marker="READY"), ready_marker="READY"):
                raise RuntimeError("boom")

    def test_a_stale_log_marker_from_a_previous_run_is_not_a_ready_signal(self):
        world = FakeWorld(marker=None, exits={"game": 3})
        host = self.host(world, ready_marker="READY")
        log = self.root / "work" / "logs" / "game.log"
        log.parent.mkdir(parents=True)
        (self.root / "work" / MARKER_NAME).write_text("x", encoding="utf-8")
        log.write_text("old run\nREADY\n", encoding="utf-8")
        self.assertIs(self.failure(host), SpdHostFailureKind.START_FAILED)

    def test_missing_xvfb_is_a_start_failure(self):
        world = FakeWorld(fail_start="xvfb")
        self.assertIs(self.failure(self.host(world)), SpdHostFailureKind.START_FAILED)
        self.assertEqual(world.stopped, [])

    def test_ensure_running_notices_any_process_not_only_the_game(self):
        world = FakeWorld(marker="READY")
        host = self.host(world, ready_marker="READY")
        host.start()
        host._processes[1][1].exit_code = 2
        with self.assertRaises(SpdHostFailure) as caught:
            host.ensure_running()
        self.assertIn("window_manager", caught.exception.detail)


@POSIX_ONLY
class ProcessGroupTest(unittest.TestCase):
    def test_stopping_the_group_also_kills_grandchildren(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            pid_file = root / "grandchild.pid"
            script = (
                "import subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
                "print('leader up', flush=True)\n"
                "time.sleep(60)\n"
            )
            process = start_process_group(
                (sys.executable, "-c", script),
                dict(os.environ),
                root / "logs" / "p.log",
            )
            deadline = time.monotonic() + 15
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            grandchild = int(pid_file.read_text(encoding="utf-8"))
            self.assertTrue(stop_process_group(process, 2.0))
            time.sleep(0.2)
            self.assertFalse(process_is_running(grandchild))
            self.assertIn(
                "leader up", (root / "logs" / "p.log").read_text(encoding="utf-8")
            )


@POSIX_ONLY
class FileLockTest(unittest.TestCase):
    def test_second_lock_on_same_file_is_refused_until_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "a.lock"
            first, second = FileLock(path), FileLock(path)
            self.assertTrue(first.acquire())
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
            second.release()
            second.release()

    def test_fifo_and_symlink_lock_paths_are_refused_without_blocking(self):
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "fifo.lock"
            os.mkfifo(fifo)
            with self.assertRaises(OSError):
                FileLock(fifo).acquire()
            target = Path(tmp) / "target"
            target.write_text("x", encoding="utf-8")
            link = Path(tmp) / "link.lock"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                FileLock(link).acquire()


@POSIX_ONLY
class ClaimDisplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.claims = Path(self.tmp.name)

    def test_auto_skips_displays_in_use_by_other_x_servers(self):
        display, lock = claim_display(
            "auto", lambda d: d in (":90", ":91"), self.claims
        )
        self.assertEqual(display, ":92")
        lock.release()

    def test_auto_skips_displays_claimed_by_another_host(self):
        first, lock1 = claim_display("auto", lambda d: False, self.claims)
        second, lock2 = claim_display("auto", lambda d: False, self.claims)
        self.assertEqual((first, second), (":90", ":91"))
        lock1.release()
        again, lock3 = claim_display("auto", lambda d: False, self.claims)
        self.assertEqual(again, ":90")
        for lock in (lock2, lock3):
            lock.release()

    def test_zero_padded_alias_claims_the_same_display(self):
        first, lock = claim_display(":90", lambda d: False, self.claims)
        with self.assertRaises(SpdHostFailure):
            claim_display(":090", lambda d: False, self.claims)
        self.assertEqual(first, ":90")
        lock.release()
        alias, lock2 = claim_display(":090", lambda d: False, self.claims)
        self.assertEqual(alias, ":90")
        lock2.release()

    def test_fixed_display_in_use_is_refused(self):
        with self.assertRaises(SpdHostFailure) as caught:
            claim_display(":90", lambda d: True, self.claims)
        self.assertIs(caught.exception.kind, SpdHostFailureKind.DISPLAY_IN_USE)

    def test_auto_fails_when_every_display_is_taken(self):
        with self.assertRaises(SpdHostFailure) as caught:
            claim_display("auto", lambda d: True, self.claims)
        self.assertIs(caught.exception.kind, SpdHostFailureKind.DISPLAY_IN_USE)

    def test_display_in_use_sees_lock_file_and_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(display_in_use(":95", tmp, tmp))
            (Path(tmp) / ".X95-lock").write_text("1", encoding="utf-8")
            self.assertTrue(display_in_use(":95", tmp, tmp))
            (Path(tmp) / ".X95-lock").unlink()
            (Path(tmp) / "X95").write_text("", encoding="utf-8")
            self.assertTrue(display_in_use(":95", tmp, tmp))

    def test_config_accepts_auto_and_rejects_other_words(self):
        SpdHostConfig(spd_root=Path("a"), work_dir=Path("b"), display="auto")
        with self.assertRaises(SpdHostFailure):
            SpdHostConfig(spd_root=Path("a"), work_dir=Path("b"), display="automatic")


@POSIX_ONLY
class HostParallelTest(unittest.TestCase):
    """HostTestの道具を借りて、2つのSpdHostが同時に動く場合の衝突を確かめる。"""

    setUp = HostTest.setUp
    host = HostTest.host
    failure = HostTest.failure
    in_use = staticmethod(never_in_use)

    def second_host(self, world, work="work2", **changes):
        config = make_config(self.root, work_dir=self.root / work, **changes)
        return SpdHost(
            config,
            base_env={"PATH": "/bin"},
            starter=world.starter,
            stopper=world.stopper,
            display_ready=world.display_ready,
            clock=world.clock,
            sleeper=world.sleeper,
            in_use=self.in_use,
            claim_dir=self.root / "claims",
        )

    def test_two_hosts_with_auto_display_get_different_displays(self):
        world = FakeWorld()
        first = self.host(world, display="auto", ready_marker="READY")
        second = self.second_host(world, display="auto", ready_marker="READY")
        self.assertEqual(first.start().display, ":90")
        self.assertEqual(second.start().display, ":91")
        first.stop()
        second.stop()

    def test_two_hosts_on_the_same_work_dir_are_refused(self):
        world = FakeWorld()
        first = self.host(world, display="auto", ready_marker="READY")
        second = self.second_host(
            world, work="work", display="auto", ready_marker="READY"
        )
        first.start()
        self.assertIs(self.failure(second), SpdHostFailureKind.WORK_DIR_BUSY)
        self.assertEqual(world.started, ["xvfb", "window_manager", "game"])
        first.stop()
        second.start()
        second.stop()

    def test_fixed_display_taken_by_another_x_server_is_refused_before_launch(self):
        world = FakeWorld()
        self.in_use = lambda display: True
        host = self.host(world, ready_marker="READY")
        self.assertIs(self.failure(host), SpdHostFailureKind.DISPLAY_IN_USE)
        self.assertEqual(world.started, [])

    def test_failed_start_releases_the_locks(self):
        world = FakeWorld(display_ok=False)
        host = self.host(world, startup_timeout_s=1.0, display=":93")
        self.assertIs(self.failure(host), SpdHostFailureKind.DISPLAY_NOT_READY)
        display, lock = claim_display(":93", lambda d: False, self.root / "claims")
        lock.release()
        self.assertTrue(FileLock(self.root / "work.lock").acquire())

    def test_workspace_failure_releases_the_locks(self):
        world = FakeWorld()
        host = self.host(world, display=":94", ready_marker="READY")
        (self.root / "work").write_text("a file, not a directory", encoding="utf-8")
        self.assertIs(self.failure(host), SpdHostFailureKind.INVALID_CONFIG)
        self.assertTrue(FileLock(self.root / "work.lock").acquire())

    def test_restart_after_auto_looks_for_a_free_display_again(self):
        world = FakeWorld()
        host = self.host(world, display="auto", ready_marker="READY")
        self.assertEqual(host.start().display, ":90")
        host.stop()
        blocker = self.second_host(world, display=":90", ready_marker="READY")
        blocker.start()
        self.assertEqual(host.start().display, ":91")
        host.stop()
        blocker.stop()

    def test_symlinked_work_dir_shares_the_same_lock(self):
        world = FakeWorld()
        first = self.host(world, display="auto", ready_marker="READY")
        alias = self.root / "alias"
        alias.symlink_to(self.root / "work", target_is_directory=True)
        second = self.second_host(
            world, work="alias", display="auto", ready_marker="READY"
        )
        first.start()
        self.assertIs(self.failure(second), SpdHostFailureKind.WORK_DIR_BUSY)
        first.stop()

    def test_interrupt_during_start_stops_children_and_releases_locks(self):
        world = FakeWorld()
        host = self.host(world, display=":96", ready_marker="READY")

        def interrupted(game):
            raise KeyboardInterrupt

        host._wait_for_game_ready = interrupted
        with self.assertRaises(KeyboardInterrupt):
            host.start()
        self.assertEqual(world.stopped, ["game", "window_manager", "xvfb"])
        self.assertTrue(FileLock(self.root / "work.lock").acquire())

    def test_stopper_exception_is_a_survivor_not_a_crash(self):
        world = FakeWorld()
        host = self.host(world, display="auto", ready_marker="READY")
        host.start()
        host._stopper = lambda process, grace: (_ for _ in ()).throw(
            RuntimeError("boom")
        )
        with self.assertLogs("ai_game_player.spd_host", level=logging.WARNING):
            host.__exit__(None, None, None)
        self.assertFalse(FileLock(self.root / "work.lock").acquire())

    def test_auto_display_is_rejected_by_command_helpers(self):
        config = make_config(self.root, display="auto")
        with self.assertRaises(SpdHostFailure):
            xvfb_command(config)
        with self.assertRaises(SpdHostFailure):
            host_environment({}, config)

    def test_exited_xvfb_is_not_mistaken_for_a_ready_foreign_display(self):
        world = FakeWorld(exits={"xvfb": 1})
        host = self.host(world, ready_marker="READY")
        self.assertIs(self.failure(host), SpdHostFailureKind.DISPLAY_NOT_READY)

    def test_unstoppable_process_keeps_the_locks_and_exit_logs_a_warning(self):
        world = FakeWorld(stuck=("game",))
        host = self.host(world, display="auto", ready_marker="READY")
        host.start()
        with self.assertLogs("ai_game_player.spd_host", level=logging.WARNING) as logs:
            host.__exit__(None, None, None)
        self.assertIn("game", logs.output[0])
        self.assertFalse(FileLock(self.root / "work.lock").acquire())


class ClaimDirTest(unittest.TestCase):
    def test_claim_dir_is_not_under_tmp(self):
        # /tmpは掃除の対象になりうるため、目印の置き場所には使わない（#962）
        from ai_game_player.spd_host_display import default_claim_dir

        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/user/1000"}):
            self.assertEqual(
                default_claim_dir(),
                Path("/run/user/1000/ai_game_player/spd_host_claims"),
            )

    # {"責務": "XDG_RUNTIME_DIRが無い時の目印の置き場所がホーム下の.cacheになることを確かめる",
    #  "処理": ["ホームを差し替える（POSIXはHOME、WindowsはUSERPROFILE）", "実行時領域の変数を消して比べる"],
    #  "引数": [], "戻り値": []}
    def test_without_runtime_dir_it_falls_back_to_cache_under_home(self):
        from ai_game_player.spd_host_display import default_claim_dir

        home = {"HOME": "/home/alice", "USERPROFILE": "/home/alice"}
        with mock.patch.dict(os.environ, home):
            os.environ.pop("XDG_RUNTIME_DIR", None)
            self.assertEqual(
                default_claim_dir(),
                Path("/home/alice/.cache/ai_game_player/spd_host_claims"),
            )


if __name__ == "__main__":
    unittest.main()


class RealXvfbReportsItsDisplayTest(unittest.TestCase):
    """本物のXvfbが、-displayfdで番号を報告することを確かめます（Xvfbが無い環境では飛ばします）。"""

    @unittest.skipUnless(
        os.name != "nt" and __import__("shutil").which("Xvfb"), "needs Xvfb on Linux"
    )
    def test_real_xvfb_writes_its_display_number_to_the_given_fd(self):
        from ai_game_player.spd_host_display import display_in_use

        display = ":97"
        if display_in_use(display):
            self.skipTest("display :97 is already in use")
        with tempfile.TemporaryDirectory() as root:
            config = make_config(Path(root), display=display)
            read_fd, write_fd = os.pipe()
            os.set_blocking(read_fd, True)
            process = start_process_group(
                xvfb_command(config, write_fd),
                {"PATH": os.environ.get("PATH", "")},
                Path(root) / "xvfb.log",
                pass_fds=(write_fd,),
            )
            os.close(write_fd)
            try:
                line = b""
                deadline = time.monotonic() + 30
                while not line.endswith(b"\n") and time.monotonic() < deadline:
                    chunk = os.read(read_fd, 64)
                    if not chunk:
                        break
                    line += chunk
                self.assertEqual(line.decode("ascii").strip(), "97")
            finally:
                os.close(read_fd)
                stop_process_group(process, 2.0)
