# Issue #502 SafetyGuard の拒否ログを Session Journal と相関付ける

## 目的
Executor直前の `SafetyGuard` の判定（allow / block / emergency）を、Session Event Journal へ同じ Session ID と相関IDで追記し、raw hard guard の判定を Session から辿れるようにする。判定そのものは変えない。

## 背景
`SafetyGuard` の判定は `safety_guard.jsonl` へ独立に追記されるだけで、Session Event Journal には出ていない。一方、Action Safety の評価・実行結果は `safety.audit` として Journal に入っている。両者は別の判定であり、区別して残す必要がある。

## 範囲
- `SafetyLog` へ任意の Journal 追記先を追加する（`src/ai_game_player/safety_guard.py`）。
- `ActionExecutor` が既定で作る `SafetyLog` へ Journal を渡す（`action_executor.py`）。
- `DecisionPipeline` が Executor 呼出し中だけ、判断の相関情報（`assessment_id`、`snapshot_id`）を文脈として束縛する（`pipeline.py`）。
- 既存の `safety_guard.jsonl` 追記は変えない（旧reader互換を保つ）。

## 範囲外
- 外部から注入された `safety_guard` への Journal 配線（注入側の `SafetyLog` は既存の挙動のまま）。
- 旧 `safety_guard.jsonl` の Journal への一括移行（`LegacyEventAdapter` による移行は今回は行わない）。
- DecisionTrace / ExecutionHistory からの参照画面の追加。
- 安全判定ロジック、閾値、Native SafetyGuard の変更。

## 記録する項目（event type: `safety.guard.decision`）
| 項目 | 内容 |
| --- | --- |
| event type | `safety.guard.decision`（`safety.audit` とは別） |
| status | `allowed` または `blocked` |
| snapshot_id | 束縛された判断の snapshot ID（無ければ未設定） |
| correlation_id | 束縛された `assessment_id`（無ければ `action_id`） |
| payload.action_id | 候補の ID |
| payload.code | SafetyDecision の code |
| payload.allowed | 真偽値 |
| payload.state | `active` または `emergency_stop` |
| payload.target_pid | 対象プロセスID（無ければ null） |
| payload.reason | 理由文。上限 200 文字で切り詰める |

1 回の `check()` につき 1 件だけ追記する。

## 記録しない情報（機微情報の規則）
- 画面の文字、OCR 結果、ウィンドウ名、スクリーンショットは記録しない。
- 候補の座標、`bbox`、`label` の全体は記録しない（`reason` 経由で `denied_key` の key 名だけが入る場合がある）。
- `guard_exception` の例外全文は記録しない。例外の型名だけを残す。
- 認証情報、利用者の非公開データ、ファイルパスは記録しない。

## 失敗時の挙動
- Journal 追記は `Exception` だけを捕捉する（`BaseException` は捕捉しない）。
- 追記に失敗しても `SafetyDecision` は変えない。allow は allow、block は block のまま返す。
- 失敗件数を `SafetyLog.journal_failures` に数え、最後の失敗の例外型名を `last_journal_error` に残す。これにより診断欠損を明示する。
- 既存の `safety_guard.jsonl` への追記は従来どおり、失敗時は例外を上に投げる（挙動を変えない）。

## 処理の流れ
1. `SafetyGuard.check()` が判定を決める（従来どおり）。
2. `SafetyLog.append()` が従来どおり `safety_guard.jsonl` と内部 deque に記録する。
3. 続けて Journal が設定されていれば、束縛された相関情報を付けて 1 件追記する。例外は 2 の失敗扱いにする。
4. 判定結果を呼出元へ返す。

相関情報は `contextvars` の `safety_correlation_scope` で渡す。`check()` と `execute()` の署名は変えないため、既存の偽 guard やテストの fake Executor は影響を受けない。

## 性能
追記は `check()` 内で `SafetyLog` のロックを保持したまま行う。SQLite の busy timeout は 5 秒のため、Journal が詰まると入力 1 回あたりの待ちが増える。p50 / p95 は一時 Journal で N 回 `check()` を回し、設計書と PR に数値を載せる。CI の assert には使わない。

## テスト
1. Journal の `append` が例外を投げても、block は block、allow は allow のまま返ること（`journal_failures` が増えること）。
2. `EventJournalClosedError` でも同じ結果になること。
3. block 時、`ActionExecutor.execute` が `RuntimeError` を投げ、Live executor が呼ばれないこと。
4. 1 回の `check()` で Journal へ 1 件だけ追記されること。
5. 束縛された `assessment_id` / `snapshot_id` が envelope に入ること。
6. 記録 payload に座標・画面文字が含まれないこと。
7. 旧 `safety_guard.jsonl` の書式が変わらないこと。

## 完了条件
- 上記テストが決定論的に通ること。
- `ruff` 整形と検査、関連テスト、`check_japanese_comments.py`、`generate_docs.py` が通ること。
- p50 / p95 の測定値を PR に記録すること（未測定なら未測定と書く）。

## 未決事項
- Recorder / DecisionTrace からの参照（同じ turn / snapshot への相関）は範囲外とし、Issue の受入条件として残す。
- 旧 `safety_guard.jsonl` の Journal 移行は別 Issue とする。
