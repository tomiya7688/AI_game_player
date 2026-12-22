# Issue #900 prototype戦略の専用Evaluator 設計と検証

要約: 目的は、負例prototypeを持つChallengerを改善0と測らずに採点することです。状態は実装・試験済みです。最終確認日は2026-12-22です。関連は#170（Challenger Update）、#173（Evaluation Runner）、#171（Promotion Gate）です。

## 目的と範囲

Issue #170のprototype戦略は、負例の参照（`prototypes`）を親のparameterへ足します。`confidence_scale`と`acceptance_threshold`は変えません。
Issue #173の組込み採点`predict_accept`は`prototypes`を参照しないため、prototypeだけ違うChallengerは親と同じ予測になり、改善幅が必ず0になります。
本設計は、負例の参照を採点へ反映する型付きのEvaluatorを定めます。

対象は、offlineの採点でprototypeを評価できるようにすることです。対象外は、類似症例の判定、artifactスキーマの変更、実Provider・実Decisionを通す評価です。

## 現状調査

| 対象 | 事実 |
|---|---|
| `challenger_evaluation.predict_accept` | `confidence_scale`と`acceptance_threshold`だけを使い、`prototypes`を見ない |
| `challenger_evaluation._is_evaluable` | prototypeが親と違うのに`"prototype"`が評価可能に含まれないと、`unsupported_evaluation`を返す |
| `challenger_update_models.Prototype` | `ref`（`DatasetSource`）と`label`（`"negative"`）だけを持つ。特徴量や信号値は持たない |
| `challenger_evaluation_models.PredictionInput` | `ref`・`decision_expected_success`・`recognition_reliability`だけを持つ。正解ラベルは持たない |
| `DatasetSource` | `frozen=True`の値オブジェクトで、ハッシュ可能。同じ症例は同じ値になる |

既存の`PrototypeEvaluationTest`は、組込み採点では区別できないこと、prototype対応の採点関数では差が出ることを確かめています。

## 近さの判定

決定: 判定は**同じ`ref`だけ**とします（完全一致）。

理由は次のとおりです。

1. `Prototype`は`ref`と`label`しか持たないため、類似を測る特徴量がありません。
2. 類似を入れるには、信号値などを`Prototype`へ保存する必要があります。それは#170の永続化したartifactの内容を変え、sha256も変わるため範囲外です。
3. `ref`同士の文字列の近さには意味がありません。
4. 同じ`ref`は同じ症例を指すので、誤判定の余地が小さくなります。

代替案の「信号値の近さ（差がε以内）」は、εの根拠がなく、スキーマ変更も必要なので採りません。

## 入力の拡張

入力の拡張はしません。`PredictionInput.ref`が既にあり、一致判定に必要な情報はそれで足ります。
正解ラベル（`outcome`・`label_status`・`outcome_confidence`など）は、今後も予測用の入力に含めません。
試験で、採点関数が受け取る値の型と項目を固定します。

## 判定規則

1. 症例の`ref`が、parameterの`prototypes`のいずれかの`ref`と一致するなら、不採用（`False`）と判定します。
2. それ以外は、`predict_accept`と同じ規則（信号×`confidence_scale`を1.0で頭打ちにし、`acceptance_threshold`と比べる）で判定します。
3. 採点はofflineです。実Provider・実Decisionは通しません。`validation_state`は`offline`です。

## 誤って正例を落とすリスクと検出

- 負例と同じ`ref`の症例が正例（成功）の場合、Challengerは正例を不採用にして誤ります。
- 検出: 回帰群に負例の`ref`を持つ正例を置くと、回帰群の正解率が下がります。既存の規則で`regression`の信号になります（試験`test_prototype_regression_is_detected`）。
- 限界1: 負例の`ref`は、提案の根拠（`strict_refs`）から来ます。評価の症例に同じ`ref`を使うと、学習に使った症例での成績になります（in-sample）。
- 限界2: 負例と同じ症例だけを測るので、類似の症例への効果（汎化）は測れません。結果は汎化を保証しません。
- 対策: 評価の症例を提案の根拠から分けることは、呼出側の責務です。runnerはこの重複を検査しません（#173と同じ制限）。

## 上限

- `prototypes`は1 parameterあたり256件までです（`ComponentParameters`で検査）。
- 1症例の判定で、`ref`の集合を作るコストは最大256件の比較です。評価全体は症例数×256件以下の比較になります。
- 1症例の採点時間の上限は、既存の`case_latency_budget_ms`です。同期callableは強制停止できないため、超過は誤り扱いとして数えるだけです（#173の既存の制限）。

## 受入条件と試験

| 受入条件 | 試験（`tests/test_challenger_prototype_evaluator.py`） |
|---|---|
| prototypeだけ違う正例・負例で、Challengerに差が出る。回帰群の悪化は検出される | `test_prototype_only_challenger_differs_from_champion_on_negative_refs`、`test_prototype_regression_is_detected` |
| `evaluable_strategies`に`prototype`を含めて評価でき、`unsupported_evaluation`にならない | `test_prototype_evaluator_is_evaluable` |
| 正解ラベルが予測に漏れない | `test_predictor_never_receives_labels`、`test_predict_with_prototypes_uses_only_the_reference_and_signal` |

## 代替案

| 案 | 採否と理由 |
|---|---|
| `predict_accept`をprototype対応に変える | 採らない。既定の動作が変わり、既存の#173の試験と保存済みの評価結果の意味が変わるため |
| 類似の判定を入れる | 採らない。特徴量の保存にスキーマ変更が必要なため（上記） |
| `evaluable_strategies`に`prototype`を足すだけにする | 採らない。`predict_accept`のままでは改善0と測ってしまうため |

## 範囲外

- 類似の判定と、特徴量の比較。
- artifactのスキーマ変更。
- 実Provider・実Decisionを通す評価。
- 負例と評価症例の重複の検査（別Issue）。
- `PredictionInput.ref`の型注釈の修正。注釈は`str`ですが、実際の値は`DatasetSource`です（既存の注釈のずれで、別途扱います）。

## 賢者ミスクへの寄与

「結果から学ぶ」を前に進めます。負例の参照を採点へ反映し、失敗から学んだ候補の効果を測れるようにします。
「人の入力に頼らない」の基盤にもなります。判定は固定の規則で、人が重みを調整する形はとりません。
正解ラベルを予測へ渡さない試験を置き、正解を見て判定する反例を防ぎます。
