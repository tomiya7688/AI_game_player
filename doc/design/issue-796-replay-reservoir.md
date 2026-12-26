Spec-Status: READY
Depends-On: #793（RetentionValueVector・RetentionCost・HardProtection・project_retention_value）。#164（重複除去）と #788/#225（privacy・live・protected の正本）は上書きしない。
Decision-Gaps: 保護・live・privacy の正本は本Selectorでは決めない。強制 keep/delete は入力の HardProtection をそのまま使う。
Parent: #165。

# Issue #796 Fixed Replay Reservoir（固定容量の Replay 集合選択）

## 目的

Experience を多数保存したあとも、上限（件数・bytes）を守りながら、失敗・回復・判定の割れ・回帰参照・希少事象を残せる固定容量の Replay 集合を選びます。価値は #793 の RetentionValueVector を versioned policy で投影した値を使い、容量は storage cost（bytes）を独立した軸として扱います。

## 範囲

- 新規: `src/ai_game_player/replay_reservoir.py`（policy・候補・選択・増分索引・報告）
- 新規: `tests/test_replay_reservoir.py`（決定論・境界・負例・増分と参照の一致・schema 適合）
- 新規: `config/replay_reservoir_policy_v1.schema.json`（policy の辞書表現の schema）
- 既存ファイルは変更しない。保存層・削除実行・Training sampler へは接続しない。
- LLM・VLM・ネットワーク・ファイル入出力は使わない。

## 入力と上限

| 項目 | 内容 |
|---|---|
| `ReservoirCandidate` | `stable_id`（空でない文字列・256文字以下）、`digest`（同一内容判定用、空でない文字列）、`class_name`（下記の固定表）、`game_id`・`scene_id`（空でない文字列）、`vector`（RetentionValueVector）、`cost`（RetentionCost。`storage_cost_bytes` を使う）、`protection`（HardProtection または None） |
| class の固定表 | `failure_recovery`、`disagreement`、`regression`、`rare_event`、`ordinary_success`、`unknown`（未分類） |
| `ReplayReservoirPolicy` | `max_items`（1以上100000以下）、`max_bytes`（1以上）、`max_item_bytes`（1以上 max_bytes 以下。大きい成果物の上限）、`min_items_by_class`（class 別の下限件数）、`max_fraction_by_class`・`max_fraction_by_game`・`max_fraction_by_scene`（0〜1。上限件数は `floor(割合 × max_items)`）、`unknown_score_prior`（0〜1。順位づけ専用。既定 0.5）、`value_policy_ref`（使う RetentionValuePolicy の version）、`seed`（空でなく、UTF-8 に変換できる文字列） |

検証: 下限件数の合計は `max_items` 以下、下限は上限件数以下、割合は 0〜1 の有限値、bool と非数値は拒否します。候補の `class_name` が固定表にない場合、重複 `stable_id` がある場合は拒否します。

## 選択の処理

1. **同じ digest の群**（強制削除を含む候補も含めて集める）
   - 群のどれかに `privacy_delete_required` または `user_delete` が立つ場合は、**群ごと除外**して報告します（同じ内容のコピーを残すと privacy 削除の意味がなくなるため。安全側の既定）。
   - ただし、同じ群に保持（keep）と削除（delete）の強制が同時にある場合は、どちらも覆さず **`ReplayReservoirError` で拒否**します（digest と両側の stable_id をエラー文に入れる。#793 と同じ扱い。運用上の優先順位は未決）。
   - 群に強制保持（keep）の候補がある場合は、keep の候補を全部残し、keep でない候補は重複として落とします。keep の候補は重複除去で落としません。
   - 群に keep が無い場合は、`stable_id` が最小の候補だけを残します。
2. `project_retention_value`（#793）で投影する。`forced_action` が keep の候補は **強制保持**として予算の外に置く（件数・bytes に数えず、報告の別欄に出す）。
3. `cost.storage_cost_bytes > max_item_bytes` の候補は **大きい成果物**として予算対象から外し、報告に残す（後続の compaction で metadata だけに落とす対象）。
4. 残りを順位づけします。キーは次の並び（前の項目が同じ時だけ次で比べる）です。
   - `-score`：score が無い（unknown）候補は `unknown_score_prior` を使う。価値0として扱わず、既知の0.0より上に並ぶことがあります（報告は「prior で並べた」と区別します）。
   - `(diversity の有無, -diversity)`：diversity は score と別の軸。既知の候補を先に、大きい順に並べる。unknown の候補は既知の候補の後ろに置く（0 として比べない）。
   - `storage_cost_bytes` の昇順（bytes は score と別の軸。同点時だけ効く）。
   - `sha256(seed + "\0" + stable_id)` の昇順（決定的な tie-break）。
   - `stable_id` の昇順。
   - すべての値は `(有無フラグ, 値)` の形にして、None を比べない。
5. **class 下限**：固定表の順に、各 class で順位の高い候補から下限件数まで、件数・bytes・game/scene/class の上限に収まるものを選ぶ。収まらない分は `floor_shortfall` に記録する。
6. **残容量**：順位の高い順に、件数・bytes・game/scene/class の上限に収まる候補を greedy に選ぶ。収まらない候補は飛ばして次へ進む。
7. 結果は、強制保持・選択・各種の除外理由・件数と bytes の before/after（class・game・scene 別）を `ReservoirResult` に返す。

同じ入力・同じ `seed`・同じ policy なら同じ結果になります（純粋関数）。

## 増分更新

`ReplayReservoirIndex` は候補を1件ずつ `add` し、順位キーを二分挿入で保つ（新規追加ごとの全履歴フル sort を避ける）。`select()` は保持している順位列から、参照版と同じ選択規則を適用する。投影は index が持つ value policy で行うため、`rebuild(policy, value_policy)` で value policy を変えた時は保存済みの候補（vector）から全件を再投影します。呼出し条件は `policy.value_policy_ref` と `value_policy.version` が一致することです。一致しない時は拒否します。再構築は一時的な索引で全候補を組み直し、成功した時だけ policy と索引をまとめて置き換えます。途中で失敗しても元の索引は変わりません。同じ digest に保持（keep）と削除（delete）の強制が同時に立つ候補は、`add()` で `ReplayReservoirError` にして索引へ入れません。

参照版 `select_replay_reservoir` は全候補を毎回 sort して選ぶ独立実装です。試験では、入力順をシャッフルした多数の候補（同じ値のキー、None を含む候補を含む）で、増分版と参照版の結果が一致することを確かめます。`rebuild` 後の増分版と、新しい policy での参照版も一致させます。

## 投影（value policy）

価値は #793 の `RetentionValuePolicy` を通す。policy の version（`value_policy.version`）が `value_policy_ref` と一致しないと拒否します。vector は保存するが score は保存しないため、policy version を変えれば同じ vector から再計算できます。

## テスト

| 受入条件 | 試験 |
|---|---|
| 大量の ordinary success と少数の failure で failure が残る | `test_failures_survive_many_ordinary_successes` |
| rare class の下限が効く | `test_class_floor_keeps_rare_items` |
| game/scene の上限が全容量を独占させない | `test_game_and_scene_caps_limit_monopoly` |
| 巨大な高価値成果物で budget が破綻しない | `test_huge_artifact_is_excluded_and_budget_holds` |
| unknown score の候補が既知の 0.0 の候補より残る（下限に頼らない） | `test_unknown_scores_rank_above_known_zero` |
| 全軸 unknown の vector を拒否せず扱う | `test_all_unknown_vector_is_handled` |
| 同じ seed・入力で同じ選択 | `test_same_seed_is_deterministic` |
| 増分更新と参照版が一致する（入力順シャッフル・同値・None を含む） | `test_incremental_matches_reference` |
| rebuild 後の増分版と新 policy の参照版が一致する | `test_rebuild_matches_reference_with_new_policy` |
| max_items・max_bytes を守る | `test_budget_limits_hold` |
| value policy version 変更で再計算できる（版が合わない時は拒否） | `test_rebuild_matches_reference_with_new_policy`、`NegativeTests.test_value_policy_version_mismatch_is_rejected` |
| 強制削除・強制保持を破らない（群の扱いを含む） | `test_forced_delete_and_keep_are_respected`、`test_duplicate_group_keeps_forced_and_drops_delete_group` |
| 同じ digest の群で keep を落とさない | `test_duplicate_group_keeps_forced_and_drops_delete_group` |
| 同じ digest に keep と delete が同時にあれば拒否（参照版・増分版とも） | `ProtectionAndDuplicateTests.test_keep_and_delete_in_same_digest_is_rejected` |
| `to_dict()` が schema に適合し、範囲外・欠落を拒否する | `SchemaTests` |
| 負例（不正 class・重複 id・不正な上限・下限合計超過・policy version 不一致） | `NegativeTests` |
| 偏りの報告と before/after の bytes | `test_report_shows_composition_before_and_after` |

## 代替案

| 案 | 内容 | 判定 |
|---|---|---|
| A | value / bytes の比で並べる | 不採用。大きい高価値成果物が先に落ち、件数の偏りも防げない |
| B | 全履歴を毎回 sort する | 不採用。増分の要件に合わない。参照版としてのみ使う |
| C | unknown score を価値 0 として既知より下に置く | 不採用。既知の 0.0 より下になり、#793 の unknown 規則に反する |
| D（採用） | 強制条件 → 下限 → 残容量 greedy。score・diversity・bytes を別軸にし、unknown は prior で並べる | 採用。説明可能で決定的 |

## 制約

- 重み・上限割合・prior（0.5）は初期値で、実測による調整は後続です。
- 候補の入力は呼出元が有界な件数で渡します（履歴全体を読まない）。
- 増分版は「全件 sort しない」を満たしますが、候補プールはメモリに残すため、有界化は未実装です。

## 残件

- per_game_floor・per_scene_floor・recent_window_floor は未実装です（Issue 本文で任意とされているため。必要になった時点で policy に追加します）。
- 候補プールの有界化（選ばれなかった候補の破棄）は未実装です。破棄して良いことの証明（支配関係）が必要で、本件では確認していません。Issue の完了条件「deterministic/incremental」は、増分（全件 sort なし）まで満たし、有界化は未実装として報告します。
- 同じ digest に保持と削除の強制が同時にある場合の運用上の優先順位は未決です（現在は拒否します）。
- near-duplicate のクラスタ化・prototype 化は範囲外（Issue の非対象）です。
- 保存層への接続、削除の実行、Training sampler は範囲外です。
- 実 Experience の metadata からの変換（#793 の残件と同じ）は接続 Issue で行います。
- 保持構成の before/after は、入力の候補集合に対する報告であり、実保存の量ではありません。
