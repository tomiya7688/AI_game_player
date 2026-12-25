# Issue #776 汎用テーブルの検索・集計・期待値・遷移DPを有界計算する

- Spec-Status: PARTIAL（最初のスライスを実装。#775 の正確算術・Rust Kernel は未実装のため、残りは残件）
- Depends-On: #775（未実装。`native/math_kernel` は存在しない）。このスライスは Python 標準ライブラリの `fractions.Fraction` だけで閉じる
- Decision-Gaps: none
- Parent: #769

## 要約

- 目的: LLM が作った有限のData Table・経験統計・遷移仮説を、有界な計算で検索・集計・期待値・有限期間の遷移DPに渡せる純粋な関数群を作る。
- 状態: 最初のスライス（Python・副作用なし・実行経路へ未接続）。
- 最終確認日: 2026-12-25
- 関連: #776（本件）、#775（正確算術・Rust Kernel、未実装）、#762（Value DSL、別Host経由）、`src/ai_game_player/bounded_table.py`、`tests/test_bounded_table.py`

## 賢者ミスクへの寄与

推論や探索の途中で、表の値を「探す・まとめる・期待値を出す・有限回の先読みをする」処理を、上限つきの決まった手順で行えるようにします。表の値が無いキーに0を返さず、曖昧な値を勝手に1つに決めず、未知の質量を確率0として消さないため、推定と観測を混ぜない土台になります。

## 背景と目的

Issue #776 は、Rust の `native/math_kernel` 上に、型付きTableの検索・集計・期待値・有限計画のDPを作る計画です。#775（正確算術）が未実装のため、Rust Kernel は着手できません。一方で、契約（上限・エラー・曖昧さの扱い・goldens）は Python 標準ライブラリだけで検証できます。そこで、契約を先に Python で固め、後で Kernel へ移せる形にします。

目的は次の4点です。

1. 行数・列数・セル数・反復回数・探索の深さに上限を持つ不変のTableを作る。
2. 検索（exact・区間線形補間）は、無いキーを0にせず、曖昧な一致を `AMBIGUOUS` として返す。
3. 集計と期待値は `Fraction` で計算し、欠損（`None`）は別に数える。値の補完はしない。
4. 有限遷移の Bellman 逆向き DP（h 段、h<=16）を、確率の合計が1であることを検証して計算する。

## 構成

| 要素 | 役割 |
| --- | --- |
| `TableLimits` | 上限値（行・列・セル・集計キー・DP段数）を保持する |
| `TableSnapshot` | 列定義と不変の行を検証して保持し、内容hash（SHA-256）を持つ |
| `lookup_exact` | 完全一致の検索。結果は `FOUND` / `NOT_FOUND` / `AMBIGUOUS` |
| `lookup_interval` | 2点間の線形補間。範囲外は既定で拒否（外挿OFF） |
| `group_by_agg` | キー別の SUM / MEAN / COUNT / MIN / MAX。欠損を別にカウント |
| `expectation` | 確率つき値の期待値。確率は0〜1で合計1を要求する |
| `finite_bellman_backup` | 有限状態・行動・遷移の h 段後向きDP。値は `Fraction` |

## データ

- 列: `name`（識別子）、`kind`（`int` / `fraction` / `text` / `bool`）、`missing_allowed`。
- 値: `int`、`Fraction`、`str`、`bool`、`None`（欠損、`missing_allowed` の列だけ）。`float` は拒否する（正確算術のため）。`bool` は `int` 列へ入れない。
- 行は `tuple`。`TableSnapshot` 作成後に変更できない。

## 処理の流れ

1. `TableSnapshot.create` が列定義・行数・セル数・各値の型と欠損の可否を検証し、正規化した表現から SHA-256 の内容hashを作る。
2. 検索・集計・期待値・DPは、入力を検証してから計算する。計算中の反復は `budget` と上限で数え、超えたら `CAPACITY` で止まる。
3. 結果は値と状態（`status`）を持つ。曖昧・範囲外・未知は値を作らず、状態で返す。

## 上限・エラー

| 項目 | 既定値 | 超過時 |
| --- | --- | --- |
| 行数 `max_rows` | 16384 | `CAPACITY`（`TableError`） |
| 列数 `max_columns` | 32 | `CAPACITY` |
| セル数 `max_cells` | 262144 | `CAPACITY` |
| 集計キー数 `max_group_keys` | 4096 | `CAPACITY` |
| DP段数 `max_horizon` | 16 | `INVALID`（`TableError`） |
| 1計算の反復上限 `max_operations` | 2000000 | `CAPACITY` |

- 不正な型・列名・確率・γ（[0,1] 外）・未知の状態は `INVALID`（`TableError`）。
- `lookup_exact` の同一キー複数は `AMBIGUOUS` を返し、値を選ばない。
- `lookup_interval` の範囲外は `OUT_OF_RANGE` を返す（外挿しない）。隣接2点がない、同じxが複数あるものは `AMBIGUOUS`。
- 上限を超えても表を切り詰めて「全件探索済み」にはしない。

### Bellman・検索の決定

- 行動の行が無い状態は `INVALID`（終端の宣言は未実装）。状態集合に無い遷移先は `INVALID`。
- 報酬は遷移の行ごとに持つ（`r(s,a,s')`）。(s,a) ごとの確率の合計は `Fraction` で厳密に1。
- 同点の行動は行動名の昇順で先のものを選ぶ。最後の段の最良行動を `best_action` に返す。
- 出所（`OBSERVED` / `HYPOTHETICAL`）と世代（`epoch`）は Table に持たせ、内容hashにも含める。検索結果は出所・世代・hashを引き継ぐ。
- hashは型の印つきで正規化する（`1`・`Fraction(1)`・`True` を区別）。
- 検索キーは列の型と一致が必要。`int` 列へ `Fraction` を渡すなどは拒否する。

## 手順（この作業で行うこと）

1. 本設計書を書く。
2. `src/ai_game_player/bounded_table.py` を実装する（標準ライブラリのみ、I/O・実行経路への接続なし）。
3. `tests/test_bounded_table.py` で Issue のgoldensと上限・拒否の試験を書く。
4. `doc/versions.md` を更新し、`tools/generate_docs.py` を実行する。
5. 変更ファイルに `ruff format` と `ruff check` を実行する。

## テスト（受入条件との対応）

| Issue の受入条件（goldens） | 試験 |
| --- | --- |
| lookup(x=2) の表 [1→10, 2→20, 3→30] が 20 | `test_exact_lookup_returns_value` |
| 存在しないキーに 0 を返さない | `test_exact_lookup_missing_key_is_not_zero` |
| interpolate(x=2.5) が 25 | `test_interval_interpolates_linearly` |
| x=4 は unknown（外挿無効） | `test_interval_out_of_range_is_not_extrapolated` |
| 重複キー2 は AMBIGUOUS | `test_duplicate_key_is_ambiguous` |
| groupby [reward 10, 20] が SUM 30 / MEAN 15 | `test_group_by_sum_and_mean` |
| 欠損は補完せず別にカウント | `test_group_by_counts_missing_separately` |
| 期待値 [gain1,p=.2],[gain0,p=.8] が 0.2 | `test_expectation_weighted` |
| 確率合計1でない・型違いは拒否 | `test_expectation_rejects_bad_probability` |
| 2状態2行動の有限MDPの1段Bellman最大期待reward | `test_bellman_one_step_matches_hand_computed_value` |
| 段数16超・γ範囲外・確率合計不一致は拒否 | `test_bellman_rejects_invalid_inputs` |
| 行数・セル数・キー数の上限超過は CAPACITY | `test_snapshot_capacity_limits` |
| float・NaN・不正型は拒否 | `test_snapshot_rejects_float_and_bad_types` |
| 同じ表は同じhash、内容が違えば別hash | `test_snapshot_hash_is_content_based` |
| 検索結果に出所（origin）と世代（epoch）を引き継ぐ | `test_result_carries_origin_epoch_and_hash` |
| 期待の世代と違う古い表は STALE で拒否する | `test_stale_epoch_is_rejected` |
| 検索キーの型は列の型と一致が必要（text列へのint等は拒否） | `test_key_type_must_match_column_kind` |
| 補間の隣接点が欠損なら未知（MISSING_VALUE）。0や推定で埋めない | `test_interval_with_missing_neighbour_is_unknown` |
| 集計キーが上限を超えたら CAPACITY | `test_group_key_limit_is_capacity` |
| 反復数が上限を超えたら CAPACITY | `test_operation_limit_is_capacity` / `test_bellman_operation_limit_is_capacity` |
| 行動の無い状態・未知の遷移先・確率合計が厳密に1でない遷移は拒否 | `test_bellman_rejects_invalid_inputs` / `test_bellman_unknown_next_state_is_rejected` |
| 2段のBellman（手計算値）と割引γ=1/2の段計算 | `test_bellman_two_steps_matches_hand_computed_value` / `test_bellman_discount_is_applied` |

## 範囲外・残件

- #775 の正確算術（有理数・区間）・Rust Kernel（`native/math_kernel/src/tables.rs`）は未実装。このスライスは Python 標準ライブラリの `Fraction` で代替する。
- 未実装の演算: `FILTER_TYPED`、`LOOKUP_NEAREST`、`JOIN_EQ`、`SORT`、`ARGMIN`、`ARGMAX`、`NORMALIZE_DIST`、`TRANSITION_STEP`、キャッシュ、永続化（ArtifactStore 経由）。
- 未知の遷移質量を区間で返す処理（確率0として消さない区間演算）は未実装。このスライスは確率の合計1を必須とし、合計がずれたら拒否する。
- `config/numeric_table_v1.schema.json` は未作成。
- 性能（p50/p95/RSS/alloc）の計測は未実施。
- 実行経路（推論・探索・LLM Command）への接続は #777 / #781 の担当。
- `schema/version` `compute.table/v1` は JSON 出力を作る段階で定める。このスライスは Python の値だけを返す。
