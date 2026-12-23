# Issue #783 操作と状態遷移の規則を、証拠と反例から仮説にする

- 目的: 未知のゲームで何をすると何が起こるかを、観測から仮説にし、反例で改めます。
- 状態: pure な型と更新規則を実装しました。Provider と Runtime への接続はありません。
- 最終確認日: 2026-12-23
- 関連: #769、#480、#710、#564、#712、#713、#761、#762、#888

## 目的

ゲーム専用の遷移シミュレーターを前提にせず、観測した事実から候補の規則を作ります。
規則は常に仮説です。確定したルールや OS 操作の許可にはしません。

## 賢者ミスクへの寄与

人は初見のゲームで「このボタンを押すと画面が開く」と当たりを付け、外れたら条件を足します。
本部品はこの「仮説を立てて反例で直す」段階を担います。
実際のゲームで理解できることは、まだ確認していません。

## 範囲

- 今回: `src/ai_game_player/world_model_hypotheses.py`（更新と予測）、`world_model_hypothesis_types.py`（型）と試験です。
- 入力: 事象 `ExperienceSlice`、提案 `MechanicsHypothesis`、直前の Store、方針です。
- 出力: `HypothesisUpdate`（状態、Store、拒否、保留、衝突）と、`predict_next` の予測です。

## 型

| 型 | 内容 |
|---|---|
| `SignalPredicate` | 信号キー、型、単位、演算子（eq ne lt le gt ge）、値。順序比較は数値だけです。 |
| `PredictedSignalDelta` | 想定または実現した変化（set、unchanged、increase、decrease）です。 |
| `ActionPattern` | 役割、位置関係、入力手順の識別子です。ゲーム固有の列挙は持ちません。 |
| `MechanicsHypothesis` | `mechanics-hypothesis/v1`。Issue の項目を持ちます。 |
| `ExperienceSlice` | 操作1回、または無操作の対照区間の前後観測です。信号は #761 の `EvaluationSignalV2` です。 |
| `MechanicsHypothesisStore` | 仮説と証拠の不変な記録です。 |

`confidence_kind` は Issue の `HEURISTIC`、`CALIBRATED`、`UNKNOWN` を使います。
`evaluation_signals.ConfidenceKind` の `UNASSESSED` は、ここでは `UNKNOWN` に当たります。
較正器がないため、本部品は `CALIBRATED` を付けません。

## 処理の流れ

```mermaid
flowchart TD
    A[事象] --> B{使えるか}
    B -- いいえ --> C[理由付きで拒否]
    B -- はい --> D[仮説ごとに判定]
    P[提案] --> Q[未検証にして登録] --> D
    D --> E[独立した出所でまとめて数える]
    E --> F[状態を決める]
    F -- REFUTED --> G[前提を足した代替仮説]
    G --> D
```

1. 次の事象は使いません。無送信、dry-run、古い世代、session・target・世代・時計の混在、操作後が新しくない観測です。
2. 提案が名乗る状態、件数、信頼度は使いません。
3. 判定は support、contradiction、out_of_scope、unobserved、spontaneous の5種です。
4. 参照、receipt、観測参照、相関 group のどれかを共有する証拠は、1件と数えます。
5. 状態は次の順で決めます。
    - 独立した矛盾があれば `REFUTED` です。
    - 操作なしでも効果が起きれば `PROPOSED` です。入力が原因とは言えません。
    - 独立支持が2件以上なら `SUPPORTED` です。
    - 前提外の観測だけなら `OUT_OF_SCOPE` です。
6. 内容が変わると版を上げ、`parent_ref` に直前の版を入れます。
7. 反証された仮説は残します。支持と矛盾を分ける非数値の事実があれば、前提にした代替仮説を作ります。
8. 別の scope の観測は、元の仮説を変えません。
9. 代替仮説は、その回に渡した事象で評価します。過去の事象も数えるには、呼出側が再び渡します。
10. 代替仮説の前提を選んだ事象は、支持に数えません。新しい独立の観測が2件そろうまで `PROPOSED` です。

観測の網羅状況は、記録ごとの判定別の件数（`HypothesisRecord.count`）で確かめます。

`SUPPORTED` は因果の確認ではありません。操作と効果が繰り返し整合した、という意味だけです。

## 予測

`predict_next` は、反証されておらず前提が観測で成り立つ仮説だけを使います。
重みは `独立観測数 / (総数 + 1)` で、残りが `unknown_mass` です。
これは経験則であり、確率ではありません。予測には `HYPOTHETICAL` と規則の版が付きます。

## 上限

| 対象 | 初期値 |
|---|---|
| 1 scope の仮説 | 32 |
| 仮説ごとの証拠 | 64 |
| 前提と効果 | 各16 |
| Store の正規化 JSON | 128 KiB |
| 1回の更新の事象 | 64 |

超えた場合は `CAPACITY` と保留の参照を返します。黙って切り捨てません。
事象数や Store の大きさの超過では、直前の Store をそのまま返します。
証拠を取りこぼした仮説は `SUPPORTED` にしません。
処理時間の目標は 50 ms です。本部品は時間を強制せず、#425 の測定対象にします。

## テスト

`python -m unittest discover -s tests -p test_world_model_hypotheses.py` を使います。
Issue の golden（画面変化、鍵の前提、自動タイマー、拒否、相関、別 scope、反証、上限）を確かめます。

## 完了条件

- 上の試験が通ります。
- 整形、コメント検査、文書検査が通ります。
- Mock の観測だけで、未知ゲームを理解できたとは主張しません。

## 残件

- #762 の型付き DSL が入ったら、本部品の演算子と置き換えます。
- #712 と #713 の経験を `ExperienceSlice` へ変換します。遅延や複数原因の帰属は #713 が担います。
- #564 の Belief との接続と、#480 の `PlanningDomain` 用 Adapter を作ります。
- #775 と #776 の計算器・遷移表への出力を作ります。
- 実験する操作の選択は #888 が扱います。
- Store の永続化、Provider の提案、通常 Runtime への接続は別の作業です。
