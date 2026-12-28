import unittest

from ai_game_player import deferred_stop_policy as policy

MODE = policy.StopMode
SOURCE = policy.StopSource
KIND = policy.BoundaryKind
DECISION = policy.StopDecision
STATE = policy.StopIntentState
FALLBACK = policy.FallbackPolicy

HOST = policy.StopProvenance(SOURCE.HOST_OPERATOR, "operator-1")


# {
#   "責務": [
#     "既定の停止指示を作り、テストごとに必要な項目だけを差し替える"
#   ],
#   "処理": [
#     "既定値の辞書を作り、引数の項目で上書きしてStopIntentを作る"
#   ],
#   "引数": [
#     "overrides: StopIntentの項目"
#   ],
#   "戻り値": [
#     "StopIntent: 検証済みの停止指示"
#   ]
# }
def _intent(**overrides: object) -> policy.StopIntent:
    values: dict[str, object] = {
        "intent_id": "stop-1",
        "session_id": "session-a",
        "generation": 1,
        "mode": MODE.NOW,
        "requested_at_turn": 3,
        "provenance": HOST,
        "fallback": FALLBACK.STOP_NOW,
        "deadline_ms": None,
        "action_id": None,
        "task_id": None,
        "boundary_type": None,
        "condition_id": None,
    }
    values.update(overrides)
    return policy.StopIntent(**values)  # type: ignore[arg-type]


# {
#   "責務": [
#     "境界イベントを作り、テストごとに必要な項目だけを差し替える"
#   ],
#   "処理": [
#     "既定値の辞書を作り、引数の項目で上書きしてBoundaryEventを作る"
#   ],
#   "引数": [
#     "overrides: BoundaryEventの項目"
#   ],
#   "戻り値": [
#     "BoundaryEvent: 判定に渡す境界イベント"
#   ]
# }
def _event(**overrides: object) -> policy.BoundaryEvent:
    values: dict[str, object] = {
        "session_id": "session-a",
        "generation": 1,
        "now_ms": 1000,
        "kind": KIND.NONE,
        "emergency_active": False,
        "fatal_safety_stop": False,
        "action_id": None,
        "task_id": None,
        "boundary_type": None,
        "condition_id": None,
    }
    values.update(overrides)
    return policy.BoundaryEvent(**values)  # type: ignore[arg-type]


# {
#   "責務": ["StopIntentConstructionTest: 停止指示の生成・検証・解析を試験する"],
#   "フィールド": ["なし（unittest.TestCaseの試験メソッドを持つ）"]
# }
class StopIntentConstructionTest(unittest.TestCase):
    # {
    #   "責務": ["5種のmodeを生成でき、版が1であることを確かめる"],
    #   "処理": ["各modeに必要なIDを与えて生成し、schema_versionと値を照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_five_modes_are_representable(self) -> None:
        intents = [
            _intent(mode=MODE.NOW),
            _intent(mode=MODE.AFTER_CURRENT_ACTION, action_id="act-1"),
            _intent(mode=MODE.AT_SAFE_BOUNDARY, boundary_type="encounter_end"),
            _intent(mode=MODE.AFTER_CURRENT_TASK, task_id="task-1"),
            _intent(mode=MODE.AFTER_CONDITION, condition_id="boss_defeated"),
        ]
        self.assertEqual(
            [intent.mode for intent in intents],
            [
                MODE.NOW,
                MODE.AFTER_CURRENT_ACTION,
                MODE.AT_SAFE_BOUNDARY,
                MODE.AFTER_CURRENT_TASK,
                MODE.AFTER_CONDITION,
            ],
        )
        self.assertTrue(all(intent.schema_version == 1 for intent in intents))

    # {
    #   "責務": ["modeごとに必要な拘束IDが欠けた指示を生成時に拒否する"],
    #   "処理": ["必須IDを省いて生成し、StopIntentErrorになることを確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 必須IDの欠落"]
    # }
    def test_missing_required_binding_is_rejected(self) -> None:
        cases = [
            {"mode": MODE.AFTER_CURRENT_ACTION},
            {"mode": MODE.AT_SAFE_BOUNDARY},
            {"mode": MODE.AFTER_CURRENT_TASK},
            {"mode": MODE.AFTER_CONDITION},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(policy.StopIntentError):
                    _intent(**overrides)

    # {
    #   "責務": ["不正な型・bool・負の値を生成時に拒否する"],
    #   "処理": ["不正な値ごとに生成を試み、StopIntentErrorになることを確かめる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 型・範囲の不正"]
    # }
    def test_invalid_values_are_rejected(self) -> None:
        cases = [
            {"generation": True},
            {"requested_at_turn": -1},
            {"deadline_ms": -5},
            {"deadline_ms": True},
            {"intent_id": ""},
            {"session_id": None},
            {"mode": "now"},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(policy.StopIntentError):
                    _intent(**overrides)

    # {
    #   "責務": ["生の辞書から停止指示を作り、不明な値をNoneとして残す"],
    #   "処理": ["既知の値と不明なmode・発信元を含む辞書を解析し、結果を照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_parse_keeps_unknown_mode_and_source_as_none(self) -> None:
        parsed = policy.parse_stop_intent(
            {
                "intent_id": "stop-2",
                "session_id": "session-a",
                "generation": 1,
                "mode": "sometime_later",
                "requested_at_turn": 4,
                "provenance": {"source": "unknown_source", "reference": "x-1"},
            }
        )
        self.assertIsNone(parsed.mode)
        self.assertIsNotNone(parsed.provenance)
        self.assertIsNone(parsed.provenance.source)


# {
#   "責務": ["DecideStopTest: decide_stopの判定順・境界の成立・期限・Emergencyを試験する"],
#   "フィールド": ["なし（unittest.TestCaseの試験メソッドを持つ）"]
# }
class DecideStopTest(unittest.TestCase):
    # {
    #   "責務": ["NOWが境界イベントなしの次のtickで停止することを確かめる"],
    #   "処理": ["NOWの指示と通常のtickを与え、STOP_NOWとSTOPPING_NOWを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_now_stops_on_next_tick(self) -> None:
        result = policy.decide_stop([_intent(mode=MODE.NOW)], _event())
        self.assertEqual(result.decision, DECISION.STOP_NOW)
        self.assertEqual(result.verdicts[0].state, STATE.STOPPING_NOW)

    # {
    #   "責務": ["AFTER_CURRENT_ACTIONが拘束したaction完了でだけ停止することを確かめる"],
    #   "処理": ["別actionの完了では継続し、一致するaction完了で停止することを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_after_current_action_binds_to_action(self) -> None:
        intent = _intent(mode=MODE.AFTER_CURRENT_ACTION, action_id="act-1")
        other = policy.decide_stop(
            [intent], _event(kind=KIND.ACTION_COMPLETED, action_id="act-2")
        )
        self.assertEqual(other.decision, DECISION.CONTINUE)
        self.assertEqual(other.verdicts[0].state, STATE.WAITING_FOR_BOUNDARY)
        same = policy.decide_stop(
            [intent], _event(kind=KIND.ACTION_COMPLETED, action_id="act-1")
        )
        self.assertEqual(same.decision, DECISION.STOP_NOW)

    # {
    #   "責務": ["AT_SAFE_BOUNDARYが同じboundary_typeの境界でだけ停止することを確かめる"],
    #   "処理": ["別のboundary_typeと一致する境界を与えて結果を照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_at_safe_boundary_matches_boundary_type(self) -> None:
        intent = _intent(mode=MODE.AT_SAFE_BOUNDARY, boundary_type="encounter_end")
        self.assertEqual(
            policy.decide_stop(
                [intent],
                _event(kind=KIND.SAFE_BOUNDARY, boundary_type="menu_stable"),
            ).decision,
            DECISION.CONTINUE,
        )
        self.assertEqual(
            policy.decide_stop(
                [intent],
                _event(kind=KIND.SAFE_BOUNDARY, boundary_type="encounter_end"),
            ).decision,
            DECISION.STOP_NOW,
        )

    # {
    #   "責務": ["AFTER_CURRENT_TASKが完了・失敗・取消の3種すべてで同じTaskに対して停止することを確かめる"],
    #   "処理": ["3種の終了イベントを同じtask_idで与え、別Taskでは継続することを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_after_current_task_accepts_all_terminal_kinds(self) -> None:
        intent = _intent(mode=MODE.AFTER_CURRENT_TASK, task_id="task-1")
        for kind in (KIND.TASK_COMPLETED, KIND.TASK_FAILED, KIND.TASK_CANCELLED):
            with self.subTest(kind=kind):
                self.assertEqual(
                    policy.decide_stop(
                        [intent], _event(kind=kind, task_id="task-1")
                    ).decision,
                    DECISION.STOP_NOW,
                )
        self.assertEqual(
            policy.decide_stop(
                [intent], _event(kind=KIND.TASK_COMPLETED, task_id="task-9")
            ).decision,
            DECISION.CONTINUE,
        )

    # {
    #   "責務": ["AFTER_CONDITIONが同じcondition_idの成立でだけ停止することを確かめる"],
    #   "処理": ["別の条件の成立では継続し、一致する条件の成立で停止することを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_after_condition_matches_condition_id(self) -> None:
        intent = _intent(mode=MODE.AFTER_CONDITION, condition_id="boss_defeated")
        self.assertEqual(
            policy.decide_stop(
                [intent], _event(kind=KIND.CONDITION_MET, condition_id="stage_clear")
            )
            .verdicts[0]
            .state,
            STATE.WAITING_FOR_CONDITION,
        )
        self.assertEqual(
            policy.decide_stop(
                [intent], _event(kind=KIND.CONDITION_MET, condition_id="boss_defeated")
            ).decision,
            DECISION.STOP_NOW,
        )

    # {
    #   "責務": ["期限の等号で停止し、期限の1ms前では停止しないことを確かめる"],
    #   "処理": ["deadlineの1ms前と同時刻のイベントを与えて結果を照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_deadline_is_inclusive(self) -> None:
        intent = _intent(
            mode=MODE.AFTER_CURRENT_TASK, task_id="task-1", deadline_ms=5000
        )
        before = policy.decide_stop([intent], _event(now_ms=4999))
        self.assertEqual(before.decision, DECISION.CONTINUE)
        at = policy.decide_stop([intent], _event(now_ms=5000))
        self.assertEqual(at.decision, DECISION.STOP_NOW)
        self.assertEqual(at.verdicts[0].state, STATE.EXPIRED_STOP)

    # {
    #   "責務": ["STOP_NOWのfallbackは期限超過で停止し、ASK_USERとは別の結果になることを確かめる"],
    #   "処理": ["期限超過のイベントを与え、STOP_NOWはSTOP_NOW、ASK_USERはASK_USERになることを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_deadline_stop_and_ask_user_are_distinct(self) -> None:
        stop = _intent(
            mode=MODE.AFTER_CONDITION,
            condition_id="stage_clear",
            fallback=FALLBACK.STOP_NOW,
            deadline_ms=100,
        )
        ask = _intent(
            intent_id="stop-ask",
            mode=MODE.AFTER_CONDITION,
            condition_id="stage_clear",
            fallback=FALLBACK.ASK_USER,
            deadline_ms=100,
        )
        stopped = policy.decide_stop([stop], _event(now_ms=200))
        self.assertEqual(stopped.decision, DECISION.STOP_NOW)
        self.assertEqual(stopped.verdicts[0].state, STATE.EXPIRED_STOP)
        asked = policy.decide_stop([ask], _event(now_ms=200))
        self.assertEqual(asked.decision, DECISION.ASK_USER)
        self.assertEqual(asked.verdicts[0].state, STATE.ASKING_USER)
        self.assertNotEqual(asked.decision, stopped.decision)

    # {
    #   "責務": ["ASK_USERは期限前では待機のままで、停止もしないことを確かめる"],
    #   "処理": ["期限前のイベントを与え、CONTINUEになることを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_ask_user_waits_before_deadline(self) -> None:
        intent = _intent(
            mode=MODE.AFTER_CONDITION,
            condition_id="stage_clear",
            fallback=FALLBACK.ASK_USER,
            deadline_ms=100,
        )
        result = policy.decide_stop([intent], _event(now_ms=99))
        self.assertEqual(result.decision, DECISION.CONTINUE)

    # {
    #   "責務": ["KEEP_WAITING_BOUNDEDは延長期限まで継続し、それを過ぎたら停止することを確かめる"],
    #   "処理": ["期限後・延長期限前は継続し、延長期限の等号で停止することを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_keep_waiting_continues_until_extension(self) -> None:
        intent = _intent(
            mode=MODE.AFTER_CONDITION,
            condition_id="stage_clear",
            fallback=FALLBACK.KEEP_WAITING_BOUNDED,
            deadline_ms=100,
            extension_deadline_ms=300,
        )
        extended = policy.decide_stop([intent], _event(now_ms=150))
        self.assertEqual(extended.decision, DECISION.CONTINUE)
        self.assertEqual(extended.verdicts[0].state, STATE.EXTENDED_WAITING)
        met = policy.decide_stop(
            [intent],
            _event(now_ms=150, kind=KIND.CONDITION_MET, condition_id="stage_clear"),
        )
        self.assertEqual(met.decision, DECISION.STOP_NOW)
        done = policy.decide_stop([intent], _event(now_ms=300))
        self.assertEqual(done.decision, DECISION.STOP_NOW)
        self.assertEqual(done.verdicts[0].state, STATE.EXPIRED_STOP)

    # {
    #   "責務": ["KEEP_WAITING_BOUNDEDに有限の延長期限が無い指示を生成時に拒否することを確かめる"],
    #   "処理": ["延長期限の欠落・期限より前の延長期限・STOP_NOWへの延長期限の付与を与え、生成を試みる"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["StopIntentError: 期限の組み合わせが不正"]
    # }
    def test_keep_waiting_requires_bounded_extension(self) -> None:
        cases = [
            {"fallback": FALLBACK.KEEP_WAITING_BOUNDED, "deadline_ms": 100},
            {
                "fallback": FALLBACK.KEEP_WAITING_BOUNDED,
                "deadline_ms": 100,
                "extension_deadline_ms": 100,
            },
            {"fallback": FALLBACK.STOP_NOW, "extension_deadline_ms": 300},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(policy.StopIntentError):
                    _intent(mode=MODE.AFTER_CONDITION, condition_id="c1", **overrides)

    # {
    #   "責務": ["NOWは期限の設定に妨げられず、ASK_USERのfallbackでも即時停止することを確かめる"],
    #   "処理": ["期限超過のNOWとASK_USERのfallbackを与え、STOP_NOWになることを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_now_ignores_deadline_fallback(self) -> None:
        intent = _intent(mode=MODE.NOW, fallback=FALLBACK.ASK_USER, deadline_ms=100)
        result = policy.decide_stop([intent], _event(now_ms=200))
        self.assertEqual(result.decision, DECISION.STOP_NOW)

    # {
    #   "責務": ["Emergencyが待機中・友達の発言・古い世代のintentより優先して停止することを確かめる"],
    #   "処理": ["待機中の条件、友達の発言、古い世代を含む指示とEmergencyのイベントを与える"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_emergency_overrides_pending_and_rejected_intents(self) -> None:
        friend = policy.StopProvenance(SOURCE.FRIEND_UTTERANCE, "chat-1")
        intents = [
            _intent(mode=MODE.AFTER_CONDITION, condition_id="stage_clear"),
            _intent(intent_id="stop-f", provenance=friend, mode=MODE.NOW),
            _intent(intent_id="stop-old", generation=0, mode=MODE.NOW),
        ]
        result = policy.decide_stop(intents, _event(emergency_active=True))
        self.assertEqual(result.decision, DECISION.STOP_NOW)
        self.assertTrue(all(v.decision == DECISION.STOP_NOW for v in result.verdicts))

    # {
    #   "責務": ["Fatal safety stopも同じく即時に停止することを確かめる"],
    #   "処理": ["待機中の指示とfatal_safety_stopのイベントを与え、STOP_NOWを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fatal_safety_stop_is_immediate(self) -> None:
        result = policy.decide_stop(
            [_intent(mode=MODE.AFTER_CURRENT_TASK, task_id="task-1")],
            _event(fatal_safety_stop=True),
        )
        self.assertEqual(result.decision, DECISION.STOP_NOW)

    # {
    #   "責務": ["友達の発言と発信元不明の指示は停止の根拠にならないことを確かめる"],
    #   "処理": ["友達発言のNOWと発信元不明のNOWを与え、REJECTかつCONTINUEになることを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_friend_and_unknown_source_do_not_stop(self) -> None:
        friend = policy.StopProvenance(SOURCE.FRIEND_UTTERANCE, "chat-1")
        unknown = policy.StopProvenance(None, "x-1")
        for provenance in (friend, unknown):
            with self.subTest(provenance=provenance):
                result = policy.decide_stop(
                    [_intent(mode=MODE.NOW, provenance=provenance)], _event()
                )
                self.assertEqual(result.decision, DECISION.CONTINUE)
                self.assertEqual(result.verdicts[0].decision, DECISION.REJECT)
                self.assertEqual(result.verdicts[0].state, STATE.REJECTED)

    # {
    #   "責務": ["Playerが受諾した提案の停止は、その境界で停止することを確かめる"],
    #   "処理": ["PLAYER_ACCEPTED_SUGGESTIONのAT_SAFE_BOUNDARYを与え、STOP_NOWを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_player_accepted_suggestion_is_honored(self) -> None:
        accepted = policy.StopProvenance(SOURCE.PLAYER_ACCEPTED_SUGGESTION, "accept-1")
        intent = _intent(
            mode=MODE.AT_SAFE_BOUNDARY,
            boundary_type="encounter_end",
            provenance=accepted,
        )
        result = policy.decide_stop(
            [intent], _event(kind=KIND.SAFE_BOUNDARY, boundary_type="encounter_end")
        )
        self.assertEqual(result.decision, DECISION.STOP_NOW)

    # {
    #   "責務": ["不明なmodeの停止指示は安全側で即時停止することを確かめる"],
    #   "処理": ["modeが不明な（解析後None）指示を与え、STOP_NOWを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_mode_stops_now(self) -> None:
        parsed = policy.parse_stop_intent(
            {
                "intent_id": "stop-3",
                "session_id": "session-a",
                "generation": 1,
                "mode": "sometime_later",
                "requested_at_turn": 4,
                "provenance": {"source": "host_operator", "reference": "op-2"},
            }
        )
        result = policy.decide_stop([parsed], _event())
        self.assertEqual(result.decision, DECISION.STOP_NOW)

    # {
    #   "責務": ["session・generationが一致しない指示を破棄し、停止しないことを確かめる"],
    #   "処理": ["別session・別generationの指示を与え、DISCARD_STALEとCONTINUEを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_session_or_generation_is_discarded(self) -> None:
        intent = _intent(mode=MODE.NOW, generation=2)
        for event in (
            _event(generation=3),
            _event(session_id="session-b", generation=2),
        ):
            with self.subTest(event=event):
                result = policy.decide_stop([intent], event)
                self.assertEqual(result.decision, DECISION.CONTINUE)
                self.assertEqual(result.verdicts[0].decision, DECISION.DISCARD_STALE)
                self.assertEqual(result.verdicts[0].state, STATE.DISCARDED_STALE)

    # {
    #   "責務": ["複数の指示のいずれか1件が停止を要求すれば全体を停止にすることを確かめる"],
    #   "処理": ["待機中の指示と即時の指示を並べて与え、全体のdecisionを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_any_stop_intent_stops_the_run(self) -> None:
        result = policy.decide_stop(
            [
                _intent(intent_id="wait", mode=MODE.AFTER_CONDITION, condition_id="c1"),
                _intent(intent_id="now", mode=MODE.NOW),
            ],
            _event(),
        )
        self.assertEqual(result.decision, DECISION.STOP_NOW)

    # {
    #   "責務": ["指示がないtickでは継続することを確かめる"],
    #   "処理": ["空の指示列を与え、CONTINUEを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_empty_intents_continue(self) -> None:
        self.assertEqual(policy.decide_stop([], _event()).decision, DECISION.CONTINUE)

    # {
    #   "責務": ["同じ入力では同じ結果になり、時刻を内部で読まないことを確かめる"],
    #   "処理": ["同じ指示とイベントを2回判定し、結果が等しいことを照合する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_decision_is_deterministic(self) -> None:
        intents = [_intent(mode=MODE.AFTER_CONDITION, condition_id="c1", deadline_ms=9)]
        event = _event(now_ms=9)
        self.assertEqual(
            policy.decide_stop(intents, event),
            policy.decide_stop(intents, event),
        )


if __name__ == "__main__":
    unittest.main()
