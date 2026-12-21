import ast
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

# モデル系を示す語。import 先の候補名の最後の語にこの語を含むものを、モデル系の import とみなす。
# models は データ型のみのモジュールなので、ここには含めない。
_MODEL_WORDS = ("provider", "planner", "ocr", "ollama", "llm", "vlm")


# 関数 _import_candidates は、ソースの import 文から import 先の候補名を集める。


# {
#   "責務": "ソースの import 文から、モデル系の判定に使う候補名を集める。",
#   "処理": ["ast.parse で構文木を作る", "ast.Import の alias.name を集める", "ast.ImportFrom の module（None は除外）を集める", "from pkg import name の pkg.name を集める"],
#   "引数": {"source": "検査するPythonソースの文字列"},
#   "戻り値": {"候補名": "import 先の名前の集合（モジュール名と pkg.name）"},
#   "副作用": [],
#   "エラー": {"SyntaxError": "ソースが構文として不正"},
#   "補足": ["括弧で複数行にまたがる import も ast が解析するため集められる。"]
# }
def _import_candidates(source: str) -> set[str]:
    candidates: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            candidates.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # 相対 import（module が None）の場合は、名前だけを候補にする。
            if node.module is not None:
                candidates.add(node.module)
            for alias in node.names:
                candidates.add(
                    f"{node.module}.{alias.name}" if node.module else alias.name
                )
    return candidates


# 関数 _model_import_violations は、ソースがモデル系の import を含む候補名の一覧を返す。


# {
#   "責務": "ソースがモデル系モジュールを import しているかを判定する。",
#   "処理": ["_import_candidates で候補名を集める", "候補名の最後の語を小文字にする", "モデル系の語を部分文字列として含む候補を集める"],
#   "引数": {"source": "検査するPythonソースの文字列"},
#   "戻り値": {"違反の候補名": "モデル系として検出した候補名の一覧（名前順）。無ければ []"},
#   "副作用": [],
#   "エラー": {"SyntaxError": "ソースが構文として不正"},
#   "補足": ["禁止語は _MODEL_WORDS を参照する。"]
# }
def _model_import_violations(source: str) -> list[str]:
    found: list[str] = []
    for candidate in _import_candidates(source):
        last = candidate.rsplit(".", 1)[-1].lower()
        if any(word in last for word in _MODEL_WORDS):
            found.append(candidate)
    return sorted(found)


# クラス JudgeLayerTest は、判断機の宣言・登録簿・Game Profile・依存の検査を確かめるテストを束ねる。


# {
#   "責務": {"JudgeLayerTest": "判断機の宣言の検証（テスト1〜15）を確かめる。"},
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
    #   "処理": ["実操作の3ファイルを ast で解析し、モデル系の import が無いことを確かめる。"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": ["複数行の import も検出する。"]
    # }
    def test_13_action_modules_do_not_import_model_modules(self) -> None:
        src = Path(__file__).resolve().parents[1] / "src" / "ai_game_player"
        for module_name in ("action_executor", "windows_input", "execution_receipt"):
            path = src / f"{module_name}.py"
            with self.subTest(module=module_name):
                # ファイルが無い場合は作らず、失敗させる。
                self.assertTrue(
                    path.is_file(), f"ファイルがありません: {module_name}.py"
                )
                violations = _model_import_violations(path.read_text(encoding="utf-8"))
                self.assertEqual(
                    violations, [], f"モデル系の import: {module_name}.py {violations}"
                )

    # {
    #   "責務": "モデル系 import の検出器が、複数行の import と ocr 系の import を検出し、models は検出しないことを確かめる。",
    #   "処理": ["複数行の provider の import を検出する", "ocr_recognizer の import を検出する", "models の import は検出しないことを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": ["検出器の試験用の合成ソースを使う。"]
    # }
    def test_14_import_detector_finds_model_imports_only(self) -> None:
        multiline = "from ai_game_player import (\n    provider,\n)\n"
        ocr = "from ai_game_player.ocr_recognizer import TesseractOcrRecognizer\n"
        models = "from ai_game_player.models import ActionCandidate\n"
        self.assertNotEqual(_model_import_violations(multiline), [])
        self.assertNotEqual(_model_import_violations(ocr), [])
        self.assertEqual(_model_import_violations(models), [])

    # {
    #   "責務": "想定の所要時間が負の宣言が違反になり、0 は違反にならないことを確かめる。",
    #   "処理": ["expected_latency_ms=-1 を検証し、違反になることを確かめる", "expected_latency_ms=0 を検証し、違反が無いことを確かめる"],
    #   "引数": {},
    #   "戻り値": [],
    #   "副作用": [],
    #   "エラー": {"AssertionError": "期待と異なる結果"},
    #   "補足": ["SYNC と deadline_ms=1000 の条件で確かめる。"]
    # }
    def test_15_negative_expected_latency_is_violation(self) -> None:
        self.assertNotEqual(
            validate_declaration(self._decl(expected_latency_ms=-1)), []
        )
        self.assertEqual(validate_declaration(self._decl(expected_latency_ms=0)), [])


if __name__ == "__main__":
    unittest.main()
