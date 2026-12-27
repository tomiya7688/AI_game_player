from __future__ import annotations

import dataclasses
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jsonschema

from ai_game_player import experience_compaction
from ai_game_player.cross_process_lock import cross_process_file_lock
from ai_game_player.experience_compaction import (
    CompactionItem,
    CompactionPolicy,
    ExperienceCompactionError,
    compact_experiences,
    current_manifest_id,
    publish_compaction,
    rollback_compaction,
    validate_manifest,
)
from ai_game_player.replay_reservoir import ReservoirCandidate
from ai_game_player.retention_value import (
    HardProtection,
    RetentionCost,
    compute_retention_value,
)

SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "config"
    / "experience_prototype_v1.schema.json"
)
BASE_HASH = 0x0F0F0F0F0F0F0F0F


# {
#   "責務": "基準hashから指定bit数だけ違うhashを作る",
#   "処理": ["下位bitから指定数を反転する"],
#   "引数": {"bits": "違わせるbit数", "offset": "反転を始めるbit位置"},
#   "戻り値": "16桁の16進"
# }
def _hash(bits: int = 0, offset: int = 0) -> str:
    mask = ((1 << bits) - 1) << offset
    return f"{BASE_HASH ^ mask:016x}"


# {
#   "責務": "試験用の圧縮対象を組み立てる",
#   "処理": ["metadataから価値vectorを作る", "candidateとCompactionItemを作る"],
#   "引数": {"stable_id": "識別子", "overrides": "既定値を替える項目"},
#   "戻り値": "CompactionItem"
# }
def _item(stable_id: str, **overrides) -> CompactionItem:
    values = {
        "class_name": "ordinary_success",
        "game": "g1",
        "scene": "s1",
        "metadata": {},
        "protection": None,
        "digest": f"d-{stable_id}",
        "size": 100,
        "privacy": "local",
        "outcome": "success",
        "schema_version": "1",
        "coordinate_space": "window-v1",
        "observed_at_ms": 10,
        "safety_event": "none",
        "perceptual_hash": _hash(),
        "state_key": None,
    }
    values.update(overrides)
    candidate = ReservoirCandidate(
        stable_id=stable_id,
        digest=values["digest"],
        class_name=values["class_name"],
        game_id=values["game"],
        scene_id=values["scene"],
        vector=compute_retention_value({"source_refs": ["test"], **values["metadata"]}),
        cost=RetentionCost(values["size"], "frame", values["privacy"], 0),
        protection=values["protection"],
    )
    return CompactionItem(
        candidate=candidate,
        outcome=values["outcome"],
        schema_version=values["schema_version"],
        coordinate_space=values["coordinate_space"],
        observed_at_ms=values["observed_at_ms"],
        safety_event=values["safety_event"],
        perceptual_hash=values["perceptual_hash"],
        state_key=values["state_key"],
    )


# {
#   "責務": "同じ見た目の普通の成功を指定件数作る",
#   "処理": ["連番の識別子で作る"],
#   "引数": {"count": "件数", "prefix": "識別子の接頭辞"},
#   "戻り値": "CompactionItemの列"
# }
def _successes(count: int, prefix: str = "ok") -> list[CompactionItem]:
    return [_item(f"{prefix}{n:03d}", observed_at_ms=n) for n in range(count)]


# {
#   "責務": "近似重複の圧縮と外れ値の保持を確かめる",
#   "フィールド": "なし: unittest.TestCaseの試験を束ねる"
# }
class CompactionTests(unittest.TestCase):
    def test_near_duplicates_become_one_prototype(self) -> None:
        items = _successes(10) + [_item("near", perceptual_hash=_hash(2))]
        manifest = compact_experiences(items)
        validate_manifest(manifest)
        (prototype,) = manifest.prototypes
        self.assertEqual(prototype.member_count, 11)
        self.assertEqual(len(manifest.removable_ids), 10)
        self.assertNotIn(prototype.representative_ref, manifest.removable_ids)
        self.assertEqual(prototype.outcome_histogram, {"success": 11})
        self.assertEqual((prototype.first_seen_ms, prototype.last_seen_ms), (0, 10))

    def test_informative_items_are_retained(self) -> None:
        cases = {
            "fail_class": ({"class_name": "failure_recovery"}, "non_ordinary_class"),
            "fail_outcome": ({"outcome": "failure"}, "outcome_not_success"),
            "safety": ({"safety_event": "safety_reject"}, "safety_event"),
            "recovery": ({"safety_event": "recovery"}, "safety_event"),
            "disagree": (
                {"metadata": {"judgements": ["a", "b"]}},
                "high_disagreement",
            ),
            "regression": (
                {"metadata": {"regression_refs": 1}},
                "regression_referenced",
            ),
            "rare": ({"metadata": {"bucket_count": 1}}, "rare"),
            "noevidence": ({"perceptual_hash": None}, "no_similarity_evidence"),
        }
        items = _successes(5) + [_item(k, **v[0]) for k, v in cases.items()]
        manifest = compact_experiences(items)
        validate_manifest(manifest)
        for stable_id, (_, reason) in cases.items():
            self.assertEqual(manifest.retained[stable_id], reason)
            self.assertNotIn(stable_id, manifest.removable_ids)
        (prototype,) = manifest.prototypes
        self.assertEqual(prototype.member_count, 5)
        self.assertGreaterEqual(prototype.failure_count, 2)
        self.assertGreaterEqual(prototype.disagreement_count, 1)
        self.assertIn("fail_outcome", prototype.retained_outlier_refs)
        for counts in manifest.report["retention"].values():
            self.assertEqual(counts["total"], counts["retained"])

    def test_protected_and_forced_delete(self) -> None:
        items = _successes(4) + [
            _item("pinned", protection=HardProtection(pinned=True)),
            _item("live", protection=HardProtection(live_reference=True)),
            _item(
                "gone",
                digest="same",
                protection=HardProtection(privacy_delete_required=True),
            ),
            _item("copy", digest="same"),
        ]
        manifest = compact_experiences(items)
        validate_manifest(manifest)
        self.assertEqual(manifest.retained["pinned"], "protected")
        self.assertEqual(manifest.retained["live"], "protected")
        self.assertEqual(
            manifest.excluded,
            {"copy": "digest_group_delete", "gone": "forced_delete"},
        )
        self.assertEqual(manifest.prototypes[0].member_count, 4)
        self.assertEqual(manifest.report["before"]["items"], 6)
        conflict = [
            _item("k", digest="x", protection=HardProtection(user_keep=True)),
            _item("d", digest="x", protection=HardProtection(user_delete=True)),
        ]
        with self.assertRaises(ExperienceCompactionError):
            compact_experiences(conflict)

    def test_scope_differences_never_merge(self) -> None:
        variants = (
            {},
            {"game": "g2"},
            {"scene": "s2"},
            {"schema_version": "2"},
            {"coordinate_space": "screen-v1"},
            {"privacy": "shared"},
            {"state_key": "menu"},
        )
        items = [
            _item(f"v{index}-{n}", **variant)
            for index, variant in enumerate(variants)
            for n in range(3)
        ]
        manifest = compact_experiences(items)
        validate_manifest(manifest)
        self.assertEqual(len(manifest.prototypes), len(variants))
        for prototype in manifest.prototypes:
            self.assertEqual(prototype.member_count, 3)
        groups = {
            stable_id.split("-")[0]: proto
            for stable_id, proto in manifest.members.items()
        }
        self.assertEqual(len(set(groups.values())), len(variants))

    def test_false_merge_and_false_split(self) -> None:
        # 閾値0.06は64bit中3bitまで。3bit差は1群、20bit差は別群、8bit差は曖昧として残す。
        near = [_item(f"a{n}", perceptual_hash=_hash(n % 2 * 3)) for n in range(6)]
        far = [_item(f"b{n}", perceptual_hash=_hash(20, 32)) for n in range(3)]
        manifest = compact_experiences(near + far)
        self.assertEqual(sorted(p.member_count for p in manifest.prototypes), [3, 6])
        self.assertNotEqual(manifest.members["a0"], manifest.members["b0"])
        ambiguous = compact_experiences(
            _successes(5) + [_item("odd", perceptual_hash=_hash(8, 40))]
        )
        self.assertNotIn("odd", ambiguous.removable_ids)
        self.assertNotIn("odd", ambiguous.members)

    def test_members_stay_within_representative_radius(self) -> None:
        policy = CompactionPolicy(merge_distance=0.06, ambiguous_distance=0.06)
        items = [
            _item(f"c{n:02d}", perceptual_hash=_hash(3, (n % 3) * 3)) for n in range(12)
        ] + _successes(12)
        manifest = compact_experiences(items, policy)
        validate_manifest(manifest)
        for prototype in manifest.prototypes:
            self.assertLessEqual(prototype.distance_summary["max"], 0.06)

    def test_all_member_pairs_stay_within_threshold(self) -> None:
        # 代表(base)から各3bitでも、bとc同士は6bit離れるので同居させない。
        items = _successes(3) + [
            _item("b", perceptual_hash=_hash(3, 0)),
            _item("c", perceptual_hash=_hash(3, 3)),
        ]
        # このseedではbaseがleaderになり、bもcも同じクラスタへ入る。
        manifest = compact_experiences(items, CompactionPolicy(seed="seed0"))
        validate_manifest(manifest)
        self.assertEqual(len({"b", "c"} & set(manifest.members)), 1)
        (dropped,) = {"b", "c"} - set(manifest.members)
        self.assertEqual(manifest.retained[dropped], "beyond_cluster_diameter")

    def test_counts_are_not_truncated_by_outlier_refs(self) -> None:
        items = _successes(5) + [
            _item("a-pinned", protection=HardProtection(pinned=True)),
            _item("x-fail", outcome="failure"),
            _item("y-fail", outcome="failure"),
        ]
        policy = CompactionPolicy(max_outlier_refs=1)
        (prototype,) = compact_experiences(items, policy).prototypes
        self.assertEqual(prototype.failure_count, 2)
        self.assertEqual(prototype.retained_outlier_refs, ("x-fail",))

    def test_invalid_safety_event_type_is_rejected(self) -> None:
        with self.assertRaises(ExperienceCompactionError):
            _item("bad", safety_event=["none"])

    def test_inconsistent_distance_summary_is_rejected(self) -> None:
        manifest = compact_experiences(_successes(5))
        broken = dataclasses.replace(
            manifest.prototypes[0], distance_summary={"max": 0.01, "mean": 0.02}
        )
        forged = dataclasses.replace(manifest, prototypes=(broken,))
        # manifest_idも作り直し、意味検査そのもので拒否されることを確かめる。
        body = forged.to_dict()
        del body["manifest_id"]
        forged = dataclasses.replace(
            forged, manifest_id=experience_compaction._digest(body)
        )
        with self.assertRaisesRegex(ExperienceCompactionError, "distance_summary"):
            validate_manifest(forged)

    def test_below_min_members_is_retained(self) -> None:
        manifest = compact_experiences(_successes(2))
        self.assertEqual(manifest.prototypes, ())
        self.assertEqual(set(manifest.retained.values()), {"below_min_members"})

    def test_work_is_bounded(self) -> None:
        rng = random.Random(799)
        items = [
            _item(f"r{n:04d}", perceptual_hash=f"{rng.getrandbits(64):016x}")
            for n in range(300)
        ]
        policy = CompactionPolicy(max_leaders=8)
        manifest = compact_experiences(items, policy)
        validate_manifest(manifest)
        self.assertLessEqual(manifest.comparisons, 300 * 8)
        self.assertIn("leader_limit", manifest.retained.values())
        limited = compact_experiences(
            _successes(30), CompactionPolicy(max_comparisons=5)
        )
        self.assertLessEqual(limited.comparisons, 5)
        self.assertIn("budget_exhausted", limited.retained.values())
        self.assertEqual(limited.removable_ids, ())
        split = compact_experiences(
            _successes(10), CompactionPolicy(max_cluster_size=4)
        )
        self.assertTrue(all(p.member_count <= 4 for p in split.prototypes))

    def test_input_over_limit_is_rejected(self) -> None:
        with self.assertRaises(ExperienceCompactionError):
            compact_experiences(_successes(4), CompactionPolicy(max_items=3))
        with self.assertRaises(ExperienceCompactionError):
            compact_experiences(_successes(1) * 2)
        with self.assertRaises(ExperienceCompactionError):
            _item("bad", perceptual_hash="xyz")
        with self.assertRaises(ExperienceCompactionError):
            CompactionPolicy(min_members=1)

    def test_shuffled_input_gives_same_manifest(self) -> None:
        rng = random.Random(1)
        items = [
            _item(f"m{n:03d}", perceptual_hash=_hash(n % 4, (n % 3) * 16))
            for n in range(60)
        ]
        expected = compact_experiences(items).to_dict()
        for _ in range(3):
            rng.shuffle(items)
            self.assertEqual(compact_experiences(items).to_dict(), expected)

    def test_report_compares_before_and_after(self) -> None:
        items = _successes(5) + [_item("f", outcome="failure")]
        report = compact_experiences(items).report
        self.assertEqual(report["before"]["bytes"], 600)
        self.assertEqual(report["after"]["bytes"], 200)
        self.assertEqual(report["after"]["class"], {"ordinary_success": 2})
        self.assertEqual(report["retention"]["failure"], {"total": 1, "retained": 1})
        self.assertEqual(report["value_before"]["unknown"], 6)
        self.assertEqual(
            report["coverage"],
            {"removable_items": 4, "max_distance_to_representative": 0.0},
        )
        near = compact_experiences(
            _successes(5) + [_item("near", perceptual_hash=_hash(2))]
        ).report["coverage"]
        self.assertEqual(near["max_distance_to_representative"], 2 / 64)

    def test_reproducible_successes_are_still_compacted(self) -> None:
        flags = {"seed": True, "frame": True, "artifact": True, "version": True}
        metadata = {"event_severity": "none", "reproducibility": flags}
        items = [_item(f"s{n}", metadata=metadata) for n in range(5)]
        failed = _item(
            "f",
            metadata={"event_severity": "failure", "reproducibility": flags},
        )
        manifest = compact_experiences(items + [failed])
        self.assertEqual(manifest.prototypes[0].member_count, 5)
        self.assertEqual(manifest.retained, {"f": "high_failure_value"})

    def test_prototype_matches_schema(self) -> None:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema)
        data = compact_experiences(_successes(5)).prototypes[0].to_dict()
        validator.validate(data)
        self.assertFalse(validator.is_valid({**data, "member_count": 1}))
        self.assertFalse(validator.is_valid({**data, "extra": 1}))


# {
#   "責務": "公開・失敗・rollbackで原本の扱いが壊れないことを確かめる",
#   "フィールド": "directory: 試験ごとの一時公開先"
# }
class PublishTests(unittest.TestCase):
    # {
    #   "責務": "試験ごとの一時公開先を用意する",
    #   "処理": ["一時フォルダを作り、終了時に消すよう登録する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def test_publish_and_rollback(self) -> None:
        first = compact_experiences(_successes(5))
        self.assertEqual(publish_compaction(first, self.directory), first.removable_ids)
        second = compact_experiences(
            _successes(8), previous_manifest_id=first.manifest_id
        )
        publish_compaction(second, self.directory)
        self.assertEqual(current_manifest_id(self.directory), second.manifest_id)
        self.assertEqual(rollback_compaction(self.directory), first.manifest_id)
        stored = json.loads(
            (self.directory / "manifests" / f"{first.manifest_id}.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(stored, first.to_dict())
        self.assertIsNone(rollback_compaction(self.directory))
        self.assertIsNone(current_manifest_id(self.directory))

    def test_publish_failure_keeps_previous_manifest(self) -> None:
        first = compact_experiences(_successes(5))
        publish_compaction(first, self.directory)
        second = compact_experiences(
            _successes(8), previous_manifest_id=first.manifest_id
        )
        with mock.patch.object(
            experience_compaction.os, "replace", side_effect=OSError("disk")
        ):
            with self.assertRaises(OSError):
                publish_compaction(second, self.directory)
        self.assertEqual(current_manifest_id(self.directory), first.manifest_id)
        self.assertEqual(list(self.directory.rglob("*.tmp")), [])

    def test_pointer_failure_can_be_retried(self) -> None:
        manifest = compact_experiences(_successes(5))
        replace = experience_compaction.os.replace

        # {
        #   "責務": "指し先の置換だけを失敗させる",
        #   "処理": ["current.jsonならOSError、他は本物の置換をする"],
        #   "引数": {"source": "一時ファイル", "target": "置換先"},
        #   "戻り値": []
        # }
        def fail_pointer(source, target) -> None:
            if Path(target).name == "current.json":
                raise OSError("disk")
            replace(source, target)

        with mock.patch.object(
            experience_compaction.os, "replace", side_effect=fail_pointer
        ):
            with self.assertRaises(OSError):
                publish_compaction(manifest, self.directory)
        self.assertIsNone(current_manifest_id(self.directory))
        self.assertEqual(
            publish_compaction(manifest, self.directory), manifest.removable_ids
        )

    def test_publish_waits_for_the_lock(self) -> None:
        manifest = compact_experiences(_successes(5))
        with cross_process_file_lock(self.directory / ".publish.lock"):
            with mock.patch.object(
                experience_compaction, "PUBLISH_LOCK_TIMEOUT_SECONDS", 0.05
            ):
                with self.assertRaises(TimeoutError):
                    publish_compaction(manifest, self.directory)
        self.assertIsNone(current_manifest_id(self.directory))

    def test_broken_pointer_is_reported(self) -> None:
        (self.directory / "current.json").write_text("{", encoding="utf-8")
        with self.assertRaises(ExperienceCompactionError):
            current_manifest_id(self.directory)

    def test_tampered_or_stale_manifest_is_rejected(self) -> None:
        manifest = compact_experiences(_successes(5))
        tampered = dataclasses.replace(
            manifest, removable_ids=tuple(sorted(manifest.members))
        )
        with self.assertRaises(ExperienceCompactionError):
            publish_compaction(tampered, self.directory)
        publish_compaction(manifest, self.directory)
        with self.assertRaises(ExperienceCompactionError):
            publish_compaction(manifest, self.directory)


if __name__ == "__main__":
    unittest.main()
