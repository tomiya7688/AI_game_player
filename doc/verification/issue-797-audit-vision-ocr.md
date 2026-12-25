# Close済みのVision・OCR・Evaluation手法の受入条件と実行経路の監査（#797）

## 結論

部品と単体試験は、対象の10 Issueすべてにあります。一方、通常の起動経路（GUI）から使われない部品が多くあります。

- 対象の受入条件は69行です。部品の判定は、満たすが64行、満たさないが3行、確認不能が2行です。
- 本番経路でそのまま働く行（満たす・Runtime）は26行です。残りは満たすがCoreが35行、Mismatchが3行です。
- #11、#38、#39の部品は、本番で使われません。OCR融合（#9）、UI検出の段階実行と認識メモリ（#10）も同じです。
- #38と#39は、題名が「Monitor Core」です。部品だけの範囲なので、Closeは誤りとしません。実行経路への接続は#496と#497が持ちます。
- 安全と終了判定に不足があります。日本語の「セーブデータを削除」はSAFEになります（#504）。`INCOMPLETE`は成功と判定されます（#509）。
- 実画面・実ゲームでの確認（Field）は0行です。
- Open Issueが見つからない不足は5件です。末尾の「後続候補」に挙げます。新しいIssueは作っていません。

## 条件

- 日付: 2026-12-26
- 対象コミット: `0e4d5ae`（`origin/main`）。行番号はこのコミットのものです。
- 環境: Windows 10、Python 3.14.11、pytest 9.1.1。`pytesseract`は未導入です。
- 対象Issue: #2、#8、#9、#10、#11、#12、#22、#34、#38、#39。
- 方法: Issueの完了条件を1行ずつ取り、実装、本番の呼び出し元、試験の順に確かめました。呼び出し元は`src/`内のimportと生成箇所を検索しました。挙動は末尾の再現スクリプトで確かめました。
- 本番経路: `__main__.py` → `app.py` → `application_workflow.py` → `runtime/session_composition.py` → `pipeline.py` → `engine.py`です。`e2e_runner.py`は本番経路に含めません。

### 判定と分類

判定は、条件文の能力が部品として成り立つかです。本番で働くかは判定に含めず、分類で示します。「満たす」でもCoreやMismatchの行は、製品では使えません。

| 分類 | 意味 |
|---|---|
| Core | 部品と試験はあるが、本番経路から届かない |
| Runtime | 本番経路から届く |
| Field | 実画面・実ゲームで確認した |
| Mismatch | 届くが、条件の趣旨を満たさない |
| Unverified | 確かめられない |

## 試験の実行結果

`python -m pytest tests/test_<名前>.py -q -p no:cacheprovider`を1ファイルずつ実行しました。下の28ファイルはすべて終了コード0です。

| 名前（件数） |
|---|
| screen_similarity(1)、perceptual_hasher(9)、bright_region_detector(3)、candidate_merger(8)、candidate_identity(28)、frame_analyzer(5)、loop_guard(2)、application_workflow(12) |
| evaluation_primitives(6)、runtime_evaluation_adapter(16)、decision_context(16)、action_safety(12) |
| ocr_provider(10)、ocr_detector(2)、ocr_recognizer(2)、ui_recognition(9)、known_ui_cascade(10)、ui_embedding(8)、perception_stage(8) |
| outcome(2)、outcome_detectors(28)、outcome_fusion(11)、execution_outcome_attribution(16)、provider_outcome(2) |
| self_check(16)、unknownness(19)、unknownness_pipeline_wiring(7)、session_composition(13) |

以下の表の「試験」は、`tests/test_`と`.py`を省いた名前と、主な試験関数です。`src/ai_game_player/`も省きます。

## 元IssueとMerged PR

| Issue | 閉じたPR | 関連PR |
|---|---|---|
| #2 | #66 | #54、#55 |
| #8 | #68 | #657（#491の接続） |
| #9 | #70 | |
| #10 | #71 | #399（#39） |
| #11 | #72 | |
| #12 | #73 | |
| #22 | #74 | #852（#495の同一性検査） |
| #34 | #134 | |
| #38 | #348 | |
| #39 | #399 | |

## 受入条件の台帳

### #2 画面認識

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| 完全一致以外の画面類似度を数値化できる | 満たす・Runtime | `screen_similarity.py:11`。`game_session.py:387`→`loop_guard.py:15`。`outcome_detectors.py:263` | screen_similarity、loop_guard::detects_nearly_same_perceptual_hashes | |
| OCR以外の画像由来UI候補を1種類以上生成できる | 満たす・Runtime | `frame_analyzer.py:54`、`bright_region_detector.py:74`。ただし確信度0で、許可されない（P3、P5） | bright_region_detector::bright_non_ui_patch_is_not_allowed_as_an_action | 後続候補1 |
| 複数sourceをDetectedElementへ統合できる | 満たす・Runtime | `application_workflow.py:358-379`（自動操作、OCR、画像の統合）。`app.py:879`から呼ぶ | application_workflow、candidate_merger::merged_candidate_reports_every_contributing_source | |
| 重複候補をbbox/text/confidence等で統合できる | 満たす・Runtime | `candidate_merger.py:118`、`application_workflow.py:379` | candidate_merger、candidate_identity（衝突と曖昧の否定例を含む） | |
| fixture画像による回帰テストがある | 満たす・Core | 合成した画素の試験。実ゲーム画像ではない | frame_analyzer::fixture_image_emits_common_detected_element_and_legacy_candidate | |

### #8 汎用評価

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| 共通`EvaluationResult`がある | 満たす・Runtime | `evaluation_primitives.py:48`、`evaluation_vector.py:40`←`runtime_evaluation_adapter.py` | evaluation_primitives | |
| 6軸をゲーム固有コードなしで計算できる | 満たす・Runtime | `engine.py:159`。通常の起動では候補の予測がなく、候補の軸は利用不可。前回の実績は実入力時だけ | runtime_evaluation_adapter::default_session_receives_all_axes_without_inventing_survival_or_progress | #671 |
| 評価軸ごとの重みを変更できる | 満たす・Core | `EvaluationProfile`。`application_workflow.py:191`は`evaluation_profile`を渡さず、GUIから変えられない | runtime_evaluation_adapter::explicit_profile_changes_real_session_ranking_and_keeps_allowed_and_safety | #764、#765、#767 |
| Outcomeから評価ベクトルを生成してDecision Contextへ渡せる | 満たす・Runtime | `engine.py:159`。モデル送信には既定で含めない（P8） | runtime_evaluation_adapter::real_executed_session_observation_becomes_only_previous_actual_evaluation、dry_runは実績にしない否定例あり | |
| 各軸・confidence・最終scoreをログで追跡できる | 満たす・Runtime | `decision_context.py:576`付近（`include_evaluation=True`でtraceへ保存）（P8） | runtime_evaluation_adapter、decision_context | |

### #9 OCR

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| OCRが共通Provider化されている | 満たす・Core | `ocr_provider.py:76`。本番は`observation_service.py:511`がTesseractを直接使う | ocr_provider::legacy_recognizer_adapter_adds_provenance | #492 |
| 軽量OCRを実画面へ接続できる | 確認不能・Unverified | 経路は`observation_service.py:180`→`frame_analyzer.py:38`。本環境は`pytesseract`がなく、`where tesseract`も該当なしで、実行していない | ocr_recognizer（代役のTesseract） | #492 |
| 複数OCRを同時利用できる | 満たす・Core | `ocr_provider.py:163`。`src/`内に生成箇所がない | ocr_provider::multiple_providers_fuse_agreeing_text_and_boxes | #492 |
| 各結果にsource/confidence等のprovenanceがある | 満たす・Mismatch | 型にはある。本番の`ocr_recognizer.py`の結果は文字、矩形、confidenceだけ | ocr_provider::frame_analyzer_preserves_raw_provenance_and_fused_elements（融合器を注入） | #492 |
| 複数結果をDetectedElementへ統合できる | 満たす・Core | `ocr_provider.py:259`。`frame_analyzer.py:67`の分岐は本番の認識器では通らない | ocr_provider::conflicting_text_in_same_region_stays_separate | #492 |
| 低confidence時のfallback経路がある | 満たす・Core | `ocr_provider.py:246`。画面全体の最大confidenceで決める | ocr_provider::low_confidence_primary_triggers_fallback、high_confidence_primary_skips_fallback | #492、#500 |
| 誤Decision/誤操作への影響を評価できる | 満たす・Core | `ocr_provider.py:325`。呼び出すのは試験だけ。実データの評価は未確認 | ocr_provider::decision_impact_separates_recognition_only_from_downstream_error | #492 |

### #10 UI検出と認識メモリ

`PerceptionStage`、`UiDetectionPipeline`、`UiRecognitionMemory`は、本番で生成されません。仮に注入しても、GUIの観測元は統合済みです（`application_workflow.py`の`MemorySource`）。そのため`pipeline.py`の`_read_candidates`は認識段階を飛ばします。

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| 初見ゲームでUI候補を自動取得できる | 確認不能・Mismatch | 画像由来は確信度0で操作できない（P3）。OCR由来は本環境で実行できない | ui_recognition::initial_game_uses_generic_provider（代役） | #493、後続候補1 |
| detectorを差し替え/併用できる | 満たす・Core | `ui_recognition.py:69` | ui_recognition::multiple_detectors_fuse_source_and_confidence | #493 |
| source/confidenceをDetectedElementへ保持できる | 満たす・Runtime | `models.py`の`DetectedElement`、`bright_region_detector.py:74` | ui_recognition、bright_region_detector | |
| game-specific Recognition Memoryを蓄積できる | 満たす・Core | `ui_recognition.py:238`。`record`の本番の呼び出しがない | ui_recognition::memory_keeps_visual_interaction_transition_and_negative_separate | #493 |
| 既知UIを軽量経路だけで再検出できるケースがある | 満たす・Core | `ui_recognition.py:84-89` | ui_recognition::known_ui_skips_generic_detector、unknown_ui_falls_back_to_generic_detector | #493、#499 |
| visual/interaction/transition identityを分離できる | 満たす・Core | `ui_recognition.py:247` | ui_recognition（同上の分離試験） | #493 |
| positive/negative sampleを保存できる | 満たす・Core | `ui_recognition.py:247` | ui_recognition（同上） | #493、#501 |
| unseen gameでcross-game transferを評価できる | 満たす・Core | `ui_recognition.py:285`、`:432`。実ゲームは未確認 | ui_recognition::cross_game_transfer_metrics_measure_miss_and_false_positive、cross_game_prototype_requires_multiple_games | #493 |

### #11 UI埋め込み

`EmbeddingPipeline`と`EmbeddingMemory`は、本番で生成されません。8行すべてCoreです。

| 受入条件 | 判定・分類 | 根拠 | 試験（ui_embedding） | 未達のリンク |
|---|---|---|---|---|
| Embedding Providerを差し替えられる | 満たす・Core | `ui_embedding.py:225` | fallback_runs_only_for_missing_lane、fallback_is_skipped_when_primary_lane_exists | #494 |
| visual/semantic embeddingを別々に保持できる | 満たす・Core | `ui_embedding.py:85`、`:121`。semanticは文字列ハッシュで、意味の近さは測らない | visual_and_semantic_embeddings_stay_separate_with_metadata | #494 |
| model/version等のmetadataがある | 満たす・Core | `ui_embedding.py:15` | 同上 | #494 |
| embedding cacheがある | 満たす・Core | `ui_embedding.py:193` | exact_crop_cache_skips_repeated_provider_call、persistent_cache_round_trip | #494 |
| nearest-neighbor retrievalができる | 満たす・Core | `ui_embedding.py:403` | nearest_neighbor_keeps_embedding_spaces_isolated | #494 |
| Prototype Memoryへ接続できる | 満たす・Core | `ui_embedding.py:436` | ui_prototype_builds_model_specific_centroid | #494 |
| same-game retrievalを評価できる | 満たす・Core | `ui_embedding.py:512`。合成データだけ | same_game_and_cross_game_retrieval_metrics | #494 |
| unseen-game/cross-game retrievalを評価できる | 満たす・Core | 同上。実ゲームは未確認 | 同上 | #494 |

### #12 Decision Context

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| raw認識結果を直接Decision LLMへ渡さない | 満たす・Runtime | `provider.py:273`（`choose_context`）。別経路の結果評価`provider.py:161`は観測全体を送る | decision_context::context_is_compact_and_keeps_recognition_separate_from_utility | |
| StateとActionCandidateを構造化できる | 満たす・Runtime | `engine.py:149`、`decision_context.py:1152` | decision_context | |
| 各Evaluatorが全候補scoreとconfidenceを返せる | 満たす・Runtime | `decision_context.py:198`、`:251` | decision_context::decision_context_records_batch_duplicate_rejection_reason | |
| Evaluation Fusionとconflict検出ができる | 満たす・Mismatch | `decision_context.py:325`。既定の2評価器は正の点を返さず、conflictは常にFalse（P4） | decision_context::evaluation_fusion_detects_conflict（正の点を手で与える） | 後続候補2 |
| Knowledgeをcandidate別に関連付けられる | 満たす・Runtime | `engine.py:105`、`decision_context.py:336`。実データでの命中は未確認 | decision_context::candidate_knowledge_keeps_source_confidence_and_provenance | |
| source/confidence/uncertaintyを保持できる | 満たさない・Mismatch | `decision_context.py:94`。評価と知識のsourceは残るが、候補の認識元（OCR、画像、自動操作）が残らない | decision_context | 後続候補3（#853が近い） |
| 小型LLM向けDecision Context JSONを生成できる | 満たす・Runtime | `provider.py:273` | decision_context | |
| Decision/評価/Outcomeの履歴を追跡可能にできる | 満たす・Runtime | `engine.py:550-647`。Outcomeは実入力時だけ | decision_context::trace_binds_snapshot_decision_evaluations_and_knowledge、execution_outcome_attribution | |

### #22 Action Safety

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| recognition confidenceとsafety scoreを別管理できる | 満たす・Runtime | `action_safety.py:258`、`pipeline.py:490` | action_safety::recognition_confidence_is_separate_from_safety | |
| screen/window外や不正parameterを検出できる | 満たす・Runtime | `action_safety.py:258`以降 | action_safety::outside_screen_and_missing_parameters_are_blocked | |
| destructive/irreversible/high-riskを分類できる | 満たさない・Mismatch | `action_safety.py:195`は英語の固定句。「セーブデータを削除」「購入を確定」はSAFE（P2） | action_safety::irreversible_action_is_suspicious_and_requests_independent_evidence（英語） | #504 |
| goal/contextと明らかに矛盾するActionを検出できる | 満たさない・Mismatch | 上の分類が前提で、日本語の操作は検査されない。期待効果と短期目標は本番で設定されない（`pipeline.py:1081`） | action_safety::session_action_can_be_goal_aligned_but_remains_high_risk、expected_effect_conflict_requests_verification | #504、後続候補4 |
| SAFE/SUSPICIOUS/BLOCKを返せる | 満たす・Runtime | `action_safety.py:258` | action_safety | |
| high-risk時に追加verificationを要求できる | 満たす・Runtime | `pipeline.py:509-519`。実入力を止める。追加の検証を実行する部品はない | action_safety::live_pipeline_requires_verification_before_suspicious_input | |
| 判定根拠とactual outcomeを保存できる | 満たす・Mismatch | 判定と実行結果は`pipeline.py:675`まで保存。`record_safety_outcome`（`:869`）の呼び出しは`e2e_runner.py:199`だけ | action_safety::audit_log_keeps_evaluation_execution_and_actual_outcome | 後続候補5 |
| SafetyGuardとは別責務になっている | 満たす・Runtime | `action_safety.py`と`safety_guard.py` | action_safety::safe_live_pipeline_executes_and_can_attach_outcome | |

### #34 Outcome Detection

| 受入条件 | 判定・分類 | 根拠（実装と呼び出し元） | 試験 | 未達のリンク |
|---|---|---|---|---|
| Outcome DetectionとEvaluationが別責務である | 満たす・Runtime | `outcome_fusion.py:316`と`runtime_evaluation_adapter.py` | outcome_fusion::outcome_event_feeds_evaluation_primitives | |
| Before/Action/AfterからOutcomeEventを生成できる | 満たす・Runtime | `game_session.py:380`、`pipeline.py:841`→`engine.py:599`。実入力時だけ | execution_outcome_attribution（dry-runの否定例を含む） | |
| State差分と画面差分を別Evidenceで保持できる | 満たす・Runtime | `outcome_detectors.py:60`、`:137`。本番の解析は数値の状態を出さない | outcome_fusion::state_and_screen_evidence_remain_separate | #671、#644 |
| temporal noiseを抑制できる | 満たす・Core | `engine.py:599`は後続frameを渡さず、常に`unverified` | outcome_fusion::temporal_followups_suppress_transient_visual_noise（手で渡す） | #643 |
| 複数EvidenceをFusionできる | 満たす・Runtime | `outcome_fusion.py:316`以降 | outcome_fusion | |
| conflict/confidence/provenanceを記録できる | 満たす・Runtime | `engine.py:599`以降でtraceへ保存 | outcome_fusion::conflicting_terminal_evidence_is_preserved | |
| OutcomeEventを#8へ渡せる | 満たす・Runtime | `engine.py:159`の`last_execution_observation` | runtime_evaluation_adapter::actual_numeric_state_and_perceptual_cues_keep_missing_axes | |

終了表示の判定は部分一致です。`INCOMPLETE`と`CLEARANCE SALE`が`success`になります（P1）。`outcome.py:19-21`と`outcome_detectors.py:31`の両方です。#509が持ちます。

### #38 Self-Check

`SelfCheckMonitor`は本番で生成されません。7行すべてCoreで、接続は#496が持ちます。

| 受入条件 | 判定・分類 | 根拠（`self_check.py`） | 試験（self_check） |
|---|---|---|---|
| repeated action/state cycleを検出できる | 満たす・Core | `:141` | detects_repeated_action_state_cycle_without_game_specific_preset |
| no-progressを検出できる | 満たす・Core | `:193` | detects_consecutive_no_progress、does_not_classify_abstained_unchanged_outcomes_as_stagnation |
| expected/actual差を検出できる | 満たす・Core | `:230` | detects_terminal_expected_actual_mismatch_as_critical、does_not_treat_unknown_actual_outcome_as_a_mismatch |
| scene duration anomalyを検出できる | 満たす・Core | `:276` | detects_scene_duration_over_configured_generic_limit |
| severity/evidenceを返せる | 満たす・Core | `:351` | reports_outcome_mismatch_when_severity_escalates |
| unknown game fixtureで動く | 満たす・Core | `:27` | detects_repeated_action_state_cycle_without_game_specific_preset |
| unit testがある | 満たす・Core | 16件、終了コード0 | self_check |

### #39 Unknownness

`pipeline.py:700`に接続口があります。しかし`session_composition.py:827`は監視器も根拠の収集器も渡しません（P6）。6行すべてCoreで、接続は#497が持ちます。

| 受入条件 | 判定・分類 | 根拠（`unknownness.py`） | 試験（unknownness） |
|---|---|---|---|
| type/scope別Unknownを表現できる | 満たす・Core | `:30`、`:170` | represents_each_supported_cause_and_scope |
| 複数signalを融合できる | 満たす・Core | `:414` | fuses_signals_by_weight_and_evidence_confidence |
| instant/persistentを分離できる | 満たす・Core | `:367` | marks_unknown_instantly_and_latches_after_consecutive_observations |
| hysteresisがある | 満たす・Core | `:367` | latched_unknown_requires_consecutive_low_observations_to_clear |
| evidenceを保持する | 満たす・Core | `:170` | exposes_all_contributing_reasons_and_serializable_result |
| unit testがある | 満たす・Core | 19件と接続口の7件、終了コード0 | unknownness、unknownness_pipeline_wiring |

## 段階ごとの軽量Methodの登録と選択

| 段階 | 通常の起動で使うもの | 利用者や設定で選べるか |
|---|---|---|
| Frame前処理 | PythonかNative FAST_CV | 自動選択（`observation_service.py:447`） |
| OCR | Tesseract（任意の導入） | 選べない |
| UI検出 | 明るい領域の検出 | 選べない。`UiDetectionPipeline`は未接続 |
| 埋め込み | なし | 未接続 |
| 候補の統合 | `CandidateMerger` | 固定 |
| 評価 | 安全と反復の2評価器、6軸の投影 | 6軸の重みはコードからだけ |
| 判断 | Ollamaかローカル規則 | GUIで選べる。Provider名は固定（#498） |
| 安全 | `ActionSafetyEvaluator` | 固定 |
| Outcome | 4検出器。OllamaはLLMの補助 | Provider選択に従う |
| Self-Check、Unknownness | なし | 未接続 |

認識部品を登録する`JudgeRegistry`は`PerceptionStage`の中にあり、通常の起動では使いません。

## 操作できるか（playability）と性能

- 実ゲームを操作できるかは、未確認です。実画面と実入力を使っていません。
- `FrameAnalyzer.analyze`（Pythonの前処理、OCRなし、各1回）の時間は次のとおりです。他の処理も動く開発PCでの値で、参考値です。Nativeの時間は未測定です。

| 画面 | 小さい矩形1つ | 画面の4分の1が明るい |
|---|---|---|
| 320x180 | 0.10秒 | 0.70秒 |
| 1280x720 | 2.19秒 | 3.97秒 |

- Native選択の受入は#380がOpenです。
- ほかの段階（OCR、埋め込み、判断、Outcome）の性能は未測定です。

## OCRが失敗した場合

`image_to_data`が`OSError`を出す代役を`TesseractOcrRecognizer`へ渡すと、`FrameAnalyzer.analyze`は例外を送出しました。`observation_service.py:180`の`capture_observation`は捕捉しません。本体の実行ファイルがないと、画像の解析ごと失敗します。実物のTesseractでは未確認です。OCR Providerは失敗を分離するので、#492の接続時に確かめます。

## 後続候補

Open Issueを語句で検索し、同じ内容が見つからなかった不足です。起票の前に重複を確かめてください。

1. 画像由来の候補は確信度0で、必ず`low_confidence`になります。操作候補へ昇格する条件がありません。#711が近い範囲です。
2. 既定の評価器では、conflictが起きません。
3. 候補の認識元が、Decision Contextに残りません。#853と#555は近い範囲ですが、この点は本文の冒頭にありません。
4. `expected_effect_consistent`と`short_term_goal`が、本番で設定されません。
5. GUIの経路は、安全判定の監査へ実際のOutcomeを書きません。#502は別の相関の話です。

#505への参照は、この記録がmainに入った後の作業です。

## 再現

下を一時ファイルに保存し、`PYTHONPATH=src`で、一時ディレクトリを引数にして実行します。P1からP8は本文の番号です。

```python
"""#797: 監査で確かめた挙動を表示する。"""
import json, sys, tempfile
from pathlib import Path
from ai_game_player.action_safety import ActionSafetyEvaluator
from ai_game_player.application_workflow import ApplicationSettings, ApplicationWorkflowService, MemorySource
from ai_game_player.config import ConfigStore
from ai_game_player.decision_context import DecisionContextBuilder
from ai_game_player.evaluator import ActionEvaluator
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.outcome import OutcomeEvaluator
from ai_game_player.run_control import RunController
from ai_game_player.runtime.session_composition import RuntimeComposition
from ai_game_player.runtime_log import RuntimeLog
from ai_game_player.screen_capture import ScreenFrame

obs = lambda text: ScreenObservation("p", 320, 180, [text], {})
for text in ("INCOMPLETE", "CLEARANCE SALE"):
    print("P1", OutcomeEvaluator().assess(obs(text)).status)
for label in ("delete save", "セーブデータを削除", "購入を確定"):
    candidate = ActionCandidate("a", "click", label, 10, 10, 0.9)
    print("P2", label, ActionSafetyEvaluator().evaluate(obs(""), candidate).status.value)
pixels = bytearray(320 * 180 * 4)
for y in range(40, 70):
    pixels[(y * 320 + 40) * 4 : (y * 320 + 140) * 4] = b"\xff" * 400
screen = FrameAnalyzer().analyze(ScreenFrame(320, 180, bytes(pixels)), "p")
image = [ActionCandidate.from_dict(v) for v in screen.features["image_candidates"]]
print("P3", [c.confidence for c in image], ActionEvaluator().explain(screen, image))
pair = [ActionCandidate("ok", "click", "start", 10, 10, 0.9),
        ActionCandidate("ng", "click", "x", 10, 10, 0.9, dangerous=True)]
context = DecisionContextBuilder().build(
    obs(""), pair, pair[:1], recent_history=[{"action_id": "ok", "execution_status": "executed"}])
print("P4", [c.evaluator_conflict for c in context.candidates])
root = Path(tempfile.mkdtemp(dir=sys.argv[1]))
workflow = ApplicationWorkflowService(ConfigStore(root / "config.json"), RuntimeComposition(), MemorySource())
configured = [{"action_id": "ok", "kind": "click", "label": "start", "x": 10, "y": 10, "confidence": 0.9}]
print("P5", workflow.update_observation(screen, json.dumps(configured)).evaluation)
controller = RunController()
controller.start()
runtime = workflow.create_session_runtime(
    ApplicationSettings("ローカル規則", "", "", "", "", False, "mouse"),
    game_directory=root / "game", dry_run=True, window_handle=None, window_process_id=None,
    controller=controller, cursor_callback=lambda *_: None, runtime_log=RuntimeLog(root / "runtime.log"))
pipeline = runtime.pipeline
print("P6", pipeline.perception, pipeline.unknownness_monitor, pipeline.engine.contribution_adapter)
print("P7", runtime.run_and_execute(purpose="start"))
entry = pipeline.engine.trace.recent(1)[-1]
print("P8", "evaluation_projection" in entry["context"],
      "evaluation_projection" in pipeline.engine.last_decision_context.to_dict())
runtime.close()
```

確認した出力の要点は次のとおりです。

- P1: どちらも`success`。
- P2: `SUSPICIOUS`、`SAFE`、`SAFE`。
- P3: confidenceは`0.0`、理由は`low_confidence`。
- P4: すべて`False`。
- P6: すべて`None`。
- P8: traceは`True`、モデル向けは`False`。
