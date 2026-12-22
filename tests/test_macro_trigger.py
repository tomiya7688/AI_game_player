import ast
import unittest
from pathlib import Path

from ai_game_player.candidate_category import (
    SemanticCategory,
    categorize,
    categorize_candidates,
)
from ai_game_player.macro_trigger import (
    MICRO_ABSTAIN_LIMIT,
    NO_PROGRESS_ACTION_LIMIT,
    GoalEvent,
    MacroTriggerMonitor,
    TriggerEvidence,
    TriggerReason,
)
from ai_game_player.models import ActionCandidate
from ai_game_player.state_class import StateClassifier


SOURCE = Path(__file__).resolve().parents[1] / "src" / "ai_game_player"
# 場面Aと、Aから1bit・2bitだけ揺れた値、まったく別の場面BとC。
A = "0000000000000000"
A_JITTER_1 = "0000000000000001"
A_JITTER_2 = "0000000000000600"
B = "ffffffff00000000"
C = "00000000ffffffff"


# {
#   "責務": "試験用の状態を作る。",
#   "処理": ["ハッシュと署名を入れた辞書を返す"],
#   "引数": {"perceptual_hash": "dHash", "signature": "画素の署名", "screen_id": "画面名"},
#   "戻り値": {"dict": "DecisionContext.state の必要な項目"}
# }
def state(perceptual_hash: str, signature: str = "", screen_id: str = "screen") -> dict:
    return {
        "screen_id": screen_id,
        "perceptual_hash": perceptual_hash,
        "signature": signature,
    }


# {
#   "責務": "監視役に観測1件を渡す。",
#   "処理": ["証拠を作って observe を呼ぶ", "理由の一覧に変換する"],
#   "引数": {"monitor": "監視役", "perceptual_hash": "dHash", "now_ms": "時刻", "options": "TriggerEvidence の追加項目"},
#   "戻り値": {"tuple": "成立した理由。事象が無ければ空"}
# }
def step(
    monitor: MacroTriggerMonitor, perceptual_hash: str, now_ms: int, **options
) -> tuple[TriggerReason, ...]:
    options.setdefault("episode_generation", 1)
    trigger = monitor.observe(
        state(perceptual_hash), TriggerEvidence(now_ms=now_ms, **options)
    )
    return () if trigger is None else trigger.reasons


# {
#   "責務": {"StateClassifierTest": "state class の安定性と上限を検証する。"},
#   "フィールド": {}
# }
class StateClassifierTest(unittest.TestCase):
    # {
    #   "責務": "同じ状態と揺れが同じ class になることを確かめる。",
    #   "処理": ["揺れを含む列を分類する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_same_and_jittered_states_share_a_class(self):
        classifier = StateClassifier()
        classes = [
            classifier.classify(state(value, signature=str(index)))
            for index, value in enumerate((A, A_JITTER_1, A, A_JITTER_2, A))
        ]
        self.assertEqual(len(set(classes)), 1)
        self.assertNotEqual(classifier.classify(state(B)), classes[0])

    # {
    #   "責務": "同じ入力列が同じ結果になり、画面名が違えば別になることを確かめる。",
    #   "処理": ["2つの分類器で同じ列を分類する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_deterministic_and_scoped_by_screen(self):
        inputs = [state(A), state(B), state(A, screen_id="other"), state(A)]
        first = [StateClassifier().classify(value) for value in inputs]
        classifier = StateClassifier()
        second = [classifier.classify(value) for value in inputs]
        self.assertEqual(first, ["state-000001"] * 4)
        self.assertEqual(
            second, ["state-000001", "state-000002", "state-000003", "state-000001"]
        )

    # {
    #   "責務": "ハッシュが無い場合の完全一致と、上限超過時の番号の非再利用を確かめる。",
    #   "処理": ["署名だけの状態を分類する", "上限1の分類器を使う"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_signature_fallback_and_bounded_eviction(self):
        classifier = StateClassifier(max_classes=1)
        first = classifier.classify(state("", "x"))
        self.assertEqual(classifier.classify(state("zz", "x")), first)
        self.assertNotEqual(classifier.classify(state("", "y")), first)
        self.assertEqual(classifier.classify(state("", "x")), "state-000003")


# {
#   "責務": {"CandidateCategoryTest": "意味カテゴリの決定的な付与を検証する。"},
#   "フィールド": {}
# }
class CandidateCategoryTest(unittest.TestCase):
    # {
    #   "責務": "代表的な表示名がカテゴリになることを確かめる。",
    #   "処理": ["表の各組を照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_labels_map_to_categories(self):
        cases = {
            ("click", "Buy"): SemanticCategory.PURCHASE,
            ("click", "攻撃"): SemanticCategory.ATTACK,
            ("click", "戻る"): SemanticCategory.BACK,
            ("click", "ＮＥＸＴ"): SemanticCategory.ADVANCE,
            ("click", "OK"): SemanticCategory.CONFIRM,
            ("click", "Settings"): SemanticCategory.MENU,
            ("key", "UP"): SemanticCategory.MOVE,
            ("wait", "START"): SemanticCategory.WAIT,
            ("click", "background"): SemanticCategory.UNKNOWN,
        }
        for (kind, label), expected in cases.items():
            with self.subTest(label=label):
                self.assertIs(categorize(kind, label), expected)

    # {
    #   "責務": "対応表が kind とカテゴリを別に持つことを確かめる。",
    #   "処理": ["候補1件を分類する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mapping_keeps_kind_separate(self):
        result = categorize_candidates([ActionCandidate("a", "click", "Start")])
        self.assertEqual(result["a"].kind, "click")
        self.assertIs(result["a"].category, SemanticCategory.ADVANCE)


# {
#   "責務": {"MacroTriggerMonitorTest": "Trigger の成立条件、デバウンス、統合、不応期を検証する。"},
#   "フィールド": {}
# }
class MacroTriggerMonitorTest(unittest.TestCase):
    # {
    #   "責務": "最初の1回だけ no_valid_prior が出て、揺れでは何も出ないことを確かめる。",
    #   "処理": ["不応期なしで揺れの列を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_first_observation_then_jitter_is_silent(self):
        monitor = MacroTriggerMonitor(refractory_ms=0)
        self.assertEqual(step(monitor, A, 0), (TriggerReason.NO_VALID_PRIOR,))
        for now, value in enumerate((A_JITTER_1, A, A_JITTER_2, B, A, C, A), start=1):
            self.assertEqual(step(monitor, value, now), ())

    # {
    #   "責務": "連続2観測で場面の変化が確定し、prior の有無で理由が変わることを確かめる。",
    #   "処理": ["場面を切り替える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_scene_change_needs_two_observations(self):
        monitor = MacroTriggerMonitor(refractory_ms=0)
        step(monitor, A, 0)
        first_class = monitor.confirmed_state_class
        self.assertEqual(step(monitor, B, 1), ())
        self.assertEqual(
            step(monitor, B, 2),
            (TriggerReason.NO_VALID_PRIOR, TriggerReason.SCENE_CHANGED),
        )
        self.assertNotEqual(monitor.confirmed_state_class, first_class)
        step(monitor, C, 3, has_valid_prior=True)
        self.assertEqual(
            step(monitor, C, 4, has_valid_prior=True),
            (TriggerReason.SCENE_CHANGED,),
        )

    # {
    #   "責務": "prior の失効だけでは事象が出ないことを確かめる。",
    #   "処理": ["同じ場面で prior を失う"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expired_prior_alone_does_not_trigger(self):
        monitor = MacroTriggerMonitor(refractory_ms=0)
        self.assertEqual(step(monitor, A, 0, has_valid_prior=True), ())
        self.assertEqual(step(monitor, A, 100_000), ())

    # {
    #   "責務": "停滞と連続棄権がしきい値で1回だけ成立することを確かめる。",
    #   "処理": ["しきい値の前後を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stall_and_abstain_fire_once_at_threshold(self):
        monitor = MacroTriggerMonitor(refractory_ms=0)
        step(monitor, A, 0)
        limit = NO_PROGRESS_ACTION_LIMIT
        self.assertEqual(step(monitor, A, 1, unchanged_action_count=limit - 1), ())
        self.assertEqual(
            step(monitor, A, 2, unchanged_action_count=limit),
            (TriggerReason.NO_PROGRESS,),
        )
        self.assertEqual(step(monitor, A, 3, unchanged_action_count=limit + 1), ())
        results = [
            step(monitor, A, 10 + index, micro_abstained=True)
            for index in range(MICRO_ABSTAIN_LIMIT + 1)
        ]
        expected = [()] * (MICRO_ABSTAIN_LIMIT - 1)
        expected += [(TriggerReason.MICRO_ABSTAIN,), ()]
        self.assertEqual(results, expected)

    # {
    #   "責務": "理由を変えても不応期を回避できず、保留が1件にまとまることを確かめる。",
    #   "処理": ["不応期中に別の理由を成立させる", "明けた後の観測を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_refractory_is_global_and_merges_pending_reasons(self):
        monitor = MacroTriggerMonitor(refractory_ms=1000)
        step(monitor, A, 0)
        self.assertEqual(step(monitor, B, 100, goal_events=(GoalEvent.SUGGESTION,)), ())
        self.assertEqual(step(monitor, B, 200), ())
        self.assertEqual(step(monitor, B, 999), ())
        trigger = monitor.observe(state(B), TriggerEvidence(1000, 1, goal_ref="g"))
        self.assertEqual(
            trigger.reasons,
            (
                TriggerReason.NO_VALID_PRIOR,
                TriggerReason.SCENE_CHANGED,
                TriggerReason.GOAL_EVENT,
            ),
        )
        self.assertEqual((trigger.trigger_id, trigger.goal_ref), (2, "g"))
        self.assertEqual(trigger.state_class, monitor.confirmed_state_class)
        self.assertEqual(step(monitor, B, 1001), ())
        self.assertEqual(monitor.metrics()["triggers"], 2)
        self.assertEqual(monitor.metrics()["deferred_by_refractory"], 3)

    # {
    #   "責務": "保留中に解消した理由が捨てられることを確かめる。",
    #   "処理": ["不応期中に停滞し、解消してから不応期を明ける"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_resolved_pending_reason_is_dropped(self):
        monitor = MacroTriggerMonitor(refractory_ms=1000)
        step(monitor, A, 0)
        step(monitor, A, 1, unchanged_action_count=NO_PROGRESS_ACTION_LIMIT)
        self.assertEqual(step(monitor, A, 2000), ())

    # {
    #   "責務": "終了状態では出さず、次の episode を最初の観測として扱うことを確かめる。",
    #   "処理": ["終了状態で提案を受け、次の episode を始める"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_terminal_is_silent_and_next_episode_starts_over(self):
        monitor = MacroTriggerMonitor(refractory_ms=0)
        step(monitor, A, 0)
        suggestion = (GoalEvent.SUGGESTION,)
        self.assertEqual(step(monitor, B, 1, terminal=True, goal_events=suggestion), ())
        self.assertEqual(
            step(monitor, A, 2, episode_generation=2),
            (TriggerReason.NO_VALID_PRIOR, TriggerReason.GOAL_EVENT),
        )

    # {
    #   "責務": "時刻の逆戻りが拒否されることを確かめる。",
    #   "処理": ["古い時刻を渡す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_clock_must_not_go_backwards(self):
        monitor = MacroTriggerMonitor()
        step(monitor, A, 10)
        with self.assertRaises(ValueError):
            step(monitor, A, 9)

    # {
    #   "責務": "検出部品が、モデル呼出しや未接続部品に依存しないことを確かめる。",
    #   "処理": ["3つのソースの import 文を読み、許可した標準ライブラリと内部モジュールだけかを調べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_detection_imports_no_model_or_unconnected_parts(self):
        allowed = {
            "__future__",
            "collections",
            "collections.abc",
            "dataclasses",
            "enum",
            "re",
            "typing",
            "unicodedata",
            "ai_game_player.perceptual_hasher",
            "ai_game_player.state_class",
        }
        for name in ("state_class", "candidate_category", "macro_trigger"):
            tree = ast.parse((SOURCE / f"{name}.py").read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom):
                    imported.add(node.module)
            self.assertLessEqual(imported, allowed, name)


if __name__ == "__main__":
    unittest.main()
