# Issue #581: Validated FlowSnapshot Execution Adapter

- Spec-Status: READY
- Depends-On: #580（`FlowProfile`・`FlowSnapshot`、マージ済み）
- Decision-Gaps: なし（#235 Plugin Isolation との統合や #153 Replay 画面配線は後続）
- Parent: #432
- Last-Checked: 2026-12-30

## 要約

- 目的: 検査済みの `FlowSnapshot` を Session 境界で一度だけ固定し、毎ステップ graph を再構築せずに実行する Adapter を提供します。
- 状態: Adapter と単体テストを実装済みです。`core.safety` / `core.execution` は `failure_policy="skip"` でも失敗時に必ず `safe_stop` とします。

## 成果物

| ファイル | 内容 |
|---|---|
| [flow_snapshot_adapter.py](../../src/ai_game_player/flow_snapshot_adapter.py) | `FlowNodeTrace`、`FlowExecutionTrace`、`FlowSnapshotExecutionAdapter` |
| [test_flow_snapshot_adapter.py](../../tests/test_flow_snapshot_adapter.py) | 順序実行・optional skip/timeout・safety safe_stop・identity 不一致拒否の単体テスト |

## 設計の要点

1. **起動前の整合検査**: `snapshot` と `profile` の `profile_id` / `version` / node 集合が一致しない場合は `ValueError` で拒否します。
2. **Safety stage の不変保護**: `core.safety` / `core.execution` は例外・timeout・handler 欠落のいずれでも `safe_stop` で停止し、後続 node を実行しません。
3. **Optional node の有界 fallback**: 非 Safety node で `failure_policy == "skip"` の場合、例外・timeout・handler 欠落時に payload を保持して `skipped` を記録し、本流を継続します。
4. **Replay 比較用トレース**: `to_summary_dict()` で `profile_id`・`version`・`digest`・各 node の状態と所要時間を出力します。
