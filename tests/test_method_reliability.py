"""Issue #553の信頼度プロファイルと相関グループ化の単体テスト。"""

import time
import unittest

from ai_game_player.method_reliability import (
    MAX_EVIDENCE,
    MAX_PROFILES,
    MethodEvidence,
    MethodKey,
    MethodReliabilityProfile,
    MethodReliabilityTable,
    ReliabilityKind,
    ResolvedReliability,
    TaskCategory,
    group_evidence,
)


# {
#   "責務": {"_key": "テスト用の手法キーを作る"},
#   "処理": ["既定値の手法キーに引数で指定された項目だけを上書きして返す"],
#   "引数": {"method_id": "手法ID", "model_id": "モデルID", "version": "版"},
#   "戻り値": {"MethodKey": "手法キー"}
# }
def _key(
    method_id: str = "ocr", model_id: str | None = None, version: str = "v1"
) -> MethodKey:
    return MethodKey(method_id, version, "local", model_id, None)


# {
#   "責務": {"_evidence": "テスト用の証拠を作る"},
#   "処理": ["必須項目を既定値で埋め、指定された項目だけ上書きして証拠を返す"],
#   "引数": {"evidence_id": "証拠ID", "method": "手法キー", "frame_id": "画面ID", "turn": "手番", "generation": "画面世代", "correlation_id": "相関ID", "game_id": "ゲームID", "scene_id": "場面ID"},
#   "戻り値": {"MethodEvidence": "証拠"}
# }
def _evidence(
    evidence_id: str,
    method: MethodKey,
    *,
    frame_id: str | None = "f1",
    turn: int = 1,
    generation: int = 1,
    correlation_id: str | None = None,
    game_id: str = "g1",
    scene_id: str = "s1",
) -> MethodEvidence:
    return MethodEvidence(
        evidence_id=evidence_id,
        method=method,
        task=TaskCategory.TEXT,
        game_id=game_id,
        scene_id=scene_id,
        frame_generation=generation,
        turn=turn,
        captured_at_ns=1000,
        frame_id=frame_id,
        correlation_id=correlation_id,
    )


# {
#   "責務": {"MethodReliabilityTest": "#553の受入条件（検索・区別・束ね・否定例・時間）を確かめる"},
#   "フィールド": {}
# }
class MethodReliabilityTest(unittest.TestCase):
    # {
    #   "責務": {"test_groups_frameless_evidence_only_within_turn_and_method": "画面を持たない証拠の束ね方を確かめる"},
    #   "処理": ["同じ手番と手法の2件は1グループ、手番か版が違う件は別グループになることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_groups_frameless_evidence_only_within_turn_and_method(self) -> None:
        items = (
            _evidence("ev-a", _key("prior"), frame_id=None, turn=1),
            _evidence("ev-b", _key("prior"), frame_id=None, turn=1),
            _evidence("ev-c", _key("prior"), frame_id=None, turn=2),
            _evidence("ev-d", _key("prior", version="v2"), frame_id=None, turn=1),
        )
        result = group_evidence(items, current_frame_generation=1)
        self.assertEqual(
            [group.evidence_ids for group in result.groups],
            [("ev-a", "ev-b"), ("ev-c",), ("ev-d",)],
        )

    # {
    #   "責務": {"test_does_not_group_same_frame_id_across_games_or_scenes": "画面IDが同じでも別の場面は束ねないことを確かめる"},
    #   "処理": ["ゲームか場面だけが違う3件を作り、3つの単独グループになることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_does_not_group_same_frame_id_across_games_or_scenes(self) -> None:
        items = (
            _evidence("ev-a", _key("ocr")),
            _evidence("ev-b", _key("ocr"), game_id="g2"),
            _evidence("ev-c", _key("ocr"), scene_id="s2"),
        )
        result = group_evidence(items, current_frame_generation=1)
        self.assertEqual(len(result.groups), 3)

    # {
    #   "責務": {"test_resolves_different_profiles_by_task_and_scene": "問題種別と場面で異なるプロファイルを選べることを確かめる"},
    #   "処理": ["同じ手法に対し、問題種別と場面が違うプロファイルを作り、検索結果の値を比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_resolves_different_profiles_by_task_and_scene(self) -> None:
        method = _key()
        table = MethodReliabilityTable(
            "t1",
            (
                MethodReliabilityProfile(method, TaskCategory.TEXT, 0.9, "g1", "s1"),
                MethodReliabilityProfile(method, TaskCategory.TEXT, 0.4, "g1", "s2"),
                MethodReliabilityProfile(method, TaskCategory.NUMERIC, 0.7),
            ),
        )
        self.assertEqual(
            table.resolve(method, TaskCategory.TEXT, game_id="g1", scene_id="s1").value,
            0.9,
        )
        self.assertEqual(
            table.resolve(method, TaskCategory.TEXT, game_id="g1", scene_id="s2").value,
            0.4,
        )
        self.assertEqual(table.resolve(method, TaskCategory.NUMERIC).value, 0.7)
        self.assertEqual(
            table.resolve(method, TaskCategory.ICON).kind, ReliabilityKind.UNKNOWN
        )

    # {
    #   "責務": {"test_falls_back_from_scene_to_game_to_global": "場面→ゲーム→全体の順に戻ることを確かめる"},
    #   "処理": ["全体とゲームだけの2プロファイルを作り、場面や別ゲームでの検索結果を比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_falls_back_from_scene_to_game_to_global(self) -> None:
        method = _key()
        table = MethodReliabilityTable(
            "t1",
            (
                MethodReliabilityProfile(method, TaskCategory.TEXT, 0.2),
                MethodReliabilityProfile(method, TaskCategory.TEXT, 0.5, "g1"),
            ),
        )
        self.assertEqual(
            table.resolve(method, TaskCategory.TEXT, game_id="g1", scene_id="s9").value,
            0.5,
        )
        self.assertEqual(
            table.resolve(method, TaskCategory.TEXT, game_id="g2", scene_id="s1").value,
            0.2,
        )
        self.assertEqual(table.resolve(method, TaskCategory.TEXT).value, 0.2)

    # {
    #   "責務": {"test_groups_same_frame_and_model": "同じ画面とモデルの証拠が1グループになることを確かめる"},
    #   "処理": ["手法IDが違い同じモデルの2件を同じ画面に置き、1グループになることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_groups_same_frame_and_model(self) -> None:
        a = _evidence("ev-a", _key("ocr", model_id="m1"))
        b = _evidence("ev-b", _key("ui", model_id="m1"))
        result = group_evidence((a, b), current_frame_generation=1)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].evidence_ids, ("ev-a", "ev-b"))

    # {
    #   "責務": {"test_groups_same_frame_and_method": "同じ画面と同じ手法IDの証拠が1グループになることを確かめる"},
    #   "処理": ["モデルを持たない同じ手法IDの2件を同じ画面に置き、1グループになることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_groups_same_frame_and_method(self) -> None:
        a = _evidence("ev-a", _key("ocr", version="v1"))
        b = _evidence("ev-b", _key("ocr", version="v1"), turn=2)
        result = group_evidence((a, b), current_frame_generation=1)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].evidence_ids, ("ev-a", "ev-b"))

    # {
    #   "責務": {"test_grouping_is_transitive": "推移的な連結と入力順に依らない結果を確かめる"},
    #   "処理": ["AとBを画面で、BとCを相関IDでつなぎ、順序を逆にしても同じ1グループになることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_grouping_is_transitive(self) -> None:
        method_a = _key("ocr", model_id="m1")
        method_b = _key("ui", model_id="m1")
        a = _evidence("ev-a", method_a, frame_id="f1")
        b = _evidence("ev-b", method_b, frame_id="f1", correlation_id="c9")
        c = _evidence("ev-c", _key("icon"), frame_id="f2", correlation_id="c9")
        forward = group_evidence((a, b, c), current_frame_generation=1)
        reversed_result = group_evidence((c, b, a), current_frame_generation=1)
        self.assertEqual(forward, reversed_result)
        self.assertEqual(len(forward.groups), 1)
        self.assertEqual(forward.groups[0].evidence_ids, ("ev-a", "ev-b", "ev-c"))
        self.assertEqual(forward.groups[0].correlation_id, "c9")

    # {
    #   "責務": {"test_groups_by_explicit_correlation_id": "明示の相関IDで画面が違っても束ねることを確かめる"},
    #   "処理": ["画面と手法が違い相関IDだけ同じ2件を作り、1グループで相関IDが引き継がれることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_groups_by_explicit_correlation_id(self) -> None:
        a = _evidence("ev-a", _key("ocr"), frame_id="f1", correlation_id="c1")
        b = _evidence("ev-b", _key("ui"), frame_id="f2", correlation_id="c1")
        result = group_evidence((a, b), current_frame_generation=1)
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].correlation_id, "c1")

    # {
    #   "責務": {"test_does_not_group_different_frames": "違う画面の証拠を束ねないことを確かめる"},
    #   "処理": ["同じモデルで画面だけ違う2件を作り、2つの単独グループになることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_does_not_group_different_frames(self) -> None:
        a = _evidence("ev-a", _key("ocr", model_id="m1"), frame_id="f1")
        b = _evidence("ev-b", _key("ui", model_id="m1"), frame_id="f2")
        result = group_evidence((a, b), current_frame_generation=1)
        self.assertEqual(len(result.groups), 2)
        for group in result.groups:
            self.assertEqual(len(group.evidence_ids), 1)
            self.assertTrue(group.correlation_id.startswith("corr-"))
            self.assertEqual(len(group.correlation_id), len("corr-") + 32)

    # {
    #   "責務": {"test_declared_measured_calibrated_are_distinct": "宣言・実測・校正の3種類が区別されることを確かめる"},
    #   "処理": ["3つの手法それぞれに由来の違うプロファイルを置き、種類と値とプロファイル辞書の版を比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_declared_measured_calibrated_are_distinct(self) -> None:
        declared = _key("declared")
        measured = _key("measured")
        calibrated = _key("calibrated")
        table = MethodReliabilityTable(
            "t1",
            (
                MethodReliabilityProfile(declared, TaskCategory.TEXT, 0.6),
                MethodReliabilityProfile(
                    measured,
                    TaskCategory.TEXT,
                    0.5,
                    measured_reliability=0.8,
                    sample_count=5,
                ),
                MethodReliabilityProfile(
                    calibrated,
                    TaskCategory.TEXT,
                    0.5,
                    measured_reliability=0.7,
                    sample_count=5,
                    calibration_id="cal-1",
                ),
            ),
        )
        kinds = [
            table.resolve(method, TaskCategory.TEXT).kind
            for method in (declared, measured, calibrated)
        ]
        self.assertEqual(
            kinds,
            [
                ReliabilityKind.DECLARED,
                ReliabilityKind.MEASURED,
                ReliabilityKind.CALIBRATED,
            ],
        )
        self.assertEqual(table.resolve(declared, TaskCategory.TEXT).value, 0.6)
        self.assertEqual(table.resolve(measured, TaskCategory.TEXT).value, 0.8)
        self.assertEqual(table.resolve(calibrated, TaskCategory.TEXT).value, 0.7)
        self.assertEqual(
            table.profiles[0].to_dict()["schema"], "method-reliability-profile/v1"
        )

    # {
    #   "責務": {"test_calibration_is_declared_only_with_calibration_id": "校正版のIDがある時だけ校正の申告ありになることを確かめる"},
    #   "処理": ["校正版なしと校正版ありの証拠を作り、declares_calibrationを比べ、scoreなしの校正版は拒否されることを確かめる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_calibration_is_declared_only_with_calibration_id(self) -> None:
        base = _evidence("ev-a", _key())
        uncalibrated = MethodEvidence(**{**_fields(base), "score": 0.9})
        calibrated = MethodEvidence(
            **{**_fields(base), "score": 0.9, "calibration_id": "cal-1"}
        )
        self.assertFalse(uncalibrated.declares_calibration)
        self.assertTrue(calibrated.declares_calibration)
        self.assertEqual(uncalibrated.to_dict()["schema"], "method-evidence/v1")
        with self.assertRaises(ValueError):
            MethodEvidence(**{**_fields(base), "calibration_id": "cal-1"})

    # {
    #   "責務": {"test_unknown_method_or_version_stays_unknown": "版・モデル・手法が違う場合に不明のまま返すことを確かめる"},
    #   "処理": ["版違い・モデル違い・手法違いの検索を行い、kind・値・プロファイルがすべて不明を示すことを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_unknown_method_or_version_stays_unknown(self) -> None:
        table = MethodReliabilityTable(
            "t1",
            (
                MethodReliabilityProfile(
                    _key("ocr", "m1", "v1"), TaskCategory.TEXT, 0.9
                ),
            ),
        )
        for method in (
            _key("ocr", "m1", "v2"),
            _key("ocr", "m2", "v1"),
            _key("ui", "m1", "v1"),
        ):
            resolved = table.resolve(method, TaskCategory.TEXT)
            self.assertEqual(resolved.kind, ReliabilityKind.UNKNOWN)
            self.assertIsNone(resolved.value)
            self.assertIsNone(resolved.profile)

    # {
    #   "責務": {"test_generated_group_id_avoids_declared_ids": "自動生成のグループIDが申告済みの相関IDと重ならないことを確かめる"},
    #   "処理": ["単独の証拠の生成IDを、別の画面の証拠に申告して束ね直す", "2グループのIDが異なり、申告IDが変わらず、入力順に依らないことを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_generated_group_id_avoids_declared_ids(self) -> None:
        plain = _evidence("ev-a", _key("ocr"))
        first = group_evidence((plain,), current_frame_generation=1)
        reused = first.groups[0].correlation_id
        other = _evidence("ev-b", _key("ui"), frame_id="f2", correlation_id=reused)
        result = group_evidence((plain, other), current_frame_generation=1)
        self.assertEqual(
            result, group_evidence((other, plain), current_frame_generation=1)
        )
        self.assertEqual(result.groups[1].correlation_id, reused)
        self.assertNotEqual(result.groups[0].correlation_id, reused)

    # {
    #   "責務": {"test_rejects_contradicting_resolved_reliability": "由来・値・プロファイルが矛盾する検索結果を作れないことを確かめる"},
    #   "処理": ["不明なのに値あり、値の違い、由来の違いを作り、ValueErrorを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_rejects_contradicting_resolved_reliability(self) -> None:
        profile = MethodReliabilityProfile(_key(), TaskCategory.TEXT, 0.6)
        ResolvedReliability(ReliabilityKind.DECLARED, 0.6, profile)
        for kind, value, source in (
            (ReliabilityKind.UNKNOWN, 0.9, None),
            (ReliabilityKind.DECLARED, None, None),
            (ReliabilityKind.CALIBRATED, 0.6, profile),
            (ReliabilityKind.DECLARED, 0.7, profile),
        ):
            with self.assertRaises(ValueError):
                ResolvedReliability(kind, value, source)

    # {
    #   "責務": {"test_stale_generation_is_listed_not_grouped": "古い世代の証拠がグループに入らず除外一覧に出ることを確かめる"},
    #   "処理": ["現在世代と古い世代の同じ画面の証拠を入れ、古いIDが除外一覧にあり、グループに無いことを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_stale_generation_is_listed_not_grouped(self) -> None:
        current = _evidence("ev-now", _key("ocr", model_id="m1"), generation=2)
        stale = _evidence("ev-old", _key("ui", model_id="m1"), generation=1)
        result = group_evidence((current, stale), current_frame_generation=2)
        self.assertEqual(result.stale_ids, ("ev-old",))
        grouped_ids = [eid for group in result.groups for eid in group.evidence_ids]
        self.assertEqual(grouped_ids, ["ev-now"])

    # {
    #   "責務": {"test_rejects_invalid_values": "不正な値・型・識別子を ValueError で拒否することを確かめる"},
    #   "処理": ["代表的な不正入力を1件ずつ作り、ValueError になることを比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_rejects_invalid_values(self) -> None:
        method = _key()
        with self.assertRaises(ValueError):
            MethodReliabilityProfile(method, TaskCategory.TEXT, True)
        with self.assertRaises(ValueError):
            MethodReliabilityProfile(method, TaskCategory.TEXT, 1.5)
        with self.assertRaises(ValueError):
            MethodReliabilityProfile(method, TaskCategory.TEXT, float("nan"))
        with self.assertRaises(ValueError):
            MethodReliabilityProfile(method, TaskCategory.TEXT, 0.5, scene_id="s1")
        with self.assertRaises(ValueError):
            MethodReliabilityProfile(
                method, TaskCategory.TEXT, 0.5, measured_reliability=0.5
            )
        with self.assertRaises(ValueError):
            MethodReliabilityProfile(method, TaskCategory.TEXT, 0.5, latency_ms=10**400)
        with self.assertRaises(ValueError):
            MethodKey("Bad Id", "v1", "local")
        with self.assertRaises(ValueError):
            MethodKey("sk-abc", "v1", "local")
        base = _evidence("ev-a", method)
        with self.assertRaises(ValueError):
            MethodEvidence(**{**_fields(base), "roi": [0, 0, 1, 1]})
        with self.assertRaises(ValueError):
            MethodEvidence(**{**_fields(base), "roi": (0, 0, 0, 1)})
        with self.assertRaises(ValueError):
            MethodEvidence(**{**_fields(base), "frame_generation": True})
        with self.assertRaises(ValueError):
            group_evidence([base], current_frame_generation=1)
        with self.assertRaises(ValueError):
            group_evidence((base,), current_frame_generation=True)
        table = MethodReliabilityTable("t1", ())
        with self.assertRaises(ValueError):
            table.resolve(method, TaskCategory.TEXT, scene_id="s1")

    # {
    #   "責務": {"test_rejects_duplicates_and_over_capacity": "重複と上限超過を黙って切り捨てずに拒否することを確かめる"},
    #   "処理": ["重複プロファイル、上限超過のプロファイル、重複証拠ID、上限超過の証拠を作り、ValueError を比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_rejects_duplicates_and_over_capacity(self) -> None:
        method = _key()
        profile = MethodReliabilityProfile(method, TaskCategory.TEXT, 0.5)
        with self.assertRaises(ValueError):
            MethodReliabilityTable("t1", (profile, profile))
        too_many_profiles = tuple(
            MethodReliabilityProfile(_key(f"m{i:03d}"), TaskCategory.TEXT, 0.5)
            for i in range(MAX_PROFILES + 1)
        )
        with self.assertRaises(ValueError):
            MethodReliabilityTable("t1", too_many_profiles)
        a = _evidence("ev-a", method)
        with self.assertRaises(ValueError):
            group_evidence((a, a), current_frame_generation=1)
        too_many_evidence = tuple(
            _evidence(f"ev-{i:03d}", method, frame_id=None, turn=i)
            for i in range(MAX_EVIDENCE + 1)
        )
        with self.assertRaises(ValueError):
            group_evidence(too_many_evidence, current_frame_generation=1)

    # {
    #   "責務": {"test_lookup_and_grouping_stay_within_budget": "256件の検索とグループ化が時間の上限内に収まることを確かめる"},
    #   "処理": ["256件の表と証拠を作り、検索100回とグループ化100回の時間を測り、95パーセンタイルを上限と比べる"],
    #   "引数": {"self": "テストケース"},
    #   "戻り値": []
    # }
    def test_lookup_and_grouping_stay_within_budget(self) -> None:
        profiles = tuple(
            MethodReliabilityProfile(
                _key(f"m{i:03d}", model_id=f"model{i % 4}"),
                TaskCategory.TEXT,
                0.5,
                f"g{i % 8}",
            )
            for i in range(MAX_PROFILES)
        )
        table = MethodReliabilityTable("t1", profiles)
        target = _key("m100", model_id="model0")
        lookup_times = []
        for _ in range(100):
            started = time.perf_counter()
            table.resolve(target, TaskCategory.TEXT, game_id="g4", scene_id=None)
            lookup_times.append(time.perf_counter() - started)
        evidence = tuple(
            _evidence(
                f"ev-{i:03d}",
                _key(f"m{i % 16:03d}", model_id=f"model{i % 4}"),
                frame_id=f"f{i % 32}",
                turn=i,
            )
            for i in range(MAX_EVIDENCE)
        )
        group_times = []
        for _ in range(100):
            started = time.perf_counter()
            group_evidence(evidence, current_frame_generation=1)
            group_times.append(time.perf_counter() - started)
        self.assertLess(sorted(lookup_times)[94], 0.05)
        self.assertLess(sorted(group_times)[94], 0.5)


# {
#   "責務": {"_fields": "証拠の既定フィールドを辞書にする（テストで一部だけ変えるため）"},
#   "処理": ["MethodEvidence の各フィールドの現在値を辞書に写す"],
#   "引数": {"evidence": "元の証拠"},
#   "戻り値": {"dict": "フィールド名と値"}
# }
def _fields(evidence: MethodEvidence) -> dict[str, object]:
    return {
        "evidence_id": evidence.evidence_id,
        "method": evidence.method,
        "task": evidence.task,
        "game_id": evidence.game_id,
        "scene_id": evidence.scene_id,
        "frame_generation": evidence.frame_generation,
        "turn": evidence.turn,
        "captured_at_ns": evidence.captured_at_ns,
        "frame_id": evidence.frame_id,
        "score": evidence.score,
        "calibration_id": evidence.calibration_id,
        "roi": evidence.roi,
        "correlation_id": evidence.correlation_id,
        "cost_ms": evidence.cost_ms,
    }


if __name__ == "__main__":
    unittest.main()
