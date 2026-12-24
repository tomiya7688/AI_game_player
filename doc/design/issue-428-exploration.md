# Issue #428 Exploration Randomizer（候補集合の中の有界な探索）

- Spec-Status: READY
- Depends-On: なし（#419・#409への結果の返却は残件）
- Decision-Gaps: なし（未確定だった点は本書の「決定事項」で決めた）
- Parent: なし

## 要約

- 目的: 同じ状態・同じ候補で常に同じ判断を返し、同じ失敗（同じ行動、無効果、同じ回復）を繰り返すことを防ぐ。探索は安全で有効な候補の中だけで行う。
- 状態: 今回のスライスは純粋な選択coreだけを実装する。実行経路への接続は行わない。
- 最終確認日: 2026-12-24
- 関連:
  - `src/ai_game_player/exploration_randomizer.py`（選択core）
  - `tests/test_exploration_randomizer.py`（試験）
  - `src/ai_game_player/action_safety.py`（`SafetyStatus`）
  - `src/ai_game_player/models.py`（`ActionCandidate`）
  - `src/ai_game_player/candidate_identity.py`（`MAX_CANDIDATES`）
  - #419 Knowledge update、#409 utility estimator（結果の返却先。残件）

## 賢者ミスクへの寄与

直接の寄与は中立寄りである。賢者ミスクの人間に近い判断は、同じ失敗へ固定化しないことで改善しうる。ただし探索は安全で有効な候補の中に限り、安全判定と候補の境界は変えない。探索の結果は判断の根拠を残す形で記録する前提なので、人間が後から検証できる。

## 現状

- 判断は、同じ状態と同じ候補なら常に同じ行動を選ぶ。低い温度や固定ルールと組み合わさると、誤った局所最適へ固定される。
- 候補の安全判定は `SafetyStatus`（SAFE、SUSPICIOUS、BLOCK）と `ActionCandidate.dangerous` で表される。
- 探索を導入する仕組みは存在しない。

## 目標

- 安全で有効な候補集合の中だけで、状況に応じて探索量を変える純粋な選択関数を用意する。
- 強さ0（OFF）と、きっかけが無い場合は、元の選択と同じ結果にする。
- 乱数は引数の seed だけから決まり、同じ入力と seed なら同じ結果にする。
- 選んだ理由・seed・方針の版を結果に含め、後で Journal へ残せるようにする。

## 今回のスライス

- 含む: 強さの4段階（OFF、LOW、STANDARD、HIGH。既定はLOW）、探索のきっかけと抑制の判定、適格候補の絞り込み、スコア窓内の重み付き抽選、方針の版の定数、結果の型。
- 含まない: 実行経路への接続、Journalへの書き込み、#419・#409への返却、詳細設定（epsilon、温度、top-k、cooldown等の上書き）、bandit・RL、実機での評価。
- 変更しない: `src/ai_game_player/windows_input.py`、`condition_list_*.py`、既存の安全判定。

## 入出力と上限

### 入力

```python
choose_exploration(
    candidates, baseline_action_id, allowed_action_ids, safety, scores,
    *, strength, context, min_reliability, seed,
) -> ExplorationResult
```

- 責務: 与えられた候補集合から、元の選択（baseline）を探索するか、探索して別の候補を選ぶかを決める。
- 引数:
  - `candidates`: `Sequence[ActionCandidate]`。行動候補の一覧。
  - `baseline_action_id`: 元の選択の行動ID。
  - `allowed_action_ids`: `frozenset[str]`。許可された行動ID。
  - `safety`: `Mapping[str, SafetyStatus]`。行動IDごとの安全判定。
  - `scores`: `Mapping[str, float]`。行動IDごとの有効度（大きいほど良い）。
  - `strength`: `ExplorationStrength`。探索の強さ。
  - `context`: `ExplorationContext`。探索のきっかけ・抑制の事実。
  - `min_reliability`: 0から1の値。これ未満の候補は選ばない。
  - `seed`: `int`（bool不可）。乱数の種。
- 戻り値: `ExplorationResult`（`action_id: str | None`、`explored: bool`、`reason: str`、`seed: int`、`policy_version: str`、`strength: str`）。

### 上限

- `candidates` は `MAX_CANDIDATES`（128）以下。超えたら `ValueError`。
- 乱数は `random.Random(seed)` を1回作るだけ。グローバルの乱数は使わない。

### 探索の強さと確率

| 強さ | 探索の確率の上限 | スコア窓（baselineの最大有効度からの差） | softmax温度 |
| --- | --- | --- | --- |
| OFF | 0 | 0 | なし |
| LOW | 0.10 | 0.05 | 0.10 |
| STANDARD | 0.25 | 0.15 | 0.20 |
| HIGH | 0.50 | 0.30 | 0.50 |

- 値は `POLICY_VERSION = "exploration_randomizer/v1"` の表定数とする。変更時は版を上げる。
- きっかけ（1件以上で探索の確率が上限になる）: 連続する失敗（`repeated_failures`）、無効果の継続（`no_effect_streak`）。
- 抑制（確率を0にする）: 高リスク（`high_risk`）、安定した進行（`stable_progress`）。高リスクは自動で無効化する。
- 失敗した行動（`failed_action_ids`）の重みは0.25倍にする。

## 決定事項

1. 適格な候補は、次をすべて満たすものだけ。
   - `allowed_action_ids` に含まれる。
   - `candidates` に含まれる（重複IDは入力エラー）。
   - `safety` が `SafetyStatus.SAFE` である（SUSPICIOUS、BLOCK、欠損は除外）。
   - `dangerous` が `False`。
   - `confidence >= min_reliability`。
   - `scores` に有限の値がある。
2. baseline が適格でない場合は、強さに関係なく `action_id=None`、`reason="baseline_ineligible"` を返す。OFF でも安全でない行動を通さないため。呼び出し側はこの結果で行動を実行しない。
3. 入力エラーは `ValueError` を送出する（fail-closed）。
   - baseline が候補にない、または baseline の有効度がない。
   - 行動IDの重複。
   - 候補数が `MAX_CANDIDATES` を超える。
   - seed が int 以外、または bool。
   - `min_reliability` が有限かつ0から1の範囲外。
   - 強さが `ExplorationStrength` でない。
   - 有効度が有限でない値。
4. 探索しない条件（baseline を返し `explored=False`）: 強さがOFF、きっかけが0、高リスク、安定した進行、乱数が確率に達しない、適格な代替が無い、抽選の結果が baseline。
5. 探索の抽選: 適格候補のうち、最大有効度からスコア窓内にあるものを対象とし、`exp((score - top) / temperature) * 失敗係数` の重みで重み付き抽選する。
6. 乱数の消費順: 先に探索するかの一様乱数を1回、次に抽選の一様乱数を1回使う。同じ seed なら同じ結果になる。
7. `explored` は、選んだ行動が baseline と違う場合だけ `True`。

## 受入条件ごとの試験

`tests/test_exploration_randomizer.py` で次を確認する。試験関数には日本語のJSON風コメントを付ける。

| 完了条件（Issue #428） | 試験 |
| --- | --- |
| OFF/LOW/STANDARD/HIGHの4段階がある | `test_strength_has_four_levels_in_order` |
| default LOWがある | `test_default_strength_is_low` |
| allowed/safe candidateだけを探索する | `test_unsafe_or_disallowed_candidates_are_never_chosen`（BLOCK、SUSPICIOUS、allowed外、dangerous、低reliability、safety欠損、スコア窓外を多数のseedで確認） |
| repetition/no-effectで探索を増やせる | `test_repeated_failure_enables_exploration_only_with_trigger` |
| progress/high-riskで探索を減らせる | `test_stable_progress_and_high_risk_suppress_exploration` |
| randomized tie-breakまたはweighted samplingを実装できる | `test_weighted_sampling_reaches_each_alternative`（窓内の代替BとCの両方に届く） |
| Advancedでepsilon/temperature/score window等を調整できる | 残件（今回は表定数のみ） |
| exploration reason/seed/policy versionをJournalへ残せる | `test_result_reports_reason_seed_and_policy_version` |
| #419/#409へexploration outcomeを返せる | 残件（結果型は返却に使える形だが接続は未実装） |
| fixed seedでdeterministic testできる | `test_same_seed_gives_same_result` |
| repeated deterministic failureから別safe Actionを試せるfixture testがある | `test_repeated_failure_can_try_other_safe_action`（HIGH、きっかけあり、baselineが失敗、別の安全な候補を少なくとも1つのseedで選ぶ） |
| 強さ0では元の選択と同じ | `test_off_and_untriggered_return_baseline_for_all_seeds` |
| 候補集合の外を選ばない | `test_unsafe_or_disallowed_candidates_are_never_chosen` |
| baseline不適格時は何も選ばない | `test_ineligible_baseline_returns_no_action_even_when_off` |
| 入力エラーは例外（fail-closed） | `test_invalid_inputs_raise_value_error` |

試験は、何もしない実装（常にbaselineを返す）が失敗するように、きっかけあり・HIGHで別候補が選ばれることを必ず確かめる。

## 制約・未決事項

- 残件: Advanced設定（epsilon、温度、top-k、cooldown、success decay、per game/scene override）の上書き。
- 残件: 実行経路への接続、Journal（`exploration reason/seed/policy_version`）への記録、#419・#409への結果返却。
- 残件: 実ゲームでの効果測定。今回の試験は純粋関数の性質の確認のみで、ゲームの成果は主張しない。
- 制約: 乱数は標準ライブラリの `random.Random` を使う。暗号用途ではない。
