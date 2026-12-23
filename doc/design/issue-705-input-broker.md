# Issue #705 実入力のBroker/Guardian・台帳の生存・Stop順序

- Spec-Status: READY（設計の記録。実装と実機受入は未完）
- Depends-On: なし
- Decision-Gaps: なし（方式はIssue #705本文のv3で決定済み）
- Parent: #667 / #680

## 要約

- 目的: 実入力を出すprocess、押下台帳の持ち主、停止の順序を、実装前に1つの資料へ固定します。
- 状態: 静的照合と決定事項の記録だけを終えています。実入力のコードは変更していません。独立レビューとWindows故障注入は未実施で、実入力ONの根拠にはできません。
- 最終確認日: 2026-12-23（`origin/main` の `530d20e` を読んで照合）。
- 関連: [Qt/Rust移行の設計](../architecture/qt_rust_migration.md)、[FailSafeRuntime説明書](../FailSafeRuntime説明書.md)、#703、#704、#706、#707、#708、#709。

結論は次のとおりです。

- 通常のOS入力（down/move/up）は、新設するRust製のInputBrokerだけが発行します。
- Rust製のGuardianは、別processでBrokerとCoreを監視します。許されるOS作用は、所有する入力の解放だけです。
- 押下台帳は、Guardianが作る共有mappingに置きます。CoreやBrokerが死んでも残ります。
- 停止は「要求」「送信の遮断」「解放の投入」「対象での確認」に分けます。

## 賢者ミスクへの寄与

- 観点: 人が「止めて」と言えば確実に手を離すことです。押しっぱなしや停止後の操作は、人間のプレイヤーに見えない失敗です。利用者が安心して任せるための土台でもあります。
- 合格の見方: 遮断の確定後に新しいdown/moveが0件です。解放できたか不明な入力は、不明のまま表示され、再開できません。
- 反例（差し戻し対象）: API呼出しの成功だけで「解放済み」と表示する。停止後に遅れてdownが出る。台帳が空になったことを安全の証拠にする。

## 問題と目標

現在の入力は、Python processと、ディスク上の台帳と、Python製の外部watchdogで守られています。常駐CoreをRustへ移すと、この仕組みはそのまま使えません。また、最後の停止確認とOS呼出しの間は、原子的ではありません。

目標は次のとおりです。

- 入力を出す口を1つにします。
- 発行元が死んでも、所有する押下を解放できるようにします。
- 「止まった」の意味を、段階ごとに区別して記録します。
- 確認できないことを、成功として扱いません。

対象外は、電源断、OS停止、BrokerとGuardianの同時死亡、同じ権限で動くmalware全般です。これらは保証しません。

## 現状

ここは `530d20e` のソースを読んだ結果です。故障の再現はしていません。行番号はこの版のものです。

### 入力を出す経路

- [`windows_input.py`](../../src/ai_game_player/windows_input.py) の `WindowsInputExecutor` が `PostMessageW`、`keybd_event`、`mouse_event`、`SetCursorPos` を呼びます。
- 順序は、ディスク台帳への記録（`_key_down` 391行、`_mouse_down` 448行）、`_admit_input`（132行）、OS呼出しです。
- 台帳の記録はfsyncとprocess間lockを伴います。最後の確認とOS呼出しを一区間にする仕組みはありません。
- [`action_executor.py`](../../src/ai_game_player/action_executor.py) は、入力の前に `check_command`（781行）を通します。`_inflight` は受理した命令数の上限（32）で、OS呼出し1件のgateではありません。

### 停止の経路

- `RunController.stop`（`run_control.py` 96行）はlockを取らずに停止を書きます（#989）。停止要求のlatchに近い役割です。
- F12は `EmergencyStopMonitor`（`safety_guard.py` 179行）が約50msごとに確認します。Pythonの同じprocess内のthreadです。
- `trigger_emergency_stop`（`action_executor.py` 289行）は、停止状態を立ててから解放を呼びます。
- 送信の遮断が確定したことを表す状態は、ありません。

### 期限と台帳

- `FailSafeConfig` の初期値は次のとおりです。制御leaseは0.75秒、観測期限は2秒、命令の古さは0.5秒です。押下のTTLは1秒、watchdogの確認間隔は0.05秒、命令数の上限は32です。
- `InputLedger`（`fail_safe_runtime.py` 282行）は `input_ledger.json` を使います。
- `run_external_watchdog`（1200行）は、同じアプリを `--failsafe-watchdog` で起動した別processです。Pythonが必要です。
- [`runtime_api.cpp`](../../native/src/runtime_api.cpp) の `kadoka_safety_validate_action`（135行）は、値・キー・座標の検査だけをします。`kadoka_runtime_process_batch`（185行）は `NOT_IMPLEMENTED` を返します。NativeのBrokerやwatchdogはありません。

### 静的照合で分かった弱点

次の点は、移行先に持ち込みません。いずれもコードを読んだ所見で、実機では未確認です。今回は直しません。

| 所見 | 内容 |
| --- | --- |
| 解放の成功を確認していない | `_release_key_os`（1441行）と `_release_mouse_os`（1455行）は `PostMessageW` の戻り値を捨てます。`keybd_event` と `mouse_event` は戻り値がありません。例外が出ない失敗では、`_release_ledger`（1321行）が台帳の項目を消します |
| 解放が途中で止まる | `window_message` 方式の `release_all`（245行）は、最初の失敗で例外になり、残りを試しません。`_release_live_inputs` は例外を握りつぶします。台帳の項目は残ります |
| 遅れたdownの余地 | 台帳の記録後、OS呼出しの前に別threadやwatchdogが解放すると、up の後に down が出る順序があり得ます |
| 台帳の更新が競合し得る | `InputLedger` の読取から書込までを守るlockは、process内だけです。watchdogの書き戻しが、直後に追加された項目を上書きし得ます |
| 停止後は監視が終わる | watchdogは状態が `active` でなくなると、解放を1回試して終了します。失敗した解放を再試行する監視は残りません |
| PIDの再利用 | `_process_alive`（1404行）はPIDだけで判定し、process作成時刻を照合しません |
| 時計 | watchdogは壁時計 `time.time()` で期限を判定します |
| 再arm中の切れ目 | `_arm_locked`（576行）は古いwatchdogを止めてから解放し、leaseを保存した後で新しいwatchdogを起動します |

すでにある安全側の性質は、移行後も維持します。起動時はSAFE_IDLEです。古い状態は復旧要求になります。停止状態はheartbeatで上書きしません。target不一致と期限切れは拒否します。解放が例外になった項目は台帳に残します。

## 責務と寿命

| 主体 | 持つもの | してよいOS作用 | 寿命 |
| --- | --- | --- | --- |
| Core（Rust常駐） | 判断、候補と目標、入力許可の上位authority | なし | アプリの寿命 |
| InputBroker（Rust） | 通常の送信queue、dispatch gate、押下slotの予約 | down、move、up | live入力が有効な間だけ起動 |
| Guardian（Rust） | 共有mapping、Brokerのprocess handle、heartbeatとleaseの監視 | Broker停止の確認後の、所有入力のupだけ | Brokerより長く生きます。Core/GUIのkill-on-close Jobに入れません |
| Qt、AI worker、移行後のTk | 表示、候補の提案、停止要求 | なし。Broker clientとして依頼します | 任意 |

- BrokerとGuardianは、同じnative binaryの `--input-broker` と `--input-guardian` で構いません。Python、モデル、Qtに依存しません。
- Brokerは実OS呼出しの直前に、target、PID、process作成時刻、nonce、世代、期限を照合します。
- Qtやworkerが自分で申告した許可では、入力しません。
- Guardianはdownを発行できません。
- 追加processのRAMとCPUは未測定です。#667の受入で測ります。

### 排他と旧Tk

- 同じuser、logon、target instanceの入力権は、Brokerが持つNamed Mutexで1つにします。
- `WAIT_ABANDONED` は自動で引き継がず、`RECOVERY_REQUIRED` にします。
- 移行後の旧Tkは、同じBroker clientを使います。Brokerへの接続に失敗しても、直接入力へ戻しません。
- 認証と版の確認ができない経路は、live入力を拒否します。
- 古い未対応版や外部の入力プログラムを、mutexだけで止められるとは扱いません。
- 再起動したCoreは、SAFE_IDLEと新しいbootから始めます。再開には、人の明示的なRearmが必要です。
- 引継ぎと切戻しは、次の順です。Stop、所有入力の解放状態の確認、古いleaseの失効、新しい持ち主のSAFE_IDLE、人のRearmとStartです。解放APIの結果すら不明なら、再armできません。

### 台帳の生存

- Guardianが、固定256 slot（約16KiB）の共有mappingを作って保持します。ABIの詳細は#707で固定します。
- Brokerはslotを予約し、identity（device、code、target、owner、seq）を書きます。次にRelease順序で `PENDING` を公開してから、OSを呼びます。
- 公開済みslotのidentityは、使用中に上書きしません。
- GuardianとCoreから来る任意のJSONは、台帳へ入れません。
- Brokerが死んでも、Guardianのhandleでmappingは残ります。
- slotの再利用は、upのAPI受理と回復情報を確認した後だけです。seqで古い確認と区別します。
- 公開前の中途半端なslotは未送信とみなします。公開後の不整合は `RECOVERY_REQUIRED` にし、新しい入力を禁止します。

```mermaid
stateDiagram-v2
    [*] --> FREE
    FREE --> PENDING: identityを書いて公開
    PENDING --> HELD: downの送信を受理
    PENDING --> UNKNOWN: 送信の結果が不明
    HELD --> UP_SUBMITTED: upのAPI受理
    UNKNOWN --> UP_SUBMITTED: upのAPI受理
    UP_SUBMITTED --> FREE: 回復情報の確認後
```

upが失敗した場合、slotは `HELD` か `UNKNOWN` のまま残します。

### API受理とゲームでの効果

- `PostMessageW` の成功は、queueへの投入を意味します。`SendInput` の戻り値は、挿入した件数です。どちらもゲームが受け取った証拠ではありません。
- 解放は `UP_SUBMITTED` と `TARGET_CONFIRMED` を分けて記録します。
- 確認できないtargetでは、未確認の表示を維持します。
- global入力では、既存のforegroundと利用者の操作検知の条件を維持します。利用者の物理的な押下を、所有入力として解放しません。同じキーの物理入力との混同が疑われる場合は停止し、自動で再armしません。

## Stop順序

| 段階 | 意味 | 言えないこと |
| --- | --- | --- |
| `STOP_REQUESTED` | 独立した受信経路が停止をlatchし、新しい仕事の受付を止めた | 送信中の呼出しがないこと |
| `DISPATCH_FENCED` | dispatch gate内で世代を失効させ、inflightを確認した | OSへ投入済みの入力を取り消せたこと |
| `RELEASE_SUBMITTED` | 所有入力のupをOSが受理した | 対象が解放を受け取ったこと |
| `TARGET_CONFIRMED` | 所有するテスト窓などで結果を観測した | 観測できないtargetでは、この段階に達しません |

- 世代・target・leaseの最終確認、`PENDING` の公開、OS呼出しは、同じdispatch gateの一区間で行います。
- 停止要求より先に区間へ入った呼出しは、最大1件です。これはinflightと記録し、完了後に解放します。
- 遮断の確定後、新しいdownとmoveは0件です。
- gateは、hold時間、モデル処理、ファイルIOをまたいで持ちません。holdは別のdeadlineで管理します。

```mermaid
sequenceDiagram
    participant S as 停止の要求元
    participant B as InputBroker
    participant L as 共有台帳
    participant O as OS
    S->>B: Stop要求
    Note over B: STOP_REQUESTED（受付停止）
    B->>B: gateで世代を失効、inflightの完了を確認
    Note over B: DISPATCH_FENCED
    B->>L: 押下中のslotを読む
    B->>O: 所有するupだけを送る
    O-->>B: APIの結果
    B->>L: UP_SUBMITTEDか、残留を記録
    Note over B: RELEASE_SUBMITTED
```

Guardianがgateの期限内に遮断を確認できない場合は、次の順で回復します。

1. 生成時に保持した正規のBroker process handleへ、終了を要求します。
2. handleがsignaledになったことを確認します。終了要求の成功だけでは、死亡とみなしません。
3. 確認できてから台帳を読み、所有入力のupを送ります。
4. 確認できなければ、解放せず `FAULT` にし、再armを禁止します。

Brokerが生きたままupを送ると、後から遅れたdownが届いて押しっぱなしになり得ます。そのため、この順序は変えません。

### 期限

- 初期値は現行と同じです。leaseは750ms、命令の古さは500ms、押下のTTLは1000ms、確認間隔は50msです。
- 観測期限は既存profileの値を継承します。通常は2秒です。明示した参照Campaign profileの値とは混同しません。
- 期限はGuardianの単調時計で発行します。Coreの受信時刻や通信の再受信で延長しません。
- heartbeatが届いても、観測の鮮度は更新しません。
- これらは検証する上限値です。性能の保証ではありません。

## 故障時の挙動

「静的」は現行コードを読んだ対応状況です。「pure model」「fake API」「Windows実観測」は、新しいBroker/Guardianについての証拠で、すべて未実施です。

| 故障 | 決定した挙動 | 静的（現行コード） | pure model | fake API | Windows実観測 |
| --- | --- | --- | --- | --- | --- |
| dispatch前のStop | down 0件 | 直前確認あり。一区間ではない | 未 | 未 | 未 |
| gate内でのStop | inflight 1件以下、遮断後のdown 0件 | gateなし | 未 | 未 | 未 |
| down後にCoreが死亡 | Brokerが解放 | 別構成（watchdogが台帳から解放） | 未 | 未 | 未 |
| down後にBrokerが死亡 | signaled確認後にGuardianが解放 | Brokerなし | 未 | 未 | 未 |
| Guardianが死亡 | Brokerは停止をlatchし、downを禁止して所有入力をupする | 親側にwatchdog死亡の監視は見当たらない | 未 | 未 | 未 |
| BrokerとGuardianが同時に死亡 | 保証外。次回起動はdirty markerから `RECOVERY_REQUIRED` | journalの状態で復旧要求 | 未 | 未 | 未 |
| 旧Tkとの競合 | 同じBrokerに集約。版不明は拒否 | 排他なし | 未 | 未 | 未 |
| PIDやHWNDの再利用 | 作成時刻とnonceで拒否 | HWNDとPIDのみ照合 | 未 | 未 | 未 |
| 期限の境界 | `>=` を境界条件として試験する | 失効は `now > expires` | 未 | 未 | 未 |
| upのAPI失敗、送信不明 | 台帳に残し、再arm禁止 | 例外時は残る。戻り値の失敗は消える | 未 | 未 | 未 |
| 古いboot、古いlease | 適用せず、SAFE_IDLEから開始 | 起動時は復旧要求 | 未 | 未 | 未 |
| 壊れたslot、部分的な書込 | 公開後の不整合は `RECOVERY_REQUIRED` | 台帳破損は診断して解放を見送る（#1045） | 未 | 未 | 未 |
| 通常queueの飽和 | 停止は別の経路で受け付ける | 未確認 | 未 | 未 | 未 |

境界の比較について補足します。現行は `now == expires` を未失効とします。新しい実装の試験は、Issue本文の指定に合わせて `>=` の境界を必ず含めます。現行より緩い判定にはしません。

## 代替案と不採用の理由

| 案 | 利点 | 不採用の理由 |
| --- | --- | --- |
| 現行のPython watchdogを流用する | 追加実装が少ない | Pythonが必須のままになります。Native側に監視の実体はありません |
| Coreが直接入力し、Guardianを置かない | processが少ない | Coreが死ぬと、解放する主体がいなくなります |
| Brokerとwatchdogを同じprocessにする | 台帳の共有が簡単 | 同じ故障で両方が止まります |
| 台帳をディスクJSONのまま使う | 再起動後も読める | gate内のfsyncとlockが停止を遅らせます。process間の更新も競合し得ます |
| Guardianが即時にupを送る | 解放が早い | 生きたBrokerの遅れたdownで、押しっぱなしになります |
| Named Mutexだけで排他する | 単純 | 未対応版や外部プログラムを制御できません |

## テスト方針

- 証拠は、静的、pure model、fake API、Windows実観測の4欄に分けます。ある欄の合格を、別の欄の合格にしません。
- #703と#704は、停止の状態機械と台帳を、OSなしのpure modelで試験します。slot公開の前後でのcrash、seqの再利用、二重ACKを含みます。
- #706と#707は、fake APIでAPI失敗、送信不明、gate内Stop、process死亡を注入します。
- #708は、旧TkとCoreの切替と、停止境界での切戻しを試験します。
- #709は、所有するテスト窓でkill-point、target再生成、lease境界を観測し、停止の各段階のp50/p95/p99/最大と全失敗を記録します。
- 現行の [`run_windows_safety_ci.py`](../../tools/run_windows_safety_ci.py) と既存のfail-safe試験は、Python経路の回帰検出です。新しいBroker/Guardianの受入を代替しません。

この資料の完了は、設計の記録だけです。独立レビューとWindows故障注入が終わるまで、新経路の実入力はONにしません。

## 公式資料

Issue #705本文が根拠として挙げた資料です。今回は内容を再取得していません。

- [PostMessageW](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postmessagew)
- [SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput)
- [WaitForSingleObject](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject)
- [TerminateProcess](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-terminateprocess)

## 未決事項

方式の未決はありません。次の項目は、実装と測定で確定します。

- 共有mappingのABI、slotの配置、atomicの順序（#707）。
- Brokerへの接続の認証とbootstrapの形式（#706、#708）。
- 追加processのRAM、CPU、起動時間（#667。未測定）。
- 確認できないtargetでの、利用者への表示と次の操作（#709）。
- 「静的照合で分かった弱点」を現行Python経路で直すかは、別Issueで判断します。
