# Issue #1159: lease期限を壁時計の変更に左右されない時計で判定する

- 目的: 壁時計が戻っても進んでも、lease切れの停止を遅らせないことです。
- 状態: 実装済み（2026-12-26）。
- 関連: [Fail-safe Runtime説明書](../FailSafeRuntime説明書.md)

## 問題

本体と外部watchdogは、`time.time()` で作った期限を `time.time()` と比べていました。
壁時計が1時間戻ると、停止が1時間遅れます。

## 時計

lease・観測期限・command age・保持入力のTTLは `fail_safe_clock()` で作り、同じ時計で判定します。

| OS | 使う時計 | 別プロセスでの基準 | 休止中の時間 |
| --- | --- | --- | --- |
| Windows | `GetTickCount64` | OS起動からで共通 | 含みます |
| Linux | `CLOCK_BOOTTIME` | OS起動からで共通 | 含みます |
| その他 | `CLOCK_MONOTONIC` | OS起動からを前提（未検証） | OSによります |

前提は次のとおりです。

- 本体とwatchdogは、同じOS・同じ起動の上で動きます。Linuxのtime namespaceを分けた構成は対象外です。
- Pythonの `time.monotonic()` は基準点が未定義と文書にあるため、OSのAPIを指定します。
- Linuxの `CLOCK_MONOTONIC` は休止中に進みません。復帰後の停止が今より緩むため、`CLOCK_BOOTTIME` を使います。
- Windowsの分解能は約16msです。lease 0.75秒に対して小さい値です。
- 子プロセスの読取値が親の前後の読取値に挟まれることを `tests/test_fail_safe_lease_clock.py` で確認します。

根拠は次のとおりです。

- 別プロセスで基準が共通であることは、上記の試験がCIのWindowsとUbuntuで実測します。
- 休止中の時間を含むことは、実測していません。根拠はMicrosoft Learnの `GetTickCount64` と、Linuxの `clock_gettime(2)` の `CLOCK_BOOTTIME` の説明です。

時刻を渡す側の契約は次のとおりです。

- `record_observation(observed_at)` と `FailSafeCommand.issued_at` は、`fail_safe_clock()` の基準で渡します。
- Windowsの `time.monotonic()` は同じ基準とは限りません。frameの取得時刻を渡す後続の作業では、この時計で取得します。

journalの `timestamp` は人が読む記録なので、壁時計のままです。

## 古い状態ファイル

形式名を `kadoka-control-lease/v2` と `kadoka-input-ledger/v2` に上げます。

| 状態 | 動作 |
| --- | --- |
| activeなleaseがv2でない | `unsupported_lease_schema` で停止し、入力を解放します |
| leaseの `updated_at` が現在より未来（再起動など） | `lease_clock_mismatch` で停止します |
| leaseの `updated_at` が欠落・非数値 | `invalid_lease_timestamp` で停止します |
| 台帳がv2でない | 全エントリを期限切れとして解放します |
| 旧版watchdogがv2のleaseを読む | 期限が壁時計より小さいため、`lease_expired` で停止します |

heartbeat診断の `*_unix_seconds` 項目は、名前を互換のため残し、値は `fail_safe_clock()` の秒です。

診断の余裕は、期限と、更新から保存完了までの経過時間の差で求めます。
経過時間は、Linuxでは `CLOCK_BOOTTIME` で測り、休止中の時間を含めます。
Windowsなど `CLOCK_BOOTTIME` の無いOSは `time.monotonic_ns()` のままです。
Windowsでこの値が休止中の時間を含むかは未確認のため、休止をまたぐ更新では余裕が過大になる可能性があります。
影響は診断値だけで、停止判定には使いません。

## 対象外

- 観測時刻をframe取得時刻にする件（後続）と #794。
- 過去の固定成果物を読む `tools/export_fixed_failure_artifacts.py` は、v1のままです。
