import re
import unittest
from pathlib import Path

from ai_game_player.judge_layer import (
    GameProfile,
    JudgeDeclaration,
    JudgeLayer,
    JudgeRegistry,
    SyncMode,
    find_model_calls_from_actuation,
    resolve_game_profile,
    validate_declaration,
)


# クラス JudgeLayerTest は、判断機の宣言・登録簿・Game Profile・依存の検査を確かめるテストを束ねる。
# {
#   "責務": {"JudgeLayerTest": "判断機の宣言の検証（テスト1〜13）を確かめる。"},
#   "フィールド": {},
#   "補足": ["実機や外部モデルは呼ばない。"]
# }
class JudgeLayerTest(unittest.TestCase):
    # メソッド _decl は、テスト用の判断機の宣言を作る。
    # {
    #   "責務": "テストで使う宣言を既定値つきで作る。",
    #   "処理": ["既定値を与えて JudgeDeclaration を作る"],
    #   "引数": {
    #     "name": "判断機の名前",
    #     "layer": "属する層",
    #     "sync_mode": "同期方式",
    #     "deadline_ms": "期限の目安（ミリ秒）",
    #     "expected_latency_ms": "想定の所要時間（ミリ秒）",
    #     "uses_model": "モデルを使うか"
    #   },
    #   "戻り値": {"JudgeDeclaration": "作成した宣言"},
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def _decl(
        self,
        name: str = "judge",
        layer: JudgeLayer = JudgeLayer.MICRO,
        sync_mode: SyncMode = SyncMode.SYNC,
        deadline_ms: int = 1000,
        expected_latency_ms: int = 10,
        uses_model: bool = False,
    ) -> JudgeDeclaration:
        return JudgeDeclaration(
            name=name,
            layer=layer,
            sync_mode=sync_mode,
            deadline_ms=deadline_ms,
            expected_latency_ms=expected_latency_ms,
            uses_model=uses_model,
        )

    # {
    #   "責務": "有効な宣言は違反が無いことを確かめる。",
    #   "処理": ["recognition/async と micro/sync の宣言を検証し、違反が無いことを確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_01_valid_declarations_have_no_violations(self) -> None:
        recognition = self._decl(
            "heavy_ocr", JudgeLayer.RECOGNITION, SyncMode.ASYNC, 5000, 3000, True
        )
        micro = self._decl("micro_judge", JudgeLayer.MICRO, SyncMode.SYNC, 1000, 10)
        self.assertEqual(validate_declaration(recognition), [])
        self.assertEqual(validate_declaration(micro), [])

    # {
    #   "責務": "空の name（空白だけを含む）が違反になることを確かめる。",
    #   "処理": ["空文字と空白だけの name を検証する。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_02_empty_name_is_violation(self) -> None:
        self.assertNotEqual(validate_declaration(self._decl(name="")), [])
        self.assertNotEqual(validate_declaration(self._decl(name="  ")), [])

    # {
    #   "責務": "deadline_ms が 0 の宣言が違反になることを確かめる。",
    #   "処理": ["deadline_ms=0 を検証する。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_03_zero_deadline_is_violation(self) -> None:
        self.assertNotEqual(validate_declaration(self._decl(deadline_ms=0)), [])

    # {
    #   "責務": "sync で想定時間が期限を超えると違反、async と anytime は違反にならないことを確かめる。",
    #   "処理": ["sync の超過を検証し、async と anytime は違反が無いことを確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_04_sync_latency_over_deadline_is_violation(self) -> None:
        self.assertNotEqual(
            validate_declaration(
                self._decl(
                    sync_mode=SyncMode.SYNC, deadline_ms=10, expected_latency_ms=11
                )
            ),
            [],
        )
        for mode in (SyncMode.ASYNC, SyncMode.ANYTIME):
            with self.subTest(mode=mode):
                decl = self._decl(
                    layer=JudgeLayer.RECOGNITION,
                    sync_mode=mode,
                    deadline_ms=10,
                    expected_latency_ms=11,
                )
                self.assertEqual(validate_declaration(decl), [])

    # {
    #   "責務": "actuation で uses_model が真の宣言が違反になることを確かめる。",
    #   "処理": ["actuation かつ uses_model=True を検証する。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_05_actuation_with_model_is_violation(self) -> None:
        decl = self._decl(layer=JudgeLayer.ACTUATION, uses_model=True)
        self.assertNotEqual(validate_declaration(decl), [])

    # {
    #   "責務": "actuation で sync 以外の宣言が違反になることを確かめる。",
    #   "処理": ["actuation の async と anytime を検証する。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_06_actuation_non_sync_is_violation(self) -> None:
        for mode in (SyncMode.ASYNC, SyncMode.ANYTIME):
            with self.subTest(mode=mode):
                decl = self._decl(layer=JudgeLayer.ACTUATION, sync_mode=mode)
                self.assertNotEqual(validate_declaration(decl), [])

    # {
    #   "責務": "macro で async 以外の宣言が違反になり、async は違反にならないことを確かめる。",
    #   "処理": ["macro の sync と anytime を検証し、async は違反が無いことを確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_07_macro_non_async_is_violation(self) -> None:
        for mode in (SyncMode.SYNC, SyncMode.ANYTIME):
            with self.subTest(mode=mode):
                decl = self._decl(layer=JudgeLayer.MACRO, sync_mode=mode)
                self.assertNotEqual(validate_declaration(decl), [])
        self.assertEqual(
            validate_declaration(
                self._decl(layer=JudgeLayer.MACRO, sync_mode=SyncMode.ASYNC)
            ),
            [],
        )

    # {
    #   "責務": "登録簿が無効な宣言と同じ名前の再登録を ValueError で拒否することを確かめる。",
    #   "処理": ["不正な宣言と同名の再登録を登録簿へ渡す。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_08_registry_rejects_invalid_and_duplicate(self) -> None:
        registry = JudgeRegistry()
        with self.assertRaises(ValueError):
            registry.register(self._decl(name="bad", deadline_ms=0))
        registry.register(self._decl(name="ok"))
        with self.assertRaises(ValueError):
            registry.register(self._decl(name="ok"))

    # {
    #   "責務": "登録簿で未宣言の名前が KeyError になり、宣言済みの名前は名前順で返ることを確かめる。",
    #   "処理": ["未宣言の名前の取得と、名前順の一覧を確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_09_registry_unknown_name_raises_key_error(self) -> None:
        registry = JudgeRegistry()
        registry.register(self._decl(name="b"))
        registry.register(self._decl(name="a"))
        with self.assertRaises(KeyError):
            registry.require("missing")
        self.assertEqual(registry.require("a").name, "a")
        self.assertEqual(registry.declared_names(), ["a", "b"])

    # {
    #   "責務": "GameProfile の解決で、未定義・不明な値が realtime になることを確かめる。",
    #   "処理": ["文字列・列挙子・None・不明な値を解決する。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_10_game_profile_resolution(self) -> None:
        self.assertIs(resolve_game_profile("turn_based"), GameProfile.TURN_BASED)
        self.assertIs(resolve_game_profile("realtime"), GameProfile.REALTIME)
        self.assertIs(
            resolve_game_profile(GameProfile.TURN_BASED), GameProfile.TURN_BASED
        )
        self.assertIs(resolve_game_profile(None), GameProfile.REALTIME)
        self.assertIs(resolve_game_profile("unknown"), GameProfile.REALTIME)
        self.assertIs(resolve_game_profile(42), GameProfile.REALTIME)

    # {
    #   "責務": "依存の検査が actuation から uses_model への辺だけを返すことを確かめる。",
    #   "処理": ["混在した辺の一覧で検査し、未登録の名前で KeyError になることを確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_11_dependency_check_returns_only_actuation_to_model_edges(self) -> None:
        registry = JudgeRegistry()
        registry.register(self._decl("act", JudgeLayer.ACTUATION))
        registry.register(
            self._decl(
                "model", JudgeLayer.RECOGNITION, SyncMode.ASYNC, 5000, 3000, True
            )
        )
        registry.register(self._decl("plain", JudgeLayer.MICRO))
        edges = [
            ("act", "model"),
            ("act", "plain"),
            ("plain", "model"),
            ("model", "act"),
        ]
        self.assertEqual(
            find_model_calls_from_actuation(registry, edges), [("act", "model")]
        )
        self.assertEqual(find_model_calls_from_actuation(registry, []), [])
        with self.assertRaises(KeyError):
            find_model_calls_from_actuation(registry, [("act", "unknown")])

    # {
    #   "責務": "既存部品（Baseline・Planner・実操作）の宣言が検証を通ることを確かめる。",
    #   "処理": ["既存モジュールの存在を確かめたうえで、それぞれの宣言を検証する。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_12_existing_components_declarations_pass_validation(self) -> None:
        src = Path(__file__).resolve().parents[1] / "src" / "ai_game_player"
        for module_name in ("baseline_provider", "bounded_planner", "action_executor"):
            with self.subTest(module=module_name):
                self.assertTrue((src / f"{module_name}.py").is_file())
        declarations = [
            self._decl("baseline_provider", JudgeLayer.MICRO, SyncMode.SYNC, 1000, 10),
            self._decl("bounded_planner", JudgeLayer.MICRO, SyncMode.SYNC, 1000, 10),
            self._decl(
                "action_executor", JudgeLayer.ACTUATION, SyncMode.SYNC, 1000, 10
            ),
        ]
        for decl in declarations:
            with self.subTest(name=decl.name):
                self.assertEqual(validate_declaration(decl), [])

    # {
    #   "責務": "実操作モジュールが、モデル系モジュールを import しないことを確かめる。",
    #   "処理": ["実操作の3ファイルの import 行にモデル系の語が無いことを確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": []
    # }
    def test_13_action_modules_do_not_import_model_modules(self) -> None:
        src = Path(__file__).resolve().parents[1] / "src" / "ai_game_player"
        import_line = re.compile(r"^\s*(from|import)\s")
        model_word = re.compile(r"ollama|provider|planner|llm|vlm", re.IGNORECASE)
        for module_name in ("action_executor", "windows_input", "execution_receipt"):
            path = src / f"{module_name}.py"
            with self.subTest(module=module_name):
                # ファイルが無い場合は作らず、失敗させる。
                self.assertTrue(
                    path.is_file(), f"ファイルがありません: {module_name}.py"
                )
                for line in path.read_text(encoding="utf-8").splitlines():
                    if import_line.match(line):
                        self.assertIsNone(
                            model_word.search(line), f"モデル系の import: {line}"
                        )


if __name__ == "__main__":
    unittest.main()
