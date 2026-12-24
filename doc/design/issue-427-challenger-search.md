# Issue #427 Bounded Challenger Search（有界なChallenger探索）

- Spec-Status: READY
- Depends-On: #170（更新提案）、#173（評価）。#171（採否）は呼出側が使う。#425・#426は未実装で値を引数として注入する。
- Decision-Gaps: なし（未確定だった点は「決定事項」で決めた）
- 最終確認日: 2026-12-25

## 要約

- 目的: 常に最大の更新をせず、小さい更新から試し、改善なら広げ、回帰や無改善なら縮める。
- 状態: 外部副作用の無い純粋な探索Controllerを追加した。Trainer実行・Journal保存・実runtimeへの接続は未実装。
- 関連: `src/ai_game_player/challenger_search.py`、`tests/test_challenger_search.py`、[#170設計](issue-170-challenger-update.md)、[#171設計](issue-171-promotion-gate.md)、[#173設計](issue-173-evaluation-runner.md)

## 現状調査

| 既存 | 使い方 |
|---|---|
| `ChallengerUpdatePolicy.intensity` | 数値strategyの更新量上限（0..1）。`policy_for_candidate`がlevelを写す |
| `propose_updates`/`build_challenger` | 候補ごとに呼び直して作る。更新量の再計算検査は変えない |
| `evaluate_candidate`の`EvaluationEvent` | 信号と数値を`result_from_event`で取り込む。閾値を再実装しない |
| `ChampionRegistry.decide` | 使わない。探索はbestを返すだけで、昇格は呼出側が行う |

探索順序を決める仕組みは無かったため、この部分だけを追加しました。

## 入出力

| 操作 | 入力 | 出力 |
|---|---|---|
| `SearchPlan` / `SearchPlan.from_aggressiveness` | 積極度、評価回数と費用の予算、資源上限、seed | 不変の計画 |
| `start(plan)` | 計画 | 初期状態 |
| `propose(plan, state, ...)` | 停止指示、学習価値の有無、資源圧（none/reduce/pause） | 候補か停止理由 |
| `record(plan, state, candidate, result)` | 候補と評価結果 | 新しい状態 |
| `history` / `replay` | 状態 / 記録 | JSON互換の記録 / 検証して復元した計画と状態 |

`level`は0（Champion）より大きく1以下の抽象的な更新量です。意味はComponent adapterが決めます。候補の`cost_ceiling`は残りの費用で、adapterはこれを超えないように学習を打ち切ります。

## 状態遷移

```mermaid
stateDiagram-v2
    [*] --> 提案
    提案 --> 評価: 候補
    提案 --> 停止: 停止理由
    評価 --> 拡大: escalateかつ資源内かつbest超え
    評価 --> 縮小: それ以外
    評価 --> 停止: 安全でない・非互換
    拡大 --> 提案
    縮小 --> 提案
```

- 拡大: bestの位置を候補へ移し、歩幅を`expansion`倍（`max_level`まで）にして、進んだ向きを続けます。
- 縮小: 歩幅を`shrink`倍にして、逆向きにします。
- 提案: bestから歩幅だけ離れた未評価の位置を選びます。両側とも評価済みか範囲外なら歩幅をさらに縮めます。

## 決定事項

- 回帰は#173の`de_escalate`とします。`hold`（件数不足や採点不可を含む）は改善なしと数え、bestにしません。回帰の連続回数は`hold`で0に戻ります。
- best更新は`escalate`、資源上限内、費用が`cost_ceiling`以内、かつ`score`の差が`min_improvement`以上の全てを満たす時だけです。
- 安定性は#173が故障増加を`de_escalate`にするので、別の指標を持ちません。
- 積極度は0..1です（`ChallengerUpdatePolicy.intensity`と同じ）。#426の0..100は呼出側で100で割ります。
- 積極度は初期歩幅、拡大率、`max_level`、候補数、patienceだけを変えます。回帰・安全・資源の条件は変えません。
- 資源圧`reduce`は歩幅と評価回数上限を半分にします。`pause`と利用者停止は状態を変えないので、後で再開できます。

## 停止条件

同時に成立した場合は上の行を返します。

| 理由コード | 条件（Issueの停止条件との対応） |
|---|---|
| `unsafe_candidate` / `incompatible_candidate` | 安全でない・非互換の候補（恒久停止） |
| `user_stop` | 利用者の停止 |
| `no_training_value` | 学習する価値が無い |
| `resource_pressure` | 資源圧による一時停止 |
| `evaluation_budget` | 評価回数の予算を使い切った |
| `resource_budget` | 費用予算を使い切った、または過去の最大費用では収まらない |
| `repeated_regression` | 回帰の繰り返し |
| `no_improvement` | patience回続けて改善が無い（改善の飽和） |
| `saturated` | 歩幅が`min_step`未満（改善の飽和） |

最初の候補の費用は事前に分からないため、超過は`cost_ceiling`で打ち切るadapterが防ぎます。超過した候補はbestにしません。

## テストと完了条件の対応（`tests/test_challenger_search.py`）

| 完了条件 | 試験 |
|---|---|
| Championから有界な候補を生成できる | `test_bounded_challengers_and_event_results_reuse_existing_pipeline` |
| small-first | `test_small_first_then_expands_on_gain` |
| 改善時に広げる | 同上 |
| 回帰・無改善で縮小や停止 | `test_shrinks_after_regression_and_stops_when_repeated`、`test_no_gain_shrinks_and_stops_by_patience`、`test_saturates_below_min_step` |
| best-so-far保持 | `test_best_so_far_survives_later_regression` |
| 予算を守る | `test_evaluation_and_cost_budgets`、`test_overrun_or_resource_violation_is_never_best`、`test_pressure_reduces_range_and_count` |
| #426の積極度を反映 | `test_aggressiveness_widens_bounds_within_budget` |
| #171と分離 | `test_search_does_not_depend_on_promotion_gate` |
| 偽の目的関数で最適点付近へ収束 | `test_converges_near_known_optimum` |
| 履歴を再現可能に記録 | `test_history_reproduces_and_rejects_edits` |

## 代替案

- ベイズ最適化や強化学習: Issueが最初から必須にしないとしており、決定的な試験が難しいため見送りました。
- 固定の小・中・大の3段: 最適点の近くへ寄せられないため、歩幅を拡大・縮小する直線探索にしました。
- `challenger_update`へ更新量の上書き口を足す: 提案の再計算検査が弱くなるため見送りました。

## 範囲外・残件

- 学習ジョブの実行（#183）、Journalや保存物への記録、#424/#423のモードとの接続。
- #425の資源予算と#426の積極度の正式な型との接続。
- 複数parameterの同時探索。今回は更新量1軸だけです。
- 数値strategy以外（prototype、LoRA等）のadapter。`policy_for_candidate`のintensityは、更新量の下限が`min_step`なので、level 0付近でも更新量は0になりません。
