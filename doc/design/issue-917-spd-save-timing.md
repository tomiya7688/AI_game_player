Spec-Status: RESEARCH
Depends-On: #910（実機検証。完了）、#914（設計。完了）
Decision-Gaps: 死亡・勝利の記録の取り方は、実機で確認できなかった（#923で確認する）。セーブのうち、勝敗に関わる部分の読み取り（#920）は、#923の結果を待つ。
Parent: #917
Last-Checked: 2026-11-29

# Issue #917 SPDのセーブの書き出しタイミング（死亡・勝利の記録は#923）

## 要約

SPD v4.0.3（`:desktop:debug`、Xvfb）のセーブの書き出しタイミングを、ファイルの更新を0.2秒間隔で監視して実機で確かめました。

- **書かれた**: ゲーム開始の直後（階の生成時）と、**ウィンドウを閉じたとき**（`WM_DELETE_WINDOW`。`game.dat`・`depth1.dat`・`journal.dat`が更新され、ヒーローの位置が762→806に変わった）。
- **書かれなかった**: 10回の移動、メニューを開く、`SIGTERM`でのプロセス終了。移動の最中は、セーブのヒーロー位置が古いままです。
- **コード読解（実機は未確認）**: `GameScene.onPause`（画面の一時停止・終了）、`InterlevelScene`（階の移動）、アミュレット取得の後に`Dungeon.saveAll()`が呼ばれます。
- **死亡・勝利の記録は、この調査では未確認**: 死亡を誘発できませんでした。ランダムなクリック（524回・7分）では死亡せず、スペースキーの連打では`Hunger`が進みませんでした（後で分かったとおり、チュートリアル中は空腹が進まないためで、キー入力が届かなかったとは限りません）。**後続の#923で、餓死により死亡の記録を実機で確認しました**（`doc/design/issue-923-spd-death-record.md`）。

結論（各操作の試行は1回ずつで、再現の回数は確認していません）として、セーブはターンごとの正解としては使えない見込みです。セーブの値は、書き出しの直後（階の生成時、またはウィンドウを閉じた後）の状態を表すと考えられますが、画面から取った値との照合は今回していません（未照合）。画面との照合には、書き出しを起こす操作（またはウィンドウを閉じる操作）が要ります。

## 成果物

この文書だけです。SPDのコード・素材・セーブはリポジトリへ取り込んでいません。

## 利用者の操作

なし（調査資料です）。

## 入出力

対象外です（コードの変更が無い調査資料です）。

## 手順

環境と前提は`doc/design/issue-910-spd-screen-only-feasibility.md`の「手順」と同じです（Xvfb `:90`、1280×720、`./gradlew :desktop:debug`、`custom_seed`に`ABC-DEF-GHI`）。追加の手順は次のとおりです。

1. 監視: セーブ先（`~/.local/share/.shatteredpixel/shattered-pixel-dungeon`。その下に`settings.xml`・`journal.dat`・`game1/game.dat`・`game1/depth1.dat`ができる）以下の全ファイルの更新時刻・サイズを0.2秒ごとに調べ、変化と削除を、起動からの経過秒つきで記録する次のスクリプト（リポジトリには置かない）を動かす。

```python
import os, time
D = os.path.expanduser("~/.local/share/.shatteredpixel/shattered-pixel-dungeon")
seen, t0 = {}, time.time()
while True:
    cur = {}
    for r, _, fs in os.walk(D):
        for f in fs:
            p = os.path.join(r, f)
            try: st = os.stat(p); cur[p] = (st.st_mtime_ns, st.st_size)
            except FileNotFoundError: pass
    for p, v in cur.items():
        if seen.get(p) != v: print("%.1f CHANGE %s size=%d" % (time.time() - t0, p.replace(D, ""), v[1]), flush=True)
    for p in seen:
        if p not in cur: print("%.1f DELETED %s" % (time.time() - t0, p.replace(D, "")), flush=True)
    seen = cur
    time.sleep(0.2)
```
2. ゲーム開始: 手順（#910）のクリックで「Enter the Dungeon」→戦士→「Start」→「Continue」まで進める。
3. 移動: 次の10か所（画面座標）を、順に2秒間隔でクリックする: (690,330)、(690,400)、(650,420)、(600,400)、(660,300)、(690,250)、(640,330)、(600,300)、(690,330)、(640,420)。
4. メニュー: 右上のメニューアイコン（1258, 40）をクリックする。
5. 終了: (a) `pkill -TERM -f DesktopLauncher`、(b) X の`WM_DELETE_WINDOW`（`ClientMessage`を、ゲームのウィンドウへ送る）の2通りを、別々の実行で試す。
6. セーブを読む: `zcat game1/game.dat`をJSONとして読み、`depth`・`hero.pos`・`hero.HP`を確かめる。

`WM_DELETE_WINDOW`の送信は、`python-xlib`の次の数行です（リポジトリには置きません）。

```python
from Xlib import X, display
from Xlib.protocol import event
d = display.Display(":90")
wmp, wdel = d.intern_atom("WM_PROTOCOLS"), d.intern_atom("WM_DELETE_WINDOW")
def find(w):  # ウィンドウ木から、名前に "Shattered" を含むものを探す
    if "Shattered" in str(w.get_wm_name()): return w
    for c in w.query_tree().children:
        r = find(c)
        if r: return r
w = find(d.screen().root)
w.send_event(event.ClientMessage(window=w, client_type=wmp, data=(32, [wdel, X.CurrentTime, 0, 0, 0])))
d.sync()
```

## 現状調査

### 1. セーブの書き出しタイミング（実機）

監視ログ（起動からの秒）と操作の対応です。

| 操作 | `game.dat`・`depth1.dat` | 備考 |
|---|---|---|
| ゲーム開始（「Start」を押した直後） | 6.8秒に**書かれた**（3,235B・1,871B） | 階の生成時 |
| 10回の移動（2秒間隔・約22秒） | **書かれない** | 移動後のスクリーンショットで、探索済みの範囲が広がり、画面がスクロールしたことを確認。セーブのヒーロー位置は762のまま |
| メニューを開く | **書かれない** | |
| `SIGTERM`でプロセスを終了 | **書かれない** | セーブのヒーロー位置は762のまま |
| ウィンドウを閉じる（`WM_DELETE_WINDOW`） | 40.5秒に**書かれた**（`journal.dat`も） | ヒーロー位置が762→806に更新。プロセスは終了 |

### 2. 書き出しのきっかけ（コード読解・実機は未確認）

- `GameScene.onPause()`が、`Dungeon.saveAll()`・`Badges.saveGlobal()`・`Journal.saveGlobal()`を呼ぶ（画面の一時停止・ウィンドウを閉じる操作と対応する）。
- `InterlevelScene`が、階の移動の処理の中で`Dungeon.saveAll()`を呼ぶ（階の移動の直後の書き出しは、実機では未確認）。
- アミュレットを取った後（`Amulet.java`）にも、`Dungeon.saveAll()`が呼ばれる。

### 3. 死亡・勝利の記録（この調査では未確認。死亡は#923で確認）

- コードでは、死亡時に`Dungeon.fail()`が`Rankings.INSTANCE.submit(false, cause)`を呼び、勝利時は`Rankings.INSTANCE.submit(true, cause)`を呼び、`rankings.dat`に記録される。`Hero`の死亡時には`Dungeon.deleteGame(...)`でセーブが削除される（コード読解）。
- この調査では、死亡を誘発できなかった（#923で、`intro`を偽にして餓死させ、確認した）。
  - ランダムなクリック（524回・7分間）: ヒーローは1階にとどまり、敵と戦わず、HP 20/20・経験値0のままだった（ウィンドウを閉じて保存させて確認）。
  - スペースキー（待機）の連打（4,143回・10分間）: `hero.buffs`の`Hunger`の`level`が0のままだった。当時は「キー入力が届いていない」と判断したが、**この判断は根拠として不十分だった**: チュートリアル中（`intro`が真）は`Hunger`が進まない作りで、ターンが進んでも`level`は0のまま。#923で、`intro`を偽にしてキー入力が届くことを確かめた。
- そのため、この調査では`rankings.dat`の中身と、死亡時の`game1`の扱いは未確認だった。#923で確認した（死亡時は`rankings.dat`が作られ、`game.dat`が1バイトになり、`depth1.dat`が削除される）。勝利は未確認。

### 4. 設計への影響

- #914の設計の「状態の分担」（セーブは読み取り専用の正解）のうち、**書き出しタイミングに依存する照合**は、書き出しを起こす操作が要る。照合のたびに、ウィンドウを閉じて再起動するのは重いため、実装時に、照合を階の生成直後や終了時に限る形を#920で検討する。
- 勝敗は、`rankings.dat`を読む前提のままだが、#923の確認が要る。

## 代替案と不採用理由

- **`SIGTERM`で終了して書き出す**: 書かれなかったため不可。
- **移動のたびにセーブを読む**: ターンごとには書かれないため不可。

## 範囲外・残件

- 勝利の記録の実機確認（深い階までの攻略が要る）。死亡の記録とキー入力の件は、[#923](https://github.com/tomiya7688/AI_game_player/issues/923)で確認した。
- 階の移動の直後の書き出しの実機確認（階段まで移動する操作が要る。画面認識の後続の#921に依存する）。
- ウィンドウを閉じずに書き出しを起こす方法（フォーカス喪失・最小化による`onPause`）の確認。

## テスト

対象外です（コードの変更が無く、実機での検証結果の記録です）。

## 完了条件

- Issue #917の受け入れ条件: 実機の手順と出力つきで文書にまとめ、確認できなかったものを理由つきで「未確認」と明記する。ゲーム本体・素材を取り込まない。実装を含めない。いずれもこの文書で満たしています（死亡・勝利の記録は、理由つきで未確認として#923に回しました）。

## 出典

- 実機検証（この環境、2026-11-29）: SPD v4.0.3（コミット`0fbf411`）、`:desktop:debug`、Xvfb、`python-xlib`。
- SPDのコード: `scenes/GameScene.java`、`scenes/InterlevelScene.java`、`items/Amulet.java`、`Dungeon.java`、`Rankings.java`、`actors/buffs/Hunger.java`。
