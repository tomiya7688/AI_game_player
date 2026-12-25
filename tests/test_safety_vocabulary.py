"""利用者がゲームごとに許可した表示の試験（Issue #504）。"""

import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.action_safety import ActionSafetyEvaluator, SafetyStatus
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.safety_vocabulary import (
    FILE_NAME,
    allow,
    load_approvals,
    main,
    revoke,
)


# {
#   "責務": "Source: 1件のclick候補を持つ固定の画面を返す",
#   "フィールド": ["candidate: 返す候補", "ocr: 画面の文字"]
# }
class Source:
    # {
    #   "責務": "__init__: 返す候補と画面の文字を保持する",
    #   "処理": ["引数を保持する"],
    #   "引数": ["candidate: 返す候補", "ocr: 画面の文字"],
    #   "戻り値": []
    # }
    def __init__(self, candidate, ocr=()):
        self.candidate, self.ocr = candidate, list(ocr)

    # {
    #   "責務": "read: 固定の画面と候補を返す",
    #   "処理": ["画面を組み立てる"],
    #   "引数": [],
    #   "戻り値": ["tuple: 観測と候補の一覧"]
    # }
    def read(self):
        return ScreenObservation(
            "menu", 200, 120, ocr_text=self.ocr, features={"signature": "menu-v1"}
        ), [self.candidate]


# {
#   "責務": "FakeExecutor: 実入力の代わりに呼び出し回数を数える",
#   "フィールド": ["calls: 実行回数"]
# }
class FakeExecutor:
    calls = 0

    # {
    #   "責務": "execute: 呼び出しを数えて成功を返す",
    #   "処理": ["回数を増やす"],
    #   "引数": ["candidate: 実行する候補"],
    #   "戻り値": ["ExecutionResult: 成功"]
    # }
    def execute(self, candidate):
        self.calls += 1
        return ExecutionResult(candidate.action_id, True, "live", "ok")


# {
#   "責務": "unlabeled: 文字の無いUI要素と同じく、要素種別を表示にしたclick候補を作る",
#   "処理": ["固定位置のclick候補を作る"],
#   "引数": ["label: 表示", "dangerous: 危険フラグ"],
#   "戻り値": ["ActionCandidate: click候補"]
# }
def unlabeled(label="region", dangerous=False):
    return ActionCandidate(
        "ui-0123456789", "click", label, 50, 40, 0.95, dangerous, (40, 30, 30, 20)
    )


# {
#   "責務": "SafetyVocabularyPipelineTest: 利用者の許可の有無で実入力が実行または停止することを確かめる",
#   "フィールド": ["directory: 一時のゲームディレクトリ"]
# }
class SafetyVocabularyPipelineTest(unittest.TestCase):
    # {
    #   "責務": "setUp: 一時のゲームディレクトリを作る",
    #   "処理": ["一時ディレクトリを作り、後始末を登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    # {
    #   "責務": "run_live: 実入力モードで1ステップ実行し、例外・回数・監査記録を返す",
    #   "処理": ["pipelineを作り、実行して閉じる"],
    #   "引数": ["candidate: 候補", "ocr: 画面の文字"],
    #   "戻り値": ["tuple: 例外またはNone、実行回数、監査記録"]
    # }
    def run_live(self, candidate, ocr=()):
        pipeline = DecisionPipeline(
            Source(candidate, ocr), self.directory, dry_run=False
        )
        fake = FakeExecutor()
        pipeline.executor.live_executor = fake
        error = None
        try:
            pipeline.run_and_execute(purpose="continue")
        except (RuntimeError, ValueError) as raised:
            error = raised
        return error, fake.calls, pipeline.safety_audit.entries()

    def test_without_approval_the_click_stops_and_nothing_is_written(self):
        error, calls, _ = self.run_live(unlabeled())
        self.assertIn("requires verification", str(error))
        self.assertIn("action_id='ui-0123456789', label='region'", str(error))
        self.assertEqual(calls, 0)
        self.assertFalse((self.directory / FILE_NAME).exists())

    def test_user_approval_lets_the_click_execute_and_is_audited(self):
        code = main(
            [
                "allow",
                "--game-dir",
                str(self.directory),
                "--label",
                "region",
                "--action-id",
                "ui-0123456789",
            ]
        )
        self.assertEqual(code, 0)
        error, calls, audit = self.run_live(unlabeled())
        self.assertIsNone(error)
        self.assertEqual(calls, 1)
        sources = [item["source"] for item in audit[0]["result"]["evidence"]]
        self.assertIn("semantic_risk/user_profile", sources)

    def test_approval_never_releases_block_or_risk(self):
        allow(self.directory, "region", "ui-0123456789")
        source = Source(unlabeled(dangerous=True))
        result = ActionSafetyEvaluator(game=self.directory).evaluate(
            source.read()[0], source.candidate
        )
        self.assertEqual(result.status, SafetyStatus.BLOCK)
        error, calls, _ = self.run_live(unlabeled(dangerous=True))
        self.assertIsNotNone(error)
        error, calls_on_dialog, audit = self.run_live(
            unlabeled(), ["セーブデータを削除しますか？"]
        )
        self.assertIn("requires verification", str(error))
        self.assertEqual((calls, calls_on_dialog), (0, 0))

    def test_approval_is_limited_to_the_confirmed_element(self):
        allow(self.directory, "region", "ui-other")
        error, calls, _ = self.run_live(unlabeled())
        self.assertIsNotNone(error)
        self.assertEqual(calls, 0)

    def test_dangerous_ambiguous_or_too_broad_labels_are_refused(self):
        for label, action_id in (
            ("Delete Save", None),
            ("セーブデータ削除", None),
            ("OK", None),
            ("はい", None),
            ("", None),
            ("  ", "ui-1"),
            ("region", None),
            ("region", "bright-region-0"),
            ("x" * 201, None),
            ("Fireball", "delete-save-button"),
        ):
            with self.subTest(label=label[:20], action_id=action_id):
                with self.assertRaises(ValueError):
                    allow(self.directory, label, action_id)
        self.assertFalse((self.directory / FILE_NAME).exists())

    def test_show_revoke_and_broken_file(self):
        allow(self.directory, "Fireball")
        self.assertEqual(
            load_approvals(self.directory), frozenset({("fireball", None)})
        )
        self.assertEqual(main(["show", "--game-dir", str(self.directory)]), 0)
        self.assertTrue(revoke(self.directory, "FIREBALL"))
        self.assertEqual(load_approvals(self.directory), frozenset())
        (self.directory / FILE_NAME).write_text(
            json.dumps({"schema": "safety-vocabulary/v1", "approved": [{"label": 1}]}),
            encoding="utf-8",
        )
        with self.assertRaises(ValueError):
            DecisionPipeline(Source(unlabeled()), self.directory)


if __name__ == "__main__":
    unittest.main()
