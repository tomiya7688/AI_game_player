"""GuardedSafetyOverrideStore の権限・scope・期限復帰・rollback の単体テスト。"""

from __future__ import annotations

import unittest

from ai_game_player.guarded_safety_override import (
    GuardedSafetyOverrideEntry,
    GuardedSafetyOverrideStore,
)
from ai_game_player.safety_tier import (
    PolicyAuthority,
    PolicyOperation,
    SafetyTierError,
)


# {
#   "責務": "試験用の有効なGUARDED override申請を作る。",
#   "処理": ["既定値と上書き引数でGuardedSafetyOverrideEntryを返す"],
#   "引数": {"overrides": "変更するフィールド"},
#   "戻り値": {"GuardedSafetyOverrideEntry": "試験用の申請"}
# }
def _entry(**overrides) -> GuardedSafetyOverrideEntry:
    defaults = {
        "capability_id": "guard.rate_limit",
        "operation": PolicyOperation.RELAX,
        "game_id": "game-2048",
        "session_id": "sess-1",
        "expires_at_ms": 10_000,
        "override_value": 10,
        "reason": "stress benchmark",
        "actor": "dev-expert",
        "created_at_ms": 1_000,
        "warning_acknowledged": True,
        "expert_confirmed": True,
        "recorded_in_profile": True,
        "version": 1,
    }
    defaults.update(overrides)
    return GuardedSafetyOverrideEntry(**defaults)


# {
#   "責務": "GUARDED overrideの拒否・漏れ防止・期限復帰・rollbackを検証する。",
#   "フィールド": {}
# }
class GuardedSafetyOverrideStoreTest(unittest.TestCase):
    # {
    #   "責務": "LOCKED項目と未分類項目がExpert権限でも拒否されることを確かめる。",
    #   "処理": ["LOCKEDと未分類IDを申請しSafetyTierErrorとrejected記録を検証する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_locked_and_unknown_capabilities_are_rejected(self) -> None:
        store = GuardedSafetyOverrideStore()
        for cap_id, code in (
            ("kernel.emergency_stop", "locked_capability"),
            ("kernel.target_boundary", "locked_capability"),
            ("unknown.custom_guard", "unknown_capability"),
        ):
            with self.subTest(cap_id=cap_id):
                with self.assertRaises(SafetyTierError) as ctx:
                    store.apply(
                        _entry(capability_id=cap_id),
                        authority=PolicyAuthority.EXPERT,
                        now_ms=1_000,
                    )
                self.assertEqual(ctx.exception.code, code)
        self.assertEqual(
            [r.event_type for r in store.journal_records()],
            ["guarded_override.rejected"] * 3,
        )

    # {
    #   "責務": "EXPERT未満の権限・必須条件不足・stop_origin未確認が拒否されることを確かめる。",
    #   "処理": ["USER権限・警告未確認・stop_hotkey_key未検証をそれぞれ申請する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_authority_and_conditions_are_enforced(self) -> None:
        store = GuardedSafetyOverrideStore()
        with self.assertRaises(SafetyTierError) as ctx:
            store.apply(_entry(), authority=PolicyAuthority.USER, now_ms=1_000)
        self.assertEqual(ctx.exception.code, "authority_denied")

        with self.assertRaises(SafetyTierError) as ctx:
            store.apply(
                _entry(warning_acknowledged=False),
                authority=PolicyAuthority.EXPERT,
                now_ms=1_000,
            )
        self.assertEqual(ctx.exception.code, "condition_missing")

        with self.assertRaises(SafetyTierError) as ctx:
            store.apply(
                _entry(capability_id="guard.stop_hotkey_key"),
                authority=PolicyAuthority.EXPERT,
                now_ms=1_000,
                stop_origin_verified=False,
            )
        self.assertEqual(ctx.exception.code, "condition_missing")

    # {
    #   "責務": "別game・別sessionへの漏れ防止と、期限切れ時の元Policy復帰を確かめる。",
    #   "処理": ["適用後に対象内・別game・別session・期限切れ・時計逆行を順に評価する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_scope_isolation_expiry_and_clock_regression(self) -> None:
        store = GuardedSafetyOverrideStore()
        applied = store.apply(_entry(), authority=PolicyAuthority.EXPERT, now_ms=1_000)
        self.assertEqual(applied.event_type, "guarded_override.applied")

        self.assertEqual(
            store.resolve_effective(
                "guard.rate_limit",
                game_id="game-2048",
                session_id="sess-1",
                now_ms=2_000,
                base_value=3,
            ),
            10,
        )
        # 別game・別sessionへは漏れない。
        self.assertEqual(
            store.resolve_effective(
                "guard.rate_limit",
                game_id="other-game",
                session_id="sess-1",
                now_ms=2_000,
                base_value=3,
            ),
            3,
        )
        self.assertEqual(
            store.resolve_effective(
                "guard.rate_limit",
                game_id="game-2048",
                session_id="sess-2",
                now_ms=2_000,
                base_value=3,
            ),
            3,
        )
        # 時計逆行時はfail-closedで元Policyへ倒す。
        self.assertEqual(
            store.resolve_effective(
                "guard.rate_limit",
                game_id="game-2048",
                session_id="sess-1",
                now_ms=1_500,
                base_value=3,
            ),
            3,
        )
        # 期限切れで元Policyへ復帰し、expiredが記録される。
        self.assertEqual(
            store.resolve_effective(
                "guard.rate_limit",
                game_id="game-2048",
                session_id="sess-1",
                now_ms=10_000,
                base_value=3,
            ),
            3,
        )
        self.assertEqual(
            store.journal_records()[-1].event_type, "guarded_override.expired"
        )

    # {
    #   "責務": "明示rollbackと古いversionの拒否を確かめる。",
    #   "処理": ["version=1を適用後にversion=1を拒否し、revokeで元Policyへ戻ることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stale_version_rejected_and_revoke_rolls_back(self) -> None:
        store = GuardedSafetyOverrideStore()
        store.apply(_entry(version=1), authority=PolicyAuthority.EXPERT, now_ms=1_000)
        with self.assertRaises(SafetyTierError) as ctx:
            store.apply(
                _entry(version=1), authority=PolicyAuthority.EXPERT, now_ms=1_100
            )
        self.assertEqual(ctx.exception.code, "stale_version")

        self.assertTrue(
            store.revoke(
                "guard.rate_limit",
                game_id="game-2048",
                session_id="sess-1",
                actor="dev-expert",
                reason="manual rollback",
                now_ms=1_200,
            )
        )
        self.assertEqual(
            store.resolve_effective(
                "guard.rate_limit",
                game_id="game-2048",
                session_id="sess-1",
                now_ms=1_300,
                base_value=3,
            ),
            3,
        )
        self.assertEqual(
            store.journal_records()[-1].event_type, "guarded_override.revoked"
        )


if __name__ == "__main__":
    unittest.main()
