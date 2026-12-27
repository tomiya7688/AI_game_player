# Issue #501: UiRecognitionMemory の位置依存の再照合と、輝度ハッシュだけでのゲーム横断昇格の防止

- 関連: Issue #501、#10（UI Cascade の監査元）、PR #71（merged）、#493（Runtime wiring）、#419、#186、#11、#19
- 対象コード: `src/ai_game_player/ui_recognition.py` の `UiRecognitionMemory`、`KnownUiDetector`、`CrossGamePrototypeDetector`
- 最終確認日: 2026-12-27

## 1. 問題

1. 既知UIの再照合は、保存sampleの正規化bboxの位置だけで指紋を比べる。UIが動いたりresizeしたり、ダイアログがずれたりすると、同じ見た目でも一致しない（false negative）。
2. `promote_cross_game(min_games=2)` は、4x4輝度指紋と typeが2ゲームで一致するだけでprototypeを作る。似た色の別ボタンが横断「知識」として誤昇格しうる（false positive）。操作結果（transition）が一致するかは検証していない。

## 2. 目標

- 位置が動いても、保存bboxの近傍を探索して再検出できる。ただし、近傍に同程度に似た候補が複数ある場合は確定しない。
- 4x4輝度一致だけでは横断昇格しない。ゲームごとの操作結果（transition_id）が一致し、昇格の根拠が残ること。
- 同じ見た目でも操作結果が違う要素、および否定例（hard_negative）と同じ見た目の要素は昇格しない（fail-closed）。
- 既存の保存データ（`samples` / `prototypes` のJSON）を読み込めること。

## 3. 採用案

### 3.1 近傍探索による再検出（`_detect_samples` / `detect_prototypes`）

- 保存bboxの周囲を、幅・高さの25%（最低1px）の範囲で、短辺の1/8（最低1px）を歩幅として探索する。
- 各候補の指紋を既存式（`_fingerprint`）で求め、類似度が最大の候補群を採る。
- 最大候補の類似度が閾値未満なら要素を作らない。
- 最大候補群（同点）の中心を確定位置とする。4x4指紋の解像度の内側では同点の位置が並ぶため、中心を採ることで偏りを抑える。
- 閾値以上で最大との差が0.01以内の候補が、確定位置と重ならない（IoU < 0.5）場所にあれば「曖昧」として確定しない（要素を作らない）。
- 照合の高速化（結果は変えない）: 参照指紋は整数列にしてから使い、各候補は区画ごとの輝度差の合計が「閾値を満たせる上限」を超えた時点で捨てる。閾値未満の候補は、確定・中心化・曖昧判定のどれにも使わない。同じ保存位置と指紋のsampleは、1回の検出内で探索結果を再利用する。
- 探索範囲や候補数の上限による打ち切りは設けない。
- 出力の `DetectedElement.bbox` は確定位置。`confidence` は既存式 `confidence * similarity` を使う。
- 精度の限界: 4x4指紋は格子の中心だけを見るため、位置は数px（幅の約1/8程度）より細かくは決まらない。試験では8px幅のUIを2px動かした時に、中心化後に元の位置（6,4）へ戻ることを確かめる。

### 3.2 横断昇格の条件（`promote_cross_game`）

グループ `(visual_id, element_type)` ごとに、以下をすべて満たす時だけprototypeを作る。

1. 正例（positive）を持つゲームが `min_games` 以上ある。
2. 同じ `transition_id` を持つ正例が、`min_games` 以上の異なるゲームにある（操作結果の一致）。`transition_id` が空の正例は根拠に数えない。
3. 同じ `visual_id` の否定例（hard_negative）が、どのゲームにもない（否定例と同じ見た目は昇格しない）。
   - 否定例の判定は `visual_id` 単位で全ゲーム・全transitionを対象にする。否定例のゲームや `transition_id` で範囲を絞らないため、否定例と同じ見た目が別ゲーム・別transitionの共有だけで昇格する抜け道はない（レビュー指摘 luna-02 を検証し、反例の試験で確認）。

昇格したprototypeは `validation = "transition_shared_v1"` を持つ。`detect_prototypes` は、この印が無い（旧版で作られた）prototypeを転用しない。旧データは読み込めるが、次回 `promote_cross_game` 実行で置き換わる。

### 3.3 互換性

- `UiRecognitionSample` のフィールドは変更しない。
- `UiPrototype` に任意フィールド `validation`（既定 `None`）を追加する。旧JSONには無いため `from_dict` は `None` を入れる。
- `samples` と `prototypes` の配列構造は変えない。

## 4. 未実装（残件）

- 実際の操作Outcome（画面遷移の観測）によるvalidation。現状は `transition_id` の一致を、操作結果の代理として使う。実Outcomeとの照合は未実装。
- 独立したObservation/Verifier/Safetyによる入力前確認。知識由来の候補は、現状でも既存の `UiDetectionPipeline` の経路を変えない。soft priorとしての接続は未実装。
- サンプル数の増加に対する実運用の計測（I/O・メモリ・p95）と、全sampleのJSON再読込の対策は未実施。探索時間は合成画面で計測し、打ち切りにより短縮した（検証記録を参照）。
- 位置変化・resizeの実画面での再現は未確認。試験は合成画面のみ。

## 5. テスト方針

決定的な合成画面で、以下を検証する。

- 位置変化（保存位置から数pxずれたUI）を近傍探索で再検出できる。
- 近傍に同じ輝度の別要素が複数ある場合は確定しない（曖昧）。
- 4x4輝度が同じでも、transitionが違う2ゲームは昇格しない（反例）。
- 同じ輝度・同じtransitionの2ゲームは昇格する（正例）。
- 同じ見た目の否定例があれば昇格しない。
- 否定例が昇格対象と同じゲーム・同じtransitionにあっても昇格しない（`test_hard_negative_in_a_shared_game_blocks_promotion`）。
- 未知ゲームは要素を返さない（false positive 無し）。
- 旧版prototype（`validation` 無し）は転用しない。旧JSONは読み込める。

検証の詳細は `doc/verification/issue-501-ui-memory-safety.md` に記録する。
