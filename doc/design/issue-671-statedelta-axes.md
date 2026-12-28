# Issue #671 StateDeltaの数値状態を6軸評価へ投影する

- Spec-Status: READY
- Depends-On: #491（6軸Runtime評価）
- Parent: #34（Outcome Detection / Fusion）

## 要約

- 目的: `StateDeltaDetector`が検出したHP・score・level等を、前回操作の6軸評価へ届けます。
- 状態: 最初の縦切りを実装します。
- 最終確認日: 2026-12-28
- 関連: `src/ai_game_player/runtime_evaluation_adapter.py`、`tests/test_state_metric_projection.py`

## 問題

検出器は9種類の数値状態を`changed_fields`へ記録します。評価側は`progress`と`resources`だけを読んでいました。`hp 100 -> 20`を検出しても、`survival`は未確認のままでした。

## 対応表（版 `state-metric-axis.1`）

| 軸 | 指標（左が優先） | 支持率の倍率 |
| --- | --- | --- |
| progress | `progress`、`score`、`level` | `progress`は1.0、ほかは0.5 |
| survival | `hp`、`health`、`lives` | 0.5 |
| resources | `resources`、`resource`、`currency` | `resources`は1.0、ほかは0.5 |

- 対応表は、指標名で決める汎用の意味分類です。「値が増えると良い」は仮定です。意味はゲーム次第で逆転し得ます。このため、新しく扱う指標は支持率を下げます。
- `progress`と`resources`の値と支持率は、以前と同じ算出です。ただし同じ軸の別指標と向きが食い違う時は、この2指標があっても未確認にします。
- 値は`after - before`を-1から1へ丸めます。割合や単位の換算はしません。大きさではなく向きに近い値です。
- 支持率は、根拠の確信度×信頼度×倍率です。

## 未確認にする条件

次の場合、その軸は`available=false`のままです。値を推測しません。

- 対応表にない指標名です。
- beforeかafterが欠けています。数値ではありません。boolと文字列を含みます。
- 有限の実数へ変換できません。
- 同じ軸の変化した指標どうしで、増減が食い違います。
- 同じ量の別名（`hp`と`health`、`resources`と`resource`）の片方だけが変化しています。別の量（`lives`、`level`等）の変化なし、欠測、無効値は数えません。

同じ軸では1指標だけを採用します。別名（`hp`と`health`等）は足し合わせません。

## 終端の根拠との順序

terminalの成功・失敗の根拠がある軸は、状態指標より優先します。根拠の並び順には依存しません。

## 追跡

- 6軸の`source_id`は`observed_state_metric.<指標名>`です。`source_version`は対応表の版です。
- 生のbefore/afterは、Traceの`outcome.evidence[].details.changed_fields`に残ります。`snapshot_id`で対応します。
- `source_id`が指標名を持つため、`evaluation_vector`は接頭辞で`observed_metric`に分類します（既定値）。

## 変えないこと

- 検出器は`unchanged_fields`（前後で同じ数値指標）の記録だけを足します。変化の判定は変えません。
- Outcomeの融合、候補の仮説、Safety、許可集合、実行receiptの判定は変えません。
- semanticの自己申告と画面差分から、数値の軸は作りません。
- projectionの契約（`runtime-evaluation/v1`）は変えません。

## 試験

`tests/test_state_metric_projection.py`で次を確認します。指標ごとの軸、別名、食い違い、数値でない値、巨大な整数、終端との順序、候補仮説との分離、実Session経由の`hp`。

## 残件

- ゲームごとの対応表（向き・単位・上限）を、信頼済み構成から注入する仕組み。
- 単位の不一致の検出。対応表が単位を持たないため、現在は判定できません。
- 巨大な整数は、検出器側の`_add_generic_deltas`でも例外になり得ます。
- `irreversible_loss`への対応、実ゲームでの確認。
