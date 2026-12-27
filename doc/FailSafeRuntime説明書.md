# Fail-safe Runtime / OS Emergency Stop

## 目的

Issue #40 のFail-safe Runtimeは、Actionの意味や通常の入力妥当性ではなく、**上位AIや制御processそのものが壊れた場合にも入力権限を失効させる**ための実行基盤である。

安全層は次の順序で分離する。

```text
Recognition / Decision
  -> Action Safety (#22: 意味的リスク)
  -> SafetyGuard (#33: Action直前の決定論的hard guard)
  -> FailSafeRuntime (#40: lease / freshness / epoch / watchdog)
  -> Executor
  -> OS / Game
```

#40の基本式は次の通り。

```text
No fresh lease
or No fresh observation
or No valid target
or No healthy runtime
=> No input
```

LLM、GPU、Experience DB、semantic evaluatorは停止判断に必要ない。

## 状態

`FailSafeState` は4状態を持つ。

- `SAFE_IDLE`: 起動直後および正常終了後。入力不可。
- `ACTIVE`: 明示re-arm後かつleaseが有効な間だけ入力資格を持つ。
- `EMERGENCY_STOP`: ユーザーまたはSafety層による緊急停止。入力不可。
- `RECOVERY_REQUIRED`: crash、lease失効、capture/target/storage異常等を検出した状態。明示re-armまで入力不可。

起動時に `ACTIVE` を復元しない。前回journalが `ACTIVE` / `EMERGENCY_STOP` / `RECOVERY_REQUIRED` だった場合、新processは `RECOVERY_REQUIRED` から開始する。

## 明示re-arm

通常の `RunController` は起動時にrunning状態でも、`rearm_token=0` である。これは「処理ループを実行できる」ことと「OS入力権限を与えた」ことを分離するためである。

`RunController.start()` / `DecisionPipeline.rearm_safety()` の明示操作だけがtokenを増加させ、そのtokenを見たPipelineがFailSafeRuntimeをre-armする。

re-arm時には以下を新規発行する。

- control `epoch`
- `session_id`
- target PID / HWND binding
- short control lease

re-arm直後でもcapture freshnessは未成立であり、最初の新しいObservationを取得するまでOS入力は拒否される。

## Lease / heartbeat

既定のcontrol leaseは0.75秒である。親process内のdependency-minimal heartbeat threadがleaseを短周期で更新する。

外部watchdogも同じlease fileを読む。外部watchdogが `RECOVERY_REQUIRED` を書いた場合、親heartbeatはdisk stateを読み戻し、ACTIVEで上書きせず自身もRecoveryへ移る。

lease延長の規則（Issue #794）:

- heartbeat・`record_observation`・`complete_command`は、既に期限を過ぎたleaseを延長しない（`now > lease_expires_at`で`RECOVERY_REQUIRED/lease_expired`）。境界演算子はwatchdog・`check_command`と同じで、`now == expires`は未失効。延長できるのは初回leaseと明示rearmだけ。
- 初回leaseと明示rearmの期限は、journal保存の後、lease保存の直前に決める。watchdogはRuntime lockの外で起動し、起動中もheartbeatが更新する。起動が終わるまで`check_command`は拒否する。起動失敗は`RECOVERY_REQUIRED/watchdog_start_failed`（[設計](design/issue-794-observation-lease.md)）。
- heartbeat・`record_observation`・`check_command`・`complete_command`のlease書込は`AtomicJsonStore.replace_unless`による条件付き書込で、1回のcross-process lock内で読取→同一epochの停止状態か判定→書込を行う。読取と書込の間にwatchdogが書いたStopを`active`で上書きしない（lost update防止）。別epochの値は従来どおり無視・上書きする。同一epochで`state`が空・欠落した不完全なleaseも停止として扱う。初期化（`__init__`）・arm（`_arm_locked`）・遷移（`_persist_or_fail`）・watchdogの書込は無条件書込である。
- heartbeatは別の永続読取を持たず、lock内の読取・停止判定の後、書込直前にauthority時計で失効確認と延長を行う。更新から保存完了までは書込時間だけになる。
- heartbeat周期は開始時刻基準（monotonic）で、処理が0.25秒を超えたら待たずに次を始める。完了後に0.25秒待つ旧方式では、CPU-boundな認識処理とのGIL競合でI/Oが数百msに伸びた際、更新間隔が書込＋0.25秒＋次の読取となって0.75秒を超えた（CIの自然失敗2件、設計書`doc/design/issue-794-observation-lease.md`）。
- closeはjournal detailsに遷移前の`previous_state`/`previous_reason`を残す。

heartbeatは「processが生きている」信号であって、capture freshnessの代わりにはならない。

## Observation freshness

Observationは既定2秒で失効する。Pipelineが実際にsourceからObservationを取得した時だけ `record_observation()` を更新する。

したがってAI processとheartbeatだけが動き続けても、captureが停止した場合は入力できない。

## 有限な時間値の境界（Issue #669）

`FailSafeConfig` の5つの秒上限はPythonのint/floatによる有限正数、queue上限はboolを除く正整数に限定します。NaN・正負Infinity・bool・文字列は設定時に拒否し、poll間隔とleaseの既存大小条件を維持します。既定2秒の観測、0.75秒のcontrol lease、0.5秒のcommand age、Campaignの5秒観測期限を緩めません。

外部command復号と `check_command()` の直接typed入力は、issued_at / observation_atを比較へ渡す前に有限な数値として検証します。不正commandは `invalid_command_timestamp` で拒否し、受理sequence・inflight・観測時刻を前進させません。有限だが古い時刻の既存拒否理由は保持します。command内の0は未観測の表現として復号できますが、入力許可には既存の新しい観測が必要です。

`record_observation()` は有限正数と既存の未来許容条件を検査し、不正時は受理済み時刻を変更せずRecoveryへ移します。外部watchdogもlease fileの期限と観測時刻の非有限・非数値を拒否し、`invalid_lease_timestamp` として期限を0へ失効させます。これはPython互換Runtimeの防御で、Rustの安全停止（#667）やNative ABIの新たな実装証拠ではありません。

時計はOS起動起点の `fail_safe_clock()` の秒基準で、壁時計の変更に左右されません（[Issue #1159の設計](design/issue-1159-lease-monotonic.md)）。有限の現在時刻を返すtrusted providerを前提とします。任意に壊れたclock callback全体、他のID/sequence/ledger objectの包括的schema再設計は今回の成果物に含めません。入力なしの実Runtimeで、1000秒の観測→1003秒のheartbeat後も正常設定はstale拒否、NaN設定は構築時拒否、NaN commandは不受理のまま正常commandを受理できることを回帰確認します。実OS入力・Windows watchdog連携は対応CIで検証します。

## Command contract

各OS入力直前に `FailSafeCommand` を生成し、次を検証する。

1. runtimeがACTIVEか
2. control leaseがfreshか
3. Observationがfreshか
4. epochが一致するか
5. command ageが上限内か
6. commandが最新Observationへbindされているか
7. sequenceが単調増加しているか
8. target PID / HWNDがre-arm時と同じか
9. session_idが一致するか
10. in-flight queueが上限内か

同じ候補Actionをゲーム上の必要性から繰り返すことは許可する。replay防止はstableな`action_id`の永久denyではなく、`epoch + sequence + issued_at + observation_at` で行う。

## Target validation

#33 SafetyGuardはAction直前にHWND/PID/foreground/client areaを検証する。#40はさらにre-arm時のPID/HWNDをcontrol epochへbindし、command時に同じtargetであることを要求する。

外部watchdogはWindowsでHWNDが同じPIDへ所属しているかも独立確認する。target processまたはwindowが失われれば `RECOVERY_REQUIRED` へ移る。

## Input Ledger / hold TTL

`InputLedger` はheld key / mouse buttonを別processから読めるatomic JSONへ保存する。

OSへkey-down/mouse-downを送る**前**にledgerへ記録する。これにより、ledger記録後にcrashした場合は余分なkey-upが起こり得るが、OSへdownを送った後にledgerが無い状態は作らない。

各entryはTTLを持つ。親processが生きていてもTTL超過したheld inputを外部watchdogがreleaseする。Emergency Stop / Recovery / parent lossではTTLを待たず全releaseする。

## Out-of-process watchdog

re-arm時にAI processとは別processでwatchdogを起動する。

開発時:

```text
python -m ai_game_player --failsafe-watchdog <state-dir>
```

PyInstaller bundle時:

```text
Kadoka.exe --failsafe-watchdog <state-dir>
```

watchdog pathはGUI、LLM、GPU、OCR、semantic providerをimportせず、Python標準ライブラリとOS APIだけで動作する。

監視対象:

- owner PID
- target PID
- Windows target HWND/PID association
- lease expiry
- Observation expiry
- Input Ledger TTL

親AI processをkillしてcleanup callbackが一切走らなくても、watchdog自身がlease/owner lossを検出してheld inputをreleaseする。

## Crash-consistent state

`AtomicJsonStore` は次の順序でcritical stateを更新する。

1. 同directoryのtemporary fileへwrite
2. flush
3. file `fsync`
4. `os.replace` でatomic replace
5. 対応OSで可能ならdirectory `fsync`

対象:

- `journal.json`: critical runtime state / reason / epoch
- `lease.json`: current lease / freshness / target / sequence
- `input_ledger.json`: held input

storage writeが失敗した場合はfail-openせず `RECOVERY_REQUIRED` へ移り、入力解放を試みる。

## Local Windows / remote Windows共通contract

現在の実装はlocal Windows Executorへ直接接続するが、lease/command contract自体はcontrollerの言語や配置に依存しない。

Linux controller -> Windows input agent構成でも、Windows側agentが次を所有すれば同じcontractを使える。

- epoch/session
- short lease
- latest Observation timestamp
- target PID/HWND
- command sequence/age
- Input Ledger
- watchdog

remote通信断はheartbeat/lease lossとして扱い、自動再開しない。

## Failure injection CI

専用 `fail-safe-ci` でUbuntu/Windowsの両方を検証する。

### Runtime contract

- startup SAFE_IDLE
- explicit re-arm
- restart後RECOVERY_REQUIRED
- stale epoch/session/sequence/command age/Observation rejection
- queue bound
- target mismatch
- capture freshness loss
- storage write failure
- Input Ledger TTL

### Out-of-process failure injection

- owner process kill
- simulated OOM相当のparent突然死
- network/heartbeat loss
- capture freshness loss
- target process loss
- held input TTL expiry

実OOMをCI runnerへ発生させること自体はrunner破壊につながるため、OOMケースは「親processがcleanupなしで突然終了する」という安全上同じ境界をprocess killで注入する。

## #33との境界

`SafetyGuard`はAction内容、座標、system key、rate/repeat/session、target foreground等を同期的に検査する。

`FailSafeRuntime`はAI processの外側まで含むcontrol authorityの生存性を検査する。

どちらか一方がallowしても、他方がblockならOS入力しない。

## #56との境界

Issue #56 Hybrid / Native Runtimeでは、このcontractのうち高頻度・OS密着部分をC++ Native Runtimeへ移す余地がある。

#40ではまず言語に依存しないstate/lease/command契約とfailure semanticsを固定する。Native化しても次の性質は変更しない。

- startup fail-closed
- short lease
- explicit re-arm
- stale/replay rejection
- held input TTL
- out-of-process supervision

## 保証しないもの

電源断そのものの最中にkey-up callbackを実行できることは保証しない。OSが停止している間のcleanupは不可能である。

保証対象は、OSが稼働している限りAI/controller processがcrash/OOM/deadlock/通信断してもleaseを更新できないため入力権限が失効し、独立watchdogがrelease処理を行うことである。


検証用heartbeat診断は`runtime.configure_heartbeat_diagnostics(enabled=True)`を初期化前に明示指定した場合だけ有効です。通常は無効で、診断用clock取得・file書込・snapshot生成を行いません。`runtime.heartbeat_diagnostic_snapshot()`はRuntime lockを取らず、直近8件の完了heartbeatと進行中1件を32KiB未満の固定numeric/enum metadataとして返します。entry/Runtime-lock取得/persisted-read/renewal/lease-writeのmonotonic時刻と固定結果（`lease_expired`を含む）を記録します。schema_version 2では`summary`に更新数、前回heartbeat期限に対する保存完了の余裕ms（min/p05/p50、main thread更新を含まない下限）、1回のheartbeat処理時間ms（entry→完了、p50/p95/max。開始間隔ではない）、負の余裕件数を持ちます。`tools/run_2048_campaign.py --save-heartbeat-diagnostics`はepisode close前にこれを`heartbeat_lease_budget`の1行JSONで出力します（成功runでも出力、判定には使わない）。wall Unix値は既存renew処理が既に一度取得した値と元のlease期限だけを複製し、追加でauthority用`self.clock()`を呼びません。失敗処理ではcloseが単一lease/journalを書き換える前にsnapshotを取得します。

この診断は0.75秒の制御lease、5秒の観測期限、Stop/epoch/fence、fsync/atomic publication、heartbeat周期を変更しません。保存はmemoryだけで、進行中のlock/read/write待ちを調べるためのものです。OOM・不正metadata・診断時計後退は診断なし/clock_invalidへ落とし、元の返り値や例外を置き換えません。記録処理自体は少量のCPU時間を加えるため、Windowsの期限失効原因やI/O遅延の解決をこのコードだけで証明したとは扱いません。
