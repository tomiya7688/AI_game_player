"""保留中の友達メッセージを次回のProvider呼び出しへ1回だけ届ける有界なキュー（Issue #584）。

このモジュールは認証済みの友達の発言（FriendMessage）を保留し、次の推論呼び出しへ
1回だけ届ける。受信しただけではGoal・TaskQueueを変えず、発言の文字列を解析しない
（意味の解釈は #537、Playerの採否は #843 の範囲）。ホストの緊急停止（HostControlIntent）
はこのキューを通らない。OCR由来の文字列はFriendMessageを作れないため混ざらない。
設計は doc/design/issue-584-pending-friend-message.md を参照。
"""

from __future__ import annotations

import collections
from dataclasses import dataclass
from enum import Enum

from ai_game_player.friend_message import (
    MAX_ITEMS,
    Authority,
    FriendMessage,
    FriendMessageError,
    Provenance,
    is_expired,
)

# {
#   "責務": "MAX_QUEUED_FRIEND_MESSAGES: 保留できる友達の発言の上限件数を表す",
#   "処理": "上限を超える発言は受け付けず、古い発言を黙って捨てない",
#   "引数": [],
#   "戻り値": []
# }
MAX_QUEUED_FRIEND_MESSAGES = 16

# {
#   "責務": "REPLAY_GUARD_SIZE: 届け済みのmessage_idを覚える件数を表す",
#   "処理": "同じ発言IDの再投入（リプレイ）を拒否するため、直近の届け済みIDだけを保持する",
#   "引数": [],
#   "戻り値": []
# }
REPLAY_GUARD_SIZE = 64

# {
#   "責務": "FRIEND_CHAT_SOURCE: 届け先に示す出所の固定ラベルを表す",
#   "処理": "Chat由来であることを示す値を固定し、OCR由来の文字列と区別する",
#   "引数": [],
#   "戻り値": []
# }
FRIEND_CHAT_SOURCE = "FRIEND_CHAT"


# {
#   "責務": "DropReason: 届けずに捨てた発言の理由を表す。黙って消さず記録できるようにする",
#   "フィールド": "EXPIRED, STALE_SCENE, SESSION_CHANGED, STOP_IN_PROGRESS, CLEARED の列挙値",
#   "処理": "列挙値として捨てた理由を固定する"
# }
class DropReason(str, Enum):
    EXPIRED = "EXPIRED"
    STALE_SCENE = "STALE_SCENE"
    SESSION_CHANGED = "SESSION_CHANGED"
    STOP_IN_PROGRESS = "STOP_IN_PROGRESS"
    CLEARED = "CLEARED"


# {
#   "責務": "DeliveredFriendMessage: 次回のProvider呼び出しへ渡す友達の発言1件を表す。命令ではなく提案の材料",
#   "フィールド": "message_id: 発言ID, text: 発言本文, received_at_ms: 受信時刻, source: 出所（FRIEND_CHATのみ）, authority: 権限（NONEのみ）",
#   "処理": "出所と権限が固定値であることを検査し、届け先の入力欄とは別の項目として扱えるようにする"
# }
@dataclass(frozen=True, slots=True)
class DeliveredFriendMessage:
    message_id: str
    text: str
    received_at_ms: int
    source: str = FRIEND_CHAT_SOURCE
    authority: Authority = Authority.NONE

    # {
    #   "責務": "__post_init__: 出所と権限が届け先の規則どおりか検査する",
    #   "処理": "出所がFRIEND_CHATであり、権限がNONEであることを確認し、違えば拒否する",
    #   "引数": [],
    #   "戻り値": []
    # }
    def __post_init__(self) -> None:
        if self.source != FRIEND_CHAT_SOURCE:
            raise FriendMessageError("untrusted_provenance")
        if self.authority is not Authority.NONE:
            raise FriendMessageError("invalid_decision")

    # {
    #   "責務": "as_prompt_item: 届け先の入力へ置く項目を作る",
    #   "処理": "出所・権限・本文を固定のキーで並べ、観測文字列の項目とは別の辞書にする",
    #   "引数": [],
    #   "戻り値": ["dict: 友達の発言1件の項目（source・authority・message_id・text）"]
    # }
    def as_prompt_item(self) -> dict[str, str]:
        return {
            "source": self.source,
            "authority": self.authority.value,
            "message_id": self.message_id,
            "text": self.text,
        }


# {
#   "責務": "TakeResult: 次回のProvider呼び出しで取り出した結果を表す",
#   "フィールド": "delivered: 届ける発言の列, dropped: 捨てた発言のIDと理由の列",
#   "処理": "届けたものと捨てたものを分けて返し、呼び出し側がTraceへ記録できるようにする"
# }
@dataclass(frozen=True, slots=True)
class TakeResult:
    delivered: tuple[DeliveredFriendMessage, ...]
    dropped: tuple[tuple[str, DropReason], ...]


# {
#   "責務": "_QueuedEntry: 保留中の発言と、受け付けた時点の届け先の文脈を組にする",
#   "フィールド": "session_id: 受け付けた時のセッションID, message: 認証済みの友達の発言",
#   "処理": "セッションが変わった発言を別の場面へ届けないよう、文脈を保持する"
# }
@dataclass(frozen=True, slots=True)
class _QueuedEntry:
    session_id: str
    message: FriendMessage


# {
#   "責務": "_require_session_id: セッションIDが空でない文字列か検査する",
#   "処理": "型と空白のみでないことを確認し、違えばinvalid_sessionで拒否する",
#   "引数": "value: 検査する値",
#   "戻り値": "str: 検査済みのセッションID"
# }
def _require_session_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FriendMessageError("invalid_session")
    return value


# {
#   "責務": "_require_non_negative_int: 0以上の整数（bool不可）を検査する",
#   "処理": "型と下限を確認し、違えば指定の理由で拒否する",
#   "引数": "value: 検査する値, reason: 失敗時の理由",
#   "戻り値": "int: 検査済みの整数"
# }
def _require_non_negative_int(value: object, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise FriendMessageError(reason)
    return value


# {
#   "責務": "PendingFriendMessageQueue: 友達の発言を保留し、次回のProvider呼び出しへ1回だけ届ける有界なキュー",
#   "フィールド": "_capacity: 保留の上限件数, _entries: 保留中の発言の列（受信順）, _recent_ids: 届け済みIDの直近の記録",
#   "処理": "受信・取り出し・破棄を、期限・場面・セッション・停止の検査つきで行う。Goal・TaskQueueには触れない"
# }
class PendingFriendMessageQueue:
    # {
    #   "責務": "__init__: 上限件数つきの空のキューを作る",
    #   "処理": "上限が1以上MAX_QUEUED_FRIEND_MESSAGES以下であることを確認してから空の状態を作る",
    #   "引数": "capacity: 保留できる件数の上限",
    #   "戻り値": []
    # }
    def __init__(self, *, capacity: int = MAX_QUEUED_FRIEND_MESSAGES) -> None:
        if (
            isinstance(capacity, bool)
            or not isinstance(capacity, int)
            or not 1 <= capacity <= MAX_QUEUED_FRIEND_MESSAGES
        ):
            raise FriendMessageError("too_many_pending")
        self._capacity = capacity
        self._entries: list[_QueuedEntry] = []
        self._recent_ids: collections.deque[str] = collections.deque(
            maxlen=REPLAY_GUARD_SIZE
        )

    # {
    #   "責務": "pending_count: 保留中の発言の件数を返す",
    #   "処理": "現在の保留件数を数える（届けたものと捨てたものは含めない）",
    #   "引数": [],
    #   "戻り値": ["int: 保留中の件数"]
    # }
    @property
    def pending_count(self) -> int:
        return len(self._entries)

    # {
    #   "責務": "enqueue: 認証済みの友達の発言を保留に加える。停止中の受信は保留せず理由を返す",
    #   "処理": "型・出所・セッション・時刻を検査する。停止要求中なら保留せず STOP_IN_PROGRESS を返す（停止解除後に配達しないため）。そうでなければ期限・場面・重複・再投入・上限を検査し、通ったものだけを受信順の末尾に追加する。本文は解析しない",
    #   "引数": "message: 認証済みの友達の発言, session_id: 受信時のセッションID, now_ms: 現在の単調時刻, scene_generation: 現在の場面世代, stop_requested: 受信時に停止が要求中か",
    #   "戻り値": ["DropReason | None: 保留に加えた場合はNone、停止中に受け取って捨てた場合はSTOP_IN_PROGRESS"]
    # }
    def enqueue(
        self,
        message: object,
        *,
        session_id: str,
        now_ms: int,
        scene_generation: int,
        stop_requested: bool = False,
    ) -> DropReason | None:
        if not isinstance(message, FriendMessage):
            raise FriendMessageError("untrusted_provenance")
        if message.provenance is not Provenance.FRIEND_CHAT:
            raise FriendMessageError("untrusted_provenance")
        session = _require_session_id(session_id)
        _require_non_negative_int(now_ms, "invalid_time")
        _require_non_negative_int(scene_generation, "invalid_time")
        # 停止中の発言は保留せず、取り出し時と同じ理由で捨てる。停止解除後に届かないようにする
        if stop_requested:
            return DropReason.STOP_IN_PROGRESS
        if is_expired(message.expires_at_ms, now_ms):
            raise FriendMessageError("expired")
        if scene_generation != message.scene_generation:
            raise FriendMessageError("stale_scene")
        if message.message_id in self._recent_ids:
            raise FriendMessageError("replayed_message")
        if any(e.message.message_id == message.message_id for e in self._entries):
            raise FriendMessageError("duplicate_message")
        if len(self._entries) >= self._capacity:
            raise FriendMessageError("queue_full")
        self._entries.append(_QueuedEntry(session_id=session, message=message))
        return None

    # {
    #   "責務": "take_for_next_call: 次回のProvider呼び出しへ届ける発言を取り出す",
    #   "処理": "停止中は全件を捨てる。そうでなければ受信順に、セッション・期限・場面を確認し、1回の呼び出しの上限まで届けて保留から外す。届けた発言は再び届けない",
    #   "引数": "session_id: 現在のセッションID, now_ms: 現在の単調時刻, scene_generation: 現在の場面世代, stop_requested: 停止が要求中か",
    #   "戻り値": ["TakeResult: 届けた発言と捨てた発言（IDと理由）"]
    # }
    def take_for_next_call(
        self,
        *,
        session_id: str,
        now_ms: int,
        scene_generation: int,
        stop_requested: bool = False,
    ) -> TakeResult:
        session = _require_session_id(session_id)
        _require_non_negative_int(now_ms, "invalid_time")
        _require_non_negative_int(scene_generation, "invalid_time")
        delivered: list[DeliveredFriendMessage] = []
        dropped: list[tuple[str, DropReason]] = []
        kept: list[_QueuedEntry] = []
        for entry in self._entries:
            message = entry.message
            if stop_requested:
                dropped.append((message.message_id, DropReason.STOP_IN_PROGRESS))
            elif entry.session_id != session:
                dropped.append((message.message_id, DropReason.SESSION_CHANGED))
            elif is_expired(message.expires_at_ms, now_ms):
                dropped.append((message.message_id, DropReason.EXPIRED))
            elif message.scene_generation != scene_generation:
                dropped.append((message.message_id, DropReason.STALE_SCENE))
            elif len(delivered) < MAX_ITEMS:
                delivered.append(
                    DeliveredFriendMessage(
                        message_id=message.message_id,
                        text=message.text,
                        received_at_ms=message.received_at_ms,
                    )
                )
                self._recent_ids.append(message.message_id)
            else:
                kept.append(entry)
        self._entries = kept
        return TakeResult(delivered=tuple(delivered), dropped=tuple(dropped))

    # {
    #   "責務": "clear: 保留中の発言をすべて捨てる（セッション終了など）",
    #   "処理": "保留を空にし、捨てたIDと理由CLEAREDを返す。届け済みの記録は残す",
    #   "引数": [],
    #   "戻り値": ["tuple[tuple[str, DropReason], ...]: 捨てた発言のIDと理由"]
    # }
    def clear(self) -> tuple[tuple[str, DropReason], ...]:
        dropped = tuple(
            (e.message.message_id, DropReason.CLEARED) for e in self._entries
        )
        self._entries = []
        return dropped
