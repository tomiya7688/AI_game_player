Spec-Status: READY
Depends-On: #919（入力Adapter。完了）、#33（SafetyGuard）、#40（Fail-safe Runtime）。#389（Input Motion Profile）は未実装のため、このIssueでは最小のKey用Profileを先に置きます。
Decision-Gaps: tapの押下時間などの既定値は、実機で測る前の暫定値です。賢者ミスク向けのキーの既定（#980の未定事項）は決めていません。
Parent: #388
Last-Checked: 2026-12-24

# Issue #391 キー入力を時間構造つきで実行する

## 要約

これまでの`WindowsInputExecutor`は、`hold_seconds`が無いとキーを押した直後に離していました。短すぎる押下を読み落とすゲームがあります。このIssueでは、tap・hold・chord・repeatを、上限つきの時間列として実行します。どの場合も、停止や失効では押したキーを必ず解放します。

## 今回のスライス

- 新しい`key_timing.py`（純粋な計算）: 時間の上限を持つ`KeyTimingProfile`と、`plan_key_action`が作る`KeyPlan`。
- `WindowsInputExecutor`: 計画の実行、時計と`sleep`の注入、キー操作どうしの間隔。
- chordは、Actionのlabelの`CTRL+S`のような形で指定します。`ActionCandidate`の欄は増やしません（保存形式と契約を変えないため）。
- repeatは`KeyPlan`の`repeat_count`で表し、Executor内で実行します。Actionから指定する経路は残件です。
- 時間列（down・waitの並び）は、LLMやJSONから受け取りません。Executorが意味Actionから作ります。

## 時間構造のschema

`KeyPlan`の欄です。

| 欄 | 意味 |
|---|---|
| `modifiers` | 修飾キー名の列（`CTRL`・`SHIFT`・`ALT`の順に並べ直します） |
| `key` | 主キー名 |
| `press_seconds` | 1打の押下時間（tapまたはhold） |
| `repeat_count` | 打つ回数 |
| `repeat_interval_seconds` | 離してから次に押すまでの時間 |

1打の順序は、修飾キーdown、主キーdown、待ち、主キーup、修飾キーupの逆順です。repeatは1打ごとに全キーを離します。OSの自動リピートは使いません。

## 上限

値が範囲外の計画は、丸めずに、入力を送る前に拒否します。

| 項目 | 既定値 | 許容範囲 |
|---|---|---|
| tapの押下時間 | 0.05秒（暫定） | 0.01〜2.0秒 |
| キー操作どうしの間隔 | 0.05秒（暫定） | 0〜2.0秒 |
| repeatの間隔 | 0.1秒（暫定） | 0.05〜5.0秒 |
| 1打の押下時間の上限 | 1.0秒 | 0.01〜2.0秒 |
| repeat回数の上限 | 20回 | 1〜100 |
| 1操作の総時間の上限 | 1.5秒 | 0より大きく5.0秒まで |

- 1打の押下時間は、Profileの上限と台帳のhold TTLの両方以下にします。
- chordの押下時間は、TTLより0.1秒以上短くします。watchdogは期限切れのキーを実行中も解放するため、先に押した修飾キーが主キーより先に離れないようにします。
- 総時間の上限内でも、最後まで実行できるとは限りません。観測の鮮度期限は観測時点から数え、leaseと一手期限もあります。途中で失効すれば、解放して中断します。
- `hold_seconds`が無いか0なら、tapの押下時間を使います。
- 押下時間の範囲は`spd_motion.KEY_HOLD_RANGE_S`と、repeatの間隔の範囲は`REPEAT_INTERVAL_RANGE_S`と同じです。

## chordの安全

- 修飾キーは`CTRL`・`SHIFT`・`ALT`だけです。`WIN`系を含む指定と、修飾キーのない`A+B`は拒否します。
- chordの主キーは、定義済みのキー名か1文字です。それ以外は拒否します（以前は先頭の1文字を送っていました）。
- 順序に関係なく、次を拒否します。ALT+TAB、ALT+ESC、ALT+F4、CTRL+ESC、CTRL+ALTを含む組合せ、F12（緊急停止キー）。
- `SafetyGuard`の拒否一覧は、これまでどおり先に働きます。

## Stopと失効

- 押下の直前ごとに、停止確認と一手期限の検査を行います。repeatの2打目以降も同じです。
- 待ちは0.02秒以下に区切り、停止確認をします。停止確認には、Stop、緊急停止、FailSafeRuntimeの`ACTIVE`以外（lease失効を含む）が含まれます。
- 停止・拒否・例外では、`finally`で主キー、修飾キーの逆順に解放します。1つの解放が失敗しても、残りを解放します。
- 待ちの途中の停止では、`release_all`が全入力を解放します。`release_all`も、主キー、ALT、SHIFT、CTRLの順に解放します。
- 解放できなかったキーは、保持状態と台帳に残し、watchdogの解放に任せます。
- 2打目以降の前と、間隔を待った後は、対象ウィンドウのPIDを確認し直します。

## 実行の記録

`WindowsInputExecutor.last_key_trace`に、直前のキー操作の`(事象, 仮想キー, 時刻)`を残します。件数は計画の上限で決まります。

## 受入条件ごとの試験

試験は`tests/test_key_timing.py`です。偽のuser32と偽の時計を使い、実キー入力はしません。

| 受入条件 | 試験 |
|---|---|
| tapに非ゼロの押下時間がある | 偽の時計で、downからupまでが0.05秒 |
| holdを上限つきで実行する | 指定時間の押下、上限とTTLの超過を入力前に拒否 |
| repeatを上限つきで表す | 回数と間隔、回数と総時間の超過を拒否 |
| 間隔をProfileから適用する | 2つのキー操作の間の時間 |
| chordの解放順と例外時の後始末 | 順序、途中の拒否と送信失敗、禁止の組合せ |
| Stop・緊急停止で残らない | 待ち中のStop、lease失効 |
| 台帳・TTLと矛盾しない | 実行後に台帳が空 |
| 偽の時計で速く試験する | 上の全試験 |

## 残件

- `+`を含まない未定義の複数文字label（例: `PageDown`）は、これまでどおり先頭の1文字を送ります。
- `SafetyGuard`の拒否一覧は並び順に依存します。`TAB+ALT`はGuardを通りますが、Windows Executorが拒否します。
- 実ゲームで、短すぎるtapの取りこぼしを確認していません（このPCでは実キー入力をしない方針）。手順の候補は、`games/`の試験用ゲームで、tap時間を変えて受け付けた回数を数えることです。
- Actionから`repeat_count`を指定する経路（`ActionCandidate`、SafetyGuard、記録形式の拡張）。
- #389の共通Motion Profileへの統合と、UIからの選択。
- X11経路（`spd_x11_driver`）の時間構造。
- trace を実行結果や記録へ保存する接続。

## 賢者ミスクへの寄与

人が遊ぶときのキー入力には、押している時間と間があります。この変更で、ゲームが読み落とさない長さの押下と、間を空けた操作ができるようになります。ゲーム画面を見て行動するミスクの「人の入力に頼らない」遊びを、入力の面で支えます。停止すれば必ず手を離すことも、安心して任せるための条件です。
