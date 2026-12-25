# Issue #713 遅延・複数行動の効果をepisodeへ関連付け、直前操作への誤帰属を防ぐ

- Spec-Status: PARTIAL（最初のスライス。Issue本文は BLOCKED で、依存の #687・#712 はこのブランチに未実装）
- Depends-On: なし（本スライスは既存の `ExecutionReceipt` だけを読む。#687・#712 には依存しない）
- Decision-Gaps: 一部（後述の「未決事項と判断」）
- Parent: #643 / #710
- 最終確認日: 2026-12-25

## 要約

- 目的: 観測された効果を、直前の行動へ決め打ちせず、同じ範囲の送信済み行動のうち期待が一致するものだけへ関連付ける。
- 状態: 最初のスライスを実装済み（純粋な関数と型）。実行経路・Runtime・学習器へは接続しない。
- 関連:
  - ソース: `src/ai_game_player/episode_effect_attribution.py`
  - 試験: `tests/test_episode_effect_attribution.py`
  - 入力: `ExecutionReceipt`（`src/ai_game_player/execution_receipt.py`）

## 賢者ミスクへの寄与

「その操作のせいで効果が出た」と言い切れない時は、言い切らずに候補と理由を残します。直前に押しただけの操作を原因にする誤りを減らし、後段の学習が誤った因果を覚えないようにします。

## 現状調査

- `OutcomeEvent`・`OutcomeEvaluator` は1回の操作の直後の結果だけを扱い、遅延した効果や複数の行動を扱いません。
- `ExpectedEffectSnapshot`（#685）と `effect_comparator`（#686）は、操作前の予測と操作後の比較を扱いますが、遅延した観測の帰属は扱いません。本スライスは `ExpectedPredicate` の述語IDだけを使い、`compare` は呼びません。
- `ExecutionReceipt` は、入力を送信したか（`input_dispatch_started`）と学習に使ってよいか（`eligible_for_learning`）を持ちます。本スライスの行動記録はこれを使います。
- #687 と #712 の設計書・実装はこのブランチに無いため、本スライスは依存しません。

## 入出力と上限

```text
record_action(receipt: ExecutionReceipt, key: EpisodeKey, sent_at_ns: int,
              expected_predicate_ids, skill_ref=None) -> SentAction | None
observe_effect(effect: ObservedEffect, history: Sequence[SentAction], *,
               window_ns: int, max_actions: int) -> AttributionBatch
```

- `record_action` は、`executed` で入力送信を確認でき、かつ `eligible_for_learning` の行動だけを `SentAction` にします。それ以外は `None` を返し、履歴に入れません。
- `observe_effect` は純粋関数です。時計、I/O、実行経路を使いません。
- 上限は呼び出し側が渡します。試験の既定は8行動・5秒（`window_ns=5秒`、`max_actions=8`）ですが、これはゲーム全体の恒久上限ではありません。
- 不正な値（bool、負の時刻、空文字、同じ述語の一致と矛盾の両立、重複する行動ID、0以下の窓や上限）は `ValueError` です。

## 関連付けの規則

1. 範囲の一致: `EpisodeKey`（対象・セッション・episode・run世代）が効果と同じ行動だけを使います。Stop・再開で世代が変われば、旧い行動は候補になりません。
2. 時間の一致: 効果より後に送った行動は除きます。効果から窓より前の行動は `outside_window_count` に数えます。
3. 上限: 窓内の行動を時刻順に並べ、新しい方から `max_actions` 件だけ使います。切り捨てた件数は `truncated_action_count` に記録します。
4. 期待の照合: 操作前の期待（述語ID）と効果の一致・矛盾だけで判定します。「最後の行動だから」という理由では候補にしません。
   - 一致し矛盾しない行動が1件で、切り捨てが無い → `SUPPORTED_ASSOCIATION`
   - 一致し矛盾しない行動が2件以上 → 全候補を `UNRESOLVED`
   - 一致するが同じ行動の期待が効果と矛盾する → `CONFLICT`（支持には数えない）
   - 一致が無い → 候補なし。`status` は `UNKNOWN`
5. 代替原因: 候補にならなかった窓内の行動は `background_action_refs` と各候補の `background_alternative_refs` に残します。
6. 確信度: `confidence_kind` は常に `uncalibrated`、`score` は `None` です。`CALIBRATED`・`VERIFIED` は名乗りません。

## fail-closed の扱い

- 切り捨てが1件でもあると、単独の一致は `SUPPORTED_ASSOCIATION` にせず `UNRESOLVED` にします。切り捨てた古い行動に同じ期待があったかもしれないためです。理由は `truncated_history` に残します。
- 無効な入力は黙って直さず例外にします。
- 候補が無い場合は `UNKNOWN` で返し、失敗や `no_effect` とは扱いません。

## 処理の流れ

```mermaid
flowchart TD
    R[record_action] --> S{executed かつ学習可}
    S -- いいえ --> N[None: 履歴に入れない]
    S -- はい --> H[SentAction]
    H --> O[observe_effect]
    O --> K{同じ EpisodeKey}
    K --> W{効果以前かつ窓内}
    W --> T{上限内}
    T --> M{期待が一致}
    M -- 矛盾あり --> C[CONFLICT]
    M -- 1件 --> SU[SUPPORTED_ASSOCIATION]
    M -- 2件以上 --> U[UNRESOLVED]
    M -- 無し --> UK[UNKNOWN]
```

## テスト（受入条件との対応）

| 受入条件 | 試験 |
| --- | --- |
| 鍵取得→移動→扉を開く: 最後の操作だけが全creditにならず、鍵の行動は代替として残る | `test_key_then_move_then_door_credits_only_the_predicting_action` |
| ボタン押下→2手後にダイアログ: 予測した候補を保持する | `test_button_then_dialog_two_steps_later_keeps_the_predicting_candidate` |
| 2つの行動が同じ効果を予測: 未解決の2候補 | `test_two_actions_predicting_the_same_effect_stay_unresolved` |
| 無操作で増える時計: 候補にせず UNKNOWN（最新行動へ帰属しない） | `test_clock_increase_without_action_expectation_is_unknown_not_last_action` |
| 観測窓を過ぎた効果: 失敗やno_effectにしない（`outside_window`） | `test_effect_after_window_is_outside_window_not_no_effect` |
| Stop・再開: 旧世代の行動を新episodeへ混ぜない | `test_stop_or_restart_does_not_mix_old_credit_into_new_generation` |
| 8→9手の境界: 切り捨て件数を記録し、単独支持にしない | `test_nine_actions_with_limit_eight_records_truncation_and_downgrades_support` |
| 同じ入力の再計算: 結果が変わらず、credit が増えない | `test_same_input_gives_the_same_result_so_repeated_calls_do_not_add_credit` |
| 矛盾する期待: CONFLICT で支持に数えない | `test_conflicting_expectation_is_kept_as_conflict_and_not_supported` |
| 実行の受領記録: 送信済みと学習可能な行動だけを履歴に入れる | `test_record_action_keeps_only_actually_sent_actions` |

実行（区切りはOSで異なります）。

- Windows（PowerShell）: `$env:PYTHONPATH="src;.;tools;tests"; $env:PYTHONUTF8="1"; python -m unittest tests.test_episode_effect_attribution`
- Linux/macOS（bash）: `PYTHONPATH="src:.:tools:tests" PYTHONUTF8=1 python -m unittest tests.test_episode_effect_attribution`

## 範囲外と残件

- #712 への sequence 受け渡し、#538 の episode 境界との統合は未実施です。
- 独立ラベルでの attribution accuracy・coverage・censored率・CPU・bytes の計測は未実施です。Issue の完了条件のうち、この部分は未達です。
- `CENSORED` の状態は未実装です。観測窓が終わって効果が無いことを表す状態は、次のスライスで `now_ns` を受けて作ります。本スライスは窓切れを `UNKNOWN` と `outside_window` で表します。
- `observe_effect` は意味付き差分（`SemanticChangeBatch`）と `episode_context` を受けません。本スライスは述語IDだけを入力にします。
- 同じ効果の重複計上の防止（複製 effect の update 0 件）は呼び出し側の責務で、未試験です。
- 鍵の前提（鍵取得が扉の前提であること）のような前提の連鎖は、本スライスでは扱いません。鍵の行動は代替原因として残すだけです。
- 無操作の対照実験の提案、実行経路への接続、#647 の proof は範囲外です。

## 未決事項と判断

- 述語IDの照合のみで判定する。理由: `compare` は観測の期限照合を含み、遅れて届いた観測を落とすため。本スライスは純粋な関数にとどめ、期待の照合は呼び出し側が述語IDへ変換する。
- 同じ期待を持つ候補が2件以上の場合は、どちらの行動かを選ばない。理由: 根拠なしに1件を選ぶと、直前操作への誤帰属と同じになるため。
- 窓の長さと上限は引数で受ける。理由: 既定値をコードに固定すると、ゲームごとの速度に合わない。versioned profile は後段で作る。
