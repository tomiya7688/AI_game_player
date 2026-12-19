# Issue #828 light adaptation の数値batch再構成テストの負荷時失敗

- Spec-Status: READY
- Depends-On: なし。
- Decision-Gaps: なし。

## 要約

- 目的: `test_report_retains_numeric_batch_for_identical_reconstruction_and_tamper_rejection` が負荷時に `TypeError: 'NoneType' object is not subscriptable` で落ちる不具合を直します。
- 状態: 実装済み（最終確認日 2026-12-19）。
- 範囲: 当該テストの試験条件だけです。本番の予算・上限は変えません。

## 現状調査

- テストは `runner._update_batch()` を直接呼び、`runner._pending[0]` を読みます。
- `_update_batch`（`src/ai_game_player/light_adaptation.py`）は、開始から `max_update_ms`（テストでは500ms）を超えると `update_time_budget` で `_pending` を設定せずに戻ります。
- そのため `_pending` が `None` のままになり、`None[0]` が `TypeError` になります。

## 原因の仮説と検証

- 仮説: CPU負荷で候補生成と準備が500msを超え、時間予算の保護が正しく働いた結果です。
- 検証: 該当箇所の原文を読み、`_pending` が代入されるのは時間予算内の最後の分岐だけであることを確認しました。本番の挙動は設計どおりで、不具合はテスト条件にあります。

## 採用案

- このテストは再構成の同一性と改ざん検出を確かめるもので、時間予算は対象外です。
- 時間の実測に依存しないよう、テストの中だけで `ai_game_player.light_adaptation.time` と `ai_game_player.knowledge_promotion.time` を固定時計（`monotonic` は常に同じ値）に差し替え、`_update_batch()` を1回だけ呼んで `assertIsNotNone` で `_pending` を確認します。経過時間は常に0なので、負荷でも時間予算を超えません。
- 再試行ループは使いません。予算は検証範囲の上限1000ms、書込み予算は `max_writes_per_minute=120` です。
- 本番コード・本番の既定値・時間予算を確かめる他のテストは変えません。
- 却下案: 本番の500msを緩める（予算を緩和しない方針に反する）。実測時間のまま再試行する（全回超過すると失敗が残る）。

## テスト

- `PYTHONPATH="src;.;tests" PYTHONUTF8=1 python -m unittest tests.test_light_adaptation` を、テストを並列に複数起動して負荷を掛けた状態で連続5回通します。

## 完了条件

- 負荷下で対象テストの連続5回が終了コード0です。
- 整形・日本語コメント検査・`generated/repo_map.json` の更新が済んでいます。
