# Issue #645 意味付き Delta を決定論的 fallback で返す

- Spec-Status: READY（依存の #684 は PR #1106、merge `361cee3` でマージ済み）
- Depends-On: #683、#684（型を読むだけで、変更しない）
- Capability-Role: BASELINE
- Production-Completion: #711、#710
- Parent: #643 / #680
- 最終確認日: 2026-12-24

## 要約

- 目的: #684 の局所差分へ、host が登録した profile で分かる範囲の意味を付ける。
- 状態: 実装済み。純粋な解釈層だけで、モデル、OCR、Runtime、勝敗判定、期待との比較へは接続しない。
- 範囲: 手動 profile がある事実だけを扱う。実モデルによる意味理解は #711 の担当で、本層の完了は意味理解の完了ではない。
- 関連:
  - ソース: `src/ai_game_player/semantic_change.py`。
  - 試験: `tests/test_semantic_change.py`、`tests/fixtures/semantic_change/golden.json`。
  - 入力の型: [#683](issue-683-outcome-snapshot.md)、[#684](issue-684-localized-change.md)。

## 賢者ミスクへの寄与

賢者ミスクが操作の後に「HPが15減った」「画面が開いた」と、根拠のある範囲だけで言えるようにします。知らない名前の数値や読み取れない文字を都合よく解釈せず、分からないと残して追加の推定を求めます。

## 背景と方針

#684 は「どの部品がどう変わったか」までを返します。それが体力なのか得点なのか、良い変化なのかは分かりません。本層は、host が登録した事実と少数の既知キーだけで意味を付けます。

ラベルの文字や単語から意味を推測する案は採りません。`TerminalTextDetector` の部分一致も使いません。`BEST 100` を得点と決めたり、`CLEAR CACHE` を勝利と読んだりするためです。

## 入出力

`interpret(changes: LocalizedChangeBatch, *, before: ChangeSnapshot, after: ChangeSnapshot, profile: SemanticProfile | None) -> SemanticChangeBatch`

引数の型が違えば `ValueError` です。

`SemanticProfile`（frozen）は host が登録する事実です。辞書は読取専用の複製にします。

| 項目 | キー | 値 |
| --- | --- | --- |
| `role_by_element` | 要素 ref（`ElementSnapshot.ref`） | `dialog`／`menu`／`text`／`numeric`／`unknown` |
| `semantic_key_aliases` | 観測された `semantic_key`（完全一致） | 正規キー |
| `units_by_key` | 観測キーまたは正規キー（観測キーを優先） | 単位 |
| `goal_direction_by_key` | 正規キー | `INCREASE`／`DECREASE`／`IGNORE` |

キーと単位は空でない256文字以内の文字列です。ラベル文字はキーへ変換しません。

`SemanticDelta`（frozen）の項目は次のとおりです。

- `category`: `NUMERIC_RESOURCE`、`NUMERIC_PROGRESS`、`TEXT`、`UI_PRESENCE`、`SCENE`、`UNKNOWN`。価値の判定ではありません。
- `semantic_key`、`before_value`、`after_value`、`delta`、`unit`、`before_bbox`、`after_bbox`。
- `change_refs`: 入力の `changes` の位置を `change:<番号>` で示します。
- `identity_confidence`、`interpretation_confidence`、`alternatives`（4件以内）。
- `value_judgement`: `PROGRESS`、`LOSS`、`NEUTRAL`、`UNKNOWN`。
- `reason`。

`SemanticChangeBatch`（frozen）は次を持ちます。

- `before_observation_ref`、`after_observation_ref`。
- `deltas`、`observed_fields`（変化の無い可視要素）。
- `before_coverage`、`after_coverage`、`status`（`COMPLETE`／`PARTIAL`／`UNKNOWN`）。
- `unresolved_requests`: 追加の推定が必要な理由と、対象の `change_refs`。後段（#711）へ渡します。

空の `deltas` は、操作が無効だった証拠にしません（#686 の利用条件）。

## 手順

### 1. 参照の照合

batch の観測参照が `before.ref` と `after.ref` に一致し、前後で session、target、source、世代、時計、座標系が同じであることを確かめます。一致しなければ `UNKNOWN` を返します。

### 2. 差分をまとめる

#684 は1組から `MOVED`、`TEXT_CHANGED`、`VALUE_CHANGED` を同時に返せます。`(before_ref, after_ref)` が同じ差分は Delta 1件にまとめ、数値の差を二重に数えません。

### 3. 意味キーと単位

前後の要素ごとに、観測キー、alias、正規キー、単位の順に解決します。前後で正規キーか単位が違えば `UNKNOWN` です。

| 正規キー | category |
| --- | --- |
| `hp`、`health`、`lives`、`resource`、`resources`、`currency` | `NUMERIC_RESOURCE` |
| `score`、`progress`、`level` | `NUMERIC_PROGRESS` |
| その他 | `UNKNOWN`。`units_by_key` か `goal_direction_by_key` に無ければ追加の推定を求める |

### 4. 数値

意味キーを持つ要素と、role が `numeric` の要素だけを数値として読みます。型付きの `value` があればそれを使います。無い時だけ、`strip` した文字全体が `[-+]?[0-9]+(?:\.[0-9]+)?` に一致すれば数値にします。小数は `float` で値が変わらない表記だけを読みます。`1,000`、全角数字、`1O`、`NaN` は直さず、`numeric_unparsed` として残します。これは fallback の読み方で、製品全体がこれらの表記を拒否する規則ではありません。

### 5. 価値の判定

前後の値が異なるのに演算の丸めで差が 0 になる時は、`numeric_precision` で `UNKNOWN` にします。

同じ対象と単位で前後が有限な数値の時だけ `delta = after - before` を出します。

| 条件 | value_judgement |
| --- | --- |
| goal が `IGNORE`、または delta が 0 | `NEUTRAL` |
| delta の向きが goal と一致 | `PROGRESS` |
| delta の向きが goal と逆 | `LOSS` |
| goal が無い、またはその他 | `UNKNOWN` |

HP の減少を一律に悪い操作とはしません。損失を受け入れる戦術の評価は #480、#206 が扱います。

### 6. 出現、消失、文字、場面

| 差分 | 結果 |
| --- | --- |
| 出現・消失で role が `dialog`／`menu`（出現は後、消失は前の要素） | `UI_PRESENCE`。reason は `dialog_opened`、`dialog_closed`、`menu_opened`、`menu_closed` |
| 出現・消失で role が `text`／`numeric` | `UI_PRESENCE`。`appeared`／`disappeared` |
| 出現・消失で role が無いか `unknown` | `UNKNOWN`（`role_unknown`） |
| 数値として読まない文字の変化 | `TEXT`（`text_changed`）。勝敗を単語で決めない |
| `SCENE_CHANGED` | `SCENE`。前後の観測参照の `scene_id` を値にする |
| 移動だけ | 数値キーがあれば差 0。無ければ `UNKNOWN`（`moved_only`） |

### 7. 確信度

`identity_confidence` は #684 の change の最小値です。対応が曖昧なら 0 です。`interpretation_confidence` は `category` が `UNKNOWN` なら 0、それ以外は `identity_confidence` と同じです。独立した根拠が無いので増やしません。これは製品の fusion の上限を定める規則ではなく、#407、#554 は別の出所と校正の参照を付けて改善できます。

### 8. 変化の無いフィールド

#684 は変化の無い組を返しません。上限の打切りが無い時、どの差分からも参照されない後側の要素は、対応が付いて差が無い要素です。位置、種類、正規化した文字、数値、正規キーが一致する前側の未参照要素がある時だけ、`observed_fields` に記録します。内容が同じでも正規キーか単位が違う組は記録せず、`key_conflict`／`unit_conflict` を求めます。文字から数値を読む条件は手順4と同じです。ID では対応を付け直しません。これは操作が無効だった証明ではありません。

## fail-closed

| 状況 | 結果 |
| --- | --- |
| `profile` が `None` | 全 Delta が category `UNKNOWN`、判定 `UNKNOWN`、delta なし。`profile_missing` を求め、status は `COMPLETE` にしない |
| 参照の不一致 | status `UNKNOWN`、`deltas` と `observed_fields` は空 |
| 入力 batch が `UNKNOWN`（遮蔽、古い frame、異なる source を含む） | status `UNKNOWN`。残る差分は全て `UNKNOWN` で確信度 0、`observed_fields` は空 |
| 入力 batch が `PARTIAL` | status は最良でも `PARTIAL` |
| 差分の kind が `UNKNOWN`／`UNOBSERVABLE` | Delta は `UNKNOWN`。`dialog` でも opened にしない |
| 参照先の要素が無い、または ref が重複 | `UNKNOWN`（`element_missing`） |
| 観測キーが256文字を超える | `UNKNOWN`（`key_too_long`）。変化の無い組は `observed_fields` に記録しない |
| Delta が 128件を超える | 128件で打切り、`PARTIAL`（`capacity`）、`observed_fields` は空。打ち切った対象の不在を断定しない |
| 入力 batch の reason に `capacity`、または場面の変化 | `observed_fields` は空 |

`value_unobserved` は1つだけ例外があります。観測キーが前後で違うため #684 が保留した組でも、alias で正規キーと単位が一致し、両側が数値なら比較します。

## テストと受入条件

`tests/test_semantic_change.py`。実時間に依存しません。

| 受入条件 | 確かめ方 |
| --- | --- |
| HP 60→45、goal 無し | `NUMERIC_RESOURCE`、-15、`UNKNOWN` |
| score 100→110、goal `INCREASE` | +10、`PROGRESS` |
| 逆向き、`IGNORE`、差 0 | `LOSS`、`NEUTRAL`、`NEUTRAL` |
| dialog の出現と消失 | bbox と `dialog_opened`／`dialog_closed` |
| `1,000`、`1O`、`NaN`、全角 | `UNKNOWN` と `numeric_unparsed` |
| `BEST` ラベルだけ | 得点にしない |
| `CLEAR CACHE` | `TEXT`、勝敗なし |
| 遮蔽、異なる source、単位の矛盾 | `UNKNOWN` |
| score 100→100 が可視 | `observed_fields` に同値を保存 |
| `profile` が `None` | 全て `UNKNOWN` |
| alias | 完全一致だけを解決する |
| 上限 | 128件は打切りなし、129件は `PARTIAL` |
| 英日ラベル、2配置、partial | golden の位置と値に一致 |
| 元画像由来の位置 | #659 の実画像の盤面矩形と得点の差を保持 |
| `float` で区別できない小数、長い観測キー | 例外にせず `UNKNOWN` |
| 別名の観測キーの単位、値の無い組の意味の食い違い | 登録済みと扱う／`PARTIAL` |
| 不変性 | profile の元の辞書を変えても結果が同じ |

回帰は `test_localized_change.py`、`test_change_snapshot.py` です。

## 計測

2026-12-24 に開発機（Windows 10、CPython、1プロセス）で測りました。時間は試験の合否に使いません。

| 項目 | 値 |
| --- | --- |
| golden（3事例）の期待 Delta N と出力 M | N=4、M=4 |
| precision／recall（分類、キー、差、判定、位置の全一致） | 4/4、4/4 |
| 誤確定（曖昧な表記、遮蔽、異 source、単位矛盾の試験） | 0件 |
| `interpret` の時間（128件の数値差、100回） | p50 3.0ms、p95 4.8ms |
| ピーク（tracemalloc、1回） | 0.06MB |

coverage は、golden のうち `COMPLETE` が2事例、`PARTIAL` が1事例です。

## 制約と残件

- golden の位置は手書きの値です。元画像由来の位置は #659 の 2048 実画像の盤面矩形だけで照合します。使う2枚は別々の撮影で、実際の操作の前後ではありません。得点などの個別の表示位置を元画像から記録した資料はありません。
- 手書き fixture の結果は、実画面の precision と recall を示しません。全て `UNKNOWN` にして誤確定が 0 件でも、精度を達成したとは言いません。
- profile が無い画面の意味理解、数値の locale と単位の解釈、証拠の fusion は #711 が担当します。
- profile の分割、ROI の再配分による上限超過の解消は #406、#425 が担当します。
- Runtime と #685、#686 への接続は別の作業です。

## 未決事項と判断

| 本文に無い点 | 判断と理由 |
| --- | --- |
| `role_by_element` のキー | 要素 ref。型に別の安定した識別子が無いため。ref が変わる認識器では `unknown` になる |
| `units_by_key` のキー | 観測キーを優先。同じ正規キーの別単位（例: 割合と点数）の矛盾を検出するため |
| `profile` が `None` の時の既知キー | 使わない。依頼どおり `unknown` にするため |
| 既知でないキーが profile にある | category は `UNKNOWN` のまま、goal による判定は行う。分類の列挙に該当が無いため |
| `alternatives` の中身 | 矛盾した正規キーや単位だけ。fallback は仮説を作らない |
