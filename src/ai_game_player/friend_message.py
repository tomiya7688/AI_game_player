"""友達の発言・Playerへの提案・Playerの採否・ホスト制御の版付き型とTTL契約（Issue #536）。

このモジュールは純粋なデータ契約だけを持つ。Goal・TaskQueue・停止機構・Chat入力を
変更しない。Chat由来の発言から作れるのは提案（PlayerGoalOffer）までで、ホスト制御
（HostControlIntent）は作れない。設計は doc/design/issue-536-friend-message.md を参照。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

# {
#   "責務": "SCHEMA_VERSION: この契約の版識別子を保持する",
#   "処理": "型の版を文字列として固定し、保存や比較に使う",
#   "引数": [],
#   "戻り値": []
# }
SCHEMA_VERSION = "friend_message/v1"

# 発言・要約・項目数・未処理件数の上限（設計書の表と一致させる）。
MAX_TEXT_CHARS = 500
MAX_SUMMARY_CHARS = 200
MAX_ITEMS = 8
MAX_PENDING_OFFERS = 16

# TTLの下限・上限（ミリ秒）。
MIN_MESSAGE_TTL_MS = 1_000
MAX_MESSAGE_TTL_MS = 600_000
MIN_OFFER_TTL_MS = 1_000
MAX_OFFER_TTL_MS = 3_600_000
MIN_HOST_TTL_MS = 1_000
MAX_HOST_TTL_MS = 60_000


# {
#   "責務": "FriendMessageError: 契約違反を機械可読な理由つきで表す",
#   "フィールド": "reason: 拒否理由の識別子（例: untrusted_provenance、expired）",
#   "処理": "ValueErrorを継承し、理由を属性へ保持する"
# }
class FriendMessageError(ValueError):
    # {
    #   責務: [__init__: 拒否理由を例外へ設定する]
    #   処理: [reasonを属性に保持し、同じ文字列をメッセージにする]
    #   引数: [reason: 拒否理由の識別子]
    #   戻り値: []
    # }
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


# {
#   "責務": "Provenance: 入力の出所を表す。Chat以外の出所は友達の発言にならない",
#   "フィールド": "FRIEND_CHAT, GAME_TEXT, HOST_UI, PLAYER_INTERNAL の列挙値",
#   "処理": "列挙値として出所を固定する"
# }
class Provenance(str, Enum):
    FRIEND_CHAT = "FRIEND_CHAT"
    GAME_TEXT = "GAME_TEXT"
    HOST_UI = "HOST_UI"
    PLAYER_INTERNAL = "PLAYER_INTERNAL"


# {
#   "責務": "OfferKind: Playerへの提案の種類を表す。制御・課題・問い合わせを1つの型に混ぜない",
#   "フィールド": "PLAY_STOP_PROPOSAL, TASK_PROPOSAL, QUERY_RESPONSE の列挙値",
#   "処理": "列挙値として提案の種類を固定する"
# }
class OfferKind(str, Enum):
    PLAY_STOP_PROPOSAL = "PLAY_STOP_PROPOSAL"
    TASK_PROPOSAL = "TASK_PROPOSAL"
    QUERY_RESPONSE = "QUERY_RESPONSE"


# {
#   "責務": "StopTiming: 停止提案の停止タイミングを表す。差を失わず#438へ渡すため",
#   "フィールド": "NOW, SAFE_BOUNDARY, AFTER_ACTION, AFTER_TASK, AFTER_CONDITION の列挙値",
#   "処理": "列挙値として停止タイミングを固定する"
# }
class StopTiming(str, Enum):
    NOW = "NOW"
    SAFE_BOUNDARY = "SAFE_BOUNDARY"
    AFTER_ACTION = "AFTER_ACTION"
    AFTER_TASK = "AFTER_TASK"
    AFTER_CONDITION = "AFTER_CONDITION"


# {
#   "責務": "Decision: Playerが提案に与える採否の結果を表す",
#   "フィールド": "ACCEPT, DECLINE, DEFER, CLARIFY の列挙値",
#   "処理": "列挙値として採否の種類を固定する"
# }
class Decision(str, Enum):
    ACCEPT = "ACCEPT"
    DECLINE = "DECLINE"
    DEFER = "DEFER"
    CLARIFY = "CLARIFY"


# {
#   "責務": "Authority: 提案が持つ権限の種類を表す。友達の提案は常にNONE",
#   "フィールド": "NONE の列挙値（友達の提案は権限を持たない）",
#   "処理": "列挙値として権限を固定し、提案に別の権限が入ることを防ぐ"
# }
class Authority(str, Enum):
    NONE = "NONE"


# {
#   "責務": "HostKind: ホストが行う制御の種類を表す",
#   "フィールド": "PAUSE, RESUME, STOP_NOW の列挙値",
#   "処理": "列挙値として制御の種類を固定する"
# }
class HostKind(str, Enum):
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    STOP_NOW = "STOP_NOW"


# {
#   "責務": "HostOrigin: ホスト制御の発生元。Chatや画面文字列は含めない",
#   "フィールド": "HOST_UI, HOST_HOTKEY, EMERGENCY_BUTTON の列挙値（Chatや画面文字列は含めない）",
#   "処理": "列挙値として発生元を固定する"
# }
class HostOrigin(str, Enum):
    HOST_UI = "HOST_UI"
    HOST_HOTKEY = "HOST_HOTKEY"
    EMERGENCY_BUTTON = "EMERGENCY_BUTTON"


# {
#   "責務": "_require_enum: 値が指定の列挙型の要素であることを検査する",
#   "処理": "isinstanceで厳密に判定し、文字列からの暗黙変換を行わない",
#   "引数": "value: 検査する値, enum_cls: 期待する列挙型, reason: 失敗時の理由",
#   "戻り値": "列挙値"
# }
def _require_enum(value: object, enum_cls: type[Enum], reason: str) -> Enum:
    if not isinstance(value, enum_cls):
        raise FriendMessageError(reason)
    return value


# {
#   "責務": "_require_text: 空でない文字列を長さの上限つきで検査する",
#   "処理": "型と空白のみでないことと文字数を確認する",
#   "引数": "value: 検査する値, max_chars: 最大文字数",
#   "戻り値": "str: 検査済みの文字列"
# }
def _require_text(value: object, max_chars: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_chars:
        raise FriendMessageError("invalid_text")
    return value


# {
#   "責務": "_require_int: 整数を範囲つきで検査する（bool は整数として扱わない）",
#   "処理": "型と下限・上限を確認し、違反は指定の理由で拒否する",
#   "引数": "value: 検査する値, low: 下限, high: 上限, reason: 失敗時の理由",
#   "戻り値": "int: 検査済みの整数"
# }
def _require_int(value: object, low: int, high: int, reason: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FriendMessageError(reason)
    if value < low or value > high:
        raise FriendMessageError(reason)
    return value


# {
#   "責務": "_require_time: 単調時刻（0以上の整数ミリ秒）を検査する",
#   "処理": "型と0以上であることを確認する",
#   "引数": "value: 検査する時刻",
#   "戻り値": "int: 検査済みの時刻"
# }
def _require_time(value: object) -> int:
    return _require_int(value, 0, 2**62, "invalid_time")


# {
#   "責務": "_require_items: 文字列の項目列を件数・空・重複つきで検査する",
#   "処理": "tuple化し、件数上限・各項目の文字列検査・重複なしを確認する",
#   "引数": "value: 検査する項目列, max_chars: 各項目の最大文字数, reason: 型違反時の理由, unique: 重複を禁止するか",
#   "戻り値": "tuple[str, ...]: 検査済みの項目列"
# }
def _require_items(
    value: object, max_chars: int, reason: str, unique: bool
) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise FriendMessageError(reason)
    items = tuple(value)
    if len(items) > MAX_ITEMS:
        raise FriendMessageError("too_many_items")
    for item in items:
        _require_text(item, max_chars)
    if unique and len(set(items)) != len(items):
        raise FriendMessageError(reason)
    return items


# {
#   "責務": "FriendMessage: 認証済みの友達のChat発言を表す。発言そのものは命令ではない",
#   "フィールド": "message_id: 発言ID, text: 発言本文, provenance: 出所（FRIEND_CHATのみ）, authenticated: 認証済みか, received_at_ms: 受信時刻, ttl_ms: 有効期間, scene_generation: 受信時の場面世代",
#   "処理": "出所・認証・文字数・TTLを検査し、違反は作らない"
# }
@dataclass(frozen=True, slots=True)
class FriendMessage:
    message_id: str
    text: str
    provenance: Provenance
    authenticated: bool
    received_at_ms: int
    ttl_ms: int
    scene_generation: int
    schema_version: str = SCHEMA_VERSION

    # {
    #   責務: [__post_init__: 生成直後に全フィールドを検査する]
    #   処理: [出所・認証・本文・時刻・TTL・場面世代を順に検査する]
    #   引数: []
    #   戻り値: []
    # }
    def __post_init__(self) -> None:
        _require_text(self.message_id, MAX_SUMMARY_CHARS)
        _require_text(self.text, MAX_TEXT_CHARS)
        if self.provenance is not Provenance.FRIEND_CHAT:
            raise FriendMessageError("untrusted_provenance")
        if self.authenticated is not True:
            raise FriendMessageError("unauthenticated")
        _require_time(self.received_at_ms)
        _require_int(self.ttl_ms, MIN_MESSAGE_TTL_MS, MAX_MESSAGE_TTL_MS, "invalid_ttl")
        _require_int(self.scene_generation, 0, 2**62, "invalid_time")
        if self.schema_version != SCHEMA_VERSION:
            raise FriendMessageError("invalid_schema")

    # {
    #   責務: [expires_at_ms: 発言の失効時刻を返す]
    #   処理: [受信時刻と有効期間を足す]
    #   引数: []
    #   戻り値: [int: 失効時刻（ミリ秒）]
    # }
    @property
    def expires_at_ms(self) -> int:
        return self.received_at_ms + self.ttl_ms


# {
#   "責務": "PlayerGoalOffer: 友達の発言から作られた、Playerへの提案を表す。権限は持たない",
#   "フィールド": "offer_id: 提案ID, source_message_id: 元の発言ID, offer_kind: 提案の種類, summary: 要約, target_refs: 対象参照, constraints: 制約, stop_timing: 停止提案のタイミング, confidence: 解釈の確信度, created_at_ms: 作成時刻, expires_at_ms: 失効時刻, scene_generation: 作成時の場面世代, provenance: 出所（FRIEND_CHATのみ）, authority: 権限（NONEのみ）",
#   "処理": "提案の種類ごとの必須項目と権限の無さを検査する"
# }
@dataclass(frozen=True, slots=True)
class PlayerGoalOffer:
    offer_id: str
    source_message_id: str
    offer_kind: OfferKind
    summary: str
    target_refs: tuple[str, ...]
    constraints: tuple[str, ...]
    stop_timing: StopTiming | None
    confidence: float
    created_at_ms: int
    expires_at_ms: int
    scene_generation: int
    provenance: Provenance = Provenance.FRIEND_CHAT
    authority: Authority = Authority.NONE
    schema_version: str = SCHEMA_VERSION

    # {
    #   責務: [__post_init__: 提案の全フィールドを検査し、権限の無さを保証する]
    #   処理: [項目をtupleにし、種類ごとの停止タイミング規則とTTLを確認する]
    #   引数: []
    #   戻り値: []
    # }
    def __post_init__(self) -> None:
        _require_text(self.offer_id, MAX_SUMMARY_CHARS)
        _require_text(self.source_message_id, MAX_SUMMARY_CHARS)
        _require_enum(self.offer_kind, OfferKind, "invalid_decision")
        _require_text(self.summary, MAX_SUMMARY_CHARS)
        object.__setattr__(
            self,
            "target_refs",
            _require_items(self.target_refs, MAX_TEXT_CHARS, "invalid_target", True),
        )
        object.__setattr__(
            self,
            "constraints",
            _require_items(self.constraints, MAX_SUMMARY_CHARS, "invalid_text", False),
        )
        if self.offer_kind is OfferKind.PLAY_STOP_PROPOSAL:
            _require_enum(self.stop_timing, StopTiming, "invalid_timing")
        elif self.stop_timing is not None:
            raise FriendMessageError("invalid_timing")
        if isinstance(self.confidence, bool) or not isinstance(
            self.confidence, (int, float)
        ):
            raise FriendMessageError("invalid_confidence")
        if not 0 <= self.confidence <= 1 or not math.isfinite(self.confidence):
            raise FriendMessageError("invalid_confidence")
        _require_time(self.created_at_ms)
        _require_time(self.expires_at_ms)
        ttl = self.expires_at_ms - self.created_at_ms
        _require_int(ttl, MIN_OFFER_TTL_MS, MAX_OFFER_TTL_MS, "invalid_ttl")
        _require_int(self.scene_generation, 0, 2**62, "invalid_time")
        if self.provenance is not Provenance.FRIEND_CHAT:
            raise FriendMessageError("untrusted_provenance")
        if self.authority is not Authority.NONE:
            raise FriendMessageError("invalid_decision")
        if self.schema_version != SCHEMA_VERSION:
            raise FriendMessageError("invalid_schema")


# {
#   "責務": "PlayerDisposition: Playerが提案に与えた採否を表す。Playerだけが作る",
#   "フィールド": "offer_id: 対象の提案ID, decision: 採否, decided_at_ms: 判断時刻, defer_until_ms: 保留の期限（DEFERのみ）",
#   "処理": "採否ごとに保留期限の有無を検査する"
# }
@dataclass(frozen=True, slots=True)
class PlayerDisposition:
    offer_id: str
    decision: Decision
    decided_at_ms: int
    defer_until_ms: int | None
    schema_version: str = SCHEMA_VERSION

    # {
    #   責務: [__post_init__: 採否と保留期限の組み合わせを検査する]
    #   処理: [DEFERだけ保留期限を必須とし、他の採否では保留期限を禁止する]
    #   引数: []
    #   戻り値: []
    # }
    def __post_init__(self) -> None:
        _require_text(self.offer_id, MAX_SUMMARY_CHARS)
        _require_enum(self.decision, Decision, "invalid_decision")
        _require_time(self.decided_at_ms)
        if self.decision is Decision.DEFER:
            if self.defer_until_ms is None:
                raise FriendMessageError("invalid_decision")
            _require_time(self.defer_until_ms)
            if self.defer_until_ms <= self.decided_at_ms:
                raise FriendMessageError("invalid_decision")
        elif self.defer_until_ms is not None:
            raise FriendMessageError("invalid_decision")
        if self.schema_version != SCHEMA_VERSION:
            raise FriendMessageError("invalid_schema")


# {
#   "責務": "HostControlIntent: ホストのUI・ホットキー・緊急停止から出る制御を表す。友達の発言からは作れない",
#   "フィールド": "intent_id: 制御ID, kind: 制御の種類, origin: 発生元（ホストの操作のみ）, issued_at_ms: 発行時刻, ttl_ms: 有効期間",
#   "処理": "発生元がホスト操作の列挙に含まれることと、TTLの範囲を検査する"
# }
@dataclass(frozen=True, slots=True)
class HostControlIntent:
    intent_id: str
    kind: HostKind
    origin: HostOrigin
    issued_at_ms: int
    ttl_ms: int
    schema_version: str = SCHEMA_VERSION

    # {
    #   責務: [__post_init__: 発生元・種類・時刻・TTLを検査する]
    #   処理: [Chatや画面文字列などホスト以外の出所を拒否し、TTLの範囲を確認する]
    #   引数: []
    #   戻り値: []
    # }
    def __post_init__(self) -> None:
        _require_text(self.intent_id, MAX_SUMMARY_CHARS)
        if isinstance(self.origin, Provenance) or not isinstance(
            self.origin, HostOrigin
        ):
            raise FriendMessageError("untrusted_provenance")
        _require_enum(self.kind, HostKind, "invalid_decision")
        _require_time(self.issued_at_ms)
        _require_int(self.ttl_ms, MIN_HOST_TTL_MS, MAX_HOST_TTL_MS, "invalid_ttl")
        if self.schema_version != SCHEMA_VERSION:
            raise FriendMessageError("invalid_schema")


# {
#   "責務": "offer_from_friend_message: 認証済みの発言から、期限と場面が有効な提案を1件作る",
#   "処理": "発言の失効・場面世代・停止タイミングの規則を確認し、Playerへの提案だけを作る。ホスト制御は作らない",
#   "引数": "message: 元の友達の発言, offer_id: 新しい提案ID, offer_kind: 提案の種類, summary: 要約, target_refs: 対象参照, constraints: 制約, stop_timing: 停止タイミング（停止提案のみ）, confidence: 確信度, now_ms: 現在の単調時刻, ttl_ms: 提案の有効期間, scene_generation: 現在の場面世代",
#   "戻り値": "PlayerGoalOffer: 権限を持たない提案"
# }
def offer_from_friend_message(
    message: FriendMessage,
    *,
    offer_id: str,
    offer_kind: OfferKind,
    summary: str,
    target_refs: tuple[str, ...] | list[str] = (),
    constraints: tuple[str, ...] | list[str] = (),
    stop_timing: StopTiming | None = None,
    confidence: float,
    now_ms: int,
    ttl_ms: int,
    scene_generation: int,
) -> PlayerGoalOffer:
    _require_time(now_ms)
    _require_int(ttl_ms, MIN_OFFER_TTL_MS, MAX_OFFER_TTL_MS, "invalid_ttl")
    if now_ms >= message.expires_at_ms:
        raise FriendMessageError("expired")
    if scene_generation != message.scene_generation:
        raise FriendMessageError("stale_scene")
    return PlayerGoalOffer(
        offer_id=offer_id,
        source_message_id=message.message_id,
        offer_kind=offer_kind,
        summary=summary,
        target_refs=target_refs,
        constraints=constraints,
        stop_timing=stop_timing,
        confidence=confidence,
        created_at_ms=now_ms,
        expires_at_ms=now_ms + ttl_ms,
        scene_generation=scene_generation,
    )


# {
#   "責務": "check_disposition: Playerの採否が現在の提案に対して有効か検査する",
#   "処理": "提案IDの一致・期限・場面世代・保留期限を確認し、問題がなければ採否をそのまま返す。提案や目標は変更しない",
#   "引数": "offer: 対象の提案, disposition: Playerの採否, now_ms: 現在の単調時刻, current_scene_generation: 現在の場面世代",
#   "戻り値": "PlayerDisposition: 検査済みの採否"
# }
def check_disposition(
    offer: PlayerGoalOffer,
    disposition: PlayerDisposition,
    *,
    now_ms: int,
    current_scene_generation: int,
) -> PlayerDisposition:
    if disposition.offer_id != offer.offer_id:
        raise FriendMessageError("unknown_offer")
    _require_time(now_ms)
    _require_int(current_scene_generation, 0, 2**62, "invalid_time")
    if is_expired(offer.expires_at_ms, now_ms):
        raise FriendMessageError("expired")
    if current_scene_generation != offer.scene_generation:
        raise FriendMessageError("stale_scene")
    if (
        disposition.decision is Decision.DEFER
        and disposition.defer_until_ms is not None
    ):
        if disposition.defer_until_ms > offer.expires_at_ms:
            raise FriendMessageError("invalid_decision")
    return disposition


# {
#   "責務": "is_expired: 時刻が失効時刻に達しているかを判定する",
#   "処理": "現在時刻が失効時刻以上なら期限切れとする（ちょうどの時刻も期限切れ）",
#   "引数": "expires_at_ms: 失効時刻, now_ms: 現在時刻",
#   "戻り値": "bool: 期限切れならTrue"
# }
def is_expired(expires_at_ms: int, now_ms: int) -> bool:
    return now_ms >= expires_at_ms


# {
#   "責務": "check_pending_limit: 未処理の提案の件数が上限以内か検査する",
#   "処理": "件数が上限を超えたら拒否する。古い提案を黙って捨てない",
#   "引数": "pending_count: 未処理の提案の件数",
#   "戻り値": []
# }
def check_pending_limit(pending_count: int) -> None:
    _require_int(pending_count, 0, 2**31, "too_many_pending")
    if pending_count > MAX_PENDING_OFFERS:
        raise FriendMessageError("too_many_pending")
