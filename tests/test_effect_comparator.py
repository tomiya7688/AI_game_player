import unittest
from dataclasses import replace

from ai_game_player.change_snapshot import (
    ChangeSnapshot,
    CoverageRecord,
    CoverageStatus,
    ElementSnapshot,
    ObservationRef,
    SnapshotStatus,
    TimingStatus,
)
from ai_game_player.effect_comparator import EffectStatus, Truth, compare
from ai_game_player.execution_receipt import ExecutionReceipt
from ai_game_player.expected_effect import (
    ExpectedBranch,
    ExpectedOperation as Op,
    ExpectedPredicate,
    freeze_expected,
)
from ai_game_player.localized_change import compare as localize
from ai_game_player.semantic_change import SemanticProfile, interpret

# 要素ごとの固定位置
BOXES = {"x": 0, "y": 100, "timer": 200, "score": 300, "hp": 400, "msg": 500}
CREATED_NS = 150
DEADLINE_NS = 1000
NOW_NS = 300


# {
#   "責務": {"el": "名前ごとに固定位置の手書き要素を作る"},
#   "処理": ["名前をIDと意味キーにする"],
#   "引数": {"name": "要素名", "value": "数値", "text": "文字", "ref": "要素ID（省略時は名前）"},
#   "戻り値": {"ElementSnapshot": "要素"}
# }
def el(name, value=None, text=None, ref=None):
    return ElementSnapshot(
        ref or name,
        "click",
        "label",
        (BOXES[name], 0, 20, 20),
        text,
        value,
        name,
        0.9,
        "fixture",
        None,
    )


# {
#   "責務": {"snap": "操作前後の手書きSnapshotを作る"},
#   "処理": ["前後で時刻とframeを進め、coverageと全体の状態を揃える"],
#   "引数": {"elements": "要素の列", "after": "後の側ならTrue", "covered": "coverageの状態", "overrides": "観測参照の上書き"},
#   "戻り値": {"ChangeSnapshot": "観測"}
# }
def snap(elements, after=False, covered="COMPLETE", **overrides):
    values = dict(
        session_id="session",
        target_id="target",
        source_id="source",
        source_generation=0,
        action_generation=3,
        frame_id="f2" if after else "f1",
        frame_sequence=2 if after else 1,
        screen_id="screen",
        state_signature="sig2" if after else "sig1",
        captured_ns=200 if after else 100,
        clock_id="clock",
        timing_status=TimingStatus.VERIFIED,
        scene_id="scene",
        coordinate_space="screen",
        width=1000,
        height=1000,
    )
    values.update(overrides)
    complete = covered == "COMPLETE"
    record = CoverageRecord(
        (0, 0, 1000, 1000),
        CoverageStatus(covered),
        "cap" if complete else None,
        "ev" if complete else None,
        False if complete else None,
    )
    return ChangeSnapshot(
        ObservationRef(**values),
        tuple(elements),
        (),
        (record,),
        SnapshotStatus(covered),
        (),
    )


# {
#   "責務": {"pred": "意味キーを対象にした述語を作る"},
#   "処理": ["INCREASEとDECREASEの範囲は呼び出し側の指定を使う"],
#   "引数": {"pid": "述語ID", "key": "意味キー", "op": "操作", "extra": "追加の項目"},
#   "戻り値": {"ExpectedPredicate": "述語"}
# }
def pred(pid, key, op=Op.EQUALS, **extra):
    fields = dict(element_ref=None, semantic_key=key)
    fields.update(extra)
    return ExpectedPredicate(id=pid, operation=op, **fields)


# 相関した2分岐 A=(x2,y0)、B=(x0,y2)
CORRELATED = (
    [
        pred("ax", "x", value=2),
        pred("ay", "y", value=0),
        pred("bx", "x", value=0),
        pred("by", "y", value=2),
    ],
    {"A": ("ax", "ay"), "B": ("bx", "by")},
)


# {
#   "責務": {"run": "前後の要素から実経路で差分を作り、予測と比較する"},
#   "処理": ["localizeとinterpretで意味付き差分を作り、予測を固定して比較する"],
#   "引数": {"olds・news": "前後の要素", "predicates": "述語", "branches": "分岐IDから述語IDの組（Noneは全述語の1分岐）", "covered": "coverageの状態", "after_ref": "後の観測参照の上書き", "receipt": "受領記録の上書き", "now_ns": "現在時刻", "profile": "意味の登録内容"},
#   "戻り値": {"EffectComparisonBatch": "比較結果"}
# }
def run(
    olds,
    news,
    predicates,
    branches=None,
    covered="COMPLETE",
    after_ref=None,
    receipt=None,
    now_ns=NOW_NS,
    profile=None,
):
    before = snap(olds, covered=covered)
    after = snap(news, after=True, covered=covered, **(after_ref or {}))
    actual = interpret(
        localize(before, after),
        before=before,
        after=after,
        profile=profile or SemanticProfile(),
    )
    branches = branches or {"A": tuple(p.id for p in predicates)}
    expected = freeze_expected(
        before.ref,
        "decision",
        "act",
        predicates,
        [ExpectedBranch(name, ids) for name, ids in branches.items()],
        "predictor",
        "1",
        CREATED_NS,
        DEADLINE_NS,
    )
    values = dict(
        snapshot_id="decision",
        action_id="act",
        action_generation=3,
        screen_id="screen",
        state_signature="sig1",
        execution_status="executed",
        input_dispatch_started=True,
    )
    values.update(receipt or {})
    return compare(
        expected,
        actual,
        after=after,
        receipt=ExecutionReceipt(**values),
        now_ns=now_ns,
    )


# {
#   "責務": {"xy": "xとyを1から指定の値へ変える相関分岐の比較を実行する"},
#   "処理": ["Noneの値は後の観測で読めない要素にする"],
#   "引数": {"x": "後のx", "y": "後のy"},
#   "戻り値": {"EffectComparisonBatch": "比較結果"}
# }
def xy(x, y):
    return run([el("x", 1), el("y", 1)], [el("x", x), el("y", y)], *CORRELATED)


# {
#   "責務": {"truths": "述語IDごとの成否を引けるようにする"},
#   "処理": ["結果の述語を辞書にする"],
#   "引数": {"batch": "比較結果"},
#   "戻り値": {"dict": "述語IDから成否"}
# }
def truths(batch):
    return {item.id: item.truth for item in batch.items}


# {
#   "責務": {"BranchCorrelationTest": "分岐内ANDと分岐間ORの決定表を確かめる"},
#   "フィールド": {}
# }
class BranchCorrelationTest(unittest.TestCase):
    # {
    #   "責務": {"test_mixed_branches_are_contradicted": "別分岐の一致を寄せ集めないことを確かめる"},
    #   "処理": ["(2,2)を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mixed_branches_are_contradicted(self):
        result = xy(2, 2)
        self.assertIs(result.status, EffectStatus.CONTRADICTED)
        self.assertEqual([b.truth for b in result.branches], [Truth.FALSE] * 2)
        self.assertEqual(result.matched_branch_ids, ())

    # {
    #   "責務": {"test_partial_keeps_unknown": "未観測の条件をFALSEにせずPARTIALにすることを確かめる"},
    #   "処理": ["yを読めない値にして比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_partial_keeps_unknown(self):
        result = xy(2, None)
        self.assertIs(result.status, EffectStatus.PARTIAL)
        self.assertEqual(result.branches[0].unobserved_ids, ("ay",))
        self.assertIs(truths(result)["ay"], Truth.UNKNOWN)

    # {
    #   "責務": {"test_confusion_grid_has_no_false_match": "全組み合わせで偽のMATCHが無いことを確かめる"},
    #   "処理": ["x,yを0から2で総当たりし、手書きの正解と比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_confusion_grid_has_no_false_match(self):
        wanted = {(2, 0): ("A",), (0, 2): ("B",)}
        for x in range(3):
            for y in range(3):
                with self.subTest(x=x, y=y):
                    result = xy(x, y)
                    self.assertEqual(result.matched_branch_ids, wanted.get((x, y), ()))
                    status = (
                        EffectStatus.MATCH
                        if (x, y) in wanted
                        else EffectStatus.CONTRADICTED
                    )
                    self.assertIs(result.status, status)

    # {
    #   "責務": {"test_order_does_not_change_result": "述語・分岐・要素の順序で結果が変わらないことを確かめる"},
    #   "処理": ["全て逆順にして比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_order_does_not_change_result(self):
        predicates, branches = CORRELATED
        olds, news = [el("x", 1), el("y", 1)], [el("x", 2), el("y", 0)]
        first = run(olds, news, predicates, branches)
        second = run(
            olds[::-1],
            news[::-1],
            predicates[::-1],
            dict(reversed(list(branches.items()))),
        )
        self.assertIs(second.status, first.status)
        self.assertEqual(second.matched_branch_ids, first.matched_branch_ids)
        self.assertEqual(truths(second), truths(first))

    # {
    #   "責務": {"test_unrelated_change": "対象が見えず別の変化だけがある場合を確かめる"},
    #   "処理": ["timerだけを変える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unrelated_change(self):
        result = run([el("timer", 9)], [el("timer", 8)], *CORRELATED)
        self.assertIs(result.status, EffectStatus.UNRELATED_CHANGE)
        self.assertEqual(
            {item.status for item in result.items}, {EffectStatus.UNOBSERVABLE}
        )
        self.assertEqual(len(result.unexpected_changes), 1)

    # {
    #   "責務": {"test_unreadable_targets_are_not_observed": "値が読めない対象とtimerの変化だけの場合を確かめる"},
    #   "処理": ["前後ともx,yの値を読めなくしてtimerを変える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unreadable_targets_are_not_observed(self):
        hidden = [el("x"), el("y")]
        result = run(hidden + [el("timer", 9)], hidden + [el("timer", 8)], *CORRELATED)
        self.assertIs(result.status, EffectStatus.UNRELATED_CHANGE)
        self.assertEqual(
            {item.status for item in result.items}, {EffectStatus.UNOBSERVABLE}
        )


# {
#   "責務": {"OperationTest": "操作ごとの述語の判定を確かめる"},
#   "フィールド": {}
# }
class OperationTest(unittest.TestCase):
    # {
    #   "責務": {"check": "1要素の前後と述語1件の状態を確かめる"},
    #   "処理": ["実経路で比較して全体の状態を比べる"],
    #   "引数": {"olds・news": "前後の要素", "predicate": "述語", "status": "期待する状態"},
    #   "戻り値": []
    # }
    def check(self, olds, news, predicate, status):
        with self.subTest(predicate=predicate, news=news):
            self.assertIs(run(olds, news, [predicate]).status, status)

    # {
    #   "責務": {"test_numeric_ranges": "増減の符号と閉区間と許容差を確かめる"},
    #   "処理": ["score増加、HP減少、差0、区間外、境界を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_numeric_ranges(self):
        match, no = EffectStatus.MATCH, EffectStatus.CONTRADICTED
        score = ([el("score", 100)], [el("score", 110)])
        hp = ([el("hp", 60)], [el("hp", 45)])
        same = ([el("score", 100)], [el("score", 100)])
        cases = (
            (score, pred("p", "score", Op.INCREASE, low=10, high=10), match),
            (score, pred("p", "score", Op.INCREASE, low=11, high=20), no),
            (score, pred("p", "score", Op.DECREASE, low=10, high=10), no),
            (hp, pred("p", "hp", Op.INCREASE, low=0, high=100), no),
            (hp, pred("p", "hp", Op.DECREASE, low=15, high=15), match),
            (same, pred("p", "score", Op.INCREASE, low=0, high=5), no),
            (same, pred("p", "score", Op.DECREASE, low=0, high=5), no),
            (score, pred("p", "score", value=109, abs_tolerance=1), match),
            (score, pred("p", "score", value=108, abs_tolerance=1), no),
            (score, pred("p", "score", Op.UNCHANGED, abs_tolerance=10), match),
            (score, pred("p", "score", Op.UNCHANGED), no),
            (same, pred("p", "score", Op.UNCHANGED), match),
        )
        for (olds, news), predicate, status in cases:
            self.check(olds, news, predicate, status)

    # {
    #   "責務": {"test_text_presence_and_scene": "文字・出現と消失・場面の判定を確かめる"},
    #   "処理": ["文字の完全一致、出現と消失、場面IDの変化と不明を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_text_presence_and_scene(self):
        match, no = EffectStatus.MATCH, EffectStatus.CONTRADICTED
        unseen = EffectStatus.UNOBSERVABLE
        old, new = [el("msg", text="ready")], [el("msg", text="Go")]
        self.check(old, new, pred("p", "msg", value="Go"), match)
        self.check(old, new, pred("p", "msg", value="go"), no)
        self.check(old, new, pred("p", "msg", value=1), unseen)
        self.check(old, new, pred("p", "msg", Op.UNCHANGED), no)
        self.check([], new, pred("p", "msg", Op.APPEAR), match)
        self.check([], new, pred("p", "msg", Op.DISAPPEAR), no)
        self.check(old, [], pred("p", "msg", Op.DISAPPEAR), match)
        self.check(old, old, pred("p", "msg", Op.APPEAR), no)
        self.check(old, [], pred("p", "msg", Op.UNCHANGED), unseen)
        upper = [el("msg", text="READY")]
        self.check(old, upper, pred("p", "msg", Op.UNCHANGED), unseen)
        kept = run(old, upper, [pred("p", "msg", value="READY")])
        self.assertEqual(kept.items[0].actual, (None, "READY"))
        scene = pred("p", "scene", Op.TRANSITION)
        for scene_id, status in (("boss", match), ("scene", no), (None, unseen)):
            result = run([], [], [scene], after_ref={"scene_id": scene_id})
            self.assertIs(result.status, status, scene_id)

    # {
    #   "責務": {"test_unchanged_needs_coverage": "差分もcoverageも無ければ不変と言わないことを確かめる"},
    #   "処理": ["coverageをUNKNOWNにして比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unchanged_needs_coverage(self):
        items = [el("score", 100)]
        result = run(
            items, items, [pred("p", "score", Op.UNCHANGED)], covered="UNKNOWN"
        )
        self.assertIs(result.status, EffectStatus.UNOBSERVABLE)

    # {
    #   "責務": {"test_unexpected_change_is_kept_on_match": "一致しても想定外の低下を残すことを確かめる"},
    #   "処理": ["score一致とHP低下を同時に比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unexpected_change_is_kept_on_match(self):
        result = run(
            [el("score", 100), el("hp", 60)],
            [el("score", 110), el("hp", 45)],
            [pred("p", "score", Op.INCREASE, low=10, high=10)],
        )
        self.assertIs(result.status, EffectStatus.MATCH)
        self.assertEqual([d.semantic_key for d in result.unexpected_changes], ["hp"])
        self.assertEqual(result.items[0].actual, (100, 110))


# {
#   "責務": {"TargetTest": "対象の選び方が曖昧な時に確定しないことを確かめる"},
#   "フィールド": {}
# }
class TargetTest(unittest.TestCase):
    # {
    #   "責務": {"test_element_ref_binding": "要素IDの対応と意味キーのANDを確かめる"},
    #   "処理": ["後の位置から対応し、キー違いと消失は確定しない"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_element_ref_binding(self):
        olds, news = [el("score", 100)], [el("score", 110)]
        unseen = EffectStatus.UNOBSERVABLE
        cases = (
            (news, "score", None, EffectStatus.MATCH),
            (news, "other", None, EffectStatus.UNRELATED_CHANGE),
            (news, "score", "hp", EffectStatus.UNKNOWN),
            ([], "score", None, unseen),
        )
        for after, ref, key, status in cases:
            predicate = pred("p", key, value=110, element_ref=ref)
            result = run(olds, after, [predicate])
            self.assertIs(result.status, status, (after, ref, key))

    # {
    #   "責務": {"test_duplicate_key_is_ambiguous": "同じ意味キーが2件なら選ばないことを確かめる"},
    #   "処理": ["位置の違うscoreを2件にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_duplicate_key_is_ambiguous(self):
        second = replace(el("score", 100, ref="other"), bbox=(600, 0, 20, 20))
        result = run(
            [el("score", 100), second],
            [el("score", 110), second],
            [pred("p", "score", value=110)],
        )
        self.assertIs(result.status, EffectStatus.UNKNOWN)
        self.assertEqual(result.items[0].reason, "ambiguous")


# {
#   "責務": {"GateTest": "照合の不成立とhost入力の不正を確かめる"},
#   "フィールド": {}
# }
class GateTest(unittest.TestCase):
    # {
    #   "責務": {"test_blocked_inputs_are_unknown": "期限・世代・未送信・古い画面をUNKNOWNにすることを確かめる"},
    #   "処理": ["1項目ずつ崩して、値を比べないことを見る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_blocked_inputs_are_unknown(self):
        dry = {"execution_status": "dry_run", "input_dispatch_started": False}
        unsure = {
            "execution_status": "dispatch_unknown",
            "input_dispatch_started": None,
        }
        cases = (
            ({"now_ns": DEADLINE_NS}, "deadline_passed"),
            (
                {"receipt": {"action_generation": 2}},
                "receipt_mismatch:action_generation",
            ),
            ({"receipt": {"action_id": "other"}}, "receipt_mismatch:action_id"),
            ({"receipt": dry}, "receipt_not_executed"),
            ({"receipt": unsure}, "receipt_not_executed"),
            ({"after_ref": {"source_generation": 1}}, "ref_mismatch:source_generation"),
            ({"after_ref": {"clock_id": "other"}}, "ref_mismatch:clock_id"),
            ({"after_ref": {"captured_ns": 120}}, "after_captured_before_freeze"),
            ({"after_ref": {"frame_sequence": 1}}, "frame_order_invalid"),
        )
        for options, reason in cases:
            with self.subTest(reason=reason):
                result = run(
                    [el("score", 100)],
                    [el("score", 110)],
                    [pred("p", "score", value=110)],
                    **options,
                )
                self.assertIs(result.status, EffectStatus.UNKNOWN)
                self.assertIn(reason, result.reasons)
                self.assertIs(result.items[0].truth, Truth.UNKNOWN)
                self.assertIsNone(result.items[0].actual)

    # {
    #   "責務": {"test_invalid_host_values_raise": "型の不正とNaNを拒否することを確かめる"},
    #   "処理": ["現在時刻の型と差分のNaNを崩す"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_host_values_raise(self):
        before = snap([el("score", 100)])
        after = snap([el("score", 110)], after=True)
        actual = interpret(
            localize(before, after),
            before=before,
            after=after,
            profile=SemanticProfile(),
        )
        expected = freeze_expected(
            before.ref, "d", "a", [], [], "s", "1", CREATED_NS, DEADLINE_NS
        )
        receipt = ExecutionReceipt("d", "a", 3, "screen", "sig1", "executed", True)
        bad = replace(
            actual, deltas=(replace(actual.deltas[0], after_value=float("nan")),)
        )
        for batch, now_ns in ((bad, NOW_NS), (actual, True), (None, NOW_NS)):
            with self.assertRaises(ValueError):
                compare(expected, batch, after=after, receipt=receipt, now_ns=now_ns)
        result = compare(expected, actual, after=after, receipt=receipt, now_ns=NOW_NS)
        self.assertIs(result.status, EffectStatus.UNKNOWN)
        self.assertEqual(result.reasons, ("expected_unknown",))

    # {
    #   "責務": {"test_capacity_boundary": "差分の候補128件と129件の境界を確かめる"},
    #   "処理": ["実経路の差分を複製して件数を作る"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_capacity_boundary(self):
        before = snap([el("score", 100)])
        after = snap([el("score", 110)], after=True)
        actual = interpret(
            localize(before, after),
            before=before,
            after=after,
            profile=SemanticProfile(),
        )
        predicate = pred("p", "score", value=110)
        expected = freeze_expected(
            before.ref,
            "d",
            "a",
            [predicate],
            [ExpectedBranch("A", ("p",))],
            "s",
            "1",
            CREATED_NS,
            DEADLINE_NS,
        )
        receipt = ExecutionReceipt("d", "a", 3, "screen", "sig1", "executed", True)
        other = replace(actual.deltas[0], semantic_key="other")
        for total, status in (
            (128, EffectStatus.MATCH),
            (129, EffectStatus.UNOBSERVABLE),
        ):
            batch = replace(actual, deltas=actual.deltas + (other,) * (total - 1))
            result = compare(
                expected, batch, after=after, receipt=receipt, now_ns=NOW_NS
            )
            self.assertIs(result.status, status, total)
            self.assertEqual("capacity" in result.reasons, total == 129)
        with self.assertRaises(ValueError):
            compare(
                expected,
                replace(actual, status="UNKNOWN"),
                after=after,
                receipt=receipt,
                now_ns=NOW_NS,
            )

    # {
    #   "責務": {"test_truncated_or_dropped_observation_is_held": "打ち切りや欠落がある観測でMATCHしないことを確かめる"},
    #   "処理": ["前後の観測へ理由を付けて比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_truncated_or_dropped_observation_is_held(self):
        for side, reason in (
            ("before", "capacity"),
            ("after", "capacity"),
            ("after", "element_invalid"),
        ):
            snaps = [snap([el("score", 100)]), snap([el("score", 110)], after=True)]
            index = side == "after"
            snaps[index] = replace(
                snaps[index], status=SnapshotStatus.PARTIAL, reasons=(reason,)
            )
            before, after = snaps
            actual = interpret(
                localize(before, after),
                before=before,
                after=after,
                profile=SemanticProfile(),
            )
            expected = freeze_expected(
                before.ref,
                "d",
                "a",
                [pred("p", "score", value=110)],
                [ExpectedBranch("A", ("p",))],
                "s",
                "1",
                CREATED_NS,
                DEADLINE_NS,
            )
            receipt = ExecutionReceipt("d", "a", 3, "screen", "sig1", "executed", True)
            result = compare(
                expected, actual, after=after, receipt=receipt, now_ns=NOW_NS
            )
            with self.subTest(side=side, reason=reason):
                self.assertIs(result.status, EffectStatus.UNOBSERVABLE)

    # {
    #   "責務": {"test_unlisted_conflict_blocks_match_and_unrelated": "一覧に無い矛盾した組がある時に確定しないことを確かめる"},
    #   "処理": ["単位が矛盾する変化の無い組を作り、timerの変化と別のscore要素で比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unlisted_conflict_blocks_match_and_unrelated(self):
        profile = SemanticProfile(
            semantic_key_aliases={"rate": "hp"}, units_by_key={"rate": "percent"}
        )
        hidden = el("hp", text="100")
        renamed = replace(hidden, semantic_key="rate")
        other = replace(el("hp", 50, ref="other"), bbox=(700, 0, 20, 20))
        for extra, status in (
            ([], EffectStatus.UNOBSERVABLE),
            ([other], EffectStatus.UNKNOWN),
        ):
            result = run(
                [hidden, el("timer", 9)] + extra,
                [renamed, el("timer", 8)] + extra,
                [pred("p", "hp", value=50)],
                profile=profile,
            )
            with self.subTest(extra=len(extra)):
                self.assertIn("unit_conflict", result.reasons)
                self.assertIs(result.status, status)

    # {
    #   "責務": {"test_mixed_numbers_and_text_in_numeric_slots": "大きな整数を丸めず、数値欄の文字を拒否することを確かめる"},
    #   "処理": ["2の53乗付近の値と、差分の数値欄の文字を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mixed_numbers_and_text_in_numeric_slots(self):
        big = 2**53
        for olds, news in (
            ([el("score", float(big))], [el("score", float(big))]),
            ([el("score", 0)], [el("score", float(big))]),
        ):
            result = run(olds, news, [pred("p", "score", value=big + 1)])
            self.assertIs(result.status, EffectStatus.CONTRADICTED)
        before = snap([el("score", 100)])
        after = snap([el("score", 110)], after=True)
        actual = interpret(
            localize(before, after),
            before=before,
            after=after,
            profile=SemanticProfile(),
        )
        expected = freeze_expected(
            before.ref, "d", "a", [], [], "s", "1", CREATED_NS, DEADLINE_NS
        )
        receipt = ExecutionReceipt("d", "a", 3, "screen", "sig1", "executed", True)
        bad = replace(actual, deltas=(replace(actual.deltas[0], delta="10"),))
        with self.assertRaises(ValueError):
            compare(expected, bad, after=after, receipt=receipt, now_ns=NOW_NS)


if __name__ == "__main__":
    unittest.main()
