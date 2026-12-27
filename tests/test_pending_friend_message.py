import ast
import pathlib
import unittest

from ai_game_player.friend_message import (
    Authority,
    FriendMessage,
    FriendMessageError,
    Provenance,
)
from ai_game_player.pending_friend_message import (
    MAX_QUEUED_FRIEND_MESSAGES,
    DeliveredFriendMessage,
    DropReason,
    PendingFriendMessageQueue,
)

MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "src"
    / "ai_game_player"
    / "pending_friend_message.py"
)
SESSION = "session-A"


# {
#   "責務": "有効な友達の発言を作る試験用の補助関数",
#   "処理": "認証済みのChat由来の既定値で FriendMessage を作り、上書き指定を反映する",
#   "引数": "message_id: 発言ID, text: 本文, received_at_ms: 受信時刻, ttl_ms: 有効期間, scene_generation: 場面世代",
#   "戻り値": "FriendMessage: 検証済みの友達の発言"
# }
def _msg(
    message_id: str = "m1",
    text: str = "止まって",
    received_at_ms: int = 1_000,
    ttl_ms: int = 60_000,
    scene_generation: int = 3,
) -> FriendMessage:
    return FriendMessage(
        message_id=message_id,
        text=text,
        provenance=Provenance.FRIEND_CHAT,
        authenticated=True,
        received_at_ms=received_at_ms,
        ttl_ms=ttl_ms,
        scene_generation=scene_generation,
    )


# {
#   "責務": "PendingFriendMessageTest: 保留キューの配達規則を決定論的に試験する",
#   "フィールド": "なし（各試験が独立にキューを作る）"
# }
class PendingFriendMessageTest(unittest.TestCase):
    # {
    #   "責務": "test_delivered_once_and_not_again: 届けた発言が次の呼び出しで再び届かないことを確かめる",
    #   "処理": "1件を保留し、1回目の取り出しで届き、2回目は空になることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_delivered_once_and_not_again(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=3)
        first = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        second = q.take_for_next_call(
            session_id=SESSION, now_ms=2_100, scene_generation=3
        )
        self.assertEqual([d.message_id for d in first.delivered], ["m1"])
        self.assertEqual(second.delivered, ())
        self.assertEqual(q.pending_count, 0)

    # {
    #   "責務": "test_fifo_and_per_call_limit: 受信順に、1回の上限までだけ届けることを確かめる",
    #   "処理": "上限より多い件数を保留し、1回目は上限件数だけ届き、残りは次の呼び出しで順に届くことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_fifo_and_per_call_limit(self) -> None:
        q = PendingFriendMessageQueue()
        for i in range(10):
            q.enqueue(
                _msg(message_id=f"m{i}"),
                session_id=SESSION,
                now_ms=2_000,
                scene_generation=3,
            )
        first = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        second = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        self.assertEqual(len(first.delivered), 8)
        self.assertEqual([d.message_id for d in second.delivered], ["m8", "m9"])
        self.assertEqual(first.delivered[0].message_id, "m0")

    # {
    #   "責務": "test_delivered_item_is_proposal_only: 届けた項目が命令や権限を持たないことを確かめる",
    #   "処理": "届けた項目の出所がFRIEND_CHAT、権限がNONEで、本文が受信時のまま変わらないことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_delivered_item_is_proposal_only(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(
            _msg(text="緊急停止"), session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        result = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        item = result.delivered[0]
        self.assertEqual(item.text, "緊急停止")
        self.assertEqual(item.source, "FRIEND_CHAT")
        self.assertIs(item.authority, Authority.NONE)
        self.assertEqual(
            item.as_prompt_item(),
            {
                "source": "FRIEND_CHAT",
                "authority": "NONE",
                "message_id": "m1",
                "text": "緊急停止",
            },
        )

    # {
    #   "責務": "test_non_friend_provenance_cannot_be_queued: OCR等の出所の文字列を発言として保留できないことを確かめる",
    #   "処理": "GAME_TEXTの出所では FriendMessage 自体が作れず、キューへ渡す前に拒否されることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_non_friend_provenance_cannot_be_queued(self) -> None:
        with self.assertRaises(FriendMessageError) as ctx:
            FriendMessage(
                message_id="ocr-1",
                text="OK",
                provenance=Provenance.GAME_TEXT,
                authenticated=True,
                received_at_ms=1_000,
                ttl_ms=60_000,
                scene_generation=3,
            )
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")

    # {
    #   "責務": "test_expired_at_enqueue_is_rejected: 期限切れの発言を保留しないことを確かめる",
    #   "処理": "現在時刻が失効時刻に達した発言の受付が expired で拒否され、保留が増えないことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expired_at_enqueue_is_rejected(self) -> None:
        q = PendingFriendMessageQueue()
        with self.assertRaises(FriendMessageError) as ctx:
            q.enqueue(
                _msg(received_at_ms=1_000, ttl_ms=1_000),
                session_id=SESSION,
                now_ms=2_000,
                scene_generation=3,
            )
        self.assertEqual(ctx.exception.reason, "expired")
        self.assertEqual(q.pending_count, 0)

    # {
    #   "責務": "test_expired_while_waiting_is_dropped: 保留中に期限が切れた発言を届けないことを確かめる",
    #   "処理": "保留後に時刻を進めて取り出し、EXPIREDとして捨てられ届かないことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_expired_while_waiting_is_dropped(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(
            _msg(received_at_ms=1_000, ttl_ms=1_000),
            session_id=SESSION,
            now_ms=1_500,
            scene_generation=3,
        )
        result = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        self.assertEqual(result.delivered, ())
        self.assertEqual(result.dropped, (("m1", DropReason.EXPIRED),))

    # {
    #   "責務": "test_session_change_drops_message: 別セッションへ古い発言を届けないことを確かめる",
    #   "処理": "受信時と異なるセッションIDで取り出すと SESSION_CHANGED として捨てられることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_session_change_drops_message(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=3)
        result = q.take_for_next_call(
            session_id="session-B", now_ms=2_000, scene_generation=3
        )
        self.assertEqual(result.delivered, ())
        self.assertEqual(result.dropped, (("m1", DropReason.SESSION_CHANGED),))

    # {
    #   "責務": "test_scene_change_drops_message: 場面が変わった発言を届けないことを確かめる",
    #   "処理": "受付時と異なる場面世代で受け付け・取り出しすると拒否・STALE_SCENEで捨てられることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_scene_change_drops_message(self) -> None:
        q = PendingFriendMessageQueue()
        with self.assertRaises(FriendMessageError) as ctx:
            q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=4)
        self.assertEqual(ctx.exception.reason, "stale_scene")
        q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=3)
        result = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=4
        )
        self.assertEqual(result.dropped, (("m1", DropReason.STALE_SCENE),))

    # {
    #   "責務": "test_stop_in_progress_drops_everything: 停止中は保留の発言を一切届けないことを確かめる",
    #   "処理": "停止要求つきで取り出すと、全件がSTOP_IN_PROGRESSで捨てられ届かないことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stop_in_progress_drops_everything(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(
            _msg(message_id="a"), session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        q.enqueue(
            _msg(message_id="b"), session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        result = q.take_for_next_call(
            session_id=SESSION,
            now_ms=2_000,
            scene_generation=3,
            stop_requested=True,
        )
        self.assertEqual(result.delivered, ())
        self.assertEqual(
            result.dropped,
            (("a", DropReason.STOP_IN_PROGRESS), ("b", DropReason.STOP_IN_PROGRESS)),
        )
        self.assertEqual(q.pending_count, 0)

    # {
    #   "責務": "test_stop_at_receive_is_not_delivered_after_stop_ends: 停止中に受信した発言が停止解除後に届かないことを確かめる",
    #   "処理": "停止要求中の受信がSTOP_IN_PROGRESSを返して保留しないこと、解除後の取り出しでも届かないこと、停止解除前の受信は通常どおり届くことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stop_at_receive_is_not_delivered_after_stop_ends(self) -> None:
        q = PendingFriendMessageQueue()
        reason = q.enqueue(
            _msg(message_id="during-stop"),
            session_id=SESSION,
            now_ms=2_000,
            scene_generation=3,
            stop_requested=True,
        )
        self.assertEqual(reason, DropReason.STOP_IN_PROGRESS)
        self.assertEqual(q.pending_count, 0)
        # 停止が解除された後の取り出しでも、停止中に受信した発言は届かない
        after_stop = q.take_for_next_call(
            session_id=SESSION,
            now_ms=2_000,
            scene_generation=3,
            stop_requested=False,
        )
        self.assertEqual(after_stop.delivered, ())
        self.assertEqual(after_stop.dropped, ())
        # 停止していない受信は、従来どおり保留されて届く
        self.assertIsNone(
            q.enqueue(
                _msg(message_id="after-stop"),
                session_id=SESSION,
                now_ms=2_000,
                scene_generation=3,
            )
        )
        result = q.take_for_next_call(
            session_id=SESSION, now_ms=2_000, scene_generation=3
        )
        self.assertEqual([m.message_id for m in result.delivered], ["after-stop"])

    # {
    #   "責務": "test_capacity_rejects_without_dropping_old: 上限を超えたら新しい発言を拒否し、古い発言を黙って捨てないことを確かめる",
    #   "処理": "上限件数まで保留した後の受付が queue_full で拒否され、既存の保留件数が変わらないことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_capacity_rejects_without_dropping_old(self) -> None:
        q = PendingFriendMessageQueue()
        for i in range(MAX_QUEUED_FRIEND_MESSAGES):
            q.enqueue(
                _msg(message_id=f"m{i}"),
                session_id=SESSION,
                now_ms=2_000,
                scene_generation=3,
            )
        with self.assertRaises(FriendMessageError) as ctx:
            q.enqueue(
                _msg(message_id="extra"),
                session_id=SESSION,
                now_ms=2_000,
                scene_generation=3,
            )
        self.assertEqual(ctx.exception.reason, "queue_full")
        self.assertEqual(q.pending_count, MAX_QUEUED_FRIEND_MESSAGES)

    # {
    #   "責務": "test_replay_and_duplicate_are_rejected: 同じ発言IDの重複投入と再投入を拒否することを確かめる",
    #   "処理": "保留中の同じIDは duplicate_message、届け済みのIDは replayed_message で拒否されることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_replay_and_duplicate_are_rejected(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=3)
        with self.assertRaises(FriendMessageError) as dup:
            q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=3)
        self.assertEqual(dup.exception.reason, "duplicate_message")
        q.take_for_next_call(session_id=SESSION, now_ms=2_000, scene_generation=3)
        with self.assertRaises(FriendMessageError) as rep:
            q.enqueue(_msg(), session_id=SESSION, now_ms=2_100, scene_generation=3)
        self.assertEqual(rep.exception.reason, "replayed_message")

    # {
    #   "責務": "test_clear_drops_with_reason: セッション終了時に保留を全件捨てて理由を残すことを確かめる",
    #   "処理": "clearで全件がCLEAREDとして返り、保留が空になることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_clear_drops_with_reason(self) -> None:
        q = PendingFriendMessageQueue()
        q.enqueue(_msg(), session_id=SESSION, now_ms=2_000, scene_generation=3)
        self.assertEqual(q.clear(), (("m1", DropReason.CLEARED),))
        self.assertEqual(q.pending_count, 0)

    # {
    #   "責務": "test_invalid_inputs_are_rejected: 不正な引数を推測せず拒否することを確かめる",
    #   "処理": "空のセッションID、負の時刻、不正な上限が拒否されることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_inputs_are_rejected(self) -> None:
        q = PendingFriendMessageQueue()
        with self.assertRaises(FriendMessageError) as sess:
            q.enqueue(_msg(), session_id=" ", now_ms=2_000, scene_generation=3)
        self.assertEqual(sess.exception.reason, "invalid_session")
        with self.assertRaises(FriendMessageError) as t:
            q.take_for_next_call(session_id=SESSION, now_ms=-1, scene_generation=3)
        self.assertEqual(t.exception.reason, "invalid_time")
        with self.assertRaises(FriendMessageError) as cap:
            PendingFriendMessageQueue(capacity=0)
        self.assertEqual(cap.exception.reason, "too_many_pending")

    # {
    #   "責務": "test_delivered_item_rejects_non_friend_source: 届けた項目の出所が偽装されていれば作れないことを確かめる",
    #   "処理": "出所をFRIEND_CHAT以外にした DeliveredFriendMessage が untrusted_provenance で拒否されることを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_delivered_item_rejects_non_friend_source(self) -> None:
        with self.assertRaises(FriendMessageError) as ctx:
            DeliveredFriendMessage(
                message_id="x", text="y", received_at_ms=1, source="GAME_TEXT"
            )
        self.assertEqual(ctx.exception.reason, "untrusted_provenance")

    # {
    #   "責務": "test_module_does_not_touch_goal_or_stop_paths: モジュールがGoal・TaskQueue・停止経路を取り込まないことを確かめる",
    #   "処理": "モジュールのimport文を解析し、goal・task・stop・hostを含む名前が無いことを検査する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_module_does_not_touch_goal_or_stop_paths(self) -> None:
        tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
        names: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
        for name in names:
            lowered = name.lower()
            for banned in ("goal", "task", "stop", "host", "ocr", "parse"):
                self.assertNotIn(banned, lowered, name)


if __name__ == "__main__":
    unittest.main()
