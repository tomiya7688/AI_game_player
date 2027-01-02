<!-- 自動生成: tools/generate_module_index.py。手で編集しない。 -->
# モジュール目次・責務表・依存図

ソースを探す前にここを読みます。責務は各クラス直前の構造化コメント「責務」（なければモジュールの説明）の1行目です。
依存先・依存元は`src/ai_game_player`内のimportだけを数え、「件数: 名前（最大5件）」の形で載せます。

責務コメントなし: 53件（読む前に、先に構造化コメントの追加を検討する）。

## 目次

| グループ | モジュール数 | 内容 |
|---|---|---|
| [applications](#group-pkg-applications) | 10 | `applications/` |
| [artifact_*](#group-pfx-artifact) | 6 | 直下の`artifact_`で始まるモジュール |
| [belief_*](#group-pfx-belief) | 7 | 直下の`belief_`で始まるモジュール |
| [campaign_*](#group-pfx-campaign) | 5 | 直下の`campaign_`で始まるモジュール |
| [challenger_*](#group-pfx-challenger) | 9 | 直下の`challenger_`で始まるモジュール |
| [decision_*](#group-pfx-decision) | 8 | 直下の`decision_`で始まるモジュール |
| [evaluation_*](#group-pfx-evaluation) | 8 | 直下の`evaluation_`で始まるモジュール |
| [external_*](#group-pfx-external) | 4 | 直下の`external_`で始まるモジュール |
| [frame_*](#group-pfx-frame) | 6 | 直下の`frame_`で始まるモジュール |
| [game_*](#group-pfx-game) | 5 | 直下の`game_`で始まるモジュール |
| [hook_*](#group-pfx-hook) | 4 | 直下の`hook_`で始まるモジュール |
| [inference_*](#group-pfx-inference) | 5 | 直下の`inference_`で始まるモジュール |
| [knowledge_*](#group-pfx-knowledge) | 14 | 直下の`knowledge_`で始まるモジュール |
| [light_*](#group-pfx-light) | 6 | 直下の`light_`で始まるモジュール |
| [outcome_*](#group-pfx-outcome) | 5 | 直下の`outcome_`で始まるモジュール |
| [planner_*](#group-pfx-planner) | 4 | 直下の`planner_`で始まるモジュール |
| [planning_*](#group-pfx-planning) | 20 | 直下の`planning_`で始まるモジュール |
| [provider_*](#group-pfx-provider) | 6 | 直下の`provider_`で始まるモジュール |
| [retention_*](#group-pfx-retention) | 6 | 直下の`retention_`で始まるモジュール |
| [runtime](#group-pkg-runtime) | 13 | `runtime/` |
| [runtime_*](#group-pfx-runtime) | 8 | 直下の`runtime_`で始まるモジュール |
| [screen_*](#group-pfx-screen) | 4 | 直下の`screen_`で始まるモジュール |
| [spd_*](#group-pfx-spd) | 30 | 直下の`spd_`で始まるモジュール |
| [ui](#group-pkg-ui) | 5 | `ui/` |
| [(その他の直下)](#group-misc-top) | 162 | 接頭辞で束ねられない直下のモジュール |

## 最初に読む場所（依存元が多いモジュール）

| モジュール | 依存元の数 | 責務 |
|---|---|---|
| [`ai_game_player.models`](../src/ai_game_player/models.py) | 72 | 判断元が選んだ操作、その理由、回答が基づいた画面状態を実行前検証へ渡す |
| [`ai_game_player.knowledge_scope`](../src/ai_game_player/knowledge_scope.py) | 34 | 自由文やパスを含まない有界の不透明識別子だけを受理する |
| [`ai_game_player.atomic_json`](../src/ai_game_player/atomic_json.py) | 21 | JSON内容を一時ファイルへ準備し、呼出側の確定時に置換する |
| [`ai_game_player.screen_capture`](../src/ai_game_player/screen_capture.py) | 21 | BGRA画素、取得時刻、screen/window mapping、適用済みROI変換を保持する |
| [`ai_game_player.belief_contract`](../src/ai_game_player/belief_contract.py) | 20 | 確率と比較score、確率が分からない状態を区別する |
| [`ai_game_player.decision_context`](../src/ai_game_player/decision_context.py) | 20 | DecisionTraceStoreがメモリに保持する直近trace件数の上限 |
| [`ai_game_player.experience`](../src/ai_game_player/experience.py) | 19 | (責務コメントなし) |
| [`ai_game_player.planning_outcome`](../src/ai_game_player/planning_outcome.py) | 18 | 操作選択、再観測、保留、追加判断要求を共通の語彙で表す |
| [`ai_game_player.belief_validation`](../src/ai_game_player/belief_validation.py) | 17 | 自由文・パスを含まない有界の参照IDを検証する |
| [`ai_game_player.bounded_file`](../src/ai_game_player/bounded_file.py) | 17 | 非通常ファイルや途中の差し替えを検査し、上限付きbytesだけを読む |
| [`ai_game_player.decision_withheld`](../src/ai_game_player/decision_withheld.py) | 14 | 入力を提案しなかった判断をSessionへ伝える |
| [`ai_game_player.run_control`](../src/ai_game_player/run_control.py) | 14 | 停止または再開で失効した実行を表す |
| [`ai_game_player.runtime`](../src/ai_game_player/runtime/__init__.py) | 14 | (責務コメントなし) |
| [`ai_game_player.decision_provider_contract`](../src/ai_game_player/decision_provider_contract.py) | 13 | 非LLMを含む型付きcandidate Decision Providerの契約と境界検証。 |
| [`ai_game_player.outcome`](../src/ai_game_player/outcome.py) | 13 | (責務コメントなし) |

## グループ間の依存図

```mermaid
flowchart LR
    group_pkg_applications["applications (10)"]
    group_pfx_artifact["artifact_* (6)"]
    group_pfx_belief["belief_* (7)"]
    group_pfx_campaign["campaign_* (5)"]
    group_pfx_challenger["challenger_* (9)"]
    group_pfx_decision["decision_* (8)"]
    group_pfx_evaluation["evaluation_* (8)"]
    group_pfx_external["external_* (4)"]
    group_pfx_frame["frame_* (6)"]
    group_pfx_game["game_* (5)"]
    group_pfx_hook["hook_* (4)"]
    group_pfx_inference["inference_* (5)"]
    group_pfx_knowledge["knowledge_* (14)"]
    group_pfx_light["light_* (6)"]
    group_pfx_outcome["outcome_* (5)"]
    group_pfx_planner["planner_* (4)"]
    group_pfx_planning["planning_* (20)"]
    group_pfx_provider["provider_* (6)"]
    group_pfx_retention["retention_* (6)"]
    group_pkg_runtime["runtime (13)"]
    group_pfx_runtime["runtime_* (8)"]
    group_pfx_screen["screen_* (4)"]
    group_pfx_spd["spd_* (30)"]
    group_pkg_ui["ui (5)"]
    group_misc_top["(その他の直下) (162)"]
    group_misc_top -->|6| group_pfx_artifact
    group_misc_top -->|8| group_pfx_belief
    group_misc_top -->|7| group_pfx_challenger
    group_misc_top -->|23| group_pfx_decision
    group_misc_top -->|3| group_pfx_evaluation
    group_misc_top -->|6| group_pfx_external
    group_misc_top -->|8| group_pfx_frame
    group_misc_top -->|2| group_pfx_game
    group_misc_top -->|6| group_pfx_hook
    group_misc_top -->|11| group_pfx_inference
    group_misc_top -->|20| group_pfx_knowledge
    group_misc_top -->|8| group_pfx_outcome
    group_misc_top -->|16| group_pfx_planning
    group_misc_top -->|1| group_pfx_provider
    group_misc_top -->|7| group_pfx_retention
    group_misc_top -->|6| group_pkg_runtime
    group_misc_top -->|12| group_pfx_runtime
    group_misc_top -->|14| group_pfx_screen
    group_misc_top -->|3| group_pfx_spd
    group_misc_top -->|4| group_pkg_ui
    group_pkg_applications -->|7| group_misc_top
    group_pkg_applications -->|1| group_pfx_decision
    group_pkg_applications -->|1| group_pfx_frame
    group_pkg_applications -->|1| group_pfx_screen
    group_pfx_artifact -->|11| group_misc_top
    group_pfx_artifact -->|10| group_pfx_retention
    group_pfx_belief -->|6| group_misc_top
    group_pfx_challenger -->|8| group_misc_top
    group_pfx_challenger -->|2| group_pfx_artifact
    group_pfx_challenger -->|2| group_pfx_knowledge
    group_pfx_decision -->|17| group_misc_top
    group_pfx_decision -->|2| group_pfx_knowledge
    group_pfx_decision -->|1| group_pfx_outcome
    group_pfx_decision -->|3| group_pfx_planning
    group_pfx_decision -->|1| group_pfx_runtime
    group_pfx_evaluation -->|1| group_misc_top
    group_pfx_evaluation -->|2| group_pfx_knowledge
    group_pfx_evaluation -->|3| group_pfx_outcome
    group_pfx_external -->|2| group_misc_top
    group_pfx_external -->|1| group_pfx_spd
    group_pfx_frame -->|9| group_misc_top
    group_pfx_frame -->|1| group_pfx_decision
    group_pfx_frame -->|2| group_pfx_inference
    group_pfx_frame -->|3| group_pfx_screen
    group_pfx_game -->|8| group_misc_top
    group_pfx_game -->|1| group_pfx_decision
    group_pfx_game -->|1| group_pfx_outcome
    group_pfx_game -->|2| group_pfx_screen
    group_pfx_hook -->|5| group_misc_top
    group_pfx_inference -->|5| group_pfx_decision
    group_pfx_knowledge -->|18| group_misc_top
    group_pfx_knowledge -->|2| group_pfx_artifact
    group_pfx_knowledge -->|4| group_pfx_decision
    group_pfx_light -->|21| group_misc_top
    group_pfx_light -->|1| group_pfx_artifact
    group_pfx_light -->|1| group_pfx_challenger
    group_pfx_light -->|1| group_pfx_decision
    group_pfx_light -->|16| group_pfx_knowledge
    group_pfx_light -->|5| group_pfx_runtime
    group_pfx_outcome -->|5| group_misc_top
    group_pfx_outcome -->|1| group_pfx_evaluation
    group_pfx_planner -->|11| group_misc_top
    group_pfx_planner -->|6| group_pfx_belief
    group_pfx_planner -->|5| group_pfx_decision
    group_pfx_planner -->|2| group_pfx_game
    group_pfx_planner -->|14| group_pfx_planning
    group_pfx_planning -->|5| group_misc_top
    group_pfx_planning -->|24| group_pfx_belief
    group_pfx_planning -->|1| group_pfx_decision
    group_pfx_planning -->|2| group_pfx_evaluation
    group_pfx_planning -->|2| group_pfx_game
    group_pfx_planning -->|1| group_pfx_planner
    group_pfx_provider -->|4| group_misc_top
    group_pfx_provider -->|1| group_pfx_decision
    group_pfx_provider -->|1| group_pfx_outcome
    group_pfx_retention -->|4| group_misc_top
    group_pfx_retention -->|3| group_pfx_artifact
    group_pkg_runtime -->|25| group_misc_top
    group_pkg_runtime -->|4| group_pfx_artifact
    group_pkg_runtime -->|2| group_pfx_decision
    group_pkg_runtime -->|2| group_pfx_evaluation
    group_pkg_runtime -->|2| group_pfx_frame
    group_pkg_runtime -->|1| group_pfx_knowledge
    group_pkg_runtime -->|3| group_pfx_light
    group_pkg_runtime -->|1| group_pfx_outcome
    group_pkg_runtime -->|2| group_pfx_provider
    group_pkg_runtime -->|5| group_pfx_retention
    group_pkg_runtime -->|11| group_pfx_runtime
    group_pkg_runtime -->|1| group_pfx_screen
    group_pfx_runtime -->|8| group_misc_top
    group_pfx_runtime -->|1| group_pfx_decision
    group_pfx_runtime -->|7| group_pfx_evaluation
    group_pfx_runtime -->|2| group_pfx_knowledge
    group_pfx_runtime -->|5| group_pkg_runtime
    group_pfx_screen -->|10| group_misc_top
    group_pfx_screen -->|1| group_pkg_runtime
    group_pfx_screen -->|1| group_pfx_runtime
    group_pfx_spd -->|11| group_misc_top
    group_pfx_spd -->|1| group_pkg_runtime
    group_pfx_spd -->|1| group_pfx_runtime
    group_pkg_ui -->|5| group_misc_top
```

<a id="group-pkg-applications"></a>
## applications

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`applications.quality`](../src/ai_game_player/applications/quality/__init__.py) | - | (責務コメントなし) | - | 4: `applications.quality.data.quality_commander`, `applications.quality.data.quality_messenger`, `applications.quality.process.quality_commander`, `applications.quality.process.quality_messenger` |
| [`applications.quality.data`](../src/ai_game_player/applications/quality/data/__init__.py) | - | (責務コメントなし) | - | 3: `applications.quality.data.quality_commander`, `applications.quality.data.quality_messenger`, `applications.quality.process.quality_messenger` |
| [`applications.quality.data.quality_commander`](../src/ai_game_player/applications/quality/data/quality_commander.py) | - | (責務コメントなし) | 4: `applications`, `applications.quality`, `applications.quality.data`, `applications.quality.data.report_processing` | 1: `applications.quality.data.quality_messenger` |
| [`applications.quality.data.quality_messenger`](../src/ai_game_player/applications/quality/data/quality_messenger.py) | - | (責務コメントなし) | 4: `applications`, `applications.quality`, `applications.quality.data`, `applications.quality.data.quality_commander` | 1: `applications.quality.process.quality_messenger` |
| [`applications.quality.data.report_processing`](../src/ai_game_player/applications/quality/data/report_processing.py) | - | (責務コメントなし) | - | 1: `applications.quality.data.quality_commander` |
| [`applications.quality.process`](../src/ai_game_player/applications/quality/process/__init__.py) | - | (責務コメントなし) | - | 1: `applications.quality.process.quality_commander` |
| [`applications.quality.process.bug_processing`](../src/ai_game_player/applications/quality/process/bug_processing.py) | - | (責務コメントなし) | - | 1: `applications.quality.process.quality_commander` |
| [`applications.quality.process.performance_processing`](../src/ai_game_player/applications/quality/process/performance_processing.py) | - | (責務コメントなし) | 6: `candidate_merger`, `decision_context`, `frame_analyzer`, `models`, `safety_guard` 他1 | 1: `applications.quality.process.quality_commander` |
| [`applications.quality.process.quality_commander`](../src/ai_game_player/applications/quality/process/quality_commander.py) | - | (責務コメントなし) | 6: `applications`, `applications.quality`, `applications.quality.process`, `applications.quality.process.bug_processing`, `applications.quality.process.performance_processing` 他1 | - |
| [`applications.quality.process.quality_messenger`](../src/ai_game_player/applications/quality/process/quality_messenger.py) | - | (責務コメントなし) | 4: `applications`, `applications.quality`, `applications.quality.data`, `applications.quality.data.quality_messenger` | 1: `applications.quality.process.quality_commander` |

<a id="group-pfx-artifact"></a>
## artifact_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`artifact_admission`](../src/ai_game_player/artifact_admission.py) | `ArtifactAdmissionError`, `ArtifactAdmissionRequest`, `AdmissionTraceEvent` | put以降の失敗を、補償結果付きで呼出側へ通知する（silent successにしない） | 6: `admission_pending_store`, `artifact_store`, `experience`, `retention_collector`, `retention_index` 他1 | 3: `orphan_reconciler`, `runtime.retention_adapter`, `runtime.session_composition` |
| [`artifact_intake`](../src/ai_game_player/artifact_intake.py) | `IntakeError`, `IntakeManifest`, `ArtifactIntake` | 外部Artifactを未信頼の隔離領域へ受け入れ、承認済みのものだけをruntimeへ返す（Issue #271）。 | 4: `artifact_scanner`, `atomic_json`, `bounded_file`, `retention_root_lock` | - |
| [`artifact_quarantine`](../src/ai_game_player/artifact_quarantine.py) | `QuarantineRecordError`, `QuarantineRecord`, `ArtifactQuarantine` | 契約外の値を持つrecordを生成時点で拒否する | 5: `atomic_json`, `bounded_file`, `retention_collector`, `retention_index`, `retention_root_lock` | 2: `orphan_reconciler`, `retention_collector` |
| [`artifact_scanner`](../src/ai_game_player/artifact_scanner.py) | `ScanLimits`, `ArtifactDeclaration`, `Finding` | 外部Artifactを展開・実行せずに静的検査し、版つきのscan reportを返す（Issue #272）。 | 1: `bounded_file` | 1: `artifact_intake` |
| [`artifact_store`](../src/ai_game_player/artifact_store.py) | `ArtifactIntegrityError`, `ArtifactMetadata`, `IntegrityIssue` | 既存Store契約を壊さず容量上限・型照合の読込能力を追加する | 2: `bounded_file`, `experience` | 12: `artifact_admission`, `challenger_evaluation`, `challenger_update`, `experience_reader`, `improvement_path` 他7 |
| [`artifact_trash`](../src/ai_game_player/artifact_trash.py) | `TrashIntentError`, `TrashIntent`, `TrashSweepReport` | trash intent recordが契約外で、安全に判断できないことを通知する | 5: `atomic_json`, `bounded_file`, `retention_collector`, `retention_index`, `retention_root_lock` | 2: `orphan_reconciler`, `retention_collector` |

<a id="group-pfx-belief"></a>
## belief_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`belief_candidate_store`](../src/ai_game_player/belief_candidate_store.py) | `BeliefStoreError`, `BeliefStorePolicy`, `BeliefCandidateStore` | 旧Snapshotを変更せず更新を拒否した理由を固定codeで伝える | 4: `belief_contract`, `belief_snapshot`, `belief_validation`, `world_state_hypothesis` | 2: `belief_estimator`, `planner_2048_observation` |
| [`belief_contract`](../src/ai_game_player/belief_contract.py) | `BeliefWeightKind`, `BeliefEvidenceKind`, `BeliefContext` | 確率と比較score、確率が分からない状態を区別する | 1: `belief_validation` | 20: `belief_candidate_store`, `belief_estimator`, `belief_likelihood`, `belief_prediction`, `belief_snapshot` 他15 |
| [`belief_estimator`](../src/ai_game_player/belief_estimator.py) | `BeliefEstimateResult`, `BayesianBeliefEstimator` | 更新した仮説か、採用しない理由を既存判断へ返す | 8: `belief_candidate_store`, `belief_contract`, `belief_likelihood`, `belief_prediction`, `belief_snapshot` 他3 | - |
| [`belief_likelihood`](../src/ai_game_player/belief_likelihood.py) | `BeliefActionRef`, `BeliefLikelihoodBatch`, `BeliefEstimatorPolicy` | 実行元が確認した直前操作と仮説の世代を照合する | 2: `belief_contract`, `belief_validation` | 4: `belief_estimator`, `belief_prediction`, `planner_provider`, `planning_reobservation` |
| [`belief_prediction`](../src/ai_game_player/belief_prediction.py) | - | 確定操作とchanceを分離して排他経路の確率だけを合算する | 5: `belief_contract`, `belief_likelihood`, `belief_snapshot`, `transition_model`, `world_state_hypothesis` | 1: `belief_estimator` |
| [`belief_snapshot`](../src/ai_game_player/belief_snapshot.py) | `BeliefDiagnostics`, `BeliefSnapshot` | 更新コストと切詰め・相関の件数を有界metadataへ固定する | 3: `belief_contract`, `belief_validation`, `world_state_hypothesis` | 11: `belief_candidate_store`, `belief_estimator`, `belief_prediction`, `bounded_planner`, `planner_2048_observation` 他6 |
| [`belief_validation`](../src/ai_game_player/belief_validation.py) | - | 自由文・パスを含まない有界の参照IDを検証する | - | 17: `belief_candidate_store`, `belief_contract`, `belief_estimator`, `belief_likelihood`, `belief_snapshot` 他12 |

<a id="group-pfx-campaign"></a>
## campaign_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`campaign_artifacts`](../src/ai_game_player/campaign_artifacts.py) | - | campaign eventを1行のUTF-8 JSONLとして追記する | 1: `campaign_contract` | 3: `campaign_execution`, `campaign_loop`, `campaign_runner` |
| [`campaign_contract`](../src/ai_game_player/campaign_contract.py) | `CampaignState`, `CampaignActionResult`, `CampaignConfig` | 1回のscreen observationから得た状態照合値、終了状態、score、最大tileを保持する | - | 4: `campaign_artifacts`, `campaign_execution`, `campaign_loop`, `campaign_runner` |
| [`campaign_execution`](../src/ai_game_player/campaign_execution.py) | `CampaignRunner` | Level固有episodeをdeadlineまで実行しfailure分類とJSON artifactsを生成する | 3: `campaign_artifacts`, `campaign_contract`, `campaign_loop` | 1: `campaign_runner` |
| [`campaign_loop`](../src/ai_game_player/campaign_loop.py) | `CampaignProgress`, `CampaignLoop` | 1回のcampaignで変化するepisode、状態、action、停止、metricを集約する | 2: `campaign_artifacts`, `campaign_contract` | 1: `campaign_execution` |
| [`campaign_runner`](../src/ai_game_player/campaign_runner.py) | - | Public imports for the reusable campaign contract and deadline runner. | 3: `campaign_artifacts`, `campaign_contract`, `campaign_execution` | - |

<a id="group-pfx-challenger"></a>
## challenger_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`challenger_evaluation`](../src/ai_game_player/challenger_evaluation.py) | - | parameterで較正した信号が閾値以上なら採用(True)と判定する | 4: `artifact_store`, `challenger_evaluation_models`, `challenger_promotion_models`, `challenger_update_models` | 2: `challenger_prototype_evaluator`, `improvement_path` |
| [`challenger_evaluation_models`](../src/ai_game_player/challenger_evaluation_models.py) | `PredictionInput`, `EvaluationError`, `EvaluationCase` | 採点関数(predictor)に渡す予測用の入力。正解ラベル(outcome/label_status等)を含めず、予測と正解を分ける | 1: `training_diagnosis_models` | 4: `challenger_evaluation`, `challenger_prototype_evaluator`, `challenger_search`, `improvement_path` |
| [`challenger_promotion`](../src/ai_game_player/challenger_promotion.py) | `ChampionRegistry`, `_StateSession` | component×scopeごとのChampion pointer・rollback履歴・監査を1ファイルで所有し、採否とrollbackを原子的に確定する | 6: `atomic_json`, `bounded_file`, `challenger_promotion_models`, `challenger_update_models`, `cross_process_lock` 他1 | 2: `improvement_path`, `light_session` |
| [`challenger_promotion_models`](../src/ai_game_player/challenger_promotion_models.py) | `PromotionError`, `PromotionCriteria`, `CandidateEvaluation` | Gateの入力・状態・保存内容が契約に反することを機械可読な理由付きで伝える | - | 4: `challenger_evaluation`, `challenger_promotion`, `challenger_prototype_evaluator`, `improvement_path` |
| [`challenger_prototype_evaluator`](../src/ai_game_player/challenger_prototype_evaluator.py) | `PrototypeEvaluator` | #900 prototype戦略の専用Evaluator。負例prototypeの参照を採点へ反映し、prototypeだけ違う候補を改善0と測らない。 | 4: `challenger_evaluation`, `challenger_evaluation_models`, `challenger_promotion_models`, `challenger_update_models` | - |
| [`challenger_search`](../src/ai_game_player/challenger_search.py) | `SearchPlan`, `SearchCandidate`, `SearchResult` | #427 Championの周辺を、小さい更新量から有界に探索する純粋なController。 | 2: `challenger_evaluation_models`, `challenger_update_policy` | 1: `adaptation_aggressiveness` |
| [`challenger_update`](../src/ai_game_player/challenger_update.py) | - | 診断報告のcandidate targetから型付き更新提案を作り、仮説targetを観測要求へ分ける | 5: `artifact_store`, `challenger_update_models`, `challenger_update_policy`, `learning_dataset`, `training_diagnosis_models` | 1: `improvement_path` |
| [`challenger_update_models`](../src/ai_game_player/challenger_update_models.py) | `ChallengerUpdateError`, `Prototype`, `ComponentParameters` | 更新提案・Challenger生成・読込の拒否を固定codeで伝える | 4: `challenger_update_policy`, `knowledge_scope`, `learning_dataset`, `training_diagnosis_models` | 4: `challenger_evaluation`, `challenger_promotion`, `challenger_prototype_evaluator`, `challenger_update` |
| [`challenger_update_policy`](../src/ai_game_player/challenger_update_policy.py) | `ChallengerUpdatePolicy` | 更新提案のstrategy選択・更新量・件数上限を一つの指紋へ固定する | - | 4: `challenger_search`, `challenger_update`, `challenger_update_models`, `improvement_path` |

<a id="group-pfx-decision"></a>
## decision_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`decision_context`](../src/ai_game_player/decision_context.py) | `EvaluatorEvidence`, `KnowledgeEvidence`, `CandidateDecisionContext` | DecisionTraceStoreがメモリに保持する直近trace件数の上限 | 12: `atomic_json`, `decision_withheld`, `deferred_trace_append`, `evaluator`, `execution_receipt` 他7 | 20: `applications.quality.process.performance_processing`, `baseline_provider`, `decision_provider_adapter`, `decision_provider_contract`, `decision_sampling` 他15 |
| [`decision_orchestrator`](../src/ai_game_player/decision_orchestrator.py) | `DecisionOrchestrator` | 非操作結果を保ちながら、有限回だけ実Sourceへ再取得を依頼する | 5: `action_executor`, `decision_withheld`, `models`, `observation_freshness`, `planning_outcome` | 1: `runtime.session_composition` |
| [`decision_provider_adapter`](../src/ai_game_player/decision_provider_adapter.py) | `DecisionProviderAdapter` | 型付きDecision Providerを既存GamePlayerEngineのprovider引数へ接続する参照Adapter。 | 7: `decision_context`, `decision_provider_contract`, `decision_withheld`, `event_journal`, `models` 他2 | - |
| [`decision_provider_contract`](../src/ai_game_player/decision_provider_contract.py) | `ProviderKind`, `InputModality`, `DecisionCapability` | 非LLMを含む型付きcandidate Decision Providerの契約と境界検証。 | 2: `decision_context`, `models` | 13: `decision_provider_adapter`, `frame_ref_adapter`, `inference_capability_v2`, `inference_resource`, `inference_result_v2` 他8 |
| [`decision_reliability`](../src/ai_game_player/decision_reliability.py) | `ReliabilityStatus`, `ReliabilityEvidence`, `ReliabilityResult` | 候補選択の検査結果を、後続処理が実行・確認・拒否のどれに扱うかを4段階で示す | 1: `models` | 5: `decision_sampling`, `decision_verifier`, `evidence_plan`, `knowledge_evaluation`, `reasoner_cascade` |
| [`decision_sampling`](../src/ai_game_player/decision_sampling.py) | `SampleVerifier`, `SampleOutcome`, `StopReason` | 同一Decision snapshotに対する判断を上限つきで複数回取得し、#43 Verifierで検査する。 | 3: `decision_context`, `decision_reliability`, `models` | - |
| [`decision_verifier`](../src/ai_game_player/decision_verifier.py) | `DecisionVerifier` | 判断元の選択が現在の画面で許可された候補に基づくか、実行規則だけで照合する | 3: `decision_context`, `decision_reliability`, `models` | 3: `engine`, `knowledge_evaluation`, `pipeline` |
| [`decision_withheld`](../src/ai_game_player/decision_withheld.py) | `DecisionDisposition`, `DecisionWithheld` | 入力を提案しなかった判断をSessionへ伝える | 1: `planning_outcome` | 14: `app`, `baseline_provider`, `decision_context`, `decision_orchestrator`, `decision_provider_adapter` 他9 |

<a id="group-pfx-evaluation"></a>
## evaluation_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`evaluation_axis_registry`](../src/ai_game_player/evaluation_axis_registry.py) | `AxisKind`, `EvaluationAxisSpecV2`, `ProducerSpec` | 評価軸のレジストリ v2 を定義します。 | 2: `evaluation_primitives`, `evaluation_signals` | 1: `evaluation_expression` |
| [`evaluation_expression`](../src/ai_game_player/evaluation_expression.py) | `ValueType`, `EvaluationKind`, `Reason` | 汎用評価の型付き式（DSL）を検証して評価します。 | 2: `evaluation_axis_registry`, `evaluation_signals` | - |
| [`evaluation_prediction`](../src/ai_game_player/evaluation_prediction.py) | `AxisPrediction`, `CandidatePrediction`, `EvaluationPredictionBatch` | 観測済みと主張しない一軸の数値仮説と出所を保持する | 3: `evaluation_primitives`, `knowledge_scope`, `models` | 4: `evaluation_vector`, `outcome_surprise`, `runtime.session_composition`, `runtime_evaluation_adapter` |
| [`evaluation_primitives`](../src/ai_game_player/evaluation_primitives.py) | `EvaluationAxis`, `EvaluationResult`, `PrimitiveEvaluator` | (責務コメントなし) | 2: `outcome`, `outcome_models` | 5: `evaluation_axis_registry`, `evaluation_prediction`, `evaluation_profile`, `evaluation_vector`, `runtime_evaluation_projection` |
| [`evaluation_profile`](../src/ai_game_player/evaluation_profile.py) | `EvaluationProfile` | 価値基準とその適用範囲をimmutableに保持する | 2: `evaluation_primitives`, `knowledge_scope` | 4: `evaluation_vector`, `runtime.session_composition`, `runtime_evaluation_adapter`, `runtime_evaluation_projection` |
| [`evaluation_quality`](../src/ai_game_player/evaluation_quality.py) | `NumericQuality` | 観測/候補の意味を外側に保ったまま有限の品質と不確かさを渡す | - | 5: `evaluation_vector`, `expectimax_search`, `planning_2048`, `planning_contract`, `runtime_evaluation_projection` |
| [`evaluation_signals`](../src/ai_game_player/evaluation_signals.py) | `SignalKind`, `Availability`, `ConfidenceKind` | 汎用評価の信号 v2 の契約を定義します。 | - | 4: `evaluation_axis_registry`, `evaluation_expression`, `world_model_hypotheses`, `world_model_hypothesis_types` |
| [`evaluation_vector`](../src/ai_game_player/evaluation_vector.py) | - | typed数値根拠だけを既存6軸と不確かさ付き品質へ変換する | 5: `evaluation_prediction`, `evaluation_primitives`, `evaluation_profile`, `evaluation_quality`, `outcome` | 2: `runtime_evaluation_adapter`, `runtime_evaluation_projection` |

<a id="group-pfx-external"></a>
## external_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`external_agent_registration`](../src/ai_game_player/external_agent_registration.py) | `TransportKind`, `DeploymentKind`, `AuthKind` | 外部Agentの登録・Permission・Requestの契約と、実行前の検問（admission）。 | 2: `data_class_policy`, `external_agent_runner` | 4: `bazaarlink_provider`, `claude_cli_registration`, `external_app_profile`, `judge_fallback` |
| [`external_agent_runner`](../src/ai_game_player/external_agent_runner.py) | `RunnerPolicy`, `RunnerRequest`, `RunnerResult` | 外部CLI（Claude CLI・Codex CLIなど）を1回だけ安全に起動し、JSONの結果を受け取る部品。 | 1: `spd_host_process` | 5: `bazaarlink_settings`, `claude_cli_registration`, `external_agent_registration`, `external_app_profile`, `reasoner_profile` |
| [`external_app_preflight`](../src/ai_game_player/external_app_preflight.py) | `PreflightStatus`, `PreflightObservation`, `PreflightResult` | External App Profileのpreflight（実機に触れない事前判定）。 | 2: `data_class_policy`, `external_app_profile` | - |
| [`external_app_profile`](../src/ai_game_player/external_app_profile.py) | `ProfileError`, `StepKind`, `AppIdentity` | 版つきExternal App Profile（Step・Window Identity・Selector・Permission）の型と検証。 | 2: `external_agent_registration`, `external_agent_runner` | 1: `external_app_preflight` |

<a id="group-pfx-frame"></a>
## frame_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`frame_analyzer`](../src/ai_game_player/frame_analyzer.py) | `FrameAnalyzer` | ROI-local検出矩形を選択windowまたはscreenの候補座標へ移す | 7: `bright_region_detector`, `capture_geometry`, `capture_region`, `frame_preprocessor`, `models` 他2 | 4: `applications.quality.process.performance_processing`, `captured_source`, `observation_service`, `perception_stage` |
| [`frame_preprocessor`](../src/ai_game_player/frame_preprocessor.py) | `FramePrimitiveBatch`, `FramePreprocessor`, `PythonFramePreprocessor` | Batch contracts and the dependency-free Python frame preprocessing path. | 4: `bright_region_detector`, `models`, `perceptual_hasher`, `screen_capture` | 3: `frame_analyzer`, `runtime.frame_preprocess_selection`, `runtime.native` |
| [`frame_ref_adapter`](../src/ai_game_player/frame_ref_adapter.py) | `FrameRefBackend`, `LiveFrameSource`, `FrameLease` | 同じFrameを再captureせずに共有する、不変のFrame参照Adapter（Issue #571）。 | 5: `decision_provider_contract`, `frame_stream`, `inference_resource`, `inference_task_v2`, `local_handle_store` | - |
| [`frame_stream`](../src/ai_game_player/frame_stream.py) | `FrameCapture`, `FrameDeliveryMode`, `FramePacket` | 1枚の画面Frameを取得するcapture backend契約を定義する | 1: `screen_capture` | 6: `captured_source`, `frame_ref_adapter`, `frame_subscriber`, `frame_window`, `shared_frame_producer` 他1 |
| [`frame_subscriber`](../src/ai_game_player/frame_subscriber.py) | `FrameSubscriber` | 1 consumer分のbounded frame queueと破棄数を保持する | 1: `frame_stream` | 2: `frame_window`, `shared_frame_producer` |
| [`frame_window`](../src/ai_game_player/frame_window.py) | `FrameWindowStatus`, `FrameWindowScope`, `FrameWindow` | Collect a fresh, bounded window of frames already published by the shared producer. | 2: `frame_stream`, `frame_subscriber` | 1: `temporal_element_fusion` |

<a id="group-pfx-game"></a>
## game_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`game_2048_adapter`](../src/ai_game_player/game_2048_adapter.py) | `ReferenceGame2048Adapter` | Observationと対応するraw frameから2048 stateと確信度条件を通過したArrow key候補を生成する | 4: `capture_region`, `game_2048_board`, `models`, `screen_capture` | - |
| [`game_2048_board`](../src/ai_game_player/game_2048_board.py) | `BoardRegion`, `BoardRecognition`, `Game2048BoardRecognizer` | 縦方向に並ぶ盤面色の帯を、短い検出欠落だけを橋渡ししてgroupへ分ける | 1: `screen_capture` | 1: `game_2048_adapter` |
| [`game_2048_state`](../src/ai_game_player/game_2048_state.py) | `Game2048State` | 画面由来の盤面仮説または予測盤面を、外部から変更できない値として保持する | - | 3: `game_2048_transition`, `planner_2048_observation`, `planning_2048` |
| [`game_2048_transition`](../src/ai_game_player/game_2048_transition.py) | `ReferenceGame2048TransitionModel` | 2048の盤面仮説を純粋な仮想操作と確率spawnで展開する | 2: `game_2048_state`, `transition_model` | 2: `planner_factory`, `planning_2048` |
| [`game_session`](../src/ai_game_player/game_session.py) | `SessionRuntime`, `SessionScheduler`, `SessionStatus` | GameSessionControllerが操作するPipelineとsession-scoped Providerの公開契約 | 7: `action_cadence`, `action_executor`, `decision_withheld`, `loop_guard`, `models` 他2 | 2: `app`, `application_workflow` |

<a id="group-pfx-hook"></a>
## hook_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`hook_dispatch_result`](../src/ai_game_player/hook_dispatch_result.py) | `HookExecutionRecord`, `HookDispatchResult` | 1つのHookを1回呼んだ結果を、payloadを含まない監査用の値として保持する | 1: `stage_envelope` | 2: `hook_runtime`, `perception_hook_boundary` |
| [`hook_envelope`](../src/ai_game_player/hook_envelope.py) | - | 入力Envelopeから、Hook出力として必要なprovenanceを付けた新しい検証済みEnvelopeを作る | 2: `hook_registration`, `stage_envelope` | - |
| [`hook_registration`](../src/ai_game_player/hook_registration.py) | `HookMode`, `HookFailurePolicy`, `HookRegistration` | Hookがstage境界のEnvelopeへ行える操作の種類を列挙する | 1: `stage_envelope` | 5: `hook_envelope`, `hook_runtime`, `perception_hook_boundary`, `plugin_capability_manifest`, `plugin_capability_policy` |
| [`hook_runtime`](../src/ai_game_player/hook_runtime.py) | `HookAccessPolicy`, `_HookContractViolation`, `_HookCapabilityDenied` | Hookの登録・入力・出力を権限の宣言と照合する判定の形を定める（#152 PluginCapabilityPolicyが実装する） | 4: `hook_dispatch_result`, `hook_registration`, `stage_envelope`, `stage_envelope_codec` | 2: `perception_hook_boundary`, `pipeline` |

<a id="group-pfx-inference"></a>
## inference_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`inference_capability_v2`](../src/ai_game_player/inference_capability_v2.py) | `CapabilityLocation`, `InferenceCapabilityV2`, `InferenceContextV2` | InferenceTask v2のCapability Discoveryと送信前・受信後の境界検査（Issue #523）。 | 3: `decision_provider_contract`, `inference_result_v2`, `inference_task_v2` | 2: `reasoner_profile`, `reasoner_tier` |
| [`inference_resource`](../src/ai_game_player/inference_resource.py) | `ResourceKind`, `ResourceDescriptor` | 大きい資源の詳しい記述と、上限つきのfail closedな検査（Issue #448）。 | 2: `decision_provider_contract`, `inference_task_v2` | 4: `frame_ref_adapter`, `local_handle_store`, `remote_resource_transfer`, `resource_envelope` |
| [`inference_result_v2`](../src/ai_game_player/inference_result_v2.py) | `MetricHint`, `ResultMeta`, `ClassificationResult` | InferenceTask v2の型付き結果（Result）と要求との束縛の検査（Issue #522）。 | 2: `decision_provider_contract`, `inference_task_v2` | 2: `inference_capability_v2`, `inference_v1_bridge` |
| [`inference_task_v2`](../src/ai_game_player/inference_task_v2.py) | `TaskKind`, `OutputKind`, `InputKind` | InferenceTask v2の要求（Request）と版付きschemaの検査（Issue #522）。 | 1: `decision_provider_contract` | 11: `frame_ref_adapter`, `inference_capability_v2`, `inference_resource`, `inference_result_v2`, `inference_v1_bridge` 他6 |
| [`inference_v1_bridge`](../src/ai_game_player/inference_v1_bridge.py) | `V1RequestEnvelope` | Provider API v1と#525の判断契約を、InferenceTask v2へ変換する（Issue #447・#524）。 | 3: `decision_provider_contract`, `inference_result_v2`, `inference_task_v2` | - |

<a id="group-pfx-knowledge"></a>
## knowledge_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`knowledge`](../src/ai_game_player/knowledge.py) | `KnowledgeStore` | ゲーム知識項目をJSON配列で永続化し検索する | 1: `atomic_json` | 2: `decision_context`, `engine` |
| [`knowledge_builder`](../src/ai_game_player/knowledge_builder.py) | `KnowledgeBuildResult`, `KnowledgeBuilder` | 更新候補と、入力を採用・重複排除・無視した件数を呼出側へ返す | 6: `experience`, `knowledge_builder_policy`, `knowledge_scope`, `knowledge_snapshot`, `knowledge_update_sample` 他1 | 2: `knowledge_promotion`, `light_adaptation` |
| [`knowledge_builder_policy`](../src/ai_game_player/knowledge_builder_policy.py) | `KnowledgeBuilderPolicy` | 一件の経験と一回の更新がKnowledgeを過大に変更しない上限を保持する | 1: `knowledge_scope` | 4: `knowledge_builder`, `knowledge_promotion`, `knowledge_update_statistics`, `light_adaptation` |
| [`knowledge_evaluation`](../src/ai_game_player/knowledge_evaluation.py) | `KnowledgeEvaluationCase`, `KnowledgeEvaluationReport`, `KnowledgeEvaluationRunner` | 根拠付きの同一観測・許可候補・操作成果を対照評価へ渡す | 7: `baseline_provider`, `decision_context`, `decision_reliability`, `decision_verifier`, `knowledge_scope` 他2 | 2: `knowledge_promotion`, `knowledge_promotion_policy` |
| [`knowledge_feature_adapter`](../src/ai_game_player/knowledge_feature_adapter.py) | `KnowledgeFeatureAdapter` | この判断だけに対応する静的fallbackの初期値を作る | 8: `candidate_category`, `decision_context`, `knowledge_projection`, `knowledge_scope`, `knowledge_snapshot` 他3 | 3: `engine`, `light_adaptation`, `pipeline` |
| [`knowledge_light_validation`](../src/ai_game_player/knowledge_light_validation.py) | `KnowledgeLightValidationPolicy`, `PreparedKnowledgePublication` | 再構築に必要な数値canonical根拠を自由文・秘密なしで保持する | 3: `experience`, `knowledge_snapshot`, `knowledge_update_sample` | 3: `knowledge_promotion`, `light_adaptation`, `light_pending_store` |
| [`knowledge_projection`](../src/ai_game_player/knowledge_projection.py) | `KnowledgeProjection` | Traceや次の処理へ投影の独立した写しを渡す | - | 3: `decision_context`, `knowledge_feature_adapter`, `live_unknownness` |
| [`knowledge_promotion`](../src/ai_game_player/knowledge_promotion.py) | `KnowledgePromotionResult`, `KnowledgePromotionGate` | 昇格・却下・復元の結論と確定した世代を返す | 12: `artifact_store`, `atomic_json`, `bounded_file`, `cross_process_lock`, `experience` 他7 | 1: `light_adaptation` |
| [`knowledge_promotion_policy`](../src/ai_game_player/knowledge_promotion_policy.py) | `KnowledgePromotionPolicy` | 知識の小標本・悪化・資源超過を昇格前に拒否する | 2: `knowledge_evaluation`, `knowledge_snapshot` | 1: `knowledge_promotion` |
| [`knowledge_scope`](../src/ai_game_player/knowledge_scope.py) | `KnowledgeScope` | 自由文やパスを含まない有界の不透明識別子だけを受理する | - | 34: `challenger_promotion`, `challenger_update_models`, `evaluation_prediction`, `evaluation_profile`, `evidence_fusion` 他29 |
| [`knowledge_snapshot`](../src/ai_game_player/knowledge_snapshot.py) | `KnowledgeSnapshot` | 検証済み数値知識とその出所を、変更不能な正規化JSONとして保持する | 1: `knowledge_scope` | 9: `knowledge_builder`, `knowledge_evaluation`, `knowledge_feature_adapter`, `knowledge_light_validation`, `knowledge_promotion_policy` 他4 |
| [`knowledge_snapshot_store`](../src/ai_game_player/knowledge_snapshot_store.py) | `KnowledgeReadResult`, `KnowledgeSnapshotStore` | 有効Snapshotかstatic defaultへ戻す理由を明示する | 7: `artifact_store`, `atomic_json`, `bounded_file`, `cross_process_lock`, `experience` 他2 | 2: `knowledge_promotion`, `light_adaptation` |
| [`knowledge_update_sample`](../src/ai_game_player/knowledge_update_sample.py) | `KnowledgeUpdateSample` | 操作との対応と証拠の出所を保持する、変更不能な集計用投影 | 3: `experience`, `knowledge_scope`, `knowledge_snapshot` | 7: `knowledge_builder`, `knowledge_light_validation`, `knowledge_update_statistics`, `light_adaptation`, `light_pending_store` 他2 |
| [`knowledge_update_statistics`](../src/ai_game_player/knowledge_update_statistics.py) | - | 一つの独立した経験から分類件数・報酬・Beta推定・soft priorを更新する | 2: `knowledge_builder_policy`, `knowledge_update_sample` | 1: `knowledge_builder` |

<a id="group-pfx-light"></a>
## light_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`light_adaptation`](../src/ai_game_player/light_adaptation.py) | `LightAdaptationMetrics`, `LightAdaptationRunner` | 有限workerの仕事量と遅延・却下理由を読み取る | 19: `experience`, `knowledge_builder`, `knowledge_builder_policy`, `knowledge_feature_adapter`, `knowledge_light_validation` 他14 | 1: `light_session` |
| [`light_adaptation_budget`](../src/ai_game_player/light_adaptation_budget.py) | `LightAdaptationBudget`, `LightResourceSample` | queue・一回の仕事・永続書込の上限を宣言する | - | 3: `light_adaptation`, `light_session`, `runtime.session_composition` |
| [`light_execution_projection`](../src/ai_game_player/light_execution_projection.py) | `VerifiedEffectSource`, `VerifiedActionEffect`, `LightExecutionProjector` | アプリが明示登録する因果証拠の種類を制限する | 5: `decision_context`, `execution_receipt`, `experience`, `knowledge_scope`, `learning_identity` | 2: `light_session`, `runtime.session_composition` |
| [`light_pending_store`](../src/ai_game_player/light_pending_store.py) | - | scope/digestを照合し有限のcanonical事実を読む | 8: `atomic_json`, `bounded_file`, `cross_process_lock`, `experience`, `knowledge_light_validation` 他3 | 1: `light_adaptation` |
| [`light_session`](../src/ai_game_player/light_session.py) | `SessionLightAdaptation` | worker公開境界でowned key/mouseとStep実行中状態をIOなしで検査する | 19: `artifact_store`, `challenger_promotion`, `execution_receipt`, `improvement_path`, `knowledge_scope` 他14 | 1: `runtime.session_composition` |
| [`light_utility`](../src/ai_game_player/light_utility.py) | `UtilityMeasurement`, `UtilityEstimate` | 推論経路から数値だけを取り込むversioned sample | 1: `knowledge_scope` | 2: `light_adaptation`, `light_session` |

<a id="group-pfx-outcome"></a>
## outcome_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`outcome`](../src/ai_game_player/outcome.py) | `OutcomeAssessment`, `OutcomeEvaluator` | (責務コメントなし) | 1: `models` | 13: `app`, `application_workflow`, `decision_context`, `engine`, `evaluation_primitives` 他8 |
| [`outcome_detectors`](../src/ai_game_player/outcome_detectors.py) | `TerminalTextDetector`, `StateDeltaDetector`, `ScreenDiffDetector` | (責務コメントなし) | 3: `models`, `outcome_models`, `terminal_context` | 1: `outcome_fusion` |
| [`outcome_fusion`](../src/ai_game_player/outcome_fusion.py) | `SemanticOutcomeProvider`, `DeterministicOutcomeFusion`, `OutcomeDetector` | 画面解析器と任意の意味評価器が返した根拠を統合し、成功・失敗・状態変化を不確実性とともに判定する | 5: `models`, `outcome`, `outcome_detectors`, `outcome_models`, `terminal_context` | 1: `engine` |
| [`outcome_models`](../src/ai_game_player/outcome_models.py) | `OutcomeEvidence`, `OutcomeEvent` | 操作後に推定したゲーム結果と、画面状態が変化したかを別々に記録する | 1: `outcome` | 6: `engine`, `evaluation_primitives`, `execution_receipt`, `outcome_detectors`, `outcome_fusion` 他1 |
| [`outcome_surprise`](../src/ai_game_player/outcome_surprise.py) | `OutcomeSurpriseResult` | 評価予測と実際の操作結果を比較し、期待と結果の食い違い（驚き）を検出する。 | 2: `evaluation_prediction`, `outcome` | - |

<a id="group-pfx-planner"></a>
## planner_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`planner_2048_observation`](../src/ai_game_player/planner_2048_observation.py) | `Reference2048PlanningObservation` | 既存画面認識を任意の純粋modelへ接続する | 11: `belief_candidate_store`, `belief_contract`, `belief_snapshot`, `decision_context`, `decision_withheld` 他6 | 1: `planner_factory` |
| [`planner_factory`](../src/ai_game_player/planner_factory.py) | - | 純粋2048登録と実画面sensorを任意profileで組み立てる | 10: `baseline_provider`, `bounded_planner`, `game_2048_transition`, `planner_2048_observation`, `planner_provider` 他5 | - |
| [`planner_observation`](../src/ai_game_player/planner_observation.py) | `PlannerObservationInput`, `PlannerObservationAdapter` | 観測由来Beliefと実行直前照合用semantic参照を束ねる | 5: `belief_contract`, `belief_snapshot`, `decision_context`, `models`, `planning_information` | 3: `planner_2048_observation`, `planner_provider`, `planning_selection_guard` |
| [`planner_provider`](../src/ai_game_player/planner_provider.py) | `PlannerDecisionProvider` | 最初の一手または非SELECTを既存判断境界へ渡す | 16: `baseline_provider`, `belief_likelihood`, `decision_context`, `decision_withheld`, `execution_receipt` 他11 | 1: `planner_factory` |

<a id="group-pfx-planning"></a>
## planning_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`planning_2048`](../src/ai_game_player/planning_2048.py) | `Reference2048Quality` | 観測済みと仮定した仮想盤面へ明示heuristicを適用する | 4: `evaluation_quality`, `game_2048_state`, `game_2048_transition`, `planning_contract` | 2: `planner_factory`, `planning_worker` |
| [`planning_contract`](../src/ai_game_player/planning_contract.py) | `StateQualityEvaluator`, `PlanningDomain`, `PlanningRegistration` | 予測stateのnormalized qualityを純粋に評価する | 3: `belief_validation`, `evaluation_quality`, `transition_model` | 7: `bounded_planner`, `expectimax_search`, `planner_factory`, `planner_provider`, `planning_2048` 他2 |
| [`planning_file_publisher`](../src/ai_game_player/planning_file_publisher.py) | `_RenameInfoEx` | Windows FILE_RENAME_INFOの可変長尾部位置を定義 | 1: `planning_worker_diagnostic` | 1: `planning_wire` |
| [`planning_file_reader`](../src/ai_game_player/planning_file_reader.py) | - | JSONとraw checkpoint検査で同じ有界readerを使う | - | 3: `bounded_planner`, `planning_wire`, `planning_worker` |
| [`planning_information`](../src/ai_game_player/planning_information.py) | `PlanningObservationModel`, `PlanningInformationValue` | 再観測で得るsignalの校正済み条件付き確率を固定する | 3: `belief_contract`, `belief_validation`, `planning_risk` | 5: `planner_observation`, `planning_observation_policy`, `planning_policy_authority`, `planning_policy_contract`, `planning_risk_policy` |
| [`planning_observation_policy`](../src/ai_game_player/planning_observation_policy.py) | `PlanningObservationPolicyGain` | 観測後mappingの改善と全体riskを一対で保持する | 5: `belief_snapshot`, `planning_information`, `planning_policy_contract`, `planning_policy_projection`, `planning_result` | 1: `planning_risk_policy` |
| [`planning_outcome`](../src/ai_game_player/planning_outcome.py) | `PlanningOutcome` | 操作選択、再観測、保留、追加判断要求を共通の語彙で表す | - | 18: `baseline_provider`, `bounded_planner`, `decision_orchestrator`, `decision_provider_adapter`, `decision_withheld` 他13 |
| [`planning_policy_authority`](../src/ai_game_player/planning_policy_authority.py) | - | 現在の候補と不可侵vetoを数値評価の前に適用する | 7: `belief_contract`, `belief_snapshot`, `belief_validation`, `planning_information`, `planning_outcome` 他2 | 1: `planning_risk_policy` |
| [`planning_policy_contract`](../src/ai_game_player/planning_policy_contract.py) | `PlanningRiskPolicyConfig`, `PlanningComputationEstimate`, `PlanningActionRisk` | 利益の下振れを許容するsoft objectiveとpolicy処理上限を固定する | 5: `belief_contract`, `belief_validation`, `planning_information`, `planning_outcome`, `planning_risk` | 7: `planner_factory`, `planner_provider`, `planning_observation_policy`, `planning_policy_authority`, `planning_policy_projection` 他2 |
| [`planning_policy_projection`](../src/ai_game_player/planning_policy_projection.py) | - | interval leafの両端で下側riskを包絡する | 5: `belief_contract`, `belief_snapshot`, `planning_policy_contract`, `planning_result`, `planning_risk` | 2: `planning_observation_policy`, `planning_risk_policy` |
| [`planning_readiness`](../src/ai_game_player/planning_readiness.py) | `PlannerNotReady` | 起動待ち期限内にworker往復が通常予算へ収まらなかったことを示す | 2: `belief_snapshot`, `planning_contract` | 1: `planner_factory` |
| [`planning_reobservation`](../src/ai_game_player/planning_reobservation.py) | `PlanningObservationBudget`, `PlanningDecisionEpisode` | 一つのGoal episodeに使える追加観測を制限する | 4: `belief_contract`, `belief_likelihood`, `belief_validation`, `planning_risk` | 2: `planner_provider`, `planning_risk_policy` |
| [`planning_result`](../src/ai_game_player/planning_result.py) | `WeightedValue`, `HypothesisActionValue`, `PlanningActionValue` | 排他的な仮想leafの絶対または明示条件付きchance質量を保持する | 3: `belief_contract`, `belief_validation`, `planning_outcome` | 9: `bounded_planner`, `expectimax_search`, `planner_provider`, `planning_observation_policy`, `planning_policy_authority` 他4 |
| [`planning_risk`](../src/ai_game_player/planning_risk.py) | `PlanningTailRisk` | 未表現質量も含む利益分布の保守的な下振れ指標を保持する | - | 6: `planning_information`, `planning_policy_contract`, `planning_policy_projection`, `planning_reobservation`, `planning_risk_policy` 他1 |
| [`planning_risk_policy`](../src/ai_game_player/planning_risk_policy.py) | `PlanningRiskPolicy` | 許可/鮮度のhard境界を維持し、soft riskとVOIで次の提案を選ぶ | 12: `belief_contract`, `belief_snapshot`, `belief_validation`, `planning_information`, `planning_observation_policy` 他7 | 1: `planner_provider` |
| [`planning_selection_guard`](../src/ai_game_player/planning_selection_guard.py) | `PlanningSelectionGuard` | 元planと選択候補を同じRun世代・実画面へ束縛する | 6: `belief_contract`, `decision_withheld`, `models`, `observation_freshness`, `planner_observation` 他1 | 1: `planner_provider` |
| [`planning_wire`](../src/ai_game_player/planning_wire.py) | - | 一時IPCのJSONを一度だけ同一UTF-8 byte列へ固定する | 6: `belief_contract`, `planning_file_publisher`, `planning_file_reader`, `planning_outcome`, `planning_result` 他1 | 4: `bounded_planner`, `planner_provider`, `planning_worker`, `planning_worker_diagnostic` |
| [`planning_worker`](../src/ai_game_player/planning_worker.py) | - | factoryをimportする前にOS予算を設定し、一requestだけを処理する | 12: `belief_contract`, `belief_validation`, `expectimax_search`, `planning_2048`, `planning_contract` 他7 | 1: `__main__` |
| [`planning_worker_diagnostic`](../src/ai_game_player/planning_worker_diagnostic.py) | `WorkerPhase`, `WorkerDiagnostic` | trusted wrapperの段階を固定enumで限定する | 1: `planning_wire` | 4: `bounded_planner`, `planning_file_publisher`, `planning_wire`, `planning_worker` |
| [`planning_worker_limits`](../src/ai_game_player/planning_worker_limits.py) | - | model/factory import前にworkerのOS資源上限を設定する | - | 1: `planning_worker` |

<a id="group-pfx-provider"></a>
## provider_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`provider`](../src/ai_game_player/provider.py) | `RuleProvider`, `OllamaProvider` | 外部通信なしで許可候補を規則に従って選び、必要なら画面参照を添えて返す | 6: `baseline_provider`, `decision_context`, `models`, `no_allowed_candidates_error`, `outcome` 他1 | 3: `engine`, `runtime.provider_selection`, `runtime.session_composition` |
| [`provider_transport_security`](../src/ai_game_player/provider_transport_security.py) | `AuthMode`, `DeploymentKind`, `TransportAuthPolicy` | Provider APIのtransport securityの契約と検査（Issue #238）。 | - | 2: `provider_v1_client`, `provider_v1_server` |
| [`provider_v1_client`](../src/ai_game_player/provider_v1_client.py) | `ProviderResult`, `ProviderClient` | Provider API v1のHTTP Client（Issue #239）。 | 2: `provider_transport_security`, `provider_v1_contract` | - |
| [`provider_v1_contract`](../src/ai_game_player/provider_v1_contract.py) | `ContractViolation` | Provider API v1の本文を、厳しいJSON解析とschemaの写しで検査する（Issue #239）。 | 1: `provider_v1_schemas` | 2: `provider_v1_client`, `provider_v1_server` |
| [`provider_v1_schemas`](../src/ai_game_player/provider_v1_schemas.py) | - | Provider API v1のschemaの写し（Issue #239）。 | - | 1: `provider_v1_contract` |
| [`provider_v1_server`](../src/ai_game_player/provider_v1_server.py) | `ProviderFailure`, `ReferenceDecisionProvider`, `_Job` | Provider API v1の参照Server（Issue #239）。 | 2: `provider_transport_security`, `provider_v1_contract` | - |

<a id="group-pfx-retention"></a>
## retention_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`retention_collector`](../src/ai_game_player/retention_collector.py) | `RetentionSafetyError`, `RetentionCapacityError`, `RetentionIndexChangedError` | 削除先が管理root外・symlink経由・想定外の配置であるため処理を止めたことを通知する | 10: `artifact_quarantine`, `artifact_store`, `artifact_trash`, `atomic_json`, `bounded_file` 他5 | 6: `artifact_admission`, `artifact_quarantine`, `artifact_trash`, `orphan_reconciler`, `runtime.retention_adapter` 他1 |
| [`retention_index`](../src/ai_game_player/retention_index.py) | `RetentionIndexError`, `RetentionEntry` | 保持索引が契約外で、GCを安全に判断できないことを呼出側へ通知する | - | 8: `artifact_admission`, `artifact_quarantine`, `artifact_trash`, `orphan_reconciler`, `retention_collector` 他3 |
| [`retention_planner`](../src/ai_game_player/retention_planner.py) | `RemovedEntry`, `BlockedEntry`, `RetentionPlan` | 計画で索引から外す1記録と、その理由を呼出側へ示す | 2: `retention_index`, `retention_policy` | 2: `orphan_reconciler`, `retention_collector` |
| [`retention_policy`](../src/ai_game_player/retention_policy.py) | `RetentionPolicyError`, `RetentionPolicy` | retention policyが契約外で、GCや受入判断に使えないことを通知する | 1: `retention_index` | 3: `retention_collector`, `retention_planner`, `runtime.session_composition` |
| [`retention_root_lock`](../src/ai_game_player/retention_root_lock.py) | `RetentionRootUnsafeError`, `RetentionLockTimeoutError`, `_RootLockState` | root・lock fileがsymlink/junction等で、lockも変更も始めずに止めたことを通知する | 1: `cross_process_lock` | 8: `admission_pending_store`, `artifact_admission`, `artifact_intake`, `artifact_quarantine`, `artifact_trash` 他3 |
| [`retention_value`](../src/ai_game_player/retention_value.py) | `RetentionValueError`, `RetentionValueVector`, `RetentionPolicyError` | Experienceの保存価値を、provenance付きの RetentionValueVector として計算する（Issue #793）。 | - | 2: `experience_compaction`, `replay_reservoir` |

<a id="group-pkg-runtime"></a>
## runtime

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`runtime.composition`](../src/ai_game_player/runtime/composition.py) | `ResolutionFailure`, `ResolutionError`, `LifecycleHandle` | (責務コメントなし) | 2: `runtime`, `runtime.manifest` | 3: `runtime`, `runtime.provider_selection`, `runtime.session_composition` |
| [`runtime.contracts`](../src/ai_game_player/runtime/contracts.py) | `RuntimeCapability`, `RuntimeDescriptor`, `RuntimeBackend` | (責務コメントなし) | - | 5: `runtime`, `runtime.frame_preprocess_selection`, `runtime.manifest`, `runtime.native`, `runtime.registry` |
| [`runtime.frame_preprocess_selection`](../src/ai_game_player/runtime/frame_preprocess_selection.py) | `FramePreprocessPolicy`, `FramePreprocessReason`, `FramePreprocessorSelection` | 利用者がpolicyを明示する環境変数名を保持する | 6: `bright_region_detector`, `frame_preprocessor`, `perceptual_hasher`, `runtime`, `runtime.contracts` 他1 | 1: `observation_service` |
| [`runtime.manifest`](../src/ai_game_player/runtime/manifest.py) | `FeatureLifecycle`, `CapabilityManifest`, `CapabilityManifestRegistry` | (責務コメントなし) | 2: `runtime`, `runtime.contracts` | 4: `embedding_retrieval`, `runtime`, `runtime.composition`, `runtime.provider_selection` |
| [`runtime.native`](../src/ai_game_player/runtime/native.py) | `NativeStatus`, `NativeBatchKind`, `NativeLoadStatus` | C ABIから受け取るWindows Graphics Capture frame metadataを表す | 6: `bright_region_detector`, `frame_preprocessor`, `models`, `runtime`, `runtime.contracts` 他1 | 5: `bundle_self_check`, `observation_service`, `runtime`, `runtime.frame_preprocess_selection`, `screen_capture` |
| [`runtime.pipeline_resource_trace`](../src/ai_game_player/runtime/pipeline_resource_trace.py) | `PipelineResourceTrace` | Route session resource traces to the pipeline log or journal. | - | 1: `runtime.session_composition` |
| [`runtime.provider_selection`](../src/ai_game_player/runtime/provider_selection.py) | `DecisionProviderEntry`, `ProviderResolution`, `ProviderUnavailableError` | Capability-aware selection of the decision provider for one session (Issue #498). | 7: `model_call_record`, `provider`, `remote_transmission`, `runtime`, `runtime.composition` 他2 | 1: `runtime.session_composition` |
| [`runtime.registry`](../src/ai_game_player/runtime/registry.py) | `RuntimeRegistry` | (責務コメントなし) | 2: `runtime`, `runtime.contracts` | 1: `runtime` |
| [`runtime.resource_lifecycle`](../src/ai_game_player/runtime/resource_lifecycle.py) | `ResourceScope`, `ResourceState`, `ResourceLifecycleError` | resourceの所有範囲を表す固定語彙 | - | 1: `runtime.session_composition` |
| [`runtime.resource_probes`](../src/ai_game_player/runtime/resource_probes.py) | `Support`, `_MemCounters`, `_ProcessEntry` | 観測側processの優先度を下げ, 観測対象へ負荷を掛けない | - | - |
| [`runtime.resource_stability`](../src/ai_game_player/runtime/resource_stability.py) | `ProfileError`, `_Run` | profileまたは入力samplesの不正(CLIの終了コード2・profile_invalid) | - | - |
| [`runtime.retention_adapter`](../src/ai_game_player/runtime/retention_adapter.py) | `RetentionReferenceError`, `RetentionTrigger`, `RetentionTriggerPolicy` | 参照を書く条件（gate内・object存在）を満たさず、Journal/Experienceへ書かせなかったことを通知する | 8: `artifact_admission`, `artifact_store`, `event_journal`, `experience`, `experience_reader` 他3 | 1: `runtime.session_composition` |
| [`runtime.session_composition`](../src/ai_game_player/runtime/session_composition.py) | `SessionRetentionConfig`, `SessionRuntimeConfiguration`, `ManagedSessionRuntime` | 複数プロセスによる同時legacy移行をOS file lockで直列化する | 39: `action_executor`, `artifact_admission`, `artifact_store`, `atomic_json`, `data_inventory` 他34 | 3: `app`, `application_workflow`, `spd_run_cli` |

<a id="group-pfx-runtime"></a>
## runtime_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`runtime`](../src/ai_game_player/runtime/__init__.py) | - | (責務コメントなし) | 5: `runtime.composition`, `runtime.contracts`, `runtime.manifest`, `runtime.native`, `runtime.registry` | 14: `app`, `application_workflow`, `bundle_self_check`, `embedding_retrieval`, `observation_service` 他9 |
| [`runtime_evaluation_adapter`](../src/ai_game_player/runtime_evaluation_adapter.py) | `RuntimeEvaluationAdapter` | 同stepの価値基準・actual・hypotheticalを限定量で固定する | 8: `decision_context`, `evaluation_prediction`, `evaluation_profile`, `evaluation_vector`, `execution_receipt` 他3 | 3: `engine`, `pipeline`, `runtime.session_composition` |
| [`runtime_evaluation_projection`](../src/ai_game_player/runtime_evaluation_projection.py) | `RuntimeEvaluationProjection` | 実Outcomeと候補仮説を分離したstep不変JSONを保持する | 5: `evaluation_primitives`, `evaluation_profile`, `evaluation_quality`, `evaluation_vector`, `knowledge_scope` | 2: `decision_context`, `runtime_evaluation_adapter` |
| [`runtime_log`](../src/ai_game_player/runtime_log.py) | `RuntimeLog` | application logを追記JSONLへ保存し、active SessionのeventをJournalにも記録する | 2: `event_journal`, `journal_adapters` | 5: `app`, `application_workflow`, `pipeline`, `runtime.provider_selection`, `runtime.session_composition` |
| [`runtime_mode_config`](../src/ai_game_player/runtime_mode_config.py) | `RuntimeMode`, `RuntimePhase`, `RuntimeOperation` | 推論と学習の実行方針を互いに排他的な5種類で表す | - | 6: `improvement_path`, `light_adaptation`, `light_session`, `runtime.session_composition`, `runtime_mode_controller` 他1 |
| [`runtime_mode_controller`](../src/ai_game_player/runtime_mode_controller.py) | `RuntimeModeTransitionError`, `RuntimeModePersistenceError`, `RuntimeModeController` | Mode/PhaseやStep世代が要求操作を許さないことを表す | 5: `event_journal`, `run_control`, `runtime_mode_config`, `runtime_mode_recorder`, `runtime_mode_state` | 3: `improvement_path`, `light_adaptation`, `light_session` |
| [`runtime_mode_recorder`](../src/ai_game_player/runtime_mode_recorder.py) | `RuntimeModeRecorder` | Mode/Phase metadataの有界記録待ちとJournal/checkpoint IOを所有する | 3: `atomic_json`, `event_journal`, `runtime_mode_state` | 1: `runtime_mode_controller` |
| [`runtime_mode_state`](../src/ai_game_player/runtime_mode_state.py) | `RuntimeModeSnapshot`, `RuntimeStepToken` | 利用者選択、実効Mode、Phaseと現在の操作世代を固定してSubsystemへ渡す | 1: `runtime_mode_config` | 3: `light_session`, `runtime_mode_controller`, `runtime_mode_recorder` |

<a id="group-pfx-screen"></a>
## screen_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`screen_capture`](../src/ai_game_player/screen_capture.py) | `BitmapInfoHeader`, `BitmapInfo`, `ScreenFrame` | BGRA画素、取得時刻、screen/window mapping、適用済みROI変換を保持する | 5: `capture_geometry`, `capture_region`, `runtime`, `runtime.native`, `windows_abi` | 21: `applications.quality.process.performance_processing`, `bright_region_detector`, `captured_source`, `embedding_retrieval`, `frame_analyzer` 他16 |
| [`screen_condition_matcher`](../src/ai_game_player/screen_condition_matcher.py) | `MatchProfile`, `ScreenConditionMatcher` | 観測の軽量な根拠を統合して、ScreenConditionを成立・未成立・不明の3値で判定する純粋な処理。 | 3: `models`, `perceptual_hasher`, `screen_condition_model` | - |
| [`screen_condition_model`](../src/ai_game_player/screen_condition_model.py) | `ScreenExample`, `ScreenCondition`, `SceneCandidate` | 曖昧な画面条件（ScreenCondition）の入力契約、判定結果、意味判定Providerの境界を定義する。 | 4: `condition_list_model`, `models`, `perceptual_hasher`, `screen_capture` | 1: `screen_condition_matcher` |
| [`screen_similarity`](../src/ai_game_player/screen_similarity.py) | `ScreenSimilarity` | (責務コメントなし) | 2: `models`, `perceptual_hasher` | 1: `loop_guard` |

<a id="group-pfx-spd"></a>
## spd_*

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`spd_adapter`](../src/ai_game_player/spd_adapter.py) | `SpdFrame`, `SpdAction`, `SpdClickRoute` | SPDの画面（PNG）を観測として返し、クリック・キー・待ちを操作として受けるAdapter。 | 7: `spd_adapter_failure`, `spd_hud_failure`, `spd_hud_glyphs`, `spd_hud_image`, `spd_screen_driver` 他2 | 4: `spd_hud_recognizer`, `spd_run_cli`, `spd_session`, `spd_target_cli` |
| [`spd_adapter_failure`](../src/ai_game_player/spd_adapter_failure.py) | `SpdAdapterFailureKind`, `SpdAdapterFailure` | Adapterの失敗の種類。呼び出し側が再試行・中断・未確認の扱いを分けるために使う | - | 5: `spd_adapter`, `spd_run_cli`, `spd_session`, `spd_ui_layout`, `spd_x11_driver` |
| [`spd_host`](../src/ai_game_player/spd_host.py) | `SpdHostSession`, `SpdHost` | 起動が済んだゲームへ、画面と入力のAdapter（#919）やセーブ読取（#920）が接続するために必要な場所を渡す | 7: `spd_host_commands`, `spd_host_config`, `spd_host_display`, `spd_host_failure`, `spd_host_lock` 他2 | 1: `spd_run_cli` |
| [`spd_host_commands`](../src/ai_game_player/spd_host_commands.py) | - | displayが"auto"のままなら、使えないコマンド・環境を作らないよう拒否する | 2: `spd_host_config`, `spd_host_failure` | 2: `spd_host`, `spd_host_workspace` |
| [`spd_host_config`](../src/ai_game_player/spd_host_config.py) | `SpdHostConfig` | ホストが起動・終了・隔離に使う値を不変の設定として検査する。ゲーム本体・素材は含まない | 2: `spd_host_failure`, `spd_hud_glyphs` | 4: `spd_host`, `spd_host_commands`, `spd_host_workspace`, `spd_run_cli` |
| [`spd_host_display`](../src/ai_game_player/spd_host_display.py) | - | display確保の目印（ロックファイル）を置く場所を返す。/tmpは掃除（tmpfiles）で保持中のロックが消されうるため使わない | 2: `spd_host_failure`, `spd_host_lock` | 1: `spd_host` |
| [`spd_host_failure`](../src/ai_game_player/spd_host_failure.py) | `SpdHostFailureKind`, `SpdHostFailure` | ホストの失敗の種類を固定の語彙で表し、呼び出し側が失敗を成功と区別できるようにする | - | 6: `spd_host`, `spd_host_commands`, `spd_host_config`, `spd_host_display`, `spd_host_workspace` 他1 |
| [`spd_host_lock`](../src/ai_game_player/spd_host_lock.py) | `FileLock` | ロックファイルの場所を受け取る。この時点では何も確保しない | - | 2: `spd_host`, `spd_host_display` |
| [`spd_host_process`](../src/ai_game_player/spd_host_process.py) | - | コマンドを新しいセッション（プロセスグループ）で起動し、出力をログファイルへ追記する | - | 2: `external_agent_runner`, `spd_host` |
| [`spd_host_workspace`](../src/ai_game_player/spd_host_workspace.py) | - | ゲームが読む設定ファイルの場所を返す。保存先はXDG_DATA_HOMEで隔離される | 3: `spd_host_commands`, `spd_host_config`, `spd_host_failure` | 1: `spd_host` |
| [`spd_hud_failure`](../src/ai_game_player/spd_hud_failure.py) | `SpdHudFailureKind`, `SpdHudFailure` | 画面を認識できない理由の種類 | - | 6: `spd_adapter`, `spd_hud_glyphs`, `spd_hud_image`, `spd_hud_store`, `spd_run_cli` 他1 |
| [`spd_hud_glyphs`](../src/ai_game_player/spd_hud_glyphs.py) | `SpdGlyph` | 切り出した1文字。形（0/1の行列）と、領域内の上端・左端を持つ | 1: `spd_hud_failure` | 9: `spd_adapter`, `spd_host_config`, `spd_hud_image`, `spd_hud_recognizer`, `spd_hud_store` 他4 |
| [`spd_hud_image`](../src/ai_game_player/spd_hud_image.py) | `_LazyRows` | 行を、読まれた時にだけ(R,G,B)のリストへ変換する。認識に使う行は全体の1割ほどなので、全画素を変換しない | 2: `spd_hud_failure`, `spd_hud_glyphs` | 4: `spd_adapter`, `spd_hud_recognizer`, `spd_run_cli`, `spd_target_cli` |
| [`spd_hud_models`](../src/ai_game_player/spd_hud_models.py) | `SpdRecognition` | 画面から読めた値。読めなかった項目は入れない（Noneや0で補わない）。compare_stateへ values をそのまま渡せる | - | 3: `spd_hud_recognizer`, `spd_run_cli`, `spd_session` |
| [`spd_hud_recognizer`](../src/ai_game_player/spd_hud_recognizer.py) | `SpdHudRecognizer` | 空のテンプレートと確信度・差の閾値を持つ認識部を作る | 7: `spd_adapter`, `spd_hud_glyphs`, `spd_hud_image`, `spd_hud_models`, `spd_hud_templates` 他2 | 2: `spd_hud_store`, `spd_run_cli` |
| [`spd_hud_store`](../src/ai_game_player/spd_hud_store.py) | - | SPDのHUDの字形を、版番号つきのJSONへ保存して読み込む。 | 5: `atomic_json`, `bounded_file`, `spd_hud_failure`, `spd_hud_glyphs`, `spd_hud_recognizer` | 1: `spd_run_cli` |
| [`spd_hud_templates`](../src/ai_game_player/spd_hud_templates.py) | `SpdGlyphTemplates` | 文字→形の対応を持ち、切り出した字を照合する。形の大きさと縦位置が同じものとだけ比べ、一致した画素の割合を確信度にする | 1: `spd_hud_glyphs` | 1: `spd_hud_recognizer` |
| [`spd_motion`](../src/ai_game_player/spd_motion.py) | `MotionSettings` | 入力の動きの設定（速さ・揺らぎ・クリック前の待ち・キーの押下時間と連打間隔）を保持する | - | 4: `cursor_trajectory`, `input_motion_profile`, `key_timing`, `spd_x11_driver` |
| [`spd_run_cli`](../src/ai_game_player/spd_run_cli.py) | `_Parser`, `_Hud` | SPDのHUD字形の学習と、ホスト起動からSessionの周回までを行う起動口。 | 22: `action_executor`, `bounded_file`, `run_control`, `runtime`, `runtime.session_composition` 他17 | - |
| [`spd_save_check`](../src/ai_game_player/spd_save_check.py) | `SpdFieldVerdict` | 1項目の照合の結果 | 1: `spd_save_models` | - |
| [`spd_save_failure`](../src/ai_game_player/spd_save_failure.py) | `SpdSaveFailureKind`, `SpdSaveFailure` | セーブを読めない理由の種類。呼び出し側が、再試行・ゲーム終了の判断・中断を分けるために使う | - | 3: `spd_run_cli`, `spd_save_freshness`, `spd_save_reader` |
| [`spd_save_freshness`](../src/ai_game_player/spd_save_freshness.py) | `SpdSaveFreshness` | セーブファイルの更新時刻（ナノ秒）を返す。freshの判定の入力に使う | 1: `spd_save_failure` | 1: `spd_hud_recognizer` |
| [`spd_save_models`](../src/ai_game_player/spd_save_models.py) | `SpdGameState`, `SpdRunRecord`, `SpdMob` | game.datから読んだ、ゲームの状態の正解（書き出しの直後だけ現在と一致する） | - | 3: `spd_hud_recognizer`, `spd_save_check`, `spd_save_reader` |
| [`spd_save_reader`](../src/ai_game_player/spd_save_reader.py) | - | gzip圧縮のJSONを、解凍後の大きさを制限して読む。無効化された（1バイト以下の）ファイルは区別して通知する | 2: `spd_save_failure`, `spd_save_models` | 1: `spd_run_cli` |
| [`spd_screen_driver`](../src/ai_game_player/spd_screen_driver.py) | `SpdScreenDriver` | 画面取得と入力の約束。SpdScreenInputAdapterはこの約束だけに依存し、OS固有の実装（現在はLinuxのX11Driverのみ）を差し替えられる | - | 2: `spd_adapter`, `spd_run_cli` |
| [`spd_session`](../src/ai_game_player/spd_session.py) | `SpdHudReader`, `SpdObservationSource`, `SpdFocusCheck` | SPDの画面取得・HUD認識・キー入力を、標準SessionのObservationSourceと実入力の実行器へつなぐ。 | 8: `action_executor`, `models`, `pipeline`, `spd_adapter`, `spd_adapter_failure` 他3 | 1: `spd_run_cli` |
| [`spd_target_cli`](../src/ai_game_player/spd_target_cli.py) | `_Parser` | 対象のテンプレートを覚えて保存し、画面の中の位置を調べる起動口。画面の取得も入力もしない。 | 6: `bounded_file`, `spd_adapter`, `spd_hud_failure`, `spd_hud_glyphs`, `spd_hud_image` 他1 | - |
| [`spd_target_finder`](../src/ai_game_player/spd_target_finder.py) | `SpdTargetFailureKind`, `SpdTargetFailure`, `SpdTargetCandidate` | 画面の画素から、覚えた対象（ボタンなど）の位置を見つける。テンプレートは利用者の画面から実行時に切り出す（素材の画像はリポジトリへ置かない）。 | 3: `atomic_json`, `bounded_file`, `spd_hud_glyphs` | 2: `spd_adapter`, `spd_target_cli` |
| [`spd_ui_layout`](../src/ai_game_player/spd_ui_layout.py) | `SpdUiLayout` | 真の整数だけを受ける。小数・文字列・真偽値は黙って変換せず拒否する | 1: `spd_adapter_failure` | 3: `spd_adapter`, `spd_run_cli`, `spd_session` |
| [`spd_x11_driver`](../src/ai_game_player/spd_x11_driver.py) | `SpdSentInput`, `X11Driver` | コマンドをシェルを介さず実行し、標準出力を返す。失敗は型つきで通知する | 2: `spd_adapter_failure`, `spd_motion` | 2: `spd_run_cli`, `spd_session` |

<a id="group-pkg-ui"></a>
## ui

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`ui.player_seat`](../src/ai_game_player/ui/player_seat.py) | `PlayerSeat` | dot-art画像をnearest-neighborの整数倍率で目標サイズへ変換したPhotoImageを返す | 3: `player_character`, `ui`, `ui.theme` | 1: `ui.shell` |
| [`ui.shell`](../src/ai_game_player/ui/shell.py) | `ShellState`, `ShellStateStore`, `ShellController` | 共通Workspace配置、全画面共通の停止操作、現在のSession状態、およびPlay Workspaceの直近Actionを表示する | 4: `player_character`, `ui`, `ui.player_seat`, `ui.tooltip` | 1: `app` |
| [`ui.stop_help_hint`](../src/ai_game_player/ui/stop_help_hint.py) | `StopHelpHint` | 全OSで共通の停止方法を表示し、割り当てられた画面幅で文章を折り返すLabel | - | 1: `app` |
| [`ui.theme`](../src/ai_game_player/ui/theme.py) | - | 既定UIフォントのfamilyを保ったまま、大きさと太さだけを変えたフォント指定を返す | - | 3: `app`, `ui.player_seat`, `ui.tooltip` |
| [`ui.tooltip`](../src/ai_game_player/ui/tooltip.py) | `ToolTip` | 一つのTkウィジェットに、ホバーまたはキーボードフォーカスで補足説明を表示する | 2: `ui`, `ui.theme` | 2: `app`, `ui.shell` |

<a id="group-misc-top"></a>
## (その他の直下)

| モジュール | 主なクラス | 責務 | 依存先 | 依存元 |
|---|---|---|---|---|
| [`__main__`](../src/ai_game_player/__main__.py) | - | 配布bundleの自己検査を実行し、指定pathへJSON reportを書く | 4: `app`, `bundle_self_check`, `fail_safe_runtime`, `planning_worker` | - |
| [`action_cadence`](../src/ai_game_player/action_cadence.py) | `CadenceProfile`, `CadenceDecision`, `LoopCadenceMetrics` | 連続実行の操作間隔を、Profileと計測値から決める純粋な Policy（Issue #506）。 | - | 1: `game_session` |
| [`action_executor`](../src/ai_game_player/action_executor.py) | `ExecutionResult`, `LiveExecutor`, `ActionExecutor` | 候補の安全評価とOS入力への到達を制御する | 5: `fail_safe_runtime`, `input_modes`, `models`, `safety_guard`, `windows_input` | 10: `app`, `decision_orchestrator`, `execution_history`, `game_session`, `metrics` 他5 |
| [`action_safety`](../src/ai_game_player/action_safety.py) | `SafetyStatus`, `SafetyEvidence`, `SafetyEvaluationContext` | 操作そのものの危険度判定と、選択候補が画面・許可一覧に合うかの検査結果を分けて保存する | 4: `journal_adapters`, `models`, `safety_vocabulary`, `semantic_risk` | 3: `evidence_plan`, `exploration_randomizer`, `pipeline` |
| [`adaptation_aggressiveness`](../src/ai_game_player/adaptation_aggressiveness.py) | `AggressivenessSetting`, `AdapterBounds` | #426 共通の積極度(0..100)を、各Adapterの更新量・証拠量・探索幅の上限へ写す純粋な関数。 | 1: `challenger_search` | - |
| [`admission_pending_store`](../src/ai_game_player/admission_pending_store.py) | `AdmissionRecordError`, `PendingAdmission`, `PendingAdmissionStore` | pending recordが契約外で、回収を安全に判断できないことを通知する | 3: `atomic_json`, `bounded_file`, `retention_root_lock` | 2: `artifact_admission`, `orphan_reconciler` |
| [`app`](../src/ai_game_player/app.py) | `TkAfterScheduler`, `Application` | Application scheduling constants: Tkイベントポーリングと連続実行間隔を明示する | 23: `action_executor`, `application_workflow`, `capture_region`, `config`, `cursor_trajectory` 他18 | 1: `__main__` |
| [`application_workflow`](../src/ai_game_player/application_workflow.py) | `MemorySource`, `ApplicationSettings`, `PreparedObservation` | UIからstep開始時に確定したProviderと操作設定を保持する | 12: `candidate_identity`, `candidate_merger`, `capture_region`, `config`, `game_session` 他7 | 1: `app` |
| [`applications`](../src/ai_game_player/applications/__init__.py) | - | (責務コメントなし) | - | 4: `applications.quality.data.quality_commander`, `applications.quality.data.quality_messenger`, `applications.quality.process.quality_commander`, `applications.quality.process.quality_messenger` |
| [`atomic_json`](../src/ai_game_player/atomic_json.py) | `StagedJsonWrite` | JSON内容を一時ファイルへ準備し、呼出側の確定時に置換する | - | 21: `admission_pending_store`, `artifact_intake`, `artifact_quarantine`, `artifact_trash`, `challenger_promotion` 他16 |
| [`baseline_provider`](../src/ai_game_player/baseline_provider.py) | `BaselineProviderProfile`, `BaselineDecision`, `BaselineWithheld` | 学習Model・GPU・通信なしで動く判断元が、満たす条件と対応する判断能力を機械可読に宣言する | 4: `decision_context`, `decision_withheld`, `models`, `planning_outcome` | 4: `knowledge_evaluation`, `planner_factory`, `planner_provider`, `provider` |
| [`bazaarlink_provider`](../src/ai_game_player/bazaarlink_provider.py) | `BazaarLinkConfig`, `BazaarLinkResult`, `_NoRedirect` | BazaarLink（OpenAI互換）フォールバック接続口。 | 2: `external_agent_registration`, `models` | 2: `bazaarlink_settings`, `judge_fallback` |
| [`bazaarlink_settings`](../src/ai_game_player/bazaarlink_settings.py) | `BazaarLinkSettings` | BazaarLink設定の読込口（既定は無効）。 | 2: `bazaarlink_provider`, `external_agent_runner` | 1: `judge_fallback` |
| [`bounded_file`](../src/ai_game_player/bounded_file.py) | - | 非通常ファイルや途中の差し替えを検査し、上限付きbytesだけを読む | - | 17: `admission_pending_store`, `artifact_intake`, `artifact_quarantine`, `artifact_scanner`, `artifact_store` 他12 |
| [`bounded_planner`](../src/ai_game_player/bounded_planner.py) | `BoundedExpectimaxPlanner` | 純粋な探索callbackを親の停止/観測/メモリ境界から分離する | 11: `belief_contract`, `belief_snapshot`, `belief_validation`, `planning_contract`, `planning_file_reader` 他6 | 1: `planner_factory` |
| [`bounded_table`](../src/ai_game_player/bounded_table.py) | `TableError`, `TableLimits`, `Column` | codeとメッセージを保持する | - | - |
| [`bright_region_detector`](../src/ai_game_player/bright_region_detector.py) | `BrightRegionDetector` | (責務コメントなし) | 2: `models`, `screen_capture` | 4: `frame_analyzer`, `frame_preprocessor`, `runtime.frame_preprocess_selection`, `runtime.native` |
| [`bundle_self_check`](../src/ai_game_player/bundle_self_check.py) | `BundleCheckResult` | 自己検査1項目の合否と、失敗時に原因を特定できる説明を保持する | 3: `runtime`, `runtime.native`, `safety_guard` | 1: `__main__` |
| [`candidate_category`](../src/ai_game_player/candidate_category.py) | `SemanticCategory`, `CategorizableCandidate`, `CandidateCategory` | (責務コメントなし) | - | 3: `knowledge_feature_adapter`, `prior_compiler`, `strategic_prior` |
| [`candidate_identity`](../src/ai_game_player/candidate_identity.py) | `Grounding`, `CandidateIdentity`, `MergeContext` | 統合前の1候補が「どの画面のどの要素か」を比較するための証拠を保持する | 1: `models` | 8: `application_workflow`, `candidate_merger`, `click_target_resolver`, `exploration_randomizer`, `localized_change` 他3 |
| [`candidate_merger`](../src/ai_game_player/candidate_merger.py) | `CandidateMerger` | (責務コメントなし) | 2: `candidate_identity`, `models` | 3: `application_workflow`, `applications.quality.process.performance_processing`, `pipeline` |
| [`capture_geometry`](../src/ai_game_player/capture_geometry.py) | `CaptureGeometry` | packed BGRA frameの1pixelを構成するbyte数を定義する | 1: `capture_region` | 4: `capture_region`, `frame_analyzer`, `observation_service`, `screen_capture` |
| [`capture_region`](../src/ai_game_player/capture_region.py) | `CaptureRegionMode`, `PixelRect`, `NormalizedRect` | 利用者が明示した矩形の解決成功を記録するconfidence値を定義する | 1: `capture_geometry` | 8: `app`, `application_workflow`, `capture_geometry`, `config`, `frame_analyzer` 他3 |
| [`captured_source`](../src/ai_game_player/captured_source.py) | `CapturedObservationSource` | cached観測を反復せず同じcapture deviceから実Frameを再取得する | 4: `frame_analyzer`, `frame_stream`, `models`, `screen_capture` | - |
| [`change_snapshot`](../src/ai_game_player/change_snapshot.py) | `CoverageStatus`, `TimingStatus`, `SnapshotStatus` | (責務コメントなし) | 1: `models` | 4: `effect_comparator`, `expected_effect`, `localized_change`, `semantic_change` |
| [`claude_cli_registration`](../src/ai_game_player/claude_cli_registration.py) | `ClaudeAuthResult`, `ClaudeAuthChecker` | Claude CLI（haiku・effort low）の登録値と、ログイン事前確認（precheck）。 | 2: `external_agent_registration`, `external_agent_runner` | - |
| [`click_target_resolver`](../src/ai_game_player/click_target_resolver.py) | `ClickPointResolution` | (責務コメントなし) | 2: `candidate_identity`, `models` | - |
| [`condition_list_evaluator`](../src/ai_game_player/condition_list_evaluator.py) | `SessionSignals`, `RuleState`, `ConditionState` | Session終了・再起動条件のlistを、信号と前回の状態から評価する純粋な関数。 | 1: `condition_list_model` | - |
| [`condition_list_model`](../src/ai_game_player/condition_list_model.py) | `ConditionAction`, `ConditionKind`, `MatchResult` | Session終了・再起動条件のversioned listを表す型と、読込時の検証。 | - | 4: `condition_list_evaluator`, `screen_condition_model`, `session_transition_executor`, `session_transition_model` |
| [`config`](../src/ai_game_player/config.py) | `AppConfig`, `ConfigStore` | 判断・実行設定と永続化可能なcapture regionを保持する | 1: `capture_region` | 2: `app`, `application_workflow` |
| [`consent_store`](../src/ai_game_player/consent_store.py) | `ConsentStore` | 送信同意の最小実装（#226 の最小部分）。区分 x 宛先 の組ごとに同意を持つ。 | - | 3: `judge_fallback`, `remote_resource_transfer`, `remote_transmission` |
| [`cross_process_lock`](../src/ai_game_player/cross_process_lock.py) | - | (責務コメントなし) | - | 7: `challenger_promotion`, `experience_compaction`, `fail_safe_runtime`, `knowledge_promotion`, `knowledge_snapshot_store` 他2 |
| [`cursor_trajectory`](../src/ai_game_player/cursor_trajectory.py) | - | マウス移動の段階から、時刻つきの整数座標の列を作る（Issue #390）。 | 2: `input_motion_profile`, `spd_motion` | 2: `app`, `windows_input` |
| [`data_class_policy`](../src/ai_game_player/data_class_policy.py) | `DataClassPolicyError`, `DataClassPolicy` | data class policyが契約外で、保存・送信判断に使えないことを通知する | - | 3: `data_inventory`, `external_agent_registration`, `external_app_preflight` |
| [`data_inventory`](../src/ai_game_player/data_inventory.py) | `DataInventoryError`, `DataInventory` | data inventoryが契約外、または問合せ対象が未登録であることを通知する | 2: `bounded_file`, `data_class_policy` | 5: `judge_fallback`, `orphan_reconciler`, `remote_resource_transfer`, `remote_transmission`, `runtime.session_composition` |
| [`deferred_stop_policy`](../src/ai_game_player/deferred_stop_policy.py) | `StopMode`, `FallbackPolicy`, `StopSource` | #438 区切り・条件つきの停止（Deferred Stop）を境界イベントから判定する純粋な方針。 | - | - |
| [`deferred_trace_append`](../src/ai_game_player/deferred_trace_append.py) | `DeferredTraceAppend` | 計画準備後に追記された実行auditを失わず判断traceを公開する | - | 2: `decision_context`, `engine` |
| [`e2e_runner`](../src/ai_game_player/e2e_runner.py) | - | 操作・観測・完了確認を繰り返し、停止理由と実入力の有無をJSONLへ記録する | 5: `loop_guard`, `models`, `no_allowed_candidates_error`, `pipeline`, `run_control` | - |
| [`effect_comparator`](../src/ai_game_player/effect_comparator.py) | `Truth`, `EffectStatus`, `PredicateResult` | 操作前に固定した予測と、操作後の意味付き差分を6状態の決定表で比べる。 | 5: `change_snapshot`, `execution_receipt`, `expected_effect`, `localized_change`, `semantic_change` | - |
| [`embedding_retrieval`](../src/ai_game_player/embedding_retrieval.py) | `EmbeddingCapability`, `RetrievalSettings`, `RetrievalMatch` | 任意（既定は無効）で使うEmbedding検索Adapterと、能力の宣言（Issue #494）。 | 5: `models`, `runtime`, `runtime.manifest`, `screen_capture`, `ui_embedding` | - |
| [`engine`](../src/ai_game_player/engine.py) | `GamePlayerEngine` | 許可候補の判断・信頼性検査・実操作Outcome追跡とJournal保存を管理する | 20: `atomic_json`, `decision_context`, `decision_verifier`, `decision_withheld`, `deferred_trace_append` 他15 | 1: `pipeline` |
| [`episode_effect_attribution`](../src/ai_game_player/episode_effect_attribution.py) | `AttributionStatus`, `BatchStatus`, `EpisodeKey` | 送信済みの行動列と観測された効果から、効果ごとの候補行動を関連付ける純粋な関数を置く。 | 1: `execution_receipt` | - |
| [`evaluator`](../src/ai_game_player/evaluator.py) | `ActionEvaluator` | 候補ごとの許可・拒否理由を監査可能な形式で返す | 1: `models` | 3: `decision_context`, `engine`, `runtime.session_composition` |
| [`event_journal`](../src/ai_game_player/event_journal.py) | `EventJournalError`, `EventJournalCorruptionError`, `EventJournalClosedError` | access・resource failureとして扱うSQLite primary result codeを列挙する | 1: `experience` | 11: `decision_provider_adapter`, `engine`, `journal_adapters`, `model_call_record`, `model_call_view` 他6 |
| [`evidence_fusion`](../src/ai_game_player/evidence_fusion.py) | `FailureReason`, `FusionStatus`, `NextStep` | Issue #554: 相関を考慮した証拠の統合と、衝突・再観測の判定。 | 2: `knowledge_scope`, `method_reliability` | 3: `fusion_context`, `live_ocr_fusion`, `perception_stage` |
| [`evidence_plan`](../src/ai_game_player/evidence_plan.py) | `EvidenceNeed`, `EvidenceScope`, `EvidenceSignals` | Issue #551: EvidencePlanの型付き契約と、Cheap-firstのdeterministic policy。 | 5: `action_safety`, `decision_reliability`, `knowledge_scope`, `method_reliability`, `planning_outcome` | - |
| [`execution_history`](../src/ai_game_player/execution_history.py) | `ExecutionHistory` | 実行結果を旧JSON互換readerまたはSession Event Journalで管理する | 3: `action_executor`, `atomic_json`, `journal_adapters` | 1: `pipeline` |
| [`execution_mode`](../src/ai_game_player/execution_mode.py) | - | (責務コメントなし) | - | 1: `app` |
| [`execution_receipt`](../src/ai_game_player/execution_receipt.py) | `ExecutionReceipt`, `ExecutionObservation` | 実行境界から得た送信事実を元のsnapshot・操作・世代へ固定する | 1: `outcome_models` | 11: `decision_context`, `effect_comparator`, `engine`, `episode_effect_attribution`, `light_execution_projection` 他6 |
| [`expected_effect`](../src/ai_game_player/expected_effect.py) | `ExpectedOperation`, `ExpectedStatus`, `ExpectedPredicate` | 操作前の予測（Before仮説）を、生成後に変えられない ExpectedEffectSnapshot として固定する。 | 1: `change_snapshot` | 1: `effect_comparator` |
| [`expectimax_search`](../src/ai_game_player/expectimax_search.py) | `SearchFailure`, `SearchCutoff`, `SequenceInfeasible` | 不正な登録model/quality結果を固定codeで拒否する | 7: `belief_contract`, `belief_validation`, `evaluation_quality`, `planning_contract`, `planning_result` 他2 | 1: `planning_worker` |
| [`experience`](../src/ai_game_player/experience.py) | `ArtifactReference`, `ExperienceProvenance`, `ExperienceEvent` | (責務コメントなし) | - | 19: `artifact_admission`, `artifact_store`, `event_journal`, `experience_reader`, `improvement_path` 他14 |
| [`experience_compaction`](../src/ai_game_player/experience_compaction.py) | `ExperienceCompactionError`, `CompactionItem`, `CompactionPolicy` | 類似Experienceを、統計付きprototypeへ有界・決定論的に圧縮する（Issue #799）。 | 4: `cross_process_lock`, `perceptual_hasher`, `replay_reservoir`, `retention_value` | - |
| [`experience_reader`](../src/ai_game_player/experience_reader.py) | `RecoveryNotice`, `ExperienceRecoveryError`, `JsonlExperienceReader` | (責務コメントなし) | 2: `artifact_store`, `experience` | 1: `runtime.retention_adapter` |
| [`exploration_randomizer`](../src/ai_game_player/exploration_randomizer.py) | `ExplorationStrength`, `StrengthPolicy`, `ExplorationContext` | (責務コメントなし) | 3: `action_safety`, `candidate_identity`, `models` | - |
| [`expression_event`](../src/ai_game_player/expression_event.py) | `ExpressionKind`, `ExpressionMode`, `ExpressionEvent` | INTENT・HESITATION・EXPECTATION・REACTIONの版つきExpressionEventの型と検証（Issue #587）。 | - | 1: `expression_template` |
| [`expression_template`](../src/ai_game_player/expression_template.py) | `ExpressionTemplateProfile` | 固定Templateから、ExpressionEventの文言を作る（Issue #587）。 | 1: `expression_event` | - |
| [`fail_safe_runtime`](../src/ai_game_player/fail_safe_runtime.py) | `FailSafeState`, `FailSafeConfig`, `FailSafeCommand` | 外部数値を比較する前に有限の実数へ限定する | 3: `cross_process_lock`, `heartbeat_diagnostic`, `input_origin` | 4: `__main__`, `action_executor`, `pipeline`, `windows_input` |
| [`feasibility`](../src/ai_game_player/feasibility.py) | `Operation`, `ObservedElement`, `Feasibility` | (責務コメントなし) | 1: `judge_layer` | - |
| [`flow_profile`](../src/ai_game_player/flow_profile.py) | `FlowProfileError`, `FlowNode`, `GuardRelaxation` | FlowProfile v1：Stage構成を表す版つきの不変な型と厳密な復号（Issue #580）。 | 2: `stage_envelope`, `stage_envelope_codec` | 1: `flow_profile_validator` |
| [`flow_profile_validator`](../src/ai_game_player/flow_profile_validator.py) | `FlowComponent`, `FlowComponentCatalog`, `FlowSnapshot` | FlowProfileを起動前に検査し、不変のFlowSnapshotへ変換する（Issue #580）。 | 3: `flow_profile`, `plugin_capability_manifest`, `stage_envelope` | - |
| [`friend_message`](../src/ai_game_player/friend_message.py) | `FriendMessageError`, `Provenance`, `OfferKind` | 拒否理由を例外へ設定する | - | 1: `pending_friend_message` |
| [`fusion_context`](../src/ai_game_player/fusion_context.py) | `FusionScope`, `MethodContributionReport`, `ContributionAdapter` | Issue #555: OCRの手法ごとの寄与を、判断材料と記録へつなぐ。 | 7: `decision_context`, `evidence_fusion`, `knowledge_scope`, `live_ocr_fusion`, `method_reliability` 他2 | 3: `decision_context`, `engine`, `runtime.session_composition` |
| [`guarded_safety_override`](../src/ai_game_player/guarded_safety_override.py) | `GuardedSafetyOverrideEntry`, `OverrideJournalRecord`, `GuardedSafetyOverrideStore` | Expert用GUARDED安全Policy Overrideの期限・Scope・確認履歴（Issue #520）。 | 1: `safety_tier` | - |
| [`heartbeat_diagnostic`](../src/ai_game_player/heartbeat_diagnostic.py) | `_Entry`, `HeartbeatDiagnostics` | 診断専用の経過時刻nsをlease期限と同じく休止込みで取得する | - | 1: `fail_safe_runtime` |
| [`hint_context`](../src/ai_game_player/hint_context.py) | `HintContextError`, `HintScope`, `HintStrength` | #561 版つきStage/Scene/Goal/Outcome Hint ContextとSoft/Hard区別の型・鮮度検査・適用の純粋関数。 | - | 1: `hint_refinement` |
| [`hint_refinement`](../src/ai_game_player/hint_refinement.py) | `RefinementPlan` | #562 先行Stage・前ActionのHint Contextを次の認識方法・OCR ROI・候補順位への反映案にする純粋なAdapter。 | 1: `hint_context` | - |
| [`history`](../src/ai_game_player/history.py) | `HistoryStore` | 画面観測と選択判断を追記形式のJSON履歴として管理する | 3: `atomic_json`, `journal_adapters`, `models` | 1: `engine` |
| [`improvement_path`](../src/ai_game_player/improvement_path.py) | `ImprovementRequest`, `ImprovementOutcome`, `ImprovementTicket` | 改善の部品を、ModeのLEARN/EVALUATE/PROMOTE段階で非同期に起動する口。 | 14: `artifact_store`, `challenger_evaluation`, `challenger_evaluation_models`, `challenger_promotion`, `challenger_promotion_models` 他9 | 1: `light_session` |
| [`input_modes`](../src/ai_game_player/input_modes.py) | - | (責務コメントなし) | - | 2: `action_executor`, `windows_input` |
| [`input_motion_profile`](../src/ai_game_player/input_motion_profile.py) | `Easing`, `PathStyle`, `MouseMotionProfile` | Player Input Motion Profile（操作感の時間設定）と、意味Actionの入力時間列への展開（Issue #389）。 | 3: `key_timing`, `models`, `spd_motion` | 2: `cursor_trajectory`, `windows_input` |
| [`input_origin`](../src/ai_game_player/input_origin.py) | `InputOrigin`, `SentKeyRecord` | 自己送信入力の印と、キーボードイベントの入力起源の分類（Issue #557）。 | - | 2: `fail_safe_runtime`, `windows_input` |
| [`journal_adapters`](../src/ai_game_player/journal_adapters.py) | `StagedJournalAppend`, `LegacyEventAdapter` | 旧JSON storeの公開時点を保ちながらSession Journal appendを遅延する | 1: `event_journal` | 7: `action_safety`, `decision_context`, `engine`, `execution_history`, `history` 他2 |
| [`judge_fallback`](../src/ai_game_player/judge_fallback.py) | `StageCall`, `JudgeStageResult`, `JudgeFallbackRequest` | 判断機のフォールバック連鎖（Claude CLI -> BazaarLink -> 降格）。 | 7: `bazaarlink_provider`, `bazaarlink_settings`, `consent_store`, `data_inventory`, `external_agent_registration` 他2 | - |
| [`judge_layer`](../src/ai_game_player/judge_layer.py) | `JudgeLayer`, `SyncMode`, `GameProfile` | (責務コメントなし) | - | 3: `feasibility`, `improvement_path`, `perception_stage` |
| [`key_timing`](../src/ai_game_player/key_timing.py) | `KeyTimingProfile`, `KeyPlan` | キー操作（tap・hold・chord・repeat）の時間の上限と実行計画（Issue #391）。 | 1: `spd_motion` | 2: `input_motion_profile`, `windows_input` |
| [`known_ui_cascade`](../src/ai_game_player/known_ui_cascade.py) | `CascadeStage`, `UiCascadeReference`, `UiCascadeDecision` | (責務コメントなし) | 2: `perceptual_hasher`, `screen_capture` | - |
| [`learning`](../src/ai_game_player/learning.py) | `LearningCapabilityManifest`, `LearningArtifactProvenance`, `LearningCapabilityRegistry` | (責務コメントなし) | - | 1: `learning_dataset` |
| [`learning_dataset`](../src/ai_game_player/learning_dataset.py) | `DatasetSource`, `TrainingSample`, `ExperienceTrainingDataset` | (責務コメントなし) | 2: `experience`, `learning` | 4: `challenger_update`, `challenger_update_models`, `training_diagnosis`, `training_diagnosis_models` |
| [`learning_identity`](../src/ai_game_player/learning_identity.py) | `LearningIdentityKind`, `LearningIdentityPolicy` | 未実装の意味追跡を仮定せず、profileが保証する再対応だけを区別する | 2: `decision_context`, `knowledge_scope` | 5: `knowledge_feature_adapter`, `light_adaptation`, `light_execution_projection`, `light_session`, `runtime.session_composition` |
| [`live_ocr_fusion`](../src/ai_game_player/live_ocr_fusion.py) | `LiveOcrFusionConfig`, `SessionOcrFusionAdapter` | (責務コメントなし) | 3: `evidence_fusion`, `ocr_provider`, `screen_capture` | 2: `fusion_context`, `observation_service` |
| [`live_unknownness`](../src/ai_game_player/live_unknownness.py) | `LiveUnknownnessAvailability`, `LiveUnknownnessSnapshot`, `LiveUnknownnessAdapter` | 実観測と判断結果からUnknownnessMonitor用の根拠を作り、Live Sessionの未知判定を1 Frameずつ更新する（Issue #497）。 | 4: `decision_context`, `knowledge_projection`, `models`, `unknownness` | 1: `pipeline` |
| [`local_handle_store`](../src/ai_game_player/local_handle_store.py) | `LocalHandle`, `_Entry`, `LocalHandleStore` | 同一プロセス内で資源のbytesを預かる、上限と寿命つきのLocal Handle store（Issue #448）。 | 3: `decision_provider_contract`, `inference_resource`, `inference_task_v2` | 3: `frame_ref_adapter`, `remote_resource_transfer`, `resource_envelope` |
| [`localized_change`](../src/ai_game_player/localized_change.py) | `ChangeKind`, `BatchStatus`, `LocalizedChange` | 操作前後の ChangeSnapshot を固定規則で比べ、局所要素の差分を返す。 | 2: `candidate_identity`, `change_snapshot` | 2: `effect_comparator`, `semantic_change` |
| [`loop_guard`](../src/ai_game_player/loop_guard.py) | `LoopGuard` | (責務コメントなし) | 2: `models`, `screen_similarity` | 2: `e2e_runner`, `game_session` |
| [`macro_trigger`](../src/ai_game_player/macro_trigger.py) | `TriggerReason`, `GoalEvent`, `TriggerEvidence` | (責務コメントなし) | 1: `state_class` | - |
| [`manual_mouse_diagnostics`](../src/ai_game_player/manual_mouse_diagnostics.py) | `ManualMouseDetected`, `CursorSendRecord` | 手動マウス操作を検出して入力を止めた時の診断（Issue #1192）。 | - | 1: `windows_input` |
| [`method_cost_stats`](../src/ai_game_player/method_cost_stats.py) | `StartState`, `CostBucketKey`, `CostObservation` | Issue #539: 手法・区分・ハードウェア別の実行コスト統計（待ち時間・実行時間・資源・失敗率）。 | 2: `knowledge_scope`, `method_reliability` | - |
| [`method_quality`](../src/ai_game_player/method_quality.py) | `EvidenceType`, `AddResult`, `BucketKey` | Outcome由来の手法品質と校正不確実性を増分推定する（Issue #540）。 | 2: `knowledge_scope`, `method_reliability` | - |
| [`method_reliability`](../src/ai_game_player/method_reliability.py) | `TaskCategory`, `ReliabilityKind`, `MethodKey` | Issue #553: 認識手法の信頼度プロファイルと、証拠の相関グループ化。 | 1: `knowledge_scope` | 6: `evidence_fusion`, `evidence_plan`, `fusion_context`, `method_cost_stats`, `method_quality` 他1 |
| [`metrics`](../src/ai_game_player/metrics.py) | `ExecutionMetrics`, `MetricsCalculator` | (責務コメントなし) | 1: `action_executor` | 1: `app` |
| [`model_call_record`](../src/ai_game_player/model_call_record.py) | `CallKind`, `FactState`, `Fact` | モデル呼び出しの選択と実際の実行を、Session Event Journalへ分けて記録する。 | 2: `decision_withheld`, `event_journal` | 3: `engine`, `model_call_view`, `runtime.provider_selection` |
| [`model_call_view`](../src/ai_game_player/model_call_view.py) | `ModelCallView` | Session Journalのモデル呼び出し記録を読み取り専用で表示する。 | 2: `event_journal`, `model_call_record` | - |
| [`models`](../src/ai_game_player/models.py) | `ScreenObservation`, `DetectedElement`, `ActionCandidate` | 判断元が選んだ操作、その理由、回答が基づいた画面状態を実行前検証へ渡す | - | 72: `action_executor`, `action_safety`, `app`, `application_workflow`, `applications.quality.process.performance_processing` 他67 |
| [`no_allowed_candidates_error`](../src/ai_game_player/no_allowed_candidates_error.py) | `NoAllowedCandidatesError` | 許可候補が空で、入力実行前の意思決定を中止した状態を表すValueErrorの派生型 | - | 2: `e2e_runner`, `provider` |
| [`noisy_provider`](../src/ai_game_player/noisy_provider.py) | `NoisyLanguageProvider` | 固定seedで許可候補を擬似ランダム選択し、意味を持たない理由と低確信Outcomeを返す | 3: `decision_context`, `models`, `outcome` | - |
| [`observation_freshness`](../src/ai_game_player/observation_freshness.py) | `ObservationFreshness` | 実capture metadataの有界な順序参照を固定する | 1: `models` | 5: `decision_orchestrator`, `pipeline`, `planner_2048_observation`, `planner_provider`, `planning_selection_guard` |
| [`observation_service`](../src/ai_game_player/observation_service.py) | `WindowCaptureSource`, `FrameAnalyzerFactory`, `FrameAnalyzer` | 1つのWindows window handleからSharedFrameProducerが使う画面frameを取得する | 11: `capture_geometry`, `capture_region`, `frame_analyzer`, `live_ocr_fusion`, `models` 他6 | 1: `app` |
| [`observation_source`](../src/ai_game_player/observation_source.py) | `ObservationSource`, `JsonObservationSource` | (責務コメントなし) | 1: `models` | 2: `pipeline`, `runtime.session_composition` |
| [`ocr_detector`](../src/ai_game_player/ocr_detector.py) | `OcrTextCandidateDetector` | (責務コメントなし) | 1: `models` | 2: `application_workflow`, `pipeline` |
| [`ocr_provider`](../src/ai_game_player/ocr_provider.py) | `OcrResult`, `OcrProvider`, `RecognizerOcrProvider` | (責務コメントなし) | 2: `models`, `screen_capture` | 4: `fusion_context`, `live_ocr_fusion`, `perception_stage`, `runtime.session_composition` |
| [`ocr_recognizer`](../src/ai_game_player/ocr_recognizer.py) | `TesseractOcrRecognizer` | (責務コメントなし) | 1: `screen_capture` | 1: `observation_service` |
| [`orphan_reconciler`](../src/ai_game_player/orphan_reconciler.py) | `LiveReferenceSnapshot`, `LiveReferenceSource`, `OrphanReconcilerConfig` | 1つの保持者が1時点で返す、生きているArtifact参照の集合 | 13: `admission_pending_store`, `artifact_admission`, `artifact_quarantine`, `artifact_store`, `artifact_trash` 他8 | - |
| [`pending_friend_message`](../src/ai_game_player/pending_friend_message.py) | `DropReason`, `DeliveredFriendMessage`, `TakeResult` | 保留中の友達メッセージを次回のProvider呼び出しへ1回だけ届ける有界なキュー（Issue #584）。 | 1: `friend_message` | - |
| [`perception_hook_boundary`](../src/ai_game_player/perception_hook_boundary.py) | `PerceptionHookBoundary` | 統合済み操作候補を座標なしのStageEnvelopeにしてread/inject Hookへ渡し、失敗時方針に従って判断を止める | 7: `decision_withheld`, `hook_dispatch_result`, `hook_registration`, `hook_runtime`, `models` 他2 | 1: `pipeline` |
| [`perception_stage`](../src/ai_game_player/perception_stage.py) | `PerceptionResult`, `PerceptionStage` | 高度な認識（UI認識・OCR融合・埋め込み）を非同期に実行し、snapshotに結び付けて返す段階です。 | 8: `evidence_fusion`, `frame_analyzer`, `judge_layer`, `models`, `ocr_provider` 他3 | 1: `pipeline` |
| [`perceptual_hasher`](../src/ai_game_player/perceptual_hasher.py) | `PerceptualHasher` | (責務コメントなし) | 1: `screen_capture` | 9: `experience_compaction`, `frame_analyzer`, `frame_preprocessor`, `known_ui_cascade`, `runtime.frame_preprocess_selection` 他4 |
| [`pipeline`](../src/ai_game_player/pipeline.py) | `DecisionPipeline` | 新しい画面の観測完了時刻をFailSafeRuntimeへ記録する | 32: `action_executor`, `action_safety`, `candidate_identity`, `candidate_merger`, `decision_verifier` 他27 | 4: `e2e_runner`, `light_session`, `runtime.session_composition`, `spd_session` |
| [`player_character`](../src/ai_game_player/player_character.py) | `PlayerState`, `PlayerAssetPack` | Player Seatが表示するPlayer Characterの状態を、描画方法から独立した値として定義する | - | 3: `app`, `ui.player_seat`, `ui.shell` |
| [`plugin_capability_manifest`](../src/ai_game_player/plugin_capability_manifest.py) | `PluginManifestError`, `PayloadSchemaGrant`, `InjectTarget` | Manifestの復号・検証・登録が失敗した理由を機械判定できるcodeと一緒に伝える | 3: `hook_registration`, `stage_envelope`, `stage_envelope_codec` | 2: `flow_profile_validator`, `plugin_capability_policy` |
| [`plugin_capability_policy`](../src/ai_game_player/plugin_capability_policy.py) | `PluginCapabilityDenied`, `PluginCapabilityDecision`, `_Grant` | Hookの登録・入力・出力が宣言された権限の外にあることを、機械判定できるcodeで伝える | 3: `hook_registration`, `plugin_capability_manifest`, `stage_envelope` | - |
| [`pressure_classifier`](../src/ai_game_player/pressure_classifier.py) | `WorkKind`, `ReasonCode`, `SampleStatus` | 資源の圧迫を反映した負荷分類（LIGHT・MODERATE・HEAVY・BLOCKED）とadmission（Issue #545）。 | 2: `knowledge_scope`, `resource_budget` | - |
| [`prior_compiler`](../src/ai_game_player/prior_compiler.py) | `PriorRejectionCode`, `PriorAdoption`, `PriorRejection` | マクロ判断の応答を検証し、合格なら StrategicPrior を作る PriorCompiler と理由コード。 | 3: `candidate_category`, `knowledge_scope`, `strategic_prior` | - |
| [`prior_holder`](../src/ai_game_player/prior_holder.py) | `PriorHolder` | 有効な StrategicPrior を最大1件だけ持ち、Knowledge投影の入力として渡す保持器。 | 1: `strategic_prior` | 2: `light_session`, `runtime.session_composition` |
| [`reasoner_cascade`](../src/ai_game_player/reasoner_cascade.py) | `CascadeOutcome`, `CascadeStage`, `CascadeBudget` | Reasoner Cascade Executor（安い段から順に呼び、早期終了・期限・キャンセル・呼出し上限・fallbackを扱う）（Issue #560）。 | 4: `decision_provider_contract`, `decision_reliability`, `inference_task_v2`, `reasoner_tier` | - |
| [`reasoner_profile`](../src/ai_game_player/reasoner_profile.py) | `ReasonerRole`, `ModelVerification`, `ModelBilling` | 版つきReasonerProfile（利用者が組むRoleごとのstack）の型と検証（Issue #585）。 | 4: `decision_provider_contract`, `external_agent_runner`, `inference_capability_v2`, `inference_task_v2` | 1: `reasoner_tier` |
| [`reasoner_tier`](../src/ai_game_player/reasoner_tier.py) | `ReasonerTier`, `RiskLevel`, `ReasonerSignal` | Reasoner Tier契約（Tier0〜4の意味）と登録Modelの決定論的な配置判定（Issue #559）。 | 4: `decision_provider_contract`, `inference_capability_v2`, `inference_task_v2`, `reasoner_profile` | 1: `reasoner_cascade` |
| [`recovery_controller`](../src/ai_game_player/recovery_controller.py) | `_RecoveryEpisode`, `RecoveryController` | 1つのSelf-Check異常に対するRecoveryの進行をController内部で保持する | 2: `recovery_models`, `self_check_models` | 1: `recovery_session_adapter` |
| [`recovery_models`](../src/ai_game_player/recovery_models.py) | `RecoveryAction`, `RecoveryState`, `RecoveryReason` | Recovery Controllerが呼出側へ要求する次の行動を表す | - | 3: `pipeline`, `recovery_controller`, `recovery_session_adapter` |
| [`recovery_session_adapter`](../src/ai_game_player/recovery_session_adapter.py) | `RecoveryJournal`, `RecoverySessionAdapter` | Recovery記録に必要なEvent Journalのappend契約を表す | 3: `recovery_controller`, `recovery_models`, `self_check_models` | 1: `pipeline` |
| [`region_detector`](../src/ai_game_player/region_detector.py) | `ConfiguredRegionDetector` | (責務コメントなし) | 1: `models` | - |
| [`remote_resource_transfer`](../src/ai_game_player/remote_resource_transfer.py) | `ResourceWorker`, `RemoteTransferError`, `TransferRecord` | 大きい資源をWorkerへ上限つきで渡す、内容hash指定の転送Adapter（Issue #572）。 | 7: `consent_store`, `data_inventory`, `decision_provider_contract`, `inference_resource`, `inference_task_v2` 他2 | - |
| [`remote_transmission`](../src/ai_game_player/remote_transmission.py) | `RemoteTransmissionDenied`, `RemoteTransmissionGate` | 端末外への送信を、送信直前にCore側で検査する関門（Issue #226）。 | 2: `consent_store`, `data_inventory` | 4: `judge_fallback`, `provider`, `remote_resource_transfer`, `runtime.provider_selection` |
| [`replay_reservoir`](../src/ai_game_player/replay_reservoir.py) | `ReplayReservoirError`, `ReplayReservoirPolicy`, `ReservoirCandidate` | 固定容量のReplay Reservoirを、保存価値・下限・上限・bytesから決定論的に選ぶ（Issue #796）。 | 1: `retention_value` | 1: `experience_compaction` |
| [`resource_budget`](../src/ai_game_player/resource_budget.py) | `Preset`, `OperationClass`, `ResourceAmount` | 版付きResourceBudgetと、Auto・Lightweight・Balanced・Performance Presetの解決契約（Issue #544）。 | 2: `atomic_json`, `knowledge_scope` | 1: `pressure_classifier` |
| [`resource_envelope`](../src/ai_game_player/resource_envelope.py) | `ResourceEnvelope`, `_Lease`, `ResourceEnvelopeTable` | 版つきの資源封筒（ResourceEnvelope v1）と、lease単位の寿命を管理する表（Issue #570）。 | 4: `decision_provider_contract`, `inference_resource`, `inference_task_v2`, `local_handle_store` | - |
| [`run_control`](../src/ai_game_player/run_control.py) | `ExecutionCancelled`, `RunController` | 停止または再開で失効した実行を表す | 1: `safety_guard` | 14: `app`, `application_workflow`, `bounded_planner`, `decision_provider_adapter`, `e2e_runner` 他9 |
| [`safety_guard`](../src/ai_game_player/safety_guard.py) | `SafetyState`, `SafetyGuardConfig`, `TargetState` | 既定の緊急停止監視が動いていることを保証する | 1: `models` | 5: `action_executor`, `applications.quality.process.performance_processing`, `bundle_self_check`, `pipeline`, `run_control` |
| [`safety_tier`](../src/ai_game_player/safety_tier.py) | `SafetyTier`, `PolicyAuthority`, `PolicyOperation` | 安全機能の階層分類（LOCKED/GUARDED/OPTIONAL）と版つきPolicy契約（Issue #518）。 | 2: `stage_envelope`, `stage_envelope_codec` | 1: `guarded_safety_override` |
| [`safety_vocabulary`](../src/ai_game_player/safety_vocabulary.py) | - | 利用者がゲームごとに内容を確認して許可した表示を保存・読込する（Issue #504）。 | 2: `atomic_json`, `semantic_risk` | 1: `action_safety` |
| [`self_check`](../src/ai_game_player/self_check.py) | `SelfCheckMonitor` | ゲーム固有presetに依存せず、step履歴から異常兆候を検出する | 1: `self_check_models` | 1: `self_check_session_adapter` |
| [`self_check_models`](../src/ai_game_player/self_check_models.py) | `SelfCheckCategory`, `SelfCheckSeverity`, `SelfCheckConfig` | deterministicなSelf-Check検出項目を識別する | 2: `decision_context`, `outcome_models` | 6: `pipeline`, `recovery_controller`, `recovery_session_adapter`, `self_check`, `self_check_session_adapter` 他1 |
| [`self_check_session_adapter`](../src/ai_game_player/self_check_session_adapter.py) | `SelfCheckSessionAdapter` | (責務コメントなし) | 3: `execution_receipt`, `self_check`, `self_check_models` | 1: `pipeline` |
| [`semantic_change`](../src/ai_game_player/semantic_change.py) | `ElementRole`, `GoalDirection`, `Category` | #684 の局所差分へ、host 登録の profile で分かる範囲の意味を固定規則で付ける。 | 2: `change_snapshot`, `localized_change` | 1: `effect_comparator` |
| [`semantic_risk`](../src/ai_game_player/semantic_risk.py) | `RiskSignal`, `SemanticRiskEscalator`, `SemanticRiskLexicon` | 操作候補の意味上の危険を、言語辞書と構造化Evidenceから分類する（Issue #504）。 | 1: `models` | 2: `action_safety`, `safety_vocabulary` |
| [`session_transition_executor`](../src/ai_game_player/session_transition_executor.py) | `_Abort`, `_Run`, `TransitionExecutor` | 条件判定の行動（COMPLETE / STOP / RESTART_SESSION / RESTART_APP）を安全に実行する。 | 2: `condition_list_model`, `session_transition_model` | - |
| [`session_transition_model`](../src/ai_game_player/session_transition_model.py) | `LaunchProfile`, `ProcessRef`, `WindowRef` | Session終了・再起動の遷移で使う型と、実環境へつなぐAdapterの契約。 | 1: `condition_list_model` | 1: `session_transition_executor` |
| [`shared_frame_producer`](../src/ai_game_player/shared_frame_producer.py) | `SharedFrameProducer` | capture threadの最新集計をimmutable snapshotで返す | 3: `frame_stream`, `frame_subscriber`, `screen_capture` | 1: `observation_service` |
| [`simulation_provider`](../src/ai_game_player/simulation_provider.py) | `SimulationKey`, `SimulationProvider` | 異なる状態型を同じRegistryで混ぜずに参照する型付きキー | 1: `transition_model` | - |
| [`stage_envelope`](../src/ai_game_player/stage_envelope.py) | `StageEnvelopeError`, `StageEnvelope` | session・trace・envelope等の外部生成IDとして受け付ける文字列を制限する | 1: `experience` | 11: `flow_profile`, `flow_profile_validator`, `hook_dispatch_result`, `hook_envelope`, `hook_registration` 他6 |
| [`stage_envelope_codec`](../src/ai_game_player/stage_envelope_codec.py) | - | 検証済みEnvelopeを、言語をまたいで同じ値として読めるcanonical JSONのUTF-8 bytesへ変換する | 1: `stage_envelope` | 4: `flow_profile`, `hook_runtime`, `plugin_capability_manifest`, `safety_tier` |
| [`state_class`](../src/ai_game_player/state_class.py) | `StateClassifier` | (責務コメントなし) | 1: `perceptual_hasher` | 1: `macro_trigger` |
| [`strategic_prior`](../src/ai_game_player/strategic_prior.py) | `MacroBinding`, `StrategicPrior`, `EphemeralEvidence` | マクロ判断の応答から作る、短命で助言だけの StrategicPrior と、ミクロ層へ渡す一時 evidence。 | 2: `candidate_category`, `knowledge_scope` | 6: `knowledge_feature_adapter`, `light_adaptation`, `light_session`, `prior_compiler`, `prior_holder` 他1 |
| [`temporal_element_fusion`](../src/ai_game_player/temporal_element_fusion.py) | `FusionMode`, `ElementStatus`, `ReportStatus` | Associate UI elements across a FrameWindow and fuse them without reading pixels. | 4: `candidate_identity`, `frame_stream`, `frame_window`, `models` | - |
| [`temporal_target_tracker`](../src/ai_game_player/temporal_target_tracker.py) | `TrackState`, `TrackingUpdate`, `ClickDecision` | (責務コメントなし) | 2: `candidate_identity`, `models` | - |
| [`terminal_context`](../src/ai_game_player/terminal_context.py) | `TerminalEvidenceContext` | (責務コメントなし) | - | 2: `outcome_detectors`, `outcome_fusion` |
| [`training_diagnosis`](../src/ai_game_player/training_diagnosis.py) | - | Experience episode群からcaseを抽出し、診断報告を作る | 5: `experience`, `knowledge_update_sample`, `learning_dataset`, `training_diagnosis_models`, `training_diagnosis_policy` | 1: `improvement_path` |
| [`training_diagnosis_models`](../src/ai_game_player/training_diagnosis_models.py) | `DiagnosisCase`, `ComponentAttribution`, `CaseDiagnosis` | 一つの実行操作について診断に使う型付き信号を保持する | 4: `knowledge_scope`, `knowledge_update_sample`, `learning_dataset`, `training_diagnosis_policy` | 4: `challenger_evaluation_models`, `challenger_update`, `challenger_update_models`, `training_diagnosis` |
| [`training_diagnosis_policy`](../src/ai_game_player/training_diagnosis_policy.py) | `TrainingDiagnosisPolicy` | 二つの確定度のうち弱い方を返し、文脈eventによる格上げを防ぐ | - | 3: `improvement_path`, `training_diagnosis`, `training_diagnosis_models` |
| [`transition_model`](../src/ai_game_player/transition_model.py) | `ActionTransition`, `ChanceOutcome`, `TransitionModel` | 確定操作の結果を確率遷移前の値として表す | - | 6: `belief_estimator`, `belief_prediction`, `expectimax_search`, `game_2048_transition`, `planning_contract` 他1 |
| [`ui`](../src/ai_game_player/ui/__init__.py) | - | Presentation components for the desktop application. | - | 4: `app`, `ui.player_seat`, `ui.shell`, `ui.tooltip` |
| [`ui_embedding`](../src/ai_game_player/ui_embedding.py) | `EmbeddingVector`, `EmbeddingProvider`, `GridVisualEmbeddingProvider` | (責務コメントなし) | 3: `models`, `screen_capture`, `ui_recognition` | 2: `embedding_retrieval`, `perception_stage` |
| [`ui_recognition`](../src/ai_game_player/ui_recognition.py) | `UiDetectorProvider`, `DetectorProviderAdapter`, `UiProviderConfig` | (責務コメントなし) | 2: `models`, `screen_capture` | 2: `perception_stage`, `ui_embedding` |
| [`unknown_action_policy`](../src/ai_game_player/unknown_action_policy.py) | `UnknownActionKind`, `AdmissionVerdict`, `ConstraintStatus` | #206 OS安全とゲーム内リスクを分け、未知の場面でACT・EXPLORE・OBSERVE_MORE・ABSTAIN・STOPを選ぶ純粋な方針。 | 5: `belief_validation`, `planning_outcome`, `planning_policy_contract`, `planning_risk`, `unknownness` | - |
| [`unknownness`](../src/ai_game_player/unknownness.py) | `UnknownnessType`, `UnknownnessScope`, `UnknownnessEvidence` | 判断の不確かさを示す観測原因を、保存・集計で共通の名前にする | - | 4: `live_unknownness`, `pipeline`, `unknown_action_policy`, `unknownness_recovery_bridge` |
| [`unknownness_recovery_bridge`](../src/ai_game_player/unknownness_recovery_bridge.py) | - | (責務コメントなし) | 2: `self_check_models`, `unknownness` | 1: `pipeline` |
| [`window_selector`](../src/ai_game_player/window_selector.py) | `WindowInfo`, `WindowsWindowSelector` | 対象ウィンドウをHWNDと所有PIDで識別する | 1: `windows_abi` | 1: `app` |
| [`windows_abi`](../src/ai_game_player/windows_abi.py) | - | ctypesがC intと解釈しないようWin32関数の引数・戻り値を宣言する | - | 3: `screen_capture`, `window_selector`, `windows_input` |
| [`windows_input`](../src/ai_game_player/windows_input.py) | `WindowsInputExecutor` | 入力送信に使うuser32関数を取得し、Windows ABIの型を設定する | 10: `action_executor`, `cursor_trajectory`, `fail_safe_runtime`, `input_modes`, `input_motion_profile` 他5 | 2: `action_executor`, `light_session` |
| [`world_model_hypotheses`](../src/ai_game_player/world_model_hypotheses.py) | - | 観測と反例から、操作と状態遷移の力学仮説を生成・更新する純粋な契約。 | 3: `evaluation_signals`, `knowledge_scope`, `world_model_hypothesis_types` | - |
| [`world_model_hypothesis_types`](../src/ai_game_player/world_model_hypothesis_types.py) | `Operator`, `DeltaKind`, `HypothesisStatus` | 力学仮説の型定義です。更新規則は world_model_hypotheses にあります。 | 2: `evaluation_signals`, `knowledge_scope` | 1: `world_model_hypotheses` |
| [`world_state_hypothesis`](../src/ai_game_player/world_state_hypothesis.py) | `HypothesisOrigin`, `TypedStateRef`, `WorldStateHypothesis` | 観測から作る仮説、未観測の予測、後続のposteriorを区別する | 2: `belief_contract`, `belief_validation` | 8: `belief_candidate_store`, `belief_estimator`, `belief_prediction`, `belief_snapshot`, `bounded_planner` 他3 |
