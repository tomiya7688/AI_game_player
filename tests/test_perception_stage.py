"""高度な認識（PerceptionStage）の主経路への接続を確かめる試験です。"""

import tempfile
import threading
import time
import unittest
from pathlib import Path

from ai_game_player.captured_source import CapturedObservationSource
from ai_game_player.judge_layer import JudgeRegistry, validate_declaration
from ai_game_player.models import DetectedElement, ScreenObservation
from ai_game_player.ocr_provider import (
    OcrFusionPipeline,
    OcrProviderConfig,
    OcrResult,
)
from ai_game_player.outcome_fusion import OutcomeDetector
from ai_game_player.perception_stage import (
    OCR_FUSION_DECLARATION,
    UI_EMBEDDING_DECLARATION,
    UI_RECOGNITION_DECLARATION,
    PerceptionStage,
)
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_embedding import (
    EmbeddingPipeline,
    EmbeddingProviderConfig,
    GridVisualEmbeddingProvider,
)
from ai_game_player.ui_recognition import UiDetectionPipeline, UiProviderConfig

# 非同期の完了を待つ上限秒。
WAIT_SECONDS = 5


# {
#   "責務": {"Capture": "指定した明るさの画面を返す取得元の代役。"},
#   "フィールド": {"shade": "画素の値。変えると別の画面になる"}
# }
class Capture:
    shade = 0

    # {
    #   "責務": "現在の明るさの画面を1枚作る。",
    #   "処理": ["同じ値の画素で埋める"],
    #   "引数": [],
    #   "戻り値": {"ScreenFrame": "32x32の画面"}
    # }
    def capture(self) -> ScreenFrame:
        return ScreenFrame(32, 32, bytes([self.shade]) * (32 * 32 * 4))


# {
#   "責務": {"SlowOcr": "解放の合図まで戻らないOCR providerの代役。"},
#   "フィールド": {"name/model/preprocessing": "providerの識別", "gate": "解放の合図", "threads": "呼び出されたthread ID"}
# }
class SlowOcr:
    name = "slow"
    model = "fake"
    preprocessing = "default"

    # {
    #   "責務": "合図と記録を初期化する。",
    #   "処理": ["Eventと一覧を作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self.gate = threading.Event()
        self.threads: list[int] = []

    # {
    #   "責務": "合図を待ってから1件の文字を返す。",
    #   "処理": ["thread IDを記録する", "gateを待つ"],
    #   "引数": {"frame": "画面", "frame_id": "画面ID"},
    #   "戻り値": {"list[OcrResult]": "STARTの文字1件"}
    # }
    def recognize(self, frame: ScreenFrame, frame_id: str = "") -> list[OcrResult]:
        self.threads.append(threading.get_ident())
        self.gate.wait(WAIT_SECONDS)
        return [OcrResult("START", (4, 4, 10, 10), 0.99, self.name, self.model)]


# {
#   "責務": {"BrokenUi": "必ず失敗するUI検出providerの代役。"},
#   "フィールド": {"name": "providerの名前"}
# }
class BrokenUi:
    name = "broken"

    # {
    #   "責務": "常に例外を送出する。",
    #   "処理": ["RuntimeErrorを送出する"],
    #   "引数": {"frame": "画面"},
    #   "戻り値": {"list[DetectedElement]": "戻らない"}
    # }
    def detect(self, frame: ScreenFrame) -> list[DetectedElement]:
        raise RuntimeError("broken")


# {
#   "責務": {"StubbornPerception": "result次第で停止できたかを返す認識部品の代役。"},
#   "フィールド": {"result": "closeの戻り値", "calls": "closeが呼ばれた回数"}
# }
class StubbornPerception:
    result = False
    calls = 0

    # {
    #   "責務": "停止の呼出しを数えて、設定された結果を返す。",
    #   "処理": ["呼出し回数を増やす", "resultを返す"],
    #   "引数": [],
    #   "戻り値": {"bool": "停止できたかどうか"}
    # }
    def close(self) -> bool:
        self.calls += 1
        return self.result


# {
#   "責務": {"FlakyExecutor": "closeの成否を切り替えられる入力executorの代役。"},
#   "フィールド": {"fail": "trueならcloseが例外を送出する"}
# }
class FlakyExecutor:
    # {
    #   "責務": "失敗させるかどうかを初期化する。",
    #   "処理": ["failを保存する"],
    #   "引数": {"fail": "closeを失敗させるか"},
    #   "戻り値": []
    # }
    def __init__(self, fail: bool) -> None:
        self.fail = fail

    # {
    #   "責務": "設定に応じて例外を送出するか、正常に閉じる。",
    #   "処理": ["failならRuntimeErrorを送出する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        if self.fail:
            raise RuntimeError("executor boom")


# {
#   "責務": {"PerceptionStageTest": "主経路の接続、非同期、古い結果の破棄、停止を確かめる。"},
#   "フィールド": {"capture/source/ocr/stage/pipeline": "代役と対象", "directory": "一時directory"}
# }
class PerceptionStageTest(unittest.TestCase):
    # {
    #   "責務": "代役を組み立てる。",
    #   "処理": ["取得元とOCRと認識段階とPipelineを作る", "後片付けを登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.capture = Capture()
        self.source = CapturedObservationSource(self.capture)
        self.ocr = SlowOcr()
        self.stage = PerceptionStage(
            self.source.frame_for,
            ocr=OcrFusionPipeline([OcrProviderConfig(self.ocr)]),
            embedding=EmbeddingPipeline(
                [EmbeddingProviderConfig(GridVisualEmbeddingProvider())]
            ),
        )
        self.pipeline = DecisionPipeline(
            self.source, Path(self.directory.name), perception=self.stage
        )
        self.addCleanup(self.pipeline.close)
        self.addCleanup(self.ocr.gate.set)

    # {
    #   "責務": "条件が成り立つまで上限付きで待つ。",
    #   "処理": ["短い間隔で確かめる", "上限を超えたら失敗にする"],
    #   "引数": {"condition": "待つ条件"},
    #   "戻り値": []
    # }
    def wait_for(self, condition) -> None:
        deadline = time.monotonic() + WAIT_SECONDS
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    # {
    #   "責務": "3つの宣言が検証と登録を通ることを確かめる。",
    #   "処理": ["検証結果が空であることを確かめる", "登録できることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_declarations_pass_validation(self) -> None:
        registry = JudgeRegistry()
        for declaration in (
            UI_RECOGNITION_DECLARATION,
            OCR_FUSION_DECLARATION,
            UI_EMBEDDING_DECLARATION,
        ):
            self.assertEqual(validate_declaration(declaration), [])
            registry.register(declaration)
        self.assertEqual(
            self.stage.registry.declared_names(), ["ocr_fusion", "ui_embedding"]
        )

    # {
    #   "責務": "認識を待たずに判断が戻り、次の回で結果が候補になることを確かめる。",
    #   "処理": ["OCRを止めたまま判断する", "別threadで動くことを確かめる", "解放後の回で候補と文字を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_recognition_is_async_and_merged_on_next_step(self) -> None:
        first = self.pipeline._read_candidates()
        self.assertNotIn("START", first[0].ocr_text)
        self.wait_for(lambda: self.ocr.threads)
        self.assertNotEqual(self.ocr.threads[0], threading.get_ident())
        self.assertIsNone(self.stage.last_result)
        self.ocr.gate.set()
        self.wait_for(lambda: self.stage.last_result is not None)
        observation, candidates = self.pipeline._read_candidates()
        self.assertIn("START", observation.ocr_text)
        self.assertIn("START", [candidate.label for candidate in candidates])
        self.assertEqual(len(self.stage.last_result.embeddings), 1)
        result = self.pipeline.run_and_execute()
        self.assertEqual(result.mode, "dry_run")
        self.assertTrue(result.action_id.startswith("ocr-"), result.action_id)

    # {
    #   "責務": "画面が変わった後の古い結果を取り込まないことを確かめる。",
    #   "処理": ["認識中に画面を変える", "実行中の投入が捨てられることを確かめる", "古い結果が使われないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_result_is_discarded(self) -> None:
        self.pipeline._read_candidates()
        self.capture.shade = 40
        self.pipeline._read_candidates()
        self.assertEqual(self.stage.dropped, 1)
        self.ocr.gate.set()
        self.wait_for(lambda: self.stage.last_result is not None)
        observation, _ = self.pipeline._read_candidates()
        self.assertNotIn("perception", observation.features)
        self.assertNotIn("START", observation.ocr_text)

    # {
    #   "責務": "部品の失敗が他の部品と判断を止めないことを確かめる。",
    #   "処理": ["失敗するUI部品を足して認識する", "状態を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_failing_part_is_isolated(self) -> None:
        ui = UiDetectionPipeline([UiProviderConfig(BrokenUi())])
        stage = PerceptionStage(
            self.source.frame_for,
            ui=ui,
            ocr=OcrFusionPipeline([OcrProviderConfig(self.ocr)]),
        )
        self.addCleanup(stage.close)
        self.ocr.gate.set()
        stage.apply(self.source.read()[0])
        self.wait_for(lambda: stage.last_result is not None)
        self.assertEqual(
            dict(stage.last_result.statuses),
            {"ui_recognition": "error", "ocr_fusion": "success"},
        )

    # {
    #   "責務": "closeでworkerが終わり、以後は投入しないことを確かめる。",
    #   "処理": ["認識を始めてworkerを取得する", "認識を解放してPipelineを閉じる", "workerのis_aliveと再投入を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_close_stops_worker(self) -> None:
        self.pipeline._read_candidates()
        self.wait_for(lambda: self.ocr.threads)
        worker = self.stage._worker
        self.assertIsNotNone(worker)
        self.ocr.gate.set()
        self.pipeline.close()
        self.assertTrue(self.stage.close())
        self.assertFalse(worker.is_alive())
        self.stage.apply(self.source.read()[0])
        self.assertEqual(len(self.ocr.threads), 1)

    # {
    #   "責務": "executorの失敗がperception停止の記録失敗に置き換えられないことを確かめる。",
    #   "処理": ["executorを失敗させ、perception停止の記録も失敗させる", "executorの例外が呼出元へ届くことを確かめる", "後片付けで失敗を解消する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_executor_error_survives_perception_record_failure(self) -> None:
        pipeline = DecisionPipeline(self.source, Path(self.directory.name))
        perception = StubbornPerception()
        pipeline.perception = perception
        executor = FlakyExecutor(fail=True)
        pipeline.executor = executor
        recorded: list[str] = []

        def record(resource: str, error: Exception) -> None:
            recorded.append(resource)
            if resource == "perception":
                raise OSError("log boom")

        pipeline.record_shutdown_failure = record
        try:
            with self.assertRaisesRegex(RuntimeError, "executor boom"):
                pipeline.close_execution_resources()
            self.assertEqual(recorded, ["executor", "perception"])
            self.assertEqual(perception.calls, 1)
        finally:
            executor.fail = False
            pipeline.record_shutdown_failure = lambda resource, error: None
            perception.result = True
            pipeline.close()

    # {
    #   "責務": "executorが閉じ済みでも、perceptionが停止できなかった場合は再試行で停止を試みることを確かめる。",
    #   "処理": ["1回目はperceptionを停止できない状態にする", "2回目の呼出しでperceptionの停止が再試行されることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_perception_close_is_retried_after_executor_closed(self) -> None:
        pipeline = DecisionPipeline(self.source, Path(self.directory.name))
        perception = StubbornPerception()
        pipeline.perception = perception
        pipeline.executor = FlakyExecutor(fail=False)
        recorded: list[str] = []
        pipeline.record_shutdown_failure = lambda resource, error: recorded.append(
            resource
        )
        pipeline.close_execution_resources()
        self.assertEqual(recorded, ["perception"])
        self.assertEqual(perception.calls, 1)
        perception.result = True
        pipeline.close_execution_resources()
        self.assertEqual(perception.calls, 2)
        self.assertEqual(recorded, ["perception"])

    # {
    #   "責務": "統合済み候補を返すsourceでは認識しないことを確かめる。",
    #   "処理": ["sourceに統合済みの印を付けて読む", "OCRが呼ばれないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_merged_source_is_untouched(self) -> None:
        self.source.candidates_are_merged = True
        _, candidates = self.pipeline._read_candidates()
        self.assertEqual(candidates, [])
        self.assertIsNone(self.stage._worker)


# {
#   "責務": {"GameOverWordOcr": "終了画面の単語単位の文字（GAMEとOVER）を返すOCR providerの代役。"},
#   "フィールド": {"name/model/preprocessing": "providerの識別"}
# }
class GameOverWordOcr:
    name = "word"
    model = "fake"
    preprocessing = "default"

    # {
    #   "責務": "終了画面の単語2件を返す。",
    #   "処理": ["GAMEとOVERを、同じ行の位置・確信度つきで返す"],
    #   "引数": {"frame": "画面", "frame_id": "画面ID"},
    #   "戻り値": {"list[OcrResult]": "単語2件"}
    # }
    def recognize(self, frame: ScreenFrame, frame_id: str = "") -> list[OcrResult]:
        return [
            OcrResult("GAME", (60, 50, 36, 16), 0.92, self.name, self.model),
            OcrResult("OVER", (102, 50, 36, 16), 0.92, self.name, self.model),
        ]


# {
#   "責務": {"AsyncTerminalPathTest": "非同期OCRの経路だけで、終了画面の文字が本番の終端判定に届くことを確かめる。"},
#   "フィールド": {"stage": "非同期OCRを使う認識段階（テストごとに作る）"}
# }
class AsyncTerminalPathTest(unittest.TestCase):
    # {
    #   "責務": "非同期の認識器を1件作り、後片付けを登録する。",
    #   "処理": ["画面を返す関数と認識段階を作る", "停止を登録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.stage = PerceptionStage(
            lambda _observation: ScreenFrame(200, 120, bytes(200 * 120 * 4)),
            ocr=OcrFusionPipeline([OcrProviderConfig(GameOverWordOcr())]),
        )
        self.addCleanup(self.stage.close)

    # {
    #   "責務": "非同期の結果が観測へ入り、本番のOutcomeDetectorがGAME OVERを失敗として確定することを確かめる。",
    #   "処理": [
    #     "1回目の投入で認識を始め、結果が届くまで待つ",
    #     "2回目のapplyで観測にocr_resultsが入ることを確かめる",
    #     "操作前後の観測をOutcomeDetector.detectに通し、failureになることを確かめる"
    #   ],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_async_game_over_reaches_production_detector(self) -> None:
        before = ScreenObservation(
            "game", 200, 120, [], {"signature": "before", "state": {"progress": 0}}
        )
        after = ScreenObservation(
            "game", 200, 120, [], {"signature": "terminal", "state": {"progress": 1}}
        )
        self.stage.apply(after)
        deadline = time.monotonic() + WAIT_SECONDS
        while self.stage.last_result is None:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        enriched, _ = self.stage.apply(after)
        results = enriched.features["ocr_results"]
        self.assertEqual([item["text"] for item in results], ["GAME", "OVER"])
        self.assertEqual(results[0]["bbox"], [60, 50, 36, 16])
        self.assertEqual(results[0]["frame_id"], "game")
        self.assertAlmostEqual(results[0]["confidence"], 0.92)
        event = OutcomeDetector().detect(before, "act", enriched)
        self.assertEqual(event.status, "failure")


if __name__ == "__main__":
    unittest.main()
