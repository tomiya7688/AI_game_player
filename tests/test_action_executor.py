import unittest
from ai_game_player.action_executor import ActionExecutor
from ai_game_player.models import ActionCandidate


class ActionExecutorTest(unittest.TestCase):
    def test_default_is_dry_run(self):
        result = ActionExecutor().execute(
            ActionCandidate("start", "click", "Start", 1, 1)
        )
        self.assertFalse(result.executed)
        self.assertEqual(result.mode, "dry_run")

    def test_live_mode_is_not_silently_implemented(self):
        with self.assertRaises(RuntimeError):
            ActionExecutor(False).execute(ActionCandidate("start", "click", "Start"))


# {
#   責務: [
#     ActionExecutorInputModeTest: ActionExecutorの構築時input_mode検査を検証する
#   ]
#   フィールド: []
# }
class ActionExecutorInputModeTest(unittest.TestCase):
    def test_invalid_input_mode_is_rejected_at_construction(self):
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaises(ValueError) as caught:
                    ActionExecutor(dry_run=dry_run, input_mode="keyboard")
                self.assertIn("unsupported Windows input mode", str(caught.exception))

    def test_supported_input_modes_are_accepted(self):
        for mode in ("mouse", "window_message"):
            with self.subTest(mode=mode):
                self.assertEqual(ActionExecutor(input_mode=mode).input_mode, mode)
        self.assertEqual(ActionExecutor().input_mode, "mouse")
