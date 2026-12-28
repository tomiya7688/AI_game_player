Spec-Status: PARTIAL（ExpressionEventの版つき4種の型・検証と、固定Templateからの文言生成を実装します）。
Spec-Note: Decision/Intent/Evidence/Outcomeからの生成、実行経路への配線、Model利用の文言、OFF時のGame Decision同一性の統合試験は未実装です。
Depends-On: なし（既存のEvent型の再利用先は見つからなかったため、新規の純粋な型にしました）。
Depends-Also: #429（元の要求）、#430 Misk Expression Profile、#478/#480 Belief、#12 DecisionContext（いずれも未変更）。
Decision-Gaps: Eventの生成元（Decision/Intent/Evidence/Outcome）と、OFF時の同一性の統合試験は次のスライス。
Last-Checked: 2026-12-28
Parent: #429。関連: #587（本書）。

# Issue #587 ExpressionEventの契約とTemplate Message

## 要約

- 目的: 行動の意図・迷い・期待・反応を、読み取り専用の版つきEventとして表し、Modelを使わず固定Templateから文言を作ります。
- 結論1: Eventは`INTENT`・`HESITATION`・`EXPECTATION`・`REACTION`の4種です。判断・実行の権限を持ちません。
- 結論2: 不明な種類・未知の版・余分な項目・形式外の識別子・範囲外の数値・上限超過は拒否します。
- 結論3: 文言には検証済みの識別子と不確かさの段階（low・mid・high）だけを入れます。画面の生テキスト・内部の推論・自由文は入れません。
- 結論4: `OFF`は文言を作らず`None`を返します。入力のEventは変更しません。

## 利用者の操作

利用者の操作はありません。呼び出し側のcodeがEventを作り、`render_template_message`へ渡します。

## 現状調査

| 対象 | 状態 | 扱い |
|---|---|---|
| `src/ai_game_player/*`の`*Event`型 | `SafetyEvent`・`SelfCheckEvent`など、用途ごとの個別型。共通のイベントバスは無い | 再利用せず、同じ作法（版つき`to_dict`、`__post_init__`で検証）を真似ます |
| `evaluation_expression.py` | 評価式（DSL）。表現の文言とは無関係 | 変更しません |
| 安全Kernel・許可対象・Model Provider | 本スライスは触りません | 変更しません |

## 構成

| file | 役割 |
|---|---|
| `src/ai_game_player/expression_event.py` | `ExpressionKind`・`ExpressionMode`・`ExpressionEvent`・`expression_event_from_dict` |
| `src/ai_game_player/expression_template.py` | `ExpressionTemplateProfile`・`DEFAULT_PROFILE`・`render_template_message` |
| `tests/test_expression_event.py` | 型・検証・文言生成の試験（Modelと実画面は使いません） |

## データ

`ExpressionEvent`の項目は次のとおりです。

| 項目 | 型 | 制約 |
|---|---|---|
| `kind` | `ExpressionKind` | 4種のどれか |
| `snapshot_id` | str | 英数字・`_`・`-`、1〜64字 |
| `turn` | int | 0以上1,000,000以下（bool不可） |
| `action` | str | 識別子（小文字で始まり、小文字・数字・`_`、64字以下） |
| `uncertainty` | int または float | 有限の数値で0以上1以下（bool不可）。保存時はfloatに変換 |
| `goal` | str | 識別子 |
| `expected_outcome` | str | 識別子 |
| `provenance` | tuple[str, ...] | 識別子、8個以下 |

保存形式は`expression-event/v1`の辞書です。読み込みでは項目の集合が完全一致する必要があります。

## 処理の流れ

```mermaid
flowchart LR
    A[辞書] -->|expression_event_from_dict| B[ExpressionEvent]
    B -->|render_template_message| C{mode}
    C -->|OFF| D[None]
    C -->|TEMPLATE| E[固定文言 + 識別子 + 段階]
```

不確かさの段階は、0.34未満がlow、0.67未満がmid、それ以上がhighです。

## テスト

`tests/test_expression_event.py`で次を確認します。

- 4種の往復変換、読み取り専用、未知の種類・版・余分な項目の拒否。
- 大文字・空白・記号を含む識別子、上限超過のprovenance、NaN・無限大・範囲外・boolの不確かさ、負のturn、不正なsnapshot_idの拒否。
- `OFF`で`None`、Eventが変わらないこと。`TEMPLATE`で4種すべての文言、数値を文言に入れないこと、段階の3区分。
- 不足した種類のprofile、Event以外の入力の拒否。

## 制約

- 本スライスは判断・実行の経路に接続しません。`OFF`時のGame Decision/Actionの完全な同一性は、統合の次のスライスで試験します。
- Modelを使う文言、重いGeneratorは対象外です。Optionalのまま残します。
- 文言は日本語の固定Templateです。多言語化は未決事項です。

## 未決事項

- Eventの生成元（Decision/Intent/Evidence/Outcome）との接続。
- 文言profileの版を上げる基準。
- 保存先（journalへの記録）の形式。
