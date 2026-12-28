Spec-Status: READY
Decision-Gaps: 永続化・実行経路への配線・実機のp50/p95測定は残件（下記「残件」）。
Parent: #409
Last-Checked: 2026-12-28
Depends-On: #553（`method_reliability.MethodKey` と `TaskCategory`）。#222 Cost Probe（cold priorの供給元）と #44 profiler は読むだけで、変更しない。

# Issue #539 Method/Scene/Hardware別のLatency・Queue・Resource Cost統計

## 要約

手法（認識・評価・判断の手法）ごとの実行コストを、区分（cold/warm、提供元・版、問題種別、場面、ハードウェア）別に保持します。
保持する値は、待ち時間（queue wait）、実行時間（wall time）、CPU・RAM・VRAM・IOの使用量、タイムアウトと失敗の率です。
各値は、有界な指数移動平均（EWMA）と、有界な直近窓からの分位点（p50・p95）と件数で返します。
件数が少ない値は未知として返します。cold-start用の事前値（prior）は、オンラインの実測とは別の欄・別の期限で持ちます。

この作業の第1段階は、純粋な新規モジュール `src/ai_game_player/method_cost_stats.py` だけです。永続化と実行経路への配線はしません。

## 目的と範囲

- 目的: 同じ手法でも、区分ごとに異なる実行コストを区別して、p50・p95と件数を返す。
- 範囲: 新規モジュール `method_cost_stats.py`、単体試験 `tests/test_method_cost_stats.py`、本設計書、`doc/versions.md` の記録。
- 非対象:
  - 永続化（保存・読込、`data_inventory` の分類対象になる変更）。
  - Decision hot path、pipeline、planner、safety_guard への接続。
  - #222 Cost Probeの実装変更、#44 profilerの変更、#411 snapshotの変更。
  - 実機の計測値の採取（p50・p95の実測値は残件）。

## 現状調査

- `method_reliability.py`（#553）: `MethodKey`（method_id・method_version・source_id・model_id・preprocessing_id）と `TaskCategory` を再利用します。`MethodKey` の `source_id` を提供元、`model_id` をバックエンドに対応させます。
- `method_quality.py`（#540）: 同じ区分の考え方（`MAX_BUCKETS` 超過で新規区分を拒否し件数を数える）を参考にします。コードは共有しません。
- `resource_budget.py`（ResourceAmount・OperationCost）: 資源の単位の概念を参考にしますが、予算の判定ロジックは使いません。本モジュールは観測値の統計だけを扱います。
- `light_utility.update_utility`: 数値EWMAの前例ですが、時間と成果の専用実装で、資源の分位点は持ちません。依存しません。
- `reasoner_tier.ModelCostObservation`: 現在の `main` 系列には存在しません（#559 のブランチ上にのみある）。依存しないため、このPRでは使いません。将来統合する場合は別Issueで扱います。
- #44 profiler・#222 Cost Probeのコードは、このworktreeのsrc内に見つかりませんでした（`cost` を含むモジュールは別の用途のみ）。事前値（prior）の受け口だけを定義し、供給元の実装には依存しません。

## 手法の対応（Method Fidelity Matrix）

| 区分 | 対応 |
|---|---|
| Specified（要求） | #539 本文の「cold/warm、Provider/Backend/Version、Task/Scene/hardware を鍵に、queue wait・wall time・CPU/RAM/VRAM/IO・timeout/error を bounded EWMA と rolling quantile で保持し、p50/p95・sample数を返す。#222 Cost Probeは cold prior、別bucket/TTL/invalidation。重い集計は hot path に置かない」 |
| Implemented（実装） | `CostBucketKey`（鍵）、`CostObservation`（観測）、`MetricTrack`（指数移動平均と直近窓）、`CostStatsTable`（有界な表）、`CostPrior`（事前値・期限・無効化）、`CostEstimate`（返り値）。窓の分位点は最近傍順位法（nearest-rank）で求めます。 |
| Wired（接続） | なし。単体クラスだけです。 |
| Validated（検証） | 単体試験で、鍵の区別、cold/warm、事前値とオンラインの併用、fake時計、外れ値、少数標本、失敗・タイムアウト、上限と件数の記録、不正入力を確かめます。 |
| Deferred（未達成果物） | 永続化、実行経路への接続、実機のp50・p95と資源の測定、#222 Cost Probeからの事前値の供給。残件の節に、次のOpen Issueを書く対象を記録します（番号は未発行のため「次のIssue」）。 |
| Replaced/Rejected（置換・不採用） | 全期間の厳密な分位点は採りません。メモリと計算量を上限で抑えるため、直近窓（最大64件）の分位点に置き換えました。 |
| Completion classification（完了段階） | 中核処理（統計の保持と返却）の実装まで。本番接続と実プレイの確認は未完了です。 |

## 鍵と観測

### 鍵 `CostBucketKey`（不変）

| フィールド | 型 | 意味 |
|---|---|---|
| `method` | `MethodKey` | 手法・版・提供元（`source_id`）・バックエンド（`model_id`） |
| `task` | `TaskCategory` | 問題種別 |
| `scene_id` | 識別子 | 場面（区分） |
| `hardware_id` | 識別子 | ハードウェアの識別子（呼び出し側が与える。例: GPU名と世代の要約） |
| `start_state` | `StartState` | `COLD`（初回・読込直後）か `WARM`（温まった後） |

鍵の識別子は、`knowledge_scope.validate_identifier` と同じ形式（小文字・数字・`_.:-`、128文字まで）で検査します。

### 観測 `CostObservation`（不変）

| フィールド | 型 | 意味 |
|---|---|---|
| `key` | `CostBucketKey` | 鍵 |
| `queue_wait_ms` | 0以上の有限実数（任意） | 共通キューや同時実行枠で待った時間 |
| `wall_ms` | 0以上の有限実数（任意） | 実行の経過時間 |
| `cpu_ms` | 0以上の有限実数（任意） | CPU時間 |
| `ram_mb` | 0以上の有限実数（任意） | RAMの使用量 |
| `vram_mb` | 0以上の有限実数（任意） | VRAMの使用量 |
| `io_bytes` | 0以上の有限実数（任意） | IOの転送量 |
| `timed_out` | 真偽 | タイムアウトしたか |
| `failed` | 真偽 | 失敗したか |

値が `None` の項目は「不明」です。0として扱いません。

## 統計の規則

1. 指数移動平均（EWMA）: 項目ごとに `EWMA_ALPHA = 0.2` で更新します。初回の値は、そのまま初期値にします。
2. 外れ値の制限: 新しい値を入れる前の件数が `MIN_SAMPLES`（5）以上のとき、新しい値が現在のEWMAの `OUTLIER_FACTOR`（10）倍を超えたら、その倍率の値に切り詰めてからEWMAを更新します。0のEWMAの時は切り詰めません。切り詰めた回数は記録します。
3. 直近窓: 項目ごとに直近 `MAX_WINDOW`（64）件の**生の値**を持ちます。p50・p95は最近傍順位法で求めます（順位は `ceil(p·n)` 番目）。窓には切り詰めていない値を入れます。分位点は外れ値に強いので、外れ値を残すことで p95 が遅さを正しく示します。
4. 少数標本: 件数が `MIN_SAMPLES`（5）未満の項目は、p50・p95を未知（`None`）とします。
5. 外れ値の切り詰めは EWMA だけに適用し、窓には適用しません（上の2と3の組み合わせ）。
6. タイムアウト・失敗の率: `timed_out` と `failed` を0か1の値として、同じEWMAで保持します。件数が0の時は率も未知です。
7. タイムアウトした観測の `wall_ms`: 打ち切られた時間なので、実行時間の統計（EWMA・窓）には入れません。タイムアウトの率にだけ反映します。失敗（タイムアウトでない）の `wall_ms` は通常どおり入れます。
8. 不明な項目（`None`）: その項目だけ更新せず、他の項目は更新します。
9. 事前値（prior）: `CostPrior`（項目ごとの値・出どころの識別子・期限の時刻）を、鍵ごとに**別の欄**に持ちます。オンラインの EWMA や窓には書き込みません。
   - 期限は注入された時計で判定し、期限を過ぎた事前値は使いません。
   - 無効化（`invalidate_prior`）で事前値を消します。手法の版が変わった時は、呼び出し側が無効化します。
   - 事前値の件数は `MAX_PRIORS` で制限し、超えた時は拒否して件数を数えます。
10. 返し方（項目ごと。`n` は実測の件数）:
    - `n >= MIN_SAMPLES` の時: EWMA・p50・p95 を実測から返し、出どころは `online`。
    - `n < MIN_SAMPLES` で事前値が期限内: 返す EWMA は事前値で、出どころは `prior`。p50・p95 は未知（事前値に分位点は無いため）。
    - `1 <= n < MIN_SAMPLES` で事前値が無い（または期限切れ）時: 実測の EWMA を返し、出どころは `online`。p50・p95 は未知。
    - `n = 0` で事前値も無い時: すべて未知で、出どころは `unknown`。
    - 少数の実測は隠さない: `n < MIN_SAMPLES` で事前値を返す時も、`online_ewma` と `online_count` を別の欄に必ず返します。
    - 境界の試験: n=0、n=4、n=5 をそれぞれ確かめます。
11. 階層fallback（細かい鍵から全体の既定へ戻す）は #409 の要求ですが、このスライスでは行いません。残件に書きます。

## 上限と失敗時の扱い

| 定数・入力 | 値 | 超えた時・不正な時 |
|---|---|---|
| `MAX_BUCKETS` | 128 | 新しい鍵を拒否し `rejected_bucket_limit` を増やす |
| `MAX_WINDOW` | 64 | 項目ごとに最も古い値を捨てる（dequeの上限） |
| `MIN_SAMPLES` | 5 | 分位点を未知にする閾値 |
| `MAX_PRIORS` | `MAX_BUCKETS` | 事前値の件数が上限なら新しい事前値を拒否する |
| 数値の検査 | 0以上の有限実数（bool不可） | `ValueError`（状態は変えない） |
| 時計 | 注入（`Callable[[], float]`、秒） | 戻り値が有限実数でない場合は `ValueError` |

上限による拒否と切り詰めは、必ず件数を数えて返します。黙って消しません。

## 処理の流れ

```mermaid
flowchart LR
    A[観測 CostObservation] --> B{鍵は上限内か}
    B -- いいえ --> R[拒否を数える]
    B -- はい --> C[項目ごとに検査]
    C --> D[外れ値を切り詰め]
    D --> E[EWMAと直近窓を更新]
    E --> F[estimate で p50 p95 件数を返す]
    P[事前値 CostPrior] --> F
```

## 試験

| 受入条件 | 試験（`tests/test_method_cost_stats.py`） |
|---|---|
| 同じ手法でも hardware・scene・version 別に区別 | 鍵の一部だけ違う観測が別の欄に入る |
| cold-start prior と online update の併用 | 実測が `MIN_SAMPLES`（5）件未満で事前値が期限内なら出どころは `prior`（EWMAは事前値、分位点は未知）。実測の件数と平均は `online_count`・`online_ewma` に別に返す。5件以上で出どころが `online` に変わり、分位点は実測だけから作る |
| fake時計・queue・cold/warm | 注入した時計で事前値の期限切れを判定する。COLDとWARMは別の欄 |
| 外れ値・低サンプル | 件数5件以上の状態で入れた急変は、EWMAだけ現在の10倍で切り詰められる（件数5件未満では切り詰めない）。件数4件以下は p50・p95 が未知 |
| fake/negative/failure | NaN・負数・bool・不正な識別子の拒否、タイムアウトと失敗の率、不明項目の扱い |
| 上限と件数 | 鍵の上限超過の拒否、窓の上限、事前値の上限、切り詰めの件数 |
| p50/p95・資源・overhead | `tools/benchmark_method_cost_stats.py` で、上限いっぱい（128鍵・各窓64件）の状態での追加時間を測ります。単体試験には厳しいms閾値を置きません。実測値は検証記録に残します。 |

## 残件

- #409の階層fallback（細かい鍵が少数標本の時にscene・hardware・全体の既定へ戻す）は未実装です。#539のこの縦切りは単一の鍵だけを返します。
- #409の指数減衰（版や場面の変化への追随）は、EWMAの係数だけで代替しています。専用の減衰規則は未実装です。
- 限界改善量（追加1回の期待利得）と #407・#406 への受け渡しは未実装です（#409の残件）。
- 推定の入力・更新・現在値の Journal/diagnostic への記録は未実装です。
- 永続化（保存・読込）: 作る場合は `config/data_inventory.schema.json` と `data_inventory` の分類が必要です。次のIssueで扱います。
- 実行経路への接続（#222 Cost Probeからの事前値の供給、Runtimeの観測の記録）は未実装です。次のIssueで扱います。
- 実機でのp50・p95・資源の測定は未実施です。測定した環境を記録して別の検証記録に残します。
- `reasoner_tier.ModelCostObservation`（#559のブランチ上）との統合は、#559の取り込み後に別Issueで判断します。
