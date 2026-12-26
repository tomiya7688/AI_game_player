from __future__ import annotations

import json
import math
import random
import unittest
from pathlib import Path
from unittest import mock

import jsonschema

from ai_game_player import replay_reservoir
from ai_game_player.replay_reservoir import (
    REPLAY_CLASSES,
    ReplayReservoirError,
    ReplayReservoirIndex,
    ReplayReservoirPolicy,
    ReservoirCandidate,
    select_replay_reservoir,
)
from ai_game_player.retention_value import (
    DEFAULT_RETENTION_VALUE_POLICY,
    HardProtection,
    RetentionCost,
    RetentionValueError,
    RetentionValuePolicy,
    compute_retention_value,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "config"
    / "replay_reservoir_policy_v1.schema.json"
)
VALUE_VERSION = DEFAULT_RETENTION_VALUE_POLICY.version
FULL_REPRO = {"seed": True, "frame": True, "artifact": True, "version": True}
NO_REPRO = {"seed": False, "frame": False, "artifact": False, "version": False}


# {
#   "責務": "試験用の候補を、#793のmetadataからRetentionValueVectorを作って組み立てる",
#   "処理": ["metadataから価値vectorを計算する", "RetentionCostを作る", "ReservoirCandidateを返す"],
#   "引数": {
#     "stable_id": "候補の識別子",
#     "class_name": "class名",
#     "metadata": "#793のmetadata",
#     "game": "game識別子", "scene": "scene識別子", "size": "bytes",
#     "digest": "digest（省略時は識別子から作る）", "protection": "HardProtectionまたはNone"
#   },
#   "戻り値": {"候補": "ReservoirCandidate"}
# }
def _cand(
    stable_id: str,
    class_name: str,
    metadata: dict,
    *,
    game: str = "g1",
    scene: str = "s1",
    size: int = 10,
    digest: str | None = None,
    protection: HardProtection | None = None,
) -> ReservoirCandidate:
    vector = compute_retention_value(metadata)
    cost = RetentionCost(
        storage_cost_bytes=size,
        artifact_type="frame",
        privacy_class="local",
        age_ms=0,
    )
    return ReservoirCandidate(
        stable_id=stable_id,
        digest=digest if digest is not None else f"d-{stable_id}",
        class_name=class_name,
        game_id=game,
        scene_id=scene,
        vector=vector,
        cost=cost,
        protection=protection,
    )


# {
#   "責務": "試験用のpolicyを、既定のvalue policyに合わせて作る",
#   "処理": ["既定値を引数で上書きしてReplayReservoirPolicyを作る"],
#   "引数": {"overrides": "上書きする項目"},
#   "戻り値": {"policy": "ReplayReservoirPolicy"}
# }
def _policy(**overrides) -> ReplayReservoirPolicy:
    values = {
        "max_items": 10,
        "max_bytes": 10_000,
        "max_item_bytes": 1_000,
        "max_fraction_by_game": 1.0,
        "max_fraction_by_scene": 1.0,
        "value_policy_ref": VALUE_VERSION,
        "seed": "seed-a",
    }
    values.update(overrides)
    return ReplayReservoirPolicy(**values)


ORDINARY = {"bucket_count": 1, "source_refs": ["t:ordinary"]}
FAILURE = {
    "event_severity": "failure",
    "reproducibility": NO_REPRO,
    "source_refs": ["t:failure"],
}
UNKNOWN = {"source_refs": ["t:unknown"]}


# {
#   "責務": "下限と上限（class・game・scene）が偏りを防ぐことを確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class FloorAndCapTests(unittest.TestCase):
    # {
    #   "責務": "大量のordinary successに対して、少数のfailureが下限で残ることを確かめる",
    #   "処理": ["ordinaryを15件、failureを5件作る", "下限なしでは残らないこと", "failure_recoveryの下限5で全件残ること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_failures_survive_many_ordinary_successes(self) -> None:
        candidates = [
            _cand(f"o{i:02d}", "ordinary_success", ORDINARY) for i in range(40)
        ]
        candidates += [_cand(f"f{i}", "failure_recovery", FAILURE) for i in range(5)]
        without_floor = select_replay_reservoir(candidates, _policy(max_items=15))
        self.assertEqual(
            [], [i for i in without_floor.selected_ids if i.startswith("f")]
        )
        with_floor = select_replay_reservoir(
            candidates,
            _policy(max_items=15, min_items_by_class={"failure_recovery": 5}),
        )
        failures = sorted(i for i in with_floor.selected_ids if i.startswith("f"))
        self.assertEqual(["f0", "f1", "f2", "f3", "f4"], failures)
        self.assertEqual({}, dict(with_floor.report.floor_shortfall))

    # {
    #   "責務": "rare_eventの下限が、希少でも必要件数を残すことを確かめる",
    #   "処理": ["ordinaryを40件、rare_eventを3件作る", "下限なしでは0件、下限2で2件残ること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_class_floor_keeps_rare_items(self) -> None:
        rare = {"bucket_count": 1000, "source_refs": ["t:rare"]}
        candidates = [
            _cand(f"o{i:02d}", "ordinary_success", ORDINARY) for i in range(40)
        ]
        candidates += [_cand(f"r{i}", "rare_event", rare) for i in range(3)]
        without_floor = select_replay_reservoir(candidates, _policy(max_items=10))
        self.assertEqual(
            0, sum(1 for i in without_floor.selected_ids if i.startswith("r"))
        )
        with_floor = select_replay_reservoir(
            candidates, _policy(max_items=10, min_items_by_class={"rare_event": 2})
        )
        self.assertEqual(
            2, sum(1 for i in with_floor.selected_ids if i.startswith("r"))
        )

    # {
    #   "責務": "下限が満たせない時にshortfallへ記録されることを確かめる",
    #   "処理": ["rare_eventが1件しか無い状態で下限を2にする", "shortfallに1が記録されること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_floor_shortfall_is_reported(self) -> None:
        candidates = [_cand("r0", "rare_event", ORDINARY)]
        result = select_replay_reservoir(
            candidates, _policy(min_items_by_class={"rare_event": 2})
        )
        self.assertEqual({"rare_event": 1}, dict(result.report.floor_shortfall))

    # {
    #   "責務": "game・sceneの上限が1つのgameに全容量を取らせないことを確かめる",
    #   "処理": ["gameAを20件（高い価値）、gameBを5件（低い価値）作る", "game上限0.5（max_items 10なら5件）で、gameAが5件を超えないこと"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_game_and_scene_caps_limit_monopoly(self) -> None:
        low = {"bucket_count": 100, "source_refs": ["t:low"]}
        candidates = [
            _cand(f"a{i:02d}", "ordinary_success", ORDINARY, game="gameA")
            for i in range(20)
        ]
        candidates += [
            _cand(f"b{i}", "ordinary_success", low, game="gameB") for i in range(5)
        ]
        result = select_replay_reservoir(
            candidates, _policy(max_items=10, max_fraction_by_game=0.5)
        )
        self.assertEqual(5, result.report.after["game"]["gameA"]["count"])
        self.assertEqual(5, result.report.after["game"]["gameB"]["count"])

    # {
    #   "責務": "scene上限が1つのsceneに全容量を取らせないことを確かめる",
    #   "処理": ["sceneAを8件（高い価値）、sceneBを8件（低い価値）作る", "scene上限0.3（max_items 10なら3件）で、sceneAが3件を超えないこと"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_scene_cap_limits_monopoly(self) -> None:
        low = {"bucket_count": 100, "source_refs": ["t:low"]}
        candidates = [
            _cand(f"a{i}", "ordinary_success", ORDINARY, scene="sceneA")
            for i in range(8)
        ]
        candidates += [
            _cand(f"b{i}", "ordinary_success", low, scene="sceneB") for i in range(8)
        ]
        result = select_replay_reservoir(
            candidates, _policy(max_items=10, max_fraction_by_scene=0.3)
        )
        self.assertEqual(3, result.report.after["scene"]["sceneA"]["count"])


# {
#   "責務": "成果物の大きさと件数・bytesの上限が守られることを確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class BudgetTests(unittest.TestCase):
    # {
    #   "責務": "巨大で高価値な成果物が予算を破綻させないことを確かめる",
    #   "処理": ["bytesが上限を超える高価値の成果物を1件作る", "通常の小さい候補を複数作る", "成果物が除外され、bytesと件数が上限以下なこと"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_huge_artifact_is_excluded_and_budget_holds(self) -> None:
        huge = _cand(
            "huge",
            "failure_recovery",
            {**FAILURE, "reproducibility": FULL_REPRO},
            size=900,
        )
        small = [
            _cand(f"s{i:02d}", "ordinary_success", ORDINARY, size=100)
            for i in range(20)
        ]
        result = select_replay_reservoir(
            [huge, *small],
            _policy(max_items=10, max_bytes=1_000, max_item_bytes=300),
        )
        self.assertNotIn("huge", result.selected_ids)
        self.assertIn(("huge", "excluded", "oversized"), result.decisions)
        self.assertLessEqual(len(result.selected_ids), 10)
        self.assertLessEqual(result.report.reservoir_bytes, 1_000)

    # {
    #   "責務": "件数とbytesの上限が、候補の数によらず守られることを確かめる",
    #   "処理": ["乱数で大きさの違う候補を60件作る", "件数とbytesが上限以下であること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_budget_limits_hold(self) -> None:
        rng = random.Random(7)
        candidates = [
            _cand(
                f"c{i:03d}",
                rng.choice(REPLAY_CLASSES),
                {"bucket_count": rng.randint(1, 50), "source_refs": ["t:x"]},
                size=rng.randint(1, 200),
            )
            for i in range(60)
        ]
        result = select_replay_reservoir(
            candidates, _policy(max_items=7, max_bytes=500, max_item_bytes=200)
        )
        self.assertLessEqual(len(result.selected_ids), 7)
        self.assertLessEqual(result.report.reservoir_bytes, 500)


# {
#   "責務": "unknownの扱いと決定性を確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class UnknownAndDeterminismTests(unittest.TestCase):
    # {
    #   "責務": "unknownの候補が既知の0.0の候補より先に残ることを確かめる",
    #   "処理": ["既知の価値が0.0の候補（failureのseverityがnone、再現性なし）を作る", "価値が全部unknownの候補を作る", "容量1で、unknownの候補が選ばれること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_unknown_scores_rank_above_known_zero(self) -> None:
        known_zero = {
            "event_severity": "none",
            "reproducibility": NO_REPRO,
            "source_refs": ["t:zero"],
        }
        candidates = [
            _cand("zero", "ordinary_success", known_zero),
            _cand("unk", "unknown", UNKNOWN),
        ]
        result = select_replay_reservoir(candidates, _policy(max_items=1))
        self.assertEqual(("unk",), result.selected_ids)
        self.assertEqual(1, result.report.prior_selected)

    # {
    #   "責務": "価値が全部unknownの候補でも、全滅せず選べることを確かめる",
    #   "処理": ["unknownだけの候補を4件作る", "容量3で3件選ばれ、例外にならないこと"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_all_unknown_vector_is_handled(self) -> None:
        candidates = [_cand(f"u{i}", "unknown", UNKNOWN) for i in range(4)]
        result = select_replay_reservoir(candidates, _policy(max_items=3))
        self.assertEqual(3, len(result.selected_ids))
        self.assertEqual(3, result.report.prior_selected)

    # {
    #   "責務": "同じseedと入力なら、入力順によらず同じ選択になることを確かめる",
    #   "処理": ["同値の候補を30件作る", "順序を逆にしても結果が同じこと", "同じ入力を2回流しても同じこと"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_same_seed_is_deterministic(self) -> None:
        candidates = [
            _cand(f"t{i:02d}", "ordinary_success", ORDINARY) for i in range(30)
        ]
        first = select_replay_reservoir(candidates, _policy(max_items=8))
        again = select_replay_reservoir(candidates, _policy(max_items=8))
        reversed_order = select_replay_reservoir(
            list(reversed(candidates)), _policy(max_items=8)
        )
        self.assertEqual(first, again)
        self.assertEqual(first, reversed_order)


# {
#   "責務": "増分版と参照版の一致、value policyの再計算を確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class IncrementalTests(unittest.TestCase):
    # {
    #   "責務": "乱数で作った多様な候補を、増分版と参照版が同じ結果にすることを確かめる",
    #   "処理": ["同じdigest・同値・None・保護つきの候補を60件作る", "入力順を3通りにシャッフルして増分版に加える", "参照版と結果が一致すること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_incremental_matches_reference(self) -> None:
        candidates = _random_candidates(seed=11, count=60)
        policy = _policy(
            max_items=12,
            max_bytes=1_500,
            max_item_bytes=300,
            min_items_by_class={"failure_recovery": 2},
            max_fraction_by_game=0.6,
            max_fraction_by_scene=0.6,
        )
        reference = select_replay_reservoir(candidates, policy)
        reasons = reference.report.reason_counts
        self.assertTrue(reference.protected_ids)
        self.assertIn("duplicate_digest", reasons)
        self.assertIn("oversized", reasons)
        self.assertIn("forced_delete", reasons)
        for shuffle_seed in (1, 2, 3):
            shuffled = list(candidates)
            random.Random(shuffle_seed).shuffle(shuffled)
            index = ReplayReservoirIndex(policy)
            for candidate in shuffled:
                index.add(candidate)
            self.assertEqual(reference, index.select())

    # {
    #   "責務": "value policyを替えて作り直した索引が、新しい参照版と一致することを確かめる",
    #   "処理": ["既定のpolicyで索引を作る", "rarityだけの新しいvalue policyでrebuildする", "新しい参照版と一致し、旧結果と異なること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rebuild_matches_reference_with_new_policy(self) -> None:
        q2 = _cand("q2", "ordinary_success", ORDINARY)
        p = _cand(
            "p",
            "failure_recovery",
            {**FAILURE, "reproducibility": FULL_REPRO, "bucket_count": 1000},
        )
        q = _cand("q", "unknown", UNKNOWN)
        candidates = [q2, p, q]
        old_policy = _policy(max_items=2)
        new_value = RetentionValuePolicy(
            version="rarity-only-v2",
            weights={
                "rarity": 1.0,
                "failure_value": 0.0,
                "disagreement": 0.0,
                "regression_value": 0.0,
                "reproducibility": 0.0,
                "diversity_contribution": 0.0,
            },
            floors={},
            caps={},
        )
        new_policy = _policy(max_items=2, value_policy_ref="rarity-only-v2")
        index = ReplayReservoirIndex(old_policy)
        for candidate in candidates:
            index.add(candidate)
        old_result = index.select()
        index.rebuild(new_policy, new_value)
        rebuilt = index.select()
        self.assertEqual(
            select_replay_reservoir(candidates, new_policy, new_value), rebuilt
        )
        self.assertEqual("rarity-only-v2", rebuilt.report.value_policy_ref)
        self.assertNotEqual(old_result.selected_ids, rebuilt.selected_ids)


# {
#   "責務": "強制条件と同じdigestの群の扱いを確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class ProtectionAndDuplicateTests(unittest.TestCase):
    # {
    #   "責務": "強制削除を選ばず、強制保持を予算の外に残すことを確かめる",
    #   "処理": ["privacy削除の候補、保持の候補、通常の候補を作る", "削除は除外、保持はprotected_idsに入り件数の上限に数えないこと"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_forced_delete_and_keep_are_respected(self) -> None:
        delete = _cand(
            "del",
            "failure_recovery",
            FAILURE,
            protection=HardProtection(privacy_delete_required=True),
        )
        keep = _cand(
            "keep",
            "ordinary_success",
            ORDINARY,
            protection=HardProtection(user_keep=True),
        )
        normal = [_cand(f"n{i}", "ordinary_success", ORDINARY) for i in range(3)]
        result = select_replay_reservoir([delete, keep, *normal], _policy(max_items=2))
        self.assertNotIn("del", result.selected_ids)
        self.assertNotIn("del", result.protected_ids)
        self.assertIn(("del", "excluded", "forced_delete"), result.decisions)
        self.assertEqual(("keep",), result.protected_ids)
        self.assertNotIn("keep", result.selected_ids)
        self.assertEqual(2, len(result.selected_ids))
        self.assertEqual(ORDINARY_BYTES, result.report.protected_bytes)

    # {
    #   "責務": "同じdigestの群で、保持を落とさず、削除の群は群ごと除外することを確かめる",
    #   "処理": ["保持つきと通常の同じdigest、削除つきと通常の同じdigest、通常2件の同じdigestを作る", "それぞれの扱いを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_duplicate_group_keeps_forced_and_drops_delete_group(self) -> None:
        candidates = [
            _cand(
                "ka",
                "ordinary_success",
                ORDINARY,
                digest="kg",
                protection=HardProtection(user_keep=True),
            ),
            _cand("kb", "ordinary_success", ORDINARY, digest="kg"),
            _cand(
                "xa",
                "ordinary_success",
                ORDINARY,
                digest="xg",
                protection=HardProtection(user_delete=True),
            ),
            _cand("xb", "ordinary_success", ORDINARY, digest="xg"),
            _cand("p2", "ordinary_success", ORDINARY, digest="pg"),
            _cand("p1", "ordinary_success", ORDINARY, digest="pg"),
        ]
        result = select_replay_reservoir(candidates, _policy(max_items=10))
        decisions = {
            stable_id: (action, reason)
            for stable_id, action, reason in result.decisions
        }
        self.assertEqual(("protected", "protected_kept"), decisions["ka"])
        self.assertEqual(("excluded", "duplicate_digest"), decisions["kb"])
        self.assertEqual(("excluded", "forced_delete"), decisions["xa"])
        self.assertEqual(("excluded", "digest_group_delete"), decisions["xb"])
        self.assertEqual(("selected", "greedy"), decisions["p1"])
        self.assertEqual(("excluded", "duplicate_digest"), decisions["p2"])

    # {
    #   "責務": "同じdigestに保持と削除の強制が同時にある時、どちらも覆さず拒否することを確かめる",
    #   "処理": ["同じdigestに保持の候補と削除の候補を作る", "参照版と増分版の両方がReplayReservoirErrorになること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_keep_and_delete_in_same_digest_is_rejected(self) -> None:
        candidates = [
            _cand(
                "kp",
                "ordinary_success",
                ORDINARY,
                digest="cf",
                protection=HardProtection(user_keep=True),
            ),
            _cand(
                "dl",
                "ordinary_success",
                ORDINARY,
                digest="cf",
                protection=HardProtection(user_delete=True),
            ),
        ]
        with self.assertRaises(ReplayReservoirError):
            select_replay_reservoir(candidates, _policy())
        index = ReplayReservoirIndex(_policy())
        index.add(candidates[0])
        # 衝突する候補は add() で拒否し、索引に入れない。以後の select() は正常に動く。
        with self.assertRaises(ReplayReservoirError):
            index.add(candidates[1])
        self.assertEqual(1, len(index))
        self.assertEqual(("kp",), index.select().protected_ids)

    def test_rebuild_failure_keeps_previous_index(self) -> None:
        candidates = [
            _cand("a", "ordinary_success", ORDINARY),
            _cand("b", "failure_recovery", FAILURE),
        ]
        index = ReplayReservoirIndex(_policy())
        for candidate in candidates:
            index.add(candidate)
        before = index.select()
        original = replay_reservoir.project_retention_value
        calls = {"n": 0}

        # 2件目の投影で失敗させ、一時的な索引での再構築が途中で止まる状況を作る。
        def failing_projection(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RetentionValueError("試験用の失敗")
            return original(*args, **kwargs)

        new_policy = _policy(seed="seed-b")
        with mock.patch.object(
            replay_reservoir, "project_retention_value", side_effect=failing_projection
        ):
            with self.assertRaises(RetentionValueError):
                index.rebuild(new_policy, DEFAULT_RETENTION_VALUE_POLICY)
        # 失敗後も元の候補・順位・policyが残り、同じ結果を返す。
        self.assertEqual(2, len(index))
        self.assertEqual(before, index.select())
        self.assertEqual("seed-a", index._policy.seed)

    def test_rebuild_success_replaces_policy_and_index(self) -> None:
        index = ReplayReservoirIndex(_policy())
        index.add(_cand("a", "ordinary_success", ORDINARY))
        new_policy = _policy(seed="seed-b")
        index.rebuild(new_policy, DEFAULT_RETENTION_VALUE_POLICY)
        self.assertEqual("seed-b", index._policy.seed)
        self.assertEqual(1, len(index))


# {
#   "責務": "偏り・bytes・除外理由の報告を確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class ReportTests(unittest.TestCase):
    # {
    #   "責務": "保持前後の構成とbytes、除外理由を報告できることを確かめる",
    #   "処理": ["class・gameが違う候補を作る", "before・afterの件数とbytes、reason_countsを確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_report_shows_composition_before_and_after(self) -> None:
        candidates = [
            _cand("a", "ordinary_success", ORDINARY, game="g1", size=10),
            _cand("b", "failure_recovery", FAILURE, game="g2", size=20),
            _cand("c", "ordinary_success", ORDINARY, game="g2", size=30),
        ]
        result = select_replay_reservoir(candidates, _policy(max_items=2))
        report = result.report
        self.assertEqual(2, report.before["class"]["ordinary_success"]["count"])
        self.assertEqual(60, sum(v["bytes"] for v in report.before["game"].values()))
        self.assertEqual(2, sum(v["count"] for v in report.after["class"].values()))
        self.assertEqual(1, report.reason_counts.get("not_selected", 0))
        self.assertEqual(
            report.reservoir_bytes,
            sum(
                20 if sid == "b" else 10 if sid == "a" else 30
                for sid in result.selected_ids
            ),
        )
        self.assertEqual(report.to_dict()["max_items"], 2)


# {
#   "責務": "policyの辞書表現がschemaに適合することを確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class SchemaTests(unittest.TestCase):
    # {
    #   "責務": "policyの辞書表現がschemaに適合し、範囲外・欠落を拒否することを確かめる",
    #   "処理": ["schemaを読む", "to_dictがschemaに適合すること", "範囲外・欠落・未知キーを拒否すること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        self.validator = jsonschema.Draft202012Validator(self.schema)

    def test_policy_dict_matches_schema(self) -> None:
        data = _policy(min_items_by_class={"regression": 1}).to_dict()
        self.validator.validate(data)

    def test_schema_rejects_out_of_range_and_missing(self) -> None:
        base = _policy().to_dict()
        bad_items = {**base, "max_items": 0}
        bad_fraction = {**base, "max_fraction_by_game": 2}
        missing = {k: v for k, v in base.items() if k != "seed"}
        extra = {**base, "unexpected": 1}
        for data in (bad_items, bad_fraction, missing, extra):
            with self.subTest(data=sorted(data)):
                self.assertFalse(self.validator.is_valid(data))


# {
#   "責務": "契約外の入力とpolicyを拒否することを確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class NegativeTests(unittest.TestCase):
    # {
    #   "責務": "契約外の入力とpolicyを拒否することを確かめる",
    #   "処理": ["不正な値を1つずつ与え、ReplayReservoirErrorになること"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_invalid_policy_values_are_rejected(self) -> None:
        cases = [
            {"max_items": 0},
            {"max_items": True},
            {"max_bytes": 0},
            {"max_item_bytes": 20_000},
            {"max_fraction_by_game": math.nan},
            {"max_fraction_by_scene": 1.5},
            {"unknown_score_prior": math.inf},
            {"min_items_by_class": {"not_a_class": 1}},
            {"min_items_by_class": {"regression": 11}},
            {"min_items_by_class": {"regression": 6, "rare_event": 6}},
            {
                "max_fraction_by_class": {"rare_event": 0.1},
                "min_items_by_class": {"rare_event": 2},
            },
            {"seed": ""},
            {"seed": "\ud800"},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ReplayReservoirError):
                    _policy(**overrides)

    def test_invalid_candidates_are_rejected(self) -> None:
        with self.assertRaises(ReplayReservoirError):
            _cand("x", "not_a_class", ORDINARY)
        with self.assertRaises(ReplayReservoirError):
            ReservoirCandidate(
                stable_id="",
                digest="d",
                class_name="unknown",
                game_id="g",
                scene_id="s",
                vector=compute_retention_value(ORDINARY),
                cost=RetentionCost(1, "a", "p", 0),
            )

    def test_duplicate_stable_id_is_rejected(self) -> None:
        candidates = [
            _cand("same", "unknown", UNKNOWN),
            _cand("same", "unknown", UNKNOWN, digest="other"),
        ]
        with self.assertRaises(ReplayReservoirError):
            select_replay_reservoir(candidates, _policy())
        index = ReplayReservoirIndex(_policy())
        index.add(candidates[0])
        with self.assertRaises(ReplayReservoirError):
            index.add(candidates[1])
        self.assertEqual(1, len(index))

    def test_value_policy_version_mismatch_is_rejected(self) -> None:
        other = RetentionValuePolicy(
            version="other-v9",
            weights=dict(DEFAULT_RETENTION_VALUE_POLICY.weights),
            floors={},
            caps={},
        )
        with self.assertRaises(ReplayReservoirError):
            select_replay_reservoir([], _policy(), other)
        with self.assertRaises(ReplayReservoirError):
            ReplayReservoirIndex(_policy(), other)

    def test_error_is_a_retention_value_error(self) -> None:
        self.assertTrue(issubclass(ReplayReservoirError, RetentionValueError))


ORDINARY_BYTES = 10


# {
#   "責務": "乱数で決定的に、同じdigest・同値・None・保護を含む候補を作る（増分と参照の試験用）",
#   "処理": ["seedつきの乱数で、class・metadata・bytes・digest・保護を決める", "候補の列を返す"],
#   "引数": {"seed": "乱数のseed", "count": "件数"},
#   "戻り値": {"候補": "ReservoirCandidateの列"}
# }
def _random_candidates(seed: int, count: int) -> list[ReservoirCandidate]:
    rng = random.Random(seed)
    result: list[ReservoirCandidate] = []
    for i in range(count):
        metadata: dict = {"source_refs": [f"t:{i}"]}
        if rng.random() < 0.7:
            metadata["bucket_count"] = rng.choice([1, 2, 5, 50])
        if rng.random() < 0.7:
            metadata["event_severity"] = rng.choice(
                ["none", "no_effect", "recovery", "safety_reject", "failure"]
            )
        if rng.random() < 0.6:
            metadata["reproducibility"] = {
                key: rng.choice([True, False, None])
                for key in ("seed", "frame", "artifact", "version")
            }
        if rng.random() < 0.5:
            metadata["judgements"] = [
                rng.choice(["a", "b"]) for _ in range(rng.randint(0, 3))
            ]
        if rng.random() < 0.4:
            metadata["regression_refs"] = rng.choice([0, 2, 5])
        if rng.random() < 0.4:
            metadata["nearest_distance"] = rng.choice([0.0, 0.5, 1.0])
        protection = None
        roll = rng.random()
        if roll < 0.08:
            protection = HardProtection(user_keep=True)
        elif roll < 0.14:
            protection = HardProtection(privacy_delete_required=True)
        result.append(
            _cand(
                f"c{i:03d}",
                rng.choice(REPLAY_CLASSES),
                metadata,
                game=rng.choice(["g1", "g2", "g3"]),
                scene=rng.choice(["s1", "s2"]),
                size=rng.choice([10, 50, 120, 400]),
                digest=f"dg{rng.randint(0, 40)}",
                protection=protection,
            )
        )
    return result


if __name__ == "__main__":
    unittest.main()
