import errno
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player.cross_process_lock import cross_process_file_lock


# {
#   "責務": "テスト終了時に削除される一時ディレクトリを作る",
#   "処理": "TemporaryDirectoryを作り、後始末をunittestのaddCleanupへ登録する",
#   "引数": ["case: 後始末を登録するunittest.TestCase"],
#   "戻り値": ["str: 一時ディレクトリのパス"]
# }
def make_temp_dir(case):
    directory = tempfile.TemporaryDirectory()
    case.addCleanup(directory.cleanup)
    return directory.name


# 子プロセスで排他ロックを保持し、ready行を出してから標準入力が閉じられるまで待つ。
CHILD_SCRIPT = (
    "import json, sys\n"
    "sys.path[:0] = json.loads(sys.argv[2])\n"
    "from pathlib import Path\n"
    "from ai_game_player.cross_process_lock import cross_process_file_lock\n"
    "with cross_process_file_lock(Path(sys.argv[1]), timeout_seconds=10):\n"
    "    print('ready', flush=True)\n"
    "    sys.stdin.readline()\n"
)


# {
#   "責務": "別プロセスに同じロックファイルを保持させ、取得完了を親へ知らせる",
#   "処理": "子プロセスを起動し、ready行を読むまで待つ。標準入力を閉じると子が解放して終了する",
#   "引数": ["path: ロックファイル", "戻り値の前提: 子はCHILD_SCRIPTを実行する"],
#   "戻り値": ["subprocess.Popen: ロックを保持中の子プロセス"]
# }
def start_lock_holder(path: Path) -> subprocess.Popen[str]:
    holder = subprocess.Popen(
        [sys.executable, "-c", CHILD_SCRIPT, str(path), json.dumps(sys.path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    if holder.stdout is None:
        raise RuntimeError("holder stdout is not piped")
    if holder.stdout.readline().strip() != "ready":
        holder.kill()
        raise RuntimeError("lock holder did not report ready")
    return holder


class TestCrossProcessFileLock(unittest.TestCase):
    def test_rejects_non_positive_timing(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        for kwargs in (
            {"timeout_seconds": 0},
            {"poll_seconds": 0},
            {"timeout_seconds": -1.0},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    with cross_process_file_lock(path, **kwargs):
                        pass

    def test_creates_missing_parent_directory_and_lock_file(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "nested" / "deep" / "x.lock"
        with cross_process_file_lock(path):
            self.assertTrue(path.is_file())

    def test_second_acquire_in_same_process_times_out_while_held(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        with cross_process_file_lock(path):
            with self.assertRaises(TimeoutError):
                with cross_process_file_lock(
                    path, timeout_seconds=0.01, poll_seconds=0.001
                ):
                    pass

    def test_lock_is_reacquirable_after_normal_exit(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        with cross_process_file_lock(path):
            pass
        with cross_process_file_lock(path, timeout_seconds=0.01):
            pass

    def test_body_exception_propagates_and_releases_lock(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        with self.assertRaisesRegex(RuntimeError, "boom"):
            with cross_process_file_lock(path):
                raise RuntimeError("boom")
        with cross_process_file_lock(path, timeout_seconds=0.01):
            pass

    def test_lock_held_by_other_process_blocks_until_it_exits(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "held.lock"
        holder = start_lock_holder(path)
        try:
            with self.assertRaises(TimeoutError):
                with cross_process_file_lock(
                    path, timeout_seconds=0.05, poll_seconds=0.005
                ):
                    pass
            if holder.stdin is None:
                self.fail("holder stdin is not piped")
            holder.stdin.close()
            self.assertEqual(holder.wait(timeout=30), 0)
        finally:
            if holder.poll() is None:
                holder.kill()
                holder.wait()
        with cross_process_file_lock(path, timeout_seconds=10):
            pass

    def test_lock_is_released_when_holder_process_is_killed(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "killed.lock"
        holder = start_lock_holder(path)
        try:
            holder.kill()
            holder.wait(timeout=30)
        finally:
            if holder.poll() is None:
                holder.kill()
                holder.wait()
        with cross_process_file_lock(path, timeout_seconds=10):
            pass

    @unittest.skipUnless(
        os.name == "nt", "Windows only: the sentinel 1-byte write is the NT-only branch"
    )
    def test_nt_writes_one_byte_sentinel_into_empty_lock_file(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        path.touch()
        with cross_process_file_lock(path):
            self.assertEqual(path.stat().st_size, 1)

    @unittest.skipUnless(
        os.name == "nt", "Windows only: the sentinel 1-byte write is the NT-only branch"
    )
    def test_nt_keeps_non_empty_lock_file_unchanged(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        path.write_bytes(b"abc")
        # NTでは保持中のロック範囲(先頭1バイト)を別ハンドルから読めないため、サイズで非変更を確認する。
        with cross_process_file_lock(path):
            self.assertEqual(path.stat().st_size, 3)

    @unittest.skipUnless(
        os.name == "nt", "Windows only: the sentinel 1-byte write is the NT-only branch"
    )
    def test_nt_sentinel_permission_error_is_ignored(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        with mock.patch(
            "ai_game_player.cross_process_lock.os.write",
            side_effect=PermissionError(errno.EACCES, "locked by another handle"),
        ):
            with cross_process_file_lock(path):
                pass

    @unittest.skipUnless(
        os.name == "nt", "Windows only: the sentinel 1-byte write is the NT-only branch"
    )
    def test_nt_other_os_error_on_sentinel_is_reraised(self):
        tmp = make_temp_dir(self)
        path = Path(tmp) / "a.lock"
        with mock.patch(
            "ai_game_player.cross_process_lock.os.write",
            side_effect=OSError(errno.ENOSPC, "disk full"),
        ):
            with self.assertRaises(OSError) as raised:
                with cross_process_file_lock(path):
                    pass
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
