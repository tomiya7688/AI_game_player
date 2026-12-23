import copy
import importlib.util
import json
import math
import unittest
from pathlib import Path

from tools import gameplay_capability_report as report

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "config" / "gameplay_capability_benchmark.schema.json"


# {
#   "責務": "テスト用の比較条件を作る",
#   "処理": ["既定の条件を作る", "指定された項目だけ差し替える"],
#   "引数": {"overrides": "差し替える条件キーと値"},
#   "戻り値": {"condition": "比較条件の辞書"}
# }
def _condition(**overrides):
    """テスト用の比較条件を作ります。"""
    base = {
        "hardware": "gpu-a",
        "training_budget": "budget-1",
        "observation_api": "structured-v1",
        "input_mode": "STRUCTURED_PUBLIC_STATE",
        "clock_profile": "clock-1",
    }
    base.update(overrides)
    return base


# {
#   "責務": "テスト用のManifestを作る",
#   "処理": ["既定の20seedとゲームを使う", "指定された項目だけ差し替える"],
#   "引数": {"seeds": "seed列", "games": "ゲーム定義の列"},
#   "戻り値": {"manifest": "Manifestの辞書"}
# }
def _manifest(seeds=None, games=None):
    """テスト用のManifestを作ります。"""
    return {
        "schema": "gameplay-capability-benchmark/v1",
        "manifest_version": "test-1",
        "source_sha": "a" * 40,
        "primary_metric": "return_mean",
        "games": games
        if games is not None
        else [{"game_id": "othello", "split": "dev", "rule_version": "r1"}],
        "training_games": ["othello"],
        "seeds": list(range(20)) if seeds is None else seeds,
        "agents": ["base", "candidate"],
        "comparisons": [["base", "candidate"]],
        "decision_thresholds": {"margin": 0.1},
        "bootstrap_seed": 7,
        "pre_registered_at": "2026-11-04T00:00:00Z",
    }


# {
#   "責務": "テスト用のEpisode記録を作る",
#   "処理": ["既定の完了記録を作る", "指定された項目だけ差し替える"],
#   "引数": {"seed": "seed", "agent": "相手ID", "value": "得点", "overrides": "差し替える項目"},
#   "戻り値": {"episode": "Episode記録の辞書"}
# }
def _episode(seed, agent, value, **overrides):
    """テスト用のEpisode記録を作ります。"""
    record = {
        "episode_id": f"ep-{agent}-{seed}",
        "game_id": "othello",
        "split": "dev",
        "seed": seed,
        "agent_id": agent,
        "outcome": "COMPLETED",
        "return_value": value,
        "elapsed_sec": 1.5,
        "memory_mb": 100.0,
        "failed_reason": None,
        "condition": _condition(),
        "trained_on_splits": [],
    }
    record.update(overrides)
    return record


# {
#   "責務": "20seedの対応した記録を作る（候補は基準より0.5高い）",
#   "処理": ["基準の得点を seed から決める", "候補は基準+0.5とする"],
#   "引数": {"seeds": "seed列"},
#   "戻り値": {"episodes": "Episode記録の配列"}
# }
def _paired_episodes(seeds=range(20)):
    """対応のある記録を作ります。"""
    episodes = []
    for seed in seeds:
        base_value = float(seed % 5)
        episodes.append(_episode(seed, "base", base_value))
        episodes.append(_episode(seed, "candidate", base_value + 0.5))
    return episodes


# {
#   "責務": "テスト用の対戦記録を作る",
#   "処理": ["既定のWIN記録を作る", "指定された項目だけ差し替える"],
#   "引数": {"match_id": "対戦ID", "result": "結果", "overrides": "差し替える項目"},
#   "戻り値": {"match": "対戦記録の辞書"}
# }
def _match(match_id, result="WIN", **overrides):
    """テスト用の対戦記録を作ります。"""
    record = {
        "match_id": match_id,
        "game_id": "othello",
        "referee_record_digest": "sha256:" + "b" * 64,
        "opponent_slot": "A",
        "opponent_opaque_id": "human-001",
        "opponent_kind": "human",
        "opponent_model_id": None,
        "mist_checkpoint_sha": "c" * 40,
        "mist_mode": "ZERO_ADAPTATION",
        "side": "FIRST",
        "paired_opening_id": None,
        "result": result,
        "rule_version": "othello-r1",
        "clock_profile_id": "clock-1",
        "input_mode": "STRUCTURED_PUBLIC_STATE",
    }
    record.update(overrides)
    return record


# {
#   "責務": "汎用の能力比較報告の挙動を検査する",
#   "フィールド": {"テストメソッド": "Manifestと記録から作る報告の性質を確かめる"}
# }
class GenericReportTest(unittest.TestCase):
    """汎用の能力比較報告のテストです。"""

    def test_twenty_seed_paired_delta_is_invariant_to_input_order(self):
        episodes = _paired_episodes()
        first = report.build_generic_report(_manifest(), episodes)
        second = report.build_generic_report(_manifest(), list(reversed(episodes)))
        self.assertEqual(
            json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True)
        )
        comparison = first["paired_deltas"][0]
        self.assertEqual(comparison["status"], "COMPUTED")
        self.assertEqual(comparison["paired_n"], 20)
        self.assertAlmostEqual(comparison["mean_delta"], 0.5)
        self.assertEqual(comparison["decision"], "CANDIDATE_BETTER")

    def test_removed_timeout_is_reported_as_missing_cell(self):
        episodes = _paired_episodes()
        episodes = [
            e for e in episodes if not (e["agent_id"] == "candidate" and e["seed"] == 7)
        ]
        result = report.build_generic_report(_manifest(), episodes)
        self.assertEqual(
            result["missing_cells"],
            [{"game_id": "othello", "seed": 7, "agent_id": "candidate"}],
        )
        self.assertEqual(result["claim_status"], "INCOMPLETE")
        self.assertEqual(result["paired_deltas"][0]["missing_seeds"], [7])

    def test_timeout_record_is_a_failure_counted_in_denominator(self):
        episodes = _paired_episodes()
        for episode in episodes:
            if episode["agent_id"] == "candidate" and episode["seed"] == 7:
                episode.update(outcome="TIMEOUT", failed_reason="wall_timeout")
        result = report.build_generic_report(_manifest(), episodes)
        summary = [
            s for s in result["per_game_results"] if s["agent_id"] == "candidate"
        ][0]
        self.assertEqual(summary["timeout_n"], 1)
        self.assertEqual(summary["expected_n"], 20)
        self.assertEqual(result["failures"][0]["outcome"], "TIMEOUT")

    def test_different_hardware_is_non_comparable(self):
        episodes = _paired_episodes()
        for episode in episodes:
            if episode["agent_id"] == "candidate":
                episode["condition"] = _condition(hardware="gpu-b")
        result = report.build_generic_report(_manifest(), episodes)
        self.assertEqual(result["paired_deltas"][0]["status"], "NON_COMPARABLE")
        self.assertIsNone(result["paired_deltas"][0]["mean_delta"])
        self.assertEqual(result["claim_status"], "NON_COMPARABLE")

    def test_different_training_budget_observation_api_is_non_comparable(self):
        for changed in (
            {"training_budget": "budget-2"},
            {"observation_api": "image-v1"},
        ):
            episodes = _paired_episodes()
            for episode in episodes:
                if episode["agent_id"] == "candidate":
                    episode["condition"] = _condition(**changed)
            result = report.build_generic_report(_manifest(), episodes)
            self.assertEqual(result["claim_status"], "NON_COMPARABLE", changed)

    def test_same_game_with_other_seed_is_not_unseen(self):
        games = [{"game_id": "othello", "split": "holdout", "rule_version": "r1"}]
        episodes = _paired_episodes()
        for episode in episodes:
            episode["split"] = "holdout"
        result = report.build_generic_report(_manifest(games=games), episodes)
        self.assertFalse(result["per_game_results"][0]["unseen_game"])

    def test_new_holdout_game_is_unseen(self):
        games = [{"game_id": "new_game", "split": "holdout", "rule_version": "r1"}]
        episodes = _paired_episodes()
        for episode in episodes:
            episode.update(game_id="new_game", split="holdout")
        result = report.build_generic_report(_manifest(games=games), episodes)
        self.assertTrue(result["per_game_results"][0]["unseen_game"])

    def test_all_abstain_makes_no_quality_claim(self):
        episodes = _paired_episodes()
        for episode in episodes:
            episode.update(outcome="ABSTAIN", return_value=None)
        result = report.build_generic_report(_manifest(), episodes)
        self.assertEqual(result["paired_deltas"][0]["status"], "NO_QUALITY_CLAIM")
        self.assertEqual(result["claim_status"], "NO_QUALITY_CLAIM")

    def test_two_failures_out_of_twenty_keep_denominator_twenty(self):
        episodes = _paired_episodes()
        for episode in episodes:
            if episode["agent_id"] == "base" and episode["seed"] in (0, 1):
                episode.update(outcome="FAILED", failed_reason="crash")
        result = report.build_generic_report(_manifest(), episodes)
        summary = [s for s in result["per_game_results"] if s["agent_id"] == "base"][0]
        self.assertEqual(summary["expected_n"], 20)
        self.assertEqual(summary["completed_n"], 18)
        self.assertAlmostEqual(summary["completion_rate"], 0.9)

    def test_nan_and_duplicate_ids_are_rejected(self):
        with self.assertRaises(report.ValidationError):
            report.build_generic_report(_manifest(), [_episode(0, "base", math.nan)])
        duplicated = [_episode(0, "base", 1.0), _episode(1, "base", 1.0)]
        duplicated[1]["episode_id"] = duplicated[0]["episode_id"]
        with self.assertRaises(report.ValidationError):
            report.build_generic_report(_manifest(), duplicated)

    def test_null_memory_is_not_counted_as_zero(self):
        episodes = _paired_episodes()
        for episode in episodes:
            episode["memory_mb"] = None
        result = report.build_generic_report(_manifest(), episodes)
        summary = result["per_game_results"][0]
        self.assertEqual(summary["memory_known_n"], 0)
        self.assertIsNone(summary["memory_mb_mean"])
        self.assertEqual(summary["memory_unknown_n"], 20)

    def test_holdout_leaked_into_training_is_rejected(self):
        episodes = _paired_episodes()
        episodes[0]["trained_on_splits"] = ["holdout"]
        with self.assertRaises(report.ValidationError):
            report.build_generic_report(_manifest(), episodes)

    def test_fixed_seed_bootstrap_is_reproducible_and_one_seed_is_unreliable(self):
        episodes = _paired_episodes()
        first = report.build_generic_report(_manifest(), episodes)
        second = report.build_generic_report(_manifest(), episodes)
        self.assertEqual(first["paired_deltas"], second["paired_deltas"])
        single = report.build_generic_report(
            _manifest(seeds=[0]), _paired_episodes(seeds=[0])
        )
        self.assertEqual(
            single["paired_deltas"][0]["interval_status"], "INTERVAL_UNRELIABLE"
        )
        self.assertIsNone(single["paired_deltas"][0]["interval"])

    def test_unknown_key_such_as_a_person_name_is_rejected(self):
        episodes = _paired_episodes()
        episodes[0]["player_name"] = "山田"
        with self.assertRaises(report.ValidationError):
            report.build_generic_report(_manifest(), episodes)


# {
#   "責務": "対戦記録の比較報告の挙動を検査する",
#   "フィールド": {"テストメソッド": "対戦記録の点数・区間・トラック分けを確かめる"}
# }
class MatchReportTest(unittest.TestCase):
    """対戦記録の比較報告のテストです。"""

    def test_opening_pair_counts_as_one_cluster(self):
        matches = [
            _match("m1", "WIN", paired_opening_id="open-1"),
            _match("m2", "LOSS", paired_opening_id="open-1", side="SECOND"),
        ]
        track = report.build_match_report(matches)["tracks"][0]
        self.assertEqual(track["clusters_n"], 1)
        self.assertEqual(track["valid_n"], 2)
        self.assertAlmostEqual(track["point_rate"], 0.5)

    def test_same_model_in_both_slots_is_non_comparable(self):
        matches = [
            _match(
                "m1",
                "WIN",
                opponent_slot="A",
                opponent_model_id="model-x",
                opponent_kind="frozen_llm",
            ),
            _match(
                "m2",
                "LOSS",
                opponent_slot="B",
                opponent_model_id="model-x",
                opponent_kind="frozen_llm",
            ),
        ]
        result = report.build_match_report(matches)
        self.assertEqual(result["tracks"][0]["status"], "NON_COMPARABLE")
        self.assertEqual(result["claim_status"], "NON_COMPARABLE")

    def test_missing_referee_digest_is_invalid(self):
        with self.assertRaises(report.ValidationError):
            report.build_match_report([_match("m1", referee_record_digest="")])

    def test_win_draw_loss_gives_one_and_a_half_out_of_three(self):
        matches = [_match("m1", "WIN"), _match("m2", "DRAW"), _match("m3", "LOSS")]
        track = report.build_match_report(matches)["tracks"][0]
        self.assertEqual(track["valid_n"], 3)
        self.assertAlmostEqual(track["points"], 1.5)

    def test_infra_invalid_is_not_a_win_and_is_counted_separately(self):
        matches = [_match("m1", "WIN"), _match("m2", "INFRA_INVALID")]
        track = report.build_match_report(matches)["tracks"][0]
        self.assertEqual(track["infra_invalid_n"], 1)
        self.assertEqual(track["valid_n"], 1)
        self.assertAlmostEqual(track["points"], 1.0)

    def test_raw_name_field_is_rejected_and_public_report_has_no_name(self):
        with self.assertRaises(report.ValidationError):
            report.build_match_report([_match("m1", opponent_name="山田太郎")])
        result = json.dumps(
            report.build_match_report([_match("m1", "WIN")]), ensure_ascii=False
        )
        self.assertNotIn("山田", result)

    def test_different_checkpoint_clock_or_input_mode_are_separate_tracks(self):
        matches = [
            _match("m1", "WIN"),
            _match("m2", "WIN", mist_checkpoint_sha="d" * 40),
            _match("m3", "WIN", clock_profile_id="clock-2"),
            _match("m4", "WIN", input_mode="GUI_REALTIME"),
        ]
        self.assertEqual(len(report.build_match_report(matches)["tracks"]), 4)

    def test_holdout_online_adaptation_is_a_separate_track(self):
        matches = [
            _match("m1", "WIN"),
            _match("m2", "WIN", mist_mode="ONLINE_ADAPTATION"),
        ]
        self.assertEqual(len(report.build_match_report(matches)["tracks"]), 2)


# {
#   "責務": "JSON Schemaと検査コードの契約が一致することを検査する",
#   "フィールド": {"テストメソッド": "必須キー・列挙値・例の検証を確かめる"}
# }
class SchemaConsistencyTest(unittest.TestCase):
    """JSON Schemaと検査コードの契約が一致することを確かめるテストです。"""

    # {
    #   "責務": "各テストの前に、スキーマファイルを読み込む",
    #   "処理": ["スキーマのJSONを読む"],
    #   "引数": {"self": "テストケース自身"},
    #   "戻り値": []
    # }
    def setUp(self):
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_required_fields_match_the_validator(self):
        defs = self.schema["$defs"]
        self.assertEqual(
            set(defs["match_record"]["required"]), report.MATCH_REQUIRED_KEYS
        )
        self.assertEqual(set(defs["episode_record"]["required"]), report.EPISODE_KEYS)
        self.assertEqual(set(defs["manifest"]["required"]), report.MANIFEST_KEYS)

    def test_enums_match_the_validator(self):
        results = self.schema["$defs"]["match_record"]["properties"]["result"]["enum"]
        self.assertEqual(tuple(results), report.MATCH_RESULTS)
        outcomes = self.schema["$defs"]["episode_record"]["properties"]["outcome"][
            "enum"
        ]
        self.assertEqual(tuple(outcomes), report.OUTCOMES)

    def test_manifest_and_records_validate_when_jsonschema_is_installed(self):
        if importlib.util.find_spec("jsonschema") is None:
            self.skipTest("jsonschema は dev 依存です（pip install -e .[dev]）")
        import jsonschema

        manifest_schema = dict(self.schema, **{"$ref": "#/$defs/manifest"})
        jsonschema.validate(_manifest(), manifest_schema)
        episode_schema = dict(self.schema, **{"$ref": "#/$defs/episode_record"})
        jsonschema.validate(_episode(0, "base", 1.0), episode_schema)
        match_schema = dict(self.schema, **{"$ref": "#/$defs/match_record"})
        jsonschema.validate(_match("m1", "WIN"), match_schema)
        bad = copy.deepcopy(_episode(0, "base", 1.0))
        bad["player_name"] = "x"
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(bad, episode_schema)


if __name__ == "__main__":
    unittest.main()
