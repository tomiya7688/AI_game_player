"""StateDeltaの数値状態が6軸のactual評価へ届くことを確認する（Issue #671）。"""

from pathlib import Path
import tempfile
import unittest

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.models import ScreenObservation
from ai_game_player.outcome_detectors import StateDeltaDetector
from ai_game_player.outcome_models import OutcomeEvidence
from ai_game_player.run_control import RunController
from ai_game_player.runtime.session_composition import (
    RuntimeComposition,
    SessionRuntimeConfiguration,
)
from ai_game_player.runtime_evaluation_adapter import RuntimeEvaluationAdapter
from ai_game_player.runtime_mode_config import RuntimeMode, RuntimeModeConfig
from tests.test_runtime_evaluation_adapter import (
    CANDIDATES,
    OBSERVATION,
    SCOPE,
    context,
    execution,
)


# {
#   "責務": "state_evidence: 数値状態の差分を持つ検出器の実根拠を作る",
#   "処理": "StateDeltaDetectorへbefore/afterの状態を渡す",
#   "引数": "before: 操作前の状態, after: 操作後の状態",
#   "戻り値": "OutcomeEvidence: state_deltaの根拠"
# }
def state_evidence(before, after):
    observations = [
        ScreenObservation("scene", 100, 80, features={"state": state})
        for state in (before, after)
    ]
    return StateDeltaDetector().detect(*observations)


# {
#   "責務": "project: 根拠を実行済みreceiptへ結び、次判断のprojectionを返す",
#   "処理": "同じadapterで元判断を束縛してから次判断を適用する",
#   "引数": "evidence: 操作結果の根拠の列, status: Outcomeの状態",
#   "戻り値": "dict: runtime-evaluation/v1の値"
# }
def project(evidence, status="changed"):
    adapter = RuntimeEvaluationAdapter(scope=SCOPE)
    before = context()
    adapter.apply(before, OBSERVATION)
    actual = execution(before, evidence, status=status)
    return adapter.apply(
        context(), OBSERVATION, actual, 0
    ).evaluation_projection.to_dict()


# {
#   "責務": "StateMetricProjectionTests: 指標から軸への投影と未確認の扱いを固定する",
#   "フィールド": []
# }
class StateMetricProjectionTests(unittest.TestCase):
    # {
    #   "責務": "axes_for: 状態差分一件の投影結果を検査して6軸を返す",
    #   "処理": "全体fallbackでないことも確認し、否定試験の空振りを防ぐ",
    #   "引数": "before: 操作前の状態, after: 操作後の状態",
    #   "戻り値": "dict: previous_actualの6軸"
    # }
    def axes_for(self, before, after):
        value = project([state_evidence(before, after)])
        self.assertNotEqual(value["reason"], "evaluation_unavailable")
        axes = value["previous_actual"]["axes"]
        self.assertTrue(axes["novelty"]["available"])
        return axes

    # {
    #   "責務": "test_each_metric_reaches_its_axis: 対象の全指標が対応する軸へ届くことを確認する",
    #   "処理": "符号・出所・版・低い支持率を指標ごとに照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_each_metric_reaches_its_axis(self):
        for metric, axis, before, after, value in (
            ("hp", "survival", 100, 20, -1),
            ("health", "survival", 20, 100, 1),
            ("lives", "survival", 3, 2, -1),
            ("score", "progress", 100, 110, 1),
            ("level", "progress", 2, 3, 1),
            ("currency", "resources", 50, 40, -1),
            ("resource", "resources", 5, 4, -1),
            ("resources", "resources", 1, 0.8, -0.2),
        ):
            with self.subTest(metric=metric):
                axes = self.axes_for({metric: before}, {metric: after})
                self.assertAlmostEqual(axes[axis]["value"], value)
                self.assertEqual(
                    axes[axis]["source_id"], f"observed_state_metric.{metric}"
                )
                self.assertEqual(axes[axis]["source_version"], "state-metric-axis.1")
                self.assertEqual(axes[axis]["evidence_kind"], "observed_metric")
                full = 0.9 * 0.95
                self.assertAlmostEqual(
                    axes[axis]["confidence"],
                    full if metric == "resources" else full * 0.5,
                )
                self.assertFalse(axes["irreversible_loss"]["available"])

    # {
    #   "責務": "test_aliases_count_once_and_disagreement_stays_unknown: 二重計上と食い違いを確認する",
    #   "処理": "別名は優先側一件だけを採用し、逆向きの指標は軸を未確認にする",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_aliases_count_once_and_disagreement_stays_unknown(self):
        axes = self.axes_for({"hp": 10, "health": 10}, {"hp": 9.5, "health": 9})
        self.assertAlmostEqual(axes["survival"]["value"], -0.5)
        self.assertEqual(axes["survival"]["source_id"], "observed_state_metric.hp")
        for before, after, axis in (
            ({"hp": 20, "lives": 3}, {"hp": 100, "lives": 2}, "survival"),
            ({"progress": 0.1, "score": 90}, {"progress": 0.6, "score": 0}, "progress"),
            ({"level": 1, "score": 90}, {"level": 2, "score": 0}, "progress"),
        ):
            with self.subTest(axis=axis):
                self.assertFalse(self.axes_for(before, after)[axis]["available"])

    # {
    #   "責務": "test_unusable_values_stay_unknown: 意味不明・非数値・欠測・巨大値を推測しないことを確認する",
    #   "処理": "対象軸がゼロ支持の未確認のまま、ほかの評価が残ることを照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unusable_values_stay_unknown(self):
        for before, after in (
            ({"hp": "100"}, {"hp": "20"}),
            ({"hp": True}, {"hp": False}),
            ({"hp": 100}, {"hp": None}),
            ({"hp": 100}, {"other": 1}),
            ({"combo": 1}, {"combo": 2}),
            ({"hp": 100}, {"hp": float("inf")}),
        ):
            with self.subTest(after=after):
                axes = self.axes_for(before, after)
                for axis in ("progress", "survival", "resources"):
                    self.assertFalse(axes[axis]["available"])
                    self.assertEqual(axes[axis]["confidence"], 0)

    # {
    #   "責務": "test_unchanged_alias_disagrees_with_change: 変化なしを同じ量の別名でだけ向きの判定に含むことを確認する",
    #   "処理": "別名の変化なしは軸を未確認にし、別の量の変化なし、欠測、無効値は判定に含まないことを照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unchanged_alias_disagrees_with_change(self):
        for before, after, axis in (
            ({"hp": 100, "health": 50}, {"hp": 80, "health": 50}, "survival"),
            ({"hp": 50, "health": 100}, {"hp": 50, "health": 80}, "survival"),
            (
                {"resources": 5, "resource": 5},
                {"resources": 4, "resource": 5},
                "resources",
            ),
        ):
            with self.subTest(before=before):
                self.assertFalse(self.axes_for(before, after)[axis]["available"])
        for before, after, axis, value in (
            ({"hp": 100, "lives": 3}, {"hp": 80, "lives": 3}, "survival", -1),
            ({"progress": 1, "score": 5}, {"progress": 1, "score": 9}, "progress", 1),
            ({"level": 2, "score": 5}, {"level": 2, "score": 4}, "progress", -1),
            (
                {"resources": 5, "currency": 5},
                {"resources": 4, "currency": 5},
                "resources",
                -1,
            ),
            ({"hp": 100, "health": None}, {"hp": 80, "health": None}, "survival", -1),
            (
                {"hp": 100, "health": "full"},
                {"hp": 80, "health": "full"},
                "survival",
                -1,
            ),
        ):
            with self.subTest(before=before):
                self.assertEqual(self.axes_for(before, after)[axis]["value"], value)

    # {
    #   "責務": "test_large_integer_delta_is_kept: floatで区別できない整数の差が残ることを確認する",
    #   "処理": "2**53から1増えた資源がactual評価へ届くことを照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_large_integer_delta_is_kept(self):
        axes = self.axes_for({"resources": 2**53}, {"resources": 2**53 + 1})
        self.assertEqual(axes["resources"]["value"], 1)

    # {
    #   "責務": "test_huge_integer_only_drops_its_metric: 巨大整数で全体がfallbackしないことを確認する",
    #   "処理": "検出器を通さず根拠を直接作り、ほかの指標が残ることを照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_huge_integer_only_drops_its_metric(self):
        evidence = OutcomeEvidence(
            "state_delta",
            "state_delta",
            "changed",
            0.9,
            0.95,
            "state_delta/v1",
            {
                "state_evidence_available": True,
                "changed_fields": {
                    "hp": {"before": 0, "after": 10**10000},
                    "lives": {"before": 3, "after": 2},
                },
            },
        )
        value = project([evidence])
        self.assertNotEqual(value["reason"], "evaluation_unavailable")
        self.assertEqual(
            value["previous_actual"]["axes"]["survival"]["source_id"],
            "observed_state_metric.lives",
        )

    # {
    #   "責務": "test_terminal_wins_in_either_order: 終端根拠が状態指標より優先されることを確認する",
    #   "処理": "根拠の両方の並び順で同じ値になることを照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_terminal_wins_in_either_order(self):
        state = state_evidence({"hp": 20, "score": 0}, {"hp": 100, "score": 1})
        terminal = OutcomeEvidence(
            "terminal_text", "terminal", "failure", 0.9, 0.95, "terminal_text/v1"
        )
        for evidence in ([terminal, state], [state, terminal]):
            axes = project(evidence, "failure")["previous_actual"]["axes"]
            for axis in ("progress", "survival"):
                self.assertEqual(axes[axis]["value"], -1)
                self.assertEqual(axes[axis]["source_id"], "observed_terminal_pattern")

    # {
    #   "責務": "test_real_session_projects_hp_loss_only_as_previous_actual: 実Session経路でHP減少が届くことを確認する",
    #   "処理": "実行と観測を通し、次判断のactualと候補仮説の分離を照合する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_real_session_projects_hp_loss_only_as_previous_actual(self):
        class Source:
            observation = ScreenObservation(
                "scene", 100, 80, features={"signature": "a", "state": {"hp": 100}}
            )

            def read(self):
                return self.observation, CANDIDATES

        class Backend:
            has_held_inputs = False

            def execute(self, candidate):
                return ExecutionResult(
                    candidate.action_id, True, "fixture", "non-OS input"
                )

        with tempfile.TemporaryDirectory() as directory:
            source = Source()
            control = RunController()
            runtime = RuntimeComposition().create_session_runtime(
                SessionRuntimeConfiguration(
                    "ローカル規則",
                    "",
                    "",
                    Path(directory),
                    True,
                    None,
                    "mouse",
                    None,
                    knowledge_scope=SCOPE,
                    runtime_mode=RuntimeModeConfig(RuntimeMode.INFERENCE_ONLY),
                ),
                source=source,
                controller=control,
            )
            runtime.pipeline.executor.dry_run = False
            runtime.pipeline.executor.live_executor = Backend()
            try:
                runtime.run_and_execute()
                source.observation = ScreenObservation(
                    "scene",
                    100,
                    80,
                    features={"signature": "b", "state": {"hp": 20}},
                )
                runtime.complete_execution_observation(
                    source.observation, expected_rearm_token=control.rearm_token
                )
                runtime.run()
                current = runtime.pipeline.engine.last_decision_context
                value = current.evaluation_projection.to_dict()
                self.assertEqual(
                    value["previous_actual"]["axes"]["survival"]["value"], -1
                )
                self.assertFalse(
                    any(
                        quality.available
                        for quality in current.evaluation_projection.candidate_qualities(
                            current.snapshot_id
                        ).values()
                    )
                )
            finally:
                runtime.close()


if __name__ == "__main__":
    unittest.main()
