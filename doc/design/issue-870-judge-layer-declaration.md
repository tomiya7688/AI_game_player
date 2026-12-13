# Issue #870 判断機の層・期限・同期/非同期の宣言と Game Profile の型

- Spec-Status: READY
- Depends-On: なし
- Decision-Gaps: 段階ごとの期限の目安（ms）は宣言の既定値として置くが、実測で確定する。マクロの数値は #881 で確定する。
- Parent: #866
- Last-Checked: 2026-12-13

## 目的

判断機（認識・候補生成・判断・解釈・操作・評価・改善・知識）ごとに、属する層・期限の目安・同期/非同期を**宣言**する型を定義します。
宣言の無い判断機は登録させず、期限を超えるおそれのある判断機は hot path で同期呼出しできないようにします。

ゲームの種類（手番制・リアルタイム）も型で表します。未定義のゲームは、安全側の `realtime` として扱います。

## 成果物

- `src/ai_game_player/judge_layer.py`（新規）: 層・同期方式・Game Profile・判断機の宣言・登録簿・検証関数。
- `tests/test_judge_layer.py`（新規）: 下の「テスト」の各項目。
- 本書の「判断機の名簿の不足」の表: 不足・未接続の各項目に所有 Issue を付ける（#864 の受入条件）。

コードは上の2ファイル以外を変更しません。既存の Planner・Baseline・実操作へ宣言を付ける作業は、後続の接続 Issue で行います。

## 利用者の操作

利用者からは見えません。開発者が判断機を登録すると、宣言の誤りがその場で分かります。

## 入出力

### 層（JudgeLayer）

| 値 | 対応する段階（#864） |
|---|---|
| `recognition` | 1・2（画面の認識、要素の抽出） |
| `feasibility` | 3（判断可能性の抽出） |
| `semantics` | 4（意味論の変換） |
| `macro` | 5（マクロ判断） |
| `micro` | 5（ミクロ判断）・6（判断結果の解釈）の一部 |
| `actuation` | 7（操作の決定）・8（実操作） |
| `evaluation` | 9（結果の評価） |
| `improvement` | 10（改善） |
| `knowledge` | 11・12（知識の蓄積・呼出し） |

### 同期方式（SyncMode）

- `sync`: hot path で同期に呼ぶ。
- `async`: 非同期に呼び、結果は snapshot に結び付けて取り込む。
- `anytime`: 非同期 worker が途中結果（checkpoint）を公開し、期限内に採用する。

### Game Profile（GameProfile）

- `turn_based`: 手番制。
- `realtime`: リアルタイム。
- 未定義・不明な値は `realtime` に解決します（安全側）。

### 判断機の宣言（JudgeDeclaration）

| フィールド | 型 | 意味 |
|---|---|---|
| `name` | 文字列 | 判断機の名前（空文字は不可） |
| `layer` | JudgeLayer | 属する層 |
| `sync_mode` | SyncMode | 同期方式 |
| `deadline_ms` | 整数 | 期限の目安（1以上） |
| `expected_latency_ms` | 整数 | 想定の所要時間（0以上）。実測ではなく宣言値 |
| `uses_model` | 真偽 | モデル（LLM/VLM/OCR等）を使うか |

### 検証（validate_declaration）

戻り値は、違反の説明文の一覧です（違反が無ければ `[]`）。例外は投げません。違反は次のとおりです。

- `name` が空。
- `deadline_ms` が 1 未満。
- `expected_latency_ms` が 0 未満（全ての層で違反）。
- `sync_mode` が `sync` かつ `expected_latency_ms > deadline_ms`（全ての層で違反）。同期は期限内に終わる見込みが必要です。
- `layer` が `actuation` のとき、`sync_mode` が `sync` 以外、または `uses_model` が真。実操作はモデルを使わず、同期・決定的です。
- `layer` が `macro` のとき、`sync_mode` が `async` 以外。マクロは非同期です。

`recognition` の重い認識（全文OCR・VLM）は、宣言で `async` にします。

### 登録簿（JudgeRegistry）

- `register(decl)`: 検証に違反があれば `ValueError`。同じ `name` の再登録も `ValueError`。
- `require(name)`: 未宣言の名前は `KeyError`（宣言の無い判断機を拒否）。
- `declared_names()`: 登録済みの名前を、名前順に返す。

### 依存の向きの検査（find_model_calls_from_actuation）

呼出しの辺（呼び出し元の名前、呼び出し先の名前）の一覧を受け取り、`actuation` の層から `uses_model` が真の判断機への辺を、一覧で返します。辺の一覧は、テストが作ります。

## 手順

1. 宣言の型と検証を作る（上の表どおり）。
2. 登録簿を作る。未宣言の名前は拒否する。
3. Game Profile の解決を作る。
4. 依存の向きの検査を作る。
5. 既存部品の確認: テストで、Baseline（`baseline_provider`）と Planner（`bounded_planner`）と実操作（`action_executor`）の宣言が検証を通ることを確かめます。宣言値は、本書の目安に従います。
6. 実操作モジュールが、モデルを使うモジュールを import しないことを、ソースの import 文で確かめるテストを作る。

## 判断機の名簿の不足（所有 Issue）

本書は、#864 の名簿の不足・未接続を、次のとおり所有 Issue に結び付けます。所有 Issue が無いものは、本 Issue で作成します。

| 不足・未接続（#864） | 所有 Issue |
|---|---|
| 段階3 判断可能性の抽出（不足） | #1012 |
| マクロ判断（不足） | #877（トリガーとstate class）、#878（StrategicPrior）、#879（呼出し契約）、#881（数値の確定） |
| 候補の意味カテゴリ（不足） | #877 |
| 段階1・2 高度な認識（未接続） | #1013 |
| 状態仮説（未接続） | #478（Belief State Parent） |
| 未知の検出 unknownness（未接続） | #1014 |
| 回復 recovery_session_adapter（未接続） | #1014 |
| Planner の GUI 経路（未接続） | #767、#781、#480 |
| 改善の主経路への接続（未接続） | #1015 |

### 新規の所有Issue（2026-12-13 に作成）

- #1012 段階3 判断可能性の抽出: 状況から「何ができるか」を導く部品を作る。親は #864・#866。
- #1013 高度な認識の接続: `ui_recognition`、`ui_embedding`、`ocr_provider` を主経路へ接続する。親は #864。
- #1014 未知の検出と回復の接続: `unknownness` と `recovery_session_adapter` を主経路へ接続する。親は #864。
- #1015 改善の主経路への接続: `training_diagnosis`、`challenger_update`、Gate を主経路へ接続する。親は #866。

## テスト

1. 有効な宣言（`recognition` の `async`、`micro` の `sync`）は `[]` を返す。
2. 空の `name` は違反になる。
3. `deadline_ms` が 0 は違反になる。
4. `sync` で `expected_latency_ms > deadline_ms` は違反になる。`async` と `anytime` は違反にならない。
5. `actuation` で `uses_model` が真は違反になる。
6. `actuation` で `sync` 以外は違反になる。
7. `macro` で `async` 以外は違反になる。
8. 登録簿は、無効な宣言を `ValueError` で拒否する。同じ名前の再登録も拒否する。
9. 登録簿で未宣言の名前は `KeyError` になる。
10. `GameProfile` は、`turn_based` と `realtime` を解決する。未定義・不明な値は `realtime` になる。
11. 依存の検査は、`actuation` から `uses_model` の判断機への辺だけを返す。
12. 既存の Baseline・Planner・実操作の宣言が、検証を通る（テスト5の既存部品の確認）。
13. 実操作モジュールが、モデルを使うモジュールを import しない。検査は ast で import 文全体（複数行を含む）を読み、最後の語が provider・planner・ocr・ollama・llm・vlm を含むものを違反とする（models は許可）。検出器自体も、合成ソースでテストする（テスト14）。

## 完了条件

- 上のテスト1〜13が通る。
- 整形（ruff format など、既存の手順）と関連テストが、終了コード0で通る。
- 本書の不足の表に、所有 Issue が全て付いている。
- `generated/repo_map.json` が再生成済みである（`python tools/generate_docs.py`）。

## 現状調査

- `#866` の D1（呼出しの責務の分割）、D2（Admission への一本化）、D9（判断はタスク、実行はworker）が前提です。
- `#864` の段階表と判断機の名簿（2026-11-08時点）が、不足の根拠です。
- 既存の `stage_envelope.py` は段階間の受け渡しの型です。本 Issue は層の宣言を扱い、受け渡しは変えません。
- Game Profile の型は、まだ無いことを確認しています（`GameProfile` や `turn_based` を使うコードは無い）。

## 代替案と不採用理由

- 宣言を YAML で書く案: 型検査と検証が弱くなるため、不採用。Python の型で書きます。
- 層を段階番号（1〜12）で表す案: 段階5が2層（マクロとミクロ）に分かれるため、不採用。層の名前で表します。
- 期限を実測から自動で決める案: 実測は #881 の役割です。本 Issue は宣言値だけを扱います。

## 範囲外・残件

- 既存の判断機へ宣言を付ける作業（Planner・Baseline・実操作の登録）は、接続 Issue で行う。
- 期限の数値の確定は #881。
- マクロ判断の呼出し制御は #879（設計）と #878・#877（実装）。
- 名簿の不足の実装は、上の所有 Issue で行う。

## 賢者ミスクへの寄与

判断機の層と期限を宣言で決めることで、重い判断（LLM・VLM）が操作の hot path に入ることを型と検証で防ぎます。Game Profile は、手番制とリアルタイムで判断の期限を分けるための基礎です。未宣言の判断機を拒否するため、後から増える判断機の期限が見えなくなることを防ぎます。
