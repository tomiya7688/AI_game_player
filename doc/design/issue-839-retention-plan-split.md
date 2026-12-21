Spec-Status: READY
Depends-On: #788、#164、#790（いずれも済み）。
Decision-Gaps: none
Parent: #788。

# Issue #839 RetentionCollector.plan の走査量分割と二重plan解消

## 目的

GC 1回で `RetentionCollector` の索引と全 metadata を2回走査しています。
Adapter が `plan()` で計画を作り、続けて `collect()` が内部で再び `plan()` を作るためです。300 entries で `plan` は約 6.3 秒かかる（#788 の実測）。索引が大きくなると、背景 worker の1回が数十秒になる。

本Issueは次の2つを行う。

1. **二重plan解消**: GC 1回の中で索引と metadata を1回だけ走査する。
2. **走査量の分割**: 2回目以降の GC は、変わった metadata だけを読み直す。

判定ルール（重複→TTL→budget）は #164 の `plan_retention` をそのまま使い、変更しない。

## 賢者ミスクへの寄与

GC の走査時間は、Decision の hot path を直接は止めない（`request` は待たない）。ただし `recording()` と `persist()` は GC 中の root lock を `timeout` まで待つ。GC を短くすると、記録の遅れと長時間の待ちが減る。これは長時間稼働時の判断の安定に効く。

## 現状調査

- `src/ai_game_player/retention_collector.py`
  - `load_entries()`（228行付近）: 索引を読み、検証する。
  - `plan(live_references)`（368行付近）: `load_entries` → `_measure_usage` → `plan_retention`。
  - `collect(live_references)`（429行付近、`@_serialized`）: 内部で `plan()` を呼び、索引を原子的に置換してから object を削除する。
  - `_measure_usage(entries)`（447行付近）: 索引記録と未索引 Artifact を合わせて使用 byte を求める。metadata を読む。
- `src/ai_game_player/runtime/retention_adapter.py`（1388行付近）: `self._collector.plan(live)` で計画を作る。その後、上限超過時は `collect_live` を組み立て、1402行付近で `self._collector.collect(collect_live)` を呼ぶ。ここで `plan` が2回走る。
- `needs_collection()` は本番から呼ばれていない（定義のみ）。

## 検討した案

| 案 | 内容 | 判定 |
|---|---|---|
| A | `collect` が事前の計画を受け取り、索引の指紋が一致する時だけ適用する | 採用 |
| B | 1回の GC の中だけ走査結果を再利用する（メモ化） | 不採用。Adapter の `plan` と `collect` は別の呼出しで、その間に索引が変わりうる。メモ化だけでは安全性を保てない |
| C | 走査を複数回に分けて、1回の計画を小さく作る | 不採用。予算判定は索引の全体で決まるため、部分の計画は hard limit の判定を誤らせる |

## 成果物

- `retention_collector.py`
  - `RetentionScan`（新規、凍結データクラス）: `entries`、`usage`、`index_fingerprint`（走査時の索引 bytes の SHA-256）を持つ。
  - `scan()`（新規）: `load_entries` と `_measure_usage` を1回ずつ行い、`RetentionScan` を返す。
  - `plan_from_scan(scan, live_references)`（新規）: `scan` から計画を作る純粋関数。
  - `plan(live_references)`: `plan_from_scan(self.scan(), live_references)` と同じ結果を返す（公開 API は変えない）。
  - `collect_planned(plan, index_fingerprint)`（新規、`@_serialized`）: 索引 bytes を読み直し、指紋が一致する時だけ `plan` を適用する。一致しなければ `RetentionIndexChangedError` を投げ、何も変えない。
  - `collect(live_references)`: 内部を `scan` → `plan_from_scan` → `collect_planned` の順に変える。外から見た結果は変えない。
  - metadata の読取キャッシュ: キーを digest（`sha256.<digest>`、object のパスに含まれる値）とし、コレクタのインスタンスに保持する。object は digest をパスにして置かれ、`read_metadata` が読むたびに digest を照合するため（`artifact_store.py`）、同じ digest の metadata は変わらない。mtime とサイズは使わない。
- `runtime/retention_adapter.py`: `plan` と `collect` の代わりに `scan` → `plan_from_scan` → `collect_planned` を使う。`collect_live` の組み立ては変えない。指紋不一致は `SkippedRetention("index_changed")` にする。

## 入出力（API・データ形式）

- 索引の形式、`RetentionPlan` の形式、`RetentionReport` の形式は変えない。
- `RetentionIndexChangedError`（新規、`RetentionIndexError` の子）: 指紋不一致の時だけ使う。
- キャッシュは、コレクタのメモリ上にだけ持つ。ディスクには書かない。プロセスが終われば消える。

## 手順

1. `scan()` で索引を読み、指紋を取る。`_measure_usage` は同じ entries から1回だけ行う。
2. `plan_from_scan` で計画を作る。
3. Adapter は `collect_live` を組み立て、`collect_planned(plan, scan.index_fingerprint)` を呼ぶ。
4. `collect_planned` は lock の中で索引 bytes を読み直し、指紋を比べる。索引を書くのは `register`・`set_protected`・`collect` の3つだけです。
   どれも `@_serialized` により同じ root lock（`retention_root_lock`、root 単位の OS advisory lock）を取ります。
   そのため、この lock の中で照合と置換が直列になります。
   - 一致: 索引を原子的に置換してから object を削除する（#164 の順序を守る）。
   - 不一致: 何も変えずに `RetentionIndexChangedError` を投げる。Adapter は今回の GC を飛ばし、次の trigger を待つ。
5. 既知の制限: `collect_planned` は object の metadata を読み直しません。object は digest をパスにした不変の配置で、metadata の内容が変わると別の digest になるためです。未索引 Artifact の byte 数は走査時の値を使います。hard limit の判定だけに影響し、削除の安全性には影響しません。

## テスト（受入条件と1対1）

受入条件は「GC 1回で索引と metadata を1回だけ読む」「指紋が変わったら削除しない」「同じ入力で削除の結果が変わらない」「2回目以降は変わった metadata だけ読む」。

- T1 同値性: 固定の索引（300 entries 相当、実 Artifact を使う）で、旧 `collect` と新経路の削除結果を比べます。
  比べる値は `removed_entries`、`deleted_artifacts`、索引の bytes です。3つとも一致することを確かめます。
- T2 指紋不一致: `scan` の後、別の書込みで索引を変えてから `collect_planned` を呼びます。`RetentionIndexChangedError` になり、索引と object は変わりません。
- T3 読取回数（cold）: 新しいコレクタで GC 1回を行い、metadata 読取のカウンタと索引読取のカウンタを数えます。各 entry の metadata 読取は1回、索引読取は `scan` の1回だけです。
- T4 読取回数（warm）: 同じコレクタで2回目の GC を行います。変えていない entry の metadata 読取は0回です（キャッシュ）。新しく登録された1件だけ読取が1回増えます。索引読取は、GC ごとに1回だけです。
- T5 予算判定: `over_budget` と `over_hard_limit` の値が、旧 `plan` と一致する。
- T6 回帰: 既存の `test_retention_*` と `test_runtime_retention_adapter*` が通る。

時間はテストの判定に使わない（負荷で揺れるため）。性能は、Verification record で 300 entries の cold/warm の実測として別に記録する。

## Issue 完了条件との対応

- 二重plan解消 → T3。
- 走査量の分割（2回目以降の読取削減）→ T4。
- 同じ削除結果 → T1、T5。
- 安全側の失敗 → T2。

## 完了条件

- T1〜T6 が通る（終了コードを報告に書く）。
- 300 entries の cold/warm の実測を、`doc/verification` に1件の記録として残す（別作業として扱ってもよい）。
- `Check-Docs.ps1` が通る。
- 7者レビューの証跡が揃う。

## 範囲外・残件

- 未索引 Artifact の byte 数の再計測（hard limit の厳密化）。
- 索引の差分更新（全体の指紋ではなく変更分だけを記録する方式）。
- 終了済み Session root の掃除（#838）。
- `needs_collection()` の本番利用（現状は未使用）。

## 実装時の確定事項（2026-12-21）

- 読取カウンタの置き場所: テストが数えます。`store.read_metadata` は `mock.patch.object(..., wraps=...)` で、`read_index` は `RetentionFileSystem` のテスト用サブクラスで数えます。本体にカウンタは持ちません。
- 索引読取は GC 1回で2回です。`scan()` の1回と、`collect_planned` が lock 内で行う指紋照合の1回です。
  「索引読取は1回だけ」という書き方は、走査（全 entry の検証）が1回という意味です。照合の読取は含みません。
  照合を省くと安全性（指紋不一致で何も変えない）を失うため、残します。T3・T4 は2回を確かめます。
- metadata キャッシュ: キーは digest、値は検証済みの `ArtifactMetadata` です（`_read_metadata_cached`）。
  キャッシュ命中でも object directory の実在（通常 directory で symlink でない）を確かめます。
  これは stat だけで、metadata の読取ではありません。
  実在しなければキャッシュを捨てて読み直し、欠落は従来どおり `RetentionIndexError` になります。
  `collect_planned` で削除した digest のキャッシュも捨てます。
  キャッシュを使うのは `scan()` だけです。
  `register`・`can_admit`・`measure` は毎回 metadata を読み、改ざんや欠落を即時に検出します。
  既存テスト `test_corrupt_artifact_metadata_or_size_mismatch_fails_closed` が、同じコレクタで metadata を壊した直後の検出を要求するためです。
  そのため、登録直後の GC でも新しい1件の metadata は1回読みます（T4）。
- `RetentionIndexChangedError` は `RetentionIndexError` の子です。Adapter は親より先に捕まえて `SkippedRetention("index_changed")` にします。
- `collect` は、走査の前に trash の `sweep()` を行い、`collect_planned` でも `sweep()` を行います（2回目は通常空振りです）。
  旧 `collect` は sweep の後に plan を作るため、trash 残存 byte の判定を変えないための順序です。
- 見送り（`max_deleted_artifacts_per_run`）がある時、Adapter は同じ `scan` と、今回分以外を live に加えた集合から `plan_from_scan` をもう一度呼びます（I/O はありません）。
- 既存テストの変更: Adapter が `collect` を呼ばなくなりました。そのため、`collect` の呼出しを見ていた3箇所を直しました。`test_runtime_retention_adapter.py` の T11 の2件と、`test_runtime_retention_integration.py` の2件です。変更後は `plan_from_scan` と `collect_planned` の呼出しを見ます。
  確かめる内容（本番で削除を呼ぶのは Adapter と Orphan Reconciler だけ、検証済みの live 参照が計画へ渡る、無効時は削除しない）は同じです。
- 追加テスト: `tests/test_retention_scan_split.py` に T1〜T5 を置きます。登録に fsync が掛かるため、件数は60件です。300件の cold/warm 実測は verification record で扱います。キャッシュが外部削除を隠さないことも確かめます。T6 は既存テストの再実行です。
