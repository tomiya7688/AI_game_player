# Issue #1042 孤立回収のcursorが、削除されず残った候補を飛び越えないようにする

- Spec-Status: READY
- Depends-On: なし。
- Decision-Gaps: なし。

## 要約

- 目的: 孤立回収（`OrphanReconciler`）で、lock保持上限や削除件数上限により削除されず残った候補を、次回の走査で必ず再び対象にします。
- 状態: 設計済み。同じPRで実装します（最終確認日 2026-12-20）。
- 関連: `src/ai_game_player/orphan_reconciler.py`、`tests/test_orphan_reconciler.py`。
- 範囲外: 再検査の規則、選択規則（object→stagingの順、件数上限）、他モジュールの挙動。

## 現状の問題

`_scan` は cursor の後ろから keys（ソート済みの `shard/名前`）を走査し、最後に見たkeyが `scan_next` です。`_apply_targets` は、削除後に必ず `_write_cursor(trash, plan.scan_next)` を呼びます。

一方、削除は `max_delete_count` 到達か `max_lock_hold_ms` 超過で打ち切られます。打ち切られた後ろの候補は削除されません。それなのにcursorは `scan_next` まで進みます。残った候補は、keys を1周するまで次の対象になりません。実時間の上限に負荷で当たると、正常な候補が遅れます。

`_select_targets` が `max_delete_count` で計画の時点から候補を切る場合でも、同じことが起きます。

## 採用案

安全な孤立候補（`safe_orphan`）が、削除されず残ったとします。このときは、最初の残りの直前のkeyをcursorとして保存します。

- 残り: 計画の `candidates` の `safe_orphan` から、削除済みと再検査除外を除いたもの。
- 最初の残り: 走査順（cursorの後ろ、wrap-aroundで先頭へ）で最小のもの。
- 直前のkey: apply時に `_list_keys` で列挙し直した全keyのうち、最初の残りより小さい最大のkey。実在するkeyなので `_CURSOR_KEY` を満たします。
- 先頭の扱い: 直前のkeyが無い（最初の残りが全体の先頭）ときは cursor を `None`（`{"last": null}`）で保存します。`_read_cursor` は文字列でない値を `None` として読み、先頭から走査します。cursorファイルの形式は変えず、`_write_cursor` が `None` を受けるだけです。
- 残りが無い通常経路は従来どおり `scan_next` を保存します。
- 再検査で除外された候補（indexed/pending/live/fingerprint/grace）は、残りに数えません。「今は対象外」と確定したためです。`discard_failed` も数えません。失敗し続ける1件でcursorが永久に止まるのを避けるためです。
- dry-run（plan）は従来どおりcursorを変更しません。

最初の残りの手前までしか進めないので、次回は同じ残りから始まり、その後ろの候補も順に処理されます。

## 代替案と不採用理由

| 案 | 内容 | 不採用の理由 |
| --- | --- | --- |
| A | 打ち切ったときはcursorを更新しない | 残りより前に処理済みの候補があっても再走査し、無駄が増える。先頭が毎回同じ再検査除外だと進まない |
| B | cursorを「次に始めるkey」に変え、形式を拡張する | `_read_cursor` と既存のcursorファイルの互換が崩れる |
| C | `discard_failed` も残りに数える | 恒久的に失敗する1件で全体が止まる |

## テスト

`tests/test_orphan_reconciler.py` の `BoundaryTest`:

- lock保持上限で途中打ち切りした後、残った候補が削除順（sort順）どおりに次回で削除される。
- `max_delete_count=1` で、各回に先頭の残りから1件ずつ、飛ばされずに削除される。
- 既存の `test_t13_cursor_reaches_later_orphans_over_several_runs` はtimerを固定したまま変えません。
- 時計・timerは固定か決まった値列で、実時間に依存しません。

## 制約

- cursorは1ファイルで、書き込みは従来どおり原子的です。
- 未決事項はありません。

## 賢者ミスクへの寄与

- 観点: 長く動く賢者ミスクの保存領域で、孤立した成果物が負荷で取り残されず、予測できる順序で回収されること。
- 合格の見方: 打ち切りや件数上限があっても、残った候補が次回の最初に処理される（試験で確認）。
- 反例（差し戻し対象）: cursorが、削除されず残った候補を飛び越える経路が残る。
