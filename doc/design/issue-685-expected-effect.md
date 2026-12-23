# Issue #685 操作前の予測（Before仮説）を不変のExpectedEffectSnapshotとして固定する

- Spec-Status: READY
- Depends-On: #683（PR #1089 でマージ済み。`change_snapshot.py` の `ObservationRef`・`TimingStatus` を再利用する）
- Decision-Gaps: none（仕様の曖昧点は本書の「未決事項と判断」に記録した）
- Parent: #646 / #680
- 最終確認日: 2026-12-24

## 要約

- 目的: 操作の前に立てた予測（どの対象がどう変わると期待するか、どの分岐のどの組み合わせか）を、後から変えられない値として固定する。
- 状態: 実装済み（純粋な型・検査の層）。予測モデル、観測との比較、Sessionへは接続しない。
- 関連: #685（本件）、#686（予測と結果の照合。分布は確率の証拠にせず分岐の論理一致だけ使う）、#687（操作後の画面境界。実行前の生成事実はここで保証する）、#683（`change_snapshot.py`）、`src/ai_game_player/expected_effect.py`、`tests/test_expected_effect.py`

## 賢者ミスクへの寄与

賢者ミスクが「次に何が起きると思ったか」を、操作の前に固定します。操作後に都合のよい予測だけを拾う、後から予測を書き換える、といった自己正当化を型の上で防ぎます。時刻が検証できない時や予測が無い時は、0や現在時刻で補わず「不明（UNKNOWN）」と記録します。確率は予測の来歴として残しますが、確率だけで成功を判定しない設計にしています。

## 背景と目的

- 操作後の結果を、操作前の予測と比べるには、予測がいつ・どの観測を基に・どの分岐で立てられたかを残す必要があります。
- 予測を後から書き換えられると、結果に合わせた予測を選べてしまいます。
- 目的は次の通りです。
  1. 予測を生成後に変更できない型へ写す。
  2. 分岐の相関（分岐内のAND、分岐間のOR）を壊さない。
  3. 上限、型、参照整合、時刻の矛盾は fail-closed で拒否し、部分的な結果を返さない。

## 構成

| 要素 | 役割 |
| --- | --- |
| `ExpectedOperation` | 述語の操作（APPEAR、DISAPPEAR、INCREASE、DECREASE、EQUALS、UNCHANGED、TRANSITION） |
| `ExpectedPredicate` | 対象（要素参照または意味キー）と操作・値・範囲・許容差を持つ1件の述語 |
| `ExpectedBranch` | 予測の1つの世界。参照する述語IDの組（分岐内AND） |
| `ForecastMetadata` | 予測の来歴（goal、版、確信度、校正参照、分岐ごとの確率） |
| `ExpectedEffectSnapshot` | 固定された予測の本体。`content_digest`を持つ |
| `freeze_expected` | 上記を検査し、Snapshotを作る唯一の入口 |

`freeze_expected` は after、outcome、receipt を受け取りません。「実行前に生成された」ことの保証は #687 の bind が担当し、自己申告のflagでは判断しません。

## 入出力

- 入力: `before`（`ObservationRef`）、`snapshot_id`、`action_id`、`predicates`（最大16）、`branches`（最大8、1分岐は最大16参照）、`source_id`、`source_version`、`created_ns`、`deadline_ns`、`forecast`（任意）。
- 出力: `ExpectedEffectSnapshot`。`status` は `SPECIFIED` か `UNKNOWN`。`reasons` は固定文字列（`time_unverified`、`no_prediction`）。
- 不正な入力は `ValueError` で拒否し、結果は返しません。

## 処理の流れ

```mermaid
flowchart TD
    A[freeze_expected] --> B{ObservationRef / ID / 数値}
    B -- 不正 --> X[ValueError]
    B --> C{created_ns < deadline_ns}
    C -- 違反 --> X
    C --> D[述語・分岐の上限と参照整合]
    D -- 違反 --> X
    D --> E{分布の分岐IDが分岐と一致}
    E -- 不一致 --> X
    E --> F{観測の時刻が検証済み}
    F -- 検証済みで captured_ns > created_ns --> X
    F -- 未検証 --> G[reasons に time_unverified]
    F -- 検証済み --> H[reasons は空]
    G --> I{述語も分岐も無い}
    H --> I
    I -- 両方空 --> J[no_prediction を追加]
    I -- 有り --> K[SPECIFIED or UNKNOWN]
    J --> K
    K --> L[canonical JSON から SHA-256]
    L --> M[不変の Snapshot]
```

## 検査規則

1. 型と値域: IDは空でなく、UTF-8で256バイト以下。数値はboolを除く有限な`int`または`float`。`created_ns` と `deadline_ns` は0以上の整数で、`created_ns < deadline_ns`。
2. 時刻: 観測が `VERIFIED` なら `captured_ns <= created_ns` を要求する（違反はValueError）。`UNKNOWN` なら補完せず `time_unverified` にする。予測は捨てない。
3. 上限と参照: 述語16件、分岐8件、1分岐16参照。ID重複、未定義の参照、空の分岐、どの分岐からも使われない述語を拒否する。同じ述語を複数の分岐が参照することは許す。
4. 操作ごとの項目:
   - APPEAR、DISAPPEAR: value、low、high、unit、許容差を持たない。
   - INCREASE、DECREASE: `0 <= low <= high`。value を持たない。増減の向き（符号）は本層では判定せず、#686 で確かめる。
   - EQUALS: value 必須。数値なら許容差は0以上、文字列なら許容差は0。
   - UNCHANGED: value、low、high を持たない。許容差は0以上。
   - TRANSITION: `semantic_key='scene'` 必須。
5. 確率: 分布は分岐IDと1対1で一致し、重複が無く、各値が有限で [0, 1]、総和と1の差が 1e-9 以下、校正参照（`calibration_ref`）が非空。確信度は [0, 1]。分布の確率に None を渡した場合は TypeError ではなく ValueError で拒否する（確信度と分布の None は許可）。
6. 不変性: 入力のリストは組へ複製する。呼び出し元が後から変えても、Snapshotとdigestは変わらない。
   - Snapshotを直接構築（`ExpectedEffectSnapshot(...)`、`dataclasses.replace` を含む）した場合も、`__post_init__` で同じ不変条件を検査する。`predicates`・`branches`・`reasons` はタプルのみ許し、リストは拒否する。
   - `status` と `reasons` は、時刻の検証状態（`time_unverified`）と述語・分岐の有無（`no_prediction`）から再計算した値と一致しなければ拒否する。
   - `content_digest` は内容から再計算した値と一致しなければ拒否する。
7. digest: `schema='expected-effect/v1'` を含む辞書を、キー順・区切りを固定したUTF-8のJSONにし、NaNを禁止して SHA-256 を取る。直列化後が64KiBを超える場合は ValueError（fail-closed）。

## テスト

`tests/test_expected_effect.py`（29件）で、受入条件ごとに次を確かめます。

- 単一のscore+10（INCREASE、low=high=10）が `SPECIFIED` になる。
- A=(x=2 AND y=0)、B=(x=0 AND y=2) を保存し、混合された OR 群へ変換されない。
- 予測が両方空なら `UNKNOWN`（no_prediction）。時刻が不明なら `UNKNOWN`（time_unverified）で予測を保持する。
- 分岐IDの重複、空の分岐、未定義の参照、未使用の述語は ValueError。共有の述語は許す。
- 述語16件は通り17件は拒否。分岐8件は通り9件は拒否。1分岐16参照は通り17参照は拒否。
- NaN、bool、created=deadline、負の許容差を拒否する。
- 確率 A=0.9、B=0.1 を保持する。分岐が欠ける、総和が1.1、校正参照が無い場合は拒否する。
- 同じ内容は同じdigest、値を変えると別のdigest。digestの上限超過は拒否する。
- 呼び出し元が後から元のリストを変えても、Snapshotは変わらない。
- 分布の確率にNoneを渡すと ValueError。確信度と分布のNoneは許可のまま。
- Snapshotを直接構築し、リスト・改ざんしたdigest・status/reasonsの不整合を入れると ValueError。内容が一致する直接構築は受け入れる。

既存の回帰として `tests/test_change_snapshot.py`（19件）と `tests/test_execution_outcome_attribution.py`（16件）も通すことを確認しています。

## 制約

- 予測の計算・比較・Sessionは含めない。
- digestは改ざん検知（内容の同一性）のための値であり、認証でも因果の証明でもない。
- 直列化の形を変える時は `SCHEMA_VERSION` を上げる。本件はまだ永続化していないため、`v1` のまま設計段階の修正として扱う。

## 未決事項と判断

- TRANSITIONの `value`: 本件では値を持たせない（`value` は None）。場面の変化そのものを表す。目標の場面IDは #686 で必要が出た時に決める。
- INCREASE、DECREASE の `low`、`high`: 両方必須とした。片方だけの「以上・以下」は、仕様の閉区間の形に合わないため拒否する。
- 分岐の並び順: 与えられた順のまま保持する。digestは順序に依存する。順序を正規化すると呼び出し元の意図を失うため、正規化しない。
- 64KiBを超えた時: #683 の変換は `UNKNOWN`（capacity）にするが、本件は仕様の「digest最大64KiB」と fail-closed に従い、ValueError にする。部分的なSnapshotは作らない。
- 時刻が検証済みで `captured_ns > created_ns` の時: 「時刻不明」とは区別し、ValueError にする（ホストの矛盾として扱う）。
- Issue本文の `Spec-Status: BLOCKED` は、依存の #683 が未マージだった時の記載と判断した。#683 は `3243f5f`（PR #1089）として取り込み済みであることを `git merge-base --is-ancestor` で確認した。
