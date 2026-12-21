# Issue #795 判断1回あたりの処理時間が手数に比例して伸びる問題

## 要約

- 目的: 長い対局で、1手の判断時間が手数に比例して伸び、観測の有効期限（5秒）を超える問題を直します。
- 状態: 実装済み（最終確認日 2026-12-12）。
- 関連: `src/ai_game_player/decision_context.py`、`src/ai_game_player/journal_adapters.py`、`tests/test_decision_trace_incremental.py`

## 原因

`DecisionTraceStore._read` が、判断1回に数回呼ばれるたびに、Session Journalの互換cacheを全件複製し（`LegacyEventAdapter.records`）、patchを全件再投影していました。1件あたり約11KBの判断traceのため、手数nに対して1手あたりO(n)、全体O(n²)でした。
測定（実環境に近い約6KBのtrace、同一PC）では、`recent` が N=50 で約12ms、N=200 で約54ms、N=400 で約355ms、`recent_actions` が N=400 で約258msでした。baselineでもcyclingでも同じ形で遅くなったのは、この経路がプロバイダに依らない共通部分だからです。

## 採用案

- `LegacyEventAdapter` に `record_count` と `records_from(start)` を追加し、新規分だけを複製できるようにします。
- `DecisionTraceStore` は投影結果とconsume位置をcacheし、新規recordだけ反映します（`_read_view`）。
- `recent_actions` は新しい順に走査し、件数が揃った時点で止めます。結果は呼出側へ複製して返し、cacheを守ります。
- メモリ: 直近K件（`TRACE_VIEW_WINDOW = 256`）だけ保持し、古い分は永続済みのJournalから必要時だけ読みます。窓から落としたtraceは索引からも消します。窓内で対象が見つからない・件数が足りない場合（`recent` のlimitが窓を超える場合、`recent_actions` が窓内で足りない場合、receipt・outcome・停止記録の対象が窓外の場合）だけ、cacheを更新せずJournal全件を従来どおり投影して同じ結果を返します。窓外へのpatchは全件投影で反映されます。
- イベントの内容・順序・Journalの検証・起動時の全件復旧は変えません。旧JSON（adapterなし）の経路も従来どおりです。

## 代替案

- 履歴の件数上限を設ける案: 監査履歴を捨てるため不採用。
- 期限を伸ばす案: fail-closedの安全条件を弱めるため不採用。

## テスト

- `tests/test_decision_trace_incremental.py`: 手ごとの複製回数が手数に依らず一定であること、増分投影が全件再投影と一致すること、返した値の変更がcacheへ影響しないことを、壁時計に依存せず確認します。

## 完了条件

- 関連テストと `generate_docs.py --check` が終了コード0。

## 賢者ミスクへの寄与

観測から判断までの遅れを、手数に依らず一定に保ちます。長い対局でも観測の期限切れで安全停止せず、画面だけで判断を続けられるようになります。
