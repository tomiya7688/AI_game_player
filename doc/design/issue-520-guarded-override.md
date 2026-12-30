# Issue #520: Expert用GUARDED Policy Overrideの期限・Scope・確認履歴

- Spec-Status: READY
- Depends-On: #518（`safety_tier.py` の分類表と契約、マージ済み）
- Decision-Gaps: なし（`Executor` 境界での強制は #519、UI 表示は #521 が担当）
- Parent: #434
- Last-Checked: 2026-12-30

## 要約

- 目的: `SAFETY_TIER_TABLE` で `GUARDED` に分類された項目だけを、Expert 権限・対象 game/session・有効期限・警告確認・監査記録付きで一時的に緩和・変更できる仕組みを提供します。
- 状態: 契約とテストを実装済みです。`LOCKED`・未分類項目は常に拒否し、期限切れ・時計逆行時は元 Policy 値へ復帰します。

## 成果物

| ファイル | 内容 |
|---|---|
| [guarded_safety_override.py](../../src/ai_game_player/guarded_safety_override.py) | `GuardedSafetyOverrideEntry`、`OverrideJournalRecord`、`GuardedSafetyOverrideStore` |
| [test_guarded_safety_override.py](../../tests/test_guarded_safety_override.py) | 拒否・scope 分離・期限復帰・時計逆行・version・rollback の単体テスト |

## 設計の要点

1. **LOCKED 拒否・未分類拒否**: `EXPERT` 権限であっても `LOCKED` または分類表にない ID は `SafetyTierError` で拒否し、`guarded_override.rejected` を記録します。
2. **必須条件の検査**: 警告確認・Expert 確認・Profile 記録・`game_id`・理由・有効期限・正の version を検査します。`guard.stop_hotkey_key` は `stop_origin_verified=True` も必須です。
3. **Scope 分離**: `(capability_id, game_id, session_id)` をキーとし、別 game・別 session へ漏れません。`session_id=None` は `game_id` 全体のフォールバックとして扱います。
4. **期限復帰・fail-closed**: `now_ms >= expires_at_ms` で自動失効し `guarded_override.expired` を記録して `base_value` へ戻ります。時計が逆行したときも fail-closed で `base_value` を返します。
5. **Rollback**: `revoke()` で明示的に取り消し、`guarded_override.revoked` を記録して `base_value` へ戻します。

## 範囲外

- 実際の `ActionExecutor` / `SafetyGuard` 境界への強制接続（#519）。
- UI での Kernel 常時 ACTIVE / Guarded 緩和状態の表示（#521）。
