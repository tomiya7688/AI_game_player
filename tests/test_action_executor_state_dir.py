import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_game_player.action_executor import ActionExecutor


# {
#   責務: [
#     _FakeRuntime: 実FailSafeRuntimeを作らず、渡された保存先だけを記録する
#   ]
#   フィールド: [
#     directory: 渡された保存先
#   ]
# }
class _FakeRuntime:
    def __init__(self, directory, *args, **kwargs):
        self.directory = Path(directory)
        self.release_callback = None


# {
#   責務: [
#     ActionExecutorStateDirTest: 実入力の状態保存先がcwdに依存しないことを検証する
#   ]
#   フィールド: []
# }
class ActionExecutorStateDirTest(unittest.TestCase):
    # {
    #   責務: [
    #     _build: 実入力の構築を、OS副作用なしで行う
    #   ]
    #   処理: [
    #     1: FailSafeRuntimeと緊急停止監視を差し替えて構築する
    #   ]
    #   引数: [
    #     kwargs: ActionExecutorへ渡す追加引数
    #   ]
    #   戻り値: [
    #     ActionExecutor: 構築した実行境界
    #   ]
    # }
    def _build(self, **kwargs):
        with (
            patch("ai_game_player.action_executor.FailSafeRuntime", _FakeRuntime),
            patch("ai_game_player.action_executor.ensure_default_emergency_monitor"),
            patch("ai_game_player.action_executor.default_emergency_stop"),
        ):
            return ActionExecutor(
                dry_run=False, window_handle=1, window_process_id=1, **kwargs
            )

    def test_live_without_state_location_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "fail_safe_state_directory_required"):
            self._build()

    def test_dry_run_and_no_window_still_construct(self):
        ActionExecutor(dry_run=True, window_handle=1)
        ActionExecutor(dry_run=False, live_executor=object())

    def test_state_directory_does_not_depend_on_cwd(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            (root / "a").mkdir()
            (root / "b").mkdir()
            log = root / "game" / "safety.jsonl"
            results = []
            old = os.getcwd()
            try:
                for cwd in ("a", "b"):
                    os.chdir(root / cwd)
                    explicit = self._build(
                        fail_safe_state_directory=root / "state"
                    ).fail_safe_runtime.directory
                    derived = self._build(
                        safety_log_path=log
                    ).fail_safe_runtime.directory
                    results.append((explicit, derived))
            finally:
                os.chdir(old)
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[0][0], root / "state")
            self.assertEqual(results[0][1], log.parent / "fail_safe")


if __name__ == "__main__":
    unittest.main()
