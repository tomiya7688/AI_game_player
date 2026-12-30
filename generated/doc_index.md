<!-- 自動生成: tools/generate_doc_index.py。手で編集しない。 -->
# 文書目次

文書を探す前にここを読みます。`doc/`配下の全文書と、主要なルート文書（README、AGENTS、AI_CONTEXT、key_info）の題名と先頭の1文を載せます。内容の正本は各文書です。

| 文書 | 題名 | 先頭の要約 | 親Issue | 確認日 |
|---|---|---|---|---|
| [`README.md`](../README.md) | AI Game Player | ゲーム画面を見て、次の操作を自分で選び、結果を確かめる実験用のゲームプレイヤーです。 | - | - |
| [`AGENTS.md`](../AGENTS.md) | AI Game Player: Agent Guide | Do not begin by reading the entire repository, every document, all Issues, generated diagrams, or r… | - | - |
| [`AI_CONTEXT.md`](../AI_CONTEXT.md) | AI Context | Codex / AI が最初に読む小さい索引。 | - | - |
| [`key_info.md`](../key_info.md) | AI Game Player 現在の機能 | 確認基準：2026-11-01、統合feature 77a8995e。 | - | - |
| [`doc/ActionSafetyEvaluator機能説明書.md`](../doc/ActionSafetyEvaluator機能説明書.md) | Action Safety Evaluator 機能説明書 | ActionSafetyEvaluator は、Decisionが選んだ ActionCandidate を実行前に独立評価し、その候補を実行候補として信用してよいかを SAFE / SUSPICI… | - | - |
| [`doc/Automation機能説明書.md`](../doc/Automation機能説明書.md) | Automation候補検出 | ConfiguredRegionDetector はゲーム固有の automation.json に定義された名前付き矩形を ActionCandidate へ変換する。 | - | - |
| [`doc/Challenger更新機能説明書.md`](../doc/Challenger更新機能説明書.md) | Challenger更新（Challenger Update Pipeline）機能説明書 | Issue 170（親 36）の今回のスライスを説明します。 | - | - |
| [`doc/DecisionContext機能説明書.md`](../doc/DecisionContext機能説明書.md) | Decision Context機能説明書 | Recognition / Evaluation / Decision を分離し、小型Decision LLMへraw認識結果ではなく、候補単位に整理した DecisionContext を渡します。 | - | - |
| [`doc/E2E受入試験手順.md`](../doc/E2E受入試験手順.md) | E2E受入試験手順 | Issue 30 の第一段階受入として、人間が候補JSONを編集せずに Screen - State - Decide - Act - Observe - Evaluate - next Decis… | - | - |
| [`doc/Experience Reader機能説明書.md`](../doc/Experience%20Reader機能説明書.md) | Experience Reader | ai_game_player.experience_reader.JsonlExperienceReader は、Canonical Episode を1行1件のJSON Lines形式で読み込みま… | - | - |
| [`doc/FailSafeRuntime説明書.md`](../doc/FailSafeRuntime説明書.md) | Fail-safe Runtime / OS Emergency Stop | Issue 40 のFail-safe Runtimeは、Actionの意味や通常の入力妥当性ではなく、上位AIや制御processそのものが壊れた場合にも入力権限を失効させるための実行基盤である。 | - | - |
| [`doc/NativeRuntime接続機能説明書.md`](../doc/NativeRuntime接続機能説明書.md) | Native Runtime Python接続 | ai_game_player.runtime.nativeはC ABI v1に対する薄いctypes接続層です。 | - | - |
| [`doc/OCR候補検出機能説明書.md`](../doc/OCR候補検出機能説明書.md) | OCR候補検出 | OcrTextCandidateDetector はOCRエンジンの出力（文字列と矩形）を、認識共通中間表現 DetectedElement へ変換する。 | - | - |
| [`doc/OutcomeDetectionFusion機能説明書.md`](../doc/OutcomeDetectionFusion機能説明書.md) | Outcome Detection / Fusion 機能説明書 | Issue 34 のOutcome Detectionは、Before Observation + Action + After Observation から「何が起きたか」を構造化する責務を持つ。 | - | - |
| [`doc/Pythonコードの整形.md`](../doc/Pythonコードの整形.md) | 変更したPythonファイルを整形する | この手順はPythonコードを変更する開発者向けです。 | - | - |
| [`doc/Python証明書信頼棚卸し.md`](../doc/Python証明書信頼棚卸し.md) | Python証明書信頼の棚卸し（Issue 513 / 親Issue 482） | この文書は、AI Game Playerの開発・CI・配布で使うPython環境が、実際にどのpip・certifi・uv・sigstoreと、どの証明書信頼源（CA bundleまたはOSの信頼ス… | - | - |
| [`doc/RecoveryController機能説明書.md`](../doc/RecoveryController機能説明書.md) | Recovery Controllerの機能説明書 | この説明書は、Issue 38のSelfCheckMonitorが返すSelfCheckEventを受けて、再観測・再判断・停止要求を有限回で段階的に進めるRecoveryController（Is… | - | - |
| [`doc/SafetyGuard説明書.md`](../doc/SafetyGuard説明書.md) | SafetyGuard / Emergency Stop 説明書 | Issue 33 の最終防衛線として、LLM・Recognition・Action Safety Evaluatorの判断に依存しない決定論的な入力Guardを提供する。 | - | - |
| [`doc/UI埋め込み機能説明書.md`](../doc/UI埋め込み機能説明書.md) | UI埋め込み機能 | ui_embedding.py はUI crop/regionを検索用特徴へ変換し、同一ゲーム再認識とゲーム横断prototype検索へ利用する基盤を提供する。 | - | - |
| [`doc/UI認識メモリ機能説明書.md`](../doc/UI認識メモリ機能説明書.md) | UI Detection / Recognition Memory | Issue 10 の初期実装は、未知ゲーム向けの汎用detectorと、プレイ済みゲーム向けの軽量Recognition Memoryを分離する。 | - | - |
| [`doc/UPDCommander導入方針.md`](../doc/UPDCommander導入方針.md) | UPD Commander 導入方針と品質Checker | upd-commander-base-design の UI / Process / Data、Commander / Messenger / Processing の責務分離を AI Game P… | - | - |
| [`doc/UnknownnessMonitor機能説明書.md`](../doc/UnknownnessMonitor機能説明書.md) | Unknownness Monitorの機能説明書 | この説明書は、画面認識・知識検索・候補評価などの検出器を追加する実装者が、検出器の不確かさをUnknownnessMonitorへ渡し、scope別の瞬間判定と持続判定を確認するための説明です。 | - | - |
| [`doc/Windows安全統合ゲート.md`](../doc/Windows安全統合ゲート.md) | Windows安全統合ゲート（Issue 94） | GitHub ActionsのWindows runnerで、Windows固有のCapture・Window targeting・Input・Safety・bundleの回帰を検出する検査の一覧で… | - | - |
| [`doc/Windows配布bundle説明書.md`](../doc/Windows配布bundle説明書.md) | Windows配布bundle説明書（Issue 149、515） | この文書は、tools/build_windows_bundle.ps1が作るWindows用配布物（以下、bundle）の配置と、bundleの起動・同梱CAを確かめる検査を説明します。 | - | - |
| [`doc/architecture/README.md`](../doc/architecture/README.md) | 動作と配置の見取り図：詳しく読む入口 | このフォルダーには、開発者向けの実装配置資料があります。 | - | - |
| [`doc/architecture/adaptive_compute_reliability.md`](../doc/architecture/adaptive_compute_reliability.md) | 手法の信頼性・コストを学び、追加計算を配分する（適応計算と信頼性） | 正本のIssueは次のとおりです。 | - | - |
| [`doc/architecture/artifact_store.md`](../doc/architecture/artifact_store.md) | Content-addressed Artifact Store | ArtifactStore defines the backend-neutral API; FileSystemArtifactStore is the local immutable imple… | - | - |
| [`doc/architecture/autonomous_player_goal_authority.md`](../doc/architecture/autonomous_player_goal_authority.md) | 自律Playerと権限分離：Goalは賢者ミスク本人が決める（845） | 過去の設計は「利用者がGUIで目標を与え、システムがそれを最優先で実行する」前提を含んでいました。 | - | - |
| [`doc/architecture/belief_snapshot.md`](../doc/architecture/belief_snapshot.md) | 型付き BeliefSnapshot と有界候補 Store | Issue 478 の子 563 が実装する Versioned Bounded BeliefSnapshot Contract + Candidate Dedup/Residual Mass の契… | - | - |
| [`doc/architecture/belief_update.md`](../doc/architecture/belief_update.md) | 状態仮説を予測し、実観測の尤度で更新する | この資料は汎用ゲームプレイヤーの認識・計画を接続する開発者向けです。 | - | - |
| [`doc/architecture/campaign_runner.md`](../doc/architecture/campaign_runner.md) | Campaign Runnerの実行契約 | 2048 campaignを調査する開発者は、report.jsonのfailure_detailに付くobservation_timingを確認してください。 | - | - |
| [`doc/architecture/canonical_experience_schema.md`](../doc/architecture/canonical_experience_schema.md) | Canonical Experience Schema | ExperienceEpisode, ExperienceStep, and ExperienceEvent in src/ai_game_player/experience.py define t… | - | - |
| [`doc/architecture/capability_manifest.md`](../doc/architecture/capability_manifest.md) | Optional Capability Manifest | Optional features declare their capability IDs, required and optional dependency IDs, lifecycle, co… | - | - |
| [`doc/architecture/execution_receipts.md`](../doc/architecture/execution_receipts.md) | 実行受領記録と操作後観測 | Issue 628は、保存した判断だけを直前の実操作として扱っていた帰属の誤りを修正する。 | - | - |
| [`doc/architecture/expectimax_planning.md`](../doc/architecture/expectimax_planning.md) | Belief-aware bounded Expectimax | Issue 565（親 480 / 478）は、typed immutable Beliefから複数worldとchanceを評価する汎用Coreと、停止可能な制限workerを提供します。 | - | - |
| [`doc/architecture/flow_for_readers.md`](../doc/architecture/flow_for_readers.md) | 一回の判断と実行は、何をどの順番で行う？ | 例えば、前回「開始」を押したという記録がある場合、次に取得した画面でメニューが消えたか、別画面へ進んだかなどを調べます。 | - | - |
| [`doc/architecture/gameplay_capability_benchmark.md`](../doc/architecture/gameplay_capability_benchmark.md) | 賢者ミスクの実力を測る（能力ベンチマークと最低実力Gate） | 本書では記述を次の3種類に分けます。 | - | - |
| [`doc/architecture/generic_evaluation_v2.md`](../doc/architecture/generic_evaluation_v2.md) | 編集でき、学習で育つ汎用Goal・評価関数（汎用評価v2） | 本書では記述を次の3種類に分けます。 | - | - |
| [`doc/architecture/hook_runtime.md`](../doc/architecture/hook_runtime.md) | Processing Hook Runtime：stage境界のread/modify/inject | Issue 151（親 58）で実装する、Pipelineのstage境界へStageEnvelope v1を渡してHookを実行する仕組みです。 | - | - |
| [`doc/architecture/inference_provider_api.md`](../doc/architecture/inference_provider_api.md) | Inference Provider API v1 | Kadoka Core must not depend directly on one model server or vendor API. | - | - |
| [`doc/architecture/knowledge_builder.md`](../doc/architecture/knowledge_builder.md) | Experienceから操作効果を数値Knowledgeへ増分集計する | この文書は、モデルの再学習を行わない環境でもプレイ経験を次の判断へ使うための 開発者向け説明です。 | - | - |
| [`doc/architecture/knowledge_feature_adapter.md`](../doc/architecture/knowledge_feature_adapter.md) | Knowledgeを一回の判断へ固定してsoft evidenceとして使う | この文書は、ゲーム経験から得たKnowledgeを判断へ接続する開発者向けです。 | - | - |
| [`doc/architecture/knowledge_promotion.md`](../doc/architecture/knowledge_promotion.md) | 知識の更新候補を評価し、本番版の参照先を切り替える | この文書はKnowledgeを学習・公開する処理を実装する開発者向けです。 | - | - |
| [`doc/architecture/knowledge_snapshot.md`](../doc/architecture/knowledge_snapshot.md) | version付きKnowledge Snapshotと安全な読取 | この文書はKnowledge Builder・Decision Adapter・Promotion Gateの実装者向けです。 | - | - |
| [`doc/architecture/learning_capability_contract.md`](../doc/architecture/learning_capability_contract.md) | Learning Capability Contract | LearningCapabilityManifest in src/ai_game_player/learning.py is the versioned declaration for a mod… | - | - |
| [`doc/architecture/light_adaptation.md`](../doc/architecture/light_adaptation.md) | Inference + Light Adaptation runner (422) | RuntimeComposition.create_session_runtime は実 DecisionPipeline に SessionLightAdaptation を接続する。 | - | - |
| [`doc/architecture/native_abi_v1.md`](../doc/architecture/native_abi_v1.md) | Native Runtime C ABI v1 | native/include/kadoka/runtime_api.h is the public, C-compatible boundary between the high-level app… | - | - |
| [`doc/architecture/native_runtime_boundary.md`](../doc/architecture/native_runtime_boundary.md) | Native Runtimeの配置宣言と境界コストを検査する | この文書は、AI Game PlayerのPythonとC++の責務を変更する開発者向けです。 | - | - |
| [`doc/architecture/native_security_profile.md`](../doc/architecture/native_security_profile.md) | Native C++ Security Profile（Issue 115 第1段） | この文書は、Native Runtime（native/）のC/C++ソースへ適用するSecurity検査の構成、判定基準、実行方法、未対応範囲を記録します。 | - | - |
| [`doc/architecture/outcome_interpretation.md`](../doc/architecture/outcome_interpretation.md) | 操作の結果を解釈し、次の判断と学習へ渡す（結果解釈） | 本書では記述を三つに分けます。 | - | - |
| [`doc/architecture/planner_runtime.md`](../doc/architecture/planner_runtime.md) | Planner → Decision と receding-horizon 実行 | Issue 567（親 480）。 | - | - |
| [`doc/architecture/planning_risk_information.md`](../doc/architecture/planning_risk_information.md) | 観測価値と下振れリスクを使うPlanning Policy | Issue 566は、探索が返す予測分布から、操作提案・追加観測・保留・追加判断要求を選ぶCoreです。 | - | - |
| [`doc/architecture/plugin_capability_manifest.md`](../doc/architecture/plugin_capability_manifest.md) | Plugin Capability Manifest v1：Plugin権限の宣言と判定 | Issue 152（親 58）で定義する、PluginがどのHook接続点で何をするかを宣言する版付き契約と、その宣言だけを根拠にHookを許可する判定です。 | - | - |
| [`doc/architecture/privacy_data_inventory.md`](../doc/architecture/privacy_data_inventory.md) | Privacy Data Inventory（data class・1.0既定policy） | Privacy条件が文章だけだと、Provider・Recorder・Learningで保存や送信の判断がずれます。 | - | - |
| [`doc/architecture/qt_rust_migration.md`](../doc/architecture/qt_rust_migration.md) | Qtの画面とRustの常駐Coreへ移る設計 | Issue 661 の決定により、恒久GUIは Qt 6 Widgetsを使うC++のネイティブ画面、常駐する実行・状態・操作許可の中心は Rust Core とします。 | - | - |
| [`doc/architecture/reference_2048_recognition.md`](../doc/architecture/reference_2048_recognition.md) | 固定版2048の発光・得点認識回帰（Issue 659） | この修正は任意の参照2048 Adapterの画像認識に限定する。 | - | - |
| [`doc/architecture/reference_browser_post_failure_diagnostics.md`](../doc/architecture/reference_browser_post_failure_diagnostics.md) | 参照ブラウザーの失敗後だけに行う描画診断（明示検証のみ） | Windows の initial observation が全空盤面のまま期限切れになる場合、 画素だけでは未実行の初期 RAF、DOM 構築、CSS 表示、GDI の合成面取得を 分離できない。 | - | - |
| [`doc/architecture/reference_http_accept_queue.md`](../doc/architecture/reference_http_accept_queue.md) | 参照ゲームの私有HTTPサーバーと起動時burst | LoopbackStaticServer は所有する固定版2048だけを、episodeごとの 127.0.0.1 / ephemeral portから配信する。 | - | - |
| [`doc/architecture/repository_state.md`](../doc/architecture/repository_state.md) | Repository Map: Pythonソース構造の機械可読インデックス | この文書は、Codex支援ツールの利用者と実装者に向けて、Pythonソースの宣言構造を検索する generated/repo_map.json の生成方法と収録範囲を説明します。 | - | - |
| [`doc/architecture/resource_stability_gate.md`](../doc/architecture/resource_stability_gate.md) | Long-session Resource Stability Gate | 最終確認日: 2026-11-07 / 状態: 実装済み（今回のスライス） / 関連: 設計書 787・Runtime Resource Lifecycle (786)・Issue 250（実機30… | - | - |
| [`doc/architecture/retention_core.md`](../doc/architecture/retention_core.md) | Retention Core（budget / Protected / TTL / exact dedup） | Experienceの重いpayload（frame・video segment・model output等）はContent-addressed Artifact StoreへSHA-256参照で… | - | - |
| [`doc/architecture/runtime_evaluation.md`](../doc/architecture/runtime_evaluation.md) | Runtime Evaluation (491 / 元8) | 既存 PrimitiveEvaluator の6軸を、既定の実Session / GamePlayerEngine / Decision Context / Traceへ接続する。 | - | - |
| [`doc/architecture/runtime_layers.md`](../doc/architecture/runtime_layers.md) | Runtime Architecture | Kadoka is intentionally modular internally while remaining minimal for ordinary users. | - | - |
| [`doc/architecture/runtime_map_for_readers.md`](../doc/architecture/runtime_map_for_readers.md) | どの部品がどこで動く？ | これは役割をまとめた図で、すべての関数呼出しを一対一に描くものではありません。 | - | - |
| [`doc/architecture/runtime_modes.md`](../doc/architecture/runtime_modes.md) | Runtime Mode / Phase 契約 | Issue 420 の基盤である 421 の実装契約です。 | - | - |
| [`doc/architecture/runtime_resource_lifecycle.md`](../doc/architecture/runtime_resource_lifecycle.md) | Runtime Resource Lifecycle（Session Resource Registry / Cleanup Coordinator） | Session内で確保・借用される資源（共有Frame、GPU cache、capture session等）の所有者と解放経路を1か所に集め、release・task終了・世代切替・Stop・er… | - | - |
| [`doc/architecture/self_evolving_reasoner.md`](../doc/architecture/self_evolving_reasoner.md) | 賢者ミスク自身が評価関数・計算・探索器を作り育てる（自己進化Reasoner） | 本書は記述を三つに分けます。 | - | - |
| [`doc/architecture/self_improvement_loop.md`](../doc/architecture/self_improvement_loop.md) | 賢者ミスクが自分で賢くなる仕組み（自己成長ループの全体設計） | この文書は三つを区別して書きます。 | - | - |
| [`doc/architecture/session_event_journal.md`](../doc/architecture/session_event_journal.md) | Session Event Journal | EventEnvelope in src/ai_game_player/event_journal.py is the versioned session-event contract. | - | - |
| [`doc/architecture/stage_envelope.md`](../doc/architecture/stage_envelope.md) | StageEnvelope v1：stage間の中間データ契約 | Issue 150（親 58）で定義する、Pipeline各stageの境界で中間データを外部拡張（Hook・Provider・Replay）へ渡すための版付き契約です。 | - | - |
| [`doc/architecture/startup_failure_evidence.md`](../doc/architecture/startup_failure_evidence.md) | 2048起動失敗の診断保存 | Issue 637は、自然なbrowser起動失敗の原因を調べるための証拠保存を追加する。 | - | - |
| [`doc/architecture/transition_simulation.md`](../doc/architecture/transition_simulation.md) | 仮想操作と確率遷移を実入力から分離する | この文書は汎用ゲームプレイヤーの探索機能を実装する開発者向けです。 | - | - |
| [`doc/architecture/windows_long_comparison.md`](../doc/architecture/windows_long_comparison.md) | Windows長枠3 Provider比較(Issue 795) | リポジトリ直下から実行し、先に PYTHONPATH=src;.(PowerShellでは $env:PYTHONPATH = "src;.")を設定します。 | - | - |
| [`doc/contributor/documentation_update_guide.md`](../doc/contributor/documentation_update_guide.md) | 日本語の設計図と説明書を更新するとき | この手順は、ゲームの実装が変わったときに「分かりやすい図は古い実装を説明している」という問題を防ぐためのものです。 | - | - |
| [`doc/contributor/implementation_readiness.md`](../doc/contributor/implementation_readiness.md) | 実装準備（Implementation Packet）の記入と移行 | DESIGN_NEEDED のIssueは実装キューに入れません（自動除外は 143 と 576）。 | - | - |
| [`doc/contributor/subsystem_ownership_map.md`](../doc/contributor/subsystem_ownership_map.md) | Contributor向けサブシステム責務とレビュー先 | このページは、Kadoka AI Game Playerへコード・テスト・文書を提供するContributor（貢献者）が、変更する場所、守る境界、相談するレビュー先を選ぶための地図です。 | - | - |
| [`doc/design/ci-preflight-ready-deadline.md`](../doc/design/ci-preflight-ready-deadline.md) | 比較の描画準備は、起動scriptの配信まで確かめる | job logとartifact windows-planning-comparison-481で確認しました。 | - | - |
| [`doc/design/finish-task-shell.md`](../doc/design/finish-task-shell.md) | Unix向け完了チェック | 開発者がLinuxでも一連の完了チェックを実行でき、ミスク本体の変更を品質検査した上で共有しやすくする。 | - | - |
| [`doc/design/fix-safety-test-isolation.md`](../doc/design/fix-safety-test-isolation.md) | 安全系試験の順序依存（emergency stop monitor failed）の修正 | PR 1205 の本文にある次のコマンドを、リポジトリ直下で PYTHONPATH=src;.;tests、PYTHONUTF8=1 を付けて実行すると、test_safety_vocabulary… | - | - |
| [`doc/design/issue-1005-claude-cli-registration.md`](../doc/design/issue-1005-claude-cli-registration.md) | Issue 1005 Claude CLI の登録値とログイン事前確認 | 固定引数（argv_template）は、次の順です。 | - | - |
| [`doc/design/issue-1006-external-agent-transports.md`](../doc/design/issue-1006-external-agent-transports.md) | Issue 1006: External Agentのtransport実行（local_http ほか） | 外部エージェントの実行経路を、現在の cli_exec 以外へ広げる。 | #443。 | - |
| [`doc/design/issue-1012-feasibility-layer.md`](../doc/design/issue-1012-feasibility-layer.md) | Issue 1012 段階3 判断可能性（feasibility）の部品 | 観測された状況（画面に見えている要素と、その状態）から、「今何ができるか」を決定的に導く部品を作ります。 | - | - |
| [`doc/design/issue-1013-perception-wiring.md`](../doc/design/issue-1013-perception-wiring.md) | Issue 1013: 高度な認識（ui_recognition / ui_embedding / ocr_provider）の主経路への接続 | 次の3部品を、主経路（DecisionPipeline）から呼べるようにします。 | #864 | - |
| [`doc/design/issue-1014-unknownness-recovery-wiring.md`](../doc/design/issue-1014-unknownness-recovery-wiring.md) | Issue 1014: 未知の検出（unknownness）と回復（recovery_session_adapter）の主経路への接続 | 対象の部品は次の2つです。 | #864、#866 | - |
| [`doc/design/issue-1015-improvement-path.md`](../doc/design/issue-1015-improvement-path.md) | Issue 1015 改善の主経路への接続（起動口） | 改善の部品（training_diagnosis、challenger_update、173 評価、171 Gate）を、本番 Session の Mode 制御から起動できるようにします。 | - | - |
| [`doc/design/issue-1017-bazaarlink-openai-compatible-fallback.md`](../doc/design/issue-1017-bazaarlink-openai-compatible-fallback.md) | Issue 1017 BazaarLink（OpenAI互換）フォールバック接続口を、既定無効・無料枠のみで用意する | Claude CLI（haiku, low）が判断機の第一候補です。 | - | - |
| [`doc/design/issue-1019-first-observation-readiness.md`](../doc/design/issue-1019-first-observation-readiness.md) | Issue 1019 Windows 計画比較の先頭 episode で、描画準備を初回観測の期限の外に出す | CI の Windows 計画比較（seed 479, --max-steps 12）は、cycling・baseline・planner の順に 3 episode を走らせる。 | - | - |
| [`doc/design/issue-1023-browser-startup-logs.md`](../doc/design/issue-1023-browser-startup-logs.md) | Issue 1023 2048 起動失敗時にブラウザの stderr と NetLog を保存する | 賢者ミスクの本体（判断・操作）は変えません。 | - | - |
| [`doc/design/issue-1027-bazaarlink-judge-integration.md`](../doc/design/issue-1027-bazaarlink-judge-integration.md) | Issue 1027 BazaarLink 接続口を判断機（443）のフォールバックへ組み込む | config/bazaarlink.json（利用者のローカル設定。 | - | - |
| [`doc/design/issue-1042-orphan-cursor.md`](../doc/design/issue-1042-orphan-cursor.md) | Issue 1042 孤立回収のcursorが、削除されず残った候補を飛び越えないようにする | _scan は cursor の後ろから keys（ソート済みの shard/名前）を走査し、最後に見たkeyが scan_next です。 | - | - |
| [`doc/design/issue-1045-release-ledger-guard.md`](../doc/design/issue-1045-release-ledger-guard.md) | Issue 1045 _release_ledger の台帳値の不正で例外を外へ出さない | 採用案は、既存の _note_suppressed(site, error) を使い、次の site 名で診断を残す方法である。 | - | - |
| [`doc/design/issue-1078-profile-cleanup.md`](../doc/design/issue-1078-profile-cleanup.md) | 2048の一時プロファイル削除の安定化（Issue 1078） | 後片付けの失敗でcampaignが止まると、試行の記録が欠けます。 | - | - |
| [`doc/design/issue-1080-admission-concurrency-test.md`](../doc/design/issue-1080-admission-concurrency-test.md) | Issue 1080 並行試験 test_admit_waits_for_a_collect_in_progress を安定させる | 案Bを採用する。 | - | - |
| [`doc/design/issue-1092-ledger-release.md`](../doc/design/issue-1092-ledger-release.md) | Issue 1092 解放の失敗と競合で押下が台帳から消えないようにする | 試験は tests/test_fail_safe_ledger_release.py です。 | - | - |
| [`doc/design/issue-1096-ci-queue.md`](../doc/design/issue-1096-ci-queue.md) | Issue 1096 CI の停止と順番待ちを防ぐ | CI が止まると、人間に近い判断を作る変更の検証が進みません。 | - | - |
| [`doc/design/issue-1111-page-readiness.md`](../doc/design/issue-1111-page-readiness.md) | Issue 1111 描画準備の期限切れを、次の失敗で原因が分かる形にする | 対象は run 51483885276 の attempt 1（planner、seed 479）。 | - | - |
| [`doc/design/issue-1119-preflight-deadline.md`](../doc/design/issue-1119-preflight-deadline.md) | Issue 1119 比較の事前確認の期限を実時間から切り離す | - | - | - |
| [`doc/design/issue-1123-wgc-capture-flaky.md`](../doc/design/issue-1123-wgc-capture-flaky.md) | WGC契約試験の間欠失敗への対処（Issue 1123） | 署名はTomiyaです。 | - | - |
| [`doc/design/issue-1159-lease-monotonic.md`](../doc/design/issue-1159-lease-monotonic.md) | Issue 1159: lease期限を壁時計の変更に左右されない時計で判定する | 本体と外部watchdogは、time.time() で作った期限を time.time() と比べていました。 | - | - |
| [`doc/design/issue-1164-admission-lock-test.md`](../doc/design/issue-1164-admission-lock-test.md) | Issue 1164 Artifact Admission の並行試験が全試験で時間切れになる | 原因は試験の実行環境です。 | - | - |
| [`doc/design/issue-1166-tesseract-data.md`](../doc/design/issue-1166-tesseract-data.md) | Issue 1166 Tesseract の eng 言語データの確認 | - | - | - |
| [`doc/design/issue-1169-ci-ocr-install-hang.md`](../doc/design/issue-1169-ci-ocr-install-hang.md) | Issue 1169: Windows比較jobのOCRインストール停止を防ぐ | 最初の現象は check-run 160765658944（seed 479）です。 | - | - |
| [`doc/design/issue-1192-manual-mouse-e2e.md`](../doc/design/issue-1192-manual-mouse-e2e.md) | Issue 1192 手動マウス操作の検出の診断 | job「Windows sample loop and 2048 campaign E2E」が、step 22で停止しました。 | - | - |
| [`doc/design/issue-1209-monitor-restart.md`](../doc/design/issue-1209-monitor-restart.md) | Issue 1209 既定の緊急停止監視の再起動（fail-closed） | - | - | - |
| [`doc/design/issue-152-capability-manifest.md`](../doc/design/issue-152-capability-manifest.md) | Issue 152 設計：Plugin Capability Manifest / Enforcement Contract | 今回のスライスは「宣言の契約（schema・参照validator・適合ケース）」と「in-process Hook runtimeでのdeny-by-default判定」まで。 | #58（関連: #42 Optional Parent、#235 Isolation、#224 Data Inventory） | - |
| [`doc/design/issue-170-challenger-update.md`](../doc/design/issue-170-challenger-update.md) | Issue 170 設計：Challenger Update Pipeline（今回のスライス） | 今回のスライス: proposal schema、strategy選択（calibration / threshold / prototype の3 baseline）、Champion/Chall… | #36（兄弟: #171 Promotion / Rollback Gate、#173 Candidate Evaluation Runner。関連: #647、#712、#426、#427） | - |
| [`doc/design/issue-171-promotion-gate.md`](../doc/design/issue-171-promotion-gate.md) | Issue 171 Promotion / Rollback Gate 設計と検証 | 対象外: 比較評価そのものの実行（173）、実runtimeからのpointer読取り・自動学習配線（422等）、test synthesis、無制御なオンライン自己更新。 | #36（兄弟: #170 Challenger Update、#173 Candidate Evaluation Runner）。最終確認日: 2026-11-07。 | - |
| [`doc/design/issue-173-evaluation-runner.md`](../doc/design/issue-173-evaluation-runner.md) | Issue 173 Candidate Evaluation Runner 設計と検証 | Issue 170のChallengerArtifact（Champion=parentとChallenger）を同じ症例で採点し、対象の改善・回帰・latency/資源を分けて測る。 | #37（兄弟: #170 Challenger Update、#171 Promotion Gate）。最終確認日: 2026-12-22。prototypeを採点する専用Evaluatorは#900（[設計](issue-900-prototype-evaluator.md)）。 | - |
| [`doc/design/issue-206-unknown-action-policy.md`](../doc/design/issue-206-unknown-action-policy.md) | Issue 206 Unknown Action Policy（未知の場面での行動方針） | unknownnessは理由コードに含めるだけで、STOPや候補拒否の条件にしない。 | - | - |
| [`doc/design/issue-224-data-inventory.md`](../doc/design/issue-224-data-inventory.md) | Issue 224 設計: Privacy Data Inventory / Defaults | - | - | - |
| [`doc/design/issue-226-remote-consent.md`](../doc/design/issue-226-remote-consent.md) | Issue 226 外部送信の同意をruntimeで強制する | OllamaProvider は、endpointを端末外へ変えると、同意の確認なしに画面の文字列・候補・履歴・知識の抜粋を送っていました。 | - | - |
| [`doc/design/issue-238-transport-security.md`](../doc/design/issue-238-transport-security.md) | Issue 238 Provider APIのtransport security（session認証・redaction・HTTPS検査） | localhostのHTTPだけでは、同じPCの別processが推論サービスを呼べます。 | #174。関連: #123、#175、#806。 | 2026-12-28 |
| [`doc/design/issue-239-provider-client.md`](../doc/design/issue-239-provider-client.md) | Issue 239 Provider v1のHTTP Clientと参照Server（最小実装） | python -m unittest tests.test_provider_v1_httpで実行します。 | #174。 | 2026-12-28 |
| [`doc/design/issue-266-runtime-invariant.md`](../doc/design/issue-266-runtime-invariant.md) | 設計: Runtime不変条件のProperty-based試験（Issue 266） | 順序依存の不具合は単一fixtureでは見つけにくい。 | - | - |
| [`doc/design/issue-267-dependency-audit.md`](../doc/design/issue-267-dependency-audit.md) | Issue 267 設計: Dependency Audit / SBOM（最初のスライス: 依存インベントリ） | 多言語・runtime・model の依存が増えると手作業の追跡では漏れが出る。 | - | - |
| [`doc/design/issue-271-intake-manifest.md`](../doc/design/issue-271-intake-manifest.md) | Issue 271 設計：External Artifact Intake Manifest / Quarantine（最初の縦切り） | 外部から来たModel・MOD・Plugin・Replayを、検査前に通常の保存先から参照されない隔離領域へ受け入れます。 | #119 | - |
| [`doc/design/issue-272-artifact-scanner.md`](../doc/design/issue-272-artifact-scanner.md) | Issue 272 設計：External Artifact Scanner（最初の縦切り） | 外部から来たModel・MOD・Plugin・Replayを静的に検査し、版つきのscan reportを返します。 | #119 | - |
| [`doc/design/issue-380-native-preprocess.md`](../doc/design/issue-380-native-preprocess.md) | Issue 380 Native Frame Preprocess Runtime Selection（通常Sessionでのbackend選択とfallback） | 通常のObservation生成経路（LiveObservationService）が、FAST_CVのNative前処理を選べるようにします。 | #380 | 2026-12-25 |
| [`doc/design/issue-381-legacy-loop.md`](../doc/design/issue-381-legacy-loop.md) | Issue 381 旧Tk loop互換経路の削除と実行状態機械の一本化 | Issueが挙げた旧loopの3メソッドは、32（コミット6b3d4d7）で削除済みでした。 | #381 | 2026-12-25 |
| [`doc/design/issue-384-condition-list.md`](../doc/design/issue-384-condition-list.md) | Issue 384 Condition List Core: 終了・再起動ルールを versioned list として評価する | 範囲外: 曖昧画面の認識本体（385）、プロセス起動・再起動本体（386）、GUI エディタ（387）、SafetyGuard、ファイルの読み書き、ネットワーク送信。 | - | - |
| [`doc/design/issue-385-fuzzy-condition.md`](../doc/design/issue-385-fuzzy-condition.md) | Issue 385 Fuzzy Screen Condition Matcher: 曖昧な画面条件を3値で判定する | 入力はScreenConditionとScreenObservation、任意のSceneCandidateです。 | - | - |
| [`doc/design/issue-386-transition-actions.md`](../doc/design/issue-386-transition-actions.md) | Issue 386 Transition Actions: 条件成立時の完了・停止・再起動を安全に実行する | 入力はexecute(action, rule_id)だけです。 | - | - |
| [`doc/design/issue-389-motion-profile.md`](../doc/design/issue-389-motion-profile.md) | Issue 389 Player Input Motion Profile（共通契約と時間列への展開） | マウスとキーボードの操作感（速さ、加減速、押下時間、連打の間隔）を、1つの版付きの設定にまとめる契約を作ります。 | #388 | 2026-12-25 |
| [`doc/design/issue-390-cursor-trajectory.md`](../doc/design/issue-390-cursor-trajectory.md) | Issue 390 連続カーソル移動と安全なクリック | mouse方式のクリックを、1回のSetCursorPosの瞬間移動から、距離に応じた連続移動へ置き換えます。 | - | - |
| [`doc/design/issue-391-timed-keys.md`](../doc/design/issue-391-timed-keys.md) | Issue 391 キー入力を時間構造つきで実行する | これまでのWindowsInputExecutorは、hold_secondsが無いとキーを押した直後に離していました。 | #388 | 2026-12-24 |
| [`doc/design/issue-392-click-target.md`](../doc/design/issue-392-click-target.md) | Issue 392 クリック候補を操作可能領域として扱う Click Target Resolver（最初のスライス） | ボタンを認識した後に、機械的に矩形中央を押すのではなく、領域の内側の安全な位置を一点選ぶ土台を作る。 | - | - |
| [`doc/design/issue-401-fitts-timing.md`](../doc/design/issue-401-fitts-timing.md) | Issue 401 Fitts-law Movement Timing（距離と対象の有効幅から移動時間を決める） | マウス移動の時間を、距離 D と移動方向に沿った対象の有効幅 W から Fitts の式 MT = a + b log2(1 + D / W) で決められるようにします。 | #388 | 2026-12-25 |
| [`doc/design/issue-402-target-stabilizer.md`](../doc/design/issue-402-target-stabilizer.md) | Issue 402 Temporal Target Stabilizer（追跡器の最初のスライス） | 対応付け（update）: | - | - |
| [`doc/design/issue-403-similarity.md`](../doc/design/issue-403-similarity.md) | Issue 403 Known UI Similarity Cascade（最初のスライス） | テストは tests/test_known_ui_cascade.py（決定的・合成画面）。 | - | - |
| [`doc/design/issue-426-aggressiveness.md`](../doc/design/issue-426-aggressiveness.md) | Issue 426 Adaptation Aggressiveness（適応の積極度） | aは0..1の正規化値とする。 | - | - |
| [`doc/design/issue-427-challenger-search.md`](../doc/design/issue-427-challenger-search.md) | Issue 427 Bounded Challenger Search（有界なChallenger探索） | 探索順序を決める仕組みは無かったため、この部分だけを追加しました。 | - | - |
| [`doc/design/issue-428-exploration.md`](../doc/design/issue-428-exploration.md) | Issue 428 Exploration Randomizer（候補集合の中の有界な探索） | 直接の寄与は中立寄りである。 | - | - |
| [`doc/design/issue-438-deferred-stop.md`](../doc/design/issue-438-deferred-stop.md) | Issue 438 Deferred Stop Policy（区切り・条件つき停止の判定） | StopIntentの生成時に、型・非負の整数・空でないID・modeごとの必須ID（AFTER_CURRENT_ACTIONはaction_id、AT_SAFE_BOUNDARYはboundary… | - | - |
| [`doc/design/issue-443-claude-cli-judge.md`](../doc/design/issue-443-claude-cli-judge.md) | Issue 443 判断機をOllamaからClaude haiku（low）へ切り替える設計 | Claude CLIが使えない時（未ログイン、利用枠の上限）の代替として、BazaarLinkを候補に加えます。 | - | - |
| [`doc/design/issue-447-inference-task-v2.md`](../doc/design/issue-447-inference-task-v2.md) | Issue 447 標準Multimodal Task v2の全体像とv1互換の変換 | 利用者の操作はありません。 | #447。子: #522、#523、#524（本書の変換と偽Providerの契約試験）。 | 2026-12-28 |
| [`doc/design/issue-448-resource-ref.md`](../doc/design/issue-448-resource-ref.md) | Issue 448 ResourceRefのschemaとLocal Handle（最初のスライス） | 利用者の操作はありません。 | #448。関連: #570（[版つき封筒と寿命](issue-570-resource-ref.md)）、#571（Frame・共有buffer）、#572（Remote upload）。 | 2026-12-28 |
| [`doc/design/issue-492-live-ocr-fusion.md`](../doc/design/issue-492-live-ocr-fusion.md) | Issue 492 LiveObservationServiceの同一Sessionで既存OcrFusionPipelineを使うLiveOcrFusionAdapter | 通常のLiveObservationService.capture_observation()は、Frameごとにocr_factory()とanalyzer_factory()を呼び、OCRとAn… | #9（Closed残件）、#70 | 2026-12-25 |
| [`doc/design/issue-494-embedding-capability.md`](../doc/design/issue-494-embedding-capability.md) | Issue 494: 埋め込みの能力の正しい宣言と、任意の検索Adapter | 人間に近さの判定基準のうち「結果から学ぶ」の前提になります。 | - | - |
| [`doc/design/issue-495-candidate-identity.md`](../doc/design/issue-495-candidate-identity.md) | 候補の同一性ガード（CandidateIdentityGuard）仕様（495） | 統合で外した候補が、後の処理で戻らないようにします（967）。 | - | - |
| [`doc/design/issue-496-self-check-wiring.md`](../doc/design/issue-496-self-check-wiring.md) | Self-CheckをLiveの実行結果へ接続する（Issue 496） | SelfCheckMonitorは単体試験だけで使われ、通常のSessionからは呼ばれていませんでした。 | - | - |
| [`doc/design/issue-497-unknownness-wiring.md`](../doc/design/issue-497-unknownness-wiring.md) | 実観測と判断結果を未知判定（Unknownness）へLiveで接続する（Issue 497） | UnknownnessMonitorは単体試験だけで使われ、通常のLive Sessionからは評価されていませんでした。 | - | - |
| [`doc/design/issue-498-composition-resolver.md`](../doc/design/issue-498-composition-resolver.md) | Issue 498: CompositionResolverを実Session生成へ接続する | 実Sessionの判断Providerを、固定の名前辞書ではなく、登録したCapability ManifestとCompositionResolverから選びます。 | #220 | 2026-12-26 |
| [`doc/design/issue-499-coverage-cascade.md`](../doc/design/issue-499-coverage-cascade.md) | Issue 499 カバレッジ対応のUIカスケード（汎用検出の呼出し判定） | detect_batch() の旧判定は次の1行だった。 | - | - |
| [`doc/design/issue-500-roi-ocr-fallback.md`](../doc/design/issue-500-roi-ocr-fallback.md) | Issue 500 OCR fallbackを重要ROIごとの不足で判断する | OcrFusionPipeline._needs_fallback() は、全要素の max(confidence) が fallback_threshold（既定0.55）以上なら fallbac… | - | - |
| [`doc/design/issue-501-ui-memory-safety.md`](../doc/design/issue-501-ui-memory-safety.md) | Issue 501: UiRecognitionMemory の位置依存の再照合と、輝度ハッシュだけでのゲーム横断昇格の防止 | グループ (visual_id, element_type) ごとに、以下をすべて満たす時だけprototypeを作る。 | - | - |
| [`doc/design/issue-502-safety-journal.md`](../doc/design/issue-502-safety-journal.md) | Issue 502 SafetyGuard の拒否ログを Session Journal と相関付ける | Executor直前の SafetyGuard の判定（allow / block / emergency）を、Session Event Journal へ同じ Session ID と相関IDで… | - | - |
| [`doc/design/issue-504-risk-evidence.md`](../doc/design/issue-504-risk-evidence.md) | 多言語・構造化リスクEvidence（Issue 504） | judge_layer.GameProfile、LaunchProfile、EvaluationProfile、ConfigStore には許可語彙の設定がありません。 | - | - |
| [`doc/design/issue-506-action-cadence.md`](../doc/design/issue-506-action-cadence.md) | Issue 506: GUI操作ループの固定1000msをCadence Policyへ置き換える | 連続実行（GUI の「連続実行」ボタン）の操作間隔は app.py の LOOP_STEP_DELAY_MS = 1000 で全ゲーム共通に固定されている。 | #19 / #161 / #409 / #411 / #425 / #44（関連） | - |
| [`doc/design/issue-509-terminal-text.md`](../doc/design/issue-509-terminal-text.md) | Issue 509 TerminalText の部分一致による誤判定の防止 | - | - | - |
| [`doc/design/issue-518-safety-tier.md`](../doc/design/issue-518-safety-tier.md) | Issue 518: 安全機能のLOCKED/GUARDED/OPTIONAL分類とPolicy契約 | 今ある安全機能を3階層へ明示的に分類し、版つきの契約にします。 | #434 | 2026-12-28 |
| [`doc/design/issue-520-guarded-override.md`](../doc/design/issue-520-guarded-override.md) | Issue 520: Expert用GUARDED Policy Overrideの期限・Scope・確認履歴 | - | - | - |
| [`doc/design/issue-522-inference-task-v2.md`](../doc/design/issue-522-inference-task-v2.md) | Issue 522 InferenceTask v2のRequestと型付きResultの版付きschema | 利用者の操作はありません。 | #447。関連: #525（判断契約）、Capability Discovery（親#447の範囲。#219は完了済みのCapability Manifestの仕組みで、v2の宣言は未実装）、#448（ResourceRef）。 | 2026-12-27 |
| [`doc/design/issue-523-capability-discovery.md`](../doc/design/issue-523-capability-discovery.md) | Issue 523 InferenceTask v2のCapability DiscoveryとTask/Result Boundary Validator | 利用者の操作はありません。 | #447。関連: #522（要求と結果の型）、#525（判断契約）、#219（完了済みの学習Manifest。別概念）、#220（完了済みのResolver。別概念）、#226（Remote Consent・OPEN）、#448（ResourceRef本体・OPEN）、#161（Router・OPEN）。 | 2026-12-27 |
| [`doc/design/issue-525-decision-provider-contract.md`](../doc/design/issue-525-decision-provider-contract.md) | Issue 525 非LLMを含む型付きcandidate Decision Providerの契約と境界検証 | 利用者の操作はありません。 | #417。関連: #447、#522、#866（D7 Provider APIへの載せ方）、#161（Router。未実装）、#162（Background。未実装）。 | 2026-12-25 |
| [`doc/design/issue-526-provider-wiring.md`](../doc/design/issue-526-provider-wiring.md) | Issue 526 Fake Decision Model AdapterのGamePlayerEngine・Verifierへの実配線 | Adapterは既存のchoose_contextの形を持ちます。 | #417。関連: #525（契約）、#447・#522（Inference API v2。未実装）。さらに、#441（Provider Registry。未実装）、#161（Realtime Router。未実装）、#162（Background経路。未実装）。 | 2026-12-26 |
| [`doc/design/issue-536-friend-message.md`](../doc/design/issue-536-friend-message.md) | Issue 536 友達の発言・Player提案・ホスト制御の版付き型とTTL契約 | 友達が隣から「止まって」と言っても、賢者ミスク本人が遊びを止めるかどうかを決めます。 | - | - |
| [`doc/design/issue-539-cost-stats.md`](../doc/design/issue-539-cost-stats.md) | Issue 539 Method/Scene/Hardware別のLatency・Queue・Resource Cost統計 | 手法（認識・評価・判断の手法）ごとの実行コストを、区分（cold/warm、提供元・版、問題種別、場面、ハードウェア）別に保持します。 | #409 | 2026-12-28 |
| [`doc/design/issue-540-method-quality.md`](../doc/design/issue-540-method-quality.md) | Issue 540 Outcome由来の手法品質と校正不確実性の増分推定 | 手法（認識・評価・判断の手法）の「判断の質」を、実行中に得られる証拠から増分に推定します。 | #409 | 2026-12-25 |
| [`doc/design/issue-544-resource-budget.md`](../doc/design/issue-544-resource-budget.md) | Issue 544 版付きResourceBudgetとPreset契約 | 目的は、後続の425（Mode admission・設定UI）が使う型と判定関数を先に固定することです。 | #425 | 2026-12-25 |
| [`doc/design/issue-545-pressure-classifier.md`](../doc/design/issue-545-pressure-classifier.md) | Issue 545 LIGHT・MODERATE・HEAVY・BLOCKEDの負荷分類とHysteresis | 判定結果は admission（ADMIT・DEFER・REJECT）に変換します。 | #425 | 2026-12-27 |
| [`doc/design/issue-548-frame-window.md`](../doc/design/issue-548-frame-window.md) | Issue 548 共有captureから新しい有界のFrameWindowを作る | src/ai_game_player/frame_window.pyのFrameWindowCollectorが、呼び出し元の持つsubscriptionから届き済みのFrameを読みます。 | - | - |
| [`doc/design/issue-549-frame-window-consumer.md`](../doc/design/issue-549-frame-window-consumer.md) | Issue 549 複数認識EvidenceのElement対応付けと頑健な統合 | 同じ画面を複数Frameで見て、1枚だけの誤検出、一時的な重なり、文字の欠落を減らします。 | #405 | 2026-12-27 |
| [`doc/design/issue-551-evidence-plan.md`](../doc/design/issue-551-evidence-plan.md) | Issue 551 EvidencePlanの型付き契約とCheap-first Policy | 1つのStepで「追加のFrame」「追加の推論」「optional verifier」「追加の軽量Method」のどれを、どれだけ使うかを決める純粋な契約を追加します。 | #406 | 2026-12-25 |
| [`doc/design/issue-553-reliability-profile.md`](../doc/design/issue-553-reliability-profile.md) | Issue 553 手法の信頼度プロファイルと、証拠の相関グループ | 同じ画面を複数の認識手法で読むと、似た結果が何件も出ます。 | #407 | 2026-12-11 |
| [`doc/design/issue-554-evidence-fusion.md`](../doc/design/issue-554-evidence-fusion.md) | Issue 554 相関を考慮した証拠の統合と、衝突・再観測の判定 | 複数の認識手法の結果を、1つの値へまとめる計算を追加します。 | #407 | 2026-12-11 |
| [`doc/design/issue-555-fusion-wiring.md`](../doc/design/issue-555-fusion-wiring.md) | Issue 555 OCRの手法ごとの寄与を、判断材料と記録へつなぐ | 統合は観測と記録だけです。 | #407 | 2026-12-12 |
| [`doc/design/issue-557-self-input-marker.md`](../doc/design/issue-557-self-input-marker.md) | 自己送信入力の印と停止キーの起源境界（Issue 557） | 停止の監視は GetAsyncKeyState(F12) の2か所です（EmergencyStopMonitor と Application._poll_global_stop）。 | - | - |
| [`doc/design/issue-559-reasoner-tier.md`](../doc/design/issue-559-reasoner-tier.md) | Reasoner Tier契約（Tier/Role/Capability/Task Difficultyの型と決定論的な配置判定）の設計（Issue 559） | 利用者の操作はありません。 | #440（Reasoner Cascade。元Issueの手法を分割した成果物の1つ）。関連: #441（Registry・未実装）、#442（User Role Tier・未実装）、#439（Text Gate・未実装）、#417（typed Decision）、#539（CostStats・未実装）、#560（Cascade・未実装）、#585（Stack Profile）。出典: [Tier/Roleの契約](../architecture/adaptive_compute_reliability.md)の第10節。 | 2026-12-28 |
| [`doc/design/issue-560-cascade-executor.md`](../doc/design/issue-560-cascade-executor.md) | Reasoner Cascade Executor（安い段から順に呼び、早期終了・期限・キャンセル・呼出し上限・fallbackを扱う）の設計（Issue 560） | 利用者の操作はありません。 | #440（Reasoner Cascade。元Issueの手法を分割した成果物の1つ）。関連: #161（Router・未実装）、#162（Deferred Queue・未実装）、#409（utility・未実装）、#411（fast gate・未実装）、#539（CostStats・未実装）。 | 2026-12-28 |
| [`doc/design/issue-561-hint-context.md`](../doc/design/issue-561-hint-context.md) | Issue 561 版つきStage/Scene/Goal/Outcome Hint ContextとSoft/Hard区別 | - | - | - |
| [`doc/design/issue-562-refinement-adapter.md`](../doc/design/issue-562-refinement-adapter.md) | Issue 562 先行Stage/前Actionを次のRecognition/Decisionへ反映するAdapter | 目標は次の3点。 | - | - |
| [`doc/design/issue-568-external-agent-registration.md`](../doc/design/issue-568-external-agent-registration.md) | Issue 568 External Agent の登録・Permission・Request契約 | どの項目にも、秘密の値を持たせません。 | - | - |
| [`doc/design/issue-569-external-agent-runner.md`](../doc/design/issue-569-external-agent-runner.md) | Issue 569 External Agent CLI Runner（安全なCLI起動部品） | 秘密に当たる名前は、大文字小文字を区別せず、KEY・TOKEN・SECRET・PASSWORD・EMAIL・CREDENTIAL・ANTHROPIC_・OPENAI_ のどれかを含むものです。 | - | - |
| [`doc/design/issue-570-resource-ref.md`](../doc/design/issue-570-resource-ref.md) | Issue 570 版つきResourceEnvelopeとlifetime契約（最初のスライス） | 利用者（開発者）はこのモジュールを直接使いません。 | - | - |
| [`doc/design/issue-571-shared-frame-ref.md`](../doc/design/issue-571-shared-frame-ref.md) | Issue 571 同一FrameのImmutable Frame Ref（最初のスライス） | 利用者の操作はありません。 | #448。関連: #571（本書）、#264（parity・性能）、#787（長時間の漏れ検証）。 | 2026-12-28 |
| [`doc/design/issue-572-remote-resource.md`](../doc/design/issue-572-remote-resource.md) | Issue 572 Remote Resource Transfer Adapter（最初のスライス） | 利用者の操作はありません。 | #448。関連: #449（LAN上のWorker）、#571（Frame参照）。 | 2026-12-28 |
| [`doc/design/issue-573-decision-sampling.md`](../doc/design/issue-573-decision-sampling.md) | Issue 573 同一Snapshotでbounded Decision Sampleを取得・Verifier検査 | sampleのprovenanceは、Provider名、Verifierの検査記録ID、呼出し番号、sampling schema（decision_sampling/v1）で残る。 | - | - |
| [`doc/design/issue-575-readiness-templates.md`](../doc/design/issue-575-readiness-templates.md) | Issue 575 実装者が設計選択を繰り返さないIssue FormとPR Templateを作る | 実装者が設計の未決事項を毎回の作業で決め直すと、実装の判断がぶれ、人間が説明できない変更が増えます。 | - | - |
| [`doc/design/issue-580-flow-profile.md`](../doc/design/issue-580-flow-profile.md) | Issue 580: FlowProfile v1のSchemaとSafety/Capability Validator | 利用者がStageの追加・置換・並べ替えをできる構成を、版つきの型で表します。 | #432 | 2026-12-28 |
| [`doc/design/issue-581-flow-snapshot-adapter.md`](../doc/design/issue-581-flow-snapshot-adapter.md) | Issue 581: Validated FlowSnapshot Execution Adapter | - | - | - |
| [`doc/design/issue-584-pending-friend-message.md`](../doc/design/issue-584-pending-friend-message.md) | Issue 584 保留中の友達メッセージを次回のProvider呼び出しへ届ける | 友達が隣から話しかけた内容は、次の判断のときに Player が参照できる材料になります。 | - | - |
| [`doc/design/issue-585-reasoner-profile.md`](../doc/design/issue-585-reasoner-profile.md) | Reasoner Profile（版つきStackとRole配置の検証）の設計（Issue 585） | 利用者の操作はありません。 | #442（元Issue。#441の登録を参照して配置する）。関連: #559（Tier契約・未実装）、#440（Reasoner Cascade。読込側）、#441（Registry・OPEN）、#226（Consent）、#523（Capability）、#433（Lineage）。出典: [Tier/Roleの契約](../architecture/adaptive_compute_reliability.md)の#585の項。 | 2026-12-28 |
| [`doc/design/issue-587-expression-events.md`](../doc/design/issue-587-expression-events.md) | Issue 587 ExpressionEventの契約とTemplate Message | 利用者の操作はありません。 | #429。関連: #587（本書）。 | 2026-12-28 |
| [`doc/design/issue-589-ai-app-profile.md`](../doc/design/issue-589-ai-app-profile.md) | Issue 589 Versioned AI App Profile（Step・Window Identity・Schema）とPreflight | HWNDやPIDは実行時の値なので、Profileには入れません。 | - | - |
| [`doc/design/issue-599-e2e-isolation.md`](../doc/design/issue-599-e2e-isolation.md) | Issue 599: WindowsサンプルE2Eの状態・ログ・対象ウィンドウを実行単位で分離する | 賢者ミスクが、観測した画面の対象を取り違えずに操作し、完了結果を正しく学べるようにします。 | - | - |
| [`doc/design/issue-602-link-labels.md`](../doc/design/issue-602-link-labels.md) | Issue 602 角括弧を含むリンクラベルを相対リンク検査の対象にする | 公開ガイドのリンク切れを機械的に検出し、利用者が案内を辿って迷わないようにします。 | - | - |
| [`doc/design/issue-627-model-call-evidence.md`](../doc/design/issue-627-model-call-evidence.md) | モデル選択と実際の呼び出しの記録（Issue 627） | 目的は、選んだモデルの設定と、実際に起きた呼び出しを分けて記録し、読み取れるようにすることです。 | - | - |
| [`doc/design/issue-645-semantic-change.md`](../doc/design/issue-645-semantic-change.md) | Issue 645 意味付き Delta を決定論的 fallback で返す | 賢者ミスクが操作の後に「HPが15減った」「画面が開いた」と、根拠のある範囲だけで言えるようにします。 | - | - |
| [`doc/design/issue-652-wgc-release-race.md`](../doc/design/issue-652-wgc-release-race.md) | Native WGCのC ABIでのclose競合と寿命の契約（Issue 652） | 目的は、WGC C ABIのhandleの寿命と同時呼び出しの規則を明確にし、close競合による解放後参照を防ぐことです。 | - | - |
| [`doc/design/issue-671-statedelta-axes.md`](../doc/design/issue-671-statedelta-axes.md) | Issue 671 StateDeltaの数値状態を6軸評価へ投影する | 検出器は9種類の数値状態をchanged_fieldsへ記録します。 | - | - |
| [`doc/design/issue-681-packet-parser.md`](../doc/design/issue-681-packet-parser.md) | Issue 681 実装Packetの状態・依存・必要欄をpure parserで検証する | 中立。 | - | - |
| [`doc/design/issue-682-ready-selection.md`](../doc/design/issue-682-ready-selection.md) | Issue 682 Ready検査を自動Issue選択と8k Context Packへ接続する | 中立。 | - | - |
| [`doc/design/issue-683-outcome-snapshot.md`](../doc/design/issue-683-outcome-snapshot.md) | Issue 683 変更前後の観測参照・要素・coverageを不変Snapshotへ正規化する | 操作の前後を比べる時に、「どの画面を、いつ、どこまで見て比べたか」を型で固定します。 | - | - |
| [`doc/design/issue-684-localized-change.md`](../doc/design/issue-684-localized-change.md) | Issue 684 局所要素の対応付けとBefore/After差分を固定規則で返す | 賢者ミスクが操作の後に「画面のどこが変わったか」を、見えた事実だけで言えるようにします。 | - | - |
| [`doc/design/issue-685-expected-effect.md`](../doc/design/issue-685-expected-effect.md) | Issue 685 操作前の予測（Before仮説）を不変のExpectedEffectSnapshotとして固定する | 賢者ミスクが「次に何が起きると思ったか」を、操作の前に固定します。 | - | - |
| [`doc/design/issue-686-effect-comparator.md`](../doc/design/issue-686-effect-comparator.md) | Issue 686 期待と実結果の比較を6状態の決定表で返す | 賢者ミスクが「思ったとおりになったか」を、操作の前に言ったことだけで答えられるようにします。 | - | - |
| [`doc/design/issue-695-core-ipc.md`](../doc/design/issue-695-core-ipc.md) | core-ipc/v1の厳密codec（Issue 695） | 人間の「止めて」という声が、壊れた入力や古い指示と混ざらず、確実に届くための土台です。 | - | - |
| [`doc/design/issue-696-runtime-state.md`](../doc/design/issue-696-runtime-state.md) | 停止を最優先にするCoreの純粋状態機械（Issue 696） | 人間の「止めて」が、古い指示や重複した通知に負けないようにする土台です。 | - | - |
| [`doc/design/issue-697-ipc-named-pipe.md`](../doc/design/issue-697-ipc-named-pipe.md) | 制御用と停止用のローカルNamed Pipe（Issue 697） | 人間の「止めて」がCoreへ届くための土台です。 | - | - |
| [`doc/design/issue-698-ipc-auth.md`](../doc/design/issue-698-ipc-auth.md) | 非公開bootstrapと役割別・系統別の相互認証（Issue 698） | 人間の「止めて」と「始めて」を、正しい相手からだけ受け取るための土台です。 | - | - |
| [`doc/design/issue-699-rust-runtime.md`](../doc/design/issue-699-rust-runtime.md) | 停止を優先する常駐Core（Issue 699） | 人間の「止めて」を、ほかの指示の渋滞や固まった処理より先に効かせます。 | - | - |
| [`doc/design/issue-705-input-broker.md`](../doc/design/issue-705-input-broker.md) | Issue 705 実入力のBroker/Guardian・台帳の生存・Stop順序 | 結論は次のとおりです。 | - | - |
| [`doc/design/issue-713-outcome.md`](../doc/design/issue-713-outcome.md) | Issue 713 遅延・複数行動の効果をepisodeへ関連付け、直前操作への誤帰属を防ぐ | 「その操作のせいで効果が出た」と言い切れない時は、言い切らずに候補と理由を残します。 | - | - |
| [`doc/design/issue-714-benchmark-manifest.md`](../doc/design/issue-714-benchmark-manifest.md) | Issue 714 能力評価Manifestと比較集計器 | 賢者ミスクの能力を測るとき、比較の条件を結果の後から変えられないようにします。 | - | - |
| [`doc/design/issue-729-planner-test-load.md`](../doc/design/issue-729-planner-test-load.md) | Issue 729 高負荷時に結果を期待するテストを決定的にする | - | なし | - |
| [`doc/design/issue-731-tooltip-test.md`](../doc/design/issue-731-tooltip-test.md) | Issue 731 test_live_input_tooltip をWindows runnerで決定論的にする | 試験はroot.geometry("1120x760+30000+30000")で窓を画面外に置き、<Enter/<FocusInをevent_generateします。 | - | - |
| [`doc/design/issue-736-othello-referee.md`](../doc/design/issue-736-othello-referee.md) | Issue 736 設計: WOF準拠の独立審判・棋譜・合法手検証 | 署名はTomiyaです。 | - | - |
| [`doc/design/issue-737-shogi-referee.md`](../doc/design/issue-737-shogi-referee.md) | Issue 737 設計: 通常9×9将棋の独立審判 | 署名はTomiyaです。 | - | - |
| [`doc/design/issue-761-evaluation-signal-v2.md`](../doc/design/issue-761-evaluation-signal-v2.md) | Issue 761 汎用評価の信号・軸レジストリ v2 の契約 | 評価の入口で「何を、どの確からしさで、どの出所から測ったか」を型で固定します。 | - | - |
| [`doc/design/issue-762-value-dsl.md`](../doc/design/issue-762-value-dsl.md) | Issue 762 型付きGoal・Value式DSL（最初のスライス） | 式を評価する既存の実装はありません。 | - | - |
| [`doc/design/issue-775-math-kernel.md`](../doc/design/issue-775-math-kernel.md) | 純Rustの厳密算術Kernel math.compute/v1（Issue 775） | 賢者ミスクがゲーム内の数（所持数、組合せ、当たりの確率）を考えるとき、言語モデルの暗算は間違えます。 | - | - |
| [`doc/design/issue-776-tables.md`](../doc/design/issue-776-tables.md) | Issue 776 汎用テーブルの検索・集計・期待値・遷移DPを有界計算する | 推論や探索の途中で、表の値を「探す・まとめる・期待値を出す・有限回の先読みをする」処理を、上限つきの決まった手順で行えるようにします。 | - | - |
| [`doc/design/issue-783-rule-hypotheses.md`](../doc/design/issue-783-rule-hypotheses.md) | Issue 783 操作と状態遷移の規則を、証拠と反例から仮説にする | ゲーム専用の遷移シミュレーターを前提にせず、観測した事実から候補の規則を作ります。 | - | - |
| [`doc/design/issue-786-session-resource-registry.md`](../doc/design/issue-786-session-resource-registry.md) | Issue 786 Session Resource Lease Registry / Cleanup Coordinator | Session内で確保・借用されるruntime resourceの所有者・lease・解放経路を1か所に列挙し、release / task終了 / generation切替 / Stop / e… | #785 | - |
| [`doc/design/issue-787-long-session-resource-stability-gate.md`](../doc/design/issue-787-long-session-resource-stability-gate.md) | Issue 787 Long-session Resource Stability Gate | 長時間のSessionで資源使用量が単調増加し続けないことを、peakだけでなくwarmup後の傾き・Session終了後の回収・複数Session反復のbaselineで判定するHarness /… | #785 | - |
| [`doc/design/issue-788-runtime-retention-adapter.md`](../doc/design/issue-788-runtime-retention-adapter.md) | Issue 788 Runtime Retention Adapter：Session/Journal参照SnapshotとGC Triggerの本番接続 | artifact_sha256s と references の digest 集合は一致しなければ不正（ValueError）。 | #18 | - |
| [`doc/design/issue-789-artifact-admission.md`](../doc/design/issue-789-artifact-admission.md) | Issue 789 Artifact Admission Transaction | ArtifactAdmissionCoordinator(collector, , trace=None, records=None)。 | #18 | - |
| [`doc/design/issue-790-orphan-reconciliation.md`](../doc/design/issue-790-orphan-reconciliation.md) | Issue 790 Orphan Reconciliation（crash由来の未索引Artifactの安全な回収） | 利用者の操作はありません。 | #18 | - |
| [`doc/design/issue-791-2048-empty-board-diagnosis.md`](../doc/design/issue-791-2048-empty-board-diagnosis.md) | Issue 791 2048の空盤面・HTMLActuator欠落の原因カテゴリ診断 | 署名: Tomiya | #459 | - |
| [`doc/design/issue-793-retention-value.md`](../doc/design/issue-793-retention-value.md) | Issue 793 RetentionValueVector（保存価値のベクトル化） | Experience の「保存し続ける価値」を、単一の曖昧な score ではなく、出典付きの RetentionValueVector として計算します。 | #165。 | - |
| [`doc/design/issue-794-observation-lease.md`](../doc/design/issue-794-observation-lease.md) | Issue 794 Observation Lease失効の時系列因果と回帰防止 | 証拠: run 41938316919 attempt 1（PR 730）と run 41941522328 attempt 1（PR 732）の--save-heartbeat-diagnosti… | #459 | - |
| [`doc/design/issue-795-per-step-latency.md`](../doc/design/issue-795-per-step-latency.md) | Issue 795 判断1回あたりの処理時間が手数に比例して伸びる問題 | DecisionTraceStore._read が、判断1回に数回呼ばれるたびに、Session Journalの互換cacheを全件複製し（LegacyEventAdapter.records）… | - | - |
| [`doc/design/issue-795-windows-long-comparison.md`](../doc/design/issue-795-windows-long-comparison.md) | Issue 795 Windows長枠でCycling・Baseline・Belief Plannerを同条件比較する | 署名: Tomiya | #567（長枠比較の残件）。安定性の前提は #459/#794（merge済み）、Campaign基盤は #247 | - |
| [`doc/design/issue-796-replay-reservoir.md`](../doc/design/issue-796-replay-reservoir.md) | Issue 796 Fixed Replay Reservoir（固定容量の Replay 集合選択） | Experience を多数保存したあとも、上限（件数・bytes）を守りながら、失敗・回復・判定の割れ・回帰参照・希少事象を残せる固定容量の Replay 集合を選びます。 | #165。 | - |
| [`doc/design/issue-799-experience-compaction.md`](../doc/design/issue-799-experience-compaction.md) | Issue 799 Near-duplicate Prototype Compaction | ほぼ同じ「普通の成功」の Experience をまとめ、代表1件と統計（prototype）にします。 | #165。 | - |
| [`doc/design/issue-803-readme-user.md`](../doc/design/issue-803-readme-user.md) | Issue 803 ルートREADMEを利用者向けの導入・操作・制約案内に刷新する | 旧READMEは、早い段階でソース構造・設計・テスト・Providerの契約・配布方針を並べていました。 | - | - |
| [`doc/design/issue-806-provider-wire-data-classes.md`](../doc/design/issue-806-provider-wire-data-classes.md) | Issue 806 Provider wire schemaのdata class列挙へui_metadata・model_outputを追加し、送信payloadを全classへ対応付ける | - | #123（兄弟: #226 Remote Consent Enforcement、後続） | - |
| [`doc/design/issue-807-merge-gate-draft-retry.md`](../doc/design/issue-807-merge-gate-draft-retry.md) | Issue 807 merge gateのDraft事前検出・merge失敗本文・読取専用APIの有界再試行 | Pull request is a draft; mark it ready for review on GitHub before running the merge gate (this too… | none | - |
| [`doc/design/issue-808-preflight-deadline-margin.md`](../doc/design/issue-808-preflight-deadline-margin.md) | Issue 808 comparison preflightテストの実時計期限 | tests/test_comparison_preflight.py のsetUpの期限を time.monotonic() + 5 から + 30 へ変更する（テストのみ）。 | #729 | - |
| [`doc/design/issue-811-perf-budget-robustness.md`](../doc/design/issue-811-perf-budget-robustness.md) | Issue 811 Noisy Provider性能予算の判定をrunnerの一時揺らぎに強くする | 受入条件ごとの試験（すべて疑似時計で決定論的、ネットワーク・実I/O時間に依存しない）: | #178 | - |
| [`doc/design/issue-812-invalid-frame-planner-readiness.md`](../doc/design/issue-812-invalid-frame-planner-readiness.md) | Issue 812 Windows planning comparisonの初回入力0 — plannerのworker準備完了を待つ | 上記テストと finish_task.bat が通り、設計書とレビュー記録を同じPRに含め、PRのCIでseed 479-481が成功する。 | #729 | - |
| [`doc/design/issue-817-http-test-race.md`](../doc/design/issue-817-http-test-race.md) | Issue 817 reference game HTTPサーバーの並行10 scriptテストの競合 | tests/test_reference_game_http_server.py::test_concurrent_ten_scripts_preserve_bytes_counters_and_p… | #729 | - |
| [`doc/design/issue-828-light-adaptation-flake.md`](../doc/design/issue-828-light-adaptation-flake.md) | Issue 828 light adaptation の数値batch再構成テストの負荷時失敗 | 負荷時に TypeError: 'NoneType' object is not subscriptable で落ちます。 | - | - |
| [`doc/design/issue-838-session-root-cleanup.md`](../doc/design/issue-838-session-root-cleanup.md) | Issue 838: 終了済みSession rootの掃除 | Session 終了後も game_directory/session_artifacts/<session_id/ に残る Artifact の root を、安全に回収できる仕組みを決める。 | #788。 | - |
| [`doc/design/issue-839-retention-plan-split.md`](../doc/design/issue-839-retention-plan-split.md) | Issue 839 RetentionCollector.plan の走査量分割と二重plan解消 | GC 1回で RetentionCollector の索引と全 metadata を2回走査しています。 | #788。 | - |
| [`doc/design/issue-840-corrupt-quarantine.md`](../doc/design/issue-840-corrupt-quarantine.md) | Issue 840 項目(3) corrupt な未索引 object の隔離 | 壊れた未索引 object（metadata が読めない、digest・size が合わない、余分な file がある）は、現状では Store の使用量計測（measure）を止めます。 | #840 項目(3) | - |
| [`doc/design/issue-864-macro-trigger.md`](../doc/design/issue-864-macro-trigger.md) | Issue 864 重い判断機の非同期化と、判断・操作の層分離（MacroTrigger） | 設計資料のみ。 | #19 | 2026-11-08 |
| [`doc/design/issue-866-decision-architecture.md`](../doc/design/issue-866-decision-architecture.md) | Issue 866 判断・操作の層構造と、モデル運用・学習・知識増築・データ圧縮の統合設計 | 設計資料のみ。 | #19 | 2026-11-08 |
| [`doc/design/issue-868-human-cognition-tasks.md`](../doc/design/issue-868-human-cognition-tasks.md) | Issue 868 人間のゲームプレイ中の認知をタスクとして洗い出し、タスク別のモデル・手法を割り当てる | 設計資料のみ。 | #866 | 2026-11-08 |
| [`doc/design/issue-870-judge-layer-declaration.md`](../doc/design/issue-870-judge-layer-declaration.md) | Issue 870 判断機の層・期限・同期/非同期の宣言と Game Profile の型 | 判断機（認識・候補生成・判断・解釈・操作・評価・改善・知識）ごとに、属する層・期限の目安・同期/非同期を宣言する型を定義します。 | - | - |
| [`doc/design/issue-871-task-worker-registry.md`](../doc/design/issue-871-task-worker-registry.md) | Issue 871 タスクとworkerの登録（入出力スキーマ・worker一覧・Routerへの割当て規則） | 判断を「タスク」、実行を「worker」として分けて登録する仕組みを設計します。 | - | - |
| [`doc/design/issue-872-async-admission.md`](../doc/design/issue-872-async-admission.md) | Issue 872 非同期の重い判断機のAdmission統合とResource Budget設定 | 非同期の重い判断機を1つの予約台帳で承認し、停止を確認できない資源は解放しない設計です。 | #866（子Issue A、D2/D3） | 2026-12-22 |
| [`doc/design/issue-873-local-model-lifecycle.md`](../doc/design/issue-873-local-model-lifecycle.md) | Issue 873 ローカルモデルのlifecycle（常駐・退避・warm）の正本 | ローカルで動かすモデルを「いつ載せ、いつまで残し、何を退避するか」を、1つの調停者が決める設計です。 | #866（子Issue B、D3） | 2026-12-27 |
| [`doc/design/issue-874-forgetting-contract.md`](../doc/design/issue-874-forgetting-contract.md) | Issue 874 蒸留後の原本の忘却契約と、Champion履歴・不採用Challenger・Knowledge Storeの保持 | 蒸留（原本から Knowledge を作ること）の後で、原本をどこまで忘れてよいかを契約として決めます。 | - | - |
| [`doc/design/issue-875-macro-privacy.md`](../doc/design/issue-875-macro-privacy.md) | Issue 875 マクロ判断の記録（macro_decision）とVLMへ渡すフレームのprivacy区分 | マクロ判断（864・866）は、画面由来の文字を含み得る要求・応答・priorを扱います。 | #866（D8）、#868。 | - |
| [`doc/design/issue-877-macro-trigger.md`](../doc/design/issue-877-macro-trigger.md) | Issue 877 state class・候補の意味カテゴリ・MacroTrigger | 利用者の操作はありません。 | - | - |
| [`doc/design/issue-878-strategic-prior.md`](../doc/design/issue-878-strategic-prior.md) | Issue 878 StrategicPrior型・PriorCompiler・ミクロ層への反映点 | 利用者の操作はありません。 | #864、#866（D5）。 | 2026-12-23 |
| [`doc/design/issue-879-macro-provider-contract.md`](../doc/design/issue-879-macro-provider-contract.md) | Issue 879 MacroProvider 契約と呼出し制御 | 実装Issueで、次を決定論的な試験（時間・ネットワーク不要、fake Worker）で確かめます。 | - | - |
| [`doc/design/issue-880-outcome-surprise.md`](../doc/design/issue-880-outcome-surprise.md) | Issue 880: 期待と操作結果の比較（outcome_surprise）と MacroTrigger の証拠拡張 | 予測した改善が外れたときや未知度が高まったときに、定時のポーリングに頼らず大局判断を再起動できる証拠を揃えます。 | - | - |
| [`doc/design/issue-882-prior-adapter.md`](../doc/design/issue-882-prior-adapter.md) | Issue 882 PriorとKnowledge Feature Adapterの統合、macro_decisionの型 | 利用者の操作はありません。 | #866（子C、D5）。関連: #531、#419、#878。 | 2026-12-23 |
| [`doc/design/issue-885-gate-contract.md`](../doc/design/issue-885-gate-contract.md) | Issue 885 昇格Gateの共通契約の評価と設計 | 要約: 目的は、171のChampionRegistryと532のKnowledgePromotionGateを共通化するかを決めることです。 | - | - |
| [`doc/design/issue-887-affordance-perception.md`](../doc/design/issue-887-affordance-perception.md) | Issue 887 アフォーダンス知覚（P3）：「画面から何ができるか」を導く部品 | 画面の中で、今ここで可能な操作の候補を、操作ごとに「できる・できない・わからない」で判定する部品を設計します。 | - | - |
| [`doc/design/issue-889-intrinsic-motivation.md`](../doc/design/issue-889-intrinsic-motivation.md) | Issue 889 内発的動機（M4）：停滞時の探索の別枠 | 評価関数が進まなくなった時に、未試行の行動を試すための別枠を用意します。 | - | - |
| [`doc/design/issue-890-skill-reuse.md`](../doc/design/issue-890-skill-reuse.md) | Issue 890 スキルの保存と再利用（M7）、操作列の蒸留（X2） | よく使う操作の並びを毎回考え直すと、時間とモデルの呼び出しがかかります。 | - | - |
| [`doc/design/issue-894-added-tasks.md`](../doc/design/issue-894-added-tasks.md) | Issue 894 追加タスクN1〜N8（文字の読解・操作の取りこぼし監視ほか）の設計 | 追加タスクN1〜N8の入出力・上限・失敗時の動作・試験を決め、特に画面の文字の読解（N2）と操作の取りこぼし監視（N3）を設計します。 | #868（子l） | 2026-12-28 |
| [`doc/design/issue-895-pr-workflow-script.md`](../doc/design/issue-895-pr-workflow-script.md) | Issue 895 第2段 PR作業の状態確認スクリプト | PRの状態とレビュー指摘の残りを1コマンドで確かめられるようにし、ミスク本体の変更を検査して共有するまでの手戻りと読む量を減らします。 | #895 | 2026-12-21 |
| [`doc/design/issue-895-reading-indexes.md`](../doc/design/issue-895-reading-indexes.md) | Issue 895 読む時のトークンを減らす目次・責務表・依存図の自動生成 | 設計書やソースを読む時に、探すためだけに読む量を減らす。 | #19 | 2026-11-09 |
| [`doc/design/issue-900-prototype-evaluator.md`](../doc/design/issue-900-prototype-evaluator.md) | Issue 900 prototype戦略の専用Evaluator 設計と検証 | 要約: 目的は、負例prototypeを持つChallengerを改善0と測らずに採点することです。 | - | - |
| [`doc/design/issue-905-oss-game-candidates.md`](../doc/design/issue-905-oss-game-candidates.md) | Issue 905 OSSゲーム候補の調査（実際に遊ばせる候補） | 自作の簡易ゲームだけで評価関数・認識・判断を磨くと、自作ゲームの癖に合わせ込んでしまいます。 | #905 | 2026-11-29 |
| [`doc/design/issue-908-vizdoom-feasibility.md`](../doc/design/issue-908-vizdoom-feasibility.md) | Issue 908 ViZDoomの接続可否の検証結果 | ViZDoom 1.3.3 を、ディスプレイ無しのLinuxコンテナで実機検証しました。 | #908 | 2026-11-29 |
| [`doc/design/issue-910-spd-screen-only-feasibility.md`](../doc/design/issue-910-spd-screen-only-feasibility.md) | Issue 910 Shattered Pixel Dungeon へ画面のみで接続する方法の調査 | Shattered Pixel Dungeon（以下SPD）v4.0.3 を、ディスプレイ無しのLinux上でビルドして起動し、画面の取得と入力の自動化を実機で確かめました。 | #910 | 2026-11-29 |
| [`doc/design/issue-914-spd-connection-design.md`](../doc/design/issue-914-spd-connection-design.md) | Issue 914 Shattered Pixel Dungeon への画面のみ接続の設計 | SPD v4.0.3 に、画面から状態を取り、入力で操作する形で接続する設計です。 | #914 | 2026-11-29 |
| [`doc/design/issue-917-spd-save-timing.md`](../doc/design/issue-917-spd-save-timing.md) | Issue 917 SPDのセーブの書き出しタイミング（死亡・勝利の記録は923） | SPD v4.0.3（:desktop:debug、Xvfb）のセーブの書き出しタイミングを、ファイルの更新を0.2秒間隔で監視して実機で確かめました。 | #917 | 2026-11-29 |
| [`doc/design/issue-919-spd-screen-input.md`](../doc/design/issue-919-spd-screen-input.md) | Issue 919 SPDの画面取得と入力のAdapter | Xvfb上のSPDへ、画面（PNG）の取得とクリック・キー・待ちの入力を行うAdapterです。 | #919 | 2026-11-30 |
| [`doc/design/issue-920-spd-save-reader.md`](../doc/design/issue-920-spd-save-reader.md) | Issue 920 SPDのセーブの読み取りと、認識した値との照合 | SPDのセーブ（gzip圧縮のJSON）を、読み取り専用で型つきの値にし、画面から認識した値と照合する部品です。 | #920 | 2026-11-30 |
| [`doc/design/issue-921-spd-screen-recognition.md`](../doc/design/issue-921-spd-screen-recognition.md) | Issue 921 SPDの画面からの値の認識（調査） | Xvfb上のSPD（v4.0.3-INDEV、1280×720）の、ゲーム中の画面から、評価の対象にする値（階層・HP・レベル・経験値・メッセージ）を取れるかを、実機で調べました。 | #921 | 2026-11-30 |
| [`doc/design/issue-923-spd-death-record.md`](../doc/design/issue-923-spd-death-record.md) | Issue 923 SPDの死亡の記録の実機確認 | SPD v4.0.3（:desktop:debug、Xvfb）で、ヒーローを餓死させ、死亡時の記録を実機で確かめました。 | #923 | 2026-11-29 |
| [`doc/design/issue-929-spd-hud-glyph-recognition.md`](../doc/design/issue-929-spd-hud-glyph-recognition.md) | Issue 929 SPDのHUD数字のグリフ照合（調査） | この文書だけです。 | #929 | 2026-12-01 |
| [`doc/design/issue-932-spd-hud-recognizer.md`](../doc/design/issue-932-spd-hud-recognizer.md) | Issue 932 SPDのHUD数字の認識部（グリフ照合） | SPDの画面（1280×720）のHP・最大HP・経験値・階層を、グリフのテンプレート照合で読む認識部を実装しました。 | #932 | 2026-12-01 |
| [`doc/design/issue-933-spd-hud-measure.md`](../doc/design/issue-933-spd-hud-measure.md) | Issue 933 SPDのHUD認識の実機測定（第2回） | 収集と評価のスクリプトは、一時の作業場所 /tmp/spd/g929/（リポジトリ外）にあり、永続しません。 | #933 | 2026-12-03 |
| [`doc/design/issue-940-spd-save-fresh.md`](../doc/design/issue-940-spd-save-fresh.md) | Issue 940 SPDのセーブのfresh判定規則 | SPDのセーブ（game.dat）が「いまの画面と同じ状態を表しているか」を、fresh（新しい）と呼びます。 | #940 | 2026-12-03 |
| [`doc/design/issue-941-spd-recovery.md`](../doc/design/issue-941-spd-recovery.md) | Issue 941 SPDの画面取得の再試行と失敗分類、Windows方針 | 画面取得（ImageMagickのimport）は、一時的に失敗することがあります。 | #941 | 2026-12-04 |
| [`doc/design/issue-942-spd-host-parallel.md`](../doc/design/issue-942-spd-host-parallel.md) | Issue 942 SpdHostの並列実行安全性と停止失敗の記録 | SpdHost（SPDをXvfb上で起動・停止する部品。 | #942 | 2026-12-04 |
| [`doc/design/issue-943-shield-hud.md`](../doc/design/issue-943-shield-hud.md) | Issue 943 SPDのHP盾表示「13+2/20」を読み分ける（盾を別項目にする） | 最終確認日: 2026-12-22。 | #929 / #932 の後続 | - |
| [`doc/design/issue-944-hud-threshold.md`](../doc/design/issue-944-hud-threshold.md) | Issue 944 HUDの確信度の閾値0.99を、1位と2位の差で決め直す | 注記: 実機での読める率・誤読率の表は 937 の測定が要るため、本作業では未確認として残す。 | - | - |
| [`doc/design/issue-945-spd-fixed-resolution.md`](../doc/design/issue-945-spd-fixed-resolution.md) | Issue 945 SPDの画面の大きさを1280×720に固定する | SpdHostConfig（SPDを起動する設定。 | #945 | 2026-12-05 |
| [`doc/design/issue-946-spd-ci-guarantee.md`](../doc/design/issue-946-spd-ci-guarantee.md) | Issue 946 SPDのCIが保証すること・しないことと、合成HUD画面による試験 | SPD（Shattered Pixel Dungeon）関連の試験は、実機のゲームを動かさないため、「CIが通った」ことと「実機で読める」ことの間に距離があります。 | #946 | 2026-12-05 |
| [`doc/design/issue-947-spd-session.md`](../doc/design/issue-947-spd-session.md) | Issue 947 SPD部品を標準Sessionへ接続する | SPDの部品を、Playerの標準の操作経路（観察→判断→操作）へつなぎます。 | #947 | 2026-12-22 |
| [`doc/design/issue-948-win-record.md`](../doc/design/issue-948-win-record.md) | Issue 948 SPDの勝利の記録の確認 | win が true の記録が勝利として読めることを、実機を使わずに確かめます。 | #957 | 2026-12-22。 |
| [`doc/design/issue-951-skip-count.md`](../doc/design/issue-951-skip-count.md) | Issue 951 テストの skip 件数を集計し、増加を検知する | tests/ には skip を使う箇所が84件（40ファイル）あります。 | - | - |
| [`doc/design/issue-952-fail-safe-diagnostics.md`](../doc/design/issue-952-fail-safe-diagnostics.md) | Issue 952 fail-safe 経路で握りつぶされた例外を診断に残す | grep -n "except" src/ai_game_player/fail_safe_runtime.py と grep -n -B1 "pass$" の結果、握りつぶしは次の9箇所である。 | - | - |
| [`doc/design/issue-953-status-freshness.md`](../doc/design/issue-953-status-freshness.md) | Issue 953 実装状況の正本を最新のmainへ合わせ、古さをCIで検知する | doc/guide/implementation_status.md は「部品がある・つながっている・実機で確かめた」を示す正本です。 | #953 | 2026-12-20 |
| [`doc/design/issue-955-file-size-policy.md`](../doc/design/issue-955-file-size-policy.md) | Issue 955: 大きいファイルと、1ファイル複数クラスの分割方針 | 1,000 行を超えるファイルが増え続けないようにする。 | #957（全体分析） | - |
| [`doc/design/issue-960-spd-startup-timeout.md`](../doc/design/issue-960-spd-startup-timeout.md) | Issue 960 SpdHostの起動タイムアウトを、初回ビルドとそれ以降で分ける | SpdHostConfig（SPDを起動する設定。 | #960 | 2026-12-05 |
| [`doc/design/issue-962-spd-host-limits.md`](../doc/design/issue-962-spd-host-limits.md) | Issue 962 SpdHostの既知の限界（4項目）を直す | SpdHost（SPDを仮想画面の中で起動する部品。 | #962 | 2026-12-09 |
| [`doc/design/issue-970-connection-capability-boundary.md`](../doc/design/issue-970-connection-capability-boundary.md) | Issue 970 ゲーム専用の接続検証と賢者ミスク自身の汎用攻略能力を分離する | ゲームとの接続部品（画面を取り、許可された入力を送る部品）は、ゲームの目的や攻略手順を決めません。 | #970 | 2026-12-10 |
| [`doc/design/issue-971-xvfb-displayfd.md`](../doc/design/issue-971-xvfb-displayfd.md) | Issue 971 Xvfbの-displayfdで、外部のXサーバーとの競合窓を閉じる | これまでのSpdHostは、番号を確認してからXvfbを起動し、接続できたらXvfbの準備完了とみなしていました。 | #971 | 2026-12-10 |
| [`doc/design/issue-974-slogan-enforcement.md`](../doc/design/issue-974-slogan-enforcement.md) | Issue 974 賢者ミスクの目的を、レビュー・設計・実装の確認項目にする | スローガンは972でREADMEと根本目標に書きました。 | #972 | 2026-12-09 |
| [`doc/design/issue-978-t3-t4-plan.md`](../doc/design/issue-978-t3-t4-plan.md) | Issue 978 T3・T4（画面のみの自律攻略試験・未知ゲーム試験）の実施計画 | T4 の対象は、次の適格条件をすべて満たすものから選びます。 | #970 | 2026-12-22。 |
| [`doc/design/issue-980-human-like-input.md`](../doc/design/issue-980-human-like-input.md) | Issue 980 入力を、賢者ミスク（おばけ）らしい動かし方にする | 今の入力（X11Driver）は、マウスを瞬間移動させて即クリックし、キーは押して離すだけです。 | #980 | 2026-12-10 |
| [`doc/design/issue-981-target-from-screen.md`](../doc/design/issue-981-target-from-screen.md) | Issue 981 操作対象の位置を、固定座標表ではなく画面から見つける | 今のSPD操作（spd_ui_layout.py）は、「start」や「welcome」などのボタンを、固定の座標表で押しています。 | #981 | 2026-12-10 |
| [`doc/design/issue-988-executor-state-dir.md`](../doc/design/issue-988-executor-state-dir.md) | Issue 988 ActionExecutor 実入力の状態保存先をcwdに依存させない | src/ai_game_player/action_executor.py の ActionExecutor.__init__ は、実入力かつ fail_safe_runtime 未指定のとき、保存… | - | - |
| [`doc/design/issue-989-stop-not-blocked-by-io.md`](../doc/design/issue-989-stop-not-blocked-by-io.md) | Issue 989 停止要求をロック保持下の I/O の完了から切り離す（C-002） | 案Bを採用する。 | - | - |
| [`doc/design/wgc-capture-test-flake.md`](../doc/design/wgc-capture-test-flake.md) | WGC契約試験の間欠失敗の診断 | 署名はTomiyaです。 | - | - |
| [`doc/guide/README.md`](../doc/guide/README.md) | AI Game Player：まず全体を知る | READMEへ戻る ｜ 目指す完成図と現在の実装図 ｜ 場所ごとの実装状況と根拠 ｜ 用語集 | - | - |
| [`doc/guide/implementation_status.md`](../doc/guide/implementation_status.md) | 場所ごとの実装状況と、完成までの残作業 | 戻り先: 完成図と現状図 ｜ 全体案内 | - | - |
| [`doc/guide/judgment.md`](../doc/guide/judgment.md) | 次の操作をどう決める？ 前回の結果をどう確かめる？ | このページは、候補を評価すること、前回の操作結果を調べること、今回の操作を選ぶこと、回答を検証することを別々の仕事として説明します。 | - | - |
| [`doc/guide/orchestration.md`](../doc/guide/orchestration.md) | 処理を選ぶ調整役と、精度・時間の配分 | 実装したい調整役は、候補の処理時間を見積もり、追加したときに判断がどの程度改善しそうかを比較します。 | - | - |
| [`doc/guide/recognition.md`](../doc/guide/recognition.md) | 画面をどう読み取り、操作候補に変えるの？ | 古い画像は捨て、待ち時間の期限まで新しい画像を待ちます。 | - | - |
| [`doc/guide/records_learning.md`](../doc/guide/records_learning.md) | ゲームを動かした記録は、どう残し、何に使う？ | このアプリは、画面を見て判断したことや入力の結果を、後で確かめられるように記録する仕組みを持っています。 | - | - |
| [`doc/guide/safety.md`](../doc/guide/safety.md) | モデルが「押す」と答えたら、すぐゲームに入力される？ | このページは、操作の許可・拒否・確認運転・停止・記録を説明します。 | - | - |
| [`doc/guide/subagent_model_tiers.md`](../doc/guide/subagent_model_tiers.md) | サブエージェントのモデル配分 | このページは、サブエージェントへ作業を割り当てるときのモデルの使い分けを定めます。 | - | - |
| [`doc/guide/target_and_current.md`](../doc/guide/target_and_current.md) | 目指す完成形と、いま動く仕組み | 以下の二つの図は、同じ完成度を表しません。 | - | - |
| [`doc/guide/terms.md`](../doc/guide/terms.md) | 用語辞典：難しい言葉を日常の言葉に直す | このページは、プロジェクトの用語の辞典です。 | - | - |
| [`doc/guide/writing_rules.md`](../doc/guide/writing_rules.md) | 詳しい資料の書き方と確認事項 | この様式は、長い説明を読みやすく分けるためのものです。 | - | - |
| [`doc/licensing_rationale.md`](../doc/licensing_rationale.md) | ライセンス方針と、その意図 | この文書は法的なライセンス本文ではなく、AI Game Player Projectがなぜ現在のライセンス構成を選んでいるかを説明するためのものです。 | - | - |
| [`doc/main保護方針.md`](../doc/main保護方針.md) | mainブランチ保護方針（Repository Ruleset） | この文書は、AI Game Playerのmainブランチへ、CIを通過していない変更が通常のマージ経路で入らないようにする設定と運用を説明します。 | - | - |
| [`doc/models/README.md`](../doc/models/README.md) | どこで、どのモデルや手法を使う？ | 実線は標準のつながり、点線は条件付きのつながりです。 | - | - |
| [`doc/models/evidence.md`](../doc/models/evidence.md) | 設定にあるモデルと、実際に動いたモデルを分けて確認する | 「設定欄にgemma3:4bとあるので、このゲームはgemma3で動いた」とは言えません。 | - | - |
| [`doc/release_1_0.md`](../doc/release_1_0.md) | 1.0.0 Release Scope and Acceptance | Issue 19 is the priority/source-of-truth. | - | - |
| [`doc/security/python_security_profile.md`](../doc/security/python_security_profile.md) | Python Security Profile | この文書は、Python層のセキュリティ静的解析（Issue 114）の判定規則、抑制の管理方法、CIでの実行方法を説明します。 | - | - |
| [`doc/security/threat_model.md`](../doc/security/threat_model.md) | Kadoka AI Game Player 脅威モデル | この文書は、Kadoka AI Game Playerの保守者とContributorが、実装・テスト・CI（コード変更を自動build / testする継続的インテグレーション）で先に扱うセキュリ… | - | - |
| [`doc/verification/README.md`](../doc/verification/README.md) | 検証のポータル | 測定・実験・調査の記録を1件1ファイルで置きます。 | - | - |
| [`doc/verification/issue-447-inference-v1-bridge.md`](../doc/verification/issue-447-inference-v1-bridge.md) | Issue 447 v1とInferenceTask v2の変換の検証記録 | 実VendorのAdapterと実モデルでの確認はしていません。 | - | - |
| [`doc/verification/issue-496-self-check-cost.md`](../doc/verification/issue-496-self-check-cost.md) | Self-Checkの監視と記録の費用（496） | 監視1回はp95で0.075ms、イベント1件のJournal追記はp95で1.5msでした。 | - | - |
| [`doc/verification/issue-497-unknownness-live-cost.md`](../doc/verification/issue-497-unknownness-live-cost.md) | Live未知判定の処理時間（497） | 判断1回あたりの未知判定（観測・根拠作成・Monitor評価）は、候補20件でp50が約0.35ms、p95が約0.66msでした。 | - | - |
| [`doc/verification/issue-500-roi-ocr-fallback.md`](../doc/verification/issue-500-roi-ocr-fallback.md) | Issue 500 OCR fallback判定の検証記録 | 関連試験: tests/test_ocr_provider.py（21件）、tests/test_live_ocr_fusion.py、tests/test_perception_stage.py、… | - | - |
| [`doc/verification/issue-501-ui-memory-safety.md`](../doc/verification/issue-501-ui-memory-safety.md) | 検証記録: Issue 501 UiRecognitionMemory の位置再照合と横断昇格の安全化 | 決定論的な合成画面（fake フレーム）を使う。 | - | - |
| [`doc/verification/issue-504-semantic-risk.md`](../doc/verification/issue-504-semantic-risk.md) | 意味リスク判定の誤判定数と処理時間（504） | - | - | - |
| [`doc/verification/issue-522-inference-task-v2.md`](../doc/verification/issue-522-inference-task-v2.md) | InferenceTask v2の要求と型付き結果の試験記録（522） | InferenceTask v2の要求（Request）と型付き結果（Result）は、標準の17種類のtask kind・6種類の結果型・拡張kindを、合成入力の試験20件で検査しました。 | - | - |
| [`doc/verification/issue-523-capability-discovery.md`](../doc/verification/issue-523-capability-discovery.md) | Capability DiscoveryとTask/Result Boundary Validatorの試験記録（523） | InferenceTask v2の能力宣言（inference_capability/v2）、送信前の検査、受信後の検査、Providerの決定論的な選択を、fakeの宣言と合成の要求・結果による試… | - | - |
| [`doc/verification/issue-526-adapter-cost.md`](../doc/verification/issue-526-adapter-cost.md) | Decision Provider Adapterの処理時間（526） | 固定値のFakeを使うと、Adapterの1回の判断は、候補256件でも中央値が約0.12ミリ秒、95パーセンタイルが約0.25ミリ秒でした。 | - | - |
| [`doc/verification/issue-545-pressure-classifier.md`](../doc/verification/issue-545-pressure-classifier.md) | 負荷分類とadmissionの処理時間・メモリと決定論的試験（545） | AdmissionGate.admit の1回の判定は、中央値が約76マイクロ秒、95パーセンタイルが約141マイクロ秒でした。 | - | - |
| [`doc/verification/issue-549-temporal-fusion.md`](../doc/verification/issue-549-temporal-fusion.md) | 複数Frameの要素統合（549）の合成ノイズと処理時間 | 合成ノイズでは、単一の最新Frameで取りこぼした要素を288件補い、108件を失いました。 | - | - |
| [`doc/verification/issue-554-fusion-cost.md`](../doc/verification/issue-554-fusion-cost.md) | 証拠の統合（554）の処理時間とメモリ | 入力8件なら中央値は1ms未満です。 | - | - |
| [`doc/verification/issue-555-wiring-cost.md`](../doc/verification/issue-555-wiring-cost.md) | OCR寄与の配線（555）の統合時間 | 画面1枚あたりのOCR結果が8件以下なら、統合の中央値は4ミリ秒以下です。 | - | - |
| [`doc/verification/issue-557-input-origin.md`](../doc/verification/issue-557-input-origin.md) | 自己送信入力の印と起源分類の確認（557） | fakeでは、AIが送るF12とESCは自己入力、同じキーの物理入力は停止と分類されました。 | - | - |
| [`doc/verification/issue-571-frame-ref-cost.md`](../doc/verification/issue-571-frame-ref-cost.md) | Issue 571 Frame参照の登録・再利用の測定記録 | - | - | - |
| [`doc/verification/issue-572-transfer-cost.md`](../doc/verification/issue-572-transfer-cost.md) | Issue 572 fake Workerへの転送の測定記録 | - | - | - |
| [`doc/verification/issue-584-pending-friend-message.md`](../doc/verification/issue-584-pending-friend-message.md) | 保留中の友達メッセージの配達規則の決定論的試験（584） | - | - | - |
| [`doc/verification/issue-797-audit-vision-ocr.md`](../doc/verification/issue-797-audit-vision-ocr.md) | Close済みのVision・OCR・Evaluation手法の受入条件と実行経路の監査（797） | 部品と単体試験は、対象の10 Issueすべてにあります。 | - | - |
| [`doc/verification/issue-798-audit-runtime-safety.md`](../doc/verification/issue-798-audit-runtime-safety.md) | Close済みのRuntime・Safety・Journal手法の受入条件と実行経路の監査（798） | 停止、入力ガード、Fail-safe、Session、Journalの主な部品は、GUIの通常経路から呼ばれています。 | - | - |
| [`doc/verification/issue-799-experience-compaction.md`](../doc/verification/issue-799-experience-compaction.md) | 類似Experienceの圧縮（799）の合成データでの削減量と処理時間 | 合成データ1,000件では、原本を削除した場合のbytesは100,000から33,200になる見込みです（実削除はしていません）。 | - | - |
| [`doc/verification/issue-885-gate-contract.md`](../doc/verification/issue-885-gate-contract.md) | 昇格Gateの食い違いの確認（885） | 要約: 2026-12-27に、origin/main（8083a66）で2つの昇格Gateの挙動を1回ずつ実行しました。 | - | - |
| [`doc/versions.md`](../doc/versions.md) | Versions | Application versionとSchema/API/ABI versionは独立して管理する。 | - | - |
| [`doc/キャプチャ観測Source機能説明書.md`](../doc/キャプチャ観測Source機能説明書.md) | キャプチャ観測Source | CapturedObservationSource はFrameCaptureとFrameAnalyzerを接続し、実画面のBGRAフレームを ScreenObservation へ変換する。 | - | - |
| [`doc/コア判断ループ機能説明書.md`](../doc/コア判断ループ機能説明書.md) | (題名なし) | - | - | - |
| [`doc/コマンド指向.md`](../doc/コマンド指向.md) | (題名なし) | - | - | - |
| [`doc/コーディングルール.md`](../doc/コーディングルール.md) | 共通コーディングルール | この文書は、AI Game Playerのコード、テスト、文書を変更するすべての作業者（人、Claude Code、Codex、ChatGPT、GitHub Copilot）が守る規則です。 | - | - |
| [`doc/コーディング規約.md`](../doc/コーディング規約.md) | コーディング規約 | AI Game Playerは複数の処理領域と言語を持ち、コードの生成・変更も継続します。 | - | - |
| [`doc/レビュー基準.md`](../doc/レビュー基準.md) | レビュー基準 | AI Game Playerは、画面認識・判断・入力・評価をつなぐアプリケーションです。 | - | - |
| [`doc/ワークフロー/ワークフロー.md`](../doc/ワークフロー/ワークフロー.md) | 開発者と評価者が使うGitHub Issue・Pull Request手順 | この文書は、AI Game Playerの開発者がGitHub Issueから変更を作り、Pull Request（PR）で確認を受ける手順を説明します。 | - | - |
| [`doc/ワークフロー/設計担当ループ.md`](../doc/ワークフロー/設計担当ループ.md) | 設計担当の自律レビューループ | この文書は、設計担当（以下「担当」）がAI Game Playerのコードベースを少しずつ見直し、新機能の提案、既存コードの改善、より良い手法の検討、設計の漏れとバグの洗い出しを、追加の指示なしで繰… | - | - |
| [`doc/候補統合機能説明書.md`](../doc/候補統合機能説明書.md) | 操作候補統合 | この説明書は、画面取得後にGUIがAutomation・OCR・画像候補を統合し、候補の入力元と安全評価を表示する仕組みを実装者へ説明する。 | - | - |
| [`doc/判断パイプライン機能説明書.md`](../doc/判断パイプライン機能説明書.md) | 判断パイプライン | DecisionPipeline は観測Sourceから読み込んだ画面とAutomation候補へOCR候補を加え、CandidateMerger、GamePlayerEngine の順に接続する。 | - | - |
| [`doc/学習データセット生成機能説明書.md`](../doc/学習データセット生成機能説明書.md) | Experience Training Dataset Builder | ExperienceDatasetBuilder は、Learning Capabilityが宣言するDataset schema/versionに従い、保存済みExperienceのEpisode… | - | - |
| [`doc/学習診断機能説明書.md`](../doc/学習診断機能説明書.md) | 学習診断（Training Value / Error Diagnosis）機能説明書 | Issue 169（親 36）の実装範囲を説明します。 | - | - |
| [`doc/提案メモ.md`](../doc/提案メモ.md) | (題名なし) | - | - | - |
| [`doc/操作実行機能説明書.md`](../doc/操作実行機能説明書.md) | 操作実行 | ActionExecutor は安全評価済み候補の実行境界を提供する。 | - | - |
| [`doc/根本目標.md`](../doc/根本目標.md) | 根本目標（最初に読む1ページ） | スローガン：このアプリは、世界で最も人間に近いゲームプレイヤーである賢者ミスクを作ることが目的です。 | - | - |
| [`doc/独立テストゲーム集.md`](../doc/独立テストゲーム集.md) | 独立テストゲーム集の境界と検証 | 汎用プレイヤーを多様な画面・入力方式で検証するため、634で既存ゲーム追加commit a1b7214ca97b4d188f389c0f0efbe876ff67b151の独立成果物を統合します。 | - | - |
| [`doc/画像解析機能説明書.md`](../doc/画像解析機能説明書.md) | 画像解析 | FrameAnalyzer はBGRAフレームを ScreenObservation へ変換する。 | - | - |
| [`doc/画面キャプチャ機能説明書.md`](../doc/画面キャプチャ機能説明書.md) | 画面キャプチャ | WindowsScreenCapture は選択したウィンドウをWindows Graphics Capture（WGC）で取得し、WGCを開始できない場合は既存のWin32/GDI経路へ切り替える。 | - | - |
| [`doc/知識ベース機能説明書.md`](../doc/知識ベース機能説明書.md) | 知識ベース | KnowledgeStore はゲーム単位の knowledge.json を管理する。 | - | - |
| [`doc/観測入力機能説明書.md`](../doc/観測入力機能説明書.md) | 観測入力 | ObservationSource はゲーム画面の取得方法を抽象化する。 | - | - |
| [`doc/設定永続化機能説明書.md`](../doc/設定永続化機能説明書.md) | 設定と履歴の永続化 | ConfigStore はProvider、モデル、Endpoint、人格、目的を config.json に保存する。 | - | - |
| [`doc/設計担当/台帳.md`](../doc/設計担当/台帳.md) | 設計担当の台帳 | 手順は設計担当の自律レビューループに従う。 | - | - |
| [`doc/評価指標機能説明書.md`](../doc/評価指標機能説明書.md) | 評価指標 | MetricsCalculator は実行履歴から総数、dry-run数、実行成功数、失敗数、操作別回数を集計する。 | - | - |
| [`doc/開発予定.md`](../doc/開発予定.md) | この文書について | AI_GamePlayerにて開発予定のものをまとめる AIは設計を軽く書いても良いが深い設計については各自機能説明書.mdを作成して記入すること 表はmdの表機能を利用し、図はmermaidを使用… | - | - |
