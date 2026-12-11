Spec-Status: RESEARCH
Depends-On: なし（関連: #905 親の調査、#126 利用方針、#173 評価の接続先）
Decision-Gaps: Python 3.10向けのwheelが無い問題への対処（3.10を対象外にするか、ソースからビルドするか）と、同期Timeoutで止まらない呼び出しの扱いは、接続を実装するIssueで決める。この資料は可否の検証結果であり、採用を決めない。
Parent: #908
Last-Checked: 2026-11-29

# Issue #908 ViZDoomの接続可否の検証結果

## 要約

ViZDoom 1.3.3 を、ディスプレイ無しのLinuxコンテナで実機検証しました。結論は次のとおりです。

- **ヘッドレスで動く**: `DISPLAY`未設定のまま、`set_window_visible(False)`だけでオフスクリーン描画できます（Xvfb不要）。
- **同じシードで同じ結果になる**: `set_seed`と乱数を固定した2回の実行で、878ステップ分の画面の値が完全に一致しました。シードを変えると一致しません。
- **wheelはPython 3.11以上のみ**: PyPIのwheelは cp311〜cp315 だけで、**Python 3.10向けは無く**（sdistのみ）、このリポジトリのCI（3.10〜3.14）のうち3.10では、ソースビルドが要ります。
- **速度は十分（`basic.cfg`・3秒間の測定では）**: 画面だけなら約2,000ステップ/秒、ラベル・深度つきで約740ステップ/秒でした。
- **認識の正解を取れる**: 物体ごとの名前・ID・画面上の位置と大きさ（ラベル）、深度が取れます。

未確認は3点です。Python 3.10でのソースビルド（3.10がこの環境に無い）、Windowsでの動作（この環境がLinuxのみ）、世界座標（`set_objects_info_enabled`、今回は試していない）です。長時間の安定性も未検証です（「範囲外・残件」）。

## 成果物

この文書だけです。ViZDoom本体・Doomの原データ・Freedoomはリポジトリへ取り込みません（検証は`/tmp`の隔離したvenvで行い、リポジトリへは何も追加していません）。

## 利用者の操作

なし（調査資料です）。再現したい場合は、下の「手順」の検証スクリプトを、隔離したvenvで実行します。

## 入出力

対象外です（コードの変更が無く、入出力の仕様が無い調査資料です）。

## 手順

検証した環境: Linux（コンテナ・ディスプレイ無し）、Python 3.13.18 と 3.11、ViZDoom 1.3.3、numpy。

```bash
python3 -m venv v && ./v/bin/pip install vizdoom==1.3.3 numpy
env -u DISPLAY ./v/bin/python 検証スクリプト.py
```

検証スクリプトは次のとおりです（リポジトリには置かず、この文書にだけ載せます）。同梱シナリオ`basic.cfg`で、`set_seed`と`random.seed(0)`を固定して3エピソードを2回（同じシード）と1回（別のシード）回します。速度は、同じ設定を3秒間回して数えました（バッファ無しとありを比べました）。

```python
import time, random, vizdoom as vzd

def run(seed):
    g = vzd.DoomGame()
    g.load_config(vzd.scenarios_path + "/basic.cfg")
    g.set_window_visible(False)
    g.set_seed(seed)
    g.set_labels_buffer_enabled(True)
    g.set_depth_buffer_enabled(True)
    g.init()
    random.seed(0)
    history, steps, start = [], 0, time.time()
    for _ in range(3):
        g.new_episode()
        while not g.is_episode_finished():
            g.make_action(random.choice([[1, 0, 0], [0, 1, 0], [0, 0, 1]]))
            steps += 1
            state = g.get_state()
            if state:
                history.append(int(state.screen_buffer.sum()) % 10**9)
    rate = steps / (time.time() - start)
    g.new_episode()
    labels = [(l.object_name, l.object_id, l.x, l.y, l.width, l.height) for l in g.get_state().labels]
    g.close()
    return history, rate, labels

a, rate, labels = run(123)
b, _, _ = run(123)
c, _, _ = run(124)
print("same seed identical:", a == b, len(a))
print("diff seed identical:", a == c)
print("steps/s", round(rate), "labels", labels)
```

## 現状調査

### 1. ヘッドレスで動くか: 動く

`env -u DISPLAY`で`DISPLAY`を外し、`set_window_visible(False)`だけで`init()`から3エピソードの実行まで完了しました。Xvfbは使っていません。

### 2. シードと決定性: 同じシードで同じ結果

`set_seed(123)`と固定した行動列で2回実行すると、878ステップ分の画面値が完全に一致しました（`same seed identical: True`）。`set_seed(124)`では一致しません（`False`）。同じ結果を再現したいときは、`set_seed`と行動の乱数の**両方**を固定する必要があります。Python 3.11でも同じ結果でした。

### 3. wheelとPythonバージョン: 3.10のwheelが無い

PyPI（1.3.3）の`requires_python`は`>=3.10,<3.16`ですが、wheelの実体は次のとおりです。

| Python | Linux x86_64 | Linux aarch64 | macOS arm64 | Windows |
|---|---|---|---|---|
| 3.10 | **無し（sdistのみ）** | 無し | 無し | 無し |
| 3.11〜3.15 | あり | あり | あり | あり |

このリポジトリのCIは3.10〜3.14なので、3.10ではソースビルド（C++の依存を含む）が必要です。3.10がこの環境に無いため、ソースビルド自体は**未確認**です。3.13と3.11では、wheelからのインストールと実行を確認しました。

### 4. 同期ステップの速度と#173との相性

3秒間の実測（`basic.cfg`・乱数行動）:

| 設定 | ステップ/秒 |
|---|---|
| 画面のみ | 約2,056 |
| 画面 + ラベルバッファ + 深度バッファ + ラベル一覧を毎ステップ取得 | 約737 |

決定性の確認の実行（上のスクリプト、ラベル・深度つき）でも、約600〜690ステップ/秒でした（画面値の集計を毎ステップ行うぶん遅くなります）。1ステップあたり約1.4ミリ秒（ラベル・深度つき）で、評価の速度は問題になりません。

#173のEvaluation Runnerとの相性は、前回の調査（#905）で述べたとおりです。同期ステップで止まるのはゲーム内時間であり、採点処理の経過時間ではありません。#173の時間上限は呼び出しが戻った後に超過を判定する仕組みなので、**止まらない呼び出しは待ち続けます**。強制停止には別のworker/processが要ります。ViZDoom自体は上の速度で戻るため、通常は問題になりませんが、接続を実装するときに、別processで動かすか、1エピソードのステップ数に上限を置くかを決めます。

### 5. 認識の正解として使えるか: 使える

`set_labels_buffer_enabled(True)`のあと`get_state().labels`で、画面に見える物体ごとの情報が取れました（`basic.cfg`の最初の状態）。

| object_name | object_id | 画面上のx, y | 幅 × 高さ |
|---|---|---|---|
| Cacodemon | 0 | 88, 110 | 26 × 32 |
| DoomPlayer | 1 | 135, 162 | 54 × 78 |

あわせて、画面（3×240×320）・ラベルバッファ（240×320、物体ごとのID）・深度バッファ（240×320）が取れます。`DoomPlayer`として**自分自身も一覧に出る**ので、認識の正解として使うときは自分を除く必要があります。`set_objects_info_enabled`を使うと、画面外を含む世界座標も取れる見込みですが、今回は確かめていません（**未確認**）。

## 代替案と不採用理由

- **Xvfbを使う**: 不要でした。`set_window_visible(False)`で足ります。
- **3.10でもwheelを使う**: 存在しないため不可能です。対象を3.11以上にするか、ソースビルドにします。

## 範囲外・残件

- 接続の実装（#905の推奨に沿う後続Issueで起票します）。
- Python 3.10の扱い（対象外にするか、ソースビルドするか）の決定。
- Windowsでの動作確認、`set_objects_info_enabled`の確認、複数エピソードをまたぐ長時間の安定性。
- ライセンスの一次確認（#909）、画面だけで遊ぶ候補の検証（#910）。

## テスト

対象外です（コードの変更が無く、実機での検証結果の記録です）。結果は上の表と数値で確認できます。

## 完了条件

- Issue #908の受け入れ条件: 6項目（1 ヘッドレス、2 シードと決定性、3 wheelとPythonバージョン、4 同期ステップの実測と#173との相性、5 状態の正解、6 文書化と後続Issue）を、「現状調査」の1〜5と「範囲外・残件」で満たしています。実機の結果つきで文書にまとめ、確認できなかった項目を理由つきで「未確認」と明記する。ViZDoom・原データ・Freedoomを取り込まない。接続の実装を含めない。いずれもこの文書で満たしています。

## 出典

- 実機検証（この環境、2026-11-29）: ViZDoom 1.3.3、Python 3.13と3.11。
- PyPI vizdoom 1.3.3 のファイル一覧と`requires_python`: https://pypi.org/project/vizdoom/1.3.3/
- 前回の調査: `doc/design/issue-905-oss-game-candidates.md`
