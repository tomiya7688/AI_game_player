import dataclasses
import pathlib
import unittest

from ai_game_player.friend_message import (
    Authority,
    Decision,
    FriendMessage,
    FriendMessageError,
    HostControlIntent,
    HostKind,
    HostOrigin,
    OfferKind,
    PlayerDisposition,
    PlayerGoalOffer,
    Provenance,
    StopTiming,
    check_disposition,
    check_pending_limit,
    is_expired,
    offer_from_friend_message,
)

MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "src"
    / "ai_game_player"
    / "friend_message.py"
)


# {
#   "責務": "有効な友達の発言を作る試験用の補助関数",
#   "処理": "認証済みのChat由来の既定値を作り、上書き指定を反映して FriendMessage を生成する",
#   "引数": "text: 発言本文（既定は「止まって」）, overrides: 個別に上書きする項目",
#   "戻り値": "FriendMessage: 検証済みの友達の発言"
# }
def _message(text: str = "止まって", **overrides) -> FriendMessage:
    values = {
        "message_id": "msg-1",
        "text": text,
        "provenance": Provenance.FRIEND_CHAT,
        "authenticated": True,
        "received_at_ms": 1_000,
        "ttl_ms": 60_000,
        "scene_generation": 7,
    }
    values.update(overrides)
    return FriendMessage(**values)


# {
#   "責務": "有効なPlayer提案を作る試験用の補助関数",
#   "処理": "既定値を作り、上書き指定を反映して発言から提案を生成する",
#   "引数": "message: 元の発言（省略時は既定の発言）, overrides: 個別に上書きする項目",
#   "戻り値": "PlayerGoalOffer: 権限を持たない提案"
# }
def _offer(message: FriendMessage | None = None, **overrides) -> PlayerGoalOffer:
    message = message or _message()
    values = {
        "offer_id": "offer-1",
        "offer_kind": OfferKind.PLAY_STOP_PROPOSAL,
        "summary": "遊びを止めるかどうかをPlayerに尋ねる",
        "stop_timing": StopTiming.SAFE_BOUNDARY,
        "confidence": 0.8,
        "now_ms": 2_000,
        "ttl_ms": 30_000,
        "scene_generation": 7,
    }
    values.update(overrides)
    return offer_from_friend_message(message, **values)


# {
#   "責務": "友達の発言・Player提案・ホスト制御の契約（Issue #536）の受入条件を検証する",
#   "フィールド": "なし（試験メソッドのみを持つ）"
# }
class FriendMessageContractTest(unittest.TestCase):
    def test_offer_kinds_are_separate_and_each_is_representable(self):
        stop = _offer()
        task = _offer(
            offer_kind=OfferKind.TASK_PROPOSAL, stop_timing=None, offer_id="offer-2"
        )
        query = _offer(
            offer_kind=OfferKind.QUERY_RESPONSE, stop_timing=None, offer_id="offer-3"
        )
        self.assertEqual(
            {stop.offer_kind, task.offer_kind, query.offer_kind}, set(OfferKind)
        )
        self.assertIsNotNone(stop.stop_timing)
        self.assertIsNone(task.stop_timing)
        self.assertIsNone(query.stop_timing)
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(
                offer_kind=OfferKind.TASK_PROPOSAL,
                stop_timing=StopTiming.NOW,
                offer_id="offer-4",
            )
        self.assertEqual(ctx.exception.reason, "invalid_timing")
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(
                offer_kind=OfferKind.PLAY_STOP_PROPOSAL,
                stop_timing=None,
                offer_id="offer-5",
            )
        self.assertEqual(ctx.exception.reason, "invalid_timing")

    def test_stop_timing_is_preserved_for_each_stop_variant(self):
        for timing in StopTiming:
            with self.subTest(timing=timing):
                offer = _offer(stop_timing=timing, offer_id=f"offer-{timing.value}")
                self.assertIs(offer.stop_timing, timing)
                self.assertEqual(offer.offer_kind, OfferKind.PLAY_STOP_PROPOSAL)

    def test_game_text_provenance_is_rejected(self):
        with self.assertRaises(FriendMessageError) as ctx:
            _message(provenance=Provenance.GAME_TEXT)
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")
        with self.assertRaises(FriendMessageError) as ctx:
            _message(provenance=Provenance.HOST_UI)
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")
        with self.assertRaises(FriendMessageError) as ctx:
            dataclasses.replace(_offer(), provenance=Provenance.GAME_TEXT)
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")

    def test_unauthenticated_message_is_rejected(self):
        with self.assertRaises(FriendMessageError) as ctx:
            _message(authenticated=False)
        self.assertEqual(ctx.exception.reason, "unauthenticated")
        with self.assertRaises(FriendMessageError) as ctx:
            _message(authenticated="yes")
        self.assertEqual(ctx.exception.reason, "unauthenticated")

    def test_host_control_cannot_be_built_from_friend_message(self):
        # 「止まって」は友達の発言なので、ホストの停止制御を作る出所にならない。
        message = _message("止まって")
        offer = _offer(message)
        self.assertIsInstance(offer, PlayerGoalOffer)
        self.assertIs(offer.authority, Authority.NONE)
        self.assertIs(offer.provenance, Provenance.FRIEND_CHAT)
        self.assertEqual(offer.source_message_id, message.message_id)
        with self.assertRaises(FriendMessageError) as ctx:
            HostControlIntent(
                intent_id="host-1",
                kind=HostKind.STOP_NOW,
                origin=Provenance.FRIEND_CHAT,
                issued_at_ms=2_000,
                ttl_ms=5_000,
            )
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")
        with self.assertRaises(FriendMessageError) as ctx:
            HostControlIntent(
                intent_id="host-2",
                kind=HostKind.STOP_NOW,
                origin="FRIEND_CHAT",
                issued_at_ms=2_000,
                ttl_ms=5_000,
            )
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")
        host = HostControlIntent(
            intent_id="host-3",
            kind=HostKind.STOP_NOW,
            origin=HostOrigin.EMERGENCY_BUTTON,
            issued_at_ms=2_000,
            ttl_ms=5_000,
        )
        self.assertIs(host.origin, HostOrigin.EMERGENCY_BUTTON)

    def test_unknown_offer_kind_and_disposition_are_rejected(self):
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(offer_kind="STOP")
        self.assertEqual(ctx.exception.reason, "invalid_decision")
        offer = _offer()
        with self.assertRaises(FriendMessageError) as ctx:
            PlayerDisposition(
                offer_id=offer.offer_id,
                decision="ACCEPT",
                decided_at_ms=3_000,
                defer_until_ms=None,
            )
        self.assertEqual(ctx.exception.reason, "invalid_decision")
        with self.assertRaises(FriendMessageError) as ctx:
            PlayerDisposition(
                offer_id=offer.offer_id,
                decision=Decision.DEFER,
                decided_at_ms=3_000,
                defer_until_ms=None,
            )
        self.assertEqual(ctx.exception.reason, "invalid_decision")
        with self.assertRaises(FriendMessageError) as ctx:
            PlayerDisposition(
                offer_id=offer.offer_id,
                decision=Decision.ACCEPT,
                decided_at_ms=3_000,
                defer_until_ms=4_000,
            )
        self.assertEqual(ctx.exception.reason, "invalid_decision")
        with self.assertRaises(FriendMessageError) as ctx:
            PlayerDisposition(
                offer_id=offer.offer_id,
                decision=Decision.DEFER,
                decided_at_ms=3_000,
                defer_until_ms=2_000,
            )
        self.assertEqual(ctx.exception.reason, "invalid_decision")

    def test_invalid_ttl_is_rejected(self):
        for ttl in (999, 600_001, True, 1.5):
            with self.subTest(message_ttl=ttl):
                with self.assertRaises(FriendMessageError) as ctx:
                    _message(ttl_ms=ttl)
                self.assertEqual(ctx.exception.reason, "invalid_ttl")
        for ttl in (999, 3_600_001):
            with self.subTest(offer_ttl=ttl):
                with self.assertRaises(FriendMessageError) as ctx:
                    _offer(ttl_ms=ttl)
                self.assertEqual(ctx.exception.reason, "invalid_ttl")
        for ttl in (999, 60_001):
            with self.subTest(host_ttl=ttl):
                with self.assertRaises(FriendMessageError) as ctx:
                    HostControlIntent(
                        intent_id="host-ttl",
                        kind=HostKind.PAUSE,
                        origin=HostOrigin.HOST_UI,
                        issued_at_ms=0,
                        ttl_ms=ttl,
                    )
                self.assertEqual(ctx.exception.reason, "invalid_ttl")

    def test_invalid_target_refs_are_rejected(self):
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(
                offer_kind=OfferKind.TASK_PROPOSAL,
                stop_timing=None,
                target_refs=("a", "a"),
                offer_id="o-dup",
            )
        self.assertEqual(ctx.exception.reason, "invalid_target")
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(
                offer_kind=OfferKind.TASK_PROPOSAL,
                stop_timing=None,
                target_refs=("",),
                offer_id="o-empty",
            )
        self.assertEqual(ctx.exception.reason, "invalid_text")
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(
                offer_kind=OfferKind.TASK_PROPOSAL,
                stop_timing=None,
                target_refs=tuple(f"t{i}" for i in range(9)),
                offer_id="o-many",
            )
        self.assertEqual(ctx.exception.reason, "too_many_items")
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(
                offer_kind=OfferKind.TASK_PROPOSAL,
                stop_timing=None,
                target_refs="door",
                offer_id="o-str",
            )
        self.assertEqual(ctx.exception.reason, "invalid_target")
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(confidence=float("nan"))
        self.assertEqual(ctx.exception.reason, "invalid_confidence")
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(confidence=1.5)
        self.assertEqual(ctx.exception.reason, "invalid_confidence")

    def test_empty_or_oversized_text_is_rejected(self):
        with self.assertRaises(FriendMessageError) as ctx:
            _message("   ")
        self.assertEqual(ctx.exception.reason, "invalid_text")
        with self.assertRaises(FriendMessageError) as ctx:
            _message("あ" * 501)
        self.assertEqual(ctx.exception.reason, "invalid_text")

    def test_expired_message_cannot_make_an_offer(self):
        message = _message(received_at_ms=1_000, ttl_ms=5_000)
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(message, now_ms=6_000)
        self.assertEqual(ctx.exception.reason, "expired")

    def test_expired_offer_cannot_be_disposed(self):
        offer = _offer(now_ms=2_000, ttl_ms=3_000)
        disposition = PlayerDisposition(
            offer_id=offer.offer_id,
            decision=Decision.DECLINE,
            decided_at_ms=5_000,
            defer_until_ms=None,
        )
        self.assertTrue(is_expired(offer.expires_at_ms, offer.expires_at_ms))
        with self.assertRaises(FriendMessageError) as ctx:
            check_disposition(
                offer,
                disposition,
                now_ms=offer.expires_at_ms,
                current_scene_generation=7,
            )
        self.assertEqual(ctx.exception.reason, "expired")

    def test_stale_scene_offer_cannot_be_disposed(self):
        offer = _offer()
        disposition = PlayerDisposition(
            offer_id=offer.offer_id,
            decision=Decision.ACCEPT,
            decided_at_ms=3_000,
            defer_until_ms=None,
        )
        with self.assertRaises(FriendMessageError) as ctx:
            check_disposition(
                offer, disposition, now_ms=3_000, current_scene_generation=8
            )
        self.assertEqual(ctx.exception.reason, "stale_scene")

    def test_unknown_offer_id_is_rejected_in_disposition(self):
        offer = _offer()
        disposition = PlayerDisposition(
            offer_id="other",
            decision=Decision.ACCEPT,
            decided_at_ms=3_000,
            defer_until_ms=None,
        )
        with self.assertRaises(FriendMessageError) as ctx:
            check_disposition(
                offer, disposition, now_ms=3_000, current_scene_generation=7
            )
        self.assertEqual(ctx.exception.reason, "unknown_offer")

    def test_disposition_check_does_not_mutate_offer(self):
        offer = _offer()
        before = dataclasses.asdict(offer)
        disposition = PlayerDisposition(
            offer_id=offer.offer_id,
            decision=Decision.DEFER,
            decided_at_ms=3_000,
            defer_until_ms=4_000,
        )
        checked = check_disposition(
            offer, disposition, now_ms=3_000, current_scene_generation=7
        )
        self.assertIs(checked, disposition)
        self.assertEqual(dataclasses.asdict(offer), before)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            offer.summary = "changed"

    def test_module_does_not_depend_on_goal_taskqueue_or_host_control(self):
        # 契約は Goal・TaskQueue・停止機構・Chat入力を import しない（変更しない）。
        source = MODULE_PATH.read_text(encoding="utf-8")
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith(("import ", "from ")):
                for forbidden in (
                    "goal",
                    "task",
                    "pipeline",
                    "safety",
                    "run_control",
                    "perception",
                    "gui",
                    "chat",
                ):
                    self.assertNotIn(forbidden, stripped.lower(), stripped)

    def test_pending_limit(self):
        check_pending_limit(16)
        with self.assertRaises(FriendMessageError) as ctx:
            check_pending_limit(17)
        self.assertEqual(ctx.exception.reason, "too_many_pending")
        with self.assertRaises(FriendMessageError):
            check_pending_limit(-1)

    def test_defer_is_only_allowed_with_a_later_deadline_inside_offer_ttl(self):
        offer = _offer(now_ms=2_000, ttl_ms=10_000)
        late = PlayerDisposition(
            offer_id=offer.offer_id,
            decision=Decision.DEFER,
            decided_at_ms=3_000,
            defer_until_ms=20_000,
        )
        with self.assertRaises(FriendMessageError) as ctx:
            check_disposition(offer, late, now_ms=3_000, current_scene_generation=7)
        self.assertEqual(ctx.exception.reason, "invalid_decision")

    def test_huge_integer_confidence_is_rejected_with_contract_reason(self):
        with self.assertRaises(FriendMessageError) as ctx:
            _offer(confidence=10**400)
        self.assertEqual(ctx.exception.reason, "invalid_confidence")

    def test_non_integer_ttl_is_rejected_before_addition(self):
        for ttl in ("1000", None, 1000.0, True):
            with self.subTest(ttl=ttl):
                with self.assertRaises(FriendMessageError) as ctx:
                    _offer(ttl_ms=ttl)
                self.assertEqual(ctx.exception.reason, "invalid_ttl")

    def test_non_integer_current_scene_generation_is_rejected(self):
        offer = _offer(now_ms=2_000, ttl_ms=10_000, scene_generation=7)
        disposition = PlayerDisposition(
            offer_id=offer.offer_id,
            decision=Decision.DECLINE,
            decided_at_ms=3_000,
            defer_until_ms=None,
        )
        for generation in (7.0, True):
            with self.subTest(generation=generation):
                with self.assertRaises(FriendMessageError) as ctx:
                    check_disposition(
                        offer,
                        disposition,
                        now_ms=3_000,
                        current_scene_generation=generation,
                    )
                self.assertEqual(ctx.exception.reason, "invalid_time")


if __name__ == "__main__":
    unittest.main()
