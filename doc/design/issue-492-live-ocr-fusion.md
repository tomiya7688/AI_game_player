Spec-Status: READY
Decision-Gaps: GUI・Headless既定Sessionからの構成（config供給元）は本PRの範囲外。実ゲームでの精度比較は未実施。
Parent: #9（Closed残件）、#70
Last-Checked: 2026-12-25
Depends-On: #405・#407・#509は閉じない（精度改善の比較は実数値で示す）。#226（Remote OCR）は使わない。

# Issue #492 LiveObservationServiceの同一Sessionで既存OcrFusionPipelineを使うLiveOcrFusionAdapter

## 要約

通常の`LiveObservationService.capture_observation()`は、Frameごとに`ocr_factory()`と`analyzer_factory()`を呼び、OCRとAnalyzerを毎回作り直します。そのため、既存の`OcrFusionPipeline`（`ocr_provider.py`）は通常経路で組み立てられておらず、時間方向の履歴も保持されません。

本PRは、Session（`LiveObservationService`の寿命）ごとに1回だけ`OcrFusionPipeline`を構成して所有する`SessionOcrFusionAdapter`を追加します。既定の単一OCR経路は変えません。融合は`mode="fused"`を明示した時だけ有効になります。

外部VLM APIとRemote OCRは使いません。複数OCR本体の再実装もしません。融合の計算は既存の`OcrFusionPipeline._fuse`をそのまま使います。

## 成果物

- `src/ai_game_player/live_ocr_fusion.py`（新規）: `LiveOcrFusionConfig`、`SessionOcrFusionAdapter`。
- `src/ai_game_player/observation_service.py`（変更）: 任意の`ocr_fusion_config`を受け取り、融合時だけAdapterとAnalyzerをService寿命で保持する。既定経路は変えない。
- `src/ai_game_player/ocr_provider.py`（小変更）: `OcrFusionPipeline.fuse_results`（公開の薄い関数）を追加する。`_fuse`の計算は変えない。
- `tests/test_live_ocr_fusion.py`（新規）と `tests/fixtures/ocr/live_fusion.json`（新規）。
- `doc/versions.md` に1項、`generated/` は `tools/generate_docs.py` で更新。

`pipeline.py`・`safety_guard.py`は変更しません。`perception_stage.py`は他PRが変更中のため触りません。

## 現状調査

- `observation_service.py` の `capture_observation` は、`analyzer_factory(self.ocr_factory())` を毎Frame呼びます。既定の `ocr_factory` は `TesseractOcrRecognizer.optional()` です。
- `frame_analyzer.py` の `FrameAnalyzer.analyze` は、OCRが `recognize_batch` を持つ時に `OcrBatch` を使い、`ocr_candidates`・`ocr_results`・`ocr_provider_status`・`ocr_fallback_used` を `features` へ入れます。座標は `_transform_candidate_dicts` で元画面へ戻します。Tesseract（`recognize` のみ）は既存の分岐のままです。
- `ocr_provider.py` の `OcrFusionPipeline` は、`recognize_batch(frame, frame_id)` で主系の提供元を実行し、結果が空または最大信頼度が `fallback_threshold`（0.55）未満なら fallback を実行します。`_fuse` は同じ文字列かつIoU 0.4以上の結果を1要素にまとめ、`_history` の直近フレームの一致数を時間支持として加算します。提供元の例外は `error` の状態として隔離されます。`OcrBatch` は `results`・`elements`・`statuses`・`fallback_used` を持ちます。
- `OcrResult` は `source`・`model`・`preprocessing`・`frame_id` を持ち、融合の出所（provenance）になります。
- `capture_metadata.frame_id` は `f"{stream_id}:{source_generation}:{frame_id}"` で、Observationの最終Frame識別子です。

## 入出力

### 入力

- `LiveOcrFusionConfig`（frozen dataclass）
  - `mode`: `"single"`（既定）または `"fused"`。
  - `providers`: `tuple[OcrProviderConfig, ...]`。呼び出し側が渡すobjectだけを使います。Remote提供元はこのモジュールで作りません。
  - `max_results`: 既定128。1以上の整数。融合要素の上限です。
  - `max_latency_ms`: 既定250。正の有限値。1回の融合の期限です。
- `SessionOcrFusionAdapter(config)`
  - `begin_frame(frame_id: str)`: 次の`recognize_batch`が使うcapture frame識別子を設定します。
  - `recognize_batch(frame: ScreenFrame, frame_id: str) -> OcrBatch`: `FrameAnalyzer`から呼ばれます。設定済みのframe識別子があれば、それを使います。
  - `reset()`: 時間履歴を捨てます（提供元は作り直しません）。
  - `close()`: 提供元の`close`を1回だけ呼びます。冪等です。

### 出力

- `OcrBatch`（既存型）。`statuses` の末尾に、Adapterが付けた監査の項目（`provider="live_ocr_fusion"`）を追加することがあります。

## 上限と期限

- 融合要素は`max_results`で切ります。切った時は、`statuses`に`state="truncated"`と切る前の件数を残します。生の結果（`results`）も同じ上限で切り、`state="truncated_results"`を残します。下流の`fusion_context`は`ocr_results`が`MAX_INPUTS`（256）を超えると拒否するため、`max_results`は256以下に制限します。部分結果を黙って確定しません。
- 融合の期限は`max_latency_ms`です。同期的な提供元は途中で止められないため、期限は実行後の判定です。超過した時は、主系（fallback以外）の提供元の結果だけを使う単一OCRに戻し、`state="deadline_exceeded"`を残します。
- 提供元の数は設定の数で決まり、Adapterは追加の提供元を作りません。
- 融合の計算と時間履歴は`OcrFusionPipeline`の既存の上限（`temporal_window=3`）を使います。閾値は既存の既定値のままで、新しく調整しません。

## 失敗時の扱い

- 提供元の例外: 既存の隔離により、その提供元だけ`error`になり、他の提供元の結果は使います。
- 提供元が全部空: fallbackを実行します。fallbackも空なら、要素は空です。低信頼の結果を高信頼へ上げません。
- 期限超過: 上の単一OCRへ戻します。戻した時、fallbackの提供元の状態は`skipped`（結果は捨てた）にします。
- 監査の項目（`provider="live_ocr_fusion"`）は、`fusion_context`が手法の数にも失敗にも数えません。未知の状態で`fusion_context`が例外にならないよう、この項目だけ読み飛ばします。
- Frameの世代が変わった時（ウィンドウ変更・ROI変更による`source_generation`の変化、Scene変更時の呼び出し元の`reset`）: `LiveObservationService`が時間履歴を`reset`します。
- Adapterを閉じた後の`recognize_batch`: `RuntimeError`を送出します。
- `config`が不正（`mode`が不明、`fused`で提供元が0、提供元の`(name, model, preprocessing)`が重複、`max_results`や`max_latency_ms`が不正）: 生成時に`ValueError`を送出します。

## Serviceの変更

- `ocr_fusion_config`が`None`または`mode="single"`の時は、既存の`ocr_factory`と`analyzer_factory`をFrameごとに呼ぶ経路をそのまま使います。
- `mode="fused"`の時は、初回のFrameでAdapterとAnalyzerを1回だけ作り、Service寿命で保持します。Frameごとに作り直しません。
- 各Frameの前に`begin_frame(capture_frame_id)`を呼び、`analyze`の後に終了します。結果の`frame_id`は`capture_metadata`と一致します。
- `source_generation`が前回と変わった時に`reset`します。
- `reset_ocr_fusion_history()`は、呼び出し元がSceneの切替を知った時に時間履歴を捨てます。
- `close()`は、producerの停止が成功した後にAdapterを`close`します。

## 受入条件ごとの試験

試験は `tests/test_live_ocr_fusion.py`（27件）と既存の `test_observation_service.py`・`test_ocr_provider.py`・`test_frame_analyzer.py` の回帰、`test_fusion_context.py`を含む関連7ファイル（計79件）が通過しました。

| 受入条件 | 試験 | 結果 |
| --- | --- | --- |
| 既定の単一OCRを変えない | 既存試験の回帰。`test_default_path_still_builds_ocr_per_frame`（Frameごとに`ocr_factory`が呼ばれる） | 通過 |
| fake OCR 2種＋fallbackを同一Sessionで使う | `test_two_providers_agreeing_are_fused_into_one_element`、`test_same_text_in_different_boxes_stays_separate`、`test_empty_primary_uses_fallback` | 通過 |
| 1提供元の例外・Model無し | `test_provider_error_is_isolated`、`test_provider_without_model_fails_alone` | 通過 |
| OCR/Analyzerの生成回数が有界 | `test_fused_session_builds_analyzer_once_and_reuses_provider`、`LiveOcrFusionMeasurementTests`（50 Frame） | 通過 |
| 時間窓・世代 | `test_temporal_history_boosts_repeats_until_reset`、`test_source_generation_change_resets_temporal_history`、`test_scene_reset_and_roi_change_clear_temporal_support` | 通過 |
| 期限超過・上限超過 | `test_deadline_exceeded_returns_primary_only`、`test_result_limit_truncates_and_records_status`、`test_result_limit_caps_raw_results_to_stay_within_downstream_input_limit` | 通過 |
| Stop・最後のclose | `test_close_releases_each_provider_once_and_rejects_later_use`、`test_close_releases_fusion_provider_once` | 通過 |
| stale frame | `test_stale_frames_never_reach_the_providers`（提供元の呼び出し0回） | 通過 |
| Frameサイズ変換（ROI） | `test_roi_local_boxes_are_mapped_back_to_the_capture_coordinates`（ROI内の(2,3)が(12,23)へ戻る） | 通過 |
| Frameの同一性 | `test_frame_object_is_passed_to_provider_without_copy`（提供元が受けた物が元のFrameと同一object） | 通過 |
| 結果がObservationまで届く | `test_fused_results_reach_observation_with_matching_frame_id` | 通過 |
| 下流（`fusion_context`）が上限・期限の監査を読める | `test_capped_and_deadline_observations_are_read_by_the_contribution_adapter`（監査の項目は手法の数・失敗に数えない） | 通過 |
| 結果がDecisionの候補まで届く | `test_decision_pipeline_receives_the_fused_candidate`（`DecisionPipeline.run()`の候補にfused sourceとframe_idが届く） | 通過 |

### 計測（合成Frame・50枚・同一出力源）

単一OCRと融合の`ocr_a`は同じ出力（PLAYと、5枚に1枚だけ0.9で誤読するPLAV）を返します。融合の`ocr_b`はPLAYだけを返します。実行は`measure_frames`（試験モジュール内）で行いました。

| 経路 | OCR生成 | Analyzer生成 | 候補数/Frame | 上位1件が誤り | p50 ms | p95 ms | tracemalloc峰 KiB |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 単一OCR | 50 | 50 | 2.0 | 10/50 | 28.6 | 82.8 | 66 |
| 融合（2提供元） | 0 | 1 | 2.0 | 10/50 | 30.6 | 55.2 | 649 |

- 読み取り: 融合はOCR生成を毎Frameから1回のAdapterに減らした。一方、高信頼の誤読（0.9）は融合でも覆らず、誤りの件数は単一OCRと同じだった。今回の合成条件では精度改善は確認できない。
- p50/p95はProducerの待ちを含む1回の`capture_observation`の時間で、OCR単独の時間ではない。合成の単発計測で、ばらつきが大きい。
- tracemalloc峰は融合の方が大きい（649 KiB対66 KiB）。原因は未調査。Frame copyは行っていないことを上の試験で確かめた。
- 実機・実OCR言語データでの数値ではない。

## 残件

- GUI・Headless既定Sessionからの構成（`perception_stage.py`がPR #1138で変更中のため触らない）。設定の供給元は次の作業。
- 同期提供元を途中で止める事前のtimeoutは実装しない（スレッド化が必要になるため）。期限は実行後の判定。
- 実ゲーム・実OCR言語データでの精度比較は未実施。合成の計測では融合の改善が出なかった。
- Trace（Journal）の書式と件数は未確認。試験は`DecisionPipeline.run()`の後、保存先ディレクトリ内のファイルに`frame_id`が含まれることを確かめた。
- 融合時のtracemalloc峰の増加の原因は未調査。
- Remote OCR（#226）は使わない。
