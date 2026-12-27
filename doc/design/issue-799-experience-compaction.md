Spec-Status: READY
Depends-On: #793（RetentionValueVector・HardProtection・project_retention_value）、#796（ReservoirCandidate）。#164（完全一致の重複除去）と #788（削除の実行）は上書きしない。
Decision-Gaps: 保存層への接続と、原本の物理削除は本Issueの範囲外。閾値は初期値で、実データでの調整は未実施。
Parent: #165。

# Issue #799 Near-duplicate Prototype Compaction

## 要約

ほぼ同じ「普通の成功」の Experience をまとめ、代表1件と統計（prototype）にします。失敗・判定の割れ・回帰参照・希少な事象は原本を残します。このモジュールは原本を削除しません。削除してよい候補の一覧（`removable_ids`）を、索引の公開に成功した後で返すだけです。

## 目的

似た成功 frame を大量に残すことを避けます。同時に、後から学ぶ価値がある少数の経験を圧縮で失わないようにします。

## 範囲

- 新規: `src/ai_game_player/experience_compaction.py`
- 新規: `tests/test_experience_compaction.py`
- 新規: `config/experience_prototype_v1.schema.json`
- `replay_reservoir.py` と `retention_value.py` は変更せず、型と投影を再利用します。
- LLM・VLM・ネットワークは使いません。heavy な model も呼びません。

## 入力

`CompactionItem` は #796 の `ReservoirCandidate` を1つ持ちます。class・価値・保護・bytes・digest は candidate が正本です。追加する項目は次の通りです。

| 項目 | 内容 |
|---|---|
| `outcome` | `success`・`failure`・`no_effect`・`unknown` |
| `schema_version` | Experience の schema 版（game の版を含めて区別したい場合は呼出元が入れます） |
| `coordinate_space` | 座標と scene の意味の互換単位 |
| `observed_at_ms` | 観測時刻（ms） |
| `safety_event` | #793 の event 重大度の名前。無ければ `none` |
| `perceptual_hash` | 任意。`PerceptualHasher` の dHash（16桁の16進） |
| `state_key` | 任意。正規化済みの状態キー |

## 処理の流れ

```mermaid
flowchart TD
  A[候補] --> B{削除の強制}
  B -- あり --> X[excluded 統計にも数えない]
  B -- なし --> C{保護または外れ値}
  C -- はい --> R[retained 原本を保持]
  C -- いいえ --> D[scope ごとの bucket]
  D --> E[leader 法で割当て]
  E --> F[medoid と半径の確認]
  F --> P[prototype と manifest]
  P --> Q[検査して atomic に公開]
  Q --> M[removable_ids を返す]
```

### 1. 除外と保持

- 削除の強制（`privacy_delete_required`・`user_delete`）がある digest の群は `excluded` にします。prototype の件数・digest 要約・histogram にも数えません。同じ digest に保持の強制もある場合は `ExperienceCompactionError` で拒否します（#796 と同じ扱い）。
- 次の候補は原本を保持します（`retained`、理由つき）。

| 理由 | 条件 |
|---|---|
| `protected` | 保持の強制（protected・pinned・live 参照・legal・user_keep） |
| `non_ordinary_class` | class が `ordinary_success` 以外（失敗・回復・不一致・回帰・希少・未分類） |
| `outcome_not_success` | outcome が `success` 以外 |
| `safety_event` | `safety_event` が `none` 以外 |
| `regression_referenced` | regression の価値が 0 より大きい |
| `high_disagreement` | 不一致量が閾値以上 |
| `high_failure_value` | failure の価値が閾値（0.35）以上。成功でも再現性が満点なら約0.3になるため、それより上に置く |
| `rare` | rarity が閾値以上 |
| `no_similarity_evidence` | `perceptual_hash` も `state_key` も無い（距離の確信が足りない） |

unknown の軸は 0 とみなしません。unknown はマージを止めませんが、value_summary の平均に含めず、既知の件数を別に出します。

### 2. bucket（cross-scope の誤マージを防ぐ）

bucket のキーは `(game, scene, schema_version, coordinate_space, privacy_class, artifact_type, 距離の方式と版, state_key)` です。bucket を跨いで比較しないため、scope の違う経験は構造上まとまりません。

### 3. 類似の段階

1. `state_key` が同じことを bucket の条件にします。
2. `perceptual_hash` があれば、距離は `1 - PerceptualHasher.similarity` です（方式 `dhash64-v1`）。
3. hash が無く `state_key` だけなら、同じ bucket の距離は 0 です（方式 `state-key-v1`）。
4. 距離が `merge_distance` 以下ならまとめます。`merge_distance` を超え `ambiguous_distance` 以下なら、確信が足りないので原本を保持します（`ambiguous_distance`）。

embedding による追加比較は、今は使いません（利用できる特徴が無いためです）。

### 4. クラスタリング（有界・決定論的）

- bucket は固定順に処理し、bucket 内は `sha256(seed + stable_id)` の順に並べます。入力の順序は結果に影響しません。
- leader 法で割り当てます。1件を比べる相手は、bucket 内の leader 最大 `max_leaders` 件です。単連結（chain）は使いません。
- 上限は `max_items`（超える入力は拒否）、`max_leaders`、`max_cluster_size`、`max_comparisons`、`max_outlier_refs` です。上限で処理できない候補は原本を保持します（`leader_limit`・`budget_exhausted`）。
- 代表は medoid（他の member への距離の合計が最小。同点は stable_id が最小）です。leader や代表との距離だけでは、member 同士が閾値の2倍まで離れます。そこで代表から近い順に確認し、採用済みの全員と `merge_distance` 以内の member だけを残します。代表から遠いものは `beyond_representative_radius`、他の member から遠いものは `beyond_cluster_diameter` で原本を保持します。この確認は medoid 用の距離表を使うため、比較回数は増えません。
- 残った member が `min_members` 未満のクラスタは prototype にしません（`below_min_members`）。

### 5. prototype と manifest

- `ExperiencePrototype` は Issue の v1 項目を持ちます。member の一覧は持たず、件数とソートした digest の sha256 にします。
- `outcome_histogram` は member の分布です。`failure_count`・`disagreement_count` は、同じ game・scene・schema・座標系で代表の近く（`merge_distance` 以内）に残した原本の件数です。件数は参照の上限では打ち切りません（比較予算 `max_comparisons` の範囲で数えます）。`retained_outlier_refs` はその原本の参照です（失敗・不一致を優先し、最大 `max_outlier_refs` 件）。全原本の一覧は manifest にあります。
- `CompactionManifest` は版、値 policy と圧縮 policy の版、直前の manifest_id を持ちます。さらに member から prototype への対応、retained（理由つき）、excluded、`removable_ids`、比較レポートを持ちます。
- `removable_ids` は prototype の member から代表を除いたものです。代表・外れ値・保護対象は入りません。
- manifest_id は内容の sha256 です。同じ入力と同じ policy なら同じ値になります。

### 6. 公開と rollback

`publish_compaction(manifest, directory)` は manifest を検査し、`manifests/<manifest_id>.json` を一時ファイルと `os.replace` で書きます。最後に `current.json` を同じ方法で置き換えます。成功した後にだけ `removable_ids` を返します。途中で失敗した場合、`current.json` は以前のままです。このとき何も返さず例外にします。参照されない manifest が残る場合もあります。名前は内容で決まるため、再試行は同じ内容の上書きです。`rollback_compaction(directory)` は `current.json` を直前の manifest に戻します。直前 ID の確認から置換まで（rollback も同じ）は、`.publish.lock` のプロセス間ロックで排他にします。取得できない場合は `TimeoutError` です。壊れた `current.json` は `ExperienceCompactionError` にします。

`validate_manifest` は、JSON Schema で表せない `distance_summary` の mean≦max と、`first_seen_ms`≦`last_seen_ms` も検査します。

原本を削除しないため、rollback 後も全原本が残ります。呼出元が削除した後の rollback は、原本を復元できません。

## 評価項目（compaction 前後）

manifest の report に次を出します。bytes の削減量は「`removable_ids` を削除した場合」の量で、実削除の結果ではありません。

- 件数と bytes（前・後）、class・game・scene の分布（前・後）
- failure・disagreement・regression・希少の保持数と総数
- 値 score の平均と既知件数（前・後）
- `coverage`: 削除候補の件数と、代表までの最大距離（`merge_distance` 以下）。比較回数は manifest の `comparisons`

## テスト

| 受入条件 | 試験 |
|---|---|
| 有界な近似重複クラスタ | `test_near_duplicates_become_one_prototype`、`test_work_is_bounded`、`test_input_over_limit_is_rejected` |
| schema | `test_prototype_matches_schema` |
| failure・disagreement・regression の保護 | `test_informative_items_are_retained` |
| 保護・削除の強制 | `test_protected_and_forced_delete` |
| cross-scope の誤マージ拒否 | `test_scope_differences_never_merge` |
| 公開前に原本を消さない | `test_publish_failure_keeps_previous_manifest` |
| 前後の比較 | `test_report_compares_before_and_after` |
| rollback・版・provenance | `test_publish_and_rollback` |
| false merge・false split の負例 | `test_false_merge_and_false_split` |
| 決定論 | `test_shuffled_input_gives_same_manifest` |

## 代替案

| 案 | 内容 | 判定 |
|---|---|---|
| A | 単連結でまとめる | 不採用。似た画面が鎖状につながり、遠いものが混ざります |
| B | 全ペアの距離で階層クラスタ | 不採用。件数の2乗の比較になります |
| C（採用） | leader 法の後、medoid を選び、全組が閾値内の member を残す | 比較回数に上限を置け、直径も閾値内に収まります |

## 残件

- 保存層（実 Experience の読込み、原本の削除、#788 の GC）への接続は未実装です。
- #37・#173 の Replay/Regression 評価との接続は未実施です。必要な case は原本を保持することで残します。
- 閾値（距離 0.06 など）は初期値で、実ゲームの画面で false merge 率を測っていません。
- 増分更新（追加分だけの再圧縮）は未実装です。
