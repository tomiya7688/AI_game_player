# Issue #1012 段階3 判断可能性（feasibility）の部品

- Spec-Status: READY
- Depends-On: #870（判断機の宣言 `JudgeDeclaration` と層 `JudgeLayer.FEASIBILITY`）
- Decision-Gaps: なし（期限の目安は宣言の既定値として置き、実測で確定する）
- Parent: #864、#866
- Last-Checked: 2026-12-21

## 目的

観測された状況（画面に見えている要素と、その状態）から、「今何ができるか」を決定的に導く部品を作ります。
意味（それが何を意味するか）は決めません。意味は段階4（#877の候補の意味カテゴリ）の役割です。
この部品は、判断機の層 `feasibility` として宣言し、既存の検査（`validate_declaration`）を通します。

## 成果物

- `src/ai_game_player/feasibility.py`（新規）: 入力の型、出力の型、導出の関数、宣言。
- `tests/test_feasibility.py`（新規）: 受入条件と境界の試験。
- `doc/design/issue-1012-feasibility-layer.md`（本書）。

## 入出力

### 入力（`ObservedElement`）

観測の1要素。画面認識（段階1・2）が作った結果を、この型に写して渡します。

| フィールド | 型 | 意味 |
|---|---|---|
| `element_id` | 文字列 | 要素の識別子（空文字は不可） |
| `kind` | 文字列 | 要素の種類の観測値（例: `button`、`list_item`、`text_field`）。意味カテゴリではなく見た目の種類 |
| `enabled` | 真偽値 | 操作を受け付ける状態か |
| `visible` | 真偽値 | 画面に見えているか |

### 出力（`Feasibility`）

| フィールド | 型 | 意味 |
|---|---|---|
| `element_id` | 文字列 | 対象の要素 |
| `operation` | `Operation`（列挙） | できる操作の種類（`click`、`type_text`、`drag`、`none`） |
| `preconditions` | 文字列の配列 | その操作の条件（例: `visible`、`enabled`） |

### 導出の規則

- 要素が `visible` かつ `enabled` の時だけ、その要素の操作を出します。
- 種類ごとの操作の対応は、表で決めます。`button` と `list_item` は `click`、`text_field` は `type_text`。表にない種類は、操作を出さず `none` にします。
- 出力の並びは `element_id` の昇順にします（決定的にするため）。
- 同じ `element_id` が重複する入力は、エラーにします。

## 宣言

判断機の宣言は、次の値で置きます。

- `name`: `feasibility.derive`
- `layer`: `JudgeLayer.FEASIBILITY`
- `sync_mode`: `SyncMode.SYNC`（hot path で同期に呼ぶ。決定的な処理のため）
- `deadline_ms`: 5（既定値。実測で確定する）
- `expected_latency_ms`: 1
- `uses_model`: `False`（モデルを使わない）

`validate_declaration` で違反が出ないことを試験で確かめます。

## 手順

1. 入力を検査する（`element_id` の空と重複、`kind` の空）。違反は `ValueError` にする。
2. `visible` かつ `enabled` の要素だけを残す。
3. 種類の表で操作を決める。表にない種類は `none`。
4. `element_id` の昇順に並べて返す。

## テスト

| 受入条件 | 試験 |
|---|---|
| 宣言（layer=feasibility）が検証を通る | `validate_declaration` の戻り値が `[]` |
| 候補の意味カテゴリ（#877）と役割を分ける | 出力の型に意味カテゴリのフィールドが無いことを確かめる。`kind` の値が意味を持たないことを、表の外の値で確かめる |
| 見えない・無効な要素は操作を出さない | `visible=False` と `enabled=False` の各ケース |
| 決定的 | 入力の並びを変えても出力が同じ |
| 不正入力は拒否 | 空の `element_id`、重複、空の `kind` |

## 完了条件

- 上の試験が、3.10 と 3.14 の両方で終了コード0。
- `validate_declaration` が違反なしで `[]` を返す。
- `tools/ci/check_japanese_comments.py` と `Check-Docs.ps1` が通る（commit 後の確認）。

## 現状調査

- `src/ai_game_player/judge_layer.py` に `JudgeLayer.FEASIBILITY` と `JudgeDeclaration`、`validate_declaration` がある（#870）。
- 既存の feasibility 系の処理は、計画の安全性の判定（`planning_risk_policy.py` の `acceptable`）です。これは行動の危険度の判定で、画面からの操作の可否の導出とは別です。再利用はしません。

## 代替案と不採用理由

- 段階4（意味カテゴリ）と同じ部品に混ぜる案: 意味と操作の可否が混ざり、#877 の役割と衝突するため不採用。
- 画面認識の部品（`ui_recognition`）から直接操作を出す案: 認識と導出の責務が混ざり、#1013 の接続と衝突するため不採用。入力は型で受け取る。

## 範囲外・残件

- 実際の画面認識の結果を `ObservedElement` に写す接続は、#1013 で行います。
- 期限の目安（5ms）の実測は、接続後に行います。

## 賢者ミスクへの寄与

行動の前に「今できること」を決定的に並べる部品ができると、判断機は候補を絞ってから意味を決められます。画面が変わっても、同じ入力からは同じ操作の一覧が出ます。
