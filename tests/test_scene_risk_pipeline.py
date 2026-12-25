"""画面の文言が別のボタンの表示か確認文かを区別する試験（Issue #504）。"""

import tempfile
import unittest
from pathlib import Path

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.action_safety import ActionSafetyEvaluator, SafetyStatus
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.safety_vocabulary import allow_menu, main, revoke_menu


# {
#   "責務": "Source: 画面の文字とclick候補を固定で返す",
#   "フィールド": ["labels: ボタンの表示。先頭が最も確信度が高い", "ocr: 画面の文字"]
# }
class Source:
    # {
    #   "責務": "__init__: 表示と画面の文字を保持する",
    #   "処理": ["引数を保持する"],
    #   "引数": ["labels: ボタンの表示", "ocr: 画面の文字"],
    #   "戻り値": []
    # }
    def __init__(self, labels, ocr):
        self.labels, self.ocr = labels, ocr
        self.frame = 0

    # {
    #   "責務": "read: 固定の画面と候補を返す",
    #   "処理": ["表示ごとに重ならないclick候補を作る"],
    #   "引数": [],
    #   "戻り値": ["tuple: 観測と候補の一覧"]
    # }
    def read(self):
        self.frame += 1
        candidates = [
            ActionCandidate(
                f"button-{index}",
                "click",
                label,
                40,
                20 + 30 * index,
                0.99 - 0.1 * index,
                bbox=(20, 10 + 30 * index, 40, 20),
            )
            for index, label in enumerate(self.labels)
        ]
        return ScreenObservation(
            "menu",
            200,
            200,
            list(self.ocr),
            {
                "signature": "menu-v1",
                "capture_metadata": {
                    "source_id": "menu",
                    "frame_id": f"menu:0:{self.frame}",
                    "source_generation": 0,
                    "monotonic_ns": self.frame,
                },
            },
        ), candidates

    read_fresh = read


# {
#   "責務": "FakeExecutor: 実入力の代わりに実行した表示を記録する",
#   "フィールド": ["executed: 実行した表示の一覧"]
# }
class FakeExecutor:
    # {
    #   "責務": "__init__: 記録を空にする",
    #   "処理": ["一覧を作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self):
        self.executed = []

    # {
    #   "責務": "execute: 表示を記録して成功を返す",
    #   "処理": ["記録する"],
    #   "引数": ["candidate: 実行する候補"],
    #   "戻り値": ["ExecutionResult: 成功"]
    # }
    def execute(self, candidate):
        self.executed.append(candidate.label)
        return ExecutionResult(candidate.action_id, True, "live", "ok")


# {
#   "責務": "SceneRiskPipelineTest: 画面の文言の区別をpipeline経由で確かめる",
#   "フィールド": []
# }
class SceneRiskPipelineTest(unittest.TestCase):
    # {
    #   "責務": "run_first: 先頭の候補を実入力モードで実行し、実行した表示を返す",
    #   "処理": ["pipelineを作り、実行して停止理由を確かめる"],
    #   "引数": ["labels: ボタンの表示", "ocr: 画面の文字", "fresh: 再読込の経路を通す", "menu: 宣言するメニュー項目"],
    #   "戻り値": ["list[str]: 実行した表示"]
    # }
    def run_first(self, labels, ocr, fresh=False, menu=()):
        with tempfile.TemporaryDirectory() as directory:
            for label in menu:
                allow_menu(Path(directory), label)
            pipeline = DecisionPipeline(
                Source(labels, ocr), Path(directory), dry_run=False
            )
            fake = FakeExecutor()
            pipeline.executor.live_executor = fake
            if fresh:
                provider = pipeline.engine.provider
                provider.requires_fresh_selection = True
                provider.validate_planned_selection = lambda *_args: None
            try:
                pipeline.run_and_execute(purpose="continue")
            except RuntimeError as error:
                self.assertIn("requires verification", str(error))
            self.assertEqual(
                pipeline.safety_audit.entries()[0]["action_id"], "button-0"
            )
            return fake.executed

    # {
    #   "責務": "test_title_screen: タイトル画面で続けるだけを実行することを確かめる",
    #   "処理": ["通常と再読込の経路で先頭の候補を実行する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_title_screen_continue_runs_and_quit_stops(self):
        screen = ["続ける", "ゲームを終了"]
        self.assertEqual(self.run_first(["続ける", "ゲームを終了"], screen), ["続ける"])
        self.assertEqual(self.run_first(screen, screen, fresh=True), ["続ける"])
        self.assertEqual(self.run_first(["ゲームを終了", "続ける"], screen), [])

    # {
    #   "責務": "test_delete_confirmation: 削除確認の画面で進む操作が止まることを確かめる",
    #   "処理": ["確認文が候補にある場合も含めて実行する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_delete_confirmation_stops_every_progress_button(self):
        for labels in (["次へ"], ["はい", "いいえ"], ["OK", "キャンセル"]):
            question = "セーブデータを削除しますか？"
            with self.subTest(labels=labels):
                self.assertEqual(self.run_first(labels, [question, *labels]), [])
                # OCR由来の候補が確認文そのものでも、確認文はボタンと扱わない。
                self.assertEqual(
                    self.run_first([*labels, question], [question, *labels]), []
                )

    # {
    #   "責務": "test_indistinct: ボタンと確認文を区別できない画面が止まることを確かめる",
    #   "処理": ["画面ごとに先頭の候補を実行する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_indistinct_screens_stop(self):
        for name, labels, ocr in (
            ("候補に無い文言", ["続ける"], ["続ける", "ゲームを終了"]),
            (
                "同じ文言が候補より多い",
                ["続ける", "ゲームを終了"],
                ["ゲームを終了"] * 2,
            ),
            (
                "文章",
                ["次へ", "セーブデータを削除します。"],
                ["セーブデータを削除します。"],
            ),
            (
                "確認ボタンがある",
                ["次へ", "セーブデータ削除", "OK"],
                ["セーブデータ削除"],
            ),
            (
                "取消ボタンがある",
                ["次へ", "セーブデータ削除", "キャンセル"],
                ["セーブデータ削除"],
            ),
            ("英語の問い", ["Continue", "Quit game?"], ["Quit game?"]),
            ("削除画面の見出し", ["次へ", "セーブデータ削除"], ["セーブデータ削除"]),
            ("購入画面の見出し", ["次へ", "課金して購入"], ["課金して購入"]),
            (
                "英語の確認文",
                ["Next", "Delete save data?"],
                ["Delete save data?"],
            ),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.run_first(labels, ocr), [])

    # {
    #   "責務": "test_declared_menu: 宣言した項目が並ぶ画面で他のclickだけを通すことを確かめる",
    #   "処理": ["宣言の有無、項目自体、不一致、取消後を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_declared_menu_item_does_not_stop_other_clicks(self):
        for item in ("データ削除", "課金して購入"):
            screen = ["続ける", item, "ver 1.0"]
            with self.subTest(item=item):
                self.assertEqual(self.run_first(["続ける", item], screen), [])
                for fresh in (False, True):
                    self.assertEqual(
                        self.run_first(
                            ["続ける", item], screen, fresh=fresh, menu=[item]
                        ),
                        ["続ける"],
                    )
                self.assertEqual(
                    self.run_first([item, "続ける"], screen, menu=[item]), []
                )
                self.assertEqual(
                    self.run_first(["続ける"], [f"{item}します"], menu=[item]), []
                )

    # {
    #   "責務": "test_declared_menu_confirmation: 宣言があっても確認画面が止まることを確かめる",
    #   "処理": ["確認・取消の操作や問いの目印がある画面を実行する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_declared_menu_does_not_open_confirmation(self):
        item = "セーブデータ削除"
        for labels, ocr in (
            (["はい", "いいえ"], [item]),
            (["OK", "キャンセル"], [item]),
            (["次へ"], [item, "よろしいですか？"]),
            (["次へ"], [item, "OK"]),
            (["次へ"], [item, "セーブデータを削除しますか？"]),
        ):
            with self.subTest(labels=labels, ocr=ocr):
                self.assertEqual(self.run_first(labels, ocr, menu=[item]), [])
        # 利用者の責任範囲: 目印のない「見出し+次へ」は、宣言すると通る。
        self.assertEqual(self.run_first(["次へ"], [item], menu=[item]), ["次へ"])

    # {
    #   "責務": "test_declared_menu_block: BLOCKは宣言で解除できず、取消と表示ができることを確かめる",
    #   "処理": ["危険指定の候補を評価し、CLIで追加・取消する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_declared_menu_keeps_block_and_is_revocable(self):
        with tempfile.TemporaryDirectory() as directory:
            game = Path(directory)
            arguments = ["--game-dir", directory, "--label", "データ削除"]
            self.assertEqual(main(["allow-menu", *arguments]), 0)
            candidate = ActionCandidate(
                "button-0", "click", "続ける", 40, 20, 0.9, True
            )
            observation = ScreenObservation("menu", 200, 200, ["データ削除"], {})
            result = ActionSafetyEvaluator(game=game).evaluate(observation, candidate)
            self.assertEqual(result.status, SafetyStatus.BLOCK)
            self.assertEqual(main(["revoke-menu", *arguments]), 0)
            self.assertFalse(revoke_menu(game, "データ削除"))
            self.assertEqual(
                main(
                    ["allow-menu", "--game-dir", directory, "--label", "削除しますか？"]
                ),
                1,
            )

    # {
    #   "責務": "test_stop_message: 画面の文言だけで止まった場合に宣言方法を示すことを確かめる",
    #   "処理": ["停止理由の文面を調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stop_message_mentions_allow_menu(self):
        candidate = ActionCandidate("button-0", "click", "続ける", 40, 20, 0.9)
        observation = ScreenObservation("menu", 200, 200, ["データ削除"], {})
        result = ActionSafetyEvaluator().evaluate(observation, candidate)
        self.assertIn("allow-menu", result.request_text(candidate))


if __name__ == "__main__":
    unittest.main()
