# Close済みのRuntime・Safety・Journal手法の受入条件と実行経路の監査（#798）

## 結論

停止、入力ガード、Fail-safe、Session、Journalの主な部品は、GUIの通常経路から呼ばれています。対象18 Issueの受入条件124行は、満たすが119行、満たさないが4行、確認不能が1行です（#33に関連行を1行追加しています）。主な不足は次のとおりです。

- GUIの経路は、古い画面frameでもFail-safeの「新しい観測」の時刻を更新します（P1）。
- F12の背景監視threadは、最初の1回を検出すると終了し、再開しません（P2）。GUIはTkのpollingでF12を別に監視します。
- SafetyGuardの「進捗なし」の制限は、GUIから進捗が記録されないため働きません。
- SafetyGuardの判定はSession Journalに入りません（#502、PR #1143で変更中）。実行結果のeventには、判断と結ぶ`snapshot_id`がありません（P3）。
- Capability ManifestとResolver（#219、#220）、Experience Reader（#168）は、本番経路から使われません。
- Native前処理（#204）は、環境変数を指定した時だけ使う非defaultの経路です。
- 2048のAdapterとCampaign Runner（#246、#247）は、CIと開発ツールだけが使います。Release用の1800秒の実行記録は確認できません。

新しいIssueは作っていません。Open Issueが見つからない不足は、末尾の「後続候補」に挙げます。親は#505です。

## 条件

- 日付: 2026-12-26
- 対象コミット: `0e4d5ae`（`origin/main`）。行番号はこのコミットのものです。
- 開いているPR #1143（Journal）と#1156（安全判定、Draft）の内容は、判定に含めません。
- 環境: Windows 10、Python 3.14。
- 対象Issue: #29、#30、#33、#40、#87、#88、#145、#146、#147、#168、#204、#219、#220、#246、#247、#258、#261、#262。
- 方法: Issueの完了条件を1行ずつ取り、実装、本番の呼び出し元、試験の順に確かめました。呼び出し元は`src/`と`tools/`の検索で確かめました。

### 判定と分類

判定は「満たす」「満たさない」「確認不能」の3つです。条件の能力が成り立つかを示します。本番で働くかは分類で示します。

| 分類 | 意味 |
|---|---|
| Runtime | GUIの通常経路から届く |
| Optional | 非defaultの設定をした時だけ届く |
| Core | 部品と試験はあるが、本番経路から届かない |
| Tool | CIまたは開発ツールだけが使う |
| Mismatch | 届くが、条件の趣旨を満たさない |

「CI」は、GitHub Actionsの成功を根拠にした行です。実機・実ゲームでの能力評価ではありません。

## Runtimeの呼び出し経路

以下のpathは`src/ai_game_player/`を省きます。

| 段階 | 経路 |
|---|---|
| Application | `app.py:147`、`:150`、`:347` |
| Session | `game_session.py:99` → `app.py:434` → `application_workflow.py:191` → `runtime/session_composition.py:807`、`:506` |
| Capture | `app.py:541`、`:843` → `observation_service.py:178`、`:303` → `shared_frame_producer.py:34` |
| Decision | `pipeline.py:449` → `pipeline.py:292` → `engine.py` |
| Verifier・Safety | `pipeline.py:449`内の`safety_evaluator.evaluate`と信頼度の判定（`action_safety.py`はPR #1156で変更中） |
| Input | `action_executor.py:175` → `:181`（SafetyGuard）→ `:212`（Fail-safe）→ `windows_input.py` |
| Outcome | `engine.py:550`（`complete_execution_observation`） |
| Journal | `runtime/session_composition.py:923` → `journal_adapters.py:57` |

確認した横断項目は次のとおりです。

| 項目 | 結果 |
|---|---|
| Clock・Stop | SafetyGuardはmonotonic時刻。Fail-safeのleaseは`time.time`（`fail_safe_runtime.py:533`）。StopはRunControllerの世代で古い判断を捨てる。lease期限は実時刻の比較（下の行） |
| 壁時計の巻き戻し | 外部watchdogは`time.time()`と期限を比べる（`fail_safe_runtime.py:1329`、`:1362`）。時計が戻ると、その分だけlease切れの停止が遅れる。コードで確認、実測なし |
| Session generation | `RunController.start`が世代を進め、`pipeline.py`が判断・履歴の公開前に検査する。Runtime |
| Buffer ownership | `SessionResourceRegistry`はstepの範囲を管理するが、`resources.acquire`を呼ぶ本番codeは検索で見つからない。Core（#786） |
| Journal correlation | 判断と安全評価は`snapshot_id`を持つ。`execution.result`は持たない（P3） |
| Native preprocess | 既定はPython（`runtime/frame_preprocess_selection.py:113`）。Optional（#380） |
| Capability Resolver | Sessionの生成はProvider名の辞書（`runtime/session_composition.py:792`）。Resolverは未使用（#498） |
| 各Stageの軽量Method選択 | 前処理の選択だけを確認した。Stage全体の選択は本番にない（#411） |

## 試験の実行結果

`python -m pytest tests/test_<名前>.py -q -p no:cacheprovider`を1ファイルずつ実行しました。次の41ファイルは、すべて終了コード0です。一部にskipがあります。

safety_guard、action_executor、fail_safe_runtime、fail_safe_heartbeat_diagnostics、fail_safe_initial_observation_grace、fail_safe_lease_renewal、fail_safe_ledger_release、fail_safe_numeric_boundaries、fail_safe_suppressed_diagnostics、pipeline、pipeline_execute、game_session、app_session_safety、app_stop_paths、session_composition、observation_service、observation_freshness、shared_frame_producer、frame_stream、frame_subscriber、frame_analyzer、capture_region、event_journal、journal_adapters、experience、frame_preprocess_selection、native_runtime、capability_manifest、composition_resolver、game_2048_adapter、campaign_runner、campaign_loop、2048_campaign、e2e_runner、live_execution_validation、application_workflow、windows_input、run_control、loop_guard、outcome_fusion、execution_outcome_attribution。

`run_control`は警告が1件出ました。

ローカルでは、Nativeのbuild、CTest、Windows実入力、2048 campaignを実行していません。CIは、対象コミットの親`c36fcf1`で`language-ci`（run 51724490817）、`fail-safe-ci`（51724490863）、`safety-ci`（51724490829）、`tests`（51724490779）が成功しています。対象コミット`0e4d5ae`のrunは、確認した時点で待機中でした。

## 元IssueとMerged PR

| Issue | PR | Issue | PR |
|---|---|---|---|
| #29 | #63 | #168 | #309 |
| #30 | #130 | #204 | #329 |
| #33 | #131 | #219 | #304 |
| #40 | #135 | #220 | #305 |
| #87 | #195 | #246 | #455 |
| #88 | #196 | #247 | #456 |
| #145 | #316 | #258 | #394 |
| #146 | #396 | #261 | #330 |
| #147 | #378 | #262 | #379 |

## 受入条件の台帳

### #29 単一snapshot

| 受入条件 | 判定・分類 | 根拠 | 試験 |
|---|---|---|---|
| 1回の実行で`read()`は1回 | 満たす・Runtime | `pipeline.py:449`。Planner providerは実入力の直前に意図して再取得する（`requires_fresh_selection`） | pipeline_execute（`read_count == 1`） |
| 判断と実行の候補集合が同一 | 満たす・Runtime | `step_with_candidate`が返す実体を実行する | pipeline_execute |
| readごとに変わるSourceでもずれない | 満たす・Runtime | 同上 | pipeline_execute |
| OCR統合候補でも正しく実行 | 満たす・Runtime | `application_workflow.py:358`、`pipeline.py`の統合 | pipeline_execute、application_workflow |
| dry-runとliveの既存挙動 | 満たす・Runtime | `action_executor.py:175` | action_executor、pipeline_execute |
| unit testの追加 | 満たす | 上記 | 同上 |

### #30 実ゲームE2E

| 受入条件 | 判定・分類 | 根拠 | 未達の扱い |
|---|---|---|---|
| 対象の固定と手順の文書化 | 満たす・Tool | `doc/E2E受入試験手順.md` | |
| 候補JSONの手修正なしで開始 | 満たす・Tool | `tools/run_windows_e2e.py`は画像候補を作る。ただし`:141`、`:172`でsampleの状態fileを使い候補を1つに絞る。画面だけの選択ではない（このfileはPR #1156で変更中） | |
| 閉loopが自動で連続 | 満たす・Tool | `e2e_runner.py`、`campaign_execution.py:23` | |
| Windows実入力を1回以上 | 満たす・Tool（CI） | `language-ci`のWindows E2E job | |
| 10分以上、または定義した区切り | 満たす・Tool（CI） | 2048 campaignのPR profileは600秒。PR #456の記録は601秒。GUIの通常経路で10分続けた記録は確認できない | 後続候補8 |
| 各stepの追跡 | 満たす・Tool | E2E traceとcampaignのJSONL。GUIのJournalは実行結果の相関がない（P3） | #502 |
| 停止理由がログで分かる | 満たす・Runtime | `game_session.py:264`、`app.py:1354` | |
| 対象window喪失・利用者停止で安全停止 | 満たす・Runtime | `action_executor.py:175`以降、`app.py:693` | |
| blockerを個別Issueへ分離 | 満たす | #459などがある | |

### #33 SafetyGuard

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| 全ActionがSafetyGuardを通る | 満たす・Runtime | `action_executor.py:181`。SPDのX11入力は標準Sessionに未接続（#947） | action_executor |
| 対象外window・PID・client areaを拒否 | 満たす・Runtime | `safety_guard.py:474`ほか | safety_guard |
| 危険key・不正Action・異常repeat/rateを拒否 | 満たす・Runtime | `safety_guard.py:375`。拒否は実行して確認した（P4）。「進捗なし」は下の行 | safety_guard |
| （関連）進捗なしの検出との接続 | 満たさない・Mismatch | `record_progress`は`pipeline.record_safety_outcome`（`:882`）から呼ばれる。その呼び出し元は`e2e_runner.py:199`と`tools/run_2048_campaign.py:1107`だけで、GUIの経路にはない | 後続候補3 |
| key holdの最大時間 | 満たす・Runtime | `safety_guard.py:448` | safety_guard |
| 推論停止中でもEmergency Stop | 満たす・Runtime | TkのpollingがF12を監視する（`app.py:693`）。背景監視は1回で終了する（P2） | 後続候補2、#556 |
| 例外時はblock | 満たす・Runtime | `safety_guard.py:411` | safety_guard |
| block理由をログで追跡 | 満たす・Runtime | `safety_guard.jsonl`（`pipeline.py:237`）。Journalには入らない | #502、PR #1143で変更中 |
| Alt+Tab、再起動、1000回click、不正座標の試験 | 満たす | `test_safety_guard.py`の該当試験 | safety_guard |

危険操作の意味的な判定は#33の非対象です。#504とPR #1156で変更中です。F12固定denyの扱いは#557が持ちます。

### #40 Fail-safe Runtime

GUIでは、実入力かつ対象windowがある時だけ有効です（`action_executor.py:141`）。

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| AI本体のcrashでlease切れ停止 | 満たす・Runtime | 別processのwatchdog（`fail_safe_runtime.py:465`） | `run_fail_safe_ci.py`（CI） |
| 通信・capture・target喪失でAction拒否 | 満たさない・Mismatch | targetとleaseは検査する。captureはGUI経路で古いframeも新しい観測と記録する（`pipeline.py:329`、P1） | 後続候補1 |
| key・mouse holdの最大TTL | 満たす・Runtime | `fail_safe_runtime.py:289`、`:355` | fail_safe_ledger_release |
| stale・重複Actionの拒否 | 満たす・Runtime | 古い判断はRunControllerの世代で拒否する。`check_command`（`:866`）のcommandは実行の直前に作るため、判断時刻の古さは見ない | fail_safe_runtime |
| 起動時にACTIVEを復元しない | 満たす・Runtime | `fail_safe_runtime.py:577`付近 | fail_safe_runtime |
| 回復後の明示re-arm | 満たす・Runtime | 利用者が実行を押すと新しいSessionの最初のstepでrearmする（`pipeline.py:463`）。回復専用の確認操作はない | 後続候補7 |
| critical stateのcrash-consistent保存 | 満たす・Runtime | `fail_safe_runtime.py:159`（fsyncとreplace） | fail_safe_runtime |
| watchdogはLLM・GPUなしで停止 | 満たす・Runtime | watchdogは状態fileだけを読む | CI |
| process kill・OOM・network・disk故障の注入試験 | 満たす（CI） | OOMは親processの喪失で模擬。networkはleaseの喪失。diskは単体試験 | fail_safe_*。実OOMは未確認 |

### #87 Native検証

| 受入条件 | 判定・分類 | 根拠 |
|---|---|---|
| `ctest`で実行できる | 満たす（CI） | `language-ci.yml:218` |
| UbuntuのASan・UBSan | 満たす（CI） | `language-ci.yml:229-241`、`native/CMakeLists.txt` |
| Windows Native test | 満たす（CI） | `language-ci.yml`のnative matrix、`safety-ci.yml` |
| static analyzer | 満たす（CI） | GCC analyzerとclang-tidy（`language-ci.yml:271`） |
| FFI contract test | 満たす（CI） | `native/tests/c_abi_test.c`、`runtime_api_test.cpp` |
| warning policyの定義 | 満たす | `native/CMakeLists.txt`の`/W4`、`-Wall -Wextra -Wpedantic`、analyzerの`-Werror` |
| sanitizer失敗の調査用artifact | 満たす（CI） | `language-ci.yml:242` |

MSVC 19.51でのbuild失敗は#603、WGC testの不安定は#1123が持ちます。

### #88 回帰とcoverage

| 受入条件 | 判定・分類 | 根拠 |
|---|---|---|
| Python coverageをCIで取得 | 満たす（CI） | `tests.yml:119-150` |
| branch coverageの確認 | 満たす | `pyproject.toml`の`branch = true` |
| reportのartifact | 満たす（CI） | `tests.yml`の`python-coverage-reports` |
| 回帰試験の原則をPR policyへ反映 | 満たす | `.github/pull_request_template.md`の「Regression coverage」 |
| 回帰試験から元Issueを追跡 | 満たす | 同templateの「Related issue」と試験名。機械的な検査はない |
| baselineと低下時の扱い | 満たす | `fail_under = 70.0`、`doc/ワークフロー/ワークフロー.md:196` |
| 重要領域の未検証branchの把握 | 満たす | `coverage report --show-missing`。Safety専用の閾値はない |
| Native coverageの導入可否の評価 | 満たす | `doc/ワークフロー/ワークフロー.md:197` |

### #145 GameSessionController

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| Tkなしでstart・step・stop | 満たす | `game_session.py:99` | game_session |
| 連続loopの制御 | 満たす・Runtime | `game_session.py:246`。間隔の固定は#506（PR #1154で変更中） | game_session |
| 取消とerrorの状態 | 満たす・Runtime | `game_session.py:264` | game_session |
| GUIがloopを直接持たない | 満たす・Runtime | `app.py:347`。旧互換経路の削除は#381 | app_stop_paths |
| 既存挙動の回帰test | 満たす | 上記 | app_session_safety |
| 連続SessionでPipelineを毎step作らない | 満たす・Runtime | `runtime_factory`はstart時だけ。手動の1stepは押すたびにSessionを作り直す（`app.py:1404`） | 後続候補6 |
| 前回のOutcomeと状態をstep間で保持 | 満たす・Runtime | 連続loopでは同じengineが持つ。手動の1stepではmemory上の状態を引き継がない | 後続候補6 |
| Start・Stop・Restartのlifecycle | 満たす・Runtime | `game_session.py`の`start`と`stop` | game_session |
| 終了時にresourceを一括解放 | 満たす・Runtime | `runtime/session_composition.py:699` | session_composition |
| fake runtimeのlifecycle test | 満たす | 上記 | game_session |

### #146 ObservationService

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| Application外でObservationを生成 | 満たす・Runtime | `observation_service.py:90`、`:178` | observation_service |
| captureと認識のFake化 | 満たす | 同classの注入引数 | observation_service |
| stale・empty・error処理 | 満たす・Runtime | `observation_service.py`の`_get_latest_frame_packet`。取得時の検査であり、実行時の古さはP1 | observation_service |
| UIがcapture詳細を扱わない | 満たす・Runtime | UIはROI設定とwindow handleを渡すだけ | capture_region |
| unit test | 満たす | 上記 | observation_service |
| shared producerから生成 | 満たす・Runtime | `observation_service.py:303` | observation_service |
| 遅い認識がcaptureを止めない | 満たす・Runtime | LATEST購読と別thread | shared_frame_producer |
| frame_idと時刻がEvent Journalと対応 | 満たさない・Mismatch | Journalの封筒の`frame_id`はすべて空（P3）。値は`decision.history`のpayload内だけにある | 後続候補5、#263 |

### #147 Runtime Composition

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| Application外でruntimeを生成 | 満たす・Runtime | `runtime/session_composition.py:773`、`:807` | session_composition |
| Provider差替え | 満たす・Runtime | `provider_factories`の注入。GUIは固定の2名（`:792`） | session_composition。#498 |
| 初期化errorをUIへ返す | 満たす・Runtime | 例外が`app.py`の`messagebox`へ届く | session_composition |
| lifecycleとcleanupの定義 | 満たす・Runtime | `runtime/session_composition.py:506`、`:699` | session_composition |
| unit test | 満たす | 上記 | session_composition |
| componentのscopeを明示 | 満たす | Application単位の評価器と、Session単位のProvider・Pipeline・Journal | session_composition |
| Session単位のcomponentをstepごとに作らない | 満たす・Runtime | 連続loop。手動の1stepは#145の行と同じ | session_composition |
| 終了順序の定義 | 満たす・Runtime | resource → adaptation → executor → provider → retention → journal | session_composition |
| 部分初期化失敗のcleanup | 満たす・Runtime | `create_session_runtime`の例外処理 | session_composition、journal_adapters |

### #168 Experience Reader

`JsonlExperienceReader`を使う本番codeはありません。`runtime/retention_adapter.py`は同じ規則でbytesを読むだけです。正本のEpisodeを書く本番経路も、検索では見つかりません。

| 受入条件 | 判定・分類 | 根拠 | 未達の扱い |
|---|---|---|---|
| 任意stepを読める | 満たす・Core | `experience_reader.py:30` | 後続候補4 |
| snapshotとdeltaの再構築 | 満たす・Core | `experience_reader.py:77` | 同上 |
| 旧schemaのmigration | 満たす・Core | `experience_reader.py:170` | 同上 |
| 壊れた末尾からの回復 | 満たす・Core | `JsonlExperienceReader`の読込 | 同上 |
| artifact参照の整合性検査 | 満たす・Core | `experience_reader.py:163` | 同上 |
| 互換性test | 満たす | experience | |

### #204 Native前処理

| 受入条件 | 判定・分類 | 根拠 | 未達の扱い |
|---|---|---|---|
| coarse native API | 満たす・Optional | `native/include`と`runtime_api.cpp` | #380 |
| Python per-pixel走査の回避 | 満たす・Optional | `observation_service.py:458`。`KADOKA_FRAME_PREPROCESS_BACKEND`を指定した時だけ | #380 |
| mean・hash・regionをbatchで返す | 満たす・Optional | 同上 | #380 |
| Python fallback | 満たす・Runtime | `runtime/frame_preprocess_selection.py:316` | |
| native unit test | 満たす（CI） | `runtime_api_test.cpp:57` | |
| #264でparity・performanceを検証可能 | 確認不能 | #264はOpen。gateの完了を確認できない | #264 |

### #219 Capability Manifest

| 受入条件 | 判定・分類 | 根拠 | 未達の扱い |
|---|---|---|---|
| manifest schema | 満たす・Core | `runtime/manifest.py:24` | #498 |
| capabilityと依存の宣言 | 満たす・Core | 同上 | #498 |
| 非互換versionの拒否 | 満たす・Core | 同上 | #498 |
| fallbackの表現 | 満たす・Core | 同上 | #498 |
| validation test | 満たす | capability_manifest | |

### #220 Composition Resolver

| 受入条件 | 判定・分類 | 根拠 | 未達の扱い |
|---|---|---|---|
| capabilityからproviderを解決 | 満たす・Core | `runtime/composition.py:52` | #498 |
| fallback chain | 満たす・Core | 同上 | #498 |
| 使えない理由を返す | 満たす・Core | 同上。UIには届かない | #498 |
| lifecycle cleanup | 満たす・Core | 同上 | #498 |
| fake providerでのtest | 満たす | composition_resolver | |

### #246 2048 Screen Adapter

GUIはこのAdapterを使いません。`tools/run_2048_campaign.py:125`が使います。

| 受入条件 | 判定・分類 | 根拠 |
|---|---|---|
| 画面から盤面を得る | 満たす・Tool | `game_2048_adapter.py:30` |
| scoreとgame-overの検出 | 満たす・Tool | 同上 |
| 4方向候補の自動生成 | 満たす・Tool | 同上 |
| confidenceの保持 | 満たす・Tool | 同上 |
| screenshot fixtureの試験 | 満たす | game_2048_adapter |

### #247 Campaign Runner

| 受入条件 | 判定・分類 | 根拠 | 未達の扱い |
|---|---|---|---|
| durationの指定 | 満たす・Tool | `campaign_execution.py:23` | |
| game over後に次episode | 満たす・Tool | 同上 | campaign_runner |
| 停止とhard failureの分類 | 満たす・Tool | 同上 | 不安定は#1078 |
| metrics・trace・reportの保存 | 満たす・Tool | `tools/run_2048_campaign.py:1394` | |
| `pr`600秒と`release`1800秒の選択 | 満たす・Tool | `tools/run_2048_campaign.py:1312`。workflowは`pr`だけ。1800秒の実行記録は確認不能 | #249 |
| `CampaignEpisode`契約で分離 | 満たす・Tool | `campaign_contract.py` | |

### #258 Shared Frame Producer

GUIの本番の購読者は、観測用のLATEST 1件だけです。

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| 複数consumerへ配信 | 満たす・Core | `shared_frame_producer.py:83`。本番の2件目はない | shared_frame_producer。#254 |
| bounded queue | 満たす・Runtime | `subscribe`の`max_pending` | shared_frame_producer |
| latest sampling | 満たす・Runtime | `observation_service.py:303` | observation_service |
| dropped frameのmetrics | 満たす・Core | producerと購読者が数える。表示や記録をする本番codeはない | shared_frame_producer |
| 遅いconsumerでproducerが無制限に止まらない | 満たす・Runtime | bounded queueとdrop | shared_frame_producer |
| concurrency test | 満たす | 上記 | shared_frame_producer |

### #261 Event Journal

| 受入条件 | 判定・分類 | 根拠 | 試験 |
|---|---|---|---|
| version付きenvelope | 満たす・Runtime | `event_journal.py:111` | event_journal |
| append-safe backend | 満たす・Runtime | SQLite WAL（`event_journal.py:253`） | event_journal |
| partial tail recovery | 満たす・Runtime | 同上 | event_journal |
| sequenceとcorrelation | 満たす・Runtime | 欄はある。埋まる範囲はP3 | event_journal |
| 30分相当のbenchmark | 満たす・Tool | `tools/benchmark_event_journal.py`（下の性能） | benchmarkは終了コード0 |
| unit test | 満たす | 上記 | event_journal |

### #262 Journal移行

| 受入条件 | 判定・分類 | 根拠 | 試験・未達の扱い |
|---|---|---|---|
| Decision・Execution・Safety・Outcomeを追記 | 満たさない・Mismatch | 判断、実行、Action Safety評価は追記する。SafetyGuardの判定は追記しない | #502、PR #1143で変更中 |
| 旧fileを読める | 満たす・Runtime | `journal_adapters.py:183`。`safety_guard.jsonl`は対象外 | journal_adapters |
| 長時間経路でJSON全体を書き直さない | 満たす・Runtime | adapterがある時は追記だけ（`execution_history.py:63`） | journal_adapters |
| correlationの保持 | 満たさない・Mismatch | `execution.result`に`snapshot_id`と`correlation_id`がない（P3） | #502。PR #1143もExecutionHistoryの相関は未実施 |
| migration test | 満たす | journal_adapters | |

## 再現して確かめた挙動

一時scriptで確かめました。scriptはリポジトリに含めません。どれもOSへ入力を送っていません。終了コードは0です。

| 番号 | 手順 | 結果 |
|---|---|---|
| P1 | `monotonic_ns=1`の同じ観測を返すSourceと、初期化した`FailSafeRuntime`を`DecisionPipeline`へ渡し、`_read_candidates()`を2回呼ぶ（dry-run） | 例外なし。状態は`active`のまま。古いframeが観測時刻の更新に使われる。実入力とwatchdogは試していない |
| P2 | 偽のpollerで`EmergencyStopMonitor`を開始し、1回押下、rearm、再押下 | 1回目の後にthreadは終了。2回目は停止しない |
| P3 | `frame_id`を持つ観測でJournal付きのdry-runを1回実行し、eventを読む | 封筒の`frame_id`は6件すべて空。`execution.result`と実行側の`safety.audit`は`snapshot_id`が空。後者は`correlation_id`を持つ |
| P4 | dry-runの`ActionExecutor`へ`ALT+F4`を渡す | `denied_key`で拒否 |

## 性能と資源

| 対象 | 結果 | 状態 |
|---|---|---|
| Journalの追記（1800件、128 byte、SQLite WAL） | p50 1.17ms、p95 1.72ms、回復162ms、1,327,104 byte | 1回の測定。終了コード0 |
| 同じ件数のJSONL参照実装 | p50 0.89ms、p95 1.87ms | 同上 |
| `tools/performance_check.py`のp95 | frame_analyzer 38.5ms、candidate_merger 3.0ms、decision_context 0.07ms、safety_guard 0.78ms | 予算内。終了コード0。p50は出力しない |
| Capture→Input全体のp50/p95 | 値なし | 未計測（未達） |
| frameのcopy回数とbyte数 | 値なし | 未計測（未達）。#233 |
| Session中のIO、CPU、GPU、RAM、VRAM | 値なし | この監査では未計測（未達）。#787 |

## 後続候補

新しいIssueは作っていません。番号は台帳の「後続候補」と対応します。

| 番号 | 内容 | 関係するOpen Issue |
|---|---|---|
| 1 | Fail-safeの観測時刻に、frameの取得時刻を使う（P1） | #794が近い。同じ不足を持つIssueは見つからない |
| 2 | F12の背景監視をrearm後も再開する（P2） | #556が近い |
| 3 | GUIのOutcomeをSafetyGuardの`record_progress`へ接続する | 見つからない |
| 4 | 正本のExperienceを書く経路と、Readerの利用者を接続する | 見つからない |
| 5 | Journalの封筒へ`frame_id`と時刻を入れる | #263が近い |
| 6 | 手動の1stepでもSessionの状態を引き継ぐかを決める | #381が近い |
| 7 | `RECOVERY_REQUIRED`からの復帰に専用の確認を置くかを決める | #435が近い |
| 8 | GUIの通常経路で10分以上の受入を記録する | #251が近い |
| 9 | Fail-safeのlease期限を、壁時計の巻き戻しに影響されない方式にする | 見つからない |
