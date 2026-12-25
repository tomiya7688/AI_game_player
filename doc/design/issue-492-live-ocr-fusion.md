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

- 融合要素は`max_results`で切ります。切った時は、`statuses`に`state="truncated"`と切る前の件数を残します。部分結果を黙って確定しません。
- 融合の期限は`max_latency_ms`です。同期的な提供元は途中で止められないため、期限は実行後の判定です。超過した時は、主系（fallback以外）の提供元の結果だけを使う単一OCRに戻し、`state="deadline_exceeded"`を残します。
- 提供元の数は設定の数で決まり、Adapterは追加の提供元を作りません。
- 融合の計算と時間履歴は`OcrFusionPipeline`の既存の上限（`temporal_window=3`）を使います。閾値は既存の既定値のままで、新しく調整しません。

## 失敗時の扱い

- 提供元の例外: 既存の隔離により、その提供元だけ`error`になり、他の提供元の結果は使います。
- 提供元が全部空: fallbackを実行します。fallbackも空なら、要素は空です。低信頼の結果を高信頼へ上げません。
- 期限超過: 上の単一OCRへ戻します。
- Frameの世代が変わった時（ウィンドウ変更・ROI変更による`source_generation`の変化、Scene変更時の呼び出し元の`reset`）: `LiveObservationService`が時間履歴を`reset`します。
- Adapterを閉じた後の`recognize_batch`: `RuntimeError`を送出します。
- `config`が不正（`mode`が不明、`fused`で提供元が0、提供元の`(name, model, preprocessing)`が重複、`max_results`や`max_latency_ms`が不正）: 生成時に`ValueError`を送出します。

## Serviceの変更

- `ocr_fusion_config`が`None`または`mode="single"`の時は、既存の`ocr_factory`と`analyzer_factory`をFrameごとに呼ぶ経路をそのまま使います。
- `mode="fused"`の時は、初回のFrameでAdapterとAnalyzerを1回だけ作り、Service寿命で保持します。Frameごとに作り直しません。
- 各Frameの前に`begin_frame(capture_frame_id)`を呼び、`analyze`の後に終了します。結果の`frame_id`は`capture_metadata`と一致します。
- `source_generation`が前回と変わった時に`reset`します。
- `close()`は、producerの停止が成功した後にAdapterを`close`します。

## 受入条件ごとの試験

| 受入条件 | 試験 | 状態 |
| --- | --- | --- |
| 既定の単一OCRを変えない | 既存の`test_observation_service.py`と`test_ocr_provider.py`の回帰。`fused`未指定でFrameごとに`ocr_factory`が呼ばれること | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| fake OCR 2種＋fallbackを同一Sessionで使う | `tests/test_live_ocr_fusion.py`で、2種の一致（融合要素の出所が両方）、同文字で別bbox（別要素）、主系が空でfallback使用 | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| 1提供元の欠落・例外 | 例外の提供元の状態が`error`、他の結果は残る | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| OCR/Analyzerの生成回数が有界 | 同じServiceで複数Frameの`capture_observation`を実行し、`ocr_factory`と`analyzer_factory`が1回ずつ | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| 時間窓・世代 | 世代が変わると履歴がresetされ、同じ文字の時間支持が消える | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| 期限超過・上限超過 | 時計を差し替えて期限超過を再現。上限超過は`truncated`の監査 | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| Stop・最後のclose | `close`は提供元の`close`を1回だけ呼ぶ。閉じた後の呼び出しは失敗する | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| 結果がObservationまで届く | `FrameAnalyzer`経由で`ocr_results`・`ocr_provider_status`・`ocr_fallback_used`が入り、`capture_metadata.frame_id`と一致する | 実施済み（tests/test_live_ocr_fusion.py・既存試験の回帰、計42件通過） |
| Decision候補・Verifierまで届く | 未実施。`DecisionPipeline.run`の結線試験は本PRでは行わない | 残件 |
| p50/p95・heap・Frame copy | 未実施。実機のOCRを使う計測はしない | 残件 |

## 残件

- `DecisionPipeline`までの統合試験、GUI・Headless既定Sessionからの構成（`perception_stage.py`を触らないため、供給は次の作業）。
- 同期提供元を途中で止める事前のtimeoutは実装しません（スレッド化が必要になるため）。期限は実行後の判定です。
- 実ゲーム・実OCR言語データでの精度比較、単一OCRとの差の数値は未確認です。
- Remote OCR（#226）は使いません。
