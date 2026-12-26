# 純Rustの厳密算術Kernel `math.compute/v1`（Issue #775）

- 目的: LLMの暗算に頼らず、整数と有理数の計算を、誤差なしで上限つきで行います。
- 状態: Spec-Status: READY（Issue）。最初のスライス（厳密な整数・有理数の算術と組合せ）を実装済みです。残りは[未決事項と残り](#未決事項と残り)にあります。
- 最終確認日: 2026-12-25
- 関連: Issue #775（親 #769 / #760）、[crate](../../native/math_kernel/Cargo.toml)、後続 #777（Command Host）/ #781。

## 賢者ミスクへの寄与

賢者ミスクがゲーム内の数（所持数、組合せ、当たりの確率）を考えるとき、言語モデルの暗算は間違えます。
このKernelは、そうした数を正しく求めるための土台です。
まだどの判断にもつながっていないため、ミスクの振る舞いは変わりません。
つなぐのは #777 と #781 です。

## 範囲

今回含むもの:

- 値: 整数と有理数（多倍長）
- 演算: 加減乗除、整数べき、絶対値、最小、最大、合計、積、範囲への切り詰め、大小比較
- 組合せ: 階乗、順列、組合せ（二項係数）、超幾何分布の確率
- 予算（件数・bit長・時間）の超過と、不正な入力の型付きエラー

含まないもの: 浮動小数点と10進数の計算、近似関数、統計、行列、単位、JSONの解釈、GUI、OS入力、モデル呼出しです。

## 構成

| ファイル | 責務 |
|---|---|
| [`lib.rs`](../../native/math_kernel/src/lib.rs) | 公開する型、予算、エラー、`compute` |
| [`arithmetic.rs`](../../native/math_kernel/src/arithmetic.rs) | 既約分数とbit長を検査する四則・べき・比較 |
| [`probability.rs`](../../native/math_kernel/src/probability.rs) | 階乗、順列、組合せ、超幾何分布 |
| [`math_kernel.rs`](../../native/math_kernel/tests/math_kernel.rs) | 公開APIのテスト |

常駐Coreの`core/rust`には入れません。
CoreはIPCと認証を担い、このKernelは計算だけの独立したlibraryだからです。
置き場所はIssueの指定どおり`native/math_kernel/`です。
C++の`native/CMakeLists.txt`からは参照しません。

## 入出力

入口は`compute(request: &MathRequest, budget: &ComputeBudget) -> Result<MathResult, MathError>`です。

| 入力の項目 | 内容 |
|---|---|
| `schema` | `math.compute/v1`だけを受け付けます |
| `operation` | 演算の種類です。べきの指数は演算の引数に持ちます |
| `operands` | `Integer`、`Rational`、`Decimal`、`Float64`の並びです。後の2つは今回未対応のエラーになります |
| `request_ref` | 呼び出し側の識別子です。256 byte以下です |

Issueの`parameters`にあたる指数は、`Pow { exponent }`に持ちます。
Issueの`precision`と`unit`は今回の型にありません。

| 出力の項目 | 内容 |
|---|---|
| `value` | 整数、または分母が2以上の既約分数です。分母が1なら整数にします |
| `exact` | 今回は常に`true`です |
| `rounding_error_bound` | 厳密なので常に0です |
| `algorithm_id` | 使った計算方法の名前です |
| `source_inputs_digest` | 入力のSHA-256です |
| `calculation_ref` | schema、`algorithm_id`、digestを`/`でつないだ参照です |
| `cost` | 反復回数、結果と途中の最大bit長、経過時間です |
| `issues` | 補足です。今回は「標本の範囲外なので0」だけです |
| `request_ref` | 入力の値をそのまま返します |

digestの対象は、演算名、指数、件数、各値（既約分数の分子と分母を長さつきで符号化）です。
値が同じなら`Integer(2)`と`Rational(4/2)`は同じdigestになります。
`request_ref`と予算は含めません。

## 演算と引数

| 演算 | 引数の数 | 条件 |
|---|---|---|
| `Add` `Subtract` `Multiply` `Divide` | 2 | 0で割るとエラー |
| `Pow { exponent }` | 1 | 指数は-64から64。底0と負の指数はエラー。0の0乗は1 |
| `Abs` | 1 | |
| `Min` `Max` `Sum` `Product` | 1から128 | 左から順に処理します |
| `Clamp` | 3（値、下限、上限） | 下限が上限より大きければエラー |
| `Compare` | 2 | 結果は-1、0、1 |
| `Factorial` | 1 | 整数型のnは0から512 |
| `Permutations` `Combinations` | 2（n、k） | 整数型で0以上。kがnより大きければ0（範囲外の補足つき） |
| `Hypergeometric` | 4（母数N、当たりK、抽出n、当たり数k） | 整数型で0以上。KとnはN以下。起こり得ないkは確率0（範囲外の補足つき） |

組合せの演算は、分母が1でも`Rational`型の引数を型不一致にします。

## 上限

| 項目 | 既定値 | 指定できる範囲 |
|---|---|---|
| 引数の数 | 128 | 1から128 |
| 入力のbit長（分子と分母のそれぞれ） | 256 | 1から256 |
| 途中のbit長 | 512 | 1から512 |
| 出力のbit長 | 256 | 1から256 |
| 時間 | 50 ms | 0より大きく1秒以下 |
| 呼び出し側の期限 | なし | 時間の上限より早ければそちらを使います |

範囲外の予算は`MATH_INVALID_BUDGET`です。
計算を無制限にする指定はできません。

**階乗の範囲と出力上限の関係。** Issueはnを0から512とし、出力は256 bitまでとしています。
57!は2の256乗より小さく、58!は大きいので、58から512は`MATH_OVERFLOW`（出力）になります。
値を丸めたり、範囲を黙って縮めたりしません。
大きいnが必要な場合の対数確率は、残りの作業です。

時間は経過時間（wall clock）で測り、反復の区切りで確認する協調停止です。
CPU時間の計測と、呼び出し側の監視（watchdog）は含みません。
時間の上限の範囲を1秒までにしたのは、profileで調整できるようにするためです。既定はIssueどおり50 msです。

整数と有理数の依頼は、引数の数、bit長、`request_ref`の長さの上限で64 KiBに収まります。
`Decimal`の文字列は長さを検査せず、中身を読まずに未対応で拒否します。
依頼全体のbyte上限は、JSONを受け取るCommand Host（#777）で課します。
入力は入れ子を持たないため、演算の深さの上限は対象がありません。

## エラーコード

| コード | 意味 |
|---|---|
| `MATH_UNKNOWN_SCHEMA` | schemaが違います |
| `MATH_INVALID_BUDGET` | 予算が範囲外です |
| `MATH_INVALID_REQUEST` | `request_ref`が長すぎます |
| `MATH_OPERAND_COUNT` | 引数の数が演算か予算に合いません |
| `MATH_UNSUPPORTED_NUMBER` | 浮動小数点か10進数です |
| `MATH_TYPE_MISMATCH` | 整数が必要な演算に有理数型を渡しました |
| `MATH_ZERO_DENOMINATOR` | 分母が0の有理数です |
| `MATH_DIVISION_BY_ZERO` | 0で割るか、0の負のべきです |
| `MATH_DOMAIN` | 定義域の外です |
| `MATH_OVERFLOW` | bit長の上限超過です。入力、途中、出力の区別を持ちます |
| `MATH_DEADLINE_EXCEEDED` | 時間の上限か期限を過ぎました |

エラーのときは値を返しません。0で代用しません。
エラーの表示に入力値は含めません。

## 処理の流れ

```mermaid
flowchart LR
  A["schema・予算・request_ref"] --> B["引数の数と型"]
  B --> C["入力bit長・分母0"]
  C --> D["既約化とdigest"]
  D --> E["演算（途中bit長と期限を検査）"]
  E --> F["出力bit長と期限"]
  F --> G["MathResult"]
```

## 判断と理由

- 有理数は`num-rational`を使わず、`num-bigint`の上に小さい型を作ります。途中のbit長の検査を1か所に集めるためです。
- 乗算の前にbit長を見積もり、上限を超える場合は掛け算をしません。
- べきは、結果の下限bit長が出力上限を超えれば計算しません。
- 組合せは掛けるたびに割ります。途中の値は組合せの値の数百倍以内です。上限を超えた時点で打ち切ります。
- 超幾何分布は、分子と分母の組合せを途中の上限（512 bit）で求め、約分した結果を出力の上限で検査します。

## 依存

版は`Cargo.toml`で完全固定し、`Cargo.lock`をコミットします。
ライセンスは[THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)に記録します。
直接の依存は`num-bigint`、`num-integer`、`num-traits`、`sha2`です。

## テスト

`cargo test --manifest-path native/math_kernel/Cargo.toml --locked`を実行します。
CIは`tests.yml`の既存のRustの検査と同じjobで、format、clippy、testを行います。
次の値を固定の期待値にします。

- C(10,3)=120、20!=2432902008176640000、1/3+1/6=1/2
- (1/6)/(1/3)=1/2（条件付き確率の割り算）
- C(10,5)=252と252/1024=63/256（二項分布の値を演算の組合せで確認）
- 事前確率0.2、尤度0.8と0.1の事後確率=2/3（分数の演算の組合せで確認）
- 57!は成功し、58!は出力の超過
- 0で割る、bit長の超過、期限切れ、型不一致

## 制約

- 計算の入力が正しいことは保証しません。
- OSの強制的な時間制限はありません。

## 未決事項と残り

- `FINITE_FLOAT64`と`DECIMAL`、近似関数（log、exp、sqrt、round）、丸め誤差の表示
- ベイズ更新などの確率（条件付き確率の専用演算、二項分布、期待値、乱数の抽出）、統計、ベクトルと行列、単位
- Contract Registryへの登録。正本（#210）が未実装のため、今回はcrateの定数`SCHEMA_ID`だけです
- LicenseとSBOMの自動検査。#228が未実装のため、今回は台帳への手書きです
- `config/runtime_boundary.json`への登録。判断の経路に未接続のため今回は変えていません。境界は #777 で決めます
- 1万回のp50・p95、メモリとCPUの計測
- LLMのtool呼出しと実際の判断への接続（#777 / #781）
