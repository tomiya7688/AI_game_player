Spec-Status: RESEARCH
Depends-On: なし（関連: #126 利用方針、#96 検証に使えるゲームと利用許諾、#250 実ゲーム検証、#173 評価の接続先）
Decision-Gaps: 推奨した第1段階の候補を実際に採用するかは、後続の検証（#908・#910）とライセンスの一次確認（#909）の結果で決める。この資料は候補と根拠の整理であり、採用を決めない。
Parent: #905
Last-Checked: 2026-11-29

# Issue #905 OSSゲーム候補の調査（実際に遊ばせる候補）

## 要約

自作の簡易ゲームだけで評価関数・認識・判断を磨くと、自作ゲームの癖に合わせ込んでしまいます。実在のOSSゲームも遊ばせて、その偏りを減らします。この文書は、遊ばせる候補を実装前に比べるための調査表です。**調査だけを行い、ゲーム本体や外部コードはリポジトリへ取り込みません。**

- **推奨（第1段階）は2本です。**
  1. **ViZDoom**（Doom系のAI研究基盤）。公式のPython APIとGymnasiumラッパーがあり、画像と正解の状態（物体ラベル・深度など）を同時に取れ、同期ステップで時間を止められます。評価関数の生成・改善を、正解つきで試す場に向いています。
  2. **Shattered Pixel Dungeon**。ターン制で遅延の制約が無く、公式の外部制御APIが確認できない（画面と入力が基本）ため、このプロジェクトの本来の道筋（画面→状態→判断→操作）をそのまま試せます。
- 第2段階は **FreeOrion**（ターン制、Python AIを内蔵）と **SuperTuxKart**（`pystk2-gymnasium`で状態取得とステップ制御）です。
- **ほとんどの項目は一次確認が済んでいません。** 下の表の「未確認」は、公式のREADMEやライセンス文書で確認できなかったことを表します。実装前に、使う候補だけを一次確認し直す必要があります（後続Issueを参照）。
- ライセンスは、どの候補もリポジトリへ同梱せず、利用者側で取得する形を前提にします。

## 成果物

調査資料のみ（この文書）。コード・ゲーム本体・素材は変更も取り込みもしません。接続の実装は後続Issueで扱います。

## 利用者の操作

利用者の操作はありません。推奨した候補で進めてよいかの合意だけが必要です。

## 入出力

対象外です。この資料はコード・API・schema・エラーコードを追加も変更もしません。入力は公式のREADME・LICENSE・公式文書と検索結果、出力はこの文書の比較表と推奨です。

## 手順

1. 候補をゲームの種類で3つのグループに分け、並行して、公式のREADME・LICENSE・公式文書だけを出典に、6項目（入力手段、ライセンスと配布、動作環境、評価の作りやすさ、遅延要件、オンライン・チート対策）を調べる。
2. 確認できなかった項目は「未確認」、推測は「推測」と書き、出典の無い断定をしない。
3. 推奨する候補（ViZDoom、FreeOrion、SuperTuxKart）の要点は、別に検索して照合する。
4. 表にまとめ、第1段階の推奨と理由を、このプロジェクトの目的に照らして書く（調査者の判断として区別する）。
5. 実装前に確認が必要な項目は、後続Issueとして起票してリンクする。

## 現状調査

- 評価の接続先は、#173のEvaluation Runner（群ごとの採点、故障を母数に含める、同期の時間上限）と、#171のPromotion Gateです。ゲーム側の状態が機械的に取れるほど、症例へ接続しやすくなります。
- 利用方針は #126（Game Usage / Online / Anti-cheat）、検証に使えるゲームと利用許諾は #96、実ゲームでの検証は #250 で扱われています。この資料の調査結果は、それらの前提として使います。
- これまでの検証は自作の簡易ゲームが中心で、実在のOSSゲームを遊ばせる接続は、まだありません。

## 調査の方法と信頼度

- 公式サイト、GitHub/GitLabのREADME・LICENSE、公式の文書を調べた結果です。ゲームを実際に起動・接続した検証はしていません。
- 出典は文書末尾にまとめました。表の事実は、その出典のREADME等に書かれていた内容で、解釈や推測は「推測」と書きます。
- 一部のサイト（widelands.org、xonotic.org、vizdoom.farama.org、freedoom.github.io）は、この調査環境から接続できず確認できませんでした（下の出典のxonotic.orgは、検索結果上の記述だけで、本文は未確認です）。
- **最新版の版番号と日付は、年が確認できないものが多く、本文には載せません（出典URLに含まれるものを除く）。** 実装時に確認します。

## 候補の比較

### 入力手段と接続のしやすさ

| 候補 | 入力手段 | 状態を直接読めるか | 既存のAI研究環境 |
|---|---|---|---|
| ViZDoom（Doom系） | 公式のPython/C++ API、Gymnasiumラッパー、オフスクリーン描画（機能として記載） | 読める（物体ラベル、深度、アクター一覧、マップ形状ほか） | ViZDoom自体が研究基盤。保守は有志（READMEに「空き時間で維持」） |
| Shattered Pixel Dungeon | 画面と入力が基本。公式APIは未確認 | 未確認（GPL-3.0のJavaソースなので、改造すれば読める可能性（推測・未検証）） | 未確認 |
| FreeOrion | AIがPythonで内蔵され、差し替え可能。外部制御APIは未確認 | AI APIで内部状態を扱える可能性（推測・未検証） | 未確認 |
| SuperTuxKart | PySTK2とGymnasium環境（`pystk2-gymnasium`）。画像情報は無く状態中心 | 読める（コース上の位置など） | PySTK2は有志の研究用ラッパー。アルファ版（PyPIの記載）で保守は不透明 |
| Widelands | Luaスクリプト（`--script`）とAI試験用の速度調整（`--auto_speed`）。外部制御は未確認 | Lua経由の詳細は未確認 | 未確認 |
| Minetest / Luanti | サーバ側のLua mod（公式）。RL環境はCraftium（Gymnasium/PettingZoo） | 読める（サーバ側Lua） | Craftiumは「開発初期」と明記。保守は未確認 |
| Teeworlds | 公式APIは無い。第三者のbotライブラリ・実験的な環境のみ | プロトコルから取れる可能性（推測）。公式文書は未確認 | 成熟した環境は確認できず |
| Xonotic | 内蔵bot、QuakeCによる改造。外部制御は未確認 | 未確認 | 未確認 |
| Doom系エンジン + Freedoom | エンジン単体の公式APIは未確認（ViZDoom経由が現実的） | ViZDoom経由 | ViZDoom |
| ioquake3 / Quakespasm | エージェント用APIの記載なし。ioquake3はヘッドレスのサーバとbotあり | 未確認 | 未確認 |
| NetHack（NLE） | Gymnasium API。端末文字の状態 | 読める | NLEそのもの。元リポジトリはアーカイブ済みで現行は別リポジトリとの調査報告（未検証） |

### ライセンスと配布

| 候補 | コード | 素材・データ | 同梱・配布の注意 |
|---|---|---|---|
| ViZDoom | MIT（ZDoom部分は複数ライセンス） | 既定はFreedoom。Doomの原データは配布不可（ViZDoomのREADME記載） | `pip install vizdoom`（READMEの記載。実際の導入は未検証）。Doom原データは利用者側で用意 |
| Shattered Pixel Dungeon | GPL-3.0（`LICENSE.txt`がGPL v3の全文。確認済み） | 画像・音声の別ライセンスは、READMEとLICENSE.txtに記載が見つからず**未確認** | GPLの条件。同梱せず利用者が取得 |
| FreeOrion | GPL v2 | CC-BY-SA-3.0（スクリプトはGPL v2とCC-BY-SA-3.0の両方。調査報告・未検証） | 同梱せず利用者が取得 |
| SuperTuxKart | GPL | `data/licenses`に別記（未確認） | PySTK2もGPL |
| Widelands | GPL v2+ | 一部はCreative Commons（フォルダごと） | 貢献ではAI生成物を受け付けない方針との調査報告（未検証。貢献する場合のみ関係） |
| Minetest / Luanti | LGPL-2.1以上（`LICENSE.txt`のコード節。確認済み） | テクスチャ・音声はCC BY-SA 3.0（一部はApache 2、CC BY-SA 4.0）。`LICENSE.txt`冒頭に明記（確認済み） | CraftiumのREADMEと`LICENSE.txt`（`mikelma/craftium`のmain）は、確認した時点でLuanti本家と同じ内容で、「コードはMIT」の記載は**見つからなかった**（Issue #905の時点の食い違いは再現せず）。Craftium独自部分（PythonのラッパーなどLuanti以外）のライセンスは**未確認** |
| Teeworlds | zlib風の独自ライセンス（`license.txt`、Magnus Auvinen。無保証・改変と再配布は自由・出所の偽りと改変表示の義務・表示の保持）。確認済み | `data`・`datasrc`はCC-BY-SA 3.0（フォントは別ライセンス）。確認済み | `src/engine/external`の同梱ライブラリは各自のライセンス。同梱せず利用者が取得 |
| Xonotic | `COPYING`によると、公式リリースとTeam Xonotic所有ブランチのソースは**GPL v3以上**、エンジンDarkPlacesは**GPL v2以上**（`qcsrc/`の一部は別ライセンス）。確認済み | dataの画像・音声・マップについて、`COPYING`は「ソースファイル」と書くのみで、素材の扱いを明記していない。`xonotic-data.pk3dir`のトップには`COPYING`・`LICENSE`・`README.md`が見つからない（取得は404）ため、**未確認** | 同梱せず利用者が取得。素材ごとのライセンスは、使う前に個別に確認する |
| Freedoom（Doom系の無料データ） | BSD 3条項に相当 | 同左（著作権表示の保持が条件） | エンジンと別配布。WADを置いて使う |
| Chocolate Doom | GPL-2.0（#905時点の記述。今回は未確認） | — | — |
| GZDoom | GPL v3（`LICENSE`がGPL v3の全文。確認済み。同梱の外部コードが別ライセンスかは未確認） | — | GPLの条件。同梱せず利用者が取得 |
| ioquake3 | GPL v2（`COPYING.txt`がGPL v2の全文。確認済み） | READMEに「ソースはGPLv2、ゲームデータはGPLではない。Quake 3 Arenaは購入が必要」と明記（確認済み）。READMEには、独自のゲームを作る場合の案内（「Creating standalone games」）がある。無料で配布できる代替データの有無は**未確認** | 実用上、データの入手が難所 |
| Quakespasm | GPL v2（コンソール背景のみCC BY 3.0。#905時点の記述） | Quakeのデータが別途必要（#905時点の記述。今回は**未確認**）。公式READMEは、想定したURL（`sezero/quakespasm`の`Quakespasm/Quakespasm.txt`など）が404で、今回**未確認** | 同上 |
| NLE | **NetHack General Public License**（`heiner/nle`の`LICENSE`は、NetHack 3.7の`dat/license`と全文が一致。確認済み）。GPLとは別のライセンス | — | 同梱せず利用者が取得。現行の管理リポジトリ・アーカイブ状態は、今回リポジトリのメタデータを取得できず**未確認** |

### 動作環境・評価・遅延・オンライン

| 候補 | 動作環境（確認できた範囲） | 評価の作りやすさ | 遅延の要件 | オンライン・チート |
|---|---|---|---|---|
| ViZDoom | Linux・macOS・Windows。wheelはPython 3.11以上。GPU要否は未確認。ヘッドレスの具体手順は未確認 | シナリオで報酬を定義できる。シードの設定方法は未確認 | **同期ステップで時間を止められる**（READMEは単一スレッドで最大約7000ステップ/秒）。非同期は時間倍率に対応 | ローカル実行が前提。自動プレイの規約は未確認 |
| Shattered Pixel Dungeon | Android/iOS/デスクトップ。CI実行可否は未確認 | 勝敗・スコアの機械可読性は未確認（統計画面とセーブデータはあるが形式は未確認） | **ターン制で待てる**。ポーズ・加速の公式機能は未確認 | 単独・オフライン |
| FreeOrion | Windows・macOS・Linux。OpenGL 2.1と1280x800以上。サーバ専用・ヘッドレスの詳細は未確認 | セーブとログ依存（形式は未確認） | ターン制で待てる | 単独（対AI）可能。マルチプレイもある |
| SuperTuxKart | OpenGL 3.3以上が必要。ヘッドレスは本家では未記載 | 順位・ラップ・完走が明確（PySTK2で取得） | リアルタイム。PySTK2はステップ制御的。加速の可否は未確認 | 単独・ローカルサーバ可 |
| Widelands | Linux・Windows・macOS。ヘッドレスは確認できず | 統計の機械可読性は未確認。`--replay`でリプレイ再生 | リアルタイム戦略。`--auto_speed`あり | 単独（対AI）可能。`--enable_development_testing_tools`でチートモード |
| Minetest / Luanti | Linux・Windows・macOS・Android。Dockerサーバ手順あり | 目標はmod次第（Craftiumは報酬をLuaで定義） | リアルタイム。Craftiumは遅いエージェント向けに同期（ステップ制御）を持つ | ローカル可。公開サーバの規則は未確認 |
| Teeworlds | CMakeでヘッドレスサーバをビルド可 | スコアボード・ログあり（詳細未確認）。TDM/CTFは勝敗が明確 | 高頻度入力のリアルタイム2D。加速・ステップは未確認 | ローカルサーバ可。公開サーバのbot規則は未確認 |
| Xonotic | OS一覧は未確認 | スコアは明確。機械可読な出力は未確認 | 高速FPS。低遅延・高頻度入力が必須 | ローカルbot戦可。古いバージョンは公開サーバ不可との公式記述（調査報告・未検証） |
| NLE | macOS・Ubuntu・Docker。Python 3.10以上、cmake 3.28以上 | 複数タスクと報酬あり。シード設定は未確認 | ステップ制 | ローカル実行 |
| Doom系エンジン + Freedoom（Chocolate Doom、GZDoomなど） | 可搬性を目標とする。対応OS一覧・要件は未確認 | 公式の報酬APIは未確認（ViZDoomで補う想定） | 未確認 | Freedoomをデータに使えばオフラインで完結 |
| ioquake3 | Linux・Windows・macOS・Emscripten（Web）。ヘッドレスのサーバ（ioq3ded）とbotあり | 機械可読の報酬は標準では未確認 | 未確認 | botとのオフライン対戦は可能。自動プレイの規約は未確認 |
| Quakespasm | Linux/Unix・Windows・macOS（ほかに移植の言及あり）。要件の詳細は未確認 | 未確認 | 未確認 | 未確認 |

## 推奨と理由（調査者の判断）

調査結果から、このプロジェクトの目的（画面から状態を読み、判断し、評価関数を自分で作って改善する）に照らして選びました。これは事実ではなく判断です。

1. **ViZDoom（最初に試す）**: 状態の正解（物体ラベル・深度）と画像を同時に取れるので、認識の正しさと評価関数の効果を、正解つきで測れます。同期ステップで時間を止められるため、現在の同期Timeout制限（#173のEvaluation Runnerは、1症例の採点に時間の上限があり、超えたものを故障に数える）とも相性が良く、`pip`で入り、Freedoomで素材の配布問題も避けられます。主な懸念は、ヘッドレス手順とシードの設定方法が未確認なことと、保守が有志であることです。同期ステップで止まるのは**ゲーム内時間**であり、採点処理の経過時間ではありません。#173の時間上限は、採点の呼び出しが戻ったあとに超過を判定する仕組みで、強制停止ではないため、止まらない呼び出しは待ち続けます。強制停止には、別のworkerまたはprocessが必要です。
2. **Shattered Pixel Dungeon（画面のみの道筋の確認）**: 公式のAPIが確認できないので、画面→状態→判断→操作のうち、画面から状態を作る部分を本番と同じ条件で試せます。ターン制のため遅延の制約も緩いです。主な懸念は、勝敗・進行度が機械的に取りにくく、評価の作りが難しいことです。
3. **第2段階**: FreeOrion（ターン制で、長期の目標管理を試せる）と、SuperTuxKart（状態取得が確実。ただし画像が無く、認識の評価には向かない）。
4. **今は見送る・参考にとどめる**: Widelands（外部制御・ヘッドレスが確認できない）、NLE（Gymnasiumで接続しやすい端末ゲームだが、ライセンスはNetHack General Public Licenseと確認したが（#909）、画面の認識の評価にはならないため、参考）、Doom系エンジン単体（ViZDoom経由で使うので単独では扱わない）、Teeworlds・Xonotic・ioquake3（成熟したAPIが無く、低遅延を要し、Xonotic dataの素材やQuakeのデータの確認も要る）、Minetest/Luanti（Craftiumが開発初期で、Craftium独自部分のライセンスも未確認）。

## ライセンスの一次確認の結果（#909）

各リポジトリの公式`LICENSE`・`COPYING`・READMEの本文を、2026-11-29に取得して確認しました（リポジトリのメタデータ=アーカイブ状態などは取得できず、未確認です）。取得元は次のraw URL（既定ブランチの先頭。コミットSHAは記録していません）です。

- Xonotic: `https://gitlab.com/xonotic/xonotic/-/raw/master/COPYING`
- Luanti: `https://raw.githubusercontent.com/luanti-org/luanti/master/LICENSE.txt`、`README.md`
- Craftium: `https://raw.githubusercontent.com/mikelma/craftium/main/LICENSE.txt`、`README.md`
- NLE: `https://raw.githubusercontent.com/heiner/nle/main/LICENSE`（NetHack: `https://raw.githubusercontent.com/NetHack/NetHack/NetHack-3.7/dat/license`と比較して全文一致）
- GZDoom: `https://raw.githubusercontent.com/ZDoom/gzdoom/master/LICENSE`
- Shattered Pixel Dungeon: `https://raw.githubusercontent.com/00-Evan/shattered-pixel-dungeon/master/LICENSE.txt`、`README.md`
- Teeworlds: `https://raw.githubusercontent.com/teeworlds/teeworlds/master/license.txt`
- ioquake3: `https://raw.githubusercontent.com/ioquake/ioq3/main/README.md`、`COPYING.txt`本資料は法的な助言ではなく、結論を出していません。

同梱・再配布と、利用者側で取得する形にしたときの注意:

- **同梱しない方針は全候補で共通**: リポジトリへは取り込まず、利用者が公式の配布元から取得する。
- **GPL系（Shattered Pixel Dungeon、GZDoom、Xonotic、ioquake3、Quakespasm）**: 改変・再配布をする場合に条件が働く。利用者が取得して使う形が、再配布にあたるかどうかは、下の論点1に残す。
- **NLE（NetHack General Public License）**: GPLとは別の独自ライセンスで、条件はNetHack本体に準じる。組み込む形（Pythonのimport）にする場合は、条件を確認する。
- **Teeworlds（zlib風 + データはCC-BY-SA 3.0）**: コードの条件は緩い。データはCC-BY-SA 3.0。改変して配る場合の条件は、論点3に残す。
- **Luanti / Craftium（LGPL-2.1以上、素材はCC BY-SA 3.0）**: Craftium独自部分のライセンスが未確認。
- **ioquake3・Quakespasm**: エンジンだけではゲームにならず、Quakeのデータの入手が別途要る。

法的な判断が必要な論点（結論は出さない）:

1. GPLのプログラムを外部processとして動かし、画面やAPI経由で操作するだけの場合に、こちらのコードへGPLが及ぶか。
2. ViZDoomなどのライブラリとして`import`する形にした場合の、ライセンスの組み合わせ（ViZDoomはMIT、ZDoom由来部分は複数ライセンス）。
3. CC-BY-SA 3.0の素材を、学習・評価のために画面として取り込み、結果を公開するときの表示と同条件配布の範囲。
4. Doom・Quakeの原データを、利用者が合法に入手した前提で使う場合の、リポジトリ側の注意書きの範囲。

## 未確認項目と後続

- 一次確認が必要な事項は、後続Issueで扱います（下の表）。実装に進む前に、使う候補だけを確認します。
- 関連: #126（Game Usage / Online / Anti-cheat）。対戦型を使う場合は、利用方針との整合を先に確認します。

| 後続Issue | 内容 |
|---|---|
| [#908](https://github.com/tomiya7688/AI_game_player/issues/908) | ViZDoomの接続可否の検証（ヘッドレス、シード、Python 3.11+のwheel、同期ステップの実測） |
| [#909](https://github.com/tomiya7688/AI_game_player/issues/909) | 未確認ライセンスの一次確認（Xonotic data、Craftiumと本家の表記の食い違い、NLE、GZDoom、Shattered Pixel Dungeonの素材、Teeworlds、ioquake3/Quakeのデータの入手） |
| [#910](https://github.com/tomiya7688/AI_game_player/issues/910) | Shattered Pixel Dungeonの画面のみ接続の調査（勝敗・進行度を画面から取る方法、起動・終了の自動化） |

## テスト

対象外です（文書のみの変更で、コードがありません）。代わりに、表の事実は出典（下記）に基づき、確認できなかった項目は「未確認」、推測は「推測」と書くことで、検証できる形にしています。実機での接続検証は、後続Issue（#908・#910）の範囲です。

## 代替案と不採用理由

- **全候補を先に一次確認してから推奨する**: 不採用。時間がかかり、推奨の見直しも遅くなる。まず公開情報で絞り、使う候補だけを後続Issueで一次確認する。
- **最初から複数のゲームの接続を実装する**: 不採用。ライセンスと接続方法が未確認で、手戻りが大きい。第1段階は2本に絞る。
- **自作の簡易ゲームだけを続ける**: 不採用。自作ゲームの癖に合わせ込んでしまい、汎用性を確かめられない（オーナー提案の動機）。

## 範囲外・残件

- 範囲外: ゲーム本体・素材・外部コードの取り込み、接続の実装、実機での検証、法的な判断（GPLの伝播範囲など）。
- 残件は、上の「未確認項目と後続」の #908・#909・#910 です。

## 完了条件

- 完了条件（#905）: 6項目の比較表、第1段階の推奨と理由、後続Issueへのリンク、外部コード・素材を取り込まないこと。いずれもこの文書で満たしています。実機での接続検証は後続Issue（#908・#910）の範囲です。

## 出典

- ViZDoom: https://github.com/Farama-Foundation/ViZDoom
- Freedoom: https://github.com/freedoom/freedoom 、https://raw.githubusercontent.com/freedoom/freedoom/master/COPYING.adoc
- Chocolate Doom: https://github.com/chocolate-doom/chocolate-doom
- ioquake3: https://github.com/ioquake/ioq3
- Quakespasm: https://github.com/sezero/quakespasm
- Shattered Pixel Dungeon: https://github.com/00-Evan/shattered-pixel-dungeon
- FreeOrion: https://github.com/freeorion/freeorion 、https://github.com/freeorion/freeorion/blob/master/BUILD.md
- Widelands: https://github.com/widelands/widelands
- Luanti: https://github.com/luanti-org/luanti
- Craftium: https://github.com/mikelma/craftium 、https://craftium.readthedocs.io/
- Teeworlds: https://github.com/teeworlds/teeworlds
- Xonotic: https://gitlab.com/xonotic/xonotic 、https://www.xonotic.org/posts/2023/xonotic-0-8-6-release（接続できず、検索結果上の記述のみ）
- SuperTuxKart: https://github.com/supertuxkart/stk-code
- PySTK2: https://github.com/bpiwowar/pystk2 、https://github.com/bpiwowar/pystk2-gymnasium
- NLE: https://github.com/heiner/nle
