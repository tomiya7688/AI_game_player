Spec-Status: READY
Depends-On: #790, #789
Decision-Gaps: none
Parent: #840 項目(3)

# Issue #840 項目(3) corrupt な未索引 object の隔離

## 目的

壊れた未索引 object（metadata が読めない、digest・size が合わない、余分な file がある）は、現状では Store の使用量計測（`measure`）を止めます。`measure` が止まると、admit・collect・register がすべて止まります。本設計は、この object を削除せず、Store の shard から別の場所へ移して計測を再開できるようにします。

## 範囲

- 対象: `OrphanReconciler` に、corrupt な未索引 object を隔離する明示的な操作を追加します。
- 対象外: runtime からの呼出し（起動・終了・定期処理への配線）は #840 項目(1)で扱います。監査の永続化は #840 項目(2)で扱います。
- 対象外: 隔離した object を元へ戻す操作、全量ハッシュの再検査を要する破損の隔離は扱いません（後述）。

## 現状調査

- `retention_collector.py` の `_measure_usage` は、索引にない object の metadata を読みます。読めなければ `RetentionIndexError` を送出します。
- `OrphanReconciler.plan` は、壊れた object を `corrupt_or_unknown` として列挙します。削除や移動は行いません（#790 設計書の T7）。
- `artifact_store.py` の `_iter_digests` は、2桁の16進 shard 直下の、digest 名の directory だけを列挙します。
- `artifact_trash.py` は、intent record・rename・掃除・ack の方式で削除を crash 安全にしています。隔離は削除ではないため、この掃除経路を流用しません。

## 隔離の条件

次をすべて満たす object だけを隔離します。

1. 索引（`load_entries`）に digest が無い。
2. pending record が同じ digest を参照していない。
3. live 参照の snapshot に含まれない（lock の外で取った snapshot を使う。`apply` と同じ規則）。
4. 検査結果の reason が次のいずれかです。
   - `metadata_invalid`（metadata が読めない）
   - `digest_mismatch`（metadata の sha256 と path が合わない）
   - `size_mismatch`（payload の size と metadata が合わない）
   - `unexpected_contents`（`payload` と `metadata.json` 以外の file がある）
5. object・shard・payload・metadata が symlink や junction でない。
6. 最終活動時刻から grace（既定24時間）が経過し、未来時刻でない。
7. 計画時と隔離直前で、検査の結果（reason と fingerprint）が変わっていない。

## 除外する場合

次は隔離しません。diagnostic として報告に残します。

- `payload_digest_mismatch`・`payload_unreadable`・`verification_deferred`・`changed_during_verification`: 全量のハッシュ計算や再読込が要るためです。一時的な I/O 失敗も含むため、metadata の破損とは判定を分けます。
- shard・object の形状の異常（link・junction・directory 以外）: 移動の rename と容量計算の挙動が安全に確定しないためです。
- `.pending-*` の staging directory: 既存の stale staging 回収（#790）に任せます。

## 移動先と削除しない方針

- 移動先: `<root>/.orphan-quarantine/<id>/`。`<id>` は32桁の16進数の乱数です。`_iter_digests` は2桁 shard だけを見るため、移動先は未索引として数えられません。
- 記録: `<root>/.orphan-quarantine/<id>.json` に、digest・元の位置（`<shard>/<digest>`）・reason・size・状態・時刻を書きます。payload の中身と metadata の内容は書きません。
- 削除はしません。元の file は rename で移すだけです。中身は1バイトも書き換えません。
- 容量: 移動前に、object の全 file の size を `lstat` で合計し、記録の `size_bytes` に入れます。metadata は読みません（読むと再び止まるためです）。

## 手順

1. 計画（lock 外）: 既存の `plan` を呼び、corrupt 候補から上の対象を選びます。`plan` の dry-run 契約は変えません。
2. 適用（root lock 内、`max_lock_hold_ms` で打切り）:
   1. 索引・pending を読み直し、条件1〜3を確認します（live は手順1の snapshot を使います）。
   2. 検査し直して条件4〜7を確認します。
   3. 記録を `pending` で書きます。
   4. `os.rename` で移します。
   5. 記録を `quarantined` に更新します。
3. 件数の上限は `MAX_QUARANTINE_PER_RUN` 件（既定100件）です。1回の実行で超えた分は次回に回します。

## 失敗時と crash

- 記録を書く前に停止: 何も変わりません。
- 回復は移動先の有無を先に判定します。移動先があれば `quarantined` へ進めます。元の場所にも object があっても、記録は消しません。
- 記録 `pending` 後、rename 前に停止: 次回の回復で、移動先が無いので記録を消します。object は無傷です。
- rename 後、`quarantined` 更新前に停止: 次回の回復で `quarantined` へ進めます。
- `quarantined` への更新が失敗: 移動済みでも隔離完了とは報告しません。`skipped` に `quarantine_record_pending` を入れ、次回の回復に任せます。
- 回復の書込みや削除が `OSError`: 例外にせず、`blocked_reason` を `quarantine_recover_failed` にして何も移動しません。
- rename が失敗（例外）: 記録を消し、元の場所に残します。その候補を `skipped` に理由付きで入れ、他の対象は続けます。
- rename 失敗後の記録削除も失敗: `pending` の記録が残ります。元の失敗を `quarantine_failed` として報告し、次回の回復で記録を消します。
- 記録（`<id>.json`）が破損: `RetentionIndexError` を送出し、計測と同じく fail-closed にします。
- 隔離先の契約外 entry（書込みの一時 file、記録の無い directory など）: 削除せず読み飛ばします。1件で計測と隔離が全停止しないためです。`skipped` に `quarantine_unexpected_entry` として最大100件を載せます。

## 上限

- 1回の実行: `MAX_QUARANTINE_PER_RUN` = 100件。
- 記録の総数: `MAX_QUARANTINE_RECORDS` = 1,000件。超えると新規の隔離を `RetentionCapacityError` で拒否します。
- 記録ファイルの大きさ: `MAX_QUARANTINE_RECORD_BYTES` = 16 KiB を超える記録は破損として扱います。

## 使用量の扱い

- `StoreUsage` に `quarantine_bytes` を足し、`total_bytes` に含めます。隔離した object もディスクを使うため、hard limit の判定に入れます。
- 記録は、移動先が実在するものを数えます。移動途中（`pending`）でも移動先が実在すれば数え、二重に数えないよう元の位置は数えません。
- 契約外 entry は、過小計上を防ぐため実サイズを足します。link と junction は辿りません。読めない entry は数えられないため、診断で確認します。
- 隔離の有無で `unindexed_bytes` は変わりません（移動先は未索引として数えないため）。

## 試験

一時ディレクトリだけを使います。

1. metadata を壊した未索引 object を置き、`measure` が `RetentionIndexError` になることを確認します。隔離後は `measure` が成功し、`quarantine_bytes` が移動した size に一致することを確認します。
2. 移動先の file の中身が、移動前の bytes と一致することを確認します（削除していないこと）。
3. 除外対象（索引登録済み、pending、live、grace 内、`payload_digest_mismatch`、symlink）が移動されないことを確認します。
4. rename を注入して失敗させ、元の場所に残り、記録が残らず、`skipped` に理由があることを確認します。
5. crash の3状態（記録のみ、rename 後、記録が破損）を回復できることを確認します。
6. `MAX_QUARANTINE_RECORDS` を超えたら `RetentionCapacityError` で拒否し、元の object が残ることを確認します。
7. trash の `sweep` が隔離先に触れないことを確認します。

## 代替案

- **trash の reason として流用する**: 不採用です。trash の `sweep` は entry を削除するため、「削除しない」と両立しません。
- **`apply` に opt-in フラグを足す**: 不採用です。`apply` は削除だけを行う契約です。隔離と削除の報告が混ざり、`state_version` の意味も変わります。
- **corrupt を全部隔離する（payload の hash 不一致も含む）**: 不採用です。全量のハッシュ計算が要り、I/O の一時失敗を破損と誤判定するおそれがあります。

## 制約

- 隔離した object の復旧は手動です。記録に元の位置があるため、人が移し戻せます。自動の復旧手段は後続で扱います。
- 隔離先のディスク使用量は、`quarantine_bytes` で計測のうえ hard limit に含めます。ただし上限を超えた後は、隔離を拒否します。
- live 参照の source は、各自が1時点の参照集合を返す前提です（#790 と同じ）。

## 未決事項

- runtime からの呼出し（#840 項目(1)）と、隔離の監査の永続化（#840 項目(2)）。

## 賢者ミスクへの寄与

- 観点: 長く動く賢者ミスクの保存領域で、壊れた1件が全体の保存・計測を止めないこと。
- 合格の見方: 破損した未索引 object があっても、`measure` が再開し、元の中身が残ること（試験1・2で確認）。
- 反例（差し戻し対象）: 隔離の過程で、正常な索引の object や、中身の残る object を消す経路が1つでもあること。
