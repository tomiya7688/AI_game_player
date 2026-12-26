Spec-Status: READY
Decision-Gaps: 階層fallback・Runtime接続・実プレイ検証は残件（下記「残件」）。
Parent: #409
Last-Checked: 2026-12-25
Depends-On: #553（`method_reliability.MethodKey` と `correlation_id` の意味）。#554・#555・#713は読むだけで変更しない。

# Issue #540 Outcome由来の手法品質と校正不確実性の増分推定

## 要約

手法（認識・評価・判断の手法）の「判断の質」を、実行中に得られる証拠から増分に推定します。証拠には、すぐ得られる代理指標（Verifier、Action Safety、SelfCheckなど）と、遅れて届く実結果（Outcome、手動訂正、Replayラベル）があります。実結果が届いたら、その代理指標による推定を実結果で置き換えます。推定値は品質（quality）、不確実性（uncertainty）、件数、代理指標の偏りを別々の欄に出します。自己申告の信頼度は品質を更新しません。

## 目的と範囲

- 目的: 区分ごとに手法品質を推定し、代理指標が実結果とどれだけ一致するかを記録する。
- 範囲: 新規モジュール `src/ai_game_player/method_quality.py` と、その試験・ベンチマーク。
- 非対象: 実行経路（pipeline・perception_stage・safety_guard）への接続、区分の階層fallback、重みを使った方針（#407・#406）、校正器（#187）。

## 現状調査

- `method_reliability.py`（#553）: `MethodKey`（手法・版・提供元・モデル・前処理）、`validate_identifier` 系の検査、`correlation_id` の意味（同じ観測に由来する票）を持ちます。`MethodKey` と `correlation_id` の意味を再利用します。
- `method_reliability.group_evidence`: 現在の世代と違う証拠を stale として除外します。遅れた実結果は過去の世代の標本なので、この関数は使いません。相関のまとめは本モジュール内で `correlation_id` により行います。
- `method_reliability.MethodEvidence`: 認識の証拠（ROI・フレーム世代が必須）の型です。Outcome標本の型としては使いません。
- `light_utility.update_utility`: 時間と成果の数値EWMAで、#409本体ではありません。依存しません。
- `evidence_fusion`（#554）: 点数の統合で、品質の推定ではありません。依存しません。
- `knowledge_scope.validate_identifier`: 識別子の形式（小文字・数字・`_.:-`、128文字まで）と認証情報の混入を検査します。再利用します。
- 計画用の `PlanningRiskPolicy` 等は、この用途のリスク区分と意味が違うため使いません。リスク区分は検証済みの識別子文字列 `risk_class` として受け取ります。

## 入出力

### 入力: `QualitySample`（不変）

| フィールド | 型 | 意味 |
|---|---|---|
| `sample_id` | 識別子 | 判断1件のID（代理指標と実結果を結び付ける） |
| `method` | `MethodKey` | 手法（提供元・モデルを含むので provider はここで表す） |
| `task` | `TaskCategory` | 問題種別（#553の値を再利用） |
| `game_id` / `scene_id` | 識別子 | 区分 |
| `risk_class` | 識別子 | リスク区分（呼び出し側が与える。未指定はなし） |
| `evidence_type` | `EvidenceType` | 証拠の種類 |
| `value` | 有限な実数、0以上1以下 | 成功度（成功1.0、進展0.5、失敗・無効果0.0など） |
| `turn` | 0以上の整数 | 判断の順番（期限と追い出しに使う） |
| `correlation_id` | 識別子（任意） | 同じ出所の標本をまとめるID。省略時は `sample_id` |
| `declared_confidence` | 0以上1以下（任意） | 自己申告の信頼度。品質には使わず、校正のずれの集計だけに使う |

### 証拠の種類 `EvidenceType`

- 実結果（`is_actual` が真）: `outcome`、`manual_correction`、`replay_label`
- 代理指標（偽）: `verifier`、`action_safety`、`self_check`
- 自己申告の信頼度は種類にしません。入力の項目としてだけ受け取ります。

### 代理指標・実結果のラベルと値（`LABEL_SCORES`）

| 種類 | ラベル | 値 |
|---|---|---|
| `outcome` | success / progress / failure / no_effect | 1.0 / 0.5 / 0.0 / 0.0 |
| `verifier` | TRUST / CAUTION / REJECT | 1.0 / 0.5 / 0.0 |

その他の種類は、呼び出し側が数値 `value` を直接渡します。未知のラベルは `ValueError` です。

### 出力: `MethodQualitySnapshot`（区分ごと）

- `quality`: 品質。事前分布を含む平均（0〜1）
- `uncertainty_sd`: 品質の事後標準偏差
- `interval_low` / `interval_high`: 約95%区間（0〜1に切り詰め）
- `effective_samples`: 有効件数（相関グループの重み合計）
- `credibility`: `effective_samples / (effective_samples + PRIOR_STRENGTH)`
- `actual_count` / `proxy_count`: 実結果・代理指標の件数（相関グループ単位ではなく標本単位）
- `proxy_bias`: 代理指標と実結果の不一致率（対になった件数が0なら未確認）
- `calibration_gap`: 自己申告信頼度と実結果の平均絶対差（品質には入らない）

`quality` と `uncertainty_sd`、`calibration_gap` は別欄です。自己申告だけで変わることはありません。

## 推定の規則

1. 相関グループ: 同じ区分の同じ `correlation_id` の標本は1グループです。グループの代表は「重みが最大、同じなら新しい `turn`、同じなら `sample_id`」の標本で、その `value` と `weight` を使います。
2. 重み: 実結果は1.0、代理指標は0.5（`PROXY_WEIGHT`）。
3. 区分の集計: `S = Σ w_g·v_g`、`W = Σ w_g`。`S` と `W` は、グループの代表が変わった時だけ「引いて足す」で増分更新します。
4. 品質: `quality = (A + S) / (A + B + W)`。事前分布は `A = B = PRIOR_STRENGTH / 2`（`PRIOR_STRENGTH = 4`）。
5. 外れ値の上限: 1標本の寄与は `1 / (PRIOR_STRENGTH + W)` 以下です。値は0〜1に制限します。単発の急変は、この式で数学的に抑えられます。
6. 代理指標の補正: 同じ `sample_id` の実結果が届くと、代理指標の標本は実結果で置き換えます（同じグループ内で代表が変わる）。対になった件数と不一致を `proxy_bias` に加えます。`sample_id` は判断1件を指す必要があります。
7. 再構築: `rebuild()` は保存された標本から `S` と `W` を全件で計算し直します。増分の結果と一致することを試験で確かめます。

## 上限

| 定数 | 値 | 超えた時 |
|---|---|---|
| `MAX_BUCKETS` | 64 | 新しい区分を拒否し、`rejected_bucket_limit` を増やす |
| `MAX_SAMPLES_PER_BUCKET` | 256 | 区分内で最も古い標本（`turn`、同じなら `sample_id`）を追い出し、`evicted` を増やす |
| `MAX_PENDING` | 256 | 代理指標の件数が上限を超えたら、最も古い代理指標を追い出し、`evicted_pending` を増やす |
| `PENDING_TTL_TURNS` | 1000 | 実結果が届かないまま期限を過ぎた代理指標を削除し、`expired` を増やす |
| 保存の全体上限 | `MAX_BUCKETS × MAX_SAMPLES_PER_BUCKET` = 16384件 | `to_dict` は区分と標本をこの範囲だけ保存する。区分・標本の上限で自然に決まる |

追い出しと拒否は必ず件数を数えます。黙って消しません。

## 失敗時の扱い

| 入力・状態 | 扱い |
|---|---|
| NaN、無限大、範囲外、bool を数値として渡した | `ValueError`（状態は変えない） |
| 未知のラベル、未知の `EvidenceType` | `ValueError` |
| 同じ `sample_id` の同じ標本を再投入 | 冪等。結果を変えず `DUPLICATE` を返す |
| 同じ `sample_id` の実結果が値を変えて再投入 | `CONFLICT` を返し、結果を変えない |
| 対応する代理指標がない実結果 | 標本として追加し、`actual_without_proxy` を増やす |
| 代理指標の後に届いた代理指標 | 無視して `DUPLICATE` |
| 上限超過 | 上の表のとおり、追い出しまたは拒否と件数の記録 |

冪等性は、現在保存している標本に対してだけ保証します。追い出された標本を再投入した場合は、再び追加されます（残件）。

## 受入条件と試験

| 受入条件 | 試験（`tests/test_method_quality.py`） |
|---|---|
| actual Outcomeにより過去proxyの推定を修正 | 代理指標だけの品質が高い状態で、対応する実結果（失敗）を入れると品質が下がる。`proxy_bias` が不一致を数える |
| 相関sampleの二重カウントと単発急変を防止 | 同じ `correlation_id` のN件は有効件数1。1件の外れ値の寄与が `1/(PRIOR_STRENGTH+W)` 以下 |
| method qualityとconfidence/uncertaintyを別記し再構築可能 | 自己申告の信頼度だけを変えても `quality` が変わらない。増分結果と `rebuild()` が一致する。`to_dict`/`from_dict` の往復で同じ結果 |
| fake/negative/failure caseと上限 | NaN・範囲外・bool・未知ラベルの拒否、冪等、競合、未対応の実結果、保留の期限切れ、区分・保留・標本の各上限の追い出しと件数 |
| p50/p95/resource/overhead | `tools/benchmark_method_quality.py` で上限いっぱいの状態の追加時間を測る（単体試験には厳しいms閾値を置かない） |

## 残件

- 区分の階層fallback（細かい区分から全体へ戻す）は #409 の範囲で、未実装です。
- 代理指標の偏りに応じて重みを変えることは未実装です。`proxy_bias` は記録だけします。
- Runtime・実プレイへの接続（Outcome・Verifier・Safety からの呼び出し）は未実装です。
- 追い出された標本の再投入による二重計上の防止は、保存の範囲でだけ行います。
- 実ゲームでの p50/p95 と資源の測定は、ベンチマークを実行した環境の値だけを記録します。
