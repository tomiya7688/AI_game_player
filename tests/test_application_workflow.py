import json
import tempfile
from dataclasses import replace
from pathlib import Path
import unittest

from ai_game_player.candidate_identity import MAX_CANDIDATES
from ai_game_player.capture_region import CaptureRegion, CaptureRegionMode, PixelRect
from ai_game_player.application_workflow import (
    ApplicationSettings,
    ApplicationWorkflowService,
    MemorySource,
)
from ai_game_player.evaluator import ActionEvaluator
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline


class FakeConfigStore:
    def __init__(self):
        self.saved = []

    def save(self, config):
        self.saved.append(config)


class FakeRuntimeComposition:
    def __init__(self):
        self.evaluations = []

    def explain_actions(self, observation, candidates):
        result = [
            {"action_id": candidate.action_id, "accepted": True}
            for candidate in candidates
        ]
        self.evaluations.append((observation, candidates, result))
        return result


class ApplicationWorkflowServiceTests(unittest.TestCase):
    def setUp(self):
        self.config_store = FakeConfigStore()
        self.composition = FakeRuntimeComposition()
        self.memory_source = MemorySource()
        self.service = ApplicationWorkflowService(
            self.config_store,
            self.composition,
            self.memory_source,
        )
        self.settings = ApplicationSettings(
            provider="Ollama",
            model="small-model",
            endpoint="http://127.0.0.1:11434",
            personality="curious",
            purpose="find the next screen",
            live_execution=True,
            input_mode="window_message",
        )
        self.observation_json = json.dumps(
            {"screen_id": "title", "width": 640, "height": 480, "ocr_text": ["START"]}
        )
        self.candidates_json = json.dumps(
            [
                {
                    "action_id": "start",
                    "kind": "click",
                    "label": "START",
                    "x": 100,
                    "y": 200,
                }
            ]
        )

    def test_execute_saves_settings_evaluates_candidates_and_updates_pipeline_source(
        self,
    ):
        result = self.service.prepare_step(
            self.settings,
            self.observation_json,
            self.candidates_json,
            "execute",
        )

        observation, candidates = self.memory_source.read()
        self.assertEqual(observation.screen_id, "title")
        self.assertEqual([candidate.action_id for candidate in candidates], ["start"])
        self.assertEqual(self.config_store.saved[0].provider, "Ollama")
        self.assertEqual(result.observation, observation)
        self.assertEqual(result.candidates, candidates)
        self.assertEqual(
            result.evaluation,
            [{"action_id": "start", "accepted": True, "sources": ["automation"]}],
        )
        self.assertFalse(result.dry_run)

    def test_captured_ocr_and_image_candidates_reach_preview_without_manual_candidates(
        self,
    ):
        observation = ScreenObservation(
            "captured-title",
            640,
            480,
            features={
                "ocr_candidates": [
                    {
                        "action_id": "ocr-start",
                        "text": "START",
                        "x": 50,
                        "y": 30,
                        "width": 100,
                        "height": 40,
                        "confidence": 0.9,
                    }
                ],
                "image_candidates": [
                    {
                        "action_id": "image-start",
                        "kind": "click",
                        "label": "bright_region",
                        "x": 100,
                        "y": 50,
                        "confidence": 0.0,
                        "bbox": [50, 30, 100, 40],
                    },
                    {
                        "action_id": "image-background",
                        "kind": "click",
                        "label": "bright_region",
                        "x": 300,
                        "y": 300,
                        "confidence": 0.0,
                        "bbox": [280, 280, 40, 40],
                    },
                ],
            },
        )
        self.composition.explain_actions = ActionEvaluator().explain

        prepared = self.service.prepare_step(
            self.settings,
            json.dumps(observation.to_dict(), ensure_ascii=False),
            "[]",
            "decision",
        )
        source_observation, candidates = self.memory_source.read()

        self.assertIs(source_observation, prepared.observation)
        self.assertEqual(source_observation.to_dict(), observation.to_dict())
        self.assertEqual(
            [candidate.action_id for candidate in candidates],
            ["ocr-start", "image-background"],
        )
        self.assertEqual(
            prepared.evaluation,
            [
                {
                    "action_id": "ocr-start",
                    "accepted": True,
                    "reason": "accepted",
                    "confidence": 0.9,
                    "sources": ["ocr", "image"],
                },
                {
                    "action_id": "image-background",
                    "accepted": False,
                    "reason": "low_confidence",
                    "confidence": 0.0,
                    "sources": ["image"],
                },
            ],
        )

    def test_preview_does_not_replace_candidates_used_by_a_running_session(self):
        running_observation = ScreenObservation("running", 640, 480)
        running_candidate = ActionCandidate("running-start", "click", "START", 100, 100)
        self.memory_source.update(running_observation, [running_candidate])
        preview_observation = ScreenObservation(
            "preview",
            640,
            480,
            features={
                "ocr_candidates": [
                    {
                        "action_id": "preview-start",
                        "text": "START",
                        "x": 50,
                        "y": 30,
                        "width": 100,
                        "height": 40,
                        "confidence": 0.9,
                    }
                ]
            },
        )

        prepared = self.service.preview_observation(preview_observation, "[]")

        source_observation, source_candidates = self.memory_source.read()
        self.assertEqual(prepared.observation, preview_observation)
        self.assertIs(source_observation, running_observation)
        self.assertEqual(source_candidates, [running_candidate])

    def test_prepare_step_persists_the_capture_region_selected_by_the_user(self):
        capture_region = CaptureRegion(
            CaptureRegionMode.FIXED_REGION,
            PixelRect(12, 34, 320, 240),
        )

        self.service.prepare_step(
            replace(self.settings, capture_region=capture_region),
            self.observation_json,
            self.candidates_json,
            "decision",
        )

        self.assertEqual(self.config_store.saved[0].capture_region, capture_region)

    def test_session_runtime_uses_the_validated_source_and_explicit_target_snapshot(
        self,
    ):
        created = []
        self.composition.create_session_runtime = lambda configuration, **dependencies: (
            created.append((configuration, dependencies)) or "session-runtime"
        )
        controller = object()

        def cursor_callback(*_arguments):
            return None

        runtime_log = object()

        runtime = self.service.create_session_runtime(
            self.settings,
            game_directory=Path("data/games/test"),
            dry_run=False,
            window_handle=123,
            window_process_id=456,
            controller=controller,
            cursor_callback=cursor_callback,
            runtime_log=runtime_log,
        )

        configuration, dependencies = created[0]
        self.assertEqual(runtime, "session-runtime")
        self.assertEqual(configuration.provider_name, "Ollama")
        self.assertEqual(configuration.window_handle, 123)
        self.assertEqual(configuration.window_process_id, 456)
        self.assertIs(dependencies["source"], self.memory_source)
        self.assertIs(dependencies["controller"], controller)
        self.assertIs(
            dependencies["automated_cursor_position_callback"], cursor_callback
        )
        self.assertIs(dependencies["runtime_log"], runtime_log)

    def test_decision_and_disallowed_live_input_both_remain_dry_run(self):
        for command, live_execution in (("decision", True), ("execute", False)):
            with self.subTest(command=command, live_execution=live_execution):
                result = self.service.prepare_step(
                    replace(self.settings, live_execution=live_execution),
                    self.observation_json,
                    self.candidates_json,
                    command,
                )
                self.assertTrue(result.dry_run)

    def test_invalid_candidate_document_does_not_replace_the_previous_source(self):
        original = ScreenObservation("previous", 320, 240)
        self.memory_source.update(original, [])

        with self.assertRaisesRegex(ValueError, "候補の配列"):
            self.service.prepare_step(
                self.settings,
                self.observation_json,
                json.dumps({"action_id": "start"}),
                "execute",
            )

        observation, candidates = self.memory_source.read()
        self.assertIs(observation, original)
        self.assertEqual(candidates, [])
        self.assertEqual(self.composition.evaluations, [])

    # {
    #   "責務": {"_pipeline_candidates": "画面準備で登録した内容から、実物の判断処理が使う候補を読み出す"},
    #   "処理": ["一時フォルダに実物のDecisionPipelineを作る", "指定があれば追加のOCR結果を渡して候補を読む", "資源を閉じる"],
    #   "引数": {"ocr_texts": "判断処理へ追加で渡すOCR結果。Noneなら渡さない"},
    #   "戻り値": {"candidates": "判断処理が判断に使う候補一覧"}
    # }
    def _pipeline_candidates(self, ocr_texts=None):
        with tempfile.TemporaryDirectory() as directory:
            pipeline = DecisionPipeline(self.memory_source, Path(directory))
            try:
                _observation, candidates = pipeline._read_candidates(ocr_texts)
            finally:
                pipeline.close()
        return candidates

    # {
    #   "責務": {"test_pipeline_does_not_revive_candidates_withheld_for_an_id_collision": "IDの衝突で外した候補が判断側で戻らないことを検証する"},
    #   "処理": ["自動操作と画像が同じIDで別の対象になる観測を準備する", "画面準備と判断側の候補がどちらも空であることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_pipeline_does_not_revive_candidates_withheld_for_an_id_collision(self):
        observation = ScreenObservation(
            "title",
            640,
            640,
            features={"image_candidates": [self._box("start", "Quit", 490)]},
        )

        prepared = self.service.update_observation(
            observation, json.dumps([self._box("start", "Start", 0)])
        )

        self.assertEqual(prepared.candidates, [])
        self.assertEqual(self._pipeline_candidates(), [])

    # {
    #   "責務": {"test_pipeline_does_not_revive_candidates_withheld_for_capacity": "候補数の上限超過で保留した候補が判断側で戻らないことを検証する"},
    #   "処理": ["上限いっぱいの自動操作候補と画像候補1件を準備する", "画面準備と判断側の候補がどちらも空であることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_pipeline_does_not_revive_candidates_withheld_for_capacity(self):
        observation = ScreenObservation(
            "title",
            640000,
            640,
            features={"image_candidates": [self._box("image", "image", 0)]},
        )
        automation = [
            self._box(f"auto-{index}", f"auto-{index}", 1000 + index * 30)
            for index in range(MAX_CANDIDATES)
        ]

        prepared = self.service.update_observation(observation, json.dumps(automation))

        self.assertEqual(prepared.candidates, [])
        self.assertEqual(self._pipeline_candidates(), [])

    # {
    #   "責務": {"test_pipeline_uses_the_candidates_prepared_for_the_screen": "判断側の候補が画面準備の許可候補と一致することを検証する"},
    #   "処理": ["衝突しない自動操作と画像候補を準備する", "判断側の候補が同じ内容で、別の一覧であることを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_pipeline_uses_the_candidates_prepared_for_the_screen(self):
        observation = ScreenObservation(
            "title",
            640,
            640,
            features={"image_candidates": [self._box("quit", "Quit", 490)]},
        )

        prepared = self.service.update_observation(
            observation, json.dumps([self._box("start", "Start", 0)])
        )
        candidates = self._pipeline_candidates()

        self.assertEqual([item.action_id for item in candidates], ["start", "quit"])
        self.assertEqual(candidates, prepared.candidates)
        self.assertIsNot(candidates, self.memory_source.candidates)

    # {
    #   "責務": {"test_pipeline_rejects_extra_ocr_for_already_merged_candidates": "統合済みの候補へ追加のOCR結果を混ぜないことを検証する"},
    #   "処理": ["画面準備後に追加のOCR結果を渡す", "候補を作らずに失敗することを確認する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_pipeline_rejects_extra_ocr_for_already_merged_candidates(self):
        self.service.update_observation(ScreenObservation("title", 640, 640), "[]")

        with self.assertRaisesRegex(ValueError, "統合済み"):
            self._pipeline_candidates([])

    # {
    #   "責務": {"_box": "指定した位置のクリック候補データを作る"},
    #   "処理": ["横位置から中心座標と矩形を決める"],
    #   "引数": {"action_id": "候補ID", "label": "表示名", "left": "矩形の左端"},
    #   "戻り値": {"candidate": "候補JSONの1件"}
    # }
    def _box(self, action_id, label, left):
        return {
            "action_id": action_id,
            "kind": "click",
            "label": label,
            "x": left + 10,
            "y": 10,
            "bbox": [left, 0, 20, 20],
        }

    def test_unknown_command_is_rejected_before_settings_are_saved(self):
        with self.assertRaisesRegex(ValueError, "Unsupported session command"):
            self.service.prepare_step(
                self.settings,
                self.observation_json,
                self.candidates_json,
                "restart",
            )

        self.assertEqual(self.config_store.saved, [])


if __name__ == "__main__":
    unittest.main()
