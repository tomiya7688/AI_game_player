Spec-Status: READY
Depends-On: なし。#169 の training_value は任意ヒントとして受けるだけで、未完でも動く。
Decision-Gaps: 削除順への接続（#796 reservoir、#799 compaction）は本Issueの範囲外。保持と削除の強制条件が同時に立つ場合は例外にする（下記「残件」）。
Parent: #165。

# Issue #793 RetentionValueVector（保存価値のベクトル化）

## 目的

Experience の「保存し続ける価値」を、単一の曖昧な score ではなく、出典付きの RetentionValueVector として計算します。各軸は 0〜1 の値か unknown（null）を区別し、unknown を 0 として扱いません。保存コスト・成果物種別・privacy・age は価値に含めず、選択 Policy の入力として分けます。

## 賢者ミスクへの寄与

保存価値を軸ごとに分けると、「失敗が多い」「珍しい」「判定が割れた」「回帰に使われた」などの理由を個別に説明できます。単一の score に混ぜないため、後から重みを変えても元の根拠が残り、判断の説明と見直しがしやすくなります。

## 範囲

- 新規: `src/ai_game_player/retention_value.py`（計算・検証・policy 投影）
- 新規: `tests/test_retention_value.py`（受入条件ごとの単体試験）
- 新規: `config/retention_value_v1.schema.json`（vector の schema）
- 既存ファイルは変更しない。retention_collector.py・runtime/retention_adapter.py へは接続しない。
- LLM・VLM を呼ばず、ネットワークも使わない。

## Value Vector v1

| 軸 | 意味 | 計算（既存 metadata から） | unknown になる条件 |
|---|---|---|---|
| rarity | game/scene/event/action/outcome の bucket 内の希少性 | `1 / bucket_count` を 0〜1 に収める | `bucket_count` が無い |
| failure_value | failure・recovery・safety_reject・no_effect 等の重大度と再現性の合成 | `0.7 × 重大度 + 0.3 × 再現性` | 重大度または再現性が無い、再現性の要素に unknown がある |
| disagreement | 認識器・provider・評価器の判定の割れ具合 | `1 − 最多ラベルの件数 / 件数`（件数 2 以上、16 以下） | 判定が 2 件未満 |
| regression_value | Regression/Test Family が参照しているか | `min(1, 件数 / 3)` | 参照件数が無い（0 件は 0 と記録する） |
| reproducibility | seed・frame・artifact・version が揃っているか | 真の数 ÷ 4 | いずれかの要素が unknown または欠落 |
| diversity_contribution | reservoir 内の近傍との距離 | 入力された距離（0〜1） | 距離が無い |
| training_value_hint | #169 の training_value（任意） | 入力をそのまま保持。score には使わない | 未提供 |
| confidence | 既知の軸数 ÷ 6 | 派生値 | 常に値あり |
| evidence_count | 既知の軸数 | 派生値 | 常に値あり |
| source_refs | 値の根拠になった出典（1〜32 件、各 256 文字以下） | 入力を保持 | 必須（無ければ拒否） |
| policy_version | 計算規則の版 | `retention-value-v1` | 常に値あり |

重大度は固定表（none 0.0、no_effect 0.2、recovery 0.6、safety_reject 0.8、failure 1.0）で決めます。表にない種別は拒否します。

## 入力と検証

`compute_retention_value(metadata, training_value_hint=None)` は次だけを受け付けます。

- 許可キー: `bucket_count`、`event_severity`、`judgements`、`regression_refs`、`reproducibility`、`nearest_distance`、`source_refs`。
- 禁止キー: `storage_cost_bytes`、`artifact_type`、`privacy_class`、`age_ms`。価値の入力に含めると拒否します。
- 未知キーは拒否します。bool・NaN・無限大・範囲外・過大な件数は拒否します。
- 履歴全体を走査しません。入力は 1 件の metadata と有界な列だけです。
- 同じ入力は同じ vector になります（純粋関数）。

## Policy 投影

`RetentionValuePolicy(version, weights, floors, caps)` で vector を投影します。

- score は既知の軸だけの重み付き平均です。既知の軸が無ければ None（0 ではない）にします。
- `known_weight_ratio` で、既知の軸が全体の重みのどれだけを占めるかを示します。
- floors・caps は軸ごとに値を挟みます。
- training_value_hint は既定の重みに含めません。
- 保護フラグは `HardProtection` で渡します。`protected`・`pinned`・`live_reference`・`legal_restriction`・`user_keep` は keep、`privacy_delete_required`・`user_delete` は delete を強制します。強制は score で覆しません。結果の `forced_action` を選択層が先に見ます。
- 保持と削除の強制が同時に立つ場合は `RetentionValueError` にします。
- `protection` は `None` か `HardProtection` だけを受け付けます。`None` は保護なし（何も立たない `HardProtection`）として扱います。空の dict や 0 など他の型は保護を省かず、`RetentionValueError` にします。
- weights は非負で、合計が正かつ有限（`math.isfinite`）である必要があります。合計が無限大になる値（例: `1e308` を2軸に入れる）は `RetentionPolicyError` にします。
- `RetentionCost` は投影結果に `cost` として添えるだけで、score には使いません。

## 受入条件との対応

| 完了条件・試験 | 試験（tests/test_retention_value.py） |
|---|---|
| versioned schema がある | `SchemaTests`（to_dict が schema に適合、範囲外・欠落を拒否） |
| 各軸の意味・範囲・unknown が定義されている | 本文の表。`UnknownTests` |
| #169 training value と分離している | `TrainingHintTests`（hint の変更で他軸と score が変わらない） |
| deterministic scorer がある | `DeterminismTests` |
| 強制条件を score で上書きしない | `PolicyProjectionTests.test_protection_forces_keep_without_overriding_score` |
| policy 投影が versioned | `PolicyProjectionTests.test_projection_is_versioned_and_bounded` |
| provenance を保持する | `ProvenanceAndCostSeparationTests.test_source_refs_are_preserved` |
| unit・negative test がある | `AxisIsolationTests`、`MalformedInputTests`、`VectorContractTests` |
| 不正・非有限 metadata を拒否する | `MalformedInputTests` |
| 巨大 artifact で価値が bytes により下がらない | `ProvenanceAndCostSeparationTests.test_huge_artifact_cost_does_not_lower_value` |
| 同型の成功が rarity で下がる、低 confidence を 0 と断定しない | `AxisIsolationTests.test_rare_bucket_raises_rarity_only`、`UnknownTests` |

## 代替案

| 案 | 内容 | 判定 |
|---|---|---|
| A | 単一 score を永続化する | 不採用。根拠が消え、重みを変えると判断の説明ができない |
| B | 各軸を 0 で埋める | 不採用。unknown と「価値なし」が区別できない |
| C | 保存コストを score に混ぜる | 不採用。大容量の failure が保存コストだけで最下位になる |
| D（採用） | 軸ごとに unknown を区別して保持し、policy で投影する | 採用。根拠を残し、重みを version で変えられる |

## 制約

- 重みと閾値は初期値で、実測による調整は後続の作業で行います。
- 数値は決定論的な固定規則で、学習はしません。

## 残件

- 削除順への接続（#796 reservoir 選択）と、近傍距離の更新（最終選択時）は後続です。
- 保持と削除の強制が同時に立つ場合の扱いは、現状は例外にしています。運用上の優先順位は別途決める必要があります。
- 既存の Experience metadata から本 vector の入力を作る変換は、接続Issueで実装します。
