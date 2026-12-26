# Issue #762 型付きGoal・Value式DSL（最初のスライス）

- Spec-Status: READY（最初のスライスのみ。Issue本文は `BLOCKED` だが、依存 #761 は CLOSED を2026-12-25に確認）
- Depends-On: #761（`evaluation_signals.py`、`evaluation_axis_registry.py`）
- Decision-Gaps: 本文で未定の点は下の「本書で決めた点」で決めました。残る未決はありません。
- Parent: #760

## 要約

- 目的: 評価関数を、任意のコードを実行しない型付きの式として読み込み、有界に評価します。
- 状態: 実装済み（副作用のない部品のみ）。実行経路には接続していません。
- 最終確認日: 2026-12-25
- 関連: #762、#761、[汎用評価v2](../architecture/generic_evaluation_v2.md)

## 現状調査

| 対象 | 分かったこと | 使い方 |
|---|---|---|
| `evaluation_signals.py` | 信号の型、経路、信頼度、世代、key・単位の形式があります | そのまま入力にします |
| `evaluation_axis_registry.py` | 単位と較正producerの登録、`evaluate_signal_contract` があります | 単位の照合と信号の契約検査に再利用します |
| `condition_list_model.py` | fail-loudの読込はありますが、式の木はありません | 方針だけ合わせます |
| `evaluation_primitives.py` ほかv1 | 6軸固定の評価です | 変更しません |

式を評価する既存の実装はありません。`eval` と `exec` は使いません。

## 型と schema

部品は `src/ai_game_player/evaluation_expression.py`、構造のschemaは `config/evaluation_expression_v2.schema.json` です。schemaは構造だけを検査します。単位・型・上限の正本は `compile_expr` です。新しい依存は追加しません。

| 型 | 内容 |
|---|---|
| `compile_expr(text, registry)` | JSON文字列かbytesと `RegistrySnapshot` を受けます |
| `CompiledEvaluationExpression` | 後置の命令列、値の型、単位、信号の要求、レジストリの固定値 |
| `evaluate(compiled, signals, kind)` | `kind` は `ACTUAL` か `HYPOTHETICAL` |
| `evaluate_step(expressions, signals, kind)` | 1 stepの複数式。129件以上は評価せず例外にします |
| `ValueResult` | 値、経路、信頼度の種類と値、根拠参照、理由、`fallback_used` |

ノードは `{"op": 名前, ...}` の形です。

| op | フィールド | 型と単位の規則 |
|---|---|---|
| `constant` | `value`、任意の `unit` | 有限の数値か真偽値。`unit` の既定は `none` |
| `signal` | `key`、`expected_unit`、任意の `expected_kind` | `NUMERIC`（既定）か `BOOLEAN` |
| `difference` | `key`、`before_ref`、`after_ref`、`expected_unit` | 数値の差（after − before）。単位を保ちます |
| `normalize` | `child`、`min`、`max`、任意の `clip` | [min, max] を [-1, 1] へ写し、単位は `none` |
| `negate`、`abs` | `child` | 単位を保ちます |
| `clamp` | `child`、`min`、`max` | 単位を保ちます |
| `add`、`min`、`max` | `args`（2〜8） | 全て同じ単位 |
| `multiply` | `args`（2〜8） | 全て無次元 |
| `compare` | `operator`、`left`、`right` | 同じ単位の数値。結果は真偽値 |
| `if` | `condition`、`then`、`else` | 条件は真偽値。分岐は同じ型と単位 |
| `select_unknown` | `first`、`fallback` | 同じ型と単位 |

## 上限

| 対象 | 上限 | 超えた時 |
|---|---|---|
| ノード数 | 64 | `CAPACITY` |
| 深さ（根を1と数える） | 8 | `CAPACITY` |
| 引数 | 8 | `CAPACITY` |
| 命令数 | 512（1ノード1命令のため、実際はノード上限が先に効きます） | `CAPACITY` |
| 式のJSON | 32KiB（UTF-8） | `CAPACITY`。解析前に拒否します |
| JSONの配列とobjectの入れ子 | 16 | `CAPACITY`。解析前に拒否します |
| 1 stepの式 | 128 | `CAPACITY` |
| 1回の評価の信号 | 128（#761の上限） | 結果の理由 `CAPACITY` |

黙った切り捨てはしません。

## エラー

- 読込は `ExpressionError`（`code` は `INVALID`・`INVALID_UNIT`・`CAPACITY`）で拒否します。非有限値、重複key、未知のop、過不足のあるフィールドは拒否します。
- 評価はデータの問題で例外を出しません。値は `None` にし、理由を返します。理由は次のとおりです。
  - 未知: `UNKNOWN_INPUT`、`UNKNOWN_CONDITION`
  - 信号の不正: `INVALID_SIGNAL`、`INVALID_UNIT`、`CROSS_EPOCH`、`PREDICTED_IN_ACTUAL`
  - 計算と容量: `NUMERIC_OVERFLOW`、`CAPACITY`
- 使わない分岐の信号が不正でも、式全体を拒否します。

## 手順

1. `compile_expr` が大きさを調べ、JSONを解析します。
2. 子へ入る前に深さとノード数を調べ、型と単位を検査して後置の命令列を作ります。
3. `evaluate` が参照する信号をまとめて検査します。
4. 命令列を明示スタックで実行します。再帰と動的な呼び出しはありません。

## 本書で決めた点

- `signals` のIDは、`signal` ノードでは `key` と同じ文字列です。`difference` では `before_ref` と `after_ref` です。どちらも信号の `key` が一致しなければ拒否します。
- `difference` にも `expected_unit` を必須にします。読込時に単位を検査するためです。
- `multiply` は無次元だけにします。単位の積を表す型がないためです。
- 世代の一致は `session_id`、`target_id`、`source_generation`、`run_generation` で調べます。frame番号は違ってよく、差分の2信号は順序・実体・領域を調べます。
- 信号のkeyがレジストリに登録済みかは調べません。レジストリにkeyの一覧がないためです。
- 合成した経路は、`PREDICTED`、`INFERRED`、`OBSERVED` の順で弱い方にします。根拠の信号がない実結果は `INFERRED`、仮定の結果は `PREDICTED` です。
- 合成した信頼度は、未評価が1つでもあれば `UNASSESSED`、それ以外は最小値の `HEURISTIC` です。`CALIBRATED` へは上げません。
- 条件が未知の `if` は、両分岐を計算した値が同じ時だけ採用します。
- `select_unknown` が代替値を使うと、`fallback_used` を立て、信頼度を `UNASSESSED`、経路を `INFERRED`（予測が混ざれば `PREDICTED`）にします。

## テスト（受入条件との対応）

`tests/test_evaluation_expression.py`（表示とネットワークは不要）です。

| 受入条件 | 試験 |
|---|---|
| normalize・add・multiplyの手書きGolden | `test_arithmetic_goldens` |
| HP 60→45 は -15、目的で価値が変わる | `test_difference_and_goal_direction` |
| 未観測のafterはUNKNOWN、欠測を0にしない | `test_missing_after_is_unknown` |
| 既知の条件、未知の条件、代替値の明示 | `test_condition`、`test_unknown_condition`、`test_select_unknown` |
| HPと秒の加算、不正な演算子、NaN・Inf、loopの拒否 | `test_units`、`test_invalid` |
| 65ノード・深さ9の拒否 | `test_capacity`、`test_step_capacity` |
| 世代の混在の拒否 | `test_invalid_signals_fail_closed` |
| 実結果と予測を混ぜない | `test_actual_and_hypothetical` |
| コードを実行しない | `test_no_code_execution` |

回帰は `test_evaluation_signals`、`test_evaluation_primitives`、`test_evaluation_quality` です。

## 代替案

| 案 | 採らない理由 |
|---|---|
| Pythonの式を `ast` で制限して評価する | 許可範囲の漏れが任意コード実行になります |
| 木を再帰で毎回たどる | 評価のたびに型の検査と再帰が必要になります |
| `jsonschema` を実行時の検査に使う | 開発用の依存であり、単位と深さを検査できません |

## 範囲外と残件（#762を閉じません）

- 出力範囲の宣言と区間演算の検査（汎用評価v2の記述）は未実装です。
- 旧6軸の20 fixtureの移行と一致確認は未実装です。v1は変更していません。
- 軸レジストリの `normalization_id` との結び付けは未実装です。
- 式の版とhash、保存（#764）、GUI編集（#765）、本番Sessionへの接続（#767）は範囲外です。
- 処理時間とメモリは未測定です。
