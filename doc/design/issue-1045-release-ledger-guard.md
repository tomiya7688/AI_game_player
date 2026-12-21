# Issue #1045 `_release_ledger` の台帳値の不正で例外を外へ出さない

- Spec-Status: READY
- Depends-On: #952（`_note_suppressed`）
- Decision-Gaps: なし（扱いは本書で決定）
- Parent: #1045

## 要約

- 目的: 台帳の値が不正でも `_release_ledger` が例外を外へ出さず、arm・再武装・起動時解放を止めないようにする。
- 状態: 実装中（ブランチ `claude/issue-1045-release-ledger-guard`、未push）。
- 最終確認日: 2026-12-20
- 関連: `doc/design/issue-952-fail-safe-diagnostics.md`

## 現状調査

- `src/ai_game_player/fail_safe_runtime.py` の `_release_ledger` は `ledger.snapshot()` だけを try で守っている。
- その後の `snapshot.get(...)`、`int(snapshot.get("target_handle", 0))`、`dict(...)` は守られていない。
- `target_handle` が `"abc"` なら `ValueError`、snapshot が dict でなければ `AttributeError` が外へ出る。
- 解放処理 `_release_key_os` と `_release_mouse_os` の例外も外へ出る。
- 呼び出し元は5箇所ある。
  - 起動時解放: `FailSafeRuntime.__init__`（`release_all=True`）。
  - 再武装: `_arm_locked`（`release_all=True`、直後に `_release_inputs`）。
  - 外部 watchdog: `run_external_watchdog` の3箇所（lease 不読、停止理由あり、通常周期）。
- どの呼び出し元も `_release_ledger` を try で包んでいない。

## 問題

- 台帳の値が壊れていると、例外が呼び出し元へ伝わり、arm・再武装・起動時解放・watchdog 監視が止まる。
- 入力を解放するための関数が、解放の途中で落ちると、残りの入力が押されたままになる。

## 目標

- `_release_ledger` は例外を外へ出さない。
- 台帳全体が読めない、または dict でない場合は、診断を残して何も解放せず戻る（#952 と同じ扱い）。
- 個別の値が不正な場合は、診断を残して既定値で続ける（`target_handle` は 0）。
- 不正な held エントリは、黙って捨てずに診断へ残す。
- 解放処理が例外を出したら、診断を残して次のエントリへ進む。

## 採用案と代替案

採用案は、既存の `_note_suppressed(site, error)` を使い、次の site 名で診断を残す方法である。

| site | 場面 | 扱い |
| --- | --- | --- |
| `release_ledger_read` | `snapshot()` 失敗（既存） | 何もせず戻る |
| `release_ledger_shape` | snapshot が dict でない | 何もせず戻る |
| `release_ledger_target_handle` | `target_handle` が変換できない | 0 として続ける |
| `release_ledger_entry` | held エントリの値が不正 | 診断に残し、台帳から除く |
| `release_ledger_release` | 解放処理が例外 | 診断に残し、次へ進む |
| `release_ledger_save` | 保存失敗（既存） | 診断に残す |

- 解放処理が失敗したエントリは、台帳から除かず残す。次周期の期限判定で再び解放を試みられるためである。
- 不正なエントリは、解放できない値のため台帳から除く（従来どおり）。除く前に値の型名と文字列の先頭を診断へ残す。

代替案は次の2つで、採用しない。

- 呼び出し元5箇所を try で包む。重複が多く、新しい呼び出し元で漏れる。
- 不正なら全体を捨てる。押されたままの入力の解放機会を失う。

## 呼び出し元との整合

- 全体が読めない周期は何も解放しない。arm と再武装は、直後の `_release_inputs`（callback）で解放を続ける。
- 起動時解放と外部 watchdog は、台帳を解放できない周期でも処理を続ける。次周期に再び読める可能性がある。
- 決定事項と矛盾する呼び出し元は見つからなかった。ただし次の未決事項がある。

## テスト

`tests/test_fail_safe_suppressed_diagnostics.py` に追加する（既存の試験は変更しない）。

- `target_handle` が `"abc"` のとき、例外が出ず診断が残り、解放は handle 0 で行われる。
- snapshot が dict でないとき、何も解放せず戻り、診断が残る。
- `held_keys` の値が壊れていても、例外が出ず、診断が残る。
- 解放処理が例外を出しても、次のエントリが解放される。

## 完了条件

- 上記の試験と既存の `tests.test_fail_safe_suppressed_diagnostics` が終了コード0。
- 日本語コメント検査と設計検査が終了コード0。

## 未決事項

- 台帳が読めない周期の arm・再武装では、台帳由来の押下は解放されず、callback 経由の解放だけになる。台帳が恒久的に壊れた場合の復旧（作り直し）は別Issueで判断する。
- 実際の Windows 入力解放の失敗は未実測。

## 賢者ミスクへの寄与

- 観点: 停止・復旧の入口が、台帳の破損で止まらないこと。
- 合格の見方: 壊れた台帳でも `_release_ledger` が例外を出さず、診断 WARNING が残り、他のエントリの解放が続く。
- 反例（差し戻し対象）: 台帳の値1つで arm・再武装・起動時解放が例外で止まる。
