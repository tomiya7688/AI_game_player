Spec-Status: RESEARCH
Depends-On: なし（関連: #905 親の調査、#250 実ゲーム検証、#173 評価の接続先、#909 ライセンス）
Decision-Gaps: 決定的な再現に使うシード指定の方法（INDEV版で起動するか、VICTORYバッジを得るか）と、勝敗・進行度を画面から取るかセーブから取るかの分担は、接続を実装するIssueで決める。この資料は方法の調査であり、採用を決めない。
Parent: #910
Last-Checked: 2026-11-29

# Issue #910 Shattered Pixel Dungeon へ画面のみで接続する方法の調査

## 要約

Shattered Pixel Dungeon（以下SPD）v4.0.3 を、ディスプレイ無しのLinux上でビルドして起動し、画面の取得と入力の自動化を実機で確かめました。

- **ヘッドレスで動く**: Xvfb上でOpenGLのエラー無しに起動し、タイトル画面から1階まで進みました。画面は`import -window root`で約0.1秒で取れます。
- **入力は自動化できる**: X の XTEST 拡張（Pythonの`python-xlib`）で、マウスクリックを送れました。ゲーム側の改造は要りません。
- **シード指定は条件つき**: ゲーム内のカスタムシードは、コード上は**勝利バッジ（VICTORY）が無いと使えず**（バッジを得る経路は試していません）、設定ファイルに書いても、ヒーロー選択画面を開くたびに空にされます。公式の`:desktop:debug`タスク（バージョンに`INDEV`が付く）で起動すると使え、`ABC-DEF-GHI`が期待どおりのシード（8687205886）になりました。
- **同じシードで地形と敵の配置が一致**: 1階を2回だけ生成した結果で、地形（map）が一致し、敵の種類と位置も一致しました。アイテムの置き場所は1か所違い、全体が完全に一致するかは**未確認**です。
- **進行度はセーブから読める**: セーブ（`game.dat`）はgzip圧縮のJSONで、シード・階層・HP・レベル・スコア・持ち物が読めます。状態の正解の候補になります。勝敗（死亡・勝利の記録）と、書き出しのタイミングは未確認です。
- **ビルドの前提**: Gradleの依存取得に`dl.google.com`と`repo.maven.apache.org`が要り、後者は断続的に429を返します。

未確認は「勝敗の確定の取り方（死亡・勝利時の記録）」「セーブの書き出しタイミング」「画面からのOCR・画像認識の精度」「CI（GitHub Actions）での実行」「Windows・macOS」です。

## 成果物

この文書だけです。SPDのコード・素材はリポジトリへ取り込んでいません（検証は、作業用の別ディレクトリへのshallow cloneと`/tmp`で行い、リポジトリへは何も追加していません）。

## 利用者の操作

なし（調査資料です）。

## 入出力

対象外です（コードの変更が無い調査資料です）。

## 手順

検証した環境: Linux（コンテナ・ディスプレイ無し）、Java 21、Xvfb、ImageMagick（`import`）、Python 3.13、SPD v4.0.3（コミット`0fbf411`。コードのライセンスはGPL-3.0で、#909で`LICENSE.txt`を確認）。

0. 準備: Java 21、Xvfb、ImageMagick（`import`）、Python 3.13。Pythonの入力用に`python3 -m venv xv && ./xv/bin/pip install python-xlib`。ホストの許可: `dl.google.com`と`repo.maven.apache.org`。
1. 取得: `GIT_LFS_SKIP_SMUDGE=1 git clone --depth 1 https://github.com/00-Evan/shattered-pixel-dungeon`（検証時の先頭が`0fbf411`＝v4.0.3。再現するときは、このコミットへ固定する）
2. ビルド: `./gradlew --no-daemon :desktop:release`で`desktop/build/libs/desktop-4.0.3.jar`ができました。初回は取得元のホストを許可する必要があり、Maven Centralの429で2回失敗した後、3回目の再実行で成功しました（Gradleは取得済みの分をキャッシュします）。
3. 起動: `Xvfb :90 -screen 0 1280x720x24 &`のあと、`DISPLAY=:90 java -jar desktop-4.0.3.jar`。
4. 画面取得: `DISPLAY=:90 import -window root shot.png`（1280×720、実測0.109秒）。
5. 入力: `python-xlib`のXTEST（`xtest.fake_input`）で、ポインタを動かしてボタンの押下・解放を送る。

クリック座標（1280×720、検証時）は、タイトルの「Enter the Dungeon」が(640, 535)、ヒーロー選択の戦士が(110, 220)、「Start」が(213, 660)、導入画面の「Continue」が(640, 520)です。各クリックの間に3〜8秒待ち、画面で確認します。

入力の核は次の数行です（リポジトリには置きません）。

```python
from Xlib import X, display
from Xlib.ext import xtest
d = display.Display(":90")
def click(x, y):
    d.screen().root.warp_pointer(x, y); d.sync()
    xtest.fake_input(d, X.ButtonPress, 1); d.sync()
    xtest.fake_input(d, X.ButtonRelease, 1); d.sync()
```

## 再現手順（シードと決定性の確認）

1. `settings.xml`（`~/.local/share/.shatteredpixel/shattered-pixel-dungeon/settings.xml`）の`<entry key="custom_seed"></entry>`を`<entry key="custom_seed">ABC-DEF-GHI</entry>`に書き換える（ゲームを完全に終了させてから。実行中だと上書きされる）。
2. 古いセーブ（同じフォルダの`game1`）を削除する。
3. リリース版（jar）では`custom_seed`が空に戻る（手順の起動方法を`java -jar desktop/build/libs/desktop-4.0.3.jar`にして確認）。
4. INDEV版は、SPDのリポジトリで`DISPLAY=:90 ./gradlew --no-daemon :desktop:debug`として起動する（Xvfbは手順3と同じ）。タイトルから「Start」まで進めると、`game1/game.dat`と`game1/depth1.dat`が書かれる（クリック後、数秒で確認できた）。
5. `zcat game1/game.dat`をJSONとして読み、`seed`が8687205886、`custom_seed`が`ABC-DEF-GHI`であることを確認する（`ABCDEFGHI`を26進で読んだ値と一致）。
6. `zcat game1/depth1.dat`のJSONの`level.map`をキー順に整えて文字列化し、MD5を取る（2回とも`a24696388a52fbe16d3b5738f2c74037`）。敵は`level.mobs`の（`__className`, `pos`）、アイテムは`level.heaps`の`pos`を比べる。

## 現状調査

### 1. 起動・終了・シード指定の自動化

- **起動と入力**: 上の手順で、タイトル画面の「Enter the Dungeon」→ヒーロー選択（戦士）→「Start」→1階の導入画面→「Continue」→ゲーム画面まで、クリックだけで進めました。座標指定のため、画面サイズやUIの拡大率に依存します。
- **起動オプション**: デスクトップ版の起動引数（`DesktopLauncher`・`DesktopLaunchValidator`）に、シードや自動化向けのものは見当たりません（コード読解）。
- **シード**: ゲーム内のカスタムシードは`SPDSettings.custom_seed`（設定ファイル`settings.xml`）に保存され、シードコード（A〜Zの9文字、`ABC-DEF-GHI`形式）を数値に変換して使います。
  - リリース版（jar）: `HeroSelectScene`が、**VICTORYバッジも`DeviceCompat.isDebug()`も無いと**、画面を開くたびに`customSeed("")`と`challenges(0)`を実行します。実測でも、`settings.xml`へ`ABC-DEF-GHI`を書いて起動すると、ゲーム開始後の`game.dat`の`custom_seed`は空で、シードはランダムでした（2回とも別の値）。**設定ファイルの書き換えでは迂回できません**。
  - 公式の`./gradlew :desktop:debug`（クラスパス実行。バージョンに`-INDEV`が付き、画面右上に`v4.0.3-INDEV`と出ます）: `isDebug()`が真になり、同じ書き換えで`custom_seed`が保たれ、`game.dat`の`seed`が8687205886になりました。文字コードの変換（`ABCDEFGHI`を26進で読む）と一致します。ヒーローも全て選べます。
  - なお`isDebug()`は`Game.version.contains("INDEV")`です。INDEV版の扱い（ゲームのバッジ・統計に反映されない等）は、カスタムシードのゲームがバッジや統計に入らないという公式メッセージのとおりと見込まれますが、今回は確かめていません（未確認）。

### 2. 勝敗・階層・体力・所持品などの取得

- **セーブから**: `~/.local/share/.shatteredpixel/shattered-pixel-dungeon/game1/game.dat`はgzip圧縮のJSONで、`seed`・`depth`・`score`・`amuletObtained`のほか、`hero`に`HP`・`HT`・`lvl`・`exp`・`STR`・`class`・`inventory`・`buffs`・`pos`がありました。`depth1.dat`は階ごとのJSONで、地形（`map`）・敵（`mobs`）・アイテム（`heaps`）が入ります。
  - 状態の正解の候補です（画面との精度の比較はしていません）。**書き出しのタイミングは未確認**です（今回は、階の切り替え直後に書かれていることだけ確認しました）。
  - 画面のみで接続する方針とするなら、セーブの読み取りは、画面から取った値の**検証用の正解**に使うのが自然です（実装時に決めます）。
- **勝敗**: コードでは、結果が`rankings.dat`（`Rankings.java`、`win`・`score`・`depth`・`cause`・`seed`・`daily`などを保存）に記録されます。**死亡・勝利の実機確認は未実施**で、未確認です。死亡するとセーブが削除される作り（`Dungeon.deleteGame`）です（コード読解）。
- **統計画面**: 実機では開いていません（未確認）。

### 3. 画面のみで取る場合の認識の難しさ（見積もり）

ゲーム画面（1階）を確認した範囲の所見です。

- タイルとキャラクターは小さなドット絵で、視界の外は黒く塗られます（探索済みの領域は暗く表示）。
- 画面右上にバージョン表記・階層・メニューのアイコンがあり、メッセージが画面の左下に緑の文字で出ます。ダイアログは中央に出ます。
- UIの拡大率や画面サイズでピクセルが変わるため、固定サイズ（1280×720）で動かすのが前提になります。
- OCR・画像認識の精度は**未確認**です（今回は認識の実験をしていません）。

### 4. ヘッドレス・CIでの実行

- Xvfb（ソフトウェア描画）で動きます（実機で確認）。音声のデバイスは無く`ALSA`の警告が出ますが、動作に影響しませんでした。
- CI（GitHub Actions）での実行は**未確認**です。ビルドの依存取得が、Maven Centralの429で不安定になる点（上の手順2）も、CIでの再現が要ります。

### 5. 決定性（同じシード）

`ABC-DEF-GHI`で2回、`:desktop:debug`から1階を生成して`depth1.dat`を比べました。

| 項目 | 結果 |
|---|---|
| 地形（`map`）のハッシュ | 2回とも`a24696388a52fbe16d3b5738f2c74037`で**一致** |
| 敵の数・種類・位置 | 8体、（種類, 位置）の並びが**一致**（他の項目は一致せず） |
| アイテムの置き場所（`heaps`） | 10個のうち1か所が違う（675と760）。**原因は未調査** |
| 階全体のJSON | **不一致**（敵のid・状態などが違う） |

地形と敵の配置は、1階を2回だけ生成した範囲で再現できました。他の階・他のシード・回数を増やした場合と、階全体の完全一致は確認できていません。評価に使う場合の許容範囲は、実装時に決めます。

## 代替案と不採用理由

- **設定ファイルでシードを固定する（リリース版）**: ヒーロー選択画面が毎回消すため、不可能でした。
- **ゲームを改造してシード・状態を外へ出す**: 改変版の配布にGPL-3.0の条件が関わる見込みで（扱いは#909の論点）、画面のみで接続するというIssueの前提とも合いません。不採用です。
- **起動引数で自動化する**: 見当たりません。

## 範囲外・残件

- 接続の設計: [#914](https://github.com/tomiya7688/AI_game_player/issues/914)（実行層・状態の分担・シード方針・勝敗の取り方の設計）。実装はその設計の後です。
- アイテムの置き場所が違う原因と決定性の許容範囲: [#915](https://github.com/tomiya7688/AI_game_player/issues/915)。
- 画面の認識の精度、CI・Windows・macOSでの実行、INDEV版の統計の扱いは、#914の設計で扱います。
- ライセンスの素材の扱い（#909の未確認項目）。

## テスト

対象外です（コードの変更が無く、実機での検証結果の記録です）。

## 完了条件

- Issue #910の受け入れ条件: 確認結果を実機の手順と出力つきで文書にまとめ、確認できなかった項目を理由つきで「未確認」と明記する。ゲーム本体・素材を取り込まない。接続の実装を含めない。いずれもこの文書で満たしています。

## 出典

- 実機検証（この環境、2026-11-29）: SPD v4.0.3（コミット`0fbf411`）、Java 21、Xvfb、ImageMagick、`python-xlib`。
- SPDのコード: `desktop/`、`core/src/main/java/com/shatteredpixel/shatteredpixeldungeon/`の`scenes/HeroSelectScene.java`・`Dungeon.java`・`Rankings.java`・`SPDSettings.java`・`utils/DungeonSeed.java`、`SPD-classes`の`DeviceCompat.java`。
- 前回の調査: `doc/design/issue-905-oss-game-candidates.md`
