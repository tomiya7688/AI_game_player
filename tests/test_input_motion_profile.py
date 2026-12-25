import math
import unittest

from ai_game_player.input_motion_profile import (
    Easing,
    InputMotionProfile,
    MouseMotionProfile,
    PathStyle,
    StepKind,
    effective_target_width,
    expand_action,
    fitts_index_of_difficulty,
    load_input_motion_profile,
    mouse_travel_seconds,
    mouse_travel_timing,
    run_input_plan,
)
from ai_game_player.key_timing import KeyTimingProfile
from ai_game_player.models import ActionCandidate

KNOWN = frozenset({"RIGHT", "LEFT", "F4", "ESCAPE"})
HOLD_TTL = 1.0


# {
#   "責務": ["FakeScheduler: 実時間を使わず、sleepで進む時計と停止要求を再現する"],
#   "フィールド": ["current: 現在の秒, stop_at: この秒以上で停止要求を返す（Noneなら停止しない）, sleeps: sleepに渡された秒の記録"]
# }
class FakeScheduler:
    def __init__(self, stop_at: float | None = None) -> None:
        self.current = 0.0
        self.stop_at = stop_at
        self.sleeps: list[float] = []

    # {
    #   "責務": ["now: 現在の秒を返す"],
    #   "処理": ["現在値をそのまま返す"],
    #   "引数": [],
    #   "戻り値": ["float: 現在の秒"]
    # }
    def now(self) -> float:
        return self.current

    # {
    #   "責務": ["sleep: 実時間を使わず、現在の秒だけを進める"],
    #   "処理": ["秒を記録し、現在値に加える"],
    #   "引数": ["seconds: 進める秒"],
    #   "戻り値": []
    # }
    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.current += seconds

    # {
    #   "責務": ["should_stop: 設定した秒に達したら停止要求を返す"],
    #   "処理": ["stop_at が無ければ False、あれば現在の秒と比べる"],
    #   "引数": [],
    #   "戻り値": ["bool: 停止要求があればTrue"]
    # }
    def should_stop(self) -> bool:
        return self.stop_at is not None and self.current >= self.stop_at


# {
#   "責務": ["_click: 試験用のクリック（click・double_click）のActionを作る"],
#   "処理": ["ActionCandidateを座標つきで作る"],
#   "引数": ["x: x座標, y: y座標, kind: click または double_click"],
#   "戻り値": ["ActionCandidate: 作ったAction"]
# }
def _click(x: int, y: int, kind: str = "click") -> ActionCandidate:
    return ActionCandidate(action_id="a1", kind=kind, label="go", x=x, y=y)


# {
#   "責務": ["_key: 試験用のキー操作（key）のActionを作る"],
#   "処理": ["ActionCandidateをlabelと明示のholdつきで作る"],
#   "引数": ["label: キーのlabel, hold: 明示の押下時間（秒、省略可）"],
#   "戻り値": ["ActionCandidate: 作ったAction"]
# }
def _key(label: str, hold: float | None = None) -> ActionCandidate:
    return ActionCandidate(action_id="k1", kind="key", label=label, hold_seconds=hold)


# {
#   "責務": ["InputMotionProfileTest: Profileの既定値・検査・辞書読込・移動時間を試験する"],
#   "フィールド": ["なし（unittest.TestCaseの試験メソッドだけを持つ）"]
# }
class InputMotionProfileTest(unittest.TestCase):
    # {
    #   "責務": ["既定のProfileが検査を通り、版が1であることを確かめる"],
    #   "処理": ["既定値で構築し、版と上限の関係を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_default_profile_is_valid_and_versioned(self) -> None:
        profile = InputMotionProfile()
        self.assertEqual(profile.version, 1)
        self.assertLessEqual(
            profile.keyboard.max_action_seconds, profile.max_action_seconds
        )

    # {
    #   "責務": ["範囲外・型違い・矛盾する設定を拒否することを確かめる"],
    #   "処理": ["不正な値を1つずつ与え、ValueErrorになることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_profiles_are_rejected(self) -> None:
        cases = {
            "speed zero": lambda: MouseMotionProfile(speed_px_per_s=0.0),
            "speed bool": lambda: MouseMotionProfile(speed_px_per_s=True),  # type: ignore[arg-type]
            "speed nan": lambda: MouseMotionProfile(speed_px_per_s=math.nan),
            "easing as string": lambda: MouseMotionProfile(easing="linear"),  # type: ignore[arg-type]
            "path as string": lambda: MouseMotionProfile(path_style="meander"),  # type: ignore[arg-type]
            "min above max": lambda: MouseMotionProfile(
                min_travel_seconds=0.5, max_travel_seconds=0.2
            ),
            "direct with lateral": lambda: MouseMotionProfile(
                path_style=PathStyle.DIRECT, lateral_deviation_px=8.0
            ),
            "cadence zero": lambda: MouseMotionProfile(update_cadence_seconds=0.0),
            "click down too long": lambda: MouseMotionProfile(click_down_seconds=3.0),
            "version two": lambda: InputMotionProfile(version=2),
            "version bool": lambda: InputMotionProfile(version=True),  # type: ignore[arg-type]
            "keyboard above common": lambda: InputMotionProfile(
                max_action_seconds=0.5,
                keyboard=KeyTimingProfile(max_action_seconds=1.5),
            ),
            "mouse total above common": lambda: InputMotionProfile(
                max_action_seconds=1.0,
                keyboard=KeyTimingProfile(max_action_seconds=0.5),
                mouse=MouseMotionProfile(
                    max_travel_seconds=1.0, click_down_seconds=0.05
                ),
            ),
            "common above limit": lambda: InputMotionProfile(max_action_seconds=9.0),
        }
        for name, build in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                build()

    # {
    #   "責務": ["辞書からの読込が版と既知の項目だけを受理することを確かめる"],
    #   "処理": ["正しい辞書は読め、未知の項目・不正な列挙・版違いは拒否されることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_load_accepts_known_keys_and_rejects_others(self) -> None:
        profile = load_input_motion_profile(
            {
                "version": 1,
                "mouse": {
                    "easing": "ease_out",
                    "path_style": "direct",
                    "lateral_deviation_px": 0,
                },
                "keyboard": {"tap_seconds": 0.08},
            }
        )
        self.assertIs(profile.mouse.easing, Easing.EASE_OUT)
        self.assertIs(profile.mouse.path_style, PathStyle.DIRECT)
        self.assertEqual(profile.keyboard.tap_seconds, 0.08)
        bad = [
            {"unknown": 1},
            {"version": 2},
            {"mouse": {"easing": "bounce"}},
            {"mouse": {"speed": 10}},
            {"keyboard": {"hold": 0.1}},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(ValueError):
                load_input_motion_profile(data)

    # {
    #   "責務": ["移動時間が距離と速さから決まり、最短と最長に収まることを確かめる"],
    #   "処理": ["距離0、中間の距離、最短未満、最長超えの4つを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mouse_travel_seconds_follows_distance_and_is_clamped(self) -> None:
        mouse = MouseMotionProfile(
            speed_px_per_s=600.0, min_travel_seconds=0.1, max_travel_seconds=1.0
        )
        self.assertEqual(mouse_travel_seconds(0.0, mouse), 0.0)
        self.assertAlmostEqual(mouse_travel_seconds(120.0, mouse), 0.2)
        self.assertEqual(mouse_travel_seconds(6.0, mouse), 0.1)
        self.assertEqual(mouse_travel_seconds(5000.0, mouse), 1.0)
        with self.assertRaises(ValueError):
            mouse_travel_seconds(-1.0, mouse)


# {
#   "責務": ["ExpandActionTest: クリック・キーの時間列への展開を試験する"],
#   "フィールド": ["なし（unittest.TestCaseの試験メソッドだけを持つ）"]
# }
class ExpandActionTest(unittest.TestCase):
    # {
    #   "責務": ["クリックが移動・押下・保持・離すの順で、正しい時刻に展開されることを確かめる"],
    #   "処理": ["原点から(60,0)へのクリックを展開し、段階の種類と開始時刻と総時間を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_click_expands_to_move_press_hold_release(self) -> None:
        profile = InputMotionProfile()
        plan = expand_action(
            _click(60, 0), (0, 0), profile, hold_ttl_seconds=HOLD_TTL, known_keys=KNOWN
        )
        kinds = [step.kind for step in plan.steps]
        self.assertEqual(
            kinds,
            [
                StepKind.MOVE_CURSOR,
                StepKind.MOUSE_DOWN,
                StepKind.HOLD,
                StepKind.MOUSE_UP,
            ],
        )
        move = plan.steps[0]
        self.assertAlmostEqual(move.duration_seconds, 0.1)
        self.assertEqual(move.to_xy, (60, 0))
        self.assertIs(move.easing, profile.mouse.easing)
        self.assertAlmostEqual(plan.steps[1].start_seconds, 0.1)
        self.assertAlmostEqual(
            plan.steps[3].start_seconds, 0.1 + profile.mouse.click_down_seconds
        )
        self.assertAlmostEqual(
            plan.total_seconds, 0.1 + profile.mouse.click_down_seconds
        )

    # {
    #   "責務": ["移動距離が0なら移動を入れず、二重クリックは間隔つきで2回押すことを確かめる"],
    #   "処理": ["出発点と目標を同じにしたdouble_clickを展開し、移動が無く、WAITが1つ入ることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_double_click_without_travel(self) -> None:
        profile = InputMotionProfile()
        plan = expand_action(
            _click(5, 5, "double_click"),
            (5, 5),
            profile,
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        kinds = [step.kind for step in plan.steps]
        self.assertNotIn(StepKind.MOVE_CURSOR, kinds)
        self.assertEqual(kinds.count(StepKind.MOUSE_DOWN), 2)
        self.assertEqual(kinds.count(StepKind.WAIT), 1)

    # {
    #   "責務": ["クリックの拒否条件（座標なし・台帳期限以上の押下）を確かめる"],
    #   "処理": ["x無しのclickと、押下時間が台帳期限に達する設定を拒否されることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_click_rejections(self) -> None:
        profile = InputMotionProfile()
        no_xy = ActionCandidate(action_id="a", kind="click", label="x")
        with self.assertRaises(ValueError):
            expand_action(
                no_xy, (0, 0), profile, hold_ttl_seconds=HOLD_TTL, known_keys=KNOWN
            )
        with self.assertRaises(ValueError):
            expand_action(
                _click(1, 1),
                (0, 0),
                profile,
                hold_ttl_seconds=profile.mouse.click_down_seconds,
                known_keys=KNOWN,
            )

    # {
    #   "責務": ["未対応の種類は拒否し、対応する種類だけ展開されることを確かめる"],
    #   "処理": ["waitの種類を与えてValueErrorになることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unsupported_kind_is_rejected(self) -> None:
        wait = ActionCandidate(
            action_id="w", kind="wait", label="wait", hold_seconds=1.0
        )
        with self.assertRaises(ValueError):
            expand_action(
                wait,
                (0, 0),
                InputMotionProfile(),
                hold_ttl_seconds=HOLD_TTL,
                known_keys=KNOWN,
            )

    # {
    #   "責務": ["キーの単打が押下・保持・離すの順になることを確かめる"],
    #   "処理": ["holdを指定しないRIGHTは既定のtap時間になり、明示のholdは同じ式で使われることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_key_tap_and_explicit_hold(self) -> None:
        profile = InputMotionProfile()
        tap = expand_action(
            _key("RIGHT"), (0, 0), profile, hold_ttl_seconds=HOLD_TTL, known_keys=KNOWN
        )
        self.assertEqual(
            [s.kind for s in tap.steps],
            [StepKind.KEY_DOWN, StepKind.HOLD, StepKind.KEY_UP],
        )
        self.assertAlmostEqual(tap.total_seconds, profile.keyboard.tap_seconds)
        held = expand_action(
            _key("RIGHT", 0.3),
            (0, 0),
            profile,
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        self.assertAlmostEqual(held.total_seconds, 0.3)

    # {
    #   "責務": ["修飾キー付きが押す順・離す逆順になることを確かめる"],
    #   "処理": ["CTRL+Sを展開し、CTRLの押下、Sの押下と離す、CTRLの離すの順を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_chord_orders_modifiers_down_then_up_reversed(self) -> None:
        plan = expand_action(
            _key("CTRL+S"),
            (0, 0),
            InputMotionProfile(),
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        sequence = [(s.kind, s.key) for s in plan.steps]
        self.assertEqual(
            sequence,
            [
                (StepKind.KEY_DOWN, "CTRL"),
                (StepKind.KEY_DOWN, "s"),
                (StepKind.HOLD, "s"),
                (StepKind.KEY_UP, "s"),
                (StepKind.KEY_UP, "CTRL"),
            ],
        )

    # {
    #   "責務": ["打鍵の繰り返しが、押下・保持・離すの後に間隔を挟み、総時間が計算式と一致することを確かめる"],
    #   "処理": ["RIGHTを2回打鍵し、総時間が 押下×2 + 間隔 と一致することを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_repeat_inserts_interval_between_presses(self) -> None:
        profile = InputMotionProfile()
        plan = expand_action(
            _key("RIGHT"),
            (0, 0),
            profile,
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
            repeat_count=2,
        )
        expected = (
            2 * profile.keyboard.tap_seconds + profile.keyboard.repeat_interval_seconds
        )
        self.assertAlmostEqual(plan.total_seconds, expected)
        self.assertEqual(sum(1 for s in plan.steps if s.kind is StepKind.HOLD), 2)

    # {
    #   "責務": ["禁止の組合せ・未定義のキー・上限超過を拒否することを確かめる"],
    #   "処理": ["ALT+F4、未定義のキー、上限を超える打鍵回数を与えてValueErrorになることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_key_rejections(self) -> None:
        profile = InputMotionProfile()
        for label, count in (("ALT+F4", 1), ("FOO", 1), ("RIGHT", 500)):
            with self.subTest(label=label, count=count), self.assertRaises(ValueError):
                expand_action(
                    _key(label),
                    (0, 0),
                    profile,
                    hold_ttl_seconds=HOLD_TTL,
                    known_keys=KNOWN,
                    repeat_count=count,
                )


# {
#   "責務": ["RunInputPlanTest: 計画の実行（停止・例外・時刻）を試験する"],
#   "フィールド": ["なし（unittest.TestCaseの試験メソッドだけを持つ）"]
# }
class RunInputPlanTest(unittest.TestCase):
    # {
    #   "責務": ["計画が開始時刻どおりに、停止なしで全段階を渡すことを確かめる"],
    #   "処理": ["クリックを展開して実行し、渡された種類と時刻が計画と一致し、完了がTrueになることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_completed_plan_emits_every_step_on_time(self) -> None:
        plan = expand_action(
            _click(60, 0),
            (0, 0),
            InputMotionProfile(),
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        scheduler = FakeScheduler()
        emitted: list[tuple[StepKind, float]] = []
        completed = run_input_plan(
            plan, scheduler, lambda step: emitted.append((step.kind, scheduler.now()))
        )
        self.assertTrue(completed)
        self.assertEqual([k for k, _ in emitted], [s.kind for s in plan.steps])
        for (_, at), step in zip(emitted, plan.steps):
            self.assertAlmostEqual(at, step.start_seconds)
        self.assertTrue(all(seconds <= 0.02 + 1e-9 for seconds in scheduler.sleeps))

    # {
    #   "責務": ["停止要求で途中で止まったとき、押したままの入力を離してから戻ることを確かめる"],
    #   "処理": ["0.12秒で停止させ、MOUSE_DOWNの後にMOUSE_UPが補われ、結果がFalseになることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stop_releases_held_input(self) -> None:
        plan = expand_action(
            _click(60, 0),
            (0, 0),
            InputMotionProfile(),
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        emitted: list[StepKind] = []
        completed = run_input_plan(
            plan, FakeScheduler(stop_at=0.12), lambda step: emitted.append(step.kind)
        )
        self.assertFalse(completed)
        # 0.1秒で押し、0.12秒の時点でHOLDまでは渡り、MOUSE_UPは停止後に補われる
        self.assertEqual(
            emitted,
            [
                StepKind.MOVE_CURSOR,
                StepKind.MOUSE_DOWN,
                StepKind.HOLD,
                StepKind.MOUSE_UP,
            ],
        )

    # {
    #   "責務": ["emitが例外を投げた時も、押したままの入力を離してから例外を返すことを確かめる"],
    #   "処理": ["MOUSE_DOWNで例外を出し、直後にMOUSE_UPが出ることと例外が伝わることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_emit_error_releases_then_propagates(self) -> None:
        plan = expand_action(
            _click(60, 0),
            (0, 0),
            InputMotionProfile(),
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        emitted: list[StepKind] = []

        def emit(step) -> None:  # type: ignore[no-untyped-def]
            emitted.append(step.kind)
            if step.kind is StepKind.MOUSE_DOWN:
                raise RuntimeError("send failed")

        with self.assertRaises(RuntimeError):
            run_input_plan(plan, FakeScheduler(), emit)
        self.assertEqual(emitted[-1], StepKind.MOUSE_UP)

    # {
    #   "責務": ["修飾キー付きの停止時に、押した逆順で離すことを確かめる"],
    #   "処理": ["CTRL+Sの途中（Sを押した後）で停止し、Sの離す、CTRLの離すの順に戻ることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_chord_stop_releases_in_reverse(self) -> None:
        plan = expand_action(
            _key("CTRL+S", 0.5),
            (0, 0),
            InputMotionProfile(),
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        emitted: list[tuple[StepKind, str | None]] = []
        completed = run_input_plan(
            plan,
            FakeScheduler(stop_at=0.2),
            lambda step: emitted.append((step.kind, step.key)),
        )
        self.assertFalse(completed)
        self.assertEqual(
            emitted[-2:], [(StepKind.KEY_UP, "s"), (StepKind.KEY_UP, "CTRL")]
        )


# {
#   "責務": ["_fitts_profile: Fitts則を有効にしたマウス設定を作る（係数は試験ごとに変えられる）"],
#   "処理": ["既定の速さ・上下限のまま、fitts_enabledを真にし、係数を指定どおりに設定する"],
#   "引数": ["a: 切片（秒）, b: 傾き（秒/ビット）"],
#   "戻り値": ["InputMotionProfile: Fitts則を有効にした設定"]
# }
def _fitts_profile(a: float = 0.1, b: float = 0.15) -> InputMotionProfile:
    return InputMotionProfile(
        mouse=MouseMotionProfile(
            fitts_enabled=True, fitts_a_seconds=a, fitts_b_seconds_per_bit=b
        )
    )


# {
#   "責務": ["FittsTimingTest: Fitts則による移動時間と有効幅の計算を試験する"],
#   "フィールド": ["なし（unittest.TestCaseの試験メソッドだけを持つ）"]
# }
class FittsTimingTest(unittest.TestCase):
    # {
    #   "責務": ["有効幅が移動方向の軸に沿って求まることを確かめる"],
    #   "処理": ["60x20の矩形の中心を、横・縦・斜めへ移動した時の有効幅を比べる。目標が矩形の外、方向が零、矩形なしは不明になることも比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_effective_width_follows_movement_axis(self) -> None:
        bbox = (270, -10, 60, 20)
        self.assertAlmostEqual(effective_target_width(bbox, (300, 0), (1, 0)), 60.0)
        self.assertAlmostEqual(effective_target_width(bbox, (300, 0), (0, 1)), 20.0)
        self.assertAlmostEqual(
            effective_target_width(bbox, (300, 0), (1, 1)), 20 * math.sqrt(2)
        )
        self.assertIsNone(effective_target_width(bbox, (500, 0), (1, 0)))
        self.assertIsNone(effective_target_width(bbox, (300, 0), (0, 0)))
        self.assertIsNone(effective_target_width(None, (300, 0), (1, 0)))

    # {
    #   "責務": ["同じ距離なら、小さい対象の移動時間が長くなることを確かめる"],
    #   "処理": ["距離300pxで、幅60pxと幅20pxの対象の移動時間を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_smaller_target_takes_longer_at_same_distance(self) -> None:
        mouse = _fitts_profile().mouse
        large = mouse_travel_timing(300.0, 60.0, mouse)
        small = mouse_travel_timing(300.0, 20.0, mouse)
        self.assertEqual(large.source, "fitts")
        self.assertGreater(small.seconds, large.seconds)

    # {
    #   "責務": ["同じ対象の大きさなら、遠い対象の移動時間が長くなることを確かめる"],
    #   "処理": ["幅60pxで距離300pxと600pxの移動時間を比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_farther_target_takes_longer_at_same_width(self) -> None:
        mouse = _fitts_profile().mouse
        near = mouse_travel_timing(300.0, 60.0, mouse)
        far = mouse_travel_timing(600.0, 60.0, mouse)
        self.assertGreater(far.seconds, near.seconds)

    # {
    #   "責務": ["移動時間がa + b * log2(1 + D / W)に一致することを確かめる"],
    #   "処理": ["D=300、W=60でMTを計算し、指数と時間を比べる。切片aを変えると時間が切片の差だけ変わることも比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fitts_duration_uses_distance_and_chord_width(self) -> None:
        index = math.log2(1 + 300.0 / 60.0)
        self.assertAlmostEqual(fitts_index_of_difficulty(300.0, 60.0), index)
        timing = mouse_travel_timing(300.0, 60.0, _fitts_profile().mouse)
        self.assertAlmostEqual(timing.seconds, 0.1 + 0.15 * index)
        self.assertAlmostEqual(timing.index_of_difficulty, index)
        raised = mouse_travel_timing(300.0, 60.0, _fitts_profile(a=0.2).mouse)
        self.assertAlmostEqual(raised.seconds - timing.seconds, 0.1)

    # {
    #   "責務": ["Profileごとに係数を変えられ、不正な係数は拒否されることを確かめる"],
    #   "処理": ["傾きbを変えると時間が変わり、負の値・真偽値でない有効化は拒否される"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fitts_parameters_are_profile_settings(self) -> None:
        slow = mouse_travel_timing(300.0, 60.0, _fitts_profile(b=0.3).mouse)
        base = mouse_travel_timing(300.0, 60.0, _fitts_profile().mouse)
        self.assertGreater(slow.seconds, base.seconds)
        with self.assertRaises(ValueError):
            MouseMotionProfile(fitts_a_seconds=-0.1)
        with self.assertRaises(ValueError):
            MouseMotionProfile(fitts_b_seconds_per_bit=-0.1)
        with self.assertRaises(ValueError):
            MouseMotionProfile(fitts_enabled=1)  # type: ignore[arg-type]

    # {
    #   "責務": ["Fitts則の移動時間が最短と最長の範囲に収まることを確かめる"],
    #   "処理": ["係数を0にして最短へ収まること、大きすぎる距離で最長へ収まることを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fitts_duration_is_clamped_to_travel_bounds(self) -> None:
        floor = mouse_travel_timing(300.0, 60.0, _fitts_profile(a=0.0, b=0.0).mouse)
        self.assertEqual(floor.seconds, 0.1)
        ceiling = mouse_travel_timing(5000.0, 1.0, _fitts_profile().mouse)
        self.assertEqual(ceiling.seconds, 1.0)

    # {
    #   "責務": ["対象の大きさが不明な時、既存の距離比例へ戻ることを確かめる"],
    #   "処理": ["幅なしと幅0の時、既存の時間と同じ値になり、根拠はfallbackになる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_or_invalid_target_size_falls_back_to_distance(self) -> None:
        mouse = _fitts_profile().mouse
        legacy = mouse_travel_seconds(300.0, mouse)
        for width in (None, 0.0):
            timing = mouse_travel_timing(300.0, width, mouse)
            self.assertEqual(timing.seconds, legacy)
            self.assertEqual(timing.source, "fallback")
            self.assertIsNone(timing.index_of_difficulty)

    # {
    #   "責務": ["Fitts則が無効（既定）の時、既存の時間と同じになることを確かめる"],
    #   "処理": ["幅を指定しても既存の距離比例の値と同じで、根拠はdistanceになる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fitts_disabled_keeps_legacy_duration(self) -> None:
        mouse = MouseMotionProfile()
        timing = mouse_travel_timing(300.0, 20.0, mouse)
        self.assertEqual(timing.seconds, mouse_travel_seconds(300.0, mouse))
        self.assertEqual(timing.source, "distance")

    # {
    #   "責務": ["クリックの移動段階の長さにFitts則の時間が使われ、根拠が計画に残ることを確かめる"],
    #   "処理": ["矩形つき・Fitts則有効のクリックを展開し、移動段階の長さと根拠を比べる。矩形なしは既存の時間になる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expand_click_uses_fitts_duration_for_move_step(self) -> None:
        profile = _fitts_profile()
        candidate = ActionCandidate(
            action_id="a1",
            kind="click",
            label="go",
            x=300,
            y=0,
            bbox=(270, -10, 60, 20),
        )
        plan = expand_action(
            candidate, (0, 0), profile, hold_ttl_seconds=HOLD_TTL, known_keys=KNOWN
        )
        expected = 0.1 + 0.15 * math.log2(1 + 300.0 / 60.0)
        self.assertAlmostEqual(plan.steps[0].duration_seconds, expected)
        self.assertIsNotNone(plan.movement)
        assert plan.movement is not None
        self.assertEqual(plan.movement.source, "fitts")
        self.assertAlmostEqual(plan.movement.distance_px, 300.0)
        self.assertAlmostEqual(plan.movement.width_px or 0.0, 60.0)
        self.assertAlmostEqual(plan.movement.seconds, expected)
        scheduler = FakeScheduler()
        emitted: list[StepKind] = []
        completed = run_input_plan(
            plan, scheduler, lambda step: emitted.append(step.kind)
        )
        self.assertTrue(completed)
        self.assertEqual(len(emitted), len(plan.steps))

        no_box = expand_action(
            _click(300, 0),
            (0, 0),
            profile,
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        self.assertAlmostEqual(
            no_box.steps[0].duration_seconds, mouse_travel_seconds(300.0, profile.mouse)
        )
        assert no_box.movement is not None
        self.assertEqual(no_box.movement.source, "fallback")

    # {
    #   "責務": ["Fitts則を無効にした既定の設定では、矩形があっても既存の時間になることを確かめる"],
    #   "処理": ["同じ矩形のクリックを既定の設定で展開し、移動段階の長さが距離比例の値と一致することを比べる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_default_profile_ignores_target_box(self) -> None:
        candidate = ActionCandidate(
            action_id="a1",
            kind="click",
            label="go",
            x=300,
            y=0,
            bbox=(270, -10, 60, 20),
        )
        plan = expand_action(
            candidate,
            (0, 0),
            InputMotionProfile(),
            hold_ttl_seconds=HOLD_TTL,
            known_keys=KNOWN,
        )
        self.assertAlmostEqual(
            plan.steps[0].duration_seconds,
            mouse_travel_seconds(300.0, MouseMotionProfile()),
        )
        assert plan.movement is not None
        self.assertEqual(plan.movement.source, "distance")


if __name__ == "__main__":
    unittest.main()
