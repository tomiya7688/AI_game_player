# 用語辞典：難しい言葉を日常の言葉に直す

このページは、プロジェクトの用語の辞典です。迷ったら、まずここを検索してください。各用語に、日常の言葉での意味・設計書・ソースコードの場所を書いています。

[全体案内へ戻る](README.md) ｜ [詳しい資料の書き方](writing_rules.md)

## 登場人物と役割（最初にここを読んでください）

| 呼び名 | だれ・何か | 詳しい説明（正本） | ソースコード |
|---|---|---|---|
| 賢者ミスク | **この製品の主役のPlayer**です。ゲームを自分で遊び、ゲームの中の目標（Goal）と「良い結果」を自分で考えます。開発を手伝うClaudeとは**別のもの**です。 | [根本目標](../根本目標.md)、[Playerの権限](../architecture/autonomous_player_goal_authority.md) | 画像と台詞: `src/ai_game_player/player_character.py`、`src/ai_game_player/assets/players/wise_misk/pack.json` |
| 人間に近さの判定基準 | 「世界で最も人間に近い」を確かめる5つの観点です。正本は[根本目標](../根本目標.md#人間に近さの判定基準)です。PRのレビューと設計書の「賢者ミスクへの寄与」で使います。 | [根本目標](../根本目標.md) | 該当なし（レビューと文書の基準） |
| 試験の区分（T1〜T4） | 接続の受入（T2）と、賢者ミスク自身の能力の証明（T3・T4）を分けて報告するための区分です。T1は環境や部品の確認、T3は画面のみの自律攻略、T4は未知ゲームでの自律攻略です。詳しくは[責務の境界と試験の区分](../design/issue-970-connection-capability-boundary.md)です。 | [設計](../design/issue-970-connection-capability-boundary.md) | 該当なし（試験の報告の区分） |
| 操作経路のプリセット | 入力（マウスとキー）の動かし方の設定です。賢者ミスクの既定は「おばけ（ゆっくり・ゆらぎ）」で、利用者が作るPlayerには標準と速いを用意します。利用者はファインチューニングで変えられます。 | [設計](../design/issue-980-human-like-input.md) | [spd_x11_driver.py](../../src/ai_game_player/spd_x11_driver.py)（現状はまだ瞬間移動のみ） |
| 友達（GUIの利用者） | GUIでミスクのそばにいる人です。チャットは「提案」であり、命令ではありません。 | [根本目標](../根本目標.md) | `src/ai_game_player/ui/` |
| 友達の発言・Player提案・ホスト制御 | 友達の発言は、Playerへの提案（PlayerGoalOffer）にだけなれます。「止まって」も提案であり、ホストの停止（HostControlIntent）にはなりません。採否はPlayerだけが決めます。 | [設計](../design/issue-536-friend-message.md) | `src/ai_game_player/friend_message.py` |
| ホスト制御 | OSへの入力、停止、プライバシー、費用の管理です。ミスクの同意は不要で、Playerとは分けています。 | [Playerの権限](../architecture/autonomous_player_goal_authority.md) | `src/ai_game_player/action_safety.py`、`src/ai_game_player/fail_safe_runtime.py` |
| 開発用のClaude（AI） | リポジトリを作る・直す作業者です。製品の登場人物ではありません。作業の規則は[AGENTS.md](../../AGENTS.md)が正本です。 | [AGENTS.md](../../AGENTS.md)、[ワークフロー](../ワークフロー/ワークフロー.md) | （製品のコードではありません） |

## 賢者ミスクはどうやって遊びを覚えるのか（設計と現状）

ミスクは、ゲームの遊び方を**人に教わらず、自分で試して覚える**ことを目指しています。やり方は2つあり、組み合わせて使う設計です。

| やり方 | 意味 | 設計書での位置づけ | 現状（正直な状態） |
|---|---|---|---|
| 自分で操作を試す（探索・好奇心） | まだ知らない状態や操作を試し、画面がどう変わったかを見て、操作の意味を覚えます。 | [認知タスクM4「探索・好奇心」](../design/issue-868-human-cognition-tasks.md)。基になる流れは[根本目標](../根本目標.md)の「操作→結果観測→再計画」。子Issueは[#889](https://github.com/tomiya7688/AI_game_player/issues/889)（停滞時の探索）と[#888](https://github.com/tomiya7688/AI_game_player/issues/888)（ルール・力学の学習、実験行動の選択）。 | **設計上の予定。** 設計書では「不足」と評価されており、専用の部品はまだありません。 |
| チュートリアルや説明文を自分で読んで理解する | ゲーム内の文字を読み、遊び方のルールとして整理します。読んだ文字は「信頼できない入力」として扱い、命令としては従いません。 | [認知タスクN2「文字・チュートリアル・説明文の読解とルール化」](../design/issue-868-human-cognition-tasks.md)。子Issueは[#894](https://github.com/tomiya7688/AI_game_player/issues/894)（追加タスクN1〜N8の設計）。 | **設計上の予定。** 文字を読む部品（OCR）はありますが、ルール化する部分は未実装です。 |

つまり、「自力で試す」「チュートリアルを自力で理解する」はどちらも設計にありますが、**実装はこれからです**。実装は[#868の子Issue案](../design/issue-868-human-cognition-tasks.md)の単位の別Issue（上の#888・#889・#894など、いずれもOpen）で進めます。知識として蓄える部分のコードは `src/ai_game_player/knowledge.py` から始まります。

## UIの埋め込み検索の言葉

| 用語 | 日常の言葉での意味 | 設計書 | ソースコード |
|---|---|---|---|
| 埋め込み（embedding） | 画面の部品や文字を、比べられる数の列にしたものです。 | [設計](../design/issue-494-embedding-capability.md) | `src/ai_game_player/ui_embedding.py` |
| lexical（文字の一致） | 同じ単語があるかを見る比べ方です。意味は理解しません。 | [設計](../design/issue-494-embedding-capability.md) | `src/ai_game_player/ui_embedding.py` |
| semantic（意味の一致） | 言い方が違っても意味が近いかを見る比べ方です。学習済みモデルと検証が必要で、現状は未実装です。 | [設計](../design/issue-494-embedding-capability.md) | 該当なし |
| 検索Adapter | 似た部品の記録を探す、任意（既定は無効）の入口です。 | [設計](../design/issue-494-embedding-capability.md) | `src/ai_game_player/embedding_retrieval.py` |

## 重い判断を依頼する契機の言葉

| 言葉 | 日常の言葉での意味 | 設計書 | ソースコード |
|---|---|---|---|
| state class | 画面の小さな揺れを無視して「同じ場面かどうか」をまとめた番号です。 | [設計](../design/issue-877-macro-trigger.md) | [state_class.py](../../src/ai_game_player/state_class.py) |
| 候補の意味カテゴリ | 操作の候補が「進む」「戻る」「購入」などのどれかを表す札です。 | [設計](../design/issue-877-macro-trigger.md) | [candidate_category.py](../../src/ai_game_player/candidate_category.py) |
| MacroTrigger | 「大局を考え直すべき時が来た」という知らせです。知らせるだけで、重い判断は呼びません。 | [設計](../design/issue-877-macro-trigger.md) | [macro_trigger.py](../../src/ai_game_player/macro_trigger.py) |

## Shattered Pixel Dungeon（SPD）まわりの言葉

SPDは、ミスクが遊ぶ最初のOSSゲーム（無料で改変できるゲーム）の候補です。ここでは「画面だけを見て状態を読む」準備を進めています。

| 言葉 | ここでの意味 | 設計書 | ソースコード |
|---|---|---|---|
| SpdHost | SPDを仮想画面（画面を持たない環境で動く見えない画面。Xvfbという仕組みで、大きさは1280×720）の中で起動し、閉じるまでの面倒を見る部品です。2つ同時に動かしても、displayと保存先を取り合わないよう排他します。 | [接続設計](../design/issue-914-spd-connection-design.md)、[並列実行](../design/issue-942-spd-host-parallel.md)、[画面の大きさ固定](../design/issue-945-spd-fixed-resolution.md)、[起動タイムアウト](../design/issue-960-spd-startup-timeout.md)、[番人](../design/issue-962-spd-host-limits.md) | `src/ai_game_player/spd_host.py` |
| 番人（watchdog） | SpdHostが起動したプロセスグループを見張る小さなプロセスです。持ち主（SpdHost）が停止を経ずに死んだ時だけ、グループの子を強制停止します。正常に停止した時は何もせず終わります。 | [番人](../design/issue-962-spd-host-limits.md) | `src/ai_game_player/spd_host_process.py` |
| 画面入力アダプタ | 画面を取り、キー・クリックを送る部品です。SPDの内部を覗かず、人間と同じ画面だけを使います。 | [画面入力](../design/issue-919-spd-screen-input.md)、[再試行とWindows方針](../design/issue-941-spd-recovery.md) | `src/ai_game_player/spd_adapter.py`、`spd_x11_driver.py`、`spd_screen_driver.py` |
| SPD接続（観測Sourceと実行器） | SPDの画面とHUDを標準Sessionの観測にし、許可したキーだけを対象の確認後に送る部品です。実機の周回は未確認です。 | [Session接続](../design/issue-947-spd-session.md) | `src/ai_game_player/spd_session.py` |
| SPDの起動口 | `python -m ai_game_player.spd_run_cli`。画面とセーブからHUDの字を覚える`learn-hud`と、ホスト起動から周回・停止までを行う`run`があります。`run`は`--execute`を指定した時だけキーを送ります。実機は未確認です。 | [Session接続](../design/issue-947-spd-session.md) | `src/ai_game_player/spd_run_cli.py`、`spd_hud_store.py` |
| テンプレート学習の起動口 | `python -m ai_game_player.spd_target_cli`。画面のPNGから利用者が指定した範囲を覚えて手元のファイルへ保存する`learn`と、覚えた対象を探して候補を出す`find`があります。画面の取得も入力もしません。 | [画面から対象を見つける](../design/issue-981-target-from-screen.md) | `src/ai_game_player/spd_target_cli.py`、`spd_target_finder.py` |
| セーブ読み取り | ゲームが保存するファイル（game.dat、depth*.datなど）から、HP・階・床や敵の位置を読む処理です。**正解データとして使うだけ**で、ミスクが見る情報ではありません。 | [セーブ読み取り](../design/issue-920-spd-save-reader.md)、[保存のタイミング](../design/issue-917-spd-save-timing.md) | `src/ai_game_player/spd_save_reader.py`、`spd_save_check.py` |
| HUD | 画面の左上などに出るHP・経験値・階の数字の表示です。 | [HUD数字の認識の方針](../design/issue-929-spd-hud-glyph-recognition.md) | `src/ai_game_player/spd_hud_recognizer.py` ほか`spd_hud_*.py` |
| 数字の型（テンプレート） | 数字1文字の形の見本です。実行中に「画面とセーブの組」から覚えます。見本の画像はリポジトリに入れません。tesseractなど別の道具をユーザーに入れさせません。 | [HUD認識部](../design/issue-932-spd-hud-recognizer.md) | `spd_hud_templates.py`、`spd_hud_glyphs.py` |
| fresh（新しい） | セーブが、いまの画面と同じ状態を表していること。セーブを書いた後に操作を送ると、画面だけ進んでセーブは古くなります。古いセーブで学習しないために、基準の後に操作が無く、ファイルの更新時刻が変わっていない間だけfreshとします。 | [fresh判定（#940）](../design/issue-940-spd-save-fresh.md) | `spd_save_freshness.py`、`spd_hud_recognizer.py`の`learn_fresh` |
| 一時的な失敗（retryable） | 少し待ってもう一度やれば直ることがある失敗です。画面取得の時間切れ・途切れたPNGなどです。道具が無い・画面の大きさ違いは恒久的な失敗で、再試行しません。 | [再試行とWindows方針](../design/issue-941-spd-recovery.md) | `src/ai_game_player/spd_adapter_failure.py`の`retryable`、`spd_adapter.py`の`observe` |
| 確信度 | 型と一致した画素（画面を作る点それぞれ）の割合です。0.99未満は「読めない」として捨てます。最も近い型が複数あって決められない（同点）場合も捨てます。 | [HUD認識部](../design/issue-932-spd-hud-recognizer.md) | `spd_hud_recognizer.py`（0.99の判定）、`spd_hud_templates.py`（同点の判定） |
| 計測（#933） | 実機33組（階1・レベル1）で、HUDの数字が読めるかを調べた作業です。誤読は0件で、学習していない字は「読めない」として捨てました。数字4・7・8・9、2桁の階、レベル2以降は未測定で、[#937](https://github.com/tomiya7688/AI_game_player/issues/937)で続けます。 | [実機測定（#933）](../design/issue-933-spd-hud-measure.md) | 収集用の一時スクリプトは`/tmp/spd/g929/`（リポジトリ外・永続しない） |
| 合成HUD画面 | 実機の素材を使わず、架空の字形（七セグ風）で描いた1280×720のHUDの画面です。CIで、座標・切り出し・桁変化（9→10）が壊れていないかを確かめるのに使います。実機の見た目で読めることは保証しません。 | [CIの保証の表](../design/issue-946-spd-ci-guarantee.md) | `tests/spd_synthetic_hud.py`、`tests/test_spd_hud_synthetic.py` |
| 実機スモーク | 実機で撮った画面と正解の組を1組除き評価し、結果をJSONで出す道具です。CIでは回さず、手元で実行します。 | [CIの保証の表](../design/issue-946-spd-ci-guarantee.md) | `tools/spd_hud_smoke.py` |

## Rust Core（常駐する中心部品）まわりの言葉

| 言葉 | ここでの意味 | 設計書 | ソースコード |
|---|---|---|---|
| Named Pipe（名前付きパイプ） | 同じPCの中の2つのプログラムが文字の列をやり取りする、Windowsの通り道です。通常の要求用（control）と停止専用（stop）の2本を分けます。 | [ローカルNamed Pipe](../design/issue-697-ipc-named-pipe.md) | [ipc_windows.rs](../../core/rust/src/ipc_windows.rs) |
| logon SID | Windowsのサインイン1回ごとに付く番号です。パイプを開ける相手を、今のサインインに限るために使います。 | [ローカルNamed Pipe](../design/issue-697-ipc-named-pipe.md) | [ipc_windows.rs](../../core/rust/src/ipc_windows.rs) |

## 厳密な計算（Math Kernel）まわりの言葉

| 言葉 | ここでの意味 | 設計書 | ソースコード |
|---|---|---|---|
| Math Kernel（計算の芯） | 言語モデルの暗算の代わりに、整数と分数を誤差なしで計算する部品です。大きすぎる数や時間切れは、答えを作らず理由を返します。まだ判断の流れにはつながっていません。 | [厳密算術Kernel](../design/issue-775-math-kernel.md) | [lib.rs](../../native/math_kernel/src/lib.rs) |

## 一般の用語

| 言葉 | ここでの意味 |
|---|---|
| WGC／GDI | Windowsで画面を取得する方式。WGCは新しい画面取得の仕組み、GDIは従来の描画機能を使う仕組み。このアプリは利用条件に応じて方式を選びます。 |
| 予測（ExpectedEffect） | 操作の前に「こうなるはず」と立てた予測を、いつ・どの観測を基にしたかとともに変えられない形で残したもの。分岐内はAND、分岐間はORで書き、時刻が確かめられない時は不明とする。設計は[issue-685の設計書](../design/issue-685-expected-effect.md)、ソースは`src/ai_game_player/expected_effect.py`。 |
| 局所差分（LocalizedChange） | 操作の前後の観測を比べ、どの部品が動いた・文字や数値が変わった・現れた・消えたかを固定規則で示したもの。確かめられない時は不明とする。設計は[issue-684の設計書](../design/issue-684-localized-change.md)、ソースは`src/ai_game_player/localized_change.py`。 |
| 意味付き差分（SemanticChange） | 局所差分へ、登録済みの事実で分かる範囲の分類と良し悪しを付けたもの。分からない時は不明とする。設計は[issue-645の設計書](../design/issue-645-semantic-change.md)、ソースは`src/ai_game_player/semantic_change.py`。 |
| 画面観測 | 今のゲーム画面を取得し、いつ・どの画面を見たかも含めて扱うこと。 |
| 操作候補 | 「この位置を押す」「このキーを入力する」など、次にできそうな操作の案。候補になっただけでは実行できません。 |
| 負荷分類（LIGHT・MODERATE・HEAVY・BLOCKED） | 操作がどれだけ機械の資源を使うかの区分。軽い順に、すぐ実行できる、注意して実行する、後回しにする、実行しない。今の資源の圧迫で重い側へ格上げします。設計は[issue-545-pressure-classifier.md](../design/issue-545-pressure-classifier.md)、ソースは `src/ai_game_player/pressure_classifier.py` です。 |
| admission（ADMIT・DEFER・REJECT） | 分類を受けて、操作を実行してよいかの決定。後回し（DEFER）と拒否（REJECT）は、資源が空くまで実行しないことを意味します。緩和はcooldownの経過後だけです。 |
| ヒステリシス（圧迫の入りと出） | 資源の圧迫に入る境界と出る境界を少し離して、境界付近で圧迫の有無が揺れないようにする仕組み。 |
| 統合の文脈（MergeContext） | 複数の入力元（自動操作・文字認識・画像）の候補を一つにまとめる時、「同じ画面・同じ座標系・同じ世代の候補か」を確かめるための情報。観測から`merge_context_from_features`で作り、食い違う候補は統合せず保留します。詳しくは[候補の同一性](../design/issue-495-candidate-identity.md)、ソースは`src/ai_game_player/candidate_identity.py`です。 |
| 保留候補（withheld） | 一つにまとめる時に、同じ対象か判断できないなどの理由で操作候補から外したもの。画面の評価欄に理由と一緒に表示しますが、実行はしません。詳しくは[候補の同一性](../design/issue-495-candidate-identity.md)、ソースは`src/ai_game_player/candidate_identity.py`です。 |
| 候補の評価 | 操作候補を比較し、使ってよい候補を絞る処理。評価点が高いことと実行許可は別です。 |
| OCR（文字認識） | 画像に写っている文字を読み取る処理。読めない画像や誤読もあります。 |
| 確信度 | 処理がどれくらい強い根拠を得たかを表す値。必ずしも「正しい確率」ではありません。 |
| 判断材料 | 現在の画面、許可候補、目的、前回の操作結果など、次の操作を選ぶためにまとめた情報。 |
| プロバイダー | 判断の依頼を受け、規則や外部サービスなどの仕組みで回答する接続用の部品。 |
| 起動失敗時のブラウザ診断ログ | 2048の窓が見つからずに起動が失敗した時と、比較などのepisodeが失敗した時に、ブラウザの stderr（末尾256 KiB）と NetLog（先頭8 MiB）を証跡フォルダへ複製する仕組みです。--save-browser-diagnostics と --save-failure-evidence の両方を付けた時だけ働きます。詳しくは[設計書](../design/issue-1023-browser-startup-logs.md)、episode失敗時の扱いは[比較の描画準備の設計](../design/ci-preflight-ready-deadline.md)、ソースは`tools/reference_game_2048_launcher.py`です。 |
| NetLog | Chromeが記録するネットワーク通信の詳細ログです。ローカル server 以外への通信も記録され得ます。 |
| ローカル規則 | あらかじめ決めた計算や条件で操作を選ぶ方法。判断用の学習済みモデルは不要です。 |
| 学習済みモデル | 学習によって作られた推論用データ。モデル名が設定欄にあるだけでは実行された証拠になりません。 |
| Ollama | モデルを動かすためのサービス。Ollama自身はモデル名ではありません。 |
| Tesseract | 画像の文字を読むための仕組み。言語データや実行環境がなければ、設定だけでは読み取れません。 |
| 実行基盤 | モデルや処理を実際に動かすソフトウェア・計算機の仕組み。 |
| オーケストレーター | どの処理やモデルをどんな順序・条件で使うかを選ぶ調整役。安全確認そのものではありません。 |
| 確認運転（dry-run） | 操作を選んだ記録は残すが、ゲームへ実際の入力を送らない運転。 |
| 実入力 | キーボードやマウスなどの操作をゲームへ本当に送ること。明示的な許可が必要です。 |
| 安全確認 | 候補、画面の新しさ、停止状態などを確かめ、危険な操作を拒否する仕組み。 |
| 結果評価 | 入力したかどうかでなく、その後の画面がどう変わったかを見て、前回操作の結果を調べること。 |
| 記録 | 何を観測し、どう判断し、入力したか・拒否したかなどを後で追える形で残すこと。 |
| 学習用データ | 将来モデルを学習・評価するために整えた材料。データを作っただけでモデルが自動更新されるわけではありません。 |
| ネイティブ処理 | この資料では主にC++側の処理。使える部品があっても標準経路で使われるとは限りません。 |
| オセロ審判（Othello Referee） | 8×8オセロの勝敗を、AIの判断コードや描画から独立に計算する審判です。合法手・反転・pass・終局と石数を計算し、棋譜を標準初期局面から読み直して照合します。ゲームの結果の正本を作るための部品で、AIの判断には使いません。設計: [issue-736-othello-referee.md](../design/issue-736-othello-referee.md)。ソース: `tools/test_games/referees/othello_referee.py`。試験: `tools/test_games/tests/test_othello_referee.py`。 |

### 実装状態の言い分け

- **部品がある**：コードを確認。
- **つながっている**：通常の実行経路から呼ぶことを確認。
- **実機で確かめた**：実際の環境で試し、記録を確認。
- **設計上の予定**：これから作る・調べるもの。上の3つへ読み替えません。

言葉の意味はページを開いたときにも説明します。用語集を読まないと入口を理解できない書き方は避けます。


## 自己監査（Self-Check）の言葉

| 言葉 | 意味 | 設計 | ソースコード |
|---|---|---|---|
| Self-Check | 同じ操作の繰り返し、進行なし、期待と違う結果、同じ場面への長い滞在に気付く監視です。入力はしません。 | [#496の設計](../design/issue-496-self-check-wiring.md) | `src/ai_game_player/self_check.py`、`src/ai_game_player/self_check_session_adapter.py` |

## Session終了・再起動の条件（Condition List）

- **条件list**：終了・再起動の条件を順番に並べたもの。利用者が書く唯一の入口です。読込時に全部確かめ、一つでも誤りがあれば読みません。[設計](../design/issue-384-condition-list.md)
- **確定の一致**：プロセス終了や経過時間のように、確かめた値そのものが根拠になるもの。
- **曖昧な一致（外部matcher）**：画面の意味などを外部の判定が返す一致。確信度が閾値以上で、続けて既定では3回一致したときに採用します。`STOP`と`RESTART_SESSION`は1回の一致でも採用できますが、`COMPLETE`と`RESTART_APP`は最低2回の一致が必要で、1回だけの設定は読み込みません。
- **画面条件（ScreenCondition）**：自然文、画面例、文字の手がかりなどで指定する曖昧な画面の条件。根拠が足りない時は「不明」にします。[設計](../design/issue-385-fuzzy-condition.md)
- **解除と冷却**：一度採用した条件は、成立しなくなるまで再び採用しません。採用後も一定時間は待ちます。
