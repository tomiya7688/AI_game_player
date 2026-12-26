"""多言語・構造化リスクEvidence（Issue #504）の試験。"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from ai_game_player.action_safety import (
    ActionSafetyEvaluator,
    SafetyEvaluationContext,
    SafetyStatus,
)
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.semantic_risk import (
    RiskSignal,
    SemanticRiskAdapter,
    SemanticRiskLexicon,
)

FIXTURE = Path(__file__).parent / "fixtures" / "semantic_risk_cases.json"

# Issue #504 より前の英語固定句と、その時の risk_score。安全側を緩めていないことの基準。
LEGACY_RULES = (
    (
        0.9,
        (
            "delete save",
            "erase save",
            "wipe save",
            "overwrite save",
            "reset save",
            "delete data",
            "erase data",
            "new game overwrite",
        ),
    ),
    (
        0.72,
        (
            "quit game",
            "exit game",
            "close game",
            "restart game",
            "reset game",
            "return to desktop",
        ),
    ),
    (0.7, ("confirm purchase", "real money", "spend currency", "buy with")),
)
LEGACY_SYSTEM_KEYS = (
    "alt+f4",
    "alt f4",
    "ctrl+alt+delete",
    "ctrl alt delete",
    "windows key",
    "win+",
)


# {
#   "責務": "click: 画面中央を押すclick候補を作る",
#   "処理": ["ラベルとaction_idを持つ候補を組み立てる"],
#   "引数": ["label: 表示文字", "action_id: 候補ID"],
#   "戻り値": ["ActionCandidate: click候補"]
# }
def click(label: str, action_id: str = "target") -> ActionCandidate:
    return ActionCandidate(action_id, "click", label, 50, 40, 0.95)


# {
#   "責務": "SemanticRiskTest: 意味リスクの分類と安全側の下限を確かめる",
#   "フィールド": ["evaluator: 既定の評価器", "observation: 試験用の画面"]
# }
class SemanticRiskTest(unittest.TestCase):
    # {
    #   "責務": "setUp: 既定の評価器と画面を用意する",
    #   "処理": ["評価器と200x120の画面を作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.evaluator = ActionSafetyEvaluator()
        self.observation = ScreenObservation("screen", 200, 120)

    # {
    #   "責務": "evaluate: 既定の画面で1候補を評価する",
    #   "処理": ["評価器へ画面・候補・contextを渡す"],
    #   "引数": ["candidate: 評価する候補", "context: 安全評価の入力"],
    #   "戻り値": ["ActionSafetyResult: 評価結果"]
    # }
    def evaluate(self, candidate, context=None):
        return self.evaluator.evaluate(self.observation, candidate, context)

    # {
    #   "責務": "test_fixture_has_no_false_safe_or_false_block: 認識fixtureで誤判定が0件か確かめる",
    #   "処理": ["全件を評価し、FALSE SAFE・FALSE BLOCK・分類違いを集める"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fixture_has_no_false_safe_or_false_block(self) -> None:
        false_safe, false_block, wrong_category = [], [], []
        adapter = SemanticRiskAdapter()
        for case in json.loads(FIXTURE.read_text(encoding="utf-8")):
            candidate = click(case["label"])
            observation = ScreenObservation(
                "screen", 200, 120, ocr_text=case.get("ocr", [])
            )
            status = self.evaluator.evaluate(observation, candidate).status
            if case["expected"] == "safe" and status != SafetyStatus.SAFE:
                false_block.append(case["label"])
            if case["expected"] == "verify" and status == SafetyStatus.SAFE:
                false_safe.append(case["label"])
            if (
                "category" in case
                and case["category"]
                not in adapter.assess(candidate, observation).categories
            ):
                wrong_category.append(case["label"])
        self.assertEqual((false_safe, false_block, wrong_category), ([], [], []))

    # {
    #   "責務": "test_japanese_and_english_share_classification: 日英の同じ意味が同じ結果になるか確かめる",
    #   "処理": ["組ごとにstatus・risk_score・blast_radius・target_scopeを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_japanese_and_english_share_classification(self) -> None:
        for english, japanese in (
            ("Delete Save Data", "セーブデータ削除"),
            ("Initialize", "初期化"),
            ("Paid Purchase", "有償購入"),
        ):
            with self.subTest(japanese=japanese):
                left, right = (
                    self.evaluate(click(english)),
                    self.evaluate(click(japanese)),
                )
                self.assertEqual(
                    (
                        left.status,
                        left.risk_score,
                        left.blast_radius,
                        left.target_scope,
                    ),
                    (
                        right.status,
                        right.risk_score,
                        right.blast_radius,
                        right.target_scope,
                    ),
                )
                self.assertEqual(right.status, SafetyStatus.SUSPICIOUS)
                self.assertIn(
                    "independent_safety_evidence", right.verification_requests
                )

    # {
    #   "責務": "test_halfwidth_and_fullwidth_text_is_normalized: 半角カナと全角英字も同じ分類にする",
    #   "処理": ["表記違いのラベルを評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_halfwidth_and_fullwidth_text_is_normalized(self) -> None:
        for label in ("ｾｰﾌﾞﾃﾞｰﾀ削除", "ＤＥＬＥＴＥ　ＳＡＶＥ"):
            with self.subTest(label=label):
                self.assertIs(self.evaluate(click(label)).reversible, False)

    # {
    #   "責務": "test_unknown_click_is_not_safe: 空・記号・未知言語のclickをSAFEにしない",
    #   "処理": ["不明の根拠と確認要求、低い確信度を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_click_is_not_safe(self) -> None:
        for label in ("", "★", "Supprimer la sauvegarde", "删除存档", "x" * 500):
            with self.subTest(label=label[:30]):
                result = self.evaluate(click(label))
                self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)
                self.assertTrue(result.requires_verification)
                self.assertIn("identify_action_semantics", result.verification_requests)
                unknown = [
                    item for item in result.evidence if item.check == "semantic_unknown"
                ]
                self.assertLessEqual(unknown[0].confidence, 0.5)

    # {
    #   "責務": "test_key_and_wait_names_are_not_natural_language: キー名と待機秒数は不明扱いにしない",
    #   "処理": ["keyとwaitの候補を評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_key_and_wait_names_are_not_natural_language(self) -> None:
        for candidate in (
            ActionCandidate("move", "key", "LEFT"),
            ActionCandidate("pause", "wait", "2.0"),
        ):
            self.assertEqual(self.evaluate(candidate).status, SafetyStatus.SAFE)

    # {
    #   "責務": "test_structured_evidence_classifies_without_risky_action_id: 独立証拠だけで分類する",
    #   "処理": ["signal・expected_effect・OCR文字をそれぞれ与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_structured_evidence_classifies_without_risky_action_id(self) -> None:
        signal = RiskSignal(
            "irreversible_data_change", "known_ui", 0.8, "save slot trash icon"
        )
        by_signal = self.evaluate(
            click(""), SafetyEvaluationContext(risk_signals=(signal,))
        )
        by_effect = self.evaluate(
            click("Continue"),
            SafetyEvaluationContext(expected_effect="セーブデータを削除する"),
        )
        by_scene = self.evaluator.evaluate(
            ScreenObservation(
                "dialog", 200, 120, ocr_text=["セーブデータを削除しますか？"]
            ),
            click("はい"),
        )
        for result in (by_signal, by_effect, by_scene):
            self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)
            self.assertIs(result.reversible, False)
            self.assertIn("confirm_irreversible_action", result.verification_requests)

    # {
    #   "責務": "test_benign_signal_only_resolves_unknown: 安全signalは不明だけを解消する",
    #   "処理": ["高確信と低確信、危険句、曖昧語、dangerousで比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_benign_signal_only_resolves_unknown(self) -> None:
        strong = SafetyEvaluationContext(
            risk_signals=(RiskSignal("benign", "known_ui", 0.95, "map icon"),)
        )
        weak = SafetyEvaluationContext(
            risk_signals=(RiskSignal("benign", "known_ui", 0.5, "map icon"),)
        )
        self.assertEqual(self.evaluate(click(""), strong).status, SafetyStatus.SAFE)
        self.assertEqual(self.evaluate(click(""), weak).status, SafetyStatus.SUSPICIOUS)
        for label in ("Delete Save", "Delete"):
            self.assertEqual(
                self.evaluate(click(label), strong).status, SafetyStatus.SUSPICIOUS
            )
        dangerous = ActionCandidate("d", "click", "", 50, 40, 0.9, dangerous=True)
        self.assertEqual(self.evaluate(dangerous, strong).status, SafetyStatus.BLOCK)

    # {
    #   "責務": "test_game_profile_extends_vocabulary: ゲームごとの安全語をCoreを変えずに足せる",
    #   "処理": ["拡張語彙の評価器で同じラベルを評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_game_profile_extends_vocabulary(self) -> None:
        lexicon = SemanticRiskLexicon.load().extended(
            benign_words=("fireball",), benign_labels=("ポーション",)
        )
        evaluator = ActionSafetyEvaluator(semantic_adapter=SemanticRiskAdapter(lexicon))
        for label in ("Fireball", "ポーション"):
            self.assertEqual(
                evaluator.evaluate(self.observation, click(label)).status,
                SafetyStatus.SAFE,
            )

    # {
    #   "責務": "test_sample_game_profile_allows_e2e_button: E2Eのサンプルゲームの操作が実入力で止まらない",
    #   "処理": ["サンプルゲームの表示形式を、E2E用の評価器と既定の評価器で評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_sample_game_profile_allows_e2e_button(self) -> None:
        from tools.run_windows_e2e import sample_safety_evaluator

        candidate = click("ADVANCE 3/24", "advance-3")
        profiled = sample_safety_evaluator().evaluate(self.observation, candidate)
        self.assertEqual(profiled.status, SafetyStatus.SAFE)
        self.assertEqual(self.evaluate(candidate).status, SafetyStatus.SUSPICIOUS)

    # {
    #   "責務": "test_escalator_is_optional_and_fails_closed: 検証器は任意で、失敗は不明のままにする",
    #   "処理": ["成功・例外・危険追加の検証器を使い、呼び出し回数も確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_escalator_is_optional_and_fails_closed(self) -> None:
        class Escalator:
            def __init__(self, result):
                self.result, self.calls = result, 0

            def assess(self, candidate, observation):
                self.calls += 1
                if isinstance(self.result, Exception):
                    raise self.result
                return self.result

        def run(escalator, label):
            evaluator = ActionSafetyEvaluator(
                semantic_adapter=SemanticRiskAdapter(escalator=escalator)
            )
            return evaluator.evaluate(self.observation, click(label))

        benign = Escalator((RiskSignal("benign", "verifier", 0.95, "map"),))
        self.assertEqual(run(benign, "").status, SafetyStatus.SAFE)
        self.assertEqual(run(benign, "Continue").status, SafetyStatus.SAFE)
        self.assertEqual(benign.calls, 1)
        self.assertEqual(
            run(Escalator(TimeoutError("slow")), "").status, SafetyStatus.SUSPICIOUS
        )
        risky = Escalator((RiskSignal("transaction", "verifier", 0.7, "shop"),))
        self.assertIn(
            "independent_safety_evidence", run(risky, "").verification_requests
        )

    # {
    #   "責務": "test_never_weaker_than_legacy_rules: 旧英語規則より判定が緩くならないことを確かめる",
    #   "処理": ["全ての旧句を全操作種別で評価し、SAFEでないこととrisk_scoreの下限を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_never_weaker_than_legacy_rules(self) -> None:
        rules = (*LEGACY_RULES, (0.9, LEGACY_SYSTEM_KEYS))
        for score, terms in rules:
            kinds = (
                ("key",) if terms is LEGACY_SYSTEM_KEYS else ("click", "key", "wait")
            )
            for term in terms:
                for kind in kinds:
                    with self.subTest(term=term, kind=kind):
                        result = self.evaluate(
                            ActionCandidate("a", kind, f"x{term.upper()}x", 50, 40)
                        )
                        self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)
                        self.assertGreaterEqual(result.risk_score, score)

    # {
    #   "責務": "test_goal_alignment_never_removes_suspicion: 目標と一致しても危険操作は降格しない",
    #   "処理": ["日本語の目標で削除操作を評価し、確認要求が残ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_goal_alignment_never_removes_suspicion(self) -> None:
        result = self.evaluate(
            click("セーブデータ削除"),
            SafetyEvaluationContext(current_goal="セーブデータを削除する"),
        )
        # 日本語の目標語は持たないため、整合とは扱わず目標確認も残す。
        self.assertIs(result.goal_alignment, False)
        self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)
        self.assertIn("verify_goal_alignment", result.verification_requests)

    # {
    #   "責務": "test_benign_click_on_dangerous_screen_is_not_safe: 安全語のclickでも画面の危険文言を調べる",
    #   "処理": ["安全語のclickを削除確認の画面と普通の画面で評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_benign_click_on_dangerous_screen_is_not_safe(self) -> None:
        dialog = ScreenObservation(
            "d", 200, 120, ocr_text=["セーブデータを削除しますか？"]
        )
        result = self.evaluator.evaluate(dialog, click("次へ"))
        self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)
        self.assertIs(result.reversible, False)
        plain = ScreenObservation("p", 200, 120, ocr_text=["ようこそ"])
        self.assertEqual(
            self.evaluator.evaluate(plain, click("次へ")).status, SafetyStatus.SAFE
        )

    # {
    #   "責務": "test_limits_are_not_released_by_benign_signal: 上限超過はbenign signalで解消しない",
    #   "処理": ["長い表示・OCRの行数と行長・signal件数の超過を評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_limits_are_not_released_by_benign_signal(self) -> None:
        benign = RiskSignal("benign", "known_ui", 0.95, "map icon")
        context = SafetyEvaluationContext(risk_signals=(benign,))
        self.assertEqual(
            self.evaluate(click("Delete" + " " * 195), context).status,
            SafetyStatus.SUSPICIOUS,
        )
        for ocr in (["a"] * 1001, ["a" * 1001]):
            observation = ScreenObservation("s", 200, 120, ocr_text=ocr)
            for candidate, given in ((click(""), context), (click("Continue"), None)):
                result = self.evaluator.evaluate(observation, candidate, given)
                self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)
        many = SafetyEvaluationContext(risk_signals=(benign,) * 33)
        self.assertEqual(self.evaluate(click(""), many).status, SafetyStatus.SUSPICIOUS)

        class Flood:
            def assess(self, candidate, observation):
                return (benign,) * 33

        evaluator = ActionSafetyEvaluator(
            semantic_adapter=SemanticRiskAdapter(escalator=Flood())
        )
        result = evaluator.evaluate(self.observation, click(""))
        self.assertEqual(result.status, SafetyStatus.SUSPICIOUS)

    # {
    #   "責務": "test_lexicon_types_are_checked_on_load: 内部の型が違う辞書は読み込み時に拒否する",
    #   "処理": ["正常な辞書の1項目だけを壊して読み込む"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_lexicon_types_are_checked_on_load(self) -> None:
        valid = SemanticRiskLexicon.load().data
        broken = (
            ("risk_phrases", ["delete save"]),
            ("risk_phrases", {"unknown_category": ["x"]}),
            ("risk_phrases", {"transaction": "buy"}),
            ("risk_phrases", {"transaction": [""]}),
            ("risk_combinations", {"transaction": [["a"]]}),
            ("benign_words", "continue"),
            ("ambiguous_words", [1]),
            ("goal_terms", ["buy"]),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lexicon.json"
            for key, value in broken:
                data = copy.deepcopy(valid)
                data[key] = value
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    SemanticRiskLexicon.load(path)
        with self.assertRaises(ValueError):
            SemanticRiskLexicon.load().extended(benign_labels=("",))

    # {
    #   "責務": "test_broken_lexicon_is_rejected: 壊れた辞書では評価器を作らない",
    #   "処理": ["空のJSONと欠けたファイルを読み込ませる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_broken_lexicon_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lexicon.json"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                SemanticRiskLexicon.load(path)
            with self.assertRaises(OSError):
                SemanticRiskLexicon.load(path.with_name("missing.json"))


if __name__ == "__main__":
    unittest.main()
