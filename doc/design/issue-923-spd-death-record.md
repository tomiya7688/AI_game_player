Spec-Status: RESEARCH
Depends-On: #917（セーブの書き出しタイミング。完了）、#914（設計。完了）、#910（実機検証。完了）
Decision-Gaps: 勝利の記録は、実機で確認できなかった（到達に深い階までの攻略が要るため）。勝敗を`rankings.dat`から読む設計（#914・#920）は、死亡については実機で裏づけた。勝利は未確認のまま、コード読解で見込む。
Parent: #923
Last-Checked: 2026-11-29

# Issue #923 SPDの死亡の記録の実機確認

## 要約

SPD v4.0.3（`:desktop:debug`、Xvfb）で、ヒーローを**餓死**させ、死亡時の記録を実機で確かめました。

- **`rankings.dat`が作られる**: gzip圧縮のJSONで、`records[0]`に`win`（false）・`depth`・`level`・`score`・`cause`（`...Hunger`）・`custom_seed`・`gameData`（`seed`・`stats`・死亡時のヒーロー）が入ります。
- **セーブは「削除」ではなく無効化**: `game1/game.dat`が**1バイト**（`0x01`）に切り詰められ、`game1/depth1.dat`が削除されます。`bones.dat`が新しく作られます。
- **カスタムシードの対局は集計に入らない**: `rankings.dat`の`total`・`won`は0のままです。記録（`records`）には載ります。
- **今回の条件（openbox・xdotool・`intro`を偽）ではキー入力が届いた**: #917で「Xvfb上でキー入力が届かない」としたのは**誤診の可能性が高い**です。チュートリアル中（`intro`が真）は、`Hunger`が進まない作りで、`level`が0のままだったのは入力が届いていないためとは限りません。どの条件が決め手かは未確認です。
- **勝利は未確認**です。

## 成果物

この文書だけです。SPDのコード・素材・セーブはリポジトリへ取り込んでいません。

## 利用者の操作

利用者の操作はありません（調査資料です）。

## 入出力

対象外です（コードの変更が無い調査資料です）。

## 手順

環境と前提は`doc/design/issue-910-spd-screen-only-feasibility.md`・`doc/design/issue-917-spd-save-timing.md`の手順と同じです（Xvfb `:90`、1280×720、`./gradlew :desktop:debug`、`custom_seed`に`ABC-DEF-GHI`）。追加と変更は次のとおりです。

1. 準備: `apt-get install xdotool openbox`（この環境で成功）。Xvfbを起動し、`DISPLAY=:90 openbox &`でウィンドウマネージャを動かす。
2. `settings.xml`に`<entry key="intro">false</entry>`を足す（キー名は`SPDSettings.KEY_INTRO`）。**これが要る**: `Hunger.act()`の冒頭の条件は`SPDSettings.intro()`が真の間、`level`を進めないため、チュートリアルのままでは空腹が進まず、餓死できない。`intro`の既定は真で、第1階を出ると偽になる（`GameScene.endIntro()`）。
3. タイトル画面が変わる（`intro`が偽だと通常のメニュー）。クリック座標（1280×720）は、「Enter the Dungeon」が(463, 378)、ヒーロー選択の戦士が(110, 220)、「Start」が(213, 660)。「Continue」の導入画面は出ない。
4. 待機: `xdotool key space`（1ターン待機）を、0.1秒の間隔で繰り返す。200回ごとに`Escape`を送る（空腹のメッセージの窓を閉じるため）。
5. 監視: #917の文書「手順」1に載せた監視スクリプト（セーブ先の変化を0.2秒ごとに記録する。リポジトリには置かない）を、別のターミナルで動かす。

待機の繰り返しは、次の数行です（リポジトリには置かない）。

```python
import os, subprocess, time
D = os.path.expanduser("~/.local/share/.shatteredpixel/shattered-pixel-dungeon")
env = dict(os.environ, DISPLAY=":90")
n = 0
while not os.path.exists(D + "/rankings.dat"):
    subprocess.run(["xdotool", "key", "space"], env=env); n += 1; time.sleep(0.1)
    if n % 200 == 0: subprocess.run(["xdotool", "key", "Escape"], env=env)
```

結果の読み取りは、`zcat rankings.dat`をJSONとして読む。

## 現状調査

### 1. 死亡までの経過

- 待機のキー送信は2,801回で、`rankings.dat`が作られた（監視ログでは、起動から355秒）。記録の`duration`は1,400（ゲーム内の時間。`Actor`が進める値で、通常の1行動が1）。
- 空腹は`Hunger.STARVING`（450）で餓死状態になり、以後は1ターンに`HT/1000`（20÷1000=0.02）HPずつ減る（`Hunger.java`）。1,400の時間で死亡したのは、この式と大きく矛盾しない（450＋20÷0.02≒1,450）。キー送信が2,801回で時間が1,400なのは、一部の入力が時間を進めなかったためと考えられるが、内訳は未確認。
- 画面は、右上に`v4.0.3-INDEV`、中央に「GAME OVER」と「New Game」「Menu」のボタンを出し、左下のメッセージに「You are hungry.」「You are starving!」「You starved to death...」が出た。

### 2. 死亡時にできたもの（実機）

| ファイル | 結果 |
|---|---|
| `rankings.dat` | 新規（1,263B、gzip JSON） |
| `bones.dat` | 新規（65B、`{"hero_class":"WARRIOR","level":1,"branch":0}`） |
| `game1/game.dat` | **1バイト（`0x01`）に切り詰め**。gzipとして読めない |
| `game1/depth1.dat` | **削除** |
| `journal.dat` | 701B（既存） |

### 3. `rankings.dat`の中身（実機）

トップレベルのキーは`total`・`records`・`won`・`daily_history_dates`・`daily_history_scores`・`latest`。`total`と`won`は0、`latest`は0で、**カスタムシードの対局は集計されない**。`records[0]`は次のとおり。

| キー | 値 |
|---|---|
| `win` | false |
| `depth` | 1 |
| `level` | 1（ヒーローのレベル） |
| `score` | 133 |
| `cause` | `class com.shatteredpixel.shatteredpixeldungeon.actors.buffs.Hunger` |
| `custom_seed` | `ABC-DEF-GHI` |
| `class` | `WARRIOR` |
| `version` | `v4.0.3` |
| `date` | `2026-11-29` |
| `daily` | false |
| `gameData` | `seed`（8687205886）、`custom_seed`、`stats`（`duration`・`enemiesSlain`・`maxDepth`・`total_score`など）、死亡時の`hero`（HP 0、持ち物など） |

### 4. 勝利（未確認）

コードでは、`Dungeon.win()`が`Rankings.INSTANCE.submit(true, cause)`を呼び、`win`がtrueの記録を作る。実機では、勝利にSPDの最深階（26階）までの攻略が要るため、確認していない（未確認）。

### 5. キー入力が届かない問題（#917の訂正）

#917は、Xvfb上でスペースキーを4,143回送っても`Hunger`の`level`が0のままだったことから、「キー入力が届かない」と判断した。しかし、チュートリアル中（`intro`が真）は`Hunger`が進まないため、この判断は根拠として不十分だった。今回、`intro`を偽にし、ウィンドウマネージャ（openbox）と`xdotool`を使うと、40回の待機で`Hunger`の`level`が40になり、入力が届いていることを確かめた。

どれが決め手か（ウィンドウマネージャ・`xdotool`・`intro`のどれか）は、組み合わせを分けていないため**未確認**。#917の文書は、この訂正に合わせて直した。

### 6. 設計への影響

- #914・#920の「勝敗は`rankings.dat`から読む」は、死亡について実機で裏づけた。読み取りでは、`records`の末尾（または`latest`）の`win`・`depth`・`score`・`cause`を使う。
- セーブ（`game.dat`）は、死亡の後に**1バイトになり、gzipとして読めない**。#920のリーダーは、読めないファイルを推測で補わず、「ゲーム終了（死亡）」の状態を、`rankings.dat`の更新とあわせて判断する必要がある。
- カスタムシードの対局は`total`・`won`に入らないため、これらの集計値を成績として使ってはならない。

## 代替案と不採用理由

- **ランダムなクリックで死亡させる**: #917で、7分・524回でも死亡せず、不可。
- **敵と戦って死亡させる**: 画面認識に依存し、再現性が低い。餓死のほうが操作が単純で決定的。

## 範囲外・残件

- 勝利の記録の実機確認（深い階までの攻略。画面認識の#921と、攻略の自動化が前提）。
- キー入力が届く条件の切り分け（ウィンドウマネージャ・`xdotool`・`intro`）。
- 階の移動の直後の書き出し（#917から引き継ぎ）。
- 勝敗の読み取りの実装（#920）。

## テスト

対象外です（コードの変更が無く、実機での検証結果の記録です）。

## 完了条件

- Issue #923の受け入れ条件: 実機の手順と出力つきで文書にまとめ、確認できなかったものを理由つきで「未確認」と明記する。ゲーム本体・素材を取り込まない。実装を含めない。いずれもこの文書で満たしています（勝利は理由つきで未確認）。

## 出典

- 実機検証（この環境、2026-11-29）: SPD v4.0.3（コミット`0fbf411`）、`:desktop:debug`、Xvfb、openbox、xdotool。
- SPDのコード: `actors/buffs/Hunger.java`、`Rankings.java`、`Dungeon.java`、`scenes/GameScene.java`、`SPDSettings.java`。
