"""Expert用GUARDED安全Policy Overrideの期限・Scope・確認履歴（Issue #520）。

Issue #518 の SAFETY_TIER_TABLE 契約に基づき、GUARDED 項目だけを
game_id / session_id scope・有効期限・警告確認・記録付きで一時的に変更する。
LOCKED 項目や未分類項目の変更は常に拒否し、期限切れ・時計逆行時は元 Policy へ復帰する。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ai_game_player.safety_tier import (
    SAFETY_TIER_TABLE,
    PolicyAuthority,
    PolicyCondition,
    PolicyOperation,
    SafetyTier,
    SafetyTierError,
)


_ALLOWED_GUARDED_OPERATIONS = frozenset(
    {PolicyOperation.TIGHTEN, PolicyOperation.RELAX, PolicyOperation.DISABLE}
)


# {
#   "責務": "GUARDED安全項目の1件の緩和・変更申請を不変データとして保持する。",
#   "フィールド": {
#     "capability_id": "SAFETY_TIER_TABLE上のID（GUARDEDのみ）",
#     "operation": "tighten / relax / disable のいずれか",
#     "game_id": "適用対象ゲームID（空不可）",
#     "session_id": "適用対象Session ID。Noneはgame_id全体で期限内のみ有効",
#     "expires_at_ms": "失効時刻（ミリ秒）。created_at_msより後であること",
#     "override_value": "変更後の値（disable時はNone可）",
#     "reason": "変更理由（空不可）",
#     "actor": "申請したExpert/Developerの識別子",
#     "created_at_ms": "申請時刻（ミリ秒）",
#     "warning_acknowledged": "危険警告の確認済みフラグ",
#     "expert_confirmed": "Expert明示確認済みフラグ",
#     "recorded_in_profile": "Profile記録済みフラグ",
#     "version": "1以上の単調増加バージョン"
#   }
# }
@dataclass(frozen=True, slots=True)
class GuardedSafetyOverrideEntry:
    capability_id: str
    operation: PolicyOperation
    game_id: str
    session_id: str | None
    expires_at_ms: int
    override_value: Any
    reason: str
    actor: str
    created_at_ms: int
    warning_acknowledged: bool
    expert_confirmed: bool
    recorded_in_profile: bool
    version: int = 1


# {
#   "責務": "GUARDED overrideの適用・拒否・期限切れ・取消の監査記録を保持する。",
#   "フィールド": {
#     "event_type": "guarded_override.applied / rejected / expired / revoked",
#     "capability_id": "対象ID",
#     "game_id": "対象ゲームID",
#     "session_id": "対象Session ID（game全体ならNone）",
#     "operation": "操作種別文字列",
#     "version": "申請バージョン",
#     "actor": "実行者識別子",
#     "reason": "理由",
#     "at_ms": "記録時刻（ミリ秒）",
#     "detail": "補足・拒否コード"
#   }
# }
@dataclass(frozen=True, slots=True)
class OverrideJournalRecord:
    event_type: str
    capability_id: str
    game_id: str
    session_id: str | None
    operation: str
    version: int
    actor: str
    reason: str
    at_ms: int
    detail: str = ""

    # {
    #   "責務": "監査記録をJSONシリアライズしやすい辞書へ変換する。",
    #   "処理": ["各フィールドをキーに持つ新しいdictを返す"],
    #   "引数": [],
    #   "戻り値": {"dict": "Event Journal等へ保存できる辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.event_type,
            "capability_id": self.capability_id,
            "game_id": self.game_id,
            "session_id": self.session_id,
            "operation": self.operation,
            "version": self.version,
            "actor": self.actor,
            "reason": self.reason,
            "at_ms": self.at_ms,
            "detail": self.detail,
        }


# {
#   "責務": "GUARDED安全Policy Overrideを検証・保持・失効復帰・監査記録する。",
#   "フィールド": {
#     "_entries": "(capability_id, game_id, session_id) をキーにした有効なoverride",
#     "_journal": "時系列の監査記録一覧",
#     "_last_now_ms": "時計逆行を検出するための直近時刻"
#   }
# }
class GuardedSafetyOverrideStore:
    # {
    #   "責務": "空のOverrideStoreを初期化する。",
    #   "処理": ["保持辞書・監査ログ・直近時刻を初期化する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def __init__(self) -> None:
        self._entries: dict[
            tuple[str, str, str | None], GuardedSafetyOverrideEntry
        ] = {}
        self._journal: list[OverrideJournalRecord] = []
        self._last_now_ms: int | None = None
        self._capabilities = {
            cap.capability_id: cap for cap in SAFETY_TIER_TABLE.capabilities
        }

    # {
    #   "責務": "記録済みの監査レコード一覧を不変tupleで返す。",
    #   "処理": ["内部リストのtupleスナップショットを返す"],
    #   "引数": [],
    #   "戻り値": {"tuple": "OverrideJournalRecordの列"}
    # }
    def journal_records(self) -> tuple[OverrideJournalRecord, ...]:
        return tuple(self._journal)

    # {
    #   "責務": "GUARDED override申請を厳格に検証して保存し、監査記録を残す。",
    #   "処理": [
    #     "権限・階層・必須条件・scope・期限・versionを検査する",
    #     "違反時はrejectedを監査記録してからSafetyTierErrorを送出する",
    #     "合格時はentryを保存しappliedを監査記録する"
    #   ],
    #   "引数": {
    #     "entry": "申請内容",
    #     "authority": "hostが検証済みの権限",
    #     "now_ms": "現在時刻（ミリ秒）",
    #     "stop_origin_verified": "停止キーの入力出所を検証済みか"
    #   },
    #   "戻り値": {"OverrideJournalRecord": "appliedの監査記録"},
    #   "エラー": {"SafetyTierError": "権限不足・LOCKED・未分類・条件不足・期限不正"}
    # }
    def apply(
        self,
        entry: GuardedSafetyOverrideEntry,
        *,
        authority: PolicyAuthority,
        now_ms: int,
        stop_origin_verified: bool = False,
    ) -> OverrideJournalRecord:
        if authority is not PolicyAuthority.EXPERT:
            self._reject(
                entry,
                now_ms,
                "authority_denied",
                "only EXPERT authority may apply guarded overrides",
            )
        capability = self._capabilities.get(entry.capability_id)
        if capability is None:
            self._reject(
                entry,
                now_ms,
                "unknown_capability",
                f"unclassified capability: {entry.capability_id}",
            )
        if capability.tier is not SafetyTier.GUARDED:
            self._reject(
                entry,
                now_ms,
                "locked_capability"
                if capability.tier is SafetyTier.LOCKED
                else "unsupported_tier",
                f"tier {capability.tier.value} is not eligible for guarded override",
            )
        if entry.operation not in _ALLOWED_GUARDED_OPERATIONS or (
            entry.operation not in capability.operations
        ):
            self._reject(
                entry,
                now_ms,
                "operation_denied",
                f"operation {entry.operation} is not allowed for {entry.capability_id}",
            )
        if (
            PolicyCondition.STOP_ORIGIN_VERIFIED in capability.required_conditions
            and not stop_origin_verified
        ):
            self._reject(
                entry,
                now_ms,
                "condition_missing",
                "stop_origin_verified must be verified by host",
            )
        if not entry.game_id or not entry.game_id.strip():
            self._reject(entry, now_ms, "condition_missing", "game_id is required")
        if not entry.reason or not entry.reason.strip():
            self._reject(entry, now_ms, "condition_missing", "reason is required")
        if not (
            entry.expert_confirmed
            and entry.warning_acknowledged
            and entry.recorded_in_profile
        ):
            self._reject(
                entry,
                now_ms,
                "condition_missing",
                "expert confirmation, risk warning, and profile record are required",
            )
        if entry.expires_at_ms <= now_ms or entry.expires_at_ms <= entry.created_at_ms:
            self._reject(
                entry,
                now_ms,
                "invalid_expiry",
                "expires_at_ms must be after both now_ms and created_at_ms",
            )
        if type(entry.version) is not int or entry.version < 1:
            self._reject(
                entry,
                now_ms,
                "invalid_version",
                "version must be a positive integer",
            )

        key = (entry.capability_id, entry.game_id, entry.session_id)
        existing = self._entries.get(key)
        if existing is not None and entry.version <= existing.version:
            self._reject(
                entry,
                now_ms,
                "stale_version",
                f"version {entry.version} must exceed existing {existing.version}",
            )

        self._entries[key] = entry
        if self._last_now_ms is None or now_ms > self._last_now_ms:
            self._last_now_ms = now_ms
        record = OverrideJournalRecord(
            event_type="guarded_override.applied",
            capability_id=entry.capability_id,
            game_id=entry.game_id,
            session_id=entry.session_id,
            operation=entry.operation.value,
            version=entry.version,
            actor=entry.actor,
            reason=entry.reason,
            at_ms=now_ms,
            detail=f"expires_at_ms={entry.expires_at_ms}",
        )
        self._journal.append(record)
        return record

    # {
    #   "責務": "指定scopeと時刻に有効なoverrideがあればその値を、無ければbase_valueを返す。",
    #   "処理": [
    #     "時計逆行時はfail-closedでbase_valueを返す",
    #     "期限切れoverrideを削除してexpired記録を残す",
    #     "session固有overrideを優先し、無ければgame全体overrideを参照する"
    #   ],
    #   "引数": {
    #     "capability_id": "参照する安全機能ID",
    #     "game_id": "現在のゲームID",
    #     "session_id": "現在のSession ID",
    #     "now_ms": "現在時刻（ミリ秒）",
    #     "base_value": "override無効時に返す元のPolicy値"
    #   },
    #   "戻り値": {"Any": "有効なoverride値またはbase_value"}
    # }
    def resolve_effective(
        self,
        capability_id: str,
        *,
        game_id: str,
        session_id: str | None,
        now_ms: int,
        base_value: Any,
    ) -> Any:
        if self._last_now_ms is not None and now_ms < self._last_now_ms:
            # 時計逆行時は期限判定を信用できないため元Policyへ倒す。
            return base_value
        self._last_now_ms = now_ms
        self._expire_due(now_ms)

        if session_id is not None:
            scoped = self._entries.get((capability_id, game_id, session_id))
            if scoped is not None:
                return scoped.override_value
        game_wide = self._entries.get((capability_id, game_id, None))
        if game_wide is not None:
            return game_wide.override_value
        return base_value

    # {
    #   "責務": "登録済みoverrideを明示的に取り消し、元Policyへ戻す。",
    #   "処理": ["一致するscopeを削除し、revoked監査記録を追加する"],
    #   "引数": {
    #     "capability_id": "対象ID",
    #     "game_id": "対象ゲームID",
    #     "session_id": "対象Session ID（game全体ならNone）",
    #     "actor": "取消実行者",
    #     "reason": "取消理由",
    #     "now_ms": "取消時刻（ミリ秒）"
    #   },
    #   "戻り値": {"bool": "削除できたら真、存在しなければ偽"}
    # }
    def revoke(
        self,
        capability_id: str,
        *,
        game_id: str,
        session_id: str | None = None,
        actor: str,
        reason: str,
        now_ms: int,
    ) -> bool:
        key = (capability_id, game_id, session_id)
        entry = self._entries.pop(key, None)
        if entry is None:
            return False
        self._journal.append(
            OverrideJournalRecord(
                event_type="guarded_override.revoked",
                capability_id=capability_id,
                game_id=game_id,
                session_id=session_id,
                operation=entry.operation.value,
                version=entry.version,
                actor=actor,
                reason=reason,
                at_ms=now_ms,
                detail="rollback",
            )
        )
        return True

    # {
    #   "責務": "期限切れになったoverrideを削除しexpired監査記録を残す。",
    #   "処理": ["now_ms以上のexpires_at_msでない項目だけを走査して削除する"],
    #   "引数": {"now_ms": "現在時刻（ミリ秒）"},
    #   "戻り値": []
    # }
    def _expire_due(self, now_ms: int) -> None:
        expired_keys = [
            key for key, entry in self._entries.items() if now_ms >= entry.expires_at_ms
        ]
        for key in expired_keys:
            entry = self._entries.pop(key)
            self._journal.append(
                OverrideJournalRecord(
                    event_type="guarded_override.expired",
                    capability_id=entry.capability_id,
                    game_id=entry.game_id,
                    session_id=entry.session_id,
                    operation=entry.operation.value,
                    version=entry.version,
                    actor=entry.actor,
                    reason=entry.reason,
                    at_ms=now_ms,
                    detail=f"expired_at_ms={entry.expires_at_ms}",
                )
            )

    # {
    #   "責務": "拒否記録を監査ログへ残してSafetyTierErrorを送出する。",
    #   "処理": ["rejectedレコードを追加する", "SafetyTierErrorを送出する"],
    #   "引数": {"entry": "拒否された申請", "now_ms": "時刻", "code": "エラーコード", "message": "理由"},
    #   "戻り値": [],
    #   "エラー": {"SafetyTierError": "常に送出"}
    # }
    def _reject(
        self,
        entry: GuardedSafetyOverrideEntry,
        now_ms: int,
        code: str,
        message: str,
    ) -> None:
        op_value = (
            entry.operation.value
            if isinstance(entry.operation, PolicyOperation)
            else str(entry.operation)
        )
        self._journal.append(
            OverrideJournalRecord(
                event_type="guarded_override.rejected",
                capability_id=entry.capability_id,
                game_id=entry.game_id,
                session_id=entry.session_id,
                operation=op_value,
                version=entry.version,
                actor=entry.actor,
                reason=entry.reason,
                at_ms=now_ms,
                detail=code,
            )
        )
        raise SafetyTierError(code, message)
