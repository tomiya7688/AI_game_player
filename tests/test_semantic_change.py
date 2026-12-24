import json
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

from ai_game_player.change_snapshot import (
    ChangeSnapshot,
    CoverageRecord,
    CoverageStatus,
    ElementSnapshot,
    ObservationRef,
    SnapshotStatus,
    TimingStatus,
)
from ai_game_player.localized_change import BatchStatus, ChangeKind, compare
from ai_game_player.semantic_change import (
    Category,
    SemanticDelta,
    SemanticProfile,
    ValueJudgement,
    interpret,
)

GOLDEN = Path(__file__).parent / "fixtures" / "semantic_change" / "golden.json"
IMAGES = Path(__file__).parent / "fixtures" / "2048"
# 2枚の画像で読んだ得点の差（1824 から 1808）
SCORE_GAIN = -16


# {
#   "責務": {"el": "手書きの要素を作る"},
#   "処理": ["既定値へ指定の値を上書きする"],
#   "引数": {"ref": "要素ID", "text": "文字", "value": "数値", "key": "意味キー", "bbox": "位置"},
#   "戻り値": {"ElementSnapshot": "要素"}
# }
def el(ref="a", text=None, value=None, key=None, bbox=(0, 0, 20, 20)):
    return ElementSnapshot(
        ref, "click", "label", bbox, text, value, key, 0.9, "fixture", None
    )


# {
#   "責務": {"snap": "前後いずれかの手書きSnapshotを作る"},
#   "処理": ["前後で時刻とframeを進め、coverageから全体のstatusを決める"],
#   "引数": {"elements": "要素の列", "after": "後の側ならTrue", "covered": "coverageの状態", "ref_overrides": "観測参照の上書き"},
#   "戻り値": {"ChangeSnapshot": "観測"}
# }
def snap(*elements, after=False, covered="COMPLETE", **ref_overrides):
    values = dict(
        session_id="session",
        target_id="target",
        source_id="source",
        source_generation=0,
        action_generation=0,
        frame_id="f2" if after else "f1",
        frame_sequence=2 if after else 1,
        screen_id="screen",
        state_signature="sig",
        captured_ns=200 if after else 100,
        clock_id="clock",
        timing_status=TimingStatus.VERIFIED,
        scene_id="scene",
        coordinate_space="screen",
        width=1000,
        height=1000,
    )
    values.update(ref_overrides)
    complete = covered == "COMPLETE"
    record = CoverageRecord(
        (0, 0, values["width"], values["height"]),
        CoverageStatus(covered),
        "cap" if complete else None,
        "ev" if complete else None,
        False if complete else None,
    )
    return ChangeSnapshot(
        ref=ObservationRef(**values),
        elements=tuple(elements),
        scalars=(),
        coverage=(record,),
        status=SnapshotStatus(covered),
        reasons=(),
    )


# {
#   "責務": {"run": "前後を比較して解釈する"},
#   "処理": ["compareの結果をinterpretへ渡す"],
#   "引数": {"before": "操作前", "after": "操作後", "profile": "登録内容"},
#   "戻り値": {"SemanticChangeBatch": "結果"}
# }
def run(before, after, profile):
    return interpret(
        compare(before, after), before=before, after=after, profile=profile
    )


# {
#   "責務": {"pair": "同じ位置の1要素の前後を解釈する"},
#   "処理": ["前後の要素を作り、解釈して結果を返す"],
#   "引数": {"old": "前の要素の指定", "new": "後の要素の指定", "profile": "登録内容"},
#   "戻り値": {"SemanticChangeBatch": "結果"}
# }
def pair(old, new, profile=SemanticProfile()):
    return run(snap(el(**old)), snap(el(**new), after=True), profile)


# {
#   "責務": {"SemanticChangeTest": "#645の受入条件を確かめる"},
#   "フィールド": {}
# }
class SemanticChangeTest(unittest.TestCase):
    # {
    #   "責務": {"only": "差分が1件であることを確かめて返す"},
    #   "処理": ["件数を検査する"],
    #   "引数": {"batch": "結果"},
    #   "戻り値": {"SemanticDelta": "差分"}
    # }
    def only(self, batch):
        self.assertEqual(len(batch.deltas), 1)
        return batch.deltas[0]

    # {
    #   "責務": {"test_resource_without_goal": "目標の無いHP減少は良し悪しを決めない"},
    #   "処理": ["差と分類を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_resource_without_goal(self):
        batch = pair(dict(value=60, key="hp"), dict(value=45, key="hp"))
        delta = self.only(batch)
        self.assertEqual(delta.category, Category.NUMERIC_RESOURCE)
        self.assertEqual(delta.delta, -15)
        self.assertEqual(delta.value_judgement, ValueJudgement.UNKNOWN)
        self.assertEqual(delta.change_refs, ("change:0",))
        self.assertEqual(batch.status, BatchStatus.COMPLETE)

    # {
    #   "責務": {"test_goal_direction": "目標の向きで良し悪しを決める"},
    #   "処理": ["増加、逆向き、IGNORE、差0を順に確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_goal_direction(self):
        cases = (
            ("INCREASE", 110, ValueJudgement.PROGRESS),
            ("DECREASE", 110, ValueJudgement.LOSS),
            ("IGNORE", 110, ValueJudgement.NEUTRAL),
        )
        for goal, value, expected in cases:
            with self.subTest(goal=goal):
                profile = SemanticProfile(goal_direction_by_key={"score": goal})
                delta = self.only(
                    pair(
                        dict(value=100, key="score"),
                        dict(value=value, key="score"),
                        profile,
                    )
                )
                self.assertEqual(delta.category, Category.NUMERIC_PROGRESS)
                self.assertEqual((delta.delta, delta.value_judgement), (10, expected))
        moved = self.only(
            pair(
                dict(value=5, key="score"),
                dict(value=5, key="score", bbox=(2, 0, 20, 20)),
            )
        )
        self.assertEqual(
            (moved.delta, moved.value_judgement), (0, ValueJudgement.NEUTRAL)
        )

    # {
    #   "責務": {"test_text_and_move_are_one_delta": "同じ組の複数の差分は1件にまとめる"},
    #   "処理": ["移動と文字の数値変化を同時に起こす"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_text_and_move_are_one_delta(self):
        delta = self.only(
            pair(
                dict(text="100", key="score"),
                dict(text=" 110 ", key="score", bbox=(2, 0, 20, 20)),
            )
        )
        self.assertEqual(delta.delta, 10)
        self.assertEqual(delta.change_refs, ("change:0", "change:1"))

    # {
    #   "責務": {"test_dialog_presence": "登録したdialogとmenuだけを開閉と読む"},
    #   "処理": ["出現、消失、役割不明、観測不足を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_dialog_presence(self):
        profile = SemanticProfile(role_by_element={"d": "dialog", "m": "menu"})
        opened = self.only(run(snap(), snap(el("d"), after=True), profile))
        self.assertEqual(
            (opened.category, opened.reason), (Category.UI_PRESENCE, "dialog_opened")
        )
        self.assertEqual(opened.after_bbox, (0, 0, 20, 20))
        closed = self.only(run(snap(el("m")), snap(after=True), profile))
        self.assertEqual(closed.reason, "menu_closed")
        self.assertEqual(closed.before_bbox, (0, 0, 20, 20))
        unknown = run(snap(), snap(el("x"), after=True), profile)
        self.assertEqual(self.only(unknown).category, Category.UNKNOWN)
        self.assertIn("role_unknown", [r.reason for r in unknown.unresolved_requests])
        hidden = run(
            snap(covered="PARTIAL"), snap(el("d"), after=True), profile
        ).deltas[0]
        self.assertEqual(hidden.category, Category.UNKNOWN)

    # {
    #   "責務": {"test_unparsed_numbers": "曖昧な表記は直さず未解決にする"},
    #   "処理": ["桁区切り、O混同、NaN、全角、指数を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unparsed_numbers(self):
        for text in ("1,000", "1O", "NaN", "１.０", "1e3", "inf", ".5"):
            with self.subTest(text=text):
                batch = pair(
                    dict(text="100", key="score"), dict(text=text, key="score")
                )
                delta = self.only(batch)
                self.assertEqual(delta.category, Category.UNKNOWN)
                self.assertIsNone(delta.delta)
                self.assertEqual(delta.after_value, text)
                self.assertEqual(delta.interpretation_confidence, 0.0)
                self.assertEqual(
                    [r.reason for r in batch.unresolved_requests], ["numeric_unparsed"]
                )
                self.assertEqual(batch.status, BatchStatus.PARTIAL)

    # {
    #   "責務": {"test_labels_are_not_keys": "ラベルの単語から得点や勝敗を決めない"},
    #   "処理": ["BESTとCLEAR CACHEを文字の変化として扱う"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_labels_are_not_keys(self):
        for text in ("BEST 100", "CLEAR CACHE"):
            with self.subTest(text=text):
                delta = self.only(pair(dict(text="Start"), dict(text=text)))
                self.assertEqual(delta.category, Category.TEXT)
                self.assertIsNone(delta.semantic_key)
                self.assertIsNone(delta.delta)
                self.assertEqual(delta.value_judgement, ValueJudgement.UNKNOWN)

    # {
    #   "責務": {"test_untrusted_inputs": "遮蔽、異source、古いframe、参照違いは断定しない"},
    #   "処理": ["UNKNOWNと空の観測フィールドを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_untrusted_inputs(self):
        profile = SemanticProfile()
        before = snap(el(value=60, key="hp"), el("b", value=1, bbox=(100, 0, 20, 20)))
        occluded = snap(el(value=45, key="hp"), after=True, covered="UNKNOWN")
        batch = run(before, occluded, profile)
        self.assertEqual(batch.status, BatchStatus.UNKNOWN)
        self.assertEqual(batch.observed_fields, ())
        for delta in batch.deltas:
            self.assertEqual(delta.category, Category.UNKNOWN)
            self.assertEqual(delta.identity_confidence, 0.0)
        for overrides in (dict(source_id="other"), dict(captured_ns=50)):
            with self.subTest(overrides=overrides):
                after = snap(el(value=45, key="hp"), after=True, **overrides)
                batch = run(before, after, profile)
                self.assertEqual(batch.status, BatchStatus.UNKNOWN)
                self.assertEqual((batch.deltas, batch.observed_fields), ((), ()))
        after = snap(el(value=45, key="hp"), after=True)
        stale = compare(before, after)
        other = snap(el(value=45, key="hp"), after=True, frame_id="f9")
        batch = interpret(stale, before=before, after=other, profile=profile)
        self.assertEqual((batch.status, batch.deltas), (BatchStatus.UNKNOWN, ()))

    # {
    #   "責務": {"test_key_unit_and_alias": "別名は完全一致で解決し、キーと単位の矛盾は保留する"},
    #   "処理": ["別名、大文字違い、単位違い、キー違いを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_key_unit_and_alias(self):
        profile = SemanticProfile(
            semantic_key_aliases={"life_points": "hp", "hp_rate": "hp"},
            units_by_key={"hp": "point", "hp_rate": "percent"},
        )
        old = dict(value=60, key="hp")
        aliased = self.only(pair(old, dict(value=45, key="life_points"), profile))
        self.assertEqual((aliased.semantic_key, aliased.delta), ("hp", -15))
        self.assertEqual(aliased.unit, "point")
        for key, reason in (
            ("hp_rate", "unit_conflict"),
            ("Life_Points", "key_conflict"),
            (None, "key_conflict"),
        ):
            with self.subTest(key=key):
                delta = self.only(pair(old, dict(value=45, key=key), profile))
                self.assertEqual(delta.category, Category.UNKNOWN)
                self.assertEqual((delta.delta, delta.reason), (None, reason))

    # {
    #   "責務": {"test_unknown_key": "未登録の数値キーは意味の推定を求める"},
    #   "処理": ["未登録と登録済みの扱いの違いを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_key(self):
        old, new = dict(value=1, key="mana"), dict(value=2, key="mana")
        batch = pair(old, new)
        self.assertEqual(self.only(batch).category, Category.UNKNOWN)
        self.assertEqual(
            [r.reason for r in batch.unresolved_requests], ["meaning_unknown"]
        )
        declared = SemanticProfile(goal_direction_by_key={"mana": "INCREASE"})
        batch = pair(old, new, declared)
        self.assertEqual(self.only(batch).value_judgement, ValueJudgement.PROGRESS)
        self.assertEqual(batch.unresolved_requests, ())

    # {
    #   "責務": {"test_without_profile": "profileが無ければ既知キーでも意味を決めない"},
    #   "処理": ["全てUNKNOWNで追加要求が残ることを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_without_profile(self):
        batch = pair(dict(value=60, key="hp"), dict(value=45, key="hp"), None)
        delta = self.only(batch)
        self.assertEqual(delta.category, Category.UNKNOWN)
        self.assertEqual(delta.value_judgement, ValueJudgement.UNKNOWN)
        self.assertIsNone(delta.delta)
        self.assertEqual((delta.before_value, delta.after_value), (60, 45))
        self.assertIn("profile_missing", [r.reason for r in batch.unresolved_requests])
        self.assertEqual(batch.status, BatchStatus.PARTIAL)

    # {
    #   "責務": {"test_unchanged_field_is_kept": "変化の無い可視の値を残す"},
    #   "処理": ["score 100のままを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unchanged_field_is_kept(self):
        batch = pair(dict(value=100, key="score"), dict(value=100, key="score"))
        self.assertEqual(batch.deltas, ())
        (field,) = batch.observed_fields
        self.assertEqual((field.semantic_key, field.value), ("score", 100))

    # {
    #   "責務": {"test_scene": "場面の変化は観測の手掛かりとして扱う"},
    #   "処理": ["SCENEを返し、観測フィールドを作らないことを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_scene(self):
        before = snap(el(value=1, key="score"))
        after = snap(el(value=1, key="score"), after=True, scene_id="next")
        batch = run(before, after, SemanticProfile())
        delta = self.only(batch)
        self.assertEqual(delta.category, Category.SCENE)
        self.assertEqual((delta.before_value, delta.after_value), ("scene", "next"))
        self.assertEqual(batch.observed_fields, ())

    # {
    #   "責務": {"test_capacity": "128件は打切らず、129件はPARTIALにする"},
    #   "処理": ["手書きの差分列で境界を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_capacity(self):
        before, after = snap(), snap(after=True)
        template = compare(snap(el()), snap(after=True)).changes[0]
        self.assertEqual(template.kind, ChangeKind.DISAPPEARED)
        for count, expected in ((128, False), (129, True)):
            with self.subTest(count=count):
                changes = tuple(
                    replace(template, before_ref=f"e{i}") for i in range(count)
                )
                source = replace(compare(before, after), changes=changes)
                batch = interpret(
                    source, before=before, after=after, profile=SemanticProfile()
                )
                self.assertEqual(len(batch.deltas), 128)
                self.assertEqual(
                    "capacity" in [r.reason for r in batch.unresolved_requests],
                    expected,
                )
                self.assertEqual(batch.status, BatchStatus.PARTIAL)

    # {
    #   "責務": {"test_contract": "入力の型、profileの不変性、代替候補の上限を確かめる"},
    #   "処理": ["不正な引数と登録内容を拒否する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_contract(self):
        aliases = {"x": "hp"}
        profile = SemanticProfile(semantic_key_aliases=aliases)
        aliases["x"] = "score"
        self.assertEqual(profile.semantic_key_aliases["x"], "hp")
        with self.assertRaises(TypeError):
            profile.semantic_key_aliases["x"] = "score"
        with self.assertRaises(FrozenInstanceError):
            profile.units_by_key = {}
        for bad in (
            dict(role_by_element={"a": "window"}),
            dict(goal_direction_by_key={"hp": "UP"}),
            dict(units_by_key={"hp": "x" * 257}),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                SemanticProfile(**bad)
        with self.assertRaises(ValueError):
            interpret(None, before=snap(), after=snap(after=True), profile=None)
        with self.assertRaises(ValueError):
            SemanticDelta(
                Category.UNKNOWN,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                (),
                0.0,
                0.0,
                ("a",) * 5,
                ValueJudgement.UNKNOWN,
                "r",
            )

    # {
    #   "責務": {"test_image_derived_position": "元画像から読んだ盤面の位置と得点を差分へ保つ"},
    #   "処理": ["#659の実画像2枚の記録から要素を作る。得点表示自体の位置は記録に無いため盤面の矩形を使う。2枚は別々の撮影を前後に見立てた組で、実際の操作の前後ではない"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_image_derived_position(self):
        records = [
            json.loads((IMAGES / f"{name}.json").read_text(encoding="utf-8"))
            for name in ("glow-256", "glow-256-seed480")
        ]
        before, after = (
            snap(
                el(
                    value=record["visible_score"],
                    key="score",
                    bbox=tuple(record["expected_board_bbox"]),
                ),
                after=index == 1,
                width=record["width"],
                height=record["height"],
            )
            for index, record in enumerate(records)
        )
        delta = self.only(run(before, after, SemanticProfile()))
        self.assertEqual(delta.before_bbox, (75, 274, 500, 500))
        self.assertEqual(delta.after_bbox, (75, 274, 500, 500))
        self.assertEqual(delta.delta, SCORE_GAIN)

    # {
    #   "責務": {"test_float_precision": "floatで区別できない表記を差0にしない"},
    #   "処理": ["長い小数と整数小数の混在を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_float_precision(self):
        cases = (
            (
                "0.1000000000000000055511151231257827",
                "0.1000000000000000055511151231257828",
                "numeric_unparsed",
            ),
            ("9007199254740993", "9007199254740992.0", "numeric_precision"),
        )
        for old, new, reason in cases:
            with self.subTest(reason=reason):
                delta = self.only(
                    pair(dict(text=old, key="score"), dict(text=new, key="score"))
                )
                self.assertEqual(delta.category, Category.UNKNOWN)
                self.assertEqual((delta.delta, delta.reason), (None, reason))
        ok = self.only(
            pair(dict(text="1.50", key="score"), dict(text="1.75", key="score"))
        )
        self.assertEqual(ok.delta, 0.25)

    # {
    #   "責務": {"test_long_observed_key": "長い観測キーは例外にせず未解決にする"},
    #   "処理": ["差分がある組と変化の無い組を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_long_observed_key(self):
        long_key = "x" * 257
        batch = pair(dict(text="60", key="hp"), dict(text="45", key=long_key))
        delta = self.only(batch)
        self.assertEqual(
            (delta.category, delta.semantic_key, delta.reason),
            (Category.UNKNOWN, None, "key_too_long"),
        )
        same = pair(dict(value=1, key=long_key), dict(value=1, key=long_key))
        self.assertEqual(same.observed_fields, ())
        self.assertEqual([r.reason for r in same.unresolved_requests], ["key_too_long"])

    # {
    #   "責務": {"test_alias_raw_unit_is_declared": "観測キーの単位登録も登録済みと扱う"},
    #   "処理": ["別名の観測キーだけに単位がある時を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_alias_raw_unit_is_declared(self):
        profile = SemanticProfile(
            semantic_key_aliases={"energy": "mana"}, units_by_key={"energy": "J"}
        )
        old = dict(text="100", key="energy")
        bad = self.only(pair(old, dict(text="1O", key="energy"), profile))
        self.assertEqual(bad.reason, "numeric_unparsed")
        good = pair(old, dict(text="110", key="energy"), profile)
        self.assertEqual(self.only(good).delta, 10)
        self.assertEqual(good.unresolved_requests, ())

    # {
    #   "責務": {"test_observed_number_condition": "キーもroleも無い文字は数値にしない"},
    #   "処理": ["番号の文字とnumericのroleを確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_observed_number_condition(self):
        for profile, expected in (
            (SemanticProfile(), None),
            (SemanticProfile(role_by_element={"a": "numeric"}), 7),
        ):
            with self.subTest(expected=expected):
                batch = pair(dict(text="007"), dict(text="007"), profile)
                self.assertEqual(batch.observed_fields[0].value, expected)

    # {
    #   "責務": {"test_unchanged_meaning_conflict": "値が無くても意味の食い違いを残す"},
    #   "処理": ["キー違いと単位違いと別名一致を確かめる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unchanged_meaning_conflict(self):
        profile = SemanticProfile(
            semantic_key_aliases={"life": "hp", "rate": "hp"},
            units_by_key={"rate": "percent"},
        )
        for key, reason in (("score", "key_conflict"), ("rate", "unit_conflict")):
            with self.subTest(key=key):
                batch = pair(
                    dict(text="100", key="hp"), dict(text="100", key=key), profile
                )
                self.assertEqual(batch.observed_fields, ())
                self.assertEqual(
                    [r.reason for r in batch.unresolved_requests], [reason]
                )
                self.assertEqual(batch.status, BatchStatus.PARTIAL)
        aliased = pair(
            dict(text="100", key="hp"), dict(text="100", key="life"), profile
        )
        self.assertEqual(aliased.status, BatchStatus.COMPLETE)
        self.assertEqual(aliased.observed_fields[0].semantic_key, "hp")

    # {
    #   "責務": {"test_golden": "英日ラベル、2配置、partialの合成fixtureと照合する"},
    #   "処理": ["分類、キー、差、判定、位置、観測フィールド、statusを比較する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_golden(self):
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        profile = SemanticProfile(**golden["profile"])
        for case in golden["cases"]:
            with self.subTest(case=case["name"]):
                sides = [
                    snap(
                        *(
                            el(ref, text, value, key, tuple(bbox))
                            for ref, bbox, text, value, key in case[side]
                        ),
                        after=side == "after",
                        covered=case["covered"],
                    )
                    for side in ("before", "after")
                ]
                batch = run(*sides, profile)
                self.assertEqual(batch.status.value, case["status"])
                self.assertEqual(
                    [
                        [
                            d.category.value,
                            d.semantic_key,
                            d.delta,
                            d.value_judgement.value,
                            list(d.before_bbox),
                            list(d.after_bbox),
                        ]
                        for d in batch.deltas
                    ],
                    case["deltas"],
                )
                self.assertEqual(
                    [
                        [f.semantic_key, f.value, list(f.bbox)]
                        for f in batch.observed_fields
                    ],
                    case["observed"],
                )


if __name__ == "__main__":
    unittest.main()
