# Issue #577: PlayerDefinition 構成スキーマと Store / Import / Export

- Spec-Status: READY
- Depends-On: なし（#431 の最初の独立成果物）
- Decision-Gaps: なし（大容量モデル重みやTemplate/Instance管理は #433 の責務）
- Parent: #431
- Last-Checked: 2026-12-30

## 要約

- 目的: Misk・最小カスタム Player・学習済みカスタム Player を同一の汎用スキーマ（`PlayerDefinition` v1）で表し、安全な Store / Import / Export を提供します。
- 状態: スキーマ・参照検査・Store・単体テストを実装済みです。

## 成果物

| ファイル | 内容 |
|---|---|
| [player_definition.py](../../src/ai_game_player/player_definition.py) | `PlayerDefinition`、`PlayerDefinitionError`、`validate_player_references`、`export_player_definition_json`、`import_player_definition_json`、`PlayerDefinitionStore` |
| [test_player_definition.py](../../tests/test_player_definition.py) | roundtrip・未導入参照拒否・秘密/コード拒否・安全固定・Store ファイル保存の単体テスト |

## 設計の要点

1. **汎用スキーマ（Misk 固有分岐なし）**: `misk` / `custom-minimal` / `custom-learned` を同じデータ構造で扱います。
2. **安全 Core 固定**: `safety_core_mode` は `"locked"` のみ許可し、カスタム Player でも変更できません。
3. **参照のみ・非秘密・非実行コード**: モデル重みや未検証アセットを埋めず ID 参照だけを保持し、秘密キー名・実行コード断片・重複 JSON キー・未知 field・古い version を拒否します。
