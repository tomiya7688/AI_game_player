# Issue #1006: External Agentのtransport実行（local_http ほか）

Spec-Status: DESIGN_NEEDED

Depends-On: #568（PR 登録・検問、マージ済み）、#569（runner、マージ済み）

Decision-Gaps: local_ipc・app_server・sdk の通信仕様（下記「未決事項」1）。認証（local_token_ref）は別設計（下記「未決事項」2）。

Parent: #443。

## 目的

外部エージェントの実行経路を、現在の `cli_exec` 以外へ広げる。検問（`admit`）の `transport_unsupported` を、対応済みの transport から順に外す。本書は全体の方針と、最初のスライス（local_http）の設計を確定する。残りの transport は、仕様が決まるまで実装しない。

## 賢者ミスクへの寄与

判断機の外部エージェントは、CLI を起動するだけでは速度と接続先が限られる。ループバックの HTTP 経路を持てば、常駐する判断プロセスへ低い遅延で問い合わせられる。境界（検問・同意・期限・payload 上限）は変えないので、判断の安全性は保たれる。

## 現状調査

- transport の型は `TransportKind`（`src/ai_game_player/external_agent_registration.py`）に 7 種ある。実行できるのは `cli_exec` と、`remote_direct` の `provider_api` だけである。
- `ExternalAgentRegistry.admit`（同ファイル）は、`cli_exec` 以外を `transport_unsupported` で拒否する。`endpoint` は `local_http` のループバック URL だけを許す（`_validate` 相当の検査が同ファイル 365 行付近にある）。
- 実行は `ExternalAgentRunner.run`（`src/ai_game_player/external_agent_runner.py`）が担う。標準入力の上限、出力の上限、期限、取消、子プロセス木の停止を持つ。すべて `cli_exec`（Popen）前提である。
- `#568` の設計書は、`local_http`・`local_ipc`・`app_server`・`sdk` の実行を #1006 に割り当てている（`doc/design/issue-568-external-agent-registration.md`）。通信仕様は書かれていない。
- `#443` の判断機契約は、`transport_kind=local_http` に載せると定めている（`doc/design/issue-443-claude-cli-judge.md`）。よって `local_http` を最初に扱う理由がある。

## 手順（最初のスライス: local_http）

1. **transport の分岐**: `ExternalAgentRunner` の前段に transport ごとの実行器を置く。`cli_exec` は既存の経路をそのまま使う。`local_http` は新しい HTTP 実行器を使う。既存の `cli_exec` の振る舞いは変えない。
2. **検問**: `admit` の `transport_unsupported` は、`local_http` のときだけ外す。`endpoint` が登録されていない、またはループバックでないものは、登録時の検査で既に弾かれている。念のため `admit` でも同じ検査を通す。
3. **ループバック検査**: endpoint のホストは `127.0.0.1`・`localhost`・`::1` のいずれかに限る。`localhost` は名前解決の結果がすべてループバックであることを確かめてから使う。リダイレクトは追わない。
4. **要求**: 標準入力の payload を、そのまま HTTP の本文として POST する。ヘッダは `Content-Type: application/json` の固定値だけ。認証ヘッダは付けない（未決事項 2 の結論まで）。
5. **応答の上限**: 応答本文は `max_stdout_bytes` を超えたら打ち切り、`output_too_large` で返す。期限は `timeout_s` を全体に適用する。
6. **結果**: 成功は `ok`、期限超過は `timeout`、接続失敗は `connect_failed`、非 2xx は `http_error` で返す。例外にしない（runner の方針と同じ）。
7. **取消**: `cancel_event` が立ったら、接続を閉じて `cancelled` で返す。

## テスト（受入条件と対応）

テストはネットワークを使わず、ループバックの fake サーバーを一時的に立てて行う。

| 受入条件 | 試験 |
|---|---|
| local_http の正常系で応答が返る | fake サーバーが payload を受け取り、応答を返すことを確かめる |
| 非ループバックの endpoint は登録も検問も通らない | 外部 IP・名前解決で外部へ向く localhost を拒否することを確かめる |
| 期限超過は timeout で返り、例外にならない | 応答を遅らせる fake で、`timeout` と経過時間の上限を確かめる |
| 接続失敗は connect_failed で返る | 閉じたポートへ接続して確かめる |
| 応答の上限超過は打ち切られる | 上限を超える応答で `output_too_large` を確かめる |
| 取消で接続が閉じる | cancel_event を立てて `cancelled` を確かめる |
| cli_exec の既存試験が壊れない | 既存の `external_agent_*` 試験が通る |

計測は、fake サーバーに対する 1 回あたりの往復時間を、同じ負荷で 20 回測って記録する。実機の判断機の遅延は、この設計では測らない（未確認と書く）。

## 完了条件

- 未決事項 2 の結論（認証を付けない扱いの可否）が記録されている。
- `local_http` の手順・試験・計測が実装され、試験が通っている。
- 残りの transport は、本 Issue のコメントで仕様待ちと明記している。

## 代替案と不採用理由

- **transport を一度に全部実装する**: 通信仕様が未定のものを含むため、不採用。1 transport = 1 PR の方針（Issue 本文）に反する。
- **local_http の認証を省略せず、トークンを必須にする**: 認証の参照（`local_token_ref`）は課金・利用枠の確認が先で、本 Issue の範囲外のため不採用。
- **`cli_exec` の Popen に HTTP を混ぜる**: 子プロセス前提の期限・停止の仕組みを壊すおそれがあるため、不採用。

## 未決事項（所有者の判断が必要）

1. **local_ipc・app_server・sdk の通信仕様**。どの外部エージェントが、どの通信方式で応答するかが設計に無い。仕様が決まるまで、これらは実装しない。
2. **認証なしのループバック endpoint を許すか**。同じマシンの他のプロセスが呼べてしまう。許す場合は、データ区分を `local_http` で制限する必要がある。判断は所有者が行う。

## 範囲外・残件

- `auth_kind=local_token_ref` の扱い（未決事項 2 の判断後に別 Issue）。
- `desktop_workflow` は #444 の範囲。
- 判断機（#443）への接続は、`local_http` が動いた後の別 PR。
