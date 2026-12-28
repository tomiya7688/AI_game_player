# 動作と配置の見取り図：詳しく読む入口

[リポジトリのREADMEへ戻る](../../README.md)

このフォルダーには、開発者向けの実装配置資料があります。ここでは**「ゲームをどう操作するか」**と**「どの部品がどこで動くか」**を、別の図で説明します。初めて読む人は[全体案内](../guide/README.md)から進んでください。

| 知りたいこと | 読む順番 |
|---|---|
| 恒久GUIと常駐Coreの選定、現在との移行差分 | [Qt6 Widgets / Rust Coreの決定と未実装gate](qt_rust_migration.md) |
| Player・友達（GUI発言）・ホストの権限分離とGoal発見 | [自律Playerと権限分離](autonomous_player_goal_authority.md)・[根本目標](../根本目標.md) |
| 人間のゲームプレイ中の認知タスクと、タスク別のモデル・手法、評価関数の生成・改善 | [Issue #868 設計](../design/issue-868-human-cognition-tasks.md) |
| スキルの保存と再利用、操作列の蒸留（設計のみ、#890） | [Issue #890 設計](../design/issue-890-skill-reuse.md) |
| 判断・操作の層構造とモデル運用・学習・知識増築・データ圧縮の統合設計（責務境界と所有者） | [Issue #866 統合設計](../design/issue-866-decision-architecture.md) |
| コードと文書を全探索せずに探す（モジュール目次・責務表・依存図、文書目次、手書き図の下書き材料） | [Issue #895 設計](../design/issue-895-reading-indexes.md)・[モジュール目次](../../generated/module_index.md)・[文書目次](../../generated/doc_index.md) |
| 重い判断機の非同期化、判断・操作の層分離と判断機の名簿、LLMを呼ぶ条件（MacroTrigger） | [Issue #864 設計](../design/issue-864-macro-trigger.md) |
| UnixでWindows版と同じ完了チェックを実行する | [完了チェックの設計](../design/finish-task-shell.md) |
| 新しい画面から次の操作までの順番 | [一回の判断と実行の流れ](flow_for_readers.md) |
| UI・Python・Windows・任意サービスの役割 | [部品と実行場所](runtime_map_for_readers.md) |
| PythonとC++の分け方を開発者として考える | [既存Runtime Architecture](runtime_layers.md)・[Native境界](native_runtime_boundary.md) |
| Native C/C++の危険API検出・clang-tidy・sanitizerの検査範囲 | [Native C++ Security Profile](native_security_profile.md) |
| 機械的な呼出し一覧 | [既存のシーケンス図](../sequence_diagram.mmd)・[クラス図](../class_diagram.mmd) |
| ゲーム固有の操作の検証 | [判断パイプライン機能説明書](../判断パイプライン機能説明書.md)・[操作実行機能説明書](../操作実行機能説明書.md) |
| Windows実ゲームでCycling・Baseline・Plannerを各600秒同条件で比較する長枠Runner・集計・統計 | [Windows長枠比較](windows_long_comparison.md) |
| 状態仮説と未知質量・仮想遷移の境界 | [BeliefSnapshot](belief_snapshot.md)・[予測とBayes更新](belief_update.md)・[仮想遷移](transition_simulation.md)・[bounded探索Core](expectimax_planning.md) |
| Native WGCのC ABIの寿命契約とclose競合 | [Issue #652 設計](../design/issue-652-wgc-release-race.md) |
| 操作と状態遷移の規則の仮説化と反証 | [力学仮説（#783）](../design/issue-783-rule-hypotheses.md) |
| 操作中の軽量知識更新・Mode・証拠の条件 | [Light Adaptationの本番接続と限界](light_adaptation.md)・[Mode/Phase契約](runtime_modes.md) |
| 汎用6軸の値・欠損・候補予測と実操作の区別 | [Runtime Evaluation](runtime_evaluation.md) |
| Hook・MODへ渡すstage間データの版付き契約 | [StageEnvelope v1](stage_envelope.md) |
| stage境界でHookを実行する順序・予算・失敗時方針 | [Processing Hook Runtime](hook_runtime.md) |
| Pluginが使うHook接続点・mode・payload契約の宣言とdeny-by-defaultの判定 | [Plugin Capability Manifest v1](plugin_capability_manifest.md) |
| Session内resource（Frame/GPU cache/capture等）のlease・解放順序・pressure eviction | [Runtime Resource Lifecycle](runtime_resource_lifecycle.md) |
| 長時間Sessionで資源量が増え続けないことの判定（傾き・回収・反復baseline・unsupported扱い） | [Resource Stability Gate](resource_stability_gate.md) |
| Session終了・再起動の条件（順序付きlist、評価のみ。接続は未実施） | [Condition List Core](../design/issue-384-condition-list.md) |
| 曖昧な画面条件の3値判定（軽量な根拠の統合。意味判定と接続は未実施） | [Fuzzy Screen Condition Matcher](../design/issue-385-fuzzy-condition.md) |
| 画面・OCR・Trace等のdata classと保存・送信の1.0既定 | [Privacy Data Inventory](privacy_data_inventory.md) |
| 候補統合で、同一IDでも別対象を統合せず理由付きで保留する条件 | [候補の同一性ガード](../design/issue-495-candidate-identity.md) |
| 賢者ミスクが経験から自分で賢くなる全体設計・方針適合の評価・追加手法（設計、#800） | [自己成長ループ](self_improvement_loop.md) |
| 評価関数・計算・探索器の自己生成（設計、#769） | [自己進化Reasoner](self_evolving_reasoner.md) |
| 編集・学習できる汎用Goalと評価関数（設計、#760） | [汎用評価v2](generic_evaluation_v2.md) |
| 操作結果の解釈と次の判断・学習への受け渡し（設計、#643） | [結果解釈](outcome_interpretation.md) |
| 手法の信頼性・コストと追加計算の配分（設計、#406・#409） | [適応計算と信頼性](adaptive_compute_reliability.md) |
| 実力の測り方とオセロ・将棋の最低実力Gate（設計、#714・#735） | [能力ベンチマーク](gameplay_capability_benchmark.md) |

**統合確認：** 2026-11-01、feature `77a8995e92c59c2fe3610840dfbe7438297ba44e` とmainの資料7件を照合しました。初版の確認基準と現在の接続状態を区別し、実ゲームの効果は証拠がある範囲だけ記します。 初版は2026-10-31のmain `4d8ae6f`を基準にしました。モデル稼働・Windows操作・プレイ改善は資料作成や図の存在だけでは確認できません。

## これらの図に共通する約束

- **実線の矢印：** 確認した基本のつながり。**点線：** 利用条件がある経路、または将来の設計。後者は図の説明で必ず区別します。
- 箱にはクラス名より先に、日本語で「何をする部分か」を書きます。
- 「部品が存在する」「通常の実行経路へ接続」「実機で確認済み」は異なる状態です。
- モデルが選んだ操作を直接ゲームに送る経路は描きません。回答の検証と安全確認が必要です。
- 実行受領記録と操作後の明示観測から結果を評価します。未送信・確認運転を実操作結果へ混ぜない契約は[一回の流れ](flow_for_readers.md)に記します。
- 記録しただけで「学習して強くなった」「モデルが更新された」とは書きません。

詳細なモデル名・版の調査と台帳は [#609](https://github.com/tomiya7688/AI_game_player/issues/609)、処理選択の設計は [#611](https://github.com/tomiya7688/AI_game_player/issues/611)、図とリンクの継続検査は [#614](https://github.com/tomiya7688/AI_game_player/issues/614) に分けます。

この二つの図は人が理解するための説明図です。[自動生成のシーケンス図](../sequence_diagram.mmd)とは目的が違います。自動生成図は呼出し名を追う入口ですが、仕様の意味や安全性が正しいことを自動で証明するものではありません。

## 既存ゲームへの接続の調査と設計（Shattered Pixel Dungeon）

自作の簡単なゲームに加えて、公開されている既存ゲームを評価対象にするための調査・設計・実機検証の文書です。画面は評価の対象で、セーブの記録は読み取り専用の正解として使います。

- [候補ゲームの調査（#905）](../design/issue-905-oss-game-candidates.md)、[ViZDoomの実現性（#908）](../design/issue-908-vizdoom-feasibility.md)
- [画面のみでの実機検証（#910）](../design/issue-910-spd-screen-only-feasibility.md)、[接続の設計（#914）](../design/issue-914-spd-connection-design.md)
- [セーブの書き出しタイミング（#917）](../design/issue-917-spd-save-timing.md)、[死亡の記録（#923）](../design/issue-923-spd-death-record.md)
- [画面取得と入力のAdapter（#919）](../design/issue-919-spd-screen-input.md)
- [SPD部品の標準Sessionへの接続（#947）](../design/issue-947-spd-session.md)
- [SpdHostの並列実行安全性と停止失敗の記録（#942）](../design/issue-942-spd-host-parallel.md)
- [SPDの画面の大きさを1280×720に固定する（#945）](../design/issue-945-spd-fixed-resolution.md)
- [SpdHostの既知の限界（番人・グループの確認・ロックの場所）（#962）](../design/issue-962-spd-host-limits.md)
- [SpdHostの起動タイムアウトを初回ビルドと分ける（#960）](../design/issue-960-spd-startup-timeout.md)
- [SPDのCIが保証すること・しないこと、合成HUD画面の試験（#946）](../design/issue-946-spd-ci-guarantee.md)
- [セーブの読み取りと照合（#920）](../design/issue-920-spd-save-reader.md)
- [画面からの値の認識の調査（#921）](../design/issue-921-spd-screen-recognition.md)
- [HUD数字のグリフ照合の調査（#929）](../design/issue-929-spd-hud-glyph-recognition.md)
- [HUD数字の認識部（#932）](../design/issue-932-spd-hud-recognizer.md)
- [HUD認識の実機測定・第2回（#933）](../design/issue-933-spd-hud-measure.md)
- [SPDのセーブのfresh判定規則（#940）](../design/issue-940-spd-save-fresh.md)
- [SPDの画面取得の再試行と失敗分類、Windows方針（#941）](../design/issue-941-spd-recovery.md)

## 厳密な計算の部品

- [純Rustの厳密算術Kernel `math.compute/v1`（#775）](../design/issue-775-math-kernel.md)。整数・有理数と組合せを上限つきで計算します。判断の流れへの接続は #777 / #781 です。
