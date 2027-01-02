## 2027-01-02 SPDの起動口とHUD字形の保存を追加（Issue #947の2つ目のスライス）

- `python -m ai_game_player.spd_run_cli`の`learn-hud`と`run`を追加しました。`run`は`--execute`を指定した時だけキーを送り、失敗や中断でもホストを停止します。
- HUDの字形を版番号つきのJSONへ保存して読み込みます。壊れたファイルは拒否します。実機での確認は未実施です。[設計](design/issue-947-spd-session.md)。

## 2027-01-02 SPDの対象テンプレートの保存と学習の入口を追加（Issue #981の段階2の残り）

- `SpdTargetFinder.save`と`load`を追加しました。覚えたテンプレートを手元のJSONへ置き換えで保存し、読み込みは一部でも不正なら全体を拒否します。
- `python -m ai_game_player.spd_target_cli`の`learn`と`find`を追加しました。画面の取得も入力もしません。SPDのセッション全体の起動口の組み立ては#947に残ります。実機での確認は未実施です。[設計](design/issue-981-target-from-screen.md)。

## 2027-01-01 クラウドでもmerge前の確認を実行できるようにする（Issue #1230）

- GraphQLが使えない場合に限り、`tools/finish_pr_merge.py`が同じ確認をREST（`tools/pr_rest_gate.py`）で行い、head SHAを指定してマージします。手元の`gh`の経路は変わりません。
- 取得できない情報、打ち切られた一覧、必須checkの未報告は停止します。クラウドからの実際のmergeは未確認です。

## 2027-01-01 SPDのクリック位置を画面から探し、固定の座標表を退避にする（Issue #981の段階2）

- `SpdScreenInputAdapter`に照合部品（`finder`）を渡すと、操作名の対象を今の画面から探して中心を押します。見つからない場合は入力を送らず`TARGET_NOT_FOUND`を返します。
- 固定の座標表は、`allow_fixed_fallback`を真にした時だけ退避に使い、記録に「固定表による操作」と残します。照合部品を渡さない場合の動きは変わりません。
- テンプレートの学習と照合部品の組み立ては未配線で、実機での確認（段階3）も未実施です。[設計](design/issue-981-target-from-screen.md)。

## 2027-01-01 画面から操作対象の位置を見つける照合部品を追加（Issue #981の段階1）

- `spd_target_finder.py`を追加しました。利用者の画面から実行時に切り出した対象を覚え、別の画面の中の中心・大きさ・確信度を返します。標準ライブラリだけで動き、素材の画像はリポジトリへ置きません。
- 模様の無い切り出しや画面外などの不正な入力は、型つきの失敗にします。未学習の名前と、閾値に届かない場合は、候補なしです。
- 試験は合成画面の`tests/test_spd_target_finder.py`です。段階2（操作の選び方の置き換え）は未実装で、実機での確認も未実施です。[設計](design/issue-981-target-from-screen.md)。

## 2027-01-01 SPDの入力に、経路に沿った移動と押下時間・連打を追加（Issue #980 段階2）

- `X11Driver`に動きの設定（`motion`）を渡すと、マウスを揺らぎのある経路で少しずつ動かしてからクリックし、キーは押下時間を空けて離す。`press_key_repeated`で間隔を空けた連打（上限50回）ができる。
- 送った入力は、動きの設定と成否と一緒に`sent_inputs`へ残る。途中で送信が失敗したら、残りは送らない（キーは解放を一度試みる）。
- 設定を渡さない場合の外部コマンドは、これまでと同じ。実機のSPDでの確認（段階3）は未実施。[設計](design/issue-980-human-like-input.md)

## 2026-12-30 Expert用GUARDED安全Policy Overrideの期限・Scope・確認履歴を追加（Issue #520）

- `guarded_safety_override.py`で、`SAFETY_TIER_TABLE`（#518）の`GUARDED`項目だけをExpert権限・`game_id`/`session_id` scope・有効期限・警告確認・監査記録付きで一時的に変更する`GuardedSafetyOverrideStore`を追加した。
- `LOCKED`・未分類項目・権限不足・必須条件欠落・`stop_origin_verified`未確認・古いversionは`SafetyTierError`で拒否し、`guarded_override.rejected`を監査記録へ残す。期限切れおよび時計逆行時はfail-closedで元Policy値へ復帰する。
- 単体テスト（`test_guarded_safety_override.py`）と既存`test_safety_tier.py`を確認済み。`ActionExecutor`境界の強制は#519、UI表示は#521。[設計](design/issue-520-guarded-override.md)。

## 2026-12-30 期待と操作結果の比較（outcome_surprise）とMacroTrigger証拠拡張を追加（Issue #880）

- `outcome_surprise.py`で、`CandidatePrediction`と実測軸（および`OutcomeAssessment`）を比較し、絶対誤差が閾値以上の食い違い（驚き）を判定する純粋関数を追加した。低信頼予測・未確定の`ongoing`・非有限値・`bool`は比較対象から外し、誤検出を防ぐ。
- `macro_trigger.py`の`TriggerReason`と`TriggerEvidence`に`unknownness_high`・`outcome_surprise`（既定`False`）を追加した。未接続時は発火せず、明示証拠が渡されたときだけ成立し、不応期中に解消したら保留から捨てる。
- `macro_trigger.py`のimport制限（未接続部品に依存しない検査）を維持したまま、単体テスト29件（`test_outcome_surprise.py`・`test_macro_trigger.py`・`test_unknownness_pipeline_wiring.py`）がすべて成功した。しきい値・最小信頼度は仮値（確定は#881）。[設計](design/issue-880-outcome-surprise.md)。

## 2026-12-28 Provider API v1のHTTP Clientと参照Serverの最小実装を追加（Issue #239）

- 標準ライブラリだけのClientと、loopbackだけにbindする参照Serverを追加した。health・capabilities・models・inference・cancelを往復する。
- 認証・大きさ・JSON・schema・期限・cancel・候補外IDをfail-closedで検査する。tokenはheaderとchildのstdinだけで渡し、URL・引数・logへ出さない。
- 試験は`tests/test_provider_v1_http.py`で、127.0.0.1の一時portだけを使う。実LLM・実行経路の置換・HTTPS通信は未実施。[設計](design/issue-239-provider-client.md)。

## 2026-12-28 Reasoner Cascade Executorを追加（Issue #560の最初のスライス）

- `reasoner_cascade.py`で、Tierの厳密な昇順に並んだ注入された段を安い順に呼ぶ実行器を追加した。検査（`DecisionVerifier`を文脈で包んだ関数）が`TRUST`を返した出力だけを採用し、以後の段を呼ばずに終える（early exit）。`CAUTION`・`VERIFY`・`REJECT`・例外は次の段へ進む。
- 全体の期限（ms）と呼出し回数の上限、キャンセルを、各呼出しの前・呼出しの後・検査の後の3か所で確かめる。期限を超えた後の出力は、検査が合格でも採用しない。推定p95が残り時間を超える段は呼ばず、延期（`DEFERRED`）として止める。採用しない時は、呼び出し側のfallbackと理由コードを返す。
- 時計は注入する。時刻が逆行した時は`clock_regressed`で止める。時刻は検査点ごとに1回だけ読み、判定と結果に同じ値を使う。全段の終了後と例外後にも停止条件を確かめる（レビュー指摘への対応）。試験は偽の段と偽の時計だけを使う（28件）。実モデル・実行経路への配線・昇格信号の発行・Deferred Queue（#162）・utility（#409）・実測のp50/p95（#539）は未実装。同期呼出しは途中で止められないため、期限は確認で守る。[設計](design/issue-560-cascade-executor.md)。
## 2026-12-28 手法・区分・ハードウェア別の実行コスト統計を追加（Issue #539の最初の縦切り）

- `method_cost_stats.py`で、手法（`MethodKey`）・問題種別・場面・ハードウェア・cold/warmを鍵にし、待ち時間・実行時間・CPU・RAM・VRAM・IOをEWMA（係数0.2）と直近窓（64件）の最近傍順位法の分位点（p50・p95）で保持する。件数5件未満の分位点は未知にする。
- 外れ値は、件数5件以上で現在のEWMAの10倍を超える値をEWMAだけで切り詰める。窓には生の値を入れる。タイムアウトの`wall_ms`は統計に入れず、タイムアウト率にだけ反映する。
- cold-start事前値は実測と別の欄に持ち、期限（注入した時計）と無効化で管理する。実測が5件未満で事前値が有効なら事前値を返し、実測の件数と平均は`online_count`・`online_ewma`として別に返す。
- 鍵は128件まで（超過は拒否して件数を数える）。永続化・実行経路・Cost Probe（#222）との接続は未実装。階層fallbackと限界改善量は#409の残件。[設計](design/issue-539-cost-stats.md)。
- 試験は`tests/test_method_cost_stats.py`（17件）。ベンチマーク`tools/benchmark_method_cost_stats.py`（上限いっぱい128鍵、2000回）の結果は追加1件あたり平均6.4マイクロ秒、推定31マイクロ秒。実機のp50・p95は未計測。

## 2026-12-28 先行Hint Contextを次の認識・ROI・候補順位へ反映する純粋Adapterを追加（Issue #562の最初の縦切り）

- `hint_refinement.py`の`build_refinement_plan`で、`check_freshness`がACCEPTEDの時だけ、SOFT項目から候補順位、DETECTOR項目から認識方法の提案、ROI・MODALの矩形を作る。鮮度が有効でない時は何も反映せず入力順のまま返す。
- HARD制約（ROI外・EXCLUDE）に違反する候補は除外せず、末尾へ回して注記する。候補の除外は安全ブロックだけ。残り候補の`HARD違反の割合`が0.8以上、または残りが0件なら、再観測と追加検出器を要求する。
- 試験は`tests/test_hint_refinement.py`（19件）。実行経路（認識・ActionCandidate・planner・run_control）には接続していない。実Stage効果・p50/p95・前Outcomeの失敗判定は後回し。[設計](design/issue-562-refinement-adapter.md)。

## 2026-12-28 同一snapshotのbounded Decision Sampleと打切り時の集約除外を追加（Issue #573の最初の縦切り）

- `decision_sampling.py`の`DecisionSampler`が、同じ`DecisionContext`（snapshot・許可候補）で判断元を上限つきで複数回呼び、各結果を#43の`DecisionVerifier`で検査する。`REJECT`（候補外・snapshot不一致・理由の矛盾など）は`REJECTED`、`TRUST`・`CAUTION`・`VERIFY`は`ACCEPTED`としてstatusを残す。
- 呼出し回数（最大16）・経過時間（最大60000ms）・保持件数（最大16）を`SamplingLimits`で検査し、範囲外は拒否する。取消し（stop・rearm・timeout）、action epochの変化、保持上限で打切る。呼出しの前後に停止を確かめ、呼出し中に停止した結果は`DISCARDED`にする。
- 時間上限は、Provider呼出し後・検査後・完了直前の3点で確かめる。超過した標本は採用せず、同期呼出しの途中打切りは行わない（設計書の時間上限の契約を参照）。
- 打切りでは完了済みのsampleも集約へ渡さない（`aggregation_input()`が空）。Provider自身のconfidenceは使わず、`confidence`を含む出力は形式検査で拒否される。
- 試験は`tests/test_decision_sampling.py`（15件）。実モデル・ネットワークは使わず、時計・取消し・epochは注入する。本番Providerへの接続、投票・合意度・Journal記録（#574）、seed・temperatureの多様化（#428）は未実装。[設計](design/issue-573-decision-sampling.md)。

## 2026-12-28 Reasoner Tier契約と登録Modelの決定論的な配置判定を追加（Issue #559の最初のスライス）

- `reasoner_tier.py`で、Tier0〜4を版つき`TierProfile`（扱える難しさとp95・RAM・VRAMの上限、5件が単調に増える）として定義し、Modelの所属をコストと宣言された能力レベルから決める（サイズは使わない）。
- `place_task`が、要求（Role・難しさ・リスク・あいまい度・締め切り・予算・Remote許可）と候補から、最も安い合格候補を決定論的に選ぶ。能力不足・能力不明・コスト不明・締め切り超過・無効・Remote不許可などは配置せず、候補ごとの理由コードを返す。同じTierに複数のModelを置ける（`group_by_tier`）。
- 型つきの`EscalationSignal`（RESOLVE・ABSTAIN・ESCALATE・REQUEST_MORE_CONTEXT）を定義した。発行は行わない。`PlanningOutcome`（planner段階）とは別の語彙にした。
- 登録（#441）とコストの実測（#539）は未実装のため、`ModelCandidate`と`ModelCostObservation`を注入する。実機のp50・p95での検証、Cascadeへの配線、#585への接続は未実施。[設計](design/issue-559-reasoner-tier.md)。
- 試験は注入した候補だけを使う（39件）。最上位のTierを超える要求は配置しない・少数標本のp95は使わない・不正な型はDecisionContractErrorで拒否する、をレビュー指摘として反映した。

## 2026-12-28 停止した既定の緊急停止監視を再起動し、作り直せなければ緊急停止で止める（Issue #1209）

- `ensure_default_emergency_monitor()`は、監視スレッドが生きていなければ作り直す。作り直しに失敗した時、または開始直後に止まった時は既定の緊急停止を立ててNoneを返す（fail-closed）。以前は死んだ監視を「監視あり」として返していた。
- 既に立った緊急停止は再起動で解除しない。解除は従来どおり`rearm_default_emergency_stop()`だけが行う。
- `EmergencyStopMonitor.is_running()`を追加した。
- PRレビュー指摘に対応した。確認と設定を1ロックにし（`EmergencyStop.trigger_if_clear`）、監視を確保できない時は緊急停止の解除を拒否し、独自の緊急停止にも失敗を反映する（実行境界）。起動失敗後の再試行は許すが、停止は明示の解除まで残る。
- `tests/test_safety_default_monitor_restart.py`（12件）は実キー入力・実画面を使わず、poller注入の実スレッドとOS判定の代理で試験する。既定の監視と緊急停止は試験の前後に復元する。
- 安全系の試験（test_safety*・test_fail_safe*・test_action_executor_state_dir・test_input_origin・test_run_control*、187件合格・1件skip）、ruff、bug_check、generate_docs（--checkを含む）を通した。
- 実機のF12押下での挙動は未確認。[設計](design/issue-1209-monitor-restart.md)。
## 2026-12-28 版つきStage/Scene/Goal/Outcome Hint ContextとSoft/Hard区別を追加（Issue #561の最初の縦切り）

- `hint_context.py`で、版・schema_version・envelope_id・世代（frame・snapshot・turn・action）・ttlを持つHint Contextと、17種の型付きHint項目を定義した。件数（32件）・テキスト長（2〜80文字、`screen_condition_model`と一致）・座標・confidenceの上限は拒否して切り詰めない。
- `check_freshness`で形式版・版・発行前・期限切れ（期限時刻ちょうどを含む）・世代不一致を理由つきで判定する。時刻と世代は引数で受け取る。
- `apply_hints`で、safety_blockedの候補を除外し、HARD（ROI・EXCLUDE、ホスト設定か決定論的規則の出所に限る）で除外し、残りをSOFTのスコアで順位づけする。SOFTは除外も復活もしない。友達の発言はHARDにもGoalにもできない。
- 試験は`tests/test_hint_context.py`（37件）。実行経路（ActionCandidate・planner・run_control）には接続していない。StageEnvelope（#150）とGoalPlanSnapshot（#843）は参照IDだけで結び、配線・p50/p95・stop連携は残件。[設計](design/issue-561-hint-context.md)。

## 2026-12-28 外部Artifactの版つきintake manifestと隔離・承認昇格を追加（Issue #271の最初の縦切り）

- `artifact_intake.py`が、版1のintake manifest（型・出所・発行者・license・hash・size・状態）を検査する。状態は`received`→`scanning`→`approved`/`rejected`の3遷移だけを許し、期待する現在の状態が違う遷移は拒否する。
- 受入は`quarantine/`へ、staging経由で原子的に確定する。宣言したhash・sizeと実測が違えば失敗し、stagingを後始末する。scannerの`no_findings`だけを`approved`にし、`manual_review`は人の承認が無いまま通さないため`rejected`にする。
- `approved`の昇格は`approved/`へのrenameで行い、既存の移動先は上書きしない。runtimeの`resolve_approved`は`approved/`以外・未承認・link/junction・改ざんを拒否する。
- 試験は`tests/test_artifact_intake.py`（25件）。symlinkのsource試験はWindowsの権限が無いためskipする。昇格と解決のdirectory試験はjunctionで実行する。
- scanner結果からの自動承認、既存resolverへの配線、人の承認手順、プロセス間のlockは未実装。[設計](design/issue-271-intake-manifest.md)。
## 2026-12-28 Provider APIのtransport securityの契約と検査を追加（Issue #238の最初のスライス）

- `provider_transport_security.py`で、版つき認証方式、session tokenの生成・寿命・rotation・定数時間の照合、理由を外へ出さない認証失敗（401・`auth_failed`）を定義した。`bundled_local`はsession認証以外を拒否する。
- log・traceのredaction（構造化値、自由文、logging filter）と、endpoint URLの検査（平文HTTPはloopbackのIPリテラルだけ、remoteはHTTPS必須、userinfo・特殊address・曖昧な数値表記は拒否）を追加した。
- 試験はネットワークを使わない（20件）。HTTPサーバー・クライアントへの配線、token受け渡し、manifest schemaの項目追加は未実装。[設計](design/issue-238-transport-security.md)。

## 2026-12-28 FailSafeRuntimeの不変条件をseed固定のProperty-based試験で検査（Issue #266の最初の縦切り）

- `tests/test_fail_safe_runtime_invariant.py`が、start/rearm・観測・heartbeat・target変更・古いepoch/sequence/session・重複command・期限切れ・押下の保持と解放を含む操作列を`random.Random(seed)`で生成し、各操作の後に不変条件を検査する。
- 検査する不変条件は、停止後の許可禁止、古い・重複・別対象・別sessionのcommand拒否、期限切れ拒否、停止時の解放、明示rearm以外での有効化禁止。根拠と違反名は[設計](design/issue-266-runtime-invariant.md)にある。
- 違反時はseed・違反名・最小化した操作列を報告する。`FAIL_SAFE_PROPERTY_SAVE_DIR`で最小化列をJSONとして保存でき、`FAIL_SAFE_PROPERTY_SEED`と`FAIL_SAFE_PROPERTY_CASES`で再現・case数を変えられる。
- 実OSへの入力は発生させない（解放関数はfake、時計はfake）。外部パッケージは追加していない。
- 試験の自己検証として、停止後も許可する不具合を注入すると`no_input_when_not_active`が検出されることを確かめる。
- 既定は40 seed（各45操作）。seed 1000〜1299（300 seed、各45操作）の追加確認を行い、違反は出なかった。実装は変更していない。
- レビュー指摘を反映した。再開の例外を握りつぶさず違反として報告し、到達性の集計は違反がない列だけで検査する。網羅範囲と対象外を設計に明記した。
- CodeRabbitの指摘を反映した。延長の期限検査・保持の記録・先行条件を満たした対象変更の復旧を検査し、4つの注入不具合（期限検査の削除、保持の無効化、対象変更の別code拒否、停止後の許可）が検出されることを試験にした。違反報告に操作番号を追加した。固定seedで到達性を確かめる。
- crash/recovery、artifact/job lifecycle、CI（Deep CIのcase数増加）への接続は未実施。[設計](design/issue-266-runtime-invariant.md)の未決事項を参照。
## 2026-12-28 安全機能のLOCKED/GUARDED/OPTIONAL分類と版つきPolicy契約を追加（Issue #518）

- `safety_tier.SAFETY_TIER_TABLE`が、既存の拒否code・検査名・設定項目を18項目へ分類する（LOCKED 9、GUARDED 7、OPTIONAL 2）。各項目は無効化権限、許す操作、必須条件、根拠を持つ。表と実装の食い違いは試験で検出する。
- LOCKEDの削除・格下げ・変更、未知の項目、誤分類、版と世代の不一致、権限や条件の不足は拒否する。権限と確認はhostが渡した値だけを使い、文書の自己申告は受け付けない。
- F12はLOCKEDにしない（#435）。ただし、停止キーの出どころを区別する確認ができるまで緩められない。
- 実行経路には未接続で、安全の判定と既定値は変えていない。境界での強制（#519）、緩和の保存と期限（#520）、表示（#521）は未実装。[設計](design/issue-518-safety-tier.md)。
## 2026-12-28 版つきReasonerProfileと登録Model・同意を注入する検証を追加（Issue #585の最初のスライス）

- `reasoner_profile.py`で、版1のReasonerProfileを不変の型として検証する。7つのRoleの配置（primary・fallback・締め切り・呼び出し上限）を持ち、未登録Model、Roleの重複・欠落、fallbackの重複、必要capabilityの不足、p95より短い締め切り、秘密らしい項目名・値を理由コード付きで拒否する。
- Remoteは、fallbackに置けず、検証済み・無料であり、同意（注入口）があるprimaryだけ通す。同意なし・課金不明は既定で拒否する。Localの課金は対象外。
- 検証が通ったstackは不変の`ReasonerRoutingSnapshot`になる。登録は#441の実装まで最小の`ModelRegistration`を注入する。
- 試験はfakeの登録とfakeの同意だけを使う（13件）。保存・実行経路への配線・#440のCascade・Role設定UIは未実装。[設計](design/issue-585-reasoner-profile.md)。
## 2026-12-28 Native WGCのclose競合を直し、C ABIの寿命契約を明記（Issue #652の最初の縦切り）

- 別threadの`kadoka_wgc_close`が、実行中の`next_frame`の使う状態を破棄し得た。開いているhandleの台帳（`native/src/handle_registry.hpp`）で参照固定し、解放済みhandleと二重closeは`INVALID_ARGUMENT`にする。ただし解放済みaddressが新しいsessionに再利用された場合は区別できない（契約は`native/include/kadoka/runtime_api.h`）。外部のC ABI利用での潜在リスクで、標準Python経路は直列化されているため再現していない。
- worker終了要求を`command_mutex`内で立て、通知の取りこぼしでjoinが終わらない経路を塞いだ。
- Pythonの`NativeWgcWindow`はlock内でsessionを再検査し、並行した二重closeでも例外を出さないようにした。
- frame leaseは呼び出し側が排他する契約にした。Windows sanitizerのCIと実windowの競合試験は未実施。[設計](design/issue-652-wgc-release-race.md)。

## 2026-12-28 版つきFlowProfileのSchemaとSafety/Capability Validatorを追加（Issue #580の最初のスライス）

- `flow_profile`が版1の構成（node、edge、GUARDEDを外す記録、Baseとの差分）を厳密に復号し、`flow_profile_validator.compile_flow_profile`が起動前に検査して`FlowSnapshot`を作る。
- 循環、未知のstage・部品、契約の不一致、順序違反、`core.safety`/`core.execution`の欠落・無効化・置換・迂回、Kernel予約ID、未検証の能力は拒否する。緩める設定はない。
- 実行経路には未接続。Kernel本体（#434）、Hook/Script実行（#151・#432）、UI、Replay（#153）は未実装。[設計](design/issue-580-flow-profile.md)。
## 2026-12-28 ExpressionEventの版つき4種の型とTemplate文言を追加（Issue #587の最初のスライス）

- `expression_event.ExpressionEvent`がINTENT・HESITATION・EXPECTATION・REACTIONの4種を読み取り専用で表す。判断・実行の権限は持たない。`expression-event/v1`の辞書へ変換し、未知の種類・版・余分な項目・形式外の識別子・範囲外の数値・上限超過（provenance 8個、turn、不確かさ）は拒否する。
- `expression_template.render_template_message`が固定Template profileから文言を作る。Modelは使わない。文言には検証済みの識別子と不確かさの段階（low・mid・high）だけを入れ、画面の生テキストや自由文は入れない。`OFF`は`None`を返し、入力を変えない。
- 試験は`tests/test_expression_event.py`（14件）。Decision/Intent/Evidence/Outcomeからの生成、実行経路への配線、OFF時のGame Decisionの同一性の統合試験は未実装。安全Kernel・許可対象・Model Providerは変更していない。[設計](design/issue-587-expression-events.md)。

## 2026-12-28 StateDeltaのHP・score等を6軸のactual評価へ投影（Issue #671の最初のスライス）

- `runtime_evaluation_adapter`が版付き対応表`state-metric-axis.1`で、`score`・`level`を`progress`、`hp`・`health`・`lives`を`survival`、`resource`・`currency`を`resources`へ投影する。従来の`progress`・`resources`以外は支持率を半分にする。
- 非数値・欠測・巨大値・同じ軸で向きが食い違う指標は未確認のままにする。終端根拠は状態指標より優先する。`source_id`に指標名を残す。
- ゲームごとの向き・単位の対応表、単位不一致の検出、実ゲームでの確認は未実装。[設計](design/issue-671-statedelta-axes.md)。

## 2026-12-28 版つきExternal App Profileと実機に触れないPreflightを追加（Issue #589の最初のスライス）

- `external_app_profile.py`で、版1のProfile・Step・App/Window Identity・Selector・Permissionを不変の型として検証する。版が1以外、未知のキー、実行系のキー（`script`・`command`・`exec`など）、列挙外のStep種別、順序違反、timeoutの範囲外・NaN・無限大は拒否する。理由は固定コードで返す。
- `external_app_preflight.py`の`run_preflight`が、実ウィンドウに触れず観測値と注入関数だけで`pass`・`fail`・`needs_user`を返す。観測の欠落・不明な画面はfail-closedで`fail`にする。ログイン・権限画面は`needs_user`にし、自動で同意しない。
- 試験はfakeの入力だけを使う（30件）。実ウィンドウ・ctypes・window_selectorを読まないことを構文木で確かめる。preflightの時間はfake入力で測定した（p50とp95は設計書に記録）。
- #568の検問は変更していない。`desktop_workflow`は引き続き`transport_unsupported`で拒否し、Realtime Defaultへは自動で参加しない。
- 実ウィンドウ操作・Login画面の検出器・結果抽出・structured transport・#226・#435への配線は未実装（#589の残件）。[設計](design/issue-589-ai-app-profile.md)。

## 2026-12-28 選んだモデルの設定と実際の呼び出しをSession Journalで区別する（Issue #627の最初の縦切り）

- 判断Providerの呼び出し（`GamePlayerEngine.step`）を`model_call.started`/`model_call.finished`として記録する。対応可能・設定済み・今回選択・読込み確認・実際の呼び出しを別の事実にし、完了・失敗・時間切れ・保留と代替を残す。
- 実際のモデル名はサービス応答の申告だけを使う。取得できない値は理由つきで「未確認」、ローカル規則のモデル欄は「対象外」にする。prompt・画像・判断理由・接続先URL・例外の文言は記録しない。
- `python -m ai_game_player.model_call_view <session.sqlite3>`で読取り専用表示する。
- レビュー指摘を反映した。代替の使用と機能低下を分け、理由は許可した分類コードだけにし、応答モデル名は識別子の形式に限る。記録用の処理の失敗は呼び出しを変えず、開始記録後にRun世代を確かめ直す。表示は開始順で、壊れた記録はエラー終了にする。
- 意味評価・GUI状態評価・OCRの接続、読込み確認とモデル版の取得、GUI画面、実モデルでの確認は未実施。[設計](design/issue-627-model-call-evidence.md)。

## 2026-12-28 大きい資源をWorkerへ上限つきで渡す転送Adapterを追加（Issue #572の最初のスライス）

- `remote_resource_transfer.RemoteResourceTransfer`が#448の資源をSHA256指定で渡し、Workerにある内容は送らない。既定は無効で、区分×宛先の同意（#226）が無ければWorkerを呼ばずに拒否する。
- 1件の大きさ・60秒の送信量・制限時間・TTLの上限を持ち、hash不一致・通信失敗・期限超過では部分uploadを消す。解放と転送ごとの計測値に対応する。
- 同意と資源の期限は各送信操作の前後で確かめる。Worker上の保持は資源の期限を超えないTTLにする。送信量の窓は最後の送信試行から数え、追跡が満杯で解放に失敗した場合は新しい転送を拒否する。
- 試験はプロセス内のfake Workerだけ。実Worker・通信・認証（#238・#449）、encode、実行経路への配線は未実装。[設計](design/issue-572-remote-resource.md)、[検証記録](verification/issue-572-transfer-cost.md)。

## 2026-12-28 同じFrameを再captureせずに共有する不変のFrame参照を追加（Issue #571の最初のスライス）

- `frame_ref_adapter.FrameRefAdapter`が`SharedFrameProducer`のFrameを#448の`ResourceRef`として貸し出す。本体は複写せず、leaseの数・TTL・件数と総量の上限を持つ。解放後・失効・内容の不一致は拒否する。
- `SharedFrameProducer.live_frame_window()`を追加し、source切替・解像度変更・停止の後の古い参照を拒否する。
- 同一プロセスだけに対応する。shared memory・一時ファイル・ROIの切り出し・実行経路への配線・実画面の測定は未実装。初回の登録はSHA256のため複写より遅い。[設計](design/issue-571-shared-frame-ref.md)、[検証記録](verification/issue-571-frame-ref-cost.md)。

## 2026-12-28 Windows比較jobのeng.traineddata取得を再試行とキャッシュで堅くした（Issue #1166/#1169の追補）

- `tools/ci/ensure_tesseract_eng.ps1`の取得に`curl --retry 3 --retry-delay 5 --retry-max-time 240`を付けた（503などの一時障害だけ再試行）。1試行の上限は`--max-time 120`のまま。外側のラッパーは`4 x 120 + 30`秒で打ち切り、ラッパーの再試行は0にした（試行の二重化を防ぐ）。
- 新引数`-CachePath`で、SHA256検証済みの`eng.traineddata`を保存・復元する。キャッシュは照合してから使い、不一致なら破棄して取得し直す。取得元・版・SHA256は変えていない。
- `windows-long-comparison.yml`の導入の前に`actions/cache`（commit `0057852bfaa89a56745cba8c7296529d2fc39830`、`# v4`）を置いた。キーは版とSHA256を含む。既存の`uses`はタグ表記のままで、この1件だけcommit SHAに固定した。
- 試験を追加した。キャッシュ一致の配置は取得元を存在しないURLにして取得が起きないことを確かめ、取得物の保存とworkflowの固定・順序も検査する。対象の試験24件は通過。CI上の503再現と復元の効果は未確認。
- 取得の上限は`tools/ci/ensure_tesseract_eng.ps1`の冒頭コメントに書いた。[設計](design/issue-1166-tesseract-data.md)。
- `language-ci.yml`の`windows-planning-comparison`にも、`windows-long-comparison.yml`と同じ版固定の`actions/cache`（同じキー）と`-CachePath`を入れた。
- 予備の取得元（jsDelivr、同じcommit）を`-EngFallbackUrl`として足した。主が失敗またはSHA256不一致の時だけ使う。SHA256照合は変えず、どちらも不一致なら配置しない。
- 取得の総上限`-TotalTimeoutSec`（既定480秒）を主と予備で共有する。choco導入の480秒と合わせ、job（20分）の時間内に収める。
- 試験を追加した（ネットワークなし。主の失敗→予備成功、主と予備の不一致→失敗）。`tests.test_tesseract_eng_check_workflow`は11件通過。

## 2026-12-28 Provider API v1と判断契約をInferenceTask v2へ変換する層を追加（Issue #447・#524）

- `inference_v1_bridge.py`で、v1の判断の要求・応答と#525の判断要求・結果をv2と相互に変換する。v1の契約は変更していない。
- 表せない項目・上限の超過・失敗の応答は拒否し、v1のprivacyは`public`へ緩めない。
- 偽Multimodal Providerの契約試験を追加した。実Provider・送信経路・Pipelineには未接続。[設計](design/issue-447-inference-task-v2.md)、[検証記録](verification/issue-447-inference-v1-bridge.md)。

## 2026-12-27 スキルの保存と再利用、操作列の蒸留の設計書を追加（Issue #890）

- 設計のみで、実装はありません。技能の中間表現は#784、原本の削除は#874を使い、本書は状態・昇格済みだけの検索・蒸留の条件・保持宣言を定めます。昇格の経路は未決です。[設計](design/issue-890-skill-reuse.md)。

## 2026-12-28 追加タスクN1〜N8（文字の読解・操作の取りこぼし監視ほか）の設計を追加（Issue #894）

- 画面の文字はSafetyを厳しくする方向にだけ使う信頼できない入力にし、入力が届かなかった疑いのある操作は成功にせず、再送もしない設計を追加した。N5・N8は保留。設計のみで、コードは変更していない。[設計](design/issue-894-added-tasks.md)。

## 2026-12-28 fail-safeのarm中にleaseが失効する不具合を直した（Issue #794）

- 初期化と明示rearmで、lease期限を決めた後にRuntime lockを持ったままjournal保存とwatchdog起動を行っていた。heartbeatが更新できず、CIのWindows E2Eで最初の観測が`lease_expired`になった。
- 期限はlease保存の直前に決め、watchdogはlockの外で起動する。起動完了まで入力は拒否する。TTLと失効の条件は変えていない。
- arm中の`close`は起動後の監視も止め、停止より前に呼ばれた`rearm`は再開しない。arm完了確認の失敗は`recovery_required`にする。
- 試験 `tests/test_fail_safe_arming_lease.py`。[設計](design/issue-794-observation-lease.md)。

## 2026-12-28 端末外への送信をデータ区分と宛先の同意で強制（Issue #226の一部）

- `remote_transmission.py`の`RemoteTransmissionGate`が、端末外のendpointへの`OllamaProvider`の送信直前に、実payloadを区分へ分類し、区分と宛先の組の同意を確認する。既定は送らない。knowledge（知識の抜粋）は外部宛てから除き、認証情報・未分類field・再試行での範囲拡大を拒否し、監査eventを出す。
- 同意の組に`mode`（`allow`/`auto`）を追加した。`auto`は判断関数が可とした時だけで、判断側（賢者ミスク）の接続は未実装（未接続の間は拒否）。
- 判断機の連鎖も、内包区分（`decision_context`ならOCR抜粋・画面要素・履歴）まで宛先の同意を要求する。以前の`decision_context`だけの同意では送らなくなる。
- 利用者の設定は`config/remote_consent.json`と`python tools/remote_consent.py`。残件はResourceRefの区分検査（#447/#448）、LAN worker（#449）、監査の永続化とGUI。[設計](design/issue-226-remote-consent.md)。


## 2026-12-28 実装状況の正本を現在のmainへ合わせた（Issue #953の運用）

- `doc/guide/implementation_status.md`の確認日と基準を`3f5487c2`へ更新し、基準以降に変わった接続状況（未知判定、Self-Check、危険操作の判定、Providerの選択、未接続の新しい部品）を反映した。根拠は`src`内の呼び出しの調査と各設計書で、実機は確認していない。上限と検査は変えていない。


## 2026-12-27 昇格Gateの共通契約を評価した設計書を追加（Issue #885、設計のみ）

- #171の`ChampionRegistry`と#532の`KnowledgePromotionGate`は実装を統合せず、状態・理由の分類・差し戻し・鮮度・監査の契約を揃える方針にした。コードは未変更。
- 無関係な却下で評価が無効になること、#532の差し戻しが往復すること、#171の基準を弱められることを実行して確認した。
- [設計](design/issue-885-gate-contract.md)、[検証記録](verification/issue-885-gate-contract.md)。
## 2026-12-27 未知判定を実観測・判断文脈へLiveで接続した（Issue #497の一部）

- `live_unknownness.py`の`LiveUnknownnessAdapter`を追加し、`DecisionPipeline`が判断の直後・Safetyより前に1 Frameあたり1回だけ観測する（既定で有効、`live_unknownness_enabled=False`で無効）。
- 根拠は候補の認識確信度（低いほど不確か）と評価器の不一致だけから作る。Frameの同一性は`capture_metadata`の`frame_id`と`source_generation`で判断し、同じFrameの再送は評価しない。
- 結果は`last_live_unknownness`とJournalの`unknownness.result`へ残すだけで、入力・既存の未知ゲート・Safetyは変えない。例外は`unknownness.failure`として記録し、入力を止めない。
- 残件: Policy（#206）への供給、Knowledge scope（RETRIEVAL_MISS）とtransition scopeの根拠、planningの読み直し後のFrame、実機の確認は未対応。[設計](design/issue-497-unknownness-wiring.md)、[検証](verification/issue-497-unknownness-live-cost.md)。

## 2026-12-27 ローカルモデルのlifecycle（常駐・退避・warm）の設計を追加（Issue #873）

- 常駐を1つの調停者が決め、#872の台帳で予約し、停止を確認してから解放する設計を追加した。loadを待つ呼出しはQueueで待ち、deadline超過は降格する。設計のみで、コードは変更していない。[設計](design/issue-873-local-model-lifecycle.md)。
## 2026-12-27 Self-Checkの監視を実操作の結果へ接続した（Issue #496の一部）

- `DecisionPipeline.complete_execution_observation`が、実入力の結果1件ごとに`SelfCheckMonitor`へ渡すようにした（既定で有効、`self_check_enabled=False`で無効）。イベントはJournalの`self_check.event`、`last_self_check_events`、指定時は`recovery_adapter`へ渡す。監視は入力せず、監視の失敗は`self_check.failure`に記録して入力の流れを変えない。
- 回復の停止要求を完了処理中に受けた場合、GameSessionは同じ周期の次stepを始めない。
- 残件: dry-run、期待結果の生成、評価器の対立の入力、Profiler保存、既定構成の回復Adapter、実機の2048は未対応。[設計](design/issue-496-self-check-wiring.md)、[測定](verification/issue-496-self-check-cost.md)
## 2026-12-27 類似Experienceのprototype圧縮を追加（Issue #799）

- `experience_compaction.py`に、普通の成功の近似重複をscopeごとに有界・決定論的にまとめ、medoidの代表と分布を持つprototypeとmanifestを作る`compact_experiences`を追加した。失敗・不一致・回帰参照・希少・保護対象は原本を保持する。原本は削除せず、`publish_compaction`がmanifestをatomicに公開した後にだけ削除候補を返す。`rollback_compaction`で直前の版へ戻せる。保存層・削除実行・#37/#173の評価への接続、増分再圧縮、閾値の実測調整は未実装。[設計](design/issue-799-experience-compaction.md)、[検証](verification/issue-799-experience-compaction.md)。
## 2026-12-27 UI記憶の再照合を保存位置の近傍探索にし、横断昇格を操作結果の一致と否定例なしに限定した（Issue #501の一部）

- `UiRecognitionMemory` の既知UI・横断prototypeの照合を、保存位置の近傍（幅・高さの25%）の探索に変えた。同点の候補群の中心を採り、近傍に同程度の別位置があれば確定しない。
- 横断昇格（`promote_cross_game`）は、4x4輝度の一致だけでは行わない。同じ `transition_id` の正例が `min_games` 以上のゲームにあり、同じ見た目の否定例が無い時だけ作る。昇格には検証印 `transition_shared_v1` を付け、印の無い旧prototypeは読めるが転用しない。
- 試験 `tests/test_ui_memory_safety.py`（9件、合成画面）と既存試験の更新。関連56件すべて成功。
- 未実装（残件）: 実Outcomeによるvalidation、独立したVerifier/Safetyによる入力前確認、soft priorとしての接続、実運用の計算量対策（合成の計測で200サンプルのp50約1.5秒）、実画面での再現。
- 設計: `doc/design/issue-501-ui-memory-safety.md`、検証記録: `doc/verification/issue-501-ui-memory-safety.md`。

## 2026-12-27 保留中の友達メッセージを次回のProvider呼び出しへ1回だけ届けるキューを追加（Issue #584）

- `pending_friend_message.py`に、認証済みの友達の発言（`FriendMessage`）を保留し、次の呼び出しで1回だけ届ける`PendingFriendMessageQueue`を追加した。受信は保留に加えるだけで、文字列を解析せず、Goal・TaskQueueを変えない。届けた項目は出所`FRIEND_CHAT`・権限`NONE`の固定値で、観測文字列とは別の項目として扱う。期限切れ・セッション変更・場面変更・停止中の発言は届けず、理由（`DropReason`）つきで返す。上限は保留16件、1回の届け数8件、届け済みIDの再投入拒否は直近64件。緊急停止はこの経路を通らない。
- 試験は`tests/test_pending_friend_message.py`の15件（決定論的・fake時刻）。Provider呼び出し（pipeline）への配線は未実装で、残件。[設計](design/issue-584-pending-friend-message.md)。
## 2026-12-27 InferenceTask v2のCapability Discoveryと送信前・受信後の境界検査を追加（Issue #523）

- `inference_capability_v2.py`に、Providerの能力を版付きの宣言（`inference_capability/v2`）として表す`InferenceCapabilityV2`、要求を送る前の`check_request_v2`、結果を受け取った後の`check_result_v2`、互換なProviderを決定論的に選ぶ`select_providers_v2`を追加した。未知の版・項目・列挙は拒否する（fail closed）。GPUとRemoteの送信は既定で拒否し、許可は文脈の引数で受け取る。v1・#522・#525の型は変更していない。試験は`tests/test_inference_capability_v2.py`の35件（fakeのみ）。性能は未測定、Provider・Pipelineへの接続と、Remote Consent（#226）・ResourceRef本体（#448）・Router（#161）は未実装で残件。[設計](design/issue-523-capability-discovery.md)、[検証](verification/issue-523-capability-discovery.md)。

## 2026-12-27 InferenceTask v2の要求（Request）と型付き結果（Result）の版付きschemaを追加（Issue #522）

- `inference_task_v2.py`（要求・17種類のtask kind・6種類の結果型の対応表・入力・ResourceRefの最小型）と`inference_result_v2.py`（分類・検出・領域・埋め込み・テキスト・判断の結果、`validate_result_v2`）を追加した。判断の結果は#525の`CandidateDecisionResult`を包み、Actionへの経路は既存の`to_action_decision`の1本だけにする。v1（`inference_provider/v1`）と#525の型は変更していない。試験は`tests/test_inference_task_v2.py`の20件。性能は未測定、Provider・Adapter・Pipelineへの接続は未実装。ResourceRefの本体は#448、JSON Schemaファイルは残件。[設計](design/issue-522-inference-task-v2.md)。
## 2026-12-25 固定容量のReplay Reservoir選択（強制条件・class下限・件数/bytes上限）を追加（Issue #796）

- `replay_reservoir.py` に、#793のRetentionValueVectorをpolicyで投影し、同じdigestの群、強制削除・強制保持、大きい成果物を先に分けてから、class下限と残容量greedyで固定容量の集合を選ぶ `select_replay_reservoir`（参照版）と、順位を二分挿入で保つ `ReplayReservoirIndex`（増分版）を追加した。unknownの候補はpriorで並べ、価値0として除外しない。保持前後のclass・game・scene別の件数とbytesを報告する。試験は`tests/test_replay_reservoir.py`の23件（増分と参照版の一致、保持と削除の衝突の拒否を含む）。候補プールの有界化、per_game/per_scene下限、保存層・削除・Training samplerへの接続は未実装。[設計](design/issue-796-replay-reservoir.md)。
## 2026-12-27 OCR fallbackを全体の最大confidenceではなく重要ROIごとの不足で判断できるようにした（Issue #500）

- `OcrFusionPipeline` に任意の `roi_requirements`（`OcrRoiRequirement`: ROI・種別 text/numeric・期待文字列）を追加した。ROIを指定すると、ROIごとに閾値以上で条件を満たす要素があるかで fallback を判断する。無関係な高confidence文字があっても、重要ROIが不足していれば fallback する。
- `OcrBatch.fallback_reasons`（`OcrFallbackReason`: roi_id・code・candidate_count）を既定値付きで追加した。code は missing・low_confidence・kind_mismatch・expected_missing、ROI未指定時は no_elements・max_confidence_below_threshold。
- ROI未指定・空のROI列は従来の全体判定のままで、fallbackの判断結果は変わらない。
- 試験 `tests/test_ocr_provider.py`（`OcrRoiFallbackTest`、11件、OCRはfakeのみ）。残件: 実OCRでの偽陽性・偽陰性・p95・最終Decisionへの影響の比較、時間・資源上限、呼出し元からのROI指定（実行時配線）、`FrameAnalyzer` の features・Trace への理由の載せ方。
- 設計: `doc/design/issue-500-roi-ocr-fallback.md`、検証記録: `doc/verification/issue-500-roi-ocr-fallback.md`。
## 2026-12-27 AIが送るキー・マウス入力に自己送信の印を付け、入力起源の分類関数を追加（Issue #557の一部）

- `keybd_event`・`mouse_event`（緊急解放を含む）の`dwExtraInfo`に固定の印を付け、`input_origin.py`に物理・自己・他者注入・不明の分類と停止方針を追加した。分類を読む低レベルhook（#556）は未配線で、停止監視は`GetAsyncKeyState`のままのため、F12の拒否は解除していない。試験はfakeのみで、実機は未確認。[設計](design/issue-557-self-input-marker.md)。
## 2026-12-27 複数Frameの要素を対応付けて統合する純粋計算部品を追加（Issue #549）

- `temporal_element_fusion.py`の`TemporalElementFusion.fuse`が、`FrameWindow`とFrameごとの`DetectedElement`から、型・kindとIoUまたは中心距離＋文字で一対一に対応付け、外れ値を除いて`FusedElement`を返す。同じ`source`の根拠は1つとして扱い、衝突は`UNKNOWN`、支持不足は`LOW_CONFIDENCE`で残す。画素は読まない。Live経路には未接続（#550）。合成入力だけで確認し、実ゲームは未確認。128要素×5枚はp50約0.23秒。[設計](design/issue-549-frame-window-consumer.md)。
## 2026-12-25 共有captureから新しい有界のFrameWindowを作る収集器を追加（Issue #548）

- `frame_window.py`の`FrameWindowCollector`が、届き済みのFrameを最大5件読み、世代・Action/Scene境界・期限・順序・座標で選んで最大3枚（上限5枚・32MiB）を返す。追加のcaptureと待ちは無く、新しいFrameが無ければ期限内の予備1枚、Producer停止・例外は`UNAVAILABLE`とする。Live経路（`capture_observation`）は未変更で、接続は#550、統合は#549。[設計](design/issue-548-frame-window.md)。
## 2026-12-27 Windows比較jobのtesseract導入が止まる問題を直した（Issue #1169）

- `tools/ci/invoke_with_timeout.ps1` を追加した。停止しうる外部コマンドに上限時間を付け、超過時は子孫を含むプロセス木を止めて再試行せず失敗させる。自分で非0終了した時だけ1回再試行する。
- eng 欠落時の `choco install tesseract --force` をやめ、固定 commit の `eng.traineddata` を SHA256 照合して配置する。欠落時は判定に使った状態を出力する。
## 2026-12-27 資源の圧迫を反映したLIGHT・MODERATE・HEAVY・BLOCKEDの分類とadmission（ヒステリシス・cooldown）を追加（Issue #545）

- `pressure_classifier.py` に、#544の予算と操作の実測コストを基底に、RAM・VRAM・CPU・GPU・I/O・推論p95・キュー待ちの圧迫で格上げする分類を追加した。圧迫の入りと出はヒステリシス、admissionの緩和はcooldownで抑える。観測の欠測・異常・古い値は安全側（圧迫扱い）にし、理由を型付きで残す。時刻は注入し、分類は純粋関数、状態は圧迫の集合と操作ごとの決定だけにした。
- 試験は12件（決定論的、wall-clockの閾値なし）。測定はadmitでp50約76μs、p95約210μs（検証記録）。
- 未接続: pipelineへの配線、観測の取得元の実装、閾値とcooldownの実機測定。既定値はすべて仮の値・未測定。[設計](design/issue-545-pressure-classifier.md)、[検証記録](verification/issue-545-pressure-classifier.md)。

## 2026-12-25 依存インベントリ（Python・Rust・native宣言の一覧をJSONで出す）の最初のスライスを追加（Issue #267）

- `tools/dependency_inventory.py` が、pyproject・requirements・`core/rust/Cargo.lock`・`native/CMakeLists.txt`・`THIRD_PARTY_NOTICES.md` から、名前・版・scope・出所・Licenseを決定論的なJSONで出す（ネットワーク非接続、標準ライブラリのみ）。Rust直接依存のLicenseは notices と版が一致した時だけ付け、他は `unknown`。試験は `tests/test_dependency_inventory.py`（10件、skipなし）。脆弱性DB照会、SBOM出力、release artifactへの接続、Python側のLicense判定は未実装。[設計](design/issue-267-dependency-audit.md)。
## 2026-12-25 未知の場面の行動方針（ACT・EXPLORE・OBSERVE_MORE・ABSTAIN・STOP）の純粋な決定関数を追加（Issue #206）

- `unknown_action_policy.py` に、OS安全のhard制限とゲーム内リスクを分けた決定関数 `decide_unknown_action` を追加した。OS安全（Admission・保護制約・Stop・旧世代・target喪失）は候補の拒否やSTOPに使い、ゲーム内の被弾・敗北・不可逆な一手は、Player許可のprofile内かどうかだけで見る。未知性は停止の理由にしない。追加観測は期待改善がコストと待機損を上回り期限内に実行できる時だけ選ぶ。再観測・探索・総時間は有限予算で制限する。実入力・実観測・Orchestrator・Learning markerは未接続で、ACT/EXPLOREは既存のVerifier/Safetyの再通過を要求する印を返すだけ。試験は合成入力のみで、実ゲームでの行動率・目標達成は未確認。[設計](design/issue-206-unknown-action-policy.md)。
## 2026-12-25 TerminalTextの部分一致だけで成功・失敗を確定しないよう修正（Issue #509）

- OCR行全体が終端語と一致した時だけ終端の候補にし、部分一致（`CLEAR CACHE`、`GAME OVER攻略`、`SUCCESS rate`、`セーブデータをクリア`等）では確定しない。`terminal_context.py`の`TerminalEvidenceContext`（overlay役割・ROI・Scene・2フレーム継続または独立した状態根拠・高確信）が揃った時だけ`terminal`根拠を返す。文脈が無い時は`terminal_candidate`となり、融合では終端として数えない。失敗は独立した状態根拠がある時だけ確定する。本番経路は、観測の`ocr_results`（bbox・confidence・frame_id）と状態差分から文脈を組み立てる。中央の大きな行の成功・失敗語が、状態差分または後続観測で支えられた時だけ終端になる。後続観測を渡す仕組みは未実装。`scene_center`の位置規則は推定で、実ゲームの検証は未実施。p50/p95は合成入力で約0.1〜0.3ms（p95は約2〜4ms）、precisionは未測定。[設計](design/issue-509-terminal-text.md)。
- 単語単位のOCRは同じ行に結合してから終端語と照合し、同じ文字・位置の重複は1件に数える。標準のTesseract経路も`ocr_results`を作る（PRレビュー指摘への対応）。
## 2026-12-25 版付きResourceBudgetとAuto・Lightweight・Balanced・Performance Presetの解決契約を追加（Issue #544）

- `resource_budget.py` に、絶対値と割合の両方を持つ版1の `ResourceBudget`、Preset既定値（仮の値・未測定）、hardwareの可否を優先する `resolve_budget`、OS強制・安全の硬い上限への丸め（診断つき）、操作の4段階分類（LIGHT・MODERATE・HEAVY・BLOCKED）、支配的なボトルネック、ヒステリシス、版と検証つきの保存・読込（壊れたファイルは既定値へ戻し上書きしない）を追加した。VRAMが0または不明ならGPU学習は不可になる。既定値は実機で測っていない。#221・#222の実装、#279のProfile Store、Mode admissionと設定UI、実行経路への接続は未実装。[設計](design/issue-544-resource-budget.md)。

## 2026-12-26 不可逆・高リスク操作の判定を多言語・構造化Evidenceにし、判定できないclickをSAFEにしないようにした（Issue #504）

- `semantic_risk.py` を追加し、危険句・曖昧語・安全語を `assets/safety/semantic_risk_lexicon.json`（英日）へ移した。`SafetyEvaluationContext` の `risk_signals` / `expected_effect` と画面のOCR文字も根拠にする。空・未知言語・曖昧語のclickは `SUSPICIOUS` になり、実入力は止まる。従来の英語句の判定は弱めていない。安全語のclickも画面の危険句を調べる（別のボタンの終了表示は、確認の操作や文の目印がない場合だけ除く。削除・課金などのメニュー項目は `safety_vocabulary allow-menu` で利用者が宣言した場合だけ除く）。利用者は `python -m ai_game_player.safety_vocabulary allow` でゲームごとに不明な表示を許可できる（危険分類・曖昧語・BLOCKは解除できない）。`pipeline.py` からのsignal供給、実ゲームでの誤判定率は未実施。[設計](design/issue-504-risk-evidence.md)。
## 2026-12-26 連続実行の操作間隔をProfileで解決するCadence Policyと、スケジュール待ち・critical pathの計測を追加（Issue #506）

- `action_cadence.py` に、Profile（fixed・turn_based・fast_realtime・auto）から操作間隔を決める純粋な関数 `resolve_loop_interval_ms` を追加した。既定は現行と同じ1000msで、下限100ms・上限60000msの範囲に丸める。auto は計測p95が無ければ1000msへ戻す。
- `GameSessionController.start_loop` に任意の `profile` を追加した。省略時は従来どおり `interval_ms` をそのまま使う。
- `GameSessionController` が、予約時刻からの遅れ（スケジュール待ち）と、loop発火から次の予約までの時間（critical path）を有界の窓（200件）に記録し、p50・p95を返す（`cadence_metrics`）。時計は注入できる。
- GUI と Headless からの Profile 選択・保存は未実装（`app.py` が行数上限を超えているため）。実ゲームでの効果は未確認。設計は `doc/design/issue-506-action-cadence.md`。
- 試験: `tests/test_action_cadence.py`（決定的な fake clock）と既存の `tests/test_game_session.py` など。
## 2026-12-25 友達の発言・Player提案・Playerの採否・ホスト制御の版付き型とTTL契約を追加（Issue #536）

- `friend_message.py` に、認証済みの友達の発言（`FriendMessage`）、Playerへの提案（`PlayerGoalOffer`、権限は常に `NONE`）、Playerの採否（`PlayerDisposition`）、ホスト制御（`HostControlIntent`）を追加した。Chat由来の発言からホスト制御は作れず、ゲーム内文字列の出所は拒否する。TTL・文字数・項目数・未処理件数の上限と拒否理由（`FriendMessageError.reason`）を定めた。Goal・TaskQueue・停止機構・Chat入力は変更していない。自然文の解釈、Playerの採否判断（#843）、停止タイミングの実行（#438）は未実装。[設計](design/issue-536-friend-message.md)。
## 2026-12-25 Session単位のOCR融合Adapterを追加し、LiveObservationServiceで既存のOcrFusionPipelineを同じSessionで使えるようにした（Issue #492）

- `live_ocr_fusion.py` に、融合modeの設定 `LiveOcrFusionConfig` と、Session（`LiveObservationService`の寿命）ごとに1回だけ組み立てる `SessionOcrFusionAdapter` を追加した。融合の計算は既存の `OcrFusionPipeline` をそのまま使う。`LiveObservationService` は `ocr_fusion_config` を `fused` にした時だけ、AnalyzerとAdapterをFrameごとに作り直さず保持し、画面の世代が変わった時に時間履歴をresetし、closeで提供元を1回だけ解放する。未指定・singleの既定の単一OCR経路は変えていない。期限超過は主系の結果だけに戻し、要素の上限超過は信頼度の高い順に切って監査に残す。`OcrFusionPipeline.fuse_results` を公開した。試験は合成のfakeとfixtureだけで、DecisionPipeline.run()までの接続と、保存先への`frame_id`の出現、下流の読み取りも確認した。合成50フレームでは、単一OCRと融合の上位1件の誤りは同じ10/50で、融合の精度改善は確認できなかった。GUI・Headless既定Sessionからの構成、実ゲーム・実OCRでの精度は未実施。[設計](design/issue-492-live-ocr-fusion.md)。
## 2026-12-26 UIの文字ハッシュ埋め込みをlexicalと宣言し、任意の検索Adapterを追加（Issue #494）

- `HashedTextEmbeddingProvider` のlaneを `semantic` から `lexical` に改めた（旧データは読む時に変換し、形式は変えない）。`embedding_retrieval.py` に既定で無効の `EmbeddingRetrievalAdapter` を追加した。空のcacheを渡すと捨てていた `EmbeddingPipeline` の不具合を直した。Live接続、実機の測定、意味の学習済みモデルは未実装。[設計](design/issue-494-embedding-capability.md)。
## 2026-12-26 型付きDecision Providerを既存Engineへ接続する参照Adapterを追加（Issue #526）

- `decision_provider_adapter.py`の`DecisionProviderAdapter`を`GamePlayerEngine`の`provider`引数へ渡すと、許可候補だけの要求でProviderを呼び、VerifierとSafetyの境界を通った場合だけ判断が確定する。無効・期限超過・Provider失敗は非操作の保留、候補外は契約エラーにする。確率と応答時間は`journal_result_recorder`でSession Journalへ記録できる。試験は固定値のFakeだけで、実モデル、Registry（#441）、Router（#161）、Background（#162）、設定での選択は未実装。[設計](design/issue-526-provider-wiring.md)。

## 2026-12-25 通常9×9将棋の独立審判（合法手・千日手・持将棋・時計・棋譜の再生）を追加（Issue #737）

- `tools/test_games/referees/shogi_referee.py` に、`python-shogi==1.1.1`を再利用する独立審判を追加した。打ち歩詰めは審判が独立に判定し、反則・時間切れ・投了の負け、通常の千日手の先後交代の指し直し（上限3回で未解決）、連続王手の負け、持将棋の24点法、入玉宣言の未解決、障害の`INFRA_INVALID`、棋譜の再生と署名照合、1行1JSONの別プロセス利用を持つ。日本将棋連盟の公式原文との照合、入玉宣言の条件、GUIとの接続は未実装のため、Issueは開いたままにする。[設計](design/issue-737-shogi-referee.md)。
## 2026-12-25 整数と有理数を誤差なしで計算する純RustのKernelを追加（Issue #775の最初のスライス）

- `native/math_kernel`に`compute`（`math.compute/v1`）を追加した。四則・整数べき・最小/最大/合計/積・切り詰め・比較・階乗・順列・組合せ・超幾何分布を、bit長（入出力256、途中512）と時間の上限つきで計算する。超過や不正入力は型付きエラーになる。浮動小数点・10進数・統計・行列・判断への接続は未実装。設計は[issue-775](design/issue-775-math-kernel.md)
## 2026-12-25 WOF準拠の8×8オセロの独立審判（盤面・合法手・反転・pass・終局・棋譜の再検証）の最初のスライスを追加（Issue #736）

- `tools/test_games/referees/othello_referee.py` に、標準ライブラリだけのオセロ審判を追加した。合法手・反転・pass・終局と石数、局面digest、棋譜の書出しと標準初期局面からの再検証、型付きの拒否（`RecordError` のcode）を持つ。初期局面からのperft（深さ1〜5で 4, 12, 56, 244, 1396）を試験で固定した。時計・opening・公開情報の隔離・Match Runner・統計・INFRA_INVALID・protocol JSONは未実装。WOFの原典は未確認で、規則はIssue本文と一般の規則に限る。[設計](design/issue-736-othello-referee.md)。

## 2026-12-25 有界の型付きTableの検索・集計・期待値・有限遷移DPの最初のスライスを追加（Issue #776）

- `bounded_table.py` に、行・列・セル・集計キー・DP段数・反復数の上限つきの不変Table（`TableSnapshot`、出所と世代と内容hashを持つ）、完全一致検索、線形補間（外挿なし）、キー別集計（欠損は別に数える）、正確な期待値、有限遷移の後ろ向きBellman DPを追加した。数値は `Fraction` で正確に計算し、floatは拒否する。#775（正確算術・Rust Kernel）は未実装のため標準ライブラリだけで閉じた。実行経路への接続、フィルタ・結合・並べ替え・arg演算・キャッシュ・永続化・未知質量の区間演算は未実装。[設計](design/issue-776-tables.md)。
## 2026-12-25 共通の積極度(0..100)を各Adapterの更新量・探索幅の上限へ写す純粋な関数を追加（Issue #426）

- `adaptation_aggressiveness.py`で0..100の`AggressivenessSetting`（既定50=Balanced）を検証し、`map_to_bounds`で更新量上限（最大0.3）・証拠数の下限（10以上）・更新間隔・#427の`SearchPlan`へ単調に写す。`AdapterBounds`と`diagnostic`で安全上限を超えない値と写像内容を示す。`SearchPlan.from_aggressiveness`を再利用し式は重複させない。Adapterへの接続、per-game/per-componentの保存（#279）、UI sliderは未実装。値は初期値で、実ゲームでの効果は未確認。[設計](design/issue-426-aggressiveness.md)。
## 2026-12-25 既知UIの照合をfingerprint・dHash・未実装SSIM段のcascadeで判定する純粋関数を追加（Issue #403）

- `known_ui_cascade.py`で、4x4明るさfingerprintを下限で除外し、bbox単位のdHash（`PerceptualHasher.hash_region`を追加）で一致・不一致を確定する`KnownUiCascade`を追加した。fingerprintだけでは一致にせず、中間値はSSIM段（未実装）としてundecidedを返す。`UiRecognitionMemory`と既存の判定経路は変えていない。試験は合成画面のみ。同一ゲームfixtureでのprecision/recall、latency、SSIM段は未実施。[設計](design/issue-403-similarity.md)。

## 2026-12-25 Fitts則でマウス移動時間を距離と対象の有効幅から決める機能を追加（Issue #401）

- `MouseMotionProfile` に `fitts_enabled`（既定は偽）、`fitts_a_seconds`、`fitts_b_seconds_per_bit` を追加した。有効時は `MT = a + b * log2(1 + D / W)` で移動時間を決め、既存の最短と最長に収める。`W` は目標を通る移動方向の線分の、矩形内の長さ。対象の大きさが不明・不正な時は距離比例の既存の時間に戻し、根拠（`MovementTiming`）を `InputPlan.movement` に残す。`windows_input` は window内の座標へ移すときに矩形も移す。Trace（Event）への書出し、マスク・多角形の有効幅、実マウス入力での確認は未実施。[設計](design/issue-401-fitts-timing.md)。
## 2026-12-25 終了・再起動の行動を安全に実行するTransition Executorを追加（Issue #386）

- `session_transition_executor.py`で`COMPLETE` / `STOP` / `RESTART_SESSION` / `RESTART_APP`を実行する状態遷移を追加し、入力の解放とSessionの終了を確認してからprocess操作へ進み、対象を再検証してから入力を許可する。再起動には回数と時間の予算がある。実process・実window・実入力のAdapter、Launch Profileの保存、`GameSessionController`への接続は未実装。試験はfakeだけ。[設計](design/issue-386-transition-actions.md)。
## 2026-12-25 通常SessionのFrame前処理backendを1か所で選び、Native利用不可時はPythonへ戻すようにした（Issue #380）

- `select_frame_preprocessor`を追加し、policy（`python`が既定、`native`、`gated`）、環境変数`KADOKA_FRAME_PREPROCESS_BACKEND`、読込状態・FAST_CVの有無から前処理器を1回選ぶ。Native不可（読込失敗、ABI不一致、FAST_CVなし、例外）はすべてPythonへ戻し、理由を診断に残す。`LiveObservationService`は既定factoryの時だけ選択結果をservice寿命で再利用し、`close()`でNative runtimeを解放する。既定はPythonのまま（#264のParity Gate未合格のため）。実DLLでの確認、使用中のNative失敗からの切替、`captured_source`の評価経路は未接続。[設計](design/issue-380-native-preprocess.md)。

## 2026-12-25 曖昧な画面条件を3値で判定するMatcher（Issue #385）

- `screen_condition_model.py`で入力契約`ScreenCondition`と意味判定Providerの境界を定義し、`screen_condition_matcher.py`でOCR・検出UI・Scene候補・知覚類似度を統合して成立・未成立・不明と根拠を返す。根拠が足りない時は不明にする。意味判定の呼出し、Session接続、実ゲームでの閾値確認は未実施。[設計](design/issue-385-fuzzy-condition.md)。
## 2026-12-25 Player Input Motion Profileと意味Actionの入力時間列への展開を追加（Issue #389）

- 版付きの`InputMotionProfile`（マウスの速さ・移動時間・加減速・経路の形・押下時間、キーは`KeyTimingProfile`を再利用、1操作の総時間の上限）を追加した。`expand_action`がclick・double_click・keyを時刻つきの`InputPlan`へ展開し、`run_input_plan`が注入した時計と待ちで段階を渡す（停止・例外時は押したままの入力を逆順に離す）。実入力の送信、`WindowsInputExecutor`への接続、経路の点の生成は未接続。[設計](design/issue-389-motion-profile.md)。

## 2026-12-24 クリック候補の操作点を領域の内側から一点決める純粋な解決器を追加（Issue #392）

- `bbox` と除外矩形と `seed` から、領域の縁を避けた内側の一点を決める `resolve_click_point` を追加した。bbox を持つ候補は中央 x/y へ縮退させず、bbox の無い候補は既存の x/y を互換として返す。不正・狭い・領域外・安全な点が無い場合は `blocked` で止める。入力・実クリック・SafetyGuard・Trace・既存の中央固定経路は未接続。[設計](design/issue-392-click-target.md)。
## 2026-12-24 キー入力を時間構造つきで実行（Issue #391）

- tapに非ゼロの押下時間、上限つきのhold、キー操作の間隔、`CTRL+S`形式のchord（逆順解放、危険な組合せは拒否）、Executor内のrepeatを追加した。Actionからのrepeat指定と実ゲームでの確認は未実施。[設計](design/issue-391-timed-keys.md)。
## 2026-12-24 終了・再起動条件のlistを評価するCoreを追加（Issue #384）

- `condition_list_model.py`で条件listをversion 1のJSONとして読込・検証し、`condition_list_evaluator.py`で信号と前回の状態から成立したActionを決める純粋な評価を追加した。実入力、Session接続、アプリ再起動は未接続（#386）。[設計](design/issue-384-condition-list.md)。
## 2026-12-24 停止を優先する常駐Core（Issue #699）

- `core/rust`に`runtime`と実行file `ai-game-player-core`を追加した。認証済みCommandを128件のqueueで処理し、Stopは別経路で先にlatchする。backendはFakeBackendだけで`input_authorized=false`。`ipc_windows`に受信済みbyte数の確認を足した。新しい依存はない。worker用の接続、切断後の再接続、Qtのclient、OS入力は未実装。[設計](design/issue-699-rust-runtime.md)。
## 2026-12-24 期待と実結果の比較を6状態の決定表で実装（Issue #686）

- `effect_comparator.compare`を追加した。分岐内はAND・分岐間はORで比べ、照合の不成立・曖昧・観測不能は`UNKNOWN`のまま返し、想定外の変化は一致した時も残す。予測の生成、因果の判定、Runtimeへの接続は含まない。[設計](design/issue-686-effect-comparator.md)。

## 2026-12-25 WGC契約試験の間欠失敗へ待ち合わせと診断を追加（Issue #1123）

- 診断の追加後の失敗で、`CreateForWindow` が `0x80070057`（E_INVALIDARG）を返すことを確認しました。返る理由は未確定です。
- 試験は、openの前にmessageを処理して `DwmFlush` を待ちます（仮説に基づく対処）。open失敗時はwindowの状態と診断用の2回目の結果を出力し、失敗のまま終了します。実装は変更していません。[設計](design/issue-1123-wgc-capture-flaky.md)。

## 2026-12-24 改善の起動口をModeの段階へ接続（Issue #1015）

- `SessionLightAdaptation.start_improvement` から、診断・Challenger作成（LEARN）、比較評価（EVALUATE）、Gateの採否（PROMOTE）を非同期に起動できるようにした。改善の実行中は推論のStepを拒否する。起動の契機（UI・CLI）とChampionの初回登録は未接続。[設計](design/issue-1015-improvement-path.md)。

## 2026-12-24 継承handle bootstrapとrole別・系統別の相互認証（Issue #698）

- `core/rust`に`bootstrap`（匿名pipeとSTARTUPINFOEXのhandle一覧で鍵を渡す）と`ipc_auth`（HMAC-SHA256の相互認証、session参加、roleと系統の認可表、切断時の失効）を追加した。OS入力、Coreの実行file、本番のlauncherは未実装。依存は`hmac 0.13.0`、`sha2 0.11.3`、`getrandom 0.4.4`。[設計](design/issue-698-ipc-auth.md)。
## 2026-12-24 WGC契約試験の間欠失敗の診断を追加

- CIの失敗4件は、すべて2回目以降の `kadoka_wgc_open_window` で起きていました。失敗したAPIは未特定です。起動の各段階、`open_window` の例外、試験のクラッシュ位置を出力するようにしました。
- 失敗そのものは未修正です。ローカルではaccess violationとframeのtimeoutも確認しました。[設計](design/wgc-capture-test-flake.md)。
## 2026-12-24 実装準備のIssue Form・PR Template（Issue #575）

- Issue Formに `spec_status`（既定 DESIGN_NEEDED）と実装Packet9欄を、PR Templateに Method Fidelity 表を追加した。記入規則は[実装準備の記入と移行](contributor/implementation_readiness.md)、設計は[設計](design/issue-575-readiness-templates.md)。機械的な強制は #576。
## 2026-12-24 局所要素の対応付けとBefore/After差分（Issue #684）

- 操作前後の`ChangeSnapshot`を固定規則で比べる`compare`を追加した。位置と文字の証拠だけで対応付け（IDは使わない）、競合は`UNKNOWN`、不在を証明できない出現・消失は`UNOBSERVABLE`にする。パイプラインへは接続しない。[設計](design/issue-684-localized-change.md)。

## 2026-12-24 操作前の予測を不変のExpectedEffectSnapshotとして固定（Issue #685）

- 予測の述語・分岐・来歴・確率分布を検査し、生成後に変えられない`ExpectedEffectSnapshot`にする`freeze_expected`を追加した。分岐内はAND・分岐間はORを保ち、時刻が検証できない時はUNKNOWN（time_unverified）にする。不正な入力は拒否し、digestは`expected-effect/v1`のcanonical JSONのSHA-256。予測モデル・比較・Sessionは含まない。[設計](design/issue-685-expected-effect.md)。

## 2026-12-20 Unix向け完了チェック

- 既存の `finish_task.sh` と `finish_task.bat` の対応・失敗時停止を検証し、Unixでの実行手順を明記。実行手順と検証範囲は[設計](design/finish-task-shell.md)を参照。

## 2026-12-13 Claude CLIの登録値とログイン事前確認（Issue #1005）

- Claude CLI（haiku・effort low）を #568 の登録契約へ載せる登録値 `build_claude_cli_registration` と、`claude auth status` で確かめる `ClaudeAuthChecker` を追加した。標準出力の本文は残さず、`loggedIn` の真偽だけを読み、固定コードで記録する。未ログイン通知は状態が変わった時だけ1回。実在の `claude` は試験で呼ばない。[設計](design/issue-1005-claude-cli-registration.md)。
- 引数の空文字列は登録契約が拒否するため、`--tools ""` は `--tools=` で表した。

## 2026-12-13 外部Agentの登録・Permission・Request契約と検問（Issue #568）

- 外部Agent（Claude CLI、Codex CLIなど）を共通の形で登録し、実行前に検問する `ExternalAgentRegistry` を追加した。型は全transport分を持ち、実行できるのは `cli_exec` だけ。同意・事前確認・同時実行数・呼出し回数のどれかが確認できない時は、呼ばずに拒否コードを返す（fail-closed）。起動は #569 の部品が行い、この部品は `RunnerPolicy` を作る値を渡すだけ。[設計](design/issue-568-external-agent-registration.md)。
- #569 の秘密名の判定を `is_secret_name` として公開し、登録側と共有した。検問1回は p50 約25マイクロ秒・p95 約41マイクロ秒（fake登録、1000回）。

## 2026-12-12 判断機をClaude haiku（low）へ切り替える設計（Issue #443）

- 開発環境の計算資源が逼迫しているため、判断機をOllamaからClaude haiku（`--effort low`）へ切り替える設計を追加した。接続はClaude CLI（`claude -p`）で、#443のExternal Agent Bridge上の薄いAdapterとし、非同期のMacroProvider（#879）として使う。実装は子Issueへ分割する。
- 実測で、このPCの単独CLIが未ログインであること、入れ子の `claude -p` が認証エラーで失敗することを確認した。ログイン（利用者の操作）後に、成功時の遅延などを確認する。[設計](design/issue-443-claude-cli-judge.md)。
## 2026-12-12 日本語コメント検査をブランチのpushでも動かす（CI修正）

- `japanese-comments.yml` がmainへのpushでしか動かず、マージ前検査（`tools/pr_workflow_evidence.py`）が要求する「PRのhead branchのpush run」が作られないため、全PRのマージが `required workflow runs for head branch ... are missing` で止まっていた。`push` の `branches: [main]` を外し、全ブランチのpushで動かす。検査の内容・必須workflowの一覧は変更なし。

## 2026-12-11 Windows長枠比較の得点OCR失敗を修正（Issue #795）

- 終局episodeの得点評価が終了表示のfade途中を撮ると、盤面確信度が下がりSCOREラベル探索が省略されていた。確信度が0.65未満の場合だけ2.0秒後の新しいframeを1回取り直す。閾値・OCRの受入条件・Safety・leaseは変更なし。取り直しても読めなければ失敗のまま。
- 描画済みのfade途中・完了画素（`tests/fixtures/2048/terminal-fade/`）と偽OCRの回帰テストを追加。[設計](design/issue-795-windows-long-comparison.md)。

## 2026-11-07 Orphan Reconciliation（Issue #790）

- `artifact_trash.py`の`ArtifactTrash`（intent record→rename→掃除→ack、使用量への残存byte加算）と、`orphan_reconciler.py`の`OrphanReconciler`（状態分類・dry-run・再検査付きapply・audit・`reclaim_budget`）を追加。`LocalRetentionFileSystem.remove_object`をtrash経由にし、`collect`・#789補償・`recover_pending`の削除途中停止でも半壊objectを残さない。`StoreUsage.trash_bytes`を追加。
- 範囲外（残件）: runtimeへの配線とauditの永続化（#840、親は#225）、corrupt objectの隔離。[契約](architecture/retention_core.md)、[設計](design/issue-790-orphan-reconciliation.md)。
## 2026-11-07 Windows長枠3 Provider比較の実装（Issue #795）

- `tools/compare_2048_windows_long.py`（provider順の6順列巡回、600秒内のepisode反復、recovery 2回、780秒hard timeoutの子process回収、hardware・条件fingerprint照合）、`tools/windows_long_comparison_stats.py`（指標・Wilson区間・bootstrap・符号反転検定、コード定数の閾値）、`tools/aggregate_2048_windows_long.py`（期待manifestを母数にした比較表・対比・感度分析・終了コード0/1/2）を追加。`run_episode`へ任意の`deadline_monotonic`を追加（`None`なら従来の短比較と同じ）。
- 別workflow `windows-long-comparison.yml`（`workflow_dispatch`＋週1回、required checks・rulesetは変更なし）。未計測は`unknown`、失敗・打切り・欠測は母数に残る。実測は手動実行後に#567へ記録。[設計](design/issue-795-windows-long-comparison.md)、[説明](architecture/windows_long_comparison.md)。
## 2026-11-07 Session Resource Registry / Cleanup Coordinator（Issue #786）

- `runtime/resource_lifecycle.py`に`SessionResourceRegistry`・`CleanupCoordinator`・typed lease/snapshot（`ResourceLease`、`ResourcePressureSnapshot` v1、`CleanupReport`、`ResourceLifecycleSnapshot` schema 1）を追加。Session/Generation/Task単位の一括解放、二重解放の防止、stale generationの借用拒否、借用中の解放保留、pressure/期限切れの上限付き解放（期限切れ→priority→古い順）、解放件数・推定bytes・所要時間のTrace（`resource.cleanup/v1`）を提供します。[契約](architecture/runtime_resource_lifecycle.md)、[設計](design/issue-786-session-resource-registry.md)。
- `ManagedSessionRuntime`がRegistryを1つ所有し（`resources`）、`close()`の先頭で閉じ、各stepを`task_scope`で包み、世代を`RunController.rearm_token`へ同期します。Registryの失敗・打ち切りでも後続のpipeline/provider/journalのcloseは続行します。
- 範囲外（残件）: pressure発生源の接続（#425/#546）、実owner（#571/#534/#334）のAdapter登録、長時間増加の判定（#787）。

## 2026-11-05 Windows長枠3 Provider比較の設計（Issue #795）

- Cycling・Baseline・Belief Plannerを、同一VM・同一seed集合・同一wall予算（各600秒）で比較するRunner/Reportの設計書を追加（実装は後続PR）。既存`CampaignRunner`はABSTAIN保留を即失敗にするため流用せず、短比較の`run_episode`にdeadlineを足して使う方針。[設計](design/issue-795-windows-long-comparison.md)。
- 失敗・打切り・欠測を母数に含め、未計測は`unknown`（0にしない）。対応ありbootstrap区間・符号反転検定・Bonferroni補正、最小8 block、verdictは条件を満たす時だけで、緩和手段を持たない。
- 長枠は`workflow_dispatch`＋週1回の別workflowに置き、required checks・rulesetは変更しない。

## 2026-11-05 Observation Lease失効の根因修正（Issue #794）

- CI E2Eの`runtime_not_active (lease_expired)`の因果を2件の自然失敗ringで特定: CPU-boundな認識処理とのGIL競合でheartbeatの永続読取・書込が数百msに伸び、「完了後に0.25秒待つ」周期のため更新間隔が761.5ms/749.7ms＋書込となって0.75秒TTLを超えた。[設計](design/issue-794-observation-lease.md)。
- heartbeatを開始時刻基準の周期にし、永続Stop確認と書込を1回のcross-process lock内の条件付き書込（`AtomicJsonStore.replace_unless`）に統合、更新時刻を書込直前に取得。lock/書込の冗長なsyscallを削減。TTL・watchdog・Stop・fsyncは不変。
- 安全側の修正: 失効済みleaseをheartbeat/観測/完了処理で延長しない。読取と書込の間にwatchdogが書いたStopを`active`で上書きしない（lost update）。closeが直前の状態・理由をjournalへ残す。
- heartbeat診断schema 2（`renewal_mono_ns`、`lease_expired`、`summary`）とcampaignの`heartbeat_lease_budget`出力を追加。
- `tools/run_windows_e2e.py`: sample UIの最初の描画前に候補0件で即失敗する起動競合（leaseとは別原因、`origin/main`でも再現）に対し、確認済み候補が得られるまで読取専用で最大20秒待つ`wait_for_sample_ready`を追加。入力は送らず、期限切れは失敗。
## 2026-11-05 merge gateのDraft事前検出と読取照会の有界再試行（Issue #807）

- `tools/finish_pr_merge.py`は`gh pr view`で`isDraft`を取得し、Draft PRをCI待機前に「Pull request is a draft」と明示して停止します（自動でreadyにはしません）。merge直前の再取得でも検査します。[設計](design/issue-807-merge-gate-draft-retry.md)。
- `gh pr merge`が通信失敗以外のエラー本文で失敗し、REST確認で同じheadのPRがopen・未mergeなら「PR was not merged」とGitHub CLIのエラー本文を表示します。timeout等で結果を確定できない場合は従来どおり結果不明として停止し、本文を先頭に表示します。
- 読取専用のGitHub照会（PR状態・checks・checks待機・review thread・Workflow Run・merge後確認）は、`TLS handshake timeout`等の一時的な通信失敗に限り10秒・30秒間隔で最大3回試行します。`--watch`は60分の共通予算内。`gh pr merge`は再実行しません。
## 2026-11-05 Noisy Provider性能予算の判定をrunner揺らぎに強くする（Issue #811）

- `tools/run_noisy_provider_benchmark.py`を、従来と同じ測定を独立した5 round（`--rounds`、奇数かつ3以上）で繰り返し、roundごとのp95の中央値で予算判定する方式へ変更。予算値・Windows multiplierは変更しません。reportは`noisy-provider-benchmark/v3`でround別p95・最悪round・結合p95を残します。
- 疑似時計と軽量Engineの回帰テストで、処理量2倍・全roundの尾部退行・過半数roundの遅延は不合格、1 roundだけの停止とPR #732相当の僅差超過は合格になることを確認。安全不変条件の違反は従来どおり終了コード2（fail-closed）です。[判定方法と根拠](E2E受入試験手順.md)、[設計](design/issue-811-perf-budget-robustness.md)。
- 付随: `tests/test_runtime_boundary_benchmark.py`のspawn IPC往復テストだけ応答期限を60秒にし、高負荷のfull suiteでinterpreter起動待ちによる偽の`TimeoutError`を避けます（製品の既定5秒と期限切れテストは変更なし）。

## 2026-11-04 自己成長ループの設計書を追加（Issue #800）

- Open Issue全件の点検に基づき、`doc/architecture/` へ設計書6件を追加。全体の成長ループと方針適合の評価・追加手法D1〜D21（[自己成長ループ](architecture/self_improvement_loop.md)）、自己進化Reasoner（#769）、汎用評価v2（#760）、結果解釈（#643）、適応計算と信頼性（#406・#409）、能力ベンチマーク（#714・#735）です。
- 設計のみで、コード・設定・CI・実行時の動作は変更しません。D番号の提案は設計者の承認前は正本ではなく、採否は#800で記録します。

## 2026-11-04 Experience Retention Core（Issue #164）

- Artifact Store上の保持記録索引と`RetentionCollector`を追加。soft budget/hard limit、Protected（どの理由でも削除しない）、型別TTL、同一digestのexact dedupを、決定的な純粋関数`plan_retention`で判断します。削除順序は重複→TTL→古い順のbudget退避です。[設計](architecture/retention_core.md)。
- 外部参照中のArtifactはTTL・budgetでも削除せず、索引を先に原子的置換してからobjectを削除します。削除先はroot内の正規配置かつsymlinkなしの場合だけで、索引・metadataの破損やsize不一致は何も変えずに停止します（fail-closed）。
- 言語非依存の索引/policy契約`config/retention_index.schema.json`・`config/retention_policy.schema.json`（時刻は整数UNIXエポックms）を追加。Artifact Storeへ`read_metadata`/`object_path`を追加しました。runtime接続・orphan自動削除・プロセス間lockは未実装です。

## 2026-11-04 merge gateのpush証跡をPR head branchに限定（Issue #719）

- `tools/pr_workflow_evidence.py`のpush Workflow Runを、head SHA・pathに加えて`head_branch`がPRのhead branch名と一致するrunだけから選ぶよう変更。同じcommitへのtag push・別branch pushで成功したrunが、PR branchのpush失敗を隠さないようにしました。一致runが無いpathは従来どおり欠落として停止します（fail-closed）。
- `tools/finish_pr_merge.py`は`gh pr view`で`headRefName`も取得し、欠落・空ならWorkflow Run照会前に停止します。pull_request runは従来どおりPR番号とhead SHAの関連付けで検証します。
- 成功時の表示「Required N workflows」を固定の7から`REQUIRED_WORKFLOW_PATHS`の件数（現在8）へ変更しました。
- 同一SHAでbranch push失敗→tag push成功の再現テスト、tag/別branch/型不正のhead_branch、head branch名欠落の停止テストを追加しました。

## 2026-11-01 参照2048の発光・得点認識回帰（Issue #659）

- 実プレイの256発光で盤面矩形が11px拡大する回帰を、行端点の中央値と幾何支持で修正。色距離/確信度の既存閾値を保ち、未知セル補完はせず候補を拒否します。
- 修正版5ed5の画像だけを用いるdepth1実プレイではseed479/480各180手・360遷移/観測完了を照合し、元の135/131手の認識停止を越えました。測定headと限界は[認識資料](architecture/reference_2048_recognition.md)へ記録します。
- 比較probeのOCR bboxを保持し、SCOREの位置対応・明示文字列以外の曖昧な得点をunknownへ。元失敗2画像と複数glow/scale/位置/overlay、未知色・得点負例を回帰化しました。[設計と検証範囲](architecture/reference_2048_recognition.md)。
- 機能親37bbの一時planning IPC改善・通常OFFの失敗後診断を通常mergeし、659の認識codeとfixtureを保持。元8dcの数字tileが描画されない初期空画面、294の12保留失敗は元glow回帰と区別し、新headのWindows CIを別に要求します。

## 2026-11-01 任意Plannerと一手実行の接続（Issue #567）

- 37bbの全18比較は17成功/1初期化失敗、Planner72実入力/保留0と両600秒成功を保存し、失敗PNG/元時刻・hash・HB/CDPを保全。私有固定ゲームHTTPだけ有限backlog32を要求し、GET工程の診断欠落flagと事後ResourceTiming/Grid/Tile有無を追加します。Linux機構/反事実試験は元Windows原因や新head成功の証明ではなく、元予算・未知拒否・入力条件は維持します。
- 294は63/64必須CIと両600秒Campaignが成功、PR480 Plannerの12保留/実入力0は失敗として保持。一時planning IPCだけ単一encode/flush-close/atomic publishと有界raw再利用へ分離し、一般Store/lease/Stopの永続化・400ms等の元条件は維持。取得済み固定artifact3step/actions:readを除去し、旧empty/lease原因未確定と新Windows未確認を明記します。
- 8dcの空盤面45秒失敗とcontrol lease失効を保った一時診断を追加。同一最後frameの保全後だけ事後CDPを一度実行し、明示heartbeat memory snapshotをclose前に保存。通常OFF/元エラー/入力・lease・TTL・合否を維持。標準artifact download→bounded exportは元検査後の一時stepとし、次の原因修正で除去します。原因修正・新Windows成功は未確認です。
- 短比較の初期parityをSAFE_IDLEで検証し、元Run token・同一絶対45秒期限・新物理frame・既存5秒age/Stopを初回activationまで保持。通常600秒経路を維持し、固定d4e15a1の新phase実Windowsは全18試行成功/213実入力=盤面変化/3保留/全Stop・旧世代拒否を確認。機能コードhashを保った資料のみの後継headの必須CIと600秒受入は別に確認します。175の旧phase全18成功/212入力/4保留は別cohortへ保存し、起動前testは元15秒/4候補で未準備を待ちます。
- 参照2048のnonterminal全空盤は画素confidenceを保持して未準備とし、汎用Coreの共通合法手無しをcontrolled cutoffへ分離。評価OCRはbinary空時だけ同じ2ROIのgray/無whitelistへ進み、literal numeric/.65/端切れ/矛盾拒否を維持。親processの予算内工程時刻は診断だけに保持し、400ms/TTL/child wire/入力は変更しません。
- 評価Scoreのengine差を固定128条件で診断。同RGB/modelのWin0空を保全し、whitelist/出力形式/白余白整列/階調を同じ変換で比較。選択mode/.65/入力/学習/0期待値は変更しません。
- 実request以後の物理frameをread_fresh/初期parity後に要求し、旧queueはlease前に破棄。空の予算保留通知は完成SELECTの受領期限と区別し、比較だけmax12判断attempt/holdも消費してfresh再計画します。400ms/3s/4s/5s/GUI停止仕様は維持。評価Scoreは全foreground union＋異なる2marginへ進め、Winの0画像失敗をPSM/model/画素hash診断で再検証します。
- 評価専用Score OCRで、同frameのSCORE panelを局所Otsu/連結成分で分離しbilinear3倍・二値化・白余白を追加。文字推測や値補完をせず、0.65/二幅一致/元support端切れ拒否を維持。9実Win header×2geometryと元4桁画像を回帰化し、実OS失敗を成功へ書換えません。
- Windows planning専用publicationをFileRenameInfoEx/REPLACE_IF_EXISTS|POSIX_SEMANTICSへ変更。一般atomic_jsonは維持し、未対応はfail-closed。5bbcのWindows実OSで旧handle維持・新規open=newの20回とnative30ケースを確認しました。別のc974 stressでは深さ未完のcompute_budgetが残り、全32gate完了とは扱いません。
- 実ログのWGC timeout約2秒とbackend切替時の署名拒否に対し、独立の短比較だけWGC待ちを250msへ明示設定。一般capture/既存600秒Campaignの2000ms、5秒実観測age、Planner4秒TTL・3秒再観測予算は維持し、調整後Windows gameplayは次CIで検証します。
- 初期parityの両未知を成功へ変えず、既存ready期限内・最大2回の新しい実frameだけで再検査し、available/parity成立後に入力開始。final-markerの順序回帰は固定clockと同期protocolで最終再読を直接検証し、実worker予算・遅延拒否・OS probeは維持します。
- SELECTだけを既存Verifier/Safetyへ渡し、非SELECTは操作履歴と分離。Sessionは有限なfresh再観測をProviderの外で処理します。
- 入力前の新Frame/semantic state/候補実体/期限/Run世代を照合し、実receipt後に新しい実観測で再計画します。予測terminal/valueは実Outcomeへ渡しません。
- 画面Recognizerだけを使う任意2048 profileとWindows Campaignの明示比較CLIを追加。未校正global riskはunknownを維持し、既存Windows600秒gateは変更しません。[設計・忠実性と限界](architecture/planner_runtime.md)。
- Windows短比較の各provider終了時に、失敗段階・元探索理由・入力件数・score読取状態・Stop/旧世代検証結果の有界JSONをjobログへ出力。成果物が取得できない場合も未検証を成功へ置換せず診断できます。
- 得点評価だけにSCOREラベル由来の数字行OCR（拡大・2幅一致・端切れ拒否）を追加。元Snapshotの版/期限と工程時間を診断し、短比較は実盤面変化も必須にします。既定depth2の固定3seed実画面比較を、旧失敗cohort・Windows未達と区別して保存します。
- Windowsの追加診断はworker例外の固定分類、実frame生産/受領/OS送信時刻を分離。得点にもclockと2つの鮮度barrierを適用し、短比較の明示Native FAST_CV profileは同画素の候補・意味・判断の同値とDLL hashを検証します。既定の入力OCR/Campaign/TTL/Safety期限は維持します。
- 実ログのcheckpoint_publishアクセス拒否に対し、Windows親readerへdelete共有とplanning限定POSIX publicationを組み合わせます（reader共有だけでは従来os.replaceの失敗が残りました）。未来時刻のWGC frameは既存の契約違反経路で破棄してGDIを新規取得し、解析中の5秒失効もcache公開前に拒否します。

## 2026-11-01 ウィンドウ一覧更新ボタンの補足説明（Issue #475 / PR #615）

- Play画面の「一覧更新」へ共通ToolTipを接続し、ゲームのウィンドウを起動・再起動した後に一覧を取得し直す操作を案内します。マウスのホバーとキーボードのフォーカスで表示します。
- mainのPlayer Seat・配色・実入力の許可欄を保持し、一覧更新ボタンの既存のクリック処理を共通ToolTipの追加後も利用します。説明の表示自体はゲームへの入力を開始しません。
- 共通ToolTipはマウス進入とキーボードフォーカスを別々に保持し、両方が離れた時に閉じます。クリック・Esc・対象の非表示・破棄では従来どおり直ちに閉じます。


## 2026-10-31 emSignインシデント対象の特定とpipの信頼源（Issue #513）

- 公開アドバイザリGHSA-6q48-6c7w-9gw2と、certifiの公開版（2026.7.22・10.18・10.19・10.23）の比較から、インシデントの対象ルートは`emSign ECC Root CA - G3`だけと特定しました。前回の棚卸しで残っていたemSign Root CA - G1・C1・ECC C3は対象外です。
- `tools/trust_inventory.py`は、eMudhra/emSignの証明書ごとにインシデントとの照合結果を表示します（対象ルートのフィンガープリント一致、対象ルート名を発行者または主体に持つ証明書、既知の対象に該当なし。最後は安全の判定ではない）。bundleとWindowsストアごとに該当件数も表示します。合否判定ではなく、終了コードは変えていません。
- pipの設定ファイル（場所・有無・証明書関連の設定。`global`節とコマンド別の節を区別し、環境変数を優先）を読み取り専用で記録し、pipのversion・同梱truststore・`legacy-certs`の指定から、pipが使う信頼源を表示します。ローカルのpip 26.2.2は、Windowsの信頼ストアとpip同梱certifiを使います。pip同梱certifiに対象ルートは無く、Windowsストアでは確認時点で未検出です。設定を読めない場合と`cert`指定時は`unknown`と表示します。
- `tests.yml`の棚卸し結果をjobのログにも出力し（ランダムなトークンの`::stop-commands::`でworkflow commandの解釈を止めて出力し、レポートが無い場合は警告）、CIの実際の値を文書へ記録できるようにしました。PyInstaller配布物の確認は#515に残ります。

## 2026-10-29 Provider・参照ゲーム宣言のmain追従（Issue #475 / Draft PR #177）

- 最新mainの安全CI、コンテキスト削減、ソース案内を保持し、旧Draftの競合を解消します。完了済み#178のNoisy ProviderはPR #458の現行実装を使用し、旧Draftの別実装を重複として除外します。
- Provider・設定スキーマと固定ソース宣言のcheckを追加し、リポジトリ内の必須check定義を29件へ合わせます。GitHubの実rulesetは自動変更しません。実推論・全ゲームの実プレイ・1.0配布受入れは未完了です。
- 参照ゲーム取得では固定SHAと保存先を検証し、既存ディレクトリの取得元や未保存・無視対象ファイルを確認してから再取得します。GPU計測では不正な間隔を子の起動前に拒否し、中断時に起動した子だけを回収します。

## 2026-10-31 賢者ミスクのPlayer Seatとアプリ全体のテーマ（Issue #156 / #155の一部）

- Navigatorの下部にPlayer Seatを置き、Development既定のoccupantとして賢者ミスクを表示します。64pxの原画を整数倍のnearest-neighborで128pxへ拡大し、ぼかしを入れません。表示名、状態、短い吹き出し、License名を表示し、停止・要確認以外の状態ではゆっくり上下に浮遊します。
- 画面取得（連続実行を含む）は「観察中」、判断とdry-runの実行は「考え中」、実入力の実行だけを「操作中」、結果表示とSession完了は「評価中」、停止は「停止」（実行中workerの完了待ちでも即時）、失敗・連続実行の画面取得失敗・状態評価の失敗は「要確認」としてPlayer Seatへ反映します。停止・要確認では浮遊を止めます。エラーは従来どおりステータス表示とエラーダイアログでも確認でき、Player Seatだけに依存しません。
- 描画方法から独立したPlayer状態（8種）とPlayer Asset Pack manifest（表示名、画像、SHA-256、License名・参照先、出典、profile、状態別メッセージ）を追加しました。manifestはschema_version 1、Pack外を指さない相対画像パス、記録されたSHA-256と画像の一致を要求します。画像が欠けた場合（SHA-256の記録なし）は表示名の頭文字、manifestを読めない場合は汎用Playerへfallbackし、Player Seatの描画失敗をCore処理へ伝えません。
- 賢者ミスクの原画（Tomiya Character License v1.0.1）を`src/ai_game_player/assets/players/wise_misk/`へ同梱し、Windows bundleにも含めます。1.0.0 Release用のoccupant差し替えは未実装で、#155に残ります。
- アプリ全体を賢者ミスクの原画と同じ黒・白・灰の配色へ揃えました。ヘッダーにミスクのアイコン、選択中のWorkspaceとボタンは白地に黒文字、停止ボタンだけを白文字とのコントラスト比4.5:1以上の赤（無効時は灰色）、要確認を黄で表示し、狭いウィンドウでも停止ボタンを優先して配置します。ToolTipも白い吹き出しに揃えました。操作、停止処理、実入力の既定値は変更していません。

## 2026-10-29 具象クラス起点の多段継承の規約（Issue #475 / PR #604）

- 新規・変更するプロジェクト所有コードでは、連続する3クラスが`具象A → B → C`となる継承を禁止します。暗黙の最上位基底型とインターフェースは対象外です。より厳しい既存規則を優先し、対象機能のGitHub IssueまたはそのIssueが参照する設計書に、理由と範囲を記録した例外を認めます。
- 継承より委譲・合成を優先する設計原則と、実装規約を言語仕様・テスト用入力へ誤適用しない条件を追記しました。実装、継承解析、既存コードやCIの合否判定は変更していません。

## 2026-10-29 実入力の許可欄の補足説明（Issue #475 / PR #601、PR #507を置換）

- 「実入力を許可」のホバーまたはキーボードフォーカスで、許可後に操作を実行した場合の入力、判断だけの場合の入力なし、連続実行中・処理完了待ちの設定変更制限を説明します。
- PR #511で統合した共通ToolTipを使います。PR #507の重複した旧ToolTip・停止案内は最新mainを保持し、実入力の既定値・チェックボックスの処理・停止処理は変更しません。


## 2026-10-29 サンプルE2Eの完了公開と候補取得の競合（Issue #597）

- 実入力後の完了確認では未完了でも、次の判断時に許可候補が空になった場合は完了条件を再確認します。先行する実入力と操作記録があり、停止要求や実行世代の変更がなく、完了確認が厳密なTrueを返した場合だけ、追加入力せず到達成功を記録します。
- 完了の再確認は判断呼出し中の規則判断の許可候補なし例外に限定します。観測・完了確認コールバックの例外は再確認しません。不正な候補、安全拒否、キャプチャ失敗、停止、完了確認の例外を成功へ変換しません。再確認の読取失敗は元の候補なし例外とともに記録します。
- サンプル状態の読取ではcompletedのbool値を要求します。ファイル欠落、読取失敗、不正JSON、欠落・非boolのcompletedは例外を伝え、未完了として隠しません。
- 再確認による成功は独立したmilestoneイベントに記録し、実行していない操作や安全評価を追加しません。実入力の確認、600秒の継続条件、CIの合否基準は維持します。

## 2026-10-29 停止ボタンの条件付き案内（Issue #475 / PR #595）

- 停止ボタンのToolTipへ、Escは本アプリにフォーカスがある場合、F12はWindowsの場合に停止を要求することを記載しました。
- Windowsの連続実行中は、自動操作以外のマウス移動を検出すると停止を要求することも説明します。非Windowsの案内にはF12とマウス移動停止を含めません。
- Play画面の固定案内も、共通の停止方法と詳しい条件を確認する操作へ揃え、利用できる追加手段が必ずあるようには案内しません。文章はPlay領域の幅に合わせて折り返します。
- PR #511の共通ToolTipへ案内を接続し、停止処理自体は変更しません。停止完了までの時間を保証する文面は使いません。

## 2026-10-29 ヘッダーの補足説明（Issue #475 / PR #511）

- Inspector・Bottom Panel・停止ボタンへ、400msのホバーまたはキーボードフォーカスで説明を表示します。説明窓はフォーカスを奪わず、退出・クリック・Esc・非表示・対象破棄で閉じます。説明窓の位置はTkが報告する仮想画面の範囲へ調整します。
- 共通ToolTipは対象破棄時に表示タイマーも取り消します。停止ショートカットの説明はOSに合わせ、停止・実入力の処理自体は変更しません。
- PR #511の設定画面ボタンへの案内追加は、この基盤変更から分離してIssue #475で継続します。今回の対象は共通部品とヘッダー3ボタンです。

# Versions

## Versioning policy

Application versionとSchema/API/ABI versionは独立して管理する。

### Application

正式リリース前は先頭を必ず `0` とする。

- `0.0.0`: 開発開始点
- `0.0.1`: 軽微な修正・小変更
- `0.1.0`: 大きめの機能追加・開発マイルストーン
- `1.0.0`: 最初の正式リリース
- `1.0.1`: 正式版のbugfix / 軽微変更
- `1.1.0`: 通常の機能追加
- `2.0.0`: 大規模breaking change

現在の `0.1.0` は既に到達した開発マイルストーンとして維持し、巻き戻さない。

### Schema / API / ABI

対象contract自体が更新された時だけversionを上げる。Application version変更だけでは連動して上げない。

```text
app_version                     0.1.0
native_runtime_abi_version      1
inference_provider_api_version  1
decision_context_schema         1
experience_schema               1
stage_envelope_schema           1
plugin_manifest_schema          1
```

各contractのbreaking/compatible変更規則は、そのmachine-readable schemaまたはarchitecture documentを正本とする。

## Unreleased

- Ready判定（#681）を使い、依存が完了して`pinned_main`の祖先にある実装Packetだけを選ぶ選択器と、8000文字のpackの原子的な書込みを`tools/ready_issue_selection.py`に追加しました（#682）。読取回数は本文・依存とも1起動20件で打ち切り、続きはcursorで返します。`issue_context.py`に`--ready`と`--cursor`を追加しました（既定の挙動は変えません）。GitHub APIとgitの読取りを`tools/ready_issue_live.py`に、CLIを`tools/ready_issue_cli.py`に置きました。実GitHubでの接続試験は未実施で、試験は偽のAPIとgitで確かめます。
- 入力の動きの設定と、揺らぎのあるマウスの経路の計算を追加しました（#980 段階1）。外部コマンドには触れず、試験は偽物で確かめます。
- 入力を、賢者ミスク（おばけ）らしい動かし方にする設計を書きました（#980）。ゆっくり・ゆらぎの動きと、利用者のPlayer向けの操作経路のプリセットを定めます。段階1以降の実装と、実機での確認は未実施です。

- 操作対象を固定の座標表ではなく画面から見つける設計を書きました（#981）。段階1・2の実装と、実機での確認は未実施です。
- SpdHostのXvfb起動を`-displayfd`の報告で確かめるようにし、外部のXサーバーに番号を取られたautoの起動は別の番号で取り直すようにしました（#971）。

- 接続部品と賢者ミスク自身の能力の責務の境界、試験の区分（T1〜T4）を設計書にまとめ、根本目標に一文を追加しました（#970）。

- 根本目標の「人間に近さの判定基準」を追加し、自己レビューを8観点（賢者ミスクへの寄与）にしました。新規の設計書に「賢者ミスクへの寄与」節を必須にする`tools/check_design_purpose.py`を`finish_task`へ組み込みました（#974）。

- Issue #942: SpdHostの並列実行安全性を追加。displayを`"auto"`で自動割当（`spd_host_display.py`の`claim_display`）、work_dirを`FileLock`で排他（使用中は`WORK_DIR_BUSY`）、停止失敗を警告ログへ記録、Xvfbの終了を接続確認より先に判定。設計は`doc/design/issue-942-spd-host-parallel.md`。
- Issue #945: `SpdHostConfig`の画面の大きさを1280×720だけに限定。HUD認識が1280×720専用のため、他の値は起動前に`INVALID_CONFIG`で断る。設計は`doc/design/issue-945-spd-fixed-resolution.md`。
- Issue #946: SPDのCIが保証すること・しないことの表、合成HUD画面（数字0〜9・桁変化・領域端）の試験、実機用の1組除き評価スモーク`tools/spd_hud_smoke.py`を追加。設計は`doc/design/issue-946-spd-ci-guarantee.md`。
- Issue #962（途中）: SpdHostの番人（持ち主が死んだらプロセスグループを止める）、グループの孫の確認、ロックの置き場所を`/tmp`から実行時領域へ。Xvfbの`-displayfd`（外部Xサーバーとの競合窓）は残件。設計は`doc/design/issue-962-spd-host-limits.md`。
- Issue #960（途中）: `SpdHostConfig.first_build_timeout_s`を追加。未ビルドに見える時だけ、ゲームの描画待ちを長くできる（既定は従来どおり）。実機での確認は未了。設計は`doc/design/issue-960-spd-startup-timeout.md`。
- 運用: PR待機を機械化。`tools/pr_wait.py`（headごとに1本の待機・CIとレビューが出揃ってから判定を1回出す）と`.claude/hooks/guard_push_batch.py`（待機中のpushを止める）を追加し、`babysit`の手順を「通知を購読せず待機1本」に変更。
- Issue #941: SPDの画面取得に、失敗の分類と再試行を追加。`SpdAdapterFailure`に`retryable`を足し、`observe`は一時的な失敗（時間切れ・非ゼロ終了・PNGでない・途切れ）だけ、既定で最大3回（`capture_attempts`で変更可）、0.2秒間隔で再試行する。道具が無い・大きさ違いなどは即座に返す。入力は再試行しない。差し替え口`SpdScreenDriver`（`spd_screen_driver.py`）を追加。Windowsは対象外と決め、理由と代替（WSL2は未確認）を設計書に記録。範囲外: 起動側（#942）。[設計](design/issue-941-spd-recovery.md)
- Issue #921: Shattered Pixel Dungeonの画面からの値の認識の調査を`doc/design/issue-921-spd-screen-recognition.md`に追加した（コードの変更は無し）。実機（1280×720）で、階層・HP・レベル・経験値・メッセージの表示位置と見え方を整理し、tesseract 5.3.4で試した。メッセージとレベルは正確に読めたが、HP・経験値・階層の数字は、欠けたドット字体のため、試した前処理（閾値・拡大率を変えた8通りを含む）の範囲では読めなかった。数字は固定領域のグリフのテンプレート照合が有力な案だが未測定（#929）。認識結果は値・確信度・取得時刻の形で#920の照合へ渡す案を示した（確信度の値と誤読の棄却基準は未決）。試した画面は値が変わらない1つの状態だけで、精度の測定は後続。[設計](design/issue-921-spd-screen-recognition.md)
- Issue #920: Shattered Pixel Dungeonのセーブの読み取りと照合を追加。`spd_save_reader.py`が`game.dat`（階層・HP・HT・レベル・スコア・持ち物の数など）、`depth*.dat`（地形・敵の種類と位置・アイテムの山の位置）と`rankings.dat`の直近の記録（`latest`の添字。勝敗・到達階・スコア・原因）を、gzip圧縮のJSONから読み取り専用で型つきの値にする（圧縮16MB・解凍後64MBまで）。欠けた項目・型違いは補わず`invalid_format`、死亡後の1バイトの`game.dat`は`invalidated`、壊れた・途中切れは`unreadable`、対応する版は`game.dat`・`depth*.dat`が整数の版コード932（実機の値）、`rankings.dat`の記録が`v4.`で始まる文字列で、他は`unsupported_version`で返す。`spd_save_check.py`は認識した値との照合結果（一致・不一致・比較不能）を返し、セーブが書き出し直後でないときは、変わりうる項目（階層を含む）を比べない（#917）。範囲外: 勝利の記録の実機確認、画面認識との結合（#921）。[設計](design/issue-920-spd-save-reader.md)
- Issue #919: Shattered Pixel Dungeonの画面取得と入力のAdapterを追加。`spd_screen_input`相当として`spd_adapter.py`の`SpdScreenInputAdapter`が、`spd_x11_driver.py`（ImageMagickの`import`で画面をPNG取得、`xdotool`＝XTESTでクリック・キー）を使い、観測（PNGと取得秒）と操作（click・key・wait）を扱う。座標・キー割り当ては`spd_ui_layout.py`の`SpdUiLayout`（設定の辞書から作る）へ外出しし、実機で確かめていない操作は`unconfirmed_operation`で拒否して何も送らない。画面の大きさが表と違う観測は`capture_failed`にする。失敗は`SpdAdapterFailure`の種類で返す。画面画像はリポジトリへ取り込まない。実測: Xvfb 1280x720で取得は約0.055秒（初回約0.5秒）。範囲外: 実際のSPDの座標表の値（画面を見て確認する作業）、画面認識（#921）、セーブ読取（#920）。[設計](design/issue-919-spd-screen-input.md)
- Issue #918: Shattered Pixel Dungeonのプロセスホストを追加。`spd_host.py`の`SpdHost`が、Xvfb→ウィンドウマネージャ→SPDのINDEV版（`:desktop:debug`）の順に別プロセスで起動し、描画の準備（ログの目印）を待ち、異常終了を検出し、逆順にプロセスグループごと停止する（孫プロセスも止める）。保存先は`XDG_DATA_HOME`で隔離し、`settings.xml`には`custom_seed`と`intro=false`だけを書く。失敗は`SpdHostFailure`の種類（設定不正・非対応環境・起動失敗・ディスプレイ未準備・描画未準備・予期しない終了・停止失敗）で返し、起動失敗時は起動済みのプロセスを残さない。目印の無い空でない作業ディレクトリは何も消さずに拒否する。Windowsでは起動せず`unsupported_platform`を返す。ゲーム本体・素材・Xvfbは取り込まない。範囲外（残件）: 画面取得と入力（#919）、セーブの読み取り（#920）、画面認識（#921）、勝利の記録（未確認）。[設計](design/issue-914-spd-connection-design.md)
- Issue #895（第2段）: PR作業の繰り返し確認を`tools/pr_digest.py`にまとめました。PRの状態・CI件数・失敗チェック・botの指摘の見出し・未返信を1回で出し、`--rerun-failed`で全runが完了し失敗かつ未再実行の時だけ失敗ジョブを1回再実行します。レビュースレッドの解決状態はGraphQLでしか取れないため対象外（MCPで確認）です。再実行の要求がGitHubの状態に反映されるまでの短い遅れの間は、「1回だけ」を保証しきれません（実行中のrunがある間は何もしない条件とPOST直前の再確認で窓を狭めています）。[設計](design/issue-895-reading-indexes.md)
- Issue #895: 読む時のトークンを減らす自動生成の目次を追加。`tools/generate_module_index.py`（モジュール目次・責務表・グループ間の依存図、`generated/module_index.md`）と`tools/generate_doc_index.py`（全文書の題名と先頭の1文、`generated/doc_index.md`）を`generate_docs.py`へ接続し、陳腐化を`--check`とfinish_taskで検出。手書き図の下書き用に`tools/diagram_hints.py`（見出し・表・参照・Issue番号の抽出）を追加。繰り返し手順のスクリプト化は別Issue。[設計](design/issue-895-reading-indexes.md)、[AI_CONTEXT](../AI_CONTEXT.md)
- Issue #495: `CandidateMerger`の「同一IDなら同一対象」の無条件統合を廃止。`CandidateIdentity`/`ground_pair`で対象の同一性を証拠から判定し、同ID異対象は衝突として許可候補から除外、異ID同対象は出所と元IDを保持して統合する（`merge_detailed`追加、既存APIは互換）。128候補・16,384比較の上限付き。[仕様](design/issue-495-candidate-identity.md)
- Issue #853（一部）: `merge_detailed`が統合済みグループの全メンバーと照合し、全員SAMEのときだけ統合する（SAMEと他が混在すれば曖昧として保留）。`ground_pair`は矩形が重ならない設定済み・認識済み候補を近接だけでは同一視しない（画像由来を除く）。MergeContext配線・Trace/UI理由・ラベルなし/bboxなしの扱いは残件。[仕様](design/issue-495-candidate-identity.md)
- Issue #853（接続）: `merge_context_from_features`で観測のcapture情報から`MergeContext`を作り、`application_workflow`と`pipeline`の統合呼出しへ渡す（外部指定のOCRには付けない）。Trace・候補UIの理由表示とautomation候補の出所文脈は残件。[仕様](design/issue-495-candidate-identity.md)
- Issue #853（理由表示）: 統合で外した候補（衝突・曖昧・不正な矩形・候補数超過）の理由を、画面の評価欄に表示する。表示専用で操作候補にはしない。Trace記録とautomation候補の出所文脈は残件。[仕様](design/issue-495-candidate-identity.md)
- Issue #967: GUIの画面準備で外した候補（ID衝突・候補数超過）が、`DecisionPipeline`の再統合で許可候補に戻る不具合を修正。統合済みの候補を返すsource（`MemorySource`）は再統合せず、追加のOCR結果は拒否する。[仕様](design/issue-495-candidate-identity.md)
- Issue #553: 認識手法の信頼度プロファイル（宣言・実測・校正を区別し、該当なしは不明）と、同じ出所の証拠をまとめる相関グループを`method_reliability`に追加。実行経路への接続は#555、重みを使う統合は#554。[仕様](design/issue-553-reliability-profile.md)
- Issue #554: 同じ出所の結果を1票にして値を統合し、衝突・低い点数・信頼度不明では再観測かフォールバックを返す`evidence_fusion`を追加。点数は確率ではなく、危険の印は多数決で消えない。実行経路への配線は#555。
- Issue #555: OCRの手法ごとの寄与を、判断材料と記録へつなぐ`fusion_context`を追加。`ContributionAdapter`が`ocr_results`を位置（IoU 0.5以上の連結成分）ごとの問いにまとめ、#554の統合結果を`method-contribution/v1`として`DecisionContext.method_contribution`に載せる。`include_evaluation=True`（trace）だけに出し、モデルへは送らない。候補・許可・選択は変えず、統合が使えない時は`fusion_unavailable`と例外の型名だけを残す。`GamePlayerEngine(contribution_adapter=...)`で有効化（既定は無効）、`declared_table_from_ocr_configs`が宣言値の表を作る。session構成への配線と実測の信頼度は残件。[設計](design/issue-555-fusion-wiring.md)、[測定](verification/issue-555-wiring-cost.md)。
- Issue #845（設計のみ）: 賢者ミスク本人がPlayer、GUI発言は友達の提案、ホスト制御は別という権限分離の正本（[根本目標](根本目標.md)・[権限分離](architecture/autonomous_player_goal_authority.md)）を追加。現行の`目的`欄を旧来の直接Goal経路と明記し、脅威モデルと旧契約が残るIssueを整合。実装はなし。
- Issue #787（設計のみ）: Long-session Resource Stability Gateの設計書を追加。warmup分離・区間中央値とTheil-Senの傾き・Session終了後の回収・複数Session反復のbaseline driftで資源の非有界増加を判定し、測定不能を成功扱いしない（unsupported語彙・`no_judged_metrics`）。fast（fake資源世界とcanary）・integration（既存campaignを外部から観測）・real_hardware（#250へ同一schema）の3層、report/sample schema、CI組込み方針（required checksは設計のみ）を定める。実装は後続PR。[設計](design/issue-787-long-session-resource-stability-gate.md)
- Issue #791（設計のみ）: 2048の空盤面・HTMLActuator欠落を、Frame・HTTP・JS・DOMの証拠を起動世代の相関IDと親processの単調時計で結び、境界順の原因カテゴリへ分類する診断（`reference-startup-correlation/v1`、`classify_startup_failure`、証拠欠落時は`evidence_incomplete`でfail-closed）と、起動時間p50/p95・失敗率のcohort別集計の実装Packetを追加。根因未確定のため製品の挙動修正は行わず、修正の条件を定めました。実装は後続PRです。[設計](design/issue-791-2048-empty-board-diagnosis.md)
- Issue #790（設計のみ）: crash由来の未索引Artifactを、pending admission・live reference・grace periodと照合して5状態に分類し、`safe_orphan`だけをtrash経由で原子的に回収する`OrphanReconciler`の実装Packetを追加（dry-run/apply一致、fail-closed、delete audit、予算超過時に正常dataを先に消さない順序）。実装は#789（PR #821）のマージ後。[設計](design/issue-790-orphan-reconciliation.md)
- Issue #788（設計のみ）: Runtime Retention Adapterの実装前設計書を追加。Session単位のArtifact Storeへ#164 `RetentionCollector`を接続し、Event Journal（sequence増分の参照索引）・Experience・保存中pinからlive reference snapshotを作って必ず`collect`へ渡す。snapshot失敗・不完全・stale・世代不一致・lock待ち超過は削除0（fail-closed）、gate→root lock→journal lockの順序で参照追加とGCを直列化、trigger（soft budget・件数・周期・close・maintenance）に最短間隔と1回の削除上限を持たせ背景workerで実行、`retention.gc/v1`をJournalへTraceする。#789（PR #821、マージ済み）のroot lockとadmissionを再利用する（Spec-Status: READY）。[設計](design/issue-788-runtime-retention-adapter.md)
- Issue #786（設計のみ）: Session内のruntime resourceの所有者・lease・解放経路を一元管理する`SessionResourceRegistry`/`CleanupCoordinator`の設計書を追加。task/generation/session scopeの一括解放、stale generation・二重解放・解放失敗の負例、pressure時の上限付きeviction順序、#571/#534/#334のowner Adapter、#787へのsnapshot接続点を定めました。実装は後続PRです。[設計](design/issue-786-session-resource-registry.md)
- Issue #812: Windows planning comparisonでplannerの入力が0のまま断続的に失敗する問題（`compute_budget`で11/12 decisionが保留）に対し、予算や判定を緩めず、最初の観測前にworkerの起動往復が通常と同じ`SearchBudget`で連続2回成立するまで最大30秒待つ`planner_readiness`ゲート（`ai_game_player.planning_readiness`）を追加。ゲートは実Pipelineと分離した使い捨てplannerと固定の合成盤面を使い、入力・Safety・Stopへ触れない。期限切れは`failure_stage=planner_readiness`で入力0のまま失敗（fail-closed）。`invalid_frame`は保存frame無しを示す診断で原因ではない。[設計](design/issue-812-invalid-frame-planner-readiness.md)。
- Issue #806: Provider wire schema v1の送信data class列挙（`privacy.data_classes`・`declared_data_classes`）へ`ui_metadata`と`model_output`を追加（v1の互換拡張。既存のmanifest/requestは有効、新classを使う要求は旧schemaで拒否）。列挙は`remote_eligible_classes()`と一致し、`OllamaProvider`の送信3箇所の実payloadの全fieldをdata classへ対応付ける契約test（未分類fieldで失敗）を追加。`_request_decision`のtransmitterへ`model_output`を宣言。送信条件・既定（opt-in、loopback）は不変で、consent判定は#226。候補の参考知識の分類はDG-3として#226へ引き継ぎ。[設計](design/issue-806-provider-wire-data-classes.md)
- Issue #868: 人間のゲームプレイ中の認知を19のタスクに分け（知覚・世界モデルと計画・実行とメタの三層）、既存の判断機との対応、タスク別の候補モデル・手法とその根拠（根拠は書誌の確認と検索結果の要約に基づき、本文は精読していない。表の「検証済」は書誌の確認を指し、内容と適用性の確認ではない）、評価関数の生成・改善・自己欺瞞の防止を定める（設計のみ、コード不変）。[設計](design/issue-868-human-cognition-tasks.md)
- Issue #866: 判断・操作の層構造と、モデル運用・学習・知識増築・データ圧縮の統合設計を追加。呼出しの仕組み（#440/#162/#864）の責務分割、資源予算のAdmission一本化、ローカルモデルlifecycleの所有者、StrategicPriorとKnowledgeの関係、蒸留後の原本忘却契約、子Issue案を定める（設計のみ、コード不変）。[設計](design/issue-866-decision-architecture.md)
- Issue #864: 重い判断機（LLM/VLM/重いOCR/深い探索）をhot pathの外で非同期にし（判断機の名簿と未接続部品の洗い出しを含む）、マクロ/ミクロ（戦術・反射）/実操作の層に分ける設計を追加。マクロ層のLLMは「必要な時」（MacroTrigger）だけ呼ぶ。LLMの出力は期限付きStrategicPriorに限り、同時1呼出し・世代破棄・LLM不在時のBaseline降格を定める（設計のみ、コード不変）。[設計](design/issue-864-macro-trigger.md)
- Issue #817: reference game HTTPサーバーの並行10 scriptテストが、サーバーのカウンター更新前に判定する競合と、2秒の接続上限で不安定だった問題を、期限付きポーリングと15秒上限で解消（製品コード不変）。[設計](design/issue-817-http-test-race.md)
- Issue #152（一部）: Pluginが使うHook接続点・mode・payload契約・予算・権限IDを宣言する版付き契約`Plugin Capability Manifest` v1（JSON Schema、Manifest検証の適合ケース67件、権限判定の適合ケース29件、有効例1件）と、参照validator・`PluginCapabilityPolicy`を追加しました。`HookRuntime(access_policy=...)`に渡すと、宣言のないHookを登録せず（deny-by-default）、Hookへの入力Envelopeのpayload契約、inject出力の接続点・payload契約・Artifact参照を判定し、拒否を`capability_denied`と決定論的なcodeで記録します。不正・未知版・未知権限のManifestは拒否します（fail-closed）。`input.direct`・`safety.override`は付与せず、`model`・`network`・`filesystem`権限は隔離runtime（#235）まで登録時に拒否します。同じprocess内の判定でsandboxではありません。[権限IDと判定](architecture/plugin_capability_manifest.md)。
- Issue #173（第1段）: ChampionとChallengerを同じ症例で採点し、対象の改善・回帰・latency/資源を分けて返す`challenger_evaluation.evaluate_candidate`を追加しました。正解は確定ラベル（#647 verified_effect）だけで、prototypeだけ違う候補（組込みの採点はprototypesを参照せず、必ずChampionと同じ予測になる）は、改善0と測らず採点不可（件数0・hold・`unsupported_evaluation`）として昇格させず、採点関数には正解ラベルを渡さず予測用の入力だけを渡します。例外（型を問わない）と時間超過は誤り扱いで母数に含め（同期callableを強制停止できない限界は設計書に明記）、同じ症例refをtargetとregressionの両群に置くことは拒否します。結果は#171のGateが読む`CandidateEvaluation`と、内容hash付きで保存できる`EvaluationEvent`（offline／real_worldの区別付き）で返し、学習Levelへの助言信号（escalate/hold/de_escalate）も出します。BoardGame Arena（#756）のAdapter、prototypeの効果の測定、実Provider経由の評価は未実装です。[設計と検証](design/issue-173-evaluation-runner.md)。
- Issue #171: Challengerの採否・Champion pointer・rollback・監査を行う`challenger_promotion.ChampionRegistry`を追加しました。#173系の比較評価の数値（対象改善・回帰・件数・資源）からGateが採否を計算し、外部の`passed`は受け付けません。昇格でpointerを切り替えて旧版を履歴へ積み、`rollback`で戻せます。却下を含む全操作がhash連鎖のaudit eventに残り、状態は原子的に保存します。実runtimeへの配線と#173の評価runnerは未実装です。[設計と検証](design/issue-171-promotion-gate.md)。
- Issue #901（#173後続）: `CandidateEvaluation`に各armの故障数（`target/regression_failures_champion/challenger`）を追加し、runnerは実測の母数のまま渡す。Gateは故障増加を`target_failures`/`regression_failures`で却下する（故障増加を`regression_cases=0`に偽る暫定接続を廃止）。p95遅延・`validation_state`のGate連携は未実施。
- 開発運用（クラウド環境）: `tools/issue_context.py`が、GraphQLを使えない環境（クラウドセッション）ではRESTでIssueメタデータを取得するようにしました。自動選択では、`<agent>/issue-N-*`形式のbranchがあるIssueと、「着手:」「着手：」で始まるコメントがあるIssue（コメントは時系列に全ページ確認し、最後が「中断:」「解除:」「放棄:」なら手放した扱い）を他の作業者が占有済みとして飛ばします。取得が不完全な場合は部分結果で選ばず停止します（fail-closed）。`--issue`による明示指定は従来どおり占有判定を行いません。
- 開発運用（作業規則）: `AGENTS.md`のMulti-agent collaborationに、定型の運用判断（混在PRの分割、Draft/Ready切替とマージ、botレビュー指摘への対応、レビュー再依頼）は確認を待たず自分で判断して事後報告する規則を追加しました。破壊的操作、権限・資格情報の変更、他者が占有したIssueへの着手、要件の曖昧さは従来どおり確認します。
- 開発運用（クラウド環境）: Linux/クラウドセッション向けに`start_task.sh`・`finish_task.sh`・`format_code.sh`を追加しました（`.bat`と同じ工程）。`start_task.sh`は`gh auth status`が`GH_TOKEN`環境で誤判定するため実APIで疎通を確認します。`finish_task.sh`は`tkinter`が無いとGUI系テストを実行できないため、先に理由を表示して停止します。`.bat`は変更していません。
- 開発運用（使用量の削減）: `.claude/settings.json`に自動コンパクトの基準（`autoCompactWindow`=150000、要約の先行計算、Bash出力の上限12000文字）を追加しました。`.claude/skills/babysit/SKILL.md`にPRイベントへの対応手順（行動が要らない通知には返答しない、指摘は全件読んで1回でpush、botの枠切れは1回だけ記録）を、PRの状態確認には#898でmainに入った`tools/pr_digest.py`（インラインの指摘だけを出す。`--rerun-failed`で全run完了後に失敗ジョブを1回再実行）を使う前提で、`CLAUDE.md`に「Compact Instructions」を追加しました。効果（トークン削減量）は未計測です。
- Issue #170（第1段）: #169の学習診断から型付きの更新提案を作り、Championを変えずにChallenger artifactを生成する`challenger_update`を追加しました。確定根拠は#647の`verified_effect`だけで、`findings`から数え直した件数がtargetと一致しない場合は提案しません。`hypothesis`は更新せず観測要求（#712向け）として分けます。strategyはcalibration・threshold・prototype（負例）の3つで、policyの表と`intensity`（#426の受け口、更新量の上限だけ）から選びます。artifactは元Championのparameterを同梱してrollback可能で、版（`<Champion版>+c.<提案ID>`）・出所・決定論的な資源見積り・#173向け`evaluation_contract`を持ち、内容hashで保存・再検証して読み込めます。採否・pointer（#171）、比較評価（#173）、実runtimeへの接続、lightweight ML strategyは未実装です。[契約と制限](Challenger更新機能説明書.md)、[設計](design/issue-170-challenger-update.md)。
- Issue #224: Privacy data inventoryを追加。raw_frame・cropped_image・ocr_text・ui_metadata・decision_context・model_output・trace・video・replay・learning_dataset・challenger_artifact・crash_diagnostic・credential等21 classの機微度・1.0既定保存（raw frame/replay/video/crop保存OFF、traceはlocal期限付き）・既定TTL・端末外送信可否（never/opt_in）・所有moduleを、版付きJSON（`src/ai_game_player/assets/privacy/data_inventory.json`、schema `config/data_inventory.schema.json`）で正本化し、`load_data_inventory()`で問合せ可能にしました。現行の保存・送信箇所とartifact型をASTで走査し、未分類のものがあると失敗するtestを追加。`ttl_ms_by_artifact_type()`はRetention Coreの`RetentionPolicy.ttl_ms_by_type`へ渡せます。runtimeの保存・送信挙動は変えていません。[設計](architecture/privacy_data_inventory.md)。
- Issue #94: `safety-ci`へ`Windows platform gate (no live input)`ジョブを追加（必須checkは38件）。`tools/run_windows_platform_gate.py`がWindows境界のテストと`test_fail_safe*.py`を1プロセスで実行し、`tools/windows_input_sentinel.py`がuser32のグローバル入力APIを呼出し前に遮断、キーボード／マウスのwindow messageはテストプロセス自身の窓宛てだけを通します。遮断が1回でもあるか、Windowsでしか実行されない必須テストがskipされるとgateは失敗し、`build/windows-platform-gate/report.json`を保存します。導入時に検出した`test_fail_safe_runtime`の外部watchdog試験のグローバルkey-up送信は、OS境界を記録用に置き換えて解放要求を検証する形に直しました（本番の解放処理は不変）。完了条件と検証場所の対応、センチネルの範囲外、実機-only項目は[Windows安全統合ゲート](Windows安全統合ゲート.md)。
- Issue #808: comparison preflightテストの実時計期限を5秒から30秒へ（製品の45秒上限・期限検査は不変）。高負荷のfinish_taskで期限切れになる不安定を解消。[設計](design/issue-808-preflight-deadline-margin.md)
- Issue #205（第1段）: `SelfCheckEvent`を有限回の再観測・再判断・停止要求へ変換するSession単位の純粋状態機械`RecoveryController`（`recovery_controller.py`、型は`recovery_models.py`）と、planを`recovery.plan/v1`・attempt結果を`recovery.attempt/v1`としてEvent Journalへ記録し`REQUEST_STOP`だけを停止要求関数へ渡す`RecoverySessionAdapter`を追加しました。既定上限は再観測2回・再判断1回・3秒・cooldown 2step・同一Scene連続失敗2回で停止要求。新しいFrameが来ない再観測は再観測済みに数えず、同じFrameでの再判断を禁止します。既存Stop・旧世代・Target喪失を最優先で拒否し、停止理由を置き換えません。Journal失敗は停止要求へ昇格します（fail-closed）。実入力は送らず、`GameSessionController`の連続loopへの自動接続は後続です。[契約と接続点](RecoveryController機能説明書.md)。
- Issue #169: Experienceの操作効果から学習対象としての価値（training value）と原因候補componentを選ぶ純粋・決定論の診断`training_diagnosis`を追加しました。誤り・低価値をrecognition/decision/execution/outcome_interpretationへ確信度と元Experience参照付きで帰属し、component×scopeの候補を版付き（`schema_version=1`、policy指紋、`diagnosis_id`）・件数上限付きで出力します。確定ラベルは#647の`verified_effect`段階だけで、文脈eventは確定度を弱める方向にだけ作用し、不確実な根拠は確信度0.5以下の`hypothesis`に留めます。training valueはretention（#164）の保持価値と別の値で、artifactや保持状態を読みません。更新提案（#170）・採否（#171）・評価（#173）と文脈eventの本番生成経路は未実装です。[診断規則と限界](学習診断機能説明書.md)。
- Issue #151（一部）: stage境界のread/modify/inject Hookを実行する`HookRuntime`を追加しました。既定で無効です。接続点ごとに許可するmodeを宣言し（`safety`・`execution`はreadだけ）、modify→read→inject・priority・hook_idの順で実行します。Hookごとにtimeout（既定50ms）・出力byte数・inject件数の上限を設け、出力はcanonical JSONの往復で再検証し、producer・parent・session/traceを確認します。失敗した出力は使わず、`skip`/`halt`方針で続行か停止を決めます。timeoutしたHookはquarantineにします。`DecisionPipeline`は`hook_runtime`指定時だけ候補統合直後（`perception`/`output`）を座標なしのEnvelopeでread/inject Hookへ公開し、halt方針のHookの失敗は入力なしの保留（ABSTAIN）にします。同じprocessで動き、隔離しません（#152/#235）。[順序・予算・失敗時方針](architecture/hook_runtime.md)。
- Issue #115: Native C++ Security Profileの第1段として、`tools/native_security_check.py`（コメント・文字列・行継続を処理し、境界なし文字列/書式API・プロセス起動・`alloca`をhigh、失敗を検出できない変換・生のメモリ転送・手動ヒープ管理・生のnew/deleteをmediumとして検出。許可は`config/native_security_allowlist.json`の理由付き1項目=1検出のみで、未使用項目と対象0件も失敗）と、`clang-tidy==22.1.8`固定の`native/.clang-tidy`・`tools/native_clang_tidy.py`（Linuxは非Windows stub、WindowsはWGC / Direct3D実装を解析）を追加し、`language-ci`の新3ジョブを必須チェック宣言へ登録しました（必須checkは37件、`doc/main保護方針.md`も更新）。導入時の検出に従い`runtime_api.h`の負のstatusマクロを括弧で囲みました（値は不変）。CodeQL、Windows sanitizer、FFI異常入力fuzz、handle lifetime検査は未対応です。[検査範囲と限界](architecture/native_security_profile.md)。
- Issue #718: `PYTHONUTF8`未設定のcp932 Windowsで`finish_task.bat`のunittestが失敗する問題を修正。tests/toolsの`read_text`/`write_text`と`subprocess`の`text=True`に`encoding="utf-8"`を明示し、`runtime_boundary_check`の子processは`-X utf8`で起動します。`src/`は既にUTF-8明示済みで、製品の動作は変わりません。
- Planner workerがcompute budget内でテストmodule本体（`unittest.mock`等を含む）をimportしていたため、toy domainを`tests/planning_toy_domains.py`へ分離。worker結果を期待するテストだけ予算上限を2500ms、テスト既定belief TTLを10秒とし、cutoff・遅延・停止系の予算と判定は維持します。
- テスト内のSQLite読取接続を`contextlib.closing`で閉じ、Windowsで一時`events.db`の削除がWinError 32になる問題を解消。symlinkテストは`ERROR_PRIVILEGE_NOT_HELD`（1314）のときだけ理由付きでskipします。
- Issue #729: CPU飽和時に結果を期待するテストが予算超過で失敗する問題を修正。8並列のbusy loop下でworkerの新規起動は2.6〜6.3秒かかり、予算2500msを使い切っていました。worker結果を期待する`test_expectimax_planner`のテストは`tests/planning_warm_worker.py`でinterpreter起動と製品moduleのimportを`plan()`の前に済ませ、実processを親へ渡します（factoryのimportは従来どおり資源制限の後）。cutoff・遅延・Stopのテストは通常起動と既存の予算のままです。warm起動後も予算内の処理（引渡し・資源制限・request読取・探索・親の待ち）は負荷下で最大2.9秒かかったため、結果を期待するテストの予算を10秒にしました（max_depthで終わるため通常は待ちません）。深さ1受領後の打切りを検証する`slow_deep`は、深さ2が開始から4秒以上かかる性質を保ったまま予算を3.5秒にしました。参照2048の深さ2探索は負荷下で2.8〜4.7秒以上かかるため予算を20秒、テスト既定belief TTLを120秒、fixtureのbelief store更新期限を10秒にしました。
- 同Issue: plannerの監視loopが、速く終わるworkerの`ready.json`を読む前に`finished.json`を処理して`limit_enforcement`を`not_applied`と報告する競合を修正しました（各周回の最初に`finished.json`の有無を確認）。予算の意味論は変更していません。`test_knowledge_promotion`のメモリ上限テストは、先に判定される遅延比で落ちないよう遅延の上限だけを緩め、遅延上限そのものは固定p95値で比と絶対上限を検証するテストを追加しました。`test_runtime_boundary_report`の子process待ちは結果を待つだけのhang guardを120秒にしました。
- Issue #150: Pipeline stage間の中間データをHook・Provider・Replayへ渡す版付き契約`StageEnvelope` v1を追加しました。JSON Schema、言語共通の適合ケース52件、有効例2件、Python参照validatorとcodecを用意します。未知field・未知版・重複key・NaN・int64範囲外・binary64のunderflow・対のないsurrogate・自己参照を拒否し、1MiB・深さ32・件数上限をparse前に判定します。canonical JSONの往復と版移行点（v1では空）を試験します。Pipelineからの生成とHook runtimeへの接続は#151/#152/#153の範囲です。[契約と上限](architecture/stage_envelope.md)。
- Issue #149（一部）: `tools/windows_bundle_check.py layout`を追加し、`tools/build_windows_bundle.ps1`の最後に実行します。bundle内の全PE fileのimport表（遅延読込を含む）を読み、各DLLがbundle内にあるかWindowsの部品であることを、build機の`System32`を参照せずに判定します。VC++ runtimeはWindowsの部品として扱いません。
- 従来のNative DLLは`MSVCP140.dll`を必要とし、PyInstallerはこのDLLを同梱していませんでした（VC++再頒布パッケージのないWindowsではNative Runtimeなしで起動する状態）。bundle用のNative buildだけMSVC runtimeを静的リンク（`/MT`）へ変更しました。buildの各段階の終了codeも検査します。
- `Kadoka.exe --bundle-self-check <report>`を追加しました。凍結状態、`sys.path`とpackageがbundle内にあること、bundle直下のNative DLLの読込（通常の探索とSafety補助経路）、同梱資源、Tcl/Tk、OpenSSLを検査し、JSON reportと終了codeで返します。
- `tools/windows_bundle_check.py launch`は、bundleを空白・日本語を含む別pathへ複製し、WindowsのdirectoryだけのPATH、`PYTHON*`/`KADOKA_*`なし、新しいprofile directory、リポジトリ外の作業directoryで自己検査と`--smoke-test`を実行します。CIの`windows-app-bundle` jobへ追加しました。
- CI runnerにはVC++再頒布パッケージ等が導入済みのため、clean Windowsでの起動確認は未実施です。確認範囲と残りの作業は[Windows配布bundle説明書](Windows配布bundle説明書.md)に記録しました。
- Issue #114: Python Security Profile。Bandit 1.9.4とpip-audit 2.10.1を固定版で導入し、`python-security-ci`の別jobとしてpush・PR・毎週の定期実行で動かします。一般lint・型検査（#86）とは別に結果を確認します。
- `config/python_security_profile.json`と`tools/python_security_check.py`で、MEDIUM以上の指摘をblockingにし、Provider・worker起動・file/network境界の重点moduleでは低severityの指定ruleもblockingにします。抑制は理由・期限（366日以内）・Issue番号が必須で、期限切れと未使用の抑制も失敗にします。行内`# nosec`は無効化します。
- dependency auditは別venvの実依存をpip-auditで監査し、#90の方針が決まるまで警告だけを出します。
- `python-security-ci`を必須workflow（8件）とrulesetの必須check（34件）へ追加し、`doc/main保護方針.md`とワークフロー文書の件数を実際の定義に合わせました。
- ID生成用のSHA-1呼出しへ`usedforsecurity=False`を指定しました。生成されるIDの値は変わりません。[判定規則と未対応範囲](security/python_security_profile.md)。
- Issue #514: #482の最低版（pip 26.2.2、certifi 2026.10.19、uv 0.13.4、sigstore 4.5.1）を`requirements/python-trust-constraints.txt`へ固定しました。`tools/trust_gate.py`は、pip・pip同梱certifiの最低版未満、CA bundleとWindowsのROOT・CAストアのインシデント対象証明書、確認できない信頼源を失敗にします。pip installを行うLinux・WindowsのCI job、テストゲームのbootstrap、Windows bundleのbuild scriptが、pipを使う前に検査します。配布物の中のCA bundleは#515へ残します。[固定版の検証](Python証明書信頼棚卸し.md#固定版の検証issue-514)。
- Issue #515: 配布bundleが同梱・信頼するCAの検査を追加しました。`tools/windows_bundle_check.py trust`は、bundleの全ファイルとzip member（`base_library.zip`、Tcl DLL末尾のzip）からCA資料を探し、`tools/trust_inventory.py`で照合して、インシデント（GHSA-6q48-6c7w-9gw2）の対象証明書と読めないCA資料を失敗にします。`tools/build_windows_bundle.ps1`は、PyInstallerの前に前回の`pyinstaller-work`・`dist`・`spec`を削除し、build後にこの検査を実行します。
- `Kadoka.exe --bundle-self-check`に`trust`項目を追加しました。凍結した`_ssl`の既定TLS contextのCA一覧、WindowsのCA・ROOTストア、OpenSSLの既定のCA path、`certifi`・`pip`・`truststore`の有無を記録し、`launch`が照合します。2026-11-04のクリーンbuildでは、同梱するCA資料は0件、凍結したアプリの信頼源はhostのWindowsストアで、対象は0件でした。過去のCI artifact（1560件）は作り直せず、中身は未確認です。[配布物の信頼源](Python証明書信頼棚卸し.md#配布物の信頼源issue-515)。

- Issue #661: 恒久GUIをQt 6 Widgets/C++ native（埋込WebViewなし）、常駐CoreをRust別プロセス、Pythonを任意workerとする目標配置を正本化しました。現Tkinter/Python+C++ C ABI v1とWindows E2Eを保ち、manifestのplanned配置を既存ABIと分離して検査します。未実装のShell/Core/bridge/Safetyは#664–#667、Qt配布gateは#228/#149/#663へ接続しました。 実機能親18eのplanning専用IPC・私有HTTPの有限queue・失敗後診断も互換実装として保持し、永続Safetyと将来Rust配置、新headのWindows受入を区別します。[移行境界と未確認事項](architecture/qt_rust_migration.md)。

- Issue #649 / PR #651: Native Safety C ABIで押下時間と上限のNaN・正負Infinityを既存のHOLD_TIMEOUT理由で拒否し、有限値への回復を回帰確認しました。構造体ABI・バージョンは維持し、WGCの所有権・メモリ寿命の検証は#652へ残します。
- Issue #653 / PR #655: SafetyGuardの時間設定は有限の正数、回数設定はboolを除く正の整数に限定し、wait文字列と押下時間の非有限値を拒否します。既定の許可・Stop・FailSafeを保全し、元authorの変更へ現mainと生成索引を統合しました。実OS入力での全保証とは区別します。
- Issue #669: Python互換FailSafeConfigの5時間値を有限正数、queue上限を正整数へ限定。外部/直接commandの非有限・非数値時刻と、不正観測・watchdog lease時刻を拒否し、NaNによる期限迂回を入力なし回帰で修正しました。既存deadline・Stop/rearm・Native ABIを保ち、時計前提とRust安全停止#667との境界をFailSafeRuntime説明書へ記録しました。

- Issue #491: 既存6軸PrimitiveEvaluatorを実Session/Context/Trace/Baselineへ接続しました。前実操作のreceipt/Outcomeと候補hypotheticalを分離し、未計測はavailable=False/confidence0、欠損coverageを保持したMCDAと共通NumericQualityでsoft順位付けします。Scope/goal/frameへ束縛したtyped profile/数値仮説だけを明示注入し、pixel/Model主張を意味的進捗へ転記しません。Safety/allowedは維持し、local監査とModel opt-in要約、suite digest・p50/p95を追加しました。[契約・根拠・未達](architecture/runtime_evaluation.md)。

- Issue #422: 既定Light Modeを実Sessionへ接続し、非blocking有限queue、CPU/時間/保持量/書込/公開間隔の予算、immutable次版、Gate自身のsoft-prior限定検証、Mode世代CAS後のdurable ackと故障recoveryを追加しました。実送信receiptと明示因果証拠だけを既知効果へ変換し、unknown/得点表示/背景変化を成功やno-effectへ捏造しません。profile保証のhash識別と衝突保留、Stop時の有限事実checkpoint、数値Utility EWMA portを追加しました。[設計・測定・未実装の境界](architecture/light_adaptation.md)を参照してください。

- Issue #637: 既存`--save-failure-evidence`の明示ON時、2048 browser起動失敗のcleanup前に所有PIDの最大3窓の固定分類・可視状態・矩形・phase時間と、取得可能なWGC画素を有界保存します。GDIのdesktop矩形代替は使わず、WGC不可時もmetadataを残します。既存PNG/BGRA writerとatomic JSONを再利用し、診断子processを5秒、画素を窓あたり8MiB・合計16MiBに制限します。Native WGCの任意byte上限はPython allocation前に検査し、拒否時もleaseを解放します。保存失敗でも元の起動例外とcleanupを維持し、PID/title・25秒・600秒・Safety条件は変更しません。自然起動失敗の原因は#459に残り、Windows実測はUnverifiedです。

- Issue #628: `ExecutionReceipt` と `ExecutionObservation` を導入し、判断保存と実操作後結果を分離します。snapshot・action・実行世代・入力前画面を照合し、実送信だけでpending操作を更新します。明示観測完了を次の実判断前とSession/E2E/campaignの実行後へ接続し、終端や次判断失敗でも最後の結果を保存します。dry-run・入力前失敗は過去の実操作を上書きせず、送信開始後の例外はunknownで監査します。停止/rearmをまたぐ結果・履歴を新世代へ混ぜません。Windows backendのdispatch信号を前処理後の最初の入力API直前へ移し、legacy traceの遅延公開が途中の実行auditを消す競合も修正します。Windows OS上の実入力受入れは別途確認が必要です。 campaign初回観測は実操作前の初期化として結果完了から除外し、後続観測のStop/rearm世代検査を保ったまま開始できるようにします。初回リース開始は明示再開と分離し、世代0とdefault/local緊急停止・時間/操作回数制限を保ち、初期化I/O中のStop/rearmも拒否します。

- Issue #608: 動作順と実行場所の日本語図を追加しました。単独操作の登録済み観測と連続取得、前回判断と実入力、確認運転と実入力時の追加確認を区別し、停止競合と記録の未保証範囲を明示します。
- Issue #475 / PR #136（Issue #56の部分実装）: 言語・責務配置manifestとPython/C ABI宣言の整合性検査を追加します。不正な型、重複した能力配置、細かすぎる境界、読取失敗を検出します。能力ビットの数値をPython bindingへ照合し、現在の言語一覧も検査します。試行IDと既存の原子的保存・ファイルロックでレポートの競合と旧成功の残存を防ぎます。NativeのABI照会・安全検証、JSON変換、画像コピー・ビュー作成、応答期限付きIPCの時間をUbuntu/Windows CIの成果物へ記録します。既存のNative sanitizers・CTest反復・配布物起動・E2Eは保持します。Native bufferの所有権（#233）、独立したNative停止機構、clean Windows配布受入れ（#149）は完了扱いにしません。

- Issue #475 / PR #626: Play画面の「再開」ボタンへ共通ToolTipを接続し、停止状態の解除と実行世代の更新（re-arm）を案内します。マウスのホバーとキーボードのフォーカスで表示し、処理の終了待ち中は再開できないこと、ゲーム操作は自動では始まらないことを説明します。既存の停止処理・旧世代結果の破棄・再開処理は変更しません。

- Issue #357 / PR #366: ルートREADMEにPython、ネイティブ実装、GUI、テスト、開発用ツールへのリンクを追加しました。PythonパッケージのREADMEは責務別の実装入口、一回の操作を読む順序、現在の配置とIssue #356の移行計画の区別を説明します。`tests/test_source_navigation.py`は二つのREADMEの相対リンク先の存在を確認し、外部URLとページ内見出しは検査しません。ファイルの移動や入力処理の変更は行いません。

- Issue #607: READMEから入る日本語の全体案内、完成形と現状の比較、実装状況、用語集、執筆様式を追加しました。保存済みの実入力許可が次回起動時に復元されることを案内し、モデル設定・実呼出し・実機検証を区別します。

- Issue #475 / PR #593: InspectorとBottom Panelの切替ボタンに、次に行う操作を「を表示」「を非表示」で表示します。保存済みの非表示状態から起動した場合もラベルを合わせ、クリック後はPanel配置・保存状態・ラベルを同期します。停止操作とPanel状態の保存形式は変更しません。

- Issue #475 / PR #488: 既にmainにあるSafetyLogの直近4096件保持を維持し、メモリ上限超過後もファイルへ全監査イベントが残る回帰テストを追加します。メモリのみの保持順、返却一覧の分離、許可・拒否イベントと日本語のJSONL保存を検査します。保持上限・公開API・安全判定は変更しません。

- Issue #513: Python環境と証明書信頼源の棚卸しツール`tools/trust_inventory.py`と、2026-10-28時点の確認結果`doc/Python証明書信頼棚卸し.md`を追加する。指定したPythonで確認スクリプトを実行し（`PYTHONDONTWRITEBYTECODE=1`、空の一時ディレクトリから起動）、pip・certifi・uv・sigstore・truststoreのversion、pip・certifiのimport元、`certifi.where()`の実ファイル、pip同梱certifi、証明書関連の環境変数、OpenSSLの既定パス、WindowsのROOT・CA・Disallowedストアと信頼設定を記録する。外部コマンドは実行しない。CA bundleとWindowsストアのうちeMudhra/emSignを含む証明書を、SHA-256とcommonName付きで列挙する。bundleは絶対パスの通常ファイル20MB以下だけを1回読み、読めない・空・不正なものは「未検査」として0件と区別する。リポジトリ内のpip・certifi等の利用・固定箇所と子プロセス出力・環境変数の値を、認証情報を伏せて出力する。終了コードは確認不能1・書込失敗2・検出の有無に関わらず確認できれば0。`tests.yml`のquality jobでCIのPython環境を確認しstep summaryへ出力する。パッケージの更新・設定変更はしない。インシデント対象の証明書の特定、PyInstaller配布物・CI実値・pip設定の確認は未実施。
- Issue #459（起動失敗の限定診断）: 2048の専用ブラウザー起動がタイムアウトした場合、ゲームページGETに対してローカルサーバーが生成したHTTP 200応答とそれ以外の応答の件数をエラー文へ追加します。件数はサーバー起動ごとに分離し、再起動前の遅延応答は新しい起動の件数へ加算しません。同じサーバーの起動・終了を排他制御し、同時起動による管理漏れを防ぎます。生のURL・query・タイトル・本文は保存しません。応答生成はブラウザーでの受信や描画完了の証拠ではありません。起動PID・2048タイトル照合、25秒の期限、停止条件は変更せず、既存の起動失敗の根本原因解消とは扱いません。

- Issue #418: 学習Modelを読み込まないmodel-less CI profileとして`tests/test_model_less_core_path.py`を追加する。`JsonObservationSource`が読むObservation fixture（`tests/fixtures/model_less/`）から、OCRテキストによる候補生成、`BaselineDecisionProvider`の判断、`DecisionVerifier`の検証、dry-run実行までを通す。テスト中は`socket`の`connect`・`connect_ex`・`sendto`・`create_connection`・`getaddrinfo`と`urlopen`を遮断し、通信の試行を記録して0件であることを確認する（他のHTTPクライアントや非同期I/Oは対象外）。同点の候補では`abstain`、認識確信度が低い候補では`observe_more`で保留し、どちらも実行履歴が増えないことを確認する。既存のPython unit test CIで実行され、Model artifactは不要。GPU状態は検査しない。#161 Realtime Routerは未実装（P5）のため、Router経由のBaselineへのfallbackは未対応。
- Issue #92: `main`ブランチ保護の正本として`.github/rulesets/main-protection.json`（Repository Ruleset `Mainguard`）と方針文書`doc/main保護方針.md`を追加する。必須7 workflowの全27 jobをGitHub Actions（integration_id 15368）からの必須status checkとし、PR必須・未解決threadの禁止・削除とforce pushの禁止・Copilot自動レビューを設定する。承認数0、最新化の要求なし、bypassなしとし、その理由と緊急時の手順、merge queueを導入しない評価を記載する。`tools/ruleset_check.py`は必須workflowのjob名（matrixのインラインリストと`include:`を展開）とrulesetの必須checkを比べ、差があれば`tests.yml`と`finish_task.bat`で失敗する。名前を予測できない形（`name:`のないmatrix job、`uses:`、job単位の`if:`、matrix以外の式、引用符のない数値・真偽値、`exclude:`など）と、workflow間で重複するjob名はエラーにする。rulesetファイルが有効・既定ブランチ対象・bypassなし・全checkのintegration_idが15368・削除/force push/PR規則ありであることも検査する。必須workflowの一覧は`tools/pr_workflow_evidence.py`の`REQUIRED_WORKFLOW_PATHS`を共有する。マージゲート`tools/finish_pr_merge.py`は、workflow欄が空文字のGitHub App check `CodeRabbit`・`Sourcery review`が`skipping`の場合に限り記録して停止しない（無料枠切れでPR #512のマージが止まったため）。失敗・保留・取消、workflow欄の欠落、同名のActions job、任意checkしか報告されない場合は従来どおり停止する。GitHub上のrulesetの有効化はリポジトリ所有者の許可後に行う。

- Issue #614: 既存の資料リンク検査をRuntime境界・人向けガイドへ広げ、Markdownのタイトル付き・参照形式リンク、コード例の除外、バッククォート/チルダのフェンス、Mermaidの図形式・コメント・引用ラベル・括弧型ノードを扱う軽量検査を追加しました。生成物の鮮度検査と同じ既存CIへ接続し、偽陽性と見逃しの回帰テスト、資料更新・目視確認手順、PRの資料確認欄を追加しました。厳密な描画構文・呼出し順の意味・実機動作は保証しません。
- Issue #318 / PR #346追加レビュー: クラスの状態キーを「フィールド」へ統一し、Issue #19の指定手法・本番接続・検証・延期成果物の対照表をレビュー基準へ反映します。Core / Runtime / Real-playの証拠と未確認・明示対象外を区別し、安全検査とプライバシー同意の迂回を差し戻します。自動ゲート実装はIssue #508で追跡します。

- Issue #318: JSON-like Comment Outsを本体コードの宣言コメント規約として明確化し、レビュー基準・コーディング規約を追加。命名、責務分離、処理単位コメント、エラー・安全性・性能・CI/E2E、仕様書と日本語説明の差し戻し条件を定義。コメントは記法だけでなく対象・条件・理由・結果まで説明し、説明不足のレビュー指摘には欠けた意味と修正案を示す基準を追加。C/C++のstructと公開フィールドを対象に含め、C++公開契約のヘッダーをコメントの正本とする配置規則を定義。Python/C++例の宣言名・戻り値・例外を示した契約を一致させ、参照するDraft v0.9仕様とテンプレートのリンクを同一の不変コミットに固定。

- Issue #487: 初回観測猶予の単体テストで制御可能な時計を共有し、実際のsleepなしで猶予内・期限ちょうど・期限切れと実観測前の入力拒否を検証します。本番の安全期限は変更しません。固定版Ruffによる対象指定の整形コマンドと、このテストのformat/checkをローカル・CIへ追加します。

- Issue #490: Session Journalの旧reader互換履歴を返す際、全記録の`deepcopy`後に再び辞書・配列を複製していた処理を一度の走査へ変更します。Decimalからfloatへの変換、返却値と内部cacheの分離、SQLiteのcommit契約は維持します。JSON以外の可変値は引き続き`deepcopy`で分離します。Providerの候補検証と性能予算は変更しません。

- Issue #459（browser起動・後処理の部分対応）: 専用2048 browser profileの一時的な削除アクセス拒否を0.1秒間隔・最大10回で待ち、恒久的失敗と別のI/Oエラーは隠さず報告します。起動失敗が後処理例外に置き換わらないよう主例外を保持し、失敗した後処理の所有者も保持します。起動検出失敗にはPID・終了コード・直近のタイトル付きウィンドウ件数を記録し、他アプリのタイトルは記録しません。対象PID・タイトル照合と停止条件は変更しません。CIの起動タイムアウトの根本原因を特定した変更ではありません。

- PR #484（Issue #475の既存PR整理）: Windowsの停止ボタンを「■ 停止 (Esc / F12)」へ変更します。F12の案内は既存のWindowsキー監視に対応し、Windows以外では「Esc」だけを表示します。キーバインド・停止条件・実入力許可は変更しません。OSごとの表示と停止ボタンの呼び出しをテストします。

- PR #481: 共通ヘッダーの停止ボタンに「Esc」を表示します。Escの登録は既存のApplication側に一本化し、Shell生成後も親の停止bindingを変更せず停止処理が1回だけ呼ばれる回帰テストを追加しました。Escの表示はアプリ内フォーカス時のショートカット案内であり、グローバル停止機能の追加ではありません。

- 共同作業ルール（ローカル軽量レビュー）: 実装者が自己レビューを終えた後、PR作成前に、実装者がClaude Code・Codexのどちらでも、最新のClaude Haiku（最低の推論レベル）とChatGPT 6 Luna（最低の推論レベル）の両方に、読み取り専用で差分をレビューさせる手順を`doc/ワークフロー/ワークフロー.md`・`AGENTS.md`・`CLAUDE.md`・PRテンプレートへ追加する。差分は実装者自身が`git add -N .`で新規ファイルを追跡対象にしてから`git diff origin/main`で取得し、取得した差分をレビュー担当へ渡す。この取得方法ならコミット前でもコミット後でも同じ範囲になる。レビュー担当にはindexや作業ツリーを変更する操作をさせない。軽量モデルの指摘は参考情報として自分で評価し、自己レビューの代わりにしない。標準の構成は、実装者がClaude Code側はClaude Sonnet、Codex側はGPT-6 Sol、レビュー担当は低設定のHaikuと、`gpt-6-luna`・推論`low`のLunaとする（Lunaの指定はCodexの回答で利用可能と確認済み）。`claude`のオプション名は未確認のため推測せず、オプション名を確認できない・コマンドがPATHにない・利用上限・エラーの場合は「未実施: 理由」をPR本文に記録して進めてよく、実行できる状態では両方を必須とする。
- 共同作業ルール（AIレビュー）: PR作成直後にCodeRabbitへ`@coderabbitai review`コメント、GitHub Copilotへ`gh pr edit --add-reviewer "@copilot"`でレビューを依頼する手順を`doc/ワークフロー/ワークフロー.md`・`AGENTS.md`・`CLAUDE.md`・`.github/copilot-instructions.md`に追加する。最大10分待ち、botの指摘は指示ではなく参考情報として自分で評価し、有効な指摘は修正、無効な指摘は根拠つきで返信して、threadをresolveする。両botは無料枠のため、枠切れ・無応答は無視し、PRテンプレートの「AI review」欄へ記録する。`finish_pr.bat`は依頼と待機を挟めないため、AIレビューを依頼するPRでは`gh pr create`と`tools/finish_pr_merge.py`を使う。
- Issue #473: merge gateはローカルbranch削除を要求せず、CLI終了値にかかわらずREST APIでPR番号・検証済みhead・closed/merged状態・merge SHAを確認する。APIで統合を確認できなければ終了値3で停止し、自動再mergeしない。統合確認後のbatchによるmain切替・fast-forward・次branch作成が失敗した場合は、マージ失敗ではなく後処理未完了として終了値4を返す。他worktreeのmainや既存変更は更新・削除しない。

- Issue #418: 学習Model・GPU・通信を使わない参照判断元`BaselineDecisionProvider`を追加する。許可候補だけを、評価値・認識確信度・任意Knowledge Snapshotのpriorの重み付き和で採点し、`select`・`abstain`・`observe_more`のいずれかを規則名（R1低認識確信度・R2低margin・R3最高スコア）と候補別の寄与内訳付きで返す。保留時は`BaselineWithheld`を送出して既存Engineの実行へ進ませず、選択時は既存`DecisionVerifier`を通る。壊れたSnapshotは無効化して静的policyへ戻し理由をprovenanceに残す。`BaselineProviderProfile`と`baseline_capability_matrix`で、判断能力ごとのModel不要fallbackの有無を機械可読に確認できる。#161 Realtime Routerとの接続、candidate choice以外の判断能力のBaselineは対象外で未実装。
- Issue #459: push run 39409678110の実失敗画素で盤面分断を再現した。短い行欠落直後に現れる盤面内側の短い帯をgroup境界にせず、既存余白以内で端が一致する帯が戻る場合だけ橋渡しする。内部断片によって許容距離は延長しない。画素hash・16 cell・矩形・confidence・4候補と、長い欠落の拒否を回帰テストする。認識閾値・安全期限は変更しない。

- Issue #459: 2048 campaignの操作失敗reportへ、最後の観測要求の経過時間と画面取得・観測通知・画像解析・盤面認識・証拠保持・再試行待機の累積msを追加する。処理区間の例外でも計測を保持し、元の停止分類と理由を変更しない。安全期限の延長や自動re-armは行わず、過去artifactから判別できなかった処理別遅延を次回の失敗で調査するための診断とする。

- 共同作業ルール: Claude Code・Codex・ChatGPT・GitHub Copilot・人が同じ`main`へ変更を入れるための共通ルールを追加する。`doc/ワークフロー/ワークフロー.md`へ、毎回のpull、Issueの占有、1 Issue=1 worktree=1 branch=1 PR、PR前の再pullと`origin/main`取り込み、自己レビュー、CI全成功と未解決threadなしの場合だけのマージ、マージしてはいけない条件、引き継ぎ手順を記載する。`doc/コーディングルール.md`は、クラス・関数・コマンド指向の規則に加え、本番コードの構造化コメント、文章の書き方、自己レビュー7観点を含む正本とする。`AGENTS.md`、`CLAUDE.md`、`.github/copilot-instructions.md`を同じルールへの入口にし、PRテンプレートへSelf-review欄を追加し、`start_task.bat`は`git fetch origin main`に失敗すると開始しない。
- Issue #465 追加レビュー: check一覧と別に、固定PR headのpush・pull_request Workflow RunをREST APIで照合する。必須7 workflow×2 eventについて作成時刻（同時刻はrun ID）で最新runを選び、現在attemptがcompleted/successの場合だけmergeへ進む。欠落・未成功・別head/event/repo/PR・重複ID・件数変動・不完全page・1000件上限到達・API/JSON異常は停止する。check・review・head固定の既存検証は維持する。
- Issue #465 診断文: CI待機が失敗した場合、merge gateは対象PRのURLと`gh pr checks`の確認commandを表示する。長いwatch出力で失敗jobの行が省略されても、開発者が対象PRのcheck一覧を確認できるようにする。
- Issue #465: `finish_pr.bat`はPR作成後にCI status checkの完了を待ち、GitHub CLIが返す全checkのbucketが`pass`であることを確認する。checkがない場合、pending、failed、cancelled、skipped、未知状態、認証・API・JSON解析エラーの場合はmergeしない。GitHub GraphQL APIからreview threadを全ページ確認し、未解決commentの場所・投稿者・本文を表示して停止する。checkとreview確認中にhead commitが変わった場合も停止し、確認済みhead SHAを`gh pr merge --match-head-commit`へ渡す。ゲート停止後は既存PRを再利用して確認を再開できる。11件の単体テストで成功、CI異常、空check、comment、認証失敗、head更新を検証する。
- Issue #459 / PR #469追加レビュー: 保存証拠の全階層で重複JSONキーと非有限float（NaN・Infinity・1e999などの変換overflow）を拒否する。boardはnullまたは4×4、cellはnull・整数0・2以上の2冪整数、confidenceはbool/nullを除く0〜1の数値として比較前に検証する。比較元が不正なframeが一つでもあれば全frameの画素読込・認識を開始せず、CLI終了値2で理由を表示する。記録値の欠落は比較不能null、正当な認識結果の差は終了値1のままとする。
- Issue #459: CIの実失敗画像で盤面未検出を再現し、盤面色の帯が2行欠落しただけで正方形候補を上下に分断していた処理を修正する。縦方向の短い欠落を固定版CSSの盤面余白3%以内で橋渡しし、従来の2 pixelを超える欠落では横端の一致も要求して近接score欄の混入を防ぐ。実失敗BGRAのhash・期待盤面を回帰fixtureへ残し、大きい欠落の拒否・score欄の分離・通常画面・終了画面を検査する。confidence閾値と安全期限は変更しない。WGC timeoutそのものや他の認識失敗をすべて解消したとは扱わない。
- Issues #459 / #465: language-ciの任意言語jobが対象なしでskippedとなり、全check成功を要求する統合判定を満たせない状態を解消する。Lua・.NET・JavaScript/TypeScriptの各jobは検出値がtrue/falseであることを検証し、falseの場合は対象なしをログへ記録して成功する。trueの場合だけ既存のsetup・build・testを実行し、未定義や不正な検出値は失敗させる。PR #467で用意したworkflow変更を診断機能の統合に先行して適用する。
- Issue #459: 保存済み2048失敗bundleを再解析する`python -m tools.replay_2048_recognition`を追加する。manifestとBGRAの寸法・SHA-256を検証し、OCRなしの現行Adapterへ同じ画素を渡して盤面・confidenceを記録値と比較する。bundle外の参照、破損、標準外JSON数値、過大入力を拒否し、元の資料は変更しない。比較元なしをnullとして、再解析成功とゲームの正常動作を区別する。
- Issue #459: 固定版2048をheadlessブラウザで描画した、文字と再試行ボタンを含む終了画面の再生fixtureを追加する。0.75倍・1倍のBGRAとSHA-256、生成元commit、ブラウザ版を保存し、通常のunit testでOCRなしの盤面復元・終了判定・操作候補なしを確認する。生成ツールは任意依存Pillow・playwrightを使い、通常テストは追加依存なしで保存済み画素を検査する。HWND取得や過去のCI失敗の再現を証明するテストではない。
- Issue #459: 固定版2048のCLIに既定OFFの`--save-failure-evidence`を追加する。認識失敗時だけ最後に受理した画面と最新取得画面をPNG・正確なBGRAで保存し、認識結果、寸法、取得時刻、frame ID、SHA-256、失敗診断をmanifestへ対応付ける。CIで保存を有効にし、artifactから認識失敗の原因を調べられるようにする。診断保存の失敗は元の認識失敗を置き換えず、保存先は新規directoryとして既存証拠を保持する。
- Issue #459: 2048 campaignが新しいwindow frameを取得した直後、画像解析や操作候補の検証を待たずにFailSafeRuntimeへ観測時刻を記録する。最初のplayable boardでFailSafeをre-armする順序と5秒の安全期限は変えず、画面状態の取得・解析が続く間は実入力を開始しない。認識timeout reportには、盤面confidenceに加えて候補生成に必要な最低confidenceも記録する。raw frame取得後に観測更新callbackが動く順序と、episode初回・2回目の観測更新を回帰テストで確認する。
- Issue #287: GitHub Actions workflow checkerでトップレベルtoken権限、write/all-scope grant、危険trigger、run scriptへのevent/input/output/secret直接展開、checkout credential永続化、workflow_run artifact、Reusable workflowのsecret継承を検査する。例外には規則ID、UTC有効期限、10文字以上の理由が必要で、期限切れ例外は抑止しない。7つのworkflowに`contents: read`が既に定義されていることを確認し、19個の読み取り用checkoutに`persist-credentials: false`を設定する。`finish_task.bat`と`.github/workflows/tests.yml`からcheckerを実行する。
- Issue #341: ExecutionHistoryとKnowledgeStoreは共通のJSON配列writerで保存し、HistoryStoreは同じ原子保存基盤のstage APIで遅延確定する。共通保存基盤は同一ディレクトリの一時ファイルへ書き、ファイル内容をOSへ同期した後に置換する。ExecutionHistoryは不正JSONを上書きせず報告し、書込・置換失敗時に既存ファイルを保持する。
- Issue #122: 現行実装と未実装の対策を区別したThreat Modelを追加する。ゲーム画面由来の間接Prompt Injection、UI偽装・誤対象、Provider / Remote data、Plugin、Artifact、path / archive、supply-chain、Resource exhaustion、反復入力を信頼境界ごとに記録し、各脅威のprevent / detect / contain / recover、残余リスク、関連test・CI・担当領域、更新条件を示す。Provider endpointはloopback既定だが画面から変更できること、Remote consent・Plugin隔離・外部Artifact intake・main required-check設定が未確認または未実装であることを明記する。
- Issue #77: Contributor向けSubsystem Ownership Mapを追加し、9つのAreaについて現行コード、契約境界、関連Issue、作業スキル、レビュー感度、未指名の担当候補を整理する。READMEから地図へ移動できるようにし、未指名の領域別レビュアーを推測でCODEOWNERSへ割り当てない方針を記録する。現行リポジトリに存在しない`plugins/`の案内をruntime architectureから除き、MOD / Processing Hookの実装Issueを示す。
- Issue #247: `CampaignRunner`に600秒PR/1800秒Releaseのprofile、対象ゲームごとに差し替える`CampaignEpisode`契約、deadlineまでのlive-input閉ループ、任意の`CampaignState` milestone callback、game-over後のepisode再起動、回数制限付きstall recoveryとstep上限を追加。callbackはaction後の状態を判定し、到達・判定失敗をstop reasonへ分ける。状態遷移をJSONLへ追記し、stop reason/failure category、milestone有効・到達状態、episode/restart/recovery数、last/peak score・score観測数・max tile、action-to-observation latency、Gitとpinned-game metadataをJSON reportへ保存する。2048のUP/DOWN/LEFT/RIGHT候補は対応するWindows仮想キーコードでNative SafetyGuardへ渡す。2048 episodeは画面状態を取得した後にFailSafeRuntimeの観測完了時刻を更新する。Windows CIで記録したaction-to-observationの最大値2,666msを超える猶予を設けるため、episodeの観測期限は5秒とする。5秒間観測時刻が更新されなければwatchdogが追加の実入力を拒否する。2048 CLIは専用browser HWNDへのwindow-message inputを使い、CIでPR profileを実行する。偽episodeの単体テストでduration、milestone、live-input条件、game-over restart、bounded recovery、hard failure分類、既存artifact保護を検証し、矢印キー変換、観測時刻の更新、FailSafe停止理由のartifact記録も単体テストする。
- Issue #245: MIT版2048のソースを固定commitから取得するsource lockへGit tree SHAと全34ファイルのGit blob SHAを記録し、cacheに欠落・追加・変更されたファイルがあれば再利用を拒否する。検証済みsourceはloopback限定HTTP serverと専用Edge/Chrome profileでWindows上に起動し、launcherは起動したPIDと2048のwindow titleで対象を識別してdesktop内に最大1180×850で配置する。Windowsのforeground制限で前面化できない場合も起動を失敗させず、その状態をJSON出力へ記録する。終了時は起動したbrowser process tree・一時profile・HTTP serverを閉じ、検証済みsource cacheは再利用のため保持する。

- Issue #634 / #96 / #475: 保留中の独立10種テストゲームだけを取り込み、GPL専用環境・テスト・license境界へ分離します。通常入力、pause/resume、同seed restart、メニューと終了を全10種のLinux/X11実入力で検証し、将棋の欠落glyphと失敗時cleanupを修正しました。SDL描画とOS入力・AI自律攻略を区別し、後者とWindows実機・長時間試験は#30/#96へ残します。python-shogi 1.1.1の実配布宣言GPL-3.0-onlyを記録します。
- Issue #246: pinned 2048画面のCSS色と4x4配置からboardを復元し、同じcapture時点のOCR Observationから現在scoreとgame-over状態を得るScreen Adapterを追加する。状態にはboard矩形・cell/board confidence・再現可能なstate signatureを記録し、board confidenceが0.65以上かつgame-overでない場合だけUP/DOWN/LEFT/RIGHTのkeyboard候補を返す。CSS・grid・OCRデータから作る合成pixel fixtureでboard/score/terminal/action経路を検証し、Windows launcher integration testでは起動windowのcaptureからboardと4候補を検査する。launcherは小さいWindows desktopで盤面全体をcaptureするためChromium device scale factorを0.75にする。

- Issue #479: 汎用の任意登録`TransitionModel`契約と、実入力を発行しない2048参照遷移を追加しました。移動・一手一合成と確率spawnを分離し、不変盤面、未認識score、勝利後継続、終了、seed付き仮想restartを扱います。未知ゲームのモデルは利用不可として返します。
- Issue #479: hash検証済み固定版JavaScriptとslide/move/continue/restartを比較するOracle、CPU/heap測定、単体試験とCIの比較を追加しました。仮説更新・探索・本番Decisionへの接続は#478/#565-#567に残り、この追加だけでは実プレイの強化済みとは扱いません。[設計と検証手順](architecture/transition_simulation.md)を追加しました。
- Issue #563（親 #478）: typed immutable WorldStateHypothesis / BeliefSnapshot と bounded Candidate Store を追加。校正確率と比較score、予測と観測仮説を区別し、同ID再送・相関証拠を再加算せず、Top-K / byte / TTLで除外した質量をunknownへ残します。Frame / turn / session / action epoch / source generation / clock originの混在、可変state・循環・NaN・timeoutを検査し、CPU測定と8/16曖昧2048・カード・位置fixtureを追加。本番Bayesian更新・Recognition接続は #564/#405/#407、実プレイは後続です。詳細は `doc/architecture/belief_snapshot.md`。
- Issue #565（親 #480 / #478）: 複数Belief対応の汎用bounded Expectimax、反復深化、有限transposition cacheと制限workerを追加。部分観測では共通open-loop MPC、明示した完全将来観測時のみ状態別maxを使います。校正確率・score・品質支持区間・unknownを区別し、保守的trace圧縮、Stop/世代/expiry、遅いmodel・memory超過・不正IPCのfallbackを検証。CPU測定と不完全情報oracleを追加しました。実プレイで見つかったbin平均の1ULP支持区間逸脱は凸補間とFraction oracle・実盤面回帰で修正しました。本番Provider・実プレイ比較は#567、risk/VOIは#566です。[設計と制約](architecture/expectimax_planning.md)。
- Issue #566: 探索の仮説別Q区間とbelief×chanceのinterval leafから、下側CVaR・破局質量・未知tailを評価する汎用Planning Policyを追加。risk-neutral EVPI/EVSIと実採択policyの情報利益を区別し、観測後mapping全体のriskを再検査します。新Frameで復活しないGoal episode予算と実行ack、hard allowed/veto、共通Outcomeを保持。[設計と検証](architecture/planning_risk_information.md)を参照してください。本番Provider/実プレイ比較は#567、Unknownness Policy本体は#206、gain/資源/観測校正producerは#409/#425/#405/#407に残ります。

- Issue #566: 実Chromium smokeが検出した約5e-17の期待値区間逆転を補正し、元の点評価を含む外向き包絡を保持します。CVaR/破局率の混合演算は数値padding内の閾値を保留として追跡し、丸めによる有利な合格を避けます。実数確率の校正や統計CIとは区別します。
- Issue #564（親 #478）: 型付きBeliefへPredict→Observe→Bayesian posterior更新を追加。排他的な遷移経路の確率合算、joint観測尤度、log空間、unknown尤度不明時の比較score、receipt/frame/相関の二重適用防止、旧prior版CAS、候補/byte/履歴/deadline上限を検証します。実Recognition校正と本番Planner接続は#405/#407/#565-#567に残します。詳細は `doc/architecture/belief_update.md`。
- Issue #642: 実行受領記録・明示観測、Modeと実Sessionの軽量知識更新、Knowledgeの保存/集計/判断反映/検証、起動失敗診断と状態仮説の現在地へ、入口・判断・安全・記録資料を同期しました。安定識別の既定無効、一般の因果no_effect未達、#459原因未解決、Core/Runtime/Real-playの証拠範囲を明記し、過去の確認基準と統合後を区別します。 初回安全リースはStop解除・明示再開と区別し、現行ソース基準を更新して、過去の実画面測定headは保持します。
- Issue #138: Play Workspaceの先頭へ「ゲーム / ウィンドウ」選択欄を配置する。ウィンドウ一覧の更新後も存在する選択対象は維持し、消えた選択対象は自動で別ウィンドウへ切り替えず再選択を求める。候補がない場合と一覧取得が失敗した場合は、利用者へ次の操作を表示する。
- Issue #337: GUIの画面取得後、Observation内のOCR・画像候補と任意のAutomation候補をCandidateMergerで統合し、安全評価欄へ入力元と評価結果を表示する。Automation候補JSONは空配列のまま使える。画面previewは実行中Sessionの候補sourceを書き換えず、step開始時に評価した同じObservationと候補だけをSession sourceへ登録する。confidence `0.0` の画像候補は拒否する。
- Issue #333: PythonとNative Runtimeのbright-region検出が明るさ・画素密度から実行信頼度を作らないようにする。両経路の明領域をUI要素として未確認のconfidence `0.0` で返し、画像候補だけの判断を候補評価器が拒否する。閉ループE2Eはsample gameのactive control情報と画面検出矩形を照合して実入力を検証する。
- Issue #370: 同じタイトルのウィンドウをタイトルとHWNDで個別表示する処理に回帰テストを追加する。選んだウィンドウのHWNDが画面取得と実入力用Session runtimeの両方へ渡ることを確認する。
- Issue #371: 連続実行が開始時に固定したdry-run／実入力modeを画面へ明示し、stepまたはloopの実行中は実入力許可checkboxを無効にする。Session modeとcheckbox表示が待機区間に食い違う状態を防ぐ。
- Issue #369: window選択・入力・captureが使うuser32/gdi32関数にWindows ABIの引数・戻り値型を宣言し、HWND・HDC・HBITMAP・pointer値をx64で切り詰めず受け渡す。EnumWindows callback、CreateDIBSectionの構造体/pixel pointer、GDI handle戻り値、SendMessageTimeoutWの戻り値をABIに合わせ、64-bit相当HWNDを通すfake関数とWindows native DLLのprototype設定を検証する。
- Issue #367: Windows入力APIが失敗した場合のエラーを具体化。SetCursorPosが失敗したクリックは押下を送らず、PostMessageWのキー・マウス送信失敗は対象操作と次の確認手順を日本語で表示する。API失敗時に成功結果を返さないことを実行境界のテストで確認し、偽Win32 APIの回帰テストでクリック抑止、Session停止の案内、押下状態の保持と解放再試行を検証する。
- Issue #60: capture modeをdesktop全体・選択window全体・主画面上の固定pixel ROI・window内の正規化ROIから選択できるようにする。captureごとにwindow-relative領域を解決し、ROI外のpixelを画像/OCR解析へ渡さない。ROI内候補を選択windowまたはscreen座標へ変換し、逆変換とnormalized coordinates、mode・source・confidenceをObservation metadataへ保持する。capture regionを`data/config.json`へ保存し、旧configにはwindow全体を適用する。
- Issue #39: `UnknownnessMonitor`へ認識・prototype距離・知識検索miss・評価器不一致・遷移曖昧さの正規化済み根拠を入力し、perceptual/semantic/action/transition/knowledgeの5scopeを別々に重み付き融合する。観測ごとの`instant_unknown`と、連続2回の閾値超過で開始し連続2回の回復で解除する`persistent_unknown`を分け、現在および保持中の根拠・確信度・出所を`unknownness/v1`で出力する。検出器入力を実行pipelineへ接続する処理とunknown時の行動選択は含まない。
- Issue #43: Decision Provider出力を形式・型・許可候補・判断時の画面状態・理由と候補の矛盾で決定論的に検証し、4段階の状態と根拠・出所をDecision traceおよびAction Safety監査へ記録する。TRUSTは実施検査に通過した状態であり、正しさの保証ではない。REJECTはfail closed、非TRUSTはlive input前にverificationを要求する。レビュー対応で候補語境界・任意の後続修飾語・一文字候補・二重否定・クリック／押下の能動形と受動形、前置詞・冠詞・UI部品名を含む明示的な否定を検証し、英語・日本語とも候補一覧にある複合名の別候補を区別する。未実行判断だけを行動履歴から除外し、直前に実行した操作のOutcome結果はその操作のtraceと後続Decision Contextに保持する。終端結果でも変化・安定Evidenceを重み付けして `state_changed` を独立判定し、競合が強い場合は状態変化として扱わない。旧Ollama APIは省略された理由を空文字列へ補い、文字列以外の理由を拒否する。空候補の通信前拒否、schema失敗時のprovider provenance、Evaluator許可候補による独立groundingも追加検証し、Action SafetyとDecision Reliabilityの宣言コメントを責務・入力の意味・判断条件・結果まで説明する形へ改める。
- Issue #259: 選択HWND専用のWindows Graphics Capture sessionをNative Runtime C ABI v1へ追加。寸法・packed BGRA・session内frame ID・monotonic時刻・lease中だけ有効なDirect3D texture handleを返し、caller-owned bufferへのcopyとtimeout付きframe取得を提供する。Pythonの`WindowsScreenCapture`は選択windowでsessionを再利用し、WGC非対応・取得失敗時は理由を保持してGDI fallbackを試す。Windows resize integration testとPython fake ABI・fallback・ObservationService lifecycle testを追加。

- Issue #38: ゲーム固有presetに依存しないrolling SelfCheckMonitorを追加。scene/action/state cycle、連続no-progress、confidenceを考慮したexpected/actual outcomeの不一致、汎用Scene時間超過、confidenceとreliabilityに基づくevaluator disagreementをseverity・evidence付きeventとして報告する。判定保留Outcomeは停滞・不一致判定から除外し、継続中の不一致がWarningからCriticalへ上がった場合は再通知する。

- Issue #32: `Application`が保持していた互換用Tkinter loop callbackと重複loop状態を削除し、開始・停止・step・連続実行を`GameSessionController`へ一本化。実行時責務境界の説明と、Application commandの委譲を検証する回帰テストを追加。

- Issue #146: `LiveObservationService`がcaptureを直接実行する構造を、bounded latest queueを持つ`SharedFrameProducer`からObservation cadenceでsampleする構造へ変更。window変更時に未読の旧source frameを破棄し、freshness上限を超えたframeを拒否する。出力する`features.capture_metadata`にproducer-scoped frame ID、source世代、Event Journalと同じprocess-monotonic時計で表すcapture nanosecondsを含める。Application終了時にcapture producerを停止し、fake capture/analyzerによるstale・window変更・error・lifecycleのテストを追加。

- Issue #142: Pythonのmodule/import/dependency/class/function/method/signature/data-model/source-locationを標準ASTから抽出するRepository Map Generatorとversion付きJSON Schemaを追加。include/exclude設定、出力先の上書き防止、platform-independent順序、PEP 263 encoding検出、decorator literal秘匿、atomic output、stale checkを提供し、本文・実行時挙動を推測せず`generated/repo_map.json`を生成する。

- Issue #143: start_task.batが取得したIssue本文、Git statusの変更パス、Repository Mapを使い、関連module/symbolとtest候補を理由・ヒューリスティックconfidence付きで`.codex/next_issue.md`へ追加する。ファイル本文やdiff hunksは読まず、既存の文字数上限とIssue本文優先の切り詰め、必須`finish_task.bat`確認を維持する。

- Issue #258: 1つのcapture backendから得た`ScreenFrame`を複数のconsumerへ配るShared Frame Producerを追加。`frame_id`とsource世代を付け、BGRA寸法・monotonic timestampを検証する。最新frame置換と順序維持のbounded queue、drop metrics、source切替、停止とcapture失敗通知をfake backendで検証する。

- Issue #262: legacy History・DecisionTrace・Execution・Safety・RuntimeLogをSession Event Journalへ接続。旧JSON/JSONLを削除せず、recordをstable event ID付きで移行し、decision/execution/safetyの配列JSON全体を書き直さずにSession内Journalへ追記する。

- Issue #613: Session記録、Experience／Knowledge、Artifact参照、Dataset生成とモデル学習・採用を分ける図解を追加しました。未実行と実入力、出所、保存とデータ保護の制約を区別します。

- Issue #261: versioned Session Event EnvelopeとSQLite WAL Journalを追加。UTC/monotonic timestamp、session sequence、correlation IDs、compact payload/artifact referencesを定義し、complete record検証・未コミットtransactionの復旧・flush/checkpointを実装。SQLite本体とfsync付きJSONL参照の30分相当append benchmarkを追加。
- Issue #204: Native Runtimeへ粗粒度FAST_CV frame-preprocess C ABIを追加。BGRAからRGB/brightness統計、dHash、4近傍bright-regionをNativeでまとめて計算し、caller-owned region buffer・buffer-too-small retry・timing/frame-payload/output/copy metricsを定義。NativeRuntime bindingはproviderが報告したinput-copy metricsを受け入れ、capacity retryを含む各ABI呼び出しの値を合算する。FrameAnalyzer注入点と同じPython参照実装へのfallbackを追加。C/C++ ABI testとWindows DLLを使ったPython/native parity testで検証。

- Issue #610: 画面取得・画像特徴・任意OCR・候補統合の局所図と具体例を追加しました。古いフレームの再待機と期限切れ、OCR依存不足による省略と実行エラーを区別し、Native前処理の明示注入を説明します。
- Issue #147: GUIからProvider・Pipeline・候補評価器の生成をRuntimeCompositionへ分離。GameSessionControllerが保持するPipelineとProviderをSession中に共有し、終了時はPipelineを先に閉じてProviderを解放する。部分初期化・終了失敗をFakeで検証し、失敗したresourceだけを再試行できるようにする。

- Issue #145: start/stop/one-step/continuous-loopをTkinterからGUI-freeのGameSessionControllerへ移動。repeat/outcome stop policy、generation-guarded timer cancellation、error/terminal lifecycleとSession-scoped DecisionPipeline/Engineの再利用・一括shutdownを追加し、fake runtime/schedulerで検証。

- Issue #145 review follow-up: 実入力許可の解除で即時停止し、各実行stepでも再検証。loop observer例外をFAILEDへ遷移させ、終了に失敗したruntimeを保持して再開を拒否。状態通知失敗を隔離し、各経路を回帰テスト。
- Issue #331: 判断時に評価・許可された候補オブジェクトを実行まで引き継ぎ、操作IDから元候補を再検索しないようにする。操作IDが重複する候補はすべて拒否し、Providerが候補リストを同じIDの別候補へ置き換えても元の評価済み候補だけを実行する。Decision Contextには一括評価した重複拒否理由を記録し、既存の`GamePlayerEngine.step()`拡張も実行経路で呼び出す。

- Issue #611: 判断・結果評価と処理選択の図解を追加しました。既定規則の目標意味評価、複数時点の追跡観測、未送信判断への結果帰属を保証済みとせず、現状と拡張要求を分けます。

- Issue #332: Ollamaの画面評価・候補判断をUI thread外で実行し、推論中の停止を受理する。実行中のキー保持・待機もRunControllerの停止状態とstep開始世代を監視して中断し、保持キーを解除する。停止後・再開後に返った旧推論結果は判断履歴と実入力へ進めず、停止理由をログへ記録する。mouse方式の連続実行では、入力workerがSetCursorPosの開始・完了とクリック先をUIへ通知し、自動カーソル移動を手動移動による停止と誤認しない。未通知の手動カーソル移動による停止は維持する。

- PR #345: 重複した画面評価workerは起動順IDで新旧を判定し、最新より古い結果を観測履歴・評価表示へ反映しない。停止中に完了した手動画面評価は実行世代に関係なく評価表示へ反映する。古い評価結果が現在有効な連続実行stepに属する場合は連続実行を停止する。「再開」操作で実行世代が更新された場合も旧連続実行状態と予約callbackを解除し、旧workerの結果を破棄した後に連続実行を再開できる状態に戻す。

- PR #345: 判断履歴と判断traceを一時ファイルへ先に準備し、RunControllerが実行世代を検証してから両ファイルとエンジンの前回判断状態を公開する。Stopが一時ファイル準備中に届いた場合、workerは未公開データを破棄する。

 - Issue #336: 実入力開始時に対象HWND/PIDの選択・有効性を検証し、HWND再利用による別プロセスへの入力を実行直前に拒否する。連続実行は対象未選択で開始せず、各ステップ失敗時に停止する。

- Issue #612: 操作許可・安全検査・入力・停止の図解を追加しました。確認運転、Tk依存のGUI監視と背景監視、最終停止確認との競合、実行器依頼とOS送信開始の区別を説明します。

- Issue #137: Tkinter UIを上部Command/Status + 左Navigator / 中央Workspace mount points / 右Inspector / 下部Bottom Panelへ分離。Play/Vision/Reasoning/Evaluation/History/Mods間を切り替え、Inspector/Bottom Panelをresize・開閉可能。Workspaceと表示状態を`data/shell_state.json`へ独立保存し、実行制御は既存Applicationから停止commandとして接続。

- Issue #313: ai-context-reducerのTask Routing / Remote Delta Firstを開発入口へ適用。Issue一覧は本文なしのmetadataだけを全ページ取得し、P0-P5・親Issue除外・明示指定で対象1件の本文のみ取得。文字数上限・省略表示・原典ポインタ・失敗時の古いpack再利用禁止と回帰テストを追加。AST索引/Test Impactは別Issueのまま。

- Issue #232: Native Runtime C ABI v1の薄いPython loader/binding、ABI versionとstruct検証、init/shutdown所有権、batch/status変換、明示的availability、Linux/Windows実共有ライブラリ結合テストを追加。capture/inputやbuffer実装・GUI自動切替は含まない。

- Issue #148: C ABI v1へsize/version付き初期化options、opaque runtime handleのinit/shutdown lifecycle、安定status code、未実装のcoarse batch入口をfail closedする契約とC/C++ contract testを追加。Issue #86の段階導入方針に沿い、mypyは依存moduleの型推論を維持しつつ、指定root 6ファイルのstrict検査へ範囲を明示。

- Issue #182: Learning Capabilityのversioned schemaに沿うExperience Dataset Builder、5種のtyped sample、provenance/label・sensitive artifact制御、dedup、再現可能split、JSON export/importとcontent digestを追加。

- Issue #529: game/scene/profile/Player lineageで隔離した不変KnowledgeSnapshot v1と、既存Artifact Storeを使う保存・読取APIを追加しました。行動結果4分類、prior、数値hint、出所、uncertainty、期限、重複投入追跡用watermarkを検証し、欠落・破損・scope/版不整合でstatic defaultへ戻す結果を返します。Artifactの有界読込も追加し、metadata/payloadの過大入力をSHA検証付きで拒否します。[契約と検証範囲](architecture/knowledge_snapshot.md)を参照してください。Builder/判断反映/昇格は#530-#532に残ります。

- Issue #530: 検証済みExperienceからcount・Beta推定・EWMA・遷移頻度と数値hintを増分集計し、昇格前Knowledge候補を生成するBuilderを追加しました。unknownとno-effect、実入力とdry-runを分け、source/操作世代のwatermarkで再投入・相関frameを排除します。元Snapshotを変更せず、scope・保持期限・資源上限・privacyの条件を保持します。[設計と計測](architecture/knowledge_builder.md)を追加しました。Runtime更新・判断反映・昇格は#422/#531/#532で扱います。

- Issue #531: scope・期限を照合したKnowledgeをstep固定のsoft evidenceとしてBaseline/Engine/Pipelineへ接続します。候補許可・Safety・認識最低値を変えず、priorと重みhintで判断が変化します。unknownはno-effectに変換しません。モデル公開は明示opt-inの4KiB圧縮文脈、ローカルTraceは版・hash・出所を保持します。[設計・残件・検証](architecture/knowledge_feature_adapter.md)を追加しました。

- Issue #532: 不変KnowledgeのChampion/Challengerを同じ根拠付きケースで実Provider・DecisionVerifierへ通して比較し、成果・回帰・Python時間/heapから昇格を判定するGateを追加しました。対象SHA・Policy・測定を保存し、世代CASと原子的pointer/監査更新、step固定、過去のvalid版へのrollbackを提供します。外部passedフラグを受け付けず、#171/#173の汎用engine・#422の自動学習配線・Windows実機検証とは区別します。[設計と検証](architecture/knowledge_promotion.md)を参照してください。

- Issue #168: JSONL Experience Readerの任意Step/検索index、snapshot/delta再構築、schema v0移行、破損tail回復、checkpoint検証とArtifact参照検査を追加。

- Issue #167: SHA-256 content-addressed Artifact Store、atomic publication、artifact type metadata schema、dedup/integrity/orphan検査とlocal benchmarkを追加。

- Issue #166: Episode/Step/Event canonical Experience schema、source/model provenance、sensitive artifact referencesと論理Reader APIを追加。

- Issue #181: Model learning capability、Dataset/Trainer compatibility、artifact provenanceおよびuntrainable状態を表すversioned contractとJSON Schemasを追加。

- Issue #220: Capability Manifestを使うComposition Resolver、preferred/default選択、dependency/health検査、fallbackとdegraded reason、provider lifecycle cleanupを追加。

- Issue #609: モデルと手法の配置図、標準・任意経路、設定／選択／読み込み／実呼出しを区別する証拠の案内を追加しました。GUI状態評価と条件付き意味評価、外部Ollama送信を区別し、実行証拠表示の残作業を#627へ接続します。

- Issue #219: Optional feature capability manifestのJSON Schema、runtime検証、required/optional dependency・lifecycle・config namespace・fallback/degraded mode宣言と検証を追加。

- Issue #475 / PR #177（#174・#96・#124の部分成果）: Provider API v1のJSON契約・例、モデル候補と4参照ゲームの固定ソース宣言、ソース取得とVRAM計測の補助ツール、契約CI、1.0配布・ライセンス方針を追加します。取得済みのゲームとlockを置く`build/ci-games/`はGit管理から除外します。v1 HTTP接続・認証・Adapter適合は#238-#240、bundled実推論は#241-#244/#280、全ゲーム・実GPU・配布受入れは#96/#248-#251、release用Player Asset差替えは#155へ残します。v2汎用Task契約の正本#447と区別し、現在のNoisy Provider・2048・Player Seat実装を保持します。

- Issue #94: HWNDごとの選択・隠し内容取得を追加。可視で覆われていない対象だけ画面領域から取得し、隠れた／覆われた対象はタイムアウト付きWM_PRINTへ切り替える。WM_PRINT失敗時は明示的に失敗し、別ウィンドウ画素へ誤フォールバックしないことを検証。

- Windows Capture integrationで最小化・非表示のテスト用HWNDでもフレーム寸法とBGRA契約が維持されることを確認し、内容取得は保証しない制約を明記する。

- Windows CaptureのWin32/GDIハンドル取得失敗を明示し、途中まで確保したDC/Bitmapを解放する失敗経路をfake APIで検証する。

- Windows Captureを連続実行してもプロセスのGDIオブジェクト数が増加しないことをCIで検証する。

- ScreenFrameにプロセス内で比較可能なmonotonic取得時刻を追加し、Windows Capture連続取得で非減少を検証する。

- Windows Capture CIでテスト用非表示HWNDのresize、破棄後の失効検知、新しいHWNDでの再取得を検証する。

- Windows Captureは無効または失効したHWNDをフレーム化せず明示的に失敗することをCIで確認する。

- Windows CIで実デスクトップを読み取り専用でキャプチャし、BGRAフレーム契約とCapturedObservationSourceへの接続を検証する。

- Safety CIでビルドしたNative shared libraryをPython ctypesから実際にロードし、許可/拒否判定までWindows/Linux双方で結合検証する。

- Native Safety Validatorのconfigured library loading、ctypes argtypes/restype、Action/Result structure転送と戻り値変換をfake native ABIで検証する。

- global Windows keybd_event/mouse_eventのrelease失敗時もheld状態とTTL ledgerを保持し、release-all再試行で回復できることをfake APIで検証する。

- window-message key/mouse-up失敗時にheld状態とTTL ledgerを維持し、release-allで対象windowへUPを再送して回復する。window-message modeからglobal OS inputへ漏れないよう修正。

- Windows window-message APIがdownを拒否した場合に、key/buttonのheld状態とinput ledgerを残さず、OS実入力も発生しないことをfake User32で検証する。

- Windows Safetyのrelease-allをfake User32とin-memory input ledgerで検証し、held key/buttonの解放APIとledger消去を確認する。

- WindowsTargetProbeのHWND/PID、可視性/前景状態、window/client geometryをfake User32で検証する安全なintegration回帰を追加。

- Windows Safety CIにUser32をfake化したwindow-to-screen/client座標変換回帰テストを追加し、OSへ実入力せず座標契約を検証する。

- strict mypy対象をDecisionPipeline/CandidateMergerまで拡張し、入力候補の共変な読み取り型を明示した。

- strict mypy対象にWindowsInputExecutorを追加し、ActionExecutorからWindows実入力までの実行境界を検査対象にした。

- strict mypy対象をaction_executor.pyまで拡張し、注入executor契約と現在のtarget戻り値を明示した。

- strict mypy対象を共有モデルからSafetyGuard境界へ段階拡張し、TargetProbe契約とNative ctypes動的境界を明示した。

- Python unit testsのbranch coverageをCI/ローカルで計測し、HTML/XML artifactと70% baseline floorを追加。バグ修正の再現テスト記載ルールをPR templateとworkflowへ反映した。

- Ubuntu Native CIにASan/UBSanとGCC静的解析経路を追加し、C++テストのassertをReleaseでも有効化してAPI null境界を検証する。

- Ruffの基本lint・共有モデルのstrict mypy・Python構文検証をPR CIおよびfinish_task.batへ追加し、開発依存として固定した。

- Fail-safe Runtime / OS Emergency Stopを追加し、startup SAFE_IDLE、explicit re-arm、short lease/heartbeat、Observation freshness、epoch/sequence/session/target binding、bounded command age/queue、held-input TTL、crash-consistent journal、LLM/GPU非依存のout-of-process watchdogでcrash/OOM/通信断/capture/target/storage異常をfail closedする。
- Issue #421: 5 Mode / 8 Phase、既定 Light、Mode 由来の能力 flag と矛盾 config を拒否する Schema・default・operation 表を追加。共有 RunController の停止世代、安全境界での Mode 変更、Step の Artifact 版固定、held input がある学習移行の拒否、評価合格後の公開 gate を実装します。遅い probe / Journal IO を Stop lock から分離し、有界 metadata 記録、atomic checkpoint、失敗時の停止、crash 後の停止 IDLE 復元を提供します。通常の Outcome / Verifier / Safety 評価は学習 Artifact 評価の flag から独立して継続します。既存 Session / InputLedger / EventJournal 接続はテスト済みで、本番 Light Runner は #422、交互実行 #423、並行学習 #424、資源制御 #425、UI #188 は後続です。詳細は `doc/architecture/runtime_modes.md`。
- Before Observation + Action + After ObservationをStateDelta / ScreenDiff / Temporal / Terminal textの独立Evidenceとして検出し、conflict / confidence / provenance / abstentionを保持するdeterministic Outcome Fusionを追加する。低信頼時だけSemantic Providerへfallbackし、OutcomeEventを評価プリミティブへ接続する。
- UPD Commander Base Designを段階導入し、新規Quality ApplicationでCommander / Messenger / Processingの責務境界を適用する。外部UPD checkerはcommit SHA固定でCI実行し、通常ゲームruntimeへchecker依存や追加処理を持ち込まない。
- FrameAnalyzer / CandidateMerger / DecisionContextBuilder / SafetyGuardのCPU hot pathをbudget監視するperformance-ciとローカルperformance checkerを追加する。
- Python構文・mutable default・finally return・重複定義/辞書key・到達不能except・literal identity比較を高確度で検査するbug-ciとローカルbug checkerを追加する。
- Windows上でNative RuntimeとPythonアプリを1つのPyInstaller bundleとして組み立て、生成された`Kadoka.exe --smoke-test`が実際に起動完了することをCIで継続検証する。正式ビルド入口として`tools/build_windows_bundle.ps1`を追加する。
- 方針で採用・候補化した実装言語向けCIを追加し、Python 3.10/3.14、C++20 Native RuntimeのLinux/Windowsビルドを継続検証する。Lua / .NET / JavaScript・TypeScriptは対応ソースまたはmanifest追加時に自動で検査jobを有効化する。
- 高水準言語とC++ Native Runtimeを分離するためのruntime capability contract、registry、C ABIスケルトン、architecture/profile配置を追加する。
- 一般ユーザー向けはself-containedで最小操作、上級ユーザー向けはversioned provider/policy/profile等で拡張可能とする設計方針をAGENTS.mdへ反映する。
- 明るい連結領域から、OCRに依存しない低信頼度の画像由来操作候補を生成・統合する。

- 操作候補に任意の矩形情報を保持し、CandidateMergerがIoUで重複候補を統合できるようにする。

- 図表生成・整合性確認・テストを一括実行するfinish_task.batと、CI用の生成物チェックを追加する。

- Codex向けの最小コンテキスト入口としてAGENTS.mdを追加し、Issue中心の参照ルールを定義する。

- 実入力許可時にGUIの実行ボタン・連続実行ボタン・状態表示を実入力用へ切り替える。
- window_message方式の実入力前に対象ウィンドウ選択を検証する。
- 対象ウィンドウのキャプチャに失敗した場合、連続実行を停止する。
- RuleProviderの状態評価をローカルのOutcomeEvaluatorへ統一し、Rule経路でネットワークアクセスしないようにする。


## 1.0.0 scope

1.0.0 release boundary is defined in `doc/release_1_0.md` and Issue #19.

Key acceptance:
- Windows x64 / local-first
- distribution-root executable as the normal user entrypoint
- bundled/automatic Local Inference setup
- Basic Game/Window Select -> Start/Stop path
- default privacy: telemetry/remote/raw-frame persistence/replay persistence OFF
- routine CI: smoke-tiny endurance, standard-small functional inference, Noisy Provider robustness
- pre-release: #179 30-minute-class automated/reference and GTX 1080 real-game acceptance
- first-party project code/docs use MIT; Kadoka/Maru character assets use Obake License
- final Product/Engine name must be recorded in #154 before 1.0.0


### 1.0.0 licensing boundary

- 1.0.0 first-party shipped scope is MIT-only.
- Wise Misk artwork is excluded from 1.0.0 while its license is undecided; the planned bundled player asset is MIT-licensed Super Icon.
- The current development manifest records Tomiya Character License v1.0.1, but that declaration does not resolve the asset-rights acceptance still open under Issue #19/#124/#228. The earlier unresolved status and 1.0.0 exclusion are retained; release-specific replacement remains tracked by #155.
- Obake License assets are deferred to 1.1+.
- Kadoka/Maru Character Mode and related Obake-license UI work are not 1.0.0 blockers.
- Issue #789: `ArtifactAdmissionCoordinator.admit`を追加。root直下の`.retention.lock`（OS advisory lock＋process内mutex、再入可、有界待ち）の中で「再計測 → entry_id/件数/hard limitをput前に判定 → put → 検証 → register」を行い、並行writerがhard limitを超えるのを防ぎます。既存digestは追加容量0。失敗時は新規作成したobjectだけを補償削除し（既存・索引登録済みは削除しない）、補償不能ならpending admission recordを残して`ArtifactAdmissionError`で報告します。`RetentionCollector.register/set_protected/collect`も同じlock内で実行し、`inspect_pending()`/`recover_pending()`、lock待ち・transaction時間・rollback数のTraceを追加。orphan全般の掃除は#790です。[設計](design/issue-789-artifact-admission.md)、[Retention Core](architecture/retention_core.md)。

- Issue #791: 2048の空盤面・HTMLActuator欠落の原因カテゴリ診断を追加。`reference-startup-correlation/v1`（起動世代の相関IDと親process単調時計の相対msでserver・Frame・CDPを結ぶ）、純粋関数`classify_startup_failure`（境界順のcategory、証拠欠落は`evidence_incomplete`でfail-closed）、server接続counter・phase別失敗counter・resource別の最初の時刻（明示診断時のみ）、成功episodeにも出す`startup-summary.json`、cohort別にp50/p95と失敗率を出す`tools/summarize_2048_startup_runs.py`を追加。製品の挙動（待ち時間・入力・retry・Planner・score）は変更せず、根因が未確定のため修正も行わない。設計: `doc/design/issue-791-2048-empty-board-diagnosis.md`。
- Issue #787: 長時間Session資源安定性Gateを追加。純粋core `runtime/resource_stability.py`（warmup分離・区間中央値とTheil-Sen傾きの一致判定・宣言ceiling・Session回収・反復baseline・欠測/unsupportedのfail-closed）、OS probe `runtime/resource_probes.py`（標準ライブラリのみ）、`tools/run_resource_stability.py`（run/evaluate/list-scenarios、緩和引数なし）、fake世界のpass scenarioとcanary、report/samples schema、`resource-stability-ci.yml`、`windows-e2e`のintegration観測（最初はobserve）。設計: `doc/design/issue-787-long-session-resource-stability-gate.md`、構成: `doc/architecture/resource_stability_gate.md`。実Registry結線・#250実機run・enforce切替は残件。
- Issue #788: Runtime Retention Adapterを追加。Sessionごとのrootに保存するArtifactを、Event Journal（`artifact_refs_after`の増分読取）・Experience・保存途中のpinから集めた検証済み参照snapshotで守り、最短間隔・保存件数・推定使用量・周期のbounded triggerと1回256件の削除上限でGCします。snapshotの失敗・不完全・古さ・世代不一致では削除0件（fail-closed）。参照を書く側は`recording()`のgateと`EventJournal.set_reference_guard`で直列化し、`persist()`はadmit前にpinします。Session close時に最終GCを行い、結果は`retention.gc/v1`としてJournalへ記録します。[設計](design/issue-788-runtime-retention-adapter.md)、[Retention Core](architecture/retention_core.md)。
- Issue #787 後続: `resource-stability-ci`を必須workflow（9件）に昇格し、必須checkを40件（`Resource stability fast gate`のubuntu/windows）にした。Copilotへのレビュー依頼停止に合わせ、ruleset定義から`copilot_code_review`を外した。fast gateは決定論的な約11秒の検査で、PR・pushの全てで実行される。deepは`resource-stability-deep.yml`（週次/dispatchのみ）。
- Issue #850: `windows-long-comparison`にbuild-native jobを追加。native DLLを1回だけビルドしてartifact共有し、各blockはdownloadして使う（block別ビルドで`native_runtime_sha256`が揃わなかった問題の修正。fingerprintの厳格さは変えない）。設計書`issue-795-windows-long-comparison.md`とworkflow構造テストを更新。
- Issue #908: ViZDoom 1.3.3の接続可否を実機で検証し、結果を`doc/design/issue-908-vizdoom-feasibility.md`にまとめた（ヘッドレス動作・同一シードで決定的・Python 3.10のwheel無し・約740〜2,000ステップ/秒・ラベル/深度が認識の正解として使える）。コードの変更は無し。
- Issue #909: OSSゲーム候補のライセンスを公式LICENSE・READMEで一次確認し、`doc/design/issue-905-oss-game-candidates.md`の表と「ライセンスの一次確認の結果」を更新した（NLEはNetHack General Public License、GZDoomはGPL v3、Teeworldsはzlib風とCC-BY-SA 3.0、Craftiumの「コードはMIT」の記載は見つからず）。未確認はXonotic dataの素材、SPDの素材、Quakespasm、Craftium独自部分、リポジトリのメタデータ。
- Issue #910: Shattered Pixel Dungeon v4.0.3をビルドしXvfbで起動して実機検証し、結果を`doc/design/issue-910-spd-screen-only-feasibility.md`にまとめた（ヘッドレスで動作・XTEST入力・セーブはgzip JSONで状態の正解の候補・カスタムシードはVICTORYバッジかINDEV版が要る・地形と敵の配置は同シードで一致）。後続は#914・#915。コードの変更は無し。
- Issue #914: Shattered Pixel Dungeonへの画面のみ接続の設計書`doc/design/issue-914-spd-connection-design.md`を追加した（別processのホスト・画面は評価対象でセーブは読み取り専用の正解・INDEV版でシード固定・利用者側ビルド）。実装・調査は#917（死亡・勝利の記録）・#918（ホスト）・#919（画面と入力）・#920（セーブ読取）・#921（画面認識）。コードの変更は無し。
- Issue #917: SPDのセーブの書き出しタイミングを実機で確認し、`doc/design/issue-917-spd-save-timing.md`にまとめた（ゲーム開始時とウィンドウを閉じたときに書かれ、移動・メニュー・SIGTERMでは書かれない）。死亡・勝利の記録は未確認で#923へ。#914の設計書を反映。コードの変更は無し。
- Issue #923: SPDを餓死させ、死亡の記録を実機で確認し、`doc/design/issue-923-spd-death-record.md`にまとめた（`rankings.dat`が作られ、`game.dat`は1バイトに切り詰められ、`depth1.dat`が削除される。カスタムシードの対局は集計に入らない）。#917のキー入力の判断を訂正（チュートリアル中は空腹が進まない）。勝利は未確認。コードの変更は無し。
- Issue #929: SPDのHUD数字（HP・経験値・階層）のグリフ照合の調査を`doc/design/issue-929-spd-hud-glyph-recognition.md`に追加した（コードの変更は無し）。実機14組の画面とセーブで、tesseractなしのテンプレート照合の交差検証は40項目すべて完全一致・誤読0（3・4・6〜9と階層2以降は未測定）。
- Issue #932: SPDのHUD数字（HP・最大HP・経験値・階層）のグリフ照合の認識部を追加した（`spd_hud_*.py`、`tests/test_spd_hud.py`、設計書`doc/design/issue-932-spd-hud-recognizer.md`）。tesseract不要・Pillowは任意（`spd`）。実機14組の交差検証は56項目中、正解52・棄却4・誤読0。数字4・6〜9・階層2以降・レベルは未測定（#933）。
- Issue #933: SPDのHUD認識を実機33組（階1・レベル1）でleave-one-out測定し、誤読0件・未学習字は棄却を確認した（設計書`doc/design/issue-933-spd-hud-measure.md`）。数字4・7・8・9、階2以降、レベル2以降は未測定で、#937で続ける。コードの変更なし。
- Issue #940: SPDのセーブのfresh（いまの画面と同じ状態か）の判定規則を実装した（`spd_save_freshness.py`、`SpdSaveFailureKind.STALE`、`SpdHudRecognizer.learn_fresh`、`tests/test_spd_save_freshness.py`、設計書`doc/design/issue-940-spd-save-fresh.md`）。基準の後に操作が無く、更新時刻が基準と同じ間だけfreshとする。階段の直後の書き出しは未確認（#937）。
- 設計担当の自律レビューループを追加。毎サイクル最新のmainからブランチを切り、単位ごとに精読して指摘をIssue（#988、#989、#990）にし、PRでレビュー・マージまで進める。運用はIssue #987。手順は`doc/ワークフロー/設計担当ループ.md`、台帳は`doc/設計担当/台帳.md`、スキルは`.claude/skills/design-owner-loop/`。コードの変更は無し。
- Windowsのローカル検証で失敗する20件を直した。`.claude/hooks/guard_cloud.py`が標準入力をOSの既定文字コード(cp932)で読み、日本語の遮断文字列を見逃していた不具合を含む(UTF-8の厳密読みにし、読めなければ拒否)。
- テスト修正: `tests/test_artifact_admission.py` の2プロセス並行テストの子プロセスに `lock_timeout_seconds=60.0` を渡した。全テスト実行時の負荷で既定の5秒を超え、`RetentionLockTimeoutError` で exit 1 になっていたため。製品コードと検証内容は変えていない。
- Issue #795: 判断1回あたりの処理時間が手数に比例して伸びる問題を直した。判断traceの互換cacheを全件複製・全件再投影していたため、増分投影に変更し、メモリは直近256件だけ保持する形にした（`decision_context.py`、`journal_adapters.py`、`tests/test_decision_trace_incremental.py`、設計書`doc/design/issue-795-per-step-latency.md`）。

## 2026-12-24 Coreの停止優先状態機械（Issue #696）

- `core/rust`に`runtime_state`を追加した。SAFE_IDLE・Rearm・Start・Stop、ticketの1回限りの消費、世代と停止番号、再観測の回数と期限を、I/Oなしの純粋な状態機械で固定した。効果はFakeStart/FakeStopだけで、実OSの遮断・解放は保証しない。[設計](design/issue-696-runtime-state.md)。

## 2026-12-24 Coreのローカル Named Pipe（Issue #697）

- `core/rust`に`ipc_windows`（control用とstop用の2本、現在のlogon SIDとSYSTEMだけの明示DACL、遠隔拒否、期限と中断）を追加した。byte transportだけで、認証・状態機械との接続・OS入力は未実装。依存は`windows-sys 0.61.2`。[設計](design/issue-697-ipc-named-pipe.md)。

## 2026-12-24 意味付きDeltaの決定論的fallback（Issue #645）

- `semantic_change.interpret`を追加した。host登録の`SemanticProfile`で分かる事実だけに分類と良し悪しを付け、profileが無い・曖昧・遮蔽・単位矛盾は`UNKNOWN`と追加要求にする。実モデルによる意味理解（#711）とRuntimeへの接続は未実装。[設計](design/issue-645-semantic-change.md)。

## 2026-12-25 比較の事前確認の期限を固定時計で決める（Issue #1119）

- `test_comparison_preflight`の`setUp`で盤面取得側の時計を固定時計へ差し替え、高負荷の実時間に依存する期限切れを防いだ。製品の期限・合格条件は変えていない。[設計](design/issue-1119-preflight-deadline.md)。
## 2026-12-24 Exploration Randomizerの選択core（Issue #428）

- Issue #428: 候補集合の中の有界な探索の最初のスライスを追加した。純粋な選択関数`exploration_randomizer.choose_exploration`（強さOFF/LOW/STANDARD/HIGH、既定LOW、安全・許可・危険・信頼度・窓の適格候補だけを抽選、seedは引数）。実行経路・Journal・#419/#409への接続とAdvanced設定は未実装。[設計](design/issue-428-exploration.md)。

## 2026-12-25 クリック前の連続カーソル移動（Issue #390）

- mouse方式のクリックを、距離に応じた時間の連続移動へ置き換えた（`cursor_trajectory`、`expand_action`と`spd_motion`の経路の式を再利用）。停止・対象の喪失や移動・前面や最前面の変化・手動のマウス移動・`SetCursorPos`失敗ではクリックせず、押下中の入力は解放する。停止監視は経路全体を自動移動とみなす。Player Profileとの接続と実画面の確認は未実施。[設計](design/issue-390-cursor-trajectory.md)。
## 2026-12-25 旧loop互換の分岐を削除し、実行状態機械をGameSessionControllerだけにした（Issue #381）

- 旧loopの3メソッドは#32で削除済みだった。残っていたController欠落向けの分岐（操作表示、状態評価、step前の検証）を削除し、操作表示の初回反映をController生成後へ移した。F12・Escape・対象喪失の停止をテストで固定した。[設計](design/issue-381-legacy-loop.md)。

## 2026-12-25 Temporal Target Stabilizerの追跡器の最初のスライス（Issue #402）

- 複数frameの検出要素をIoUと中心距離で対応付け、EMAで位置と大きさを平滑化し、stable・moving・lost・ambiguous・tentativeを判定するtrackerを追加した（`temporal_target_tracker.py`）。`decide_click`で、安定した対象だけをclickにし、それ以外は再観測（observe_more）にする。副作用なし。実行経路（`windows_input.py`・`app.py`）・Trace書込み・cursor中の再計画（#390）への接続は未実装。[設計](design/issue-402-target-stabilizer.md)。
## 2026-12-25 有界なChallenger探索Controller（Issue #427）

- Champion周辺の更新量を小さく試し、改善で広げ、回帰や無改善で縮める純粋な`challenger_search`を追加した。予算・停止理由・再現できる履歴を持つ。昇格は行わない。Trainer実行・Journal保存・runtime接続は未実装。[設計](design/issue-427-challenger-search.md)。

## 2026-12-25 型付きGoal・Value式DSLの最初のスライス（Issue #762）

- 任意のコードを実行しない型付き式`evaluation_expression`（読込時の型・単位・上限の検査、欠測を0にしない評価）と`config/evaluation_expression_v2.schema.json`を追加した。実行経路・保存・GUIには未接続。区間検査とv1の20 fixture移行は未実装。[設計](design/issue-762-value-dsl.md)。
## 2026-12-25 遅延・複数行動の効果をepisodeへ関連付ける最初のスライス（Issue #713）

- `episode_effect_attribution`を追加した。送信済みの行動と観測された効果を、同じ`EpisodeKey`・窓内・上限内で期待の述語IDが一致する行動だけへ関連付ける純粋な関数（`observe_effect`）と、受領記録から行動を作る`record_action`。直前の行動への自動帰属はしない。一致が無ければ`UNKNOWN`、一致が2件以上なら`UNRESOLVED`、矛盾は`CONFLICT`、確信度は`uncalibrated`。
- 試験は`tests/test_episode_effect_attribution.py`の17件（受入条件の8シナリオを含む）。実行経路・Runtime・学習器へは接続していない。Issueの完了条件（独立ラベルでの精度・CPU・bytes計測、#712への受け渡し、CENSORED）は未実施で、設計書`doc/design/issue-713-outcome.md`の残件に書いた。

## 2026-12-25 EvidencePlanの型付き契約とCheap-first policy（Issue #551）

- `evidence_plan.plan_evidence`を追加した。Vision・Decision・Verifyの需要を、予算（Frame数・判断回数・計算量・追加件数・時間）の中でcheap-firstに1件ずつ選ぶ純粋なpolicy。SafetyのBLOCKは追加を選ばずABSTAINにする。予算切れはABSTAIN・OBSERVE_MORE・STOPに分ける。実行経路（pipeline・perception・safety・ui_recognition）への接続は#552で行う。閾値は既定値で、測定値ではない。[設計](design/issue-551-evidence-plan.md)。
## 2026-12-25 UIカスケードのカバレッジ対応（Issue #499）

- `UiDetectionPipeline.detect_batch()`の汎用検出の呼出し判定を、高信頼の既知要素が1件あれば省略する旧判定から、説明すべき領域（`required_rois`）・画面世代・説明済み外の輝度変化を見る判定へ変えた。`context`が無い時は汎用検出を呼ぶ（安全側）。判定理由`admission_reason`と画面指紋`fingerprint`を結果に追加した。既知ボタンの横に新規ダイアログがある場合の見逃しを、試験で再現・解消した。[設計](design/issue-499-coverage-cascade.md)。
- 実運用の`perception_stage.py`は`context`を渡さないため、#493の配線まで汎用検出は常に走る（fake条件で約150ms/フレームの増加）。省略の効果は実ゲーム画面で未確認。
## 2026-12-26 Tesseract の eng 言語データを確認する（Issue #1166）

- `language-ci.yml` と `windows-long-comparison.yml` の `choco install tesseract` 直後に `tools/ci/ensure_tesseract_eng.ps1` を追加した。eng が無ければ `choco install tesseract --force` を1回だけ行い、それでも無ければ throw する。設計は[issue-1166](design/issue-1166-tesseract-data.md)。

## 2026-12-25 非LLMを含む型付きcandidate Decision Providerの契約と境界検証（Issue #525）

- `decision_provider_contract`を追加した。Providerの能力（種類・入力・判断の種類・速さ・確率と確信度の対応）、要求（許可候補のみ・自由座標なし）、応答（`selected_action_id`を必須、確率・確信度・理由は任意）、境界の検証（候補外ID・古いsnapshot/turn・期限超過・確率の範囲と合計・未知キー）を、拒否コード付きで追加した。応答は既存の`ActionDecision`へ変換し、既存の`DecisionVerifier`を通す。
- 型は#447 v2・#522の`DecisionResult`と同じ名前（`selected_action_id`・`probability_by_action`）で揃えた。`ActionDecision`・`DecisionVerifier`・pipelineは変更していない。
- 試験は`tests/test_decision_provider_contract.py`の31件。実行経路（Pipeline・Perception・Safety）への配線は#526の範囲で未実装。
## 2026-12-25 Outcome由来の手法品質と校正不確実性の増分推定（Issue #540）

- Issue #540: 区分（手法・問題種別・game・scene・risk）ごとの手法品質を、代理指標と遅れて届く実結果から増分に推定する`method_quality`を追加。実結果は同じ`sample_id`の代理指標を置き換え、同じ相関IDの標本は1件として数える。品質・不確実性・件数・代理指標の偏り・自己申告信頼度の差は別欄で出し、自己申告だけでは品質は変わらない。区分数・区分内の標本数・保留・保存の各上限を持ち、追い出しと拒否は件数に残す。実行経路（pipeline・perception_stage・safety_guard）へは接続していない。区分の階層fallback、重みへの反映、Runtime・実プレイ検証は残件。[設計](design/issue-540-method-quality.md)
## 2026-12-25 SafetyGuardの拒否・許可をSession Journalへ相関付けた（Issue #502）

- `SafetyLog`に任意のSession Journal追記先を追加し、判定1件につき`safety.guard.decision`を1件追記する。`assessment_id`・`snapshot_id`は`safety_correlation_scope`でPipelineの実行呼出しの間だけ束縛する。Journal追記の失敗では判定を変えず、`journal_failures`で診断欠損を示す。`safety_guard.jsonl`の書式は変えない。[設計](design/issue-502-safety-journal.md)。
- 追加I/Oのp50/p95は一時Journalで`check()`を2000回測った1回の参考値。JSONLのみはp50 1.156ms・p95 8.635ms、Journal付きはp50 2.257ms・p95 4.917ms（Windows、ノイズが大きい）。受入条件の一部（Recorder/DecisionTrace側の関連付け、旧JSONLの移行）は未実施。

## 2026-12-28 手動マウス操作の検出に診断を追加（Issue #1192）

- CIのWindows E2Eが`手動のマウス操作を検出したためクリックを送信しませんでした。`で1回失敗した。同じ座標の移動は同じ実行内で成功しており、原因は未特定。
- 検出時の段階・期待位置・実測位置・送信直後の読み値・経過時間を、E2Eトレースのerrorイベント`input_diagnostics`に残す。検出の条件と許容幅は変えていない。[設計](design/issue-1192-manual-mouse-e2e.md)。

## 2026-12-28 ResourceRefの詳しい記述とLocal Handle storeの最初のスライス（Issue #448）

- `inference_resource.ResourceDescriptor`（kind・大きさ・SHA256・期限・扱い区分・ROI座標を上限つきで検査）と、メモリ上の`local_handle_store.LocalHandleStore`（件数と総量の上限、失効、解放、hash照合）を追加した。#522の`ResourceRef`とwire形式は変えていない。
- `remote_data_classes`はIMAGEを`raw_frame`、IMAGE_ROIを`cropped_image`へ対応させ、ほかは拒否する。Remote upload・Frame共有・実行経路への配線は未実装（#571・#572）。[設計](design/issue-448-resource-ref.md)

## 2026-12-28 外部Artifactの静的scannerと版つきscan reportを追加（Issue #272の最初のスライス）

- `artifact_scanner.scan_artifact`が、対象を展開してdiskへ書かず・実行せずに検査し、版1の`ScanReport`を返す。hash・sizeの不一致、license・provenanceの欠落、archiveのpath traversal・link・件数や展開sizeの超過・破損、実行fileは拒否する。未知の型・形式、圧縮container、入れ子archive、暗号化、任意code実行が可能な直列化形式は人の確認へ送る。判定は承認ではなく、自動昇格はしない。
- 受入manifest（#271）は未実装のため、scannerが最小の申告`ArtifactDeclaration`を受け取る。`artifact_quarantine`は変更していない。
- 試験は`tests/test_artifact_scanner.py`。approve/rejectへの接続と型ごとのschema adapterは未実装。[設計](design/issue-272-artifact-scanner.md)。
## 2026-12-28 Deferred Stop Policyの純粋な判定を追加（Issue #438）

- 版つき`StopIntent`（5種のmode・期限・fallback・発信元）と、境界イベントを受けて停止すべきかを返す純粋な`deferred_stop_policy.decide_stop`を追加した。Emergency・致命的な安全停止は最優先で即時停止し、友達の発言と発信元不明はREJECTで停止しない。期限は等号を含めて超過すると、fallbackに従う（STOP_NOWは停止、ASK_USERは停止せず確認待ち、KEEP_WAITING_BOUNDEDは延長期限まで継続）。実行経路（GameSessionController・run_control）へは接続していない。cancel/replace、profile既定値、boundaryとOutcomeの解決、配線、ASK_USERの確認UIは残件。[設計](design/issue-438-deferred-stop.md)

## 2026-12-28 比較の描画準備で起動scriptの配信を確認する

- `application.js`が要求されず起動しないページを、描画準備がreadyと判定していた。固定10本のscriptがHTTP 200で完了するまで`scripts_unserved`とする。失敗episodeでもブラウザのstderrとNetLogを残す。期限と合格条件は変えていない。ブラウザが要求を落とした理由は未確定。[設計](design/ci-preflight-ready-deadline.md)。
## 2026-12-28 版つき資源封筒とlease寿命を追加（Issue #570の最初のスライス）

- `resource_envelope.ResourceEnvelope`（schema_version 1）が、#448の`ResourceDescriptor`を版・lease_id・owner_idで包む。辞書の往復では未知の項目・null・版の不一致・bool版を拒否する。
- `ResourceEnvelopeTable`が、件数上限（既定64・硬上限1024）、TTL上限（1時間）、壁時計と単調時計の期限（等号を含む）で封筒を管理する。解放後・失効後・改変・別の表の封筒を拒否し、owner単位の解放とcloseを持つ。
- bytesは#448の`LocalHandleStore`に残し、#786の`ResourceLease`とは名前・責務を分けた。実行経路（#571・#572）への配線、resource・latencyの実測証拠、Method Fidelity Matrixは未実装。[設計](design/issue-570-resource-ref.md)
