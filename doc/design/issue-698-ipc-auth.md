# 非公開bootstrapと役割別・系統別の相互認証（Issue 698）

- 目的: 秘密を非公開の継承pipeで渡し、control用とstop用の接続を相互認証して、役割と系統ごとに使える命令を限定します。
- 状態: 実装済み（認証と認可の層だけです。Coreの常駐process、OS入力、Qtのclientは未実装です）。
- 最終確認日: 2026-12-24
- 関連: Issue #698（親 #665 / #680）、[core-ipc/v1 codec](issue-695-core-ipc.md)、[停止優先の状態機械](issue-696-runtime-state.md)、[Named Pipe](issue-697-ipc-named-pipe.md)、[認証の実装](../../core/rust/src/ipc_auth.rs)、[bootstrapの実装](../../core/rust/src/bootstrap.rs)。

## 賢者ミスクへの寄与

人間の「止めて」と「始めて」を、正しい相手からだけ受け取るための土台です。
秘密を知らないprocessの命令や、別のセッションから写した認証を拒否します。
stop用の接続はcontrol用と独立して認証するので、control側が詰まっても停止要求を運べます。
ゲームの判断は変えません。認証できた相手でも、入力の許可は別の層が判断します。

## 範囲

含むもの: `bootstrap.rs`（record形式、Windowsの受け渡し）、`ipc_auth.rs`（handshake、session、認可表）、試験、golden、CIのWindows実行です。

含まないもの: OS入力、状態機械の変更、Coreの実行file、本番のlauncher（QtのUI）、workerの隔離（#235）、Input Brokerの権限（#706）です。

## 入出力

### BootstrapRecord

匿名pipeで渡す固定長binaryです。整数はlittle-endianです。

| 部分 | byte数 | 内容 |
|---|---|---|
| magic | 4 | `KDBS` |
| version | 1 | 1 |
| count | 1 | 1または2 |
| boot | 16 | `expected_core_boot16`。全recordで同じ |
| key_id | 16 | 鍵の識別子 |
| role | 1 | CONTROL=1、RESULT=2 |
| channels | 1 | bit0=control、bit1=stop |
| secret | 32 | HMACの鍵 |
| peer_handle | 8 | 継承した相手process handleの番号 |
| peer_create_time | 8 | 相手processの生成時刻（FILETIME） |

`boot`以降の82 byteを`count`回並べます。不足、余り、未知の値、同じrole・鍵・handleの重複は拒否します。
RESULTの`channels`はcontrolだけを許します。

### 認証

`authenticate(connection, authority, clock)`は`AuthenticatedPeer`だけを返します。
`authority`はbootstrapから作る`IpcAuthority`で、接続をまたぐ状態を持ちます。
`AuthenticatedPeer`の作成はこのmoduleだけができ、複製できません。
相手のprocess handle、生成時刻、logon SID、boot、session、role、channel、連番を持ちます。

## 手順

### 受け渡し（Windows）

```mermaid
flowchart LR
  A["launcherが秘密を生成"] --> B["匿名pipeへrecordを書き、書込み端を閉じる"]
  B --> C["STARTUPINFOEXのhandle一覧で読取り端と相手handleだけを継承"]
  C --> D["Coreがargvのhandle番号から受け取る"]
  D --> E["pipe種別、長さ、相手の生成時刻を検査"]
```

1. 子の起動より前にrecordを書いて書込み端を閉じます。Coreの読込みは待ちません。
2. bootstrapが起動引数へ足すのはhandle番号だけです。パイプ名の非秘密の乱数は、launcherが引数で渡し`BootNonce::from_bytes`で使います。秘密はargv、環境変数、disk、logへ出しません。
3. Coreは受け取ったhandleを非継承にし、読み終えたpipeを閉じます。
4. 子の標準handleは無しにします。Coreの出力は子の側で別に用意します。

### handshake

1. 全体の期限は2秒です。開始から2000 ms以上は失敗にします。
2. `HELLO`で、接続の系統、role、鍵が許す系統、相手processを検査します。
3. Coreがsessionとnonceを乱数から作り、`CHALLENGE`を返します。`AUTH`が通るまでactiveにしません。
4. `AUTH`のboot、session、MACを検査します。challengeは成否にかかわらず1回で使い切ります。
5. `AUTH_OK`を返し、認証前の期限を外します。

### MAC

transcriptは145 byteの固定順です。hexはdecodeした生のbyte列にします。

`"kadoka-ipc/v1" 0x00 boot16 key_id16 session16 role channel join_present join16 client_nonce32 server_nonce32`

`join`が無い時は`join_present`が0で、`join16`は0です。
server MACは`HMAC-SHA256(K, "server" 0x00 transcript)`、client側は`"client"`です。
MACの比較は`hmac` crateの`verify_slice`（定数時間）を使います。

### 接続の組み合わせ

| role | channel | join | 結果 |
|---|---|---|---|
| CONTROL | control | null | 新しいsessionを作ります |
| CONTROL | stop | activeなCONTROLのsession | 参加します。同じ鍵と同じ相手processが必要です |
| RESULT | control | null | worker用の独立したsessionを作ります |
| その他 | | | 拒否します |

- 認証待ちは系統ごとに1件、合計2件です。control側が2枠を使ってstop側を塞げないようにします。
- 同じ鍵・同じ系統のactiveは1件です。
- 使った`client_nonce`を直近32件記録して拒否します。再送の拒否はこれだけに頼りません。古い`AUTH`は新しい`server_nonce`と合わないため失敗します。
- controlの切断はsessionを失効させ、同じsessionのstop接続も失効させます。
- stopの切断はstopの枠だけを空けます。CONTROLの切断では、同じsessionを持つ呼び出し側が`set_channel(false)`で停止をlatchします。
- RESULTの切断は状態機械の接続状態へ反映しません。`disconnect`はroleとsessionを返し、呼び出し側が区別します。

### 認証後の認可

| role / channel | 受け付けるtype |
|---|---|
| CONTROL / control | `GET_STATUS`、`SUBSCRIBE_STATUS`、`PING`、`REQUEST_TICKET`、`REQUEST_START`、`REQUEST_REARM` |
| CONTROL / stop | `REQUEST_STOP`、`PING` |
| RESULT / control | `WORKER_RESULT`、`PING` |

- bootとsessionの一致、activeなことを毎回確認します。
- `sequence`は増加だけを受けます。`REQUEST_STOP`は例外で、連番や世代が古くても受けます（#696と同じ扱い）。
- 命令は`AuthorizedCommand`にします。親期限は受信時刻に`deadline_budget_ms`を足した値です。
- 認可は入力の許可ではありません。開始と停止の条件は#696の状態機械が判定します。
- Brokerの権限はこの表へ暗黙に足しません。#706の別のschemaと表で扱います。

## fail-closed

| 条件 | 結果 |
|---|---|
| bootstrapのEOF、不足、余り、未知の値 | 鍵を作らず、権限はありません |
| 乱数の取得失敗 | `CHALLENGE`を返しません |
| 相手のPID、生成時刻、logonの不一致 | 拒否して切断します |
| 2秒の超過、MAC不一致、header不一致 | 仮のsessionを捨てて切断します |
| lockが壊れた（poison） | 認証と認可を拒否します |

同じ権限のmalwareがmemoryを読むことやhandleを盗むことは防げません。

## ID の文字種の確認

#695の本文は「ASCII英数+._-」です。実装済みの扱い（`+`を許さない）を維持します。

- 本文は「本文長+UTF8 JSON object」のように`+`を連結の意味でも使っています。
- repositoryで`+`を許すschema（plugin capability manifest、stage envelope）は、文字class`.+_-`を明記しています。
- 後から許可を広げても、既存の送信側は壊れません。逆に狭めると壊れます。
- MACのtranscriptはIDを含まないため、この判断はMACのgoldenを変えません。

## 判断と理由

- 認証は通信と分けた状態（`begin`、`finish`）にします。pipeが無いLinuxでも試験でき、lockをI/O中に持たないためです。
- 時計と乱数は注入します。期限の境界とgoldenを実時間に依存せず確認できます。
- 相手の照合はPIDだけでなく生成時刻も使います。Coreが相手handleを持つ間、そのPIDは再利用されません。
- 受け取り関数は`unsafe`にします。argvの番号がどのhandleかは型で保証できないためです。

## 依存

crates.ioから取得し、`=`で版を固定します。

| crate | 版 | 用途 |
|---|---|---|
| hmac | 0.13.0 | HMACと定数時間比較 |
| sha2 | 0.11.3 | SHA-256 |
| getrandom | 0.4.4 | OSの乱数 |

次は上の3件の推移依存です。版は`Cargo.lock`で固定します。

| crate | 版 |
|---|---|
| block-buffer | 0.12.3 |
| cfg-if | 1.0.5 |
| cmov | 0.5.4 |
| const-oid | 0.10.3 |
| cpufeatures | 0.3.2 |
| crypto-common | 0.2.2 |
| ctutils | 0.4.9 |
| digest | 0.11.3 |
| hybrid-array | 0.4.16 |
| libc | 0.2.192 |
| r-efi | 7.2.0 |
| typenum | 1.20.1 |

## テスト

goldenは[fixture](../../core/rust/tests/fixtures/ipc_auth_v1_golden.json)に置き、QtとRustで共用します。
値はIssueの表から写し、Python標準の`hmac`で独立に再計算して一致を確認しました。

```bash
cd core/rust
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
```

| 受入条件 | 試験 |
|---|---|
| transcriptとMACのgolden | `transcript_and_macs_match_the_shared_golden` |
| serverの経路がgoldenを再現 | `authority_reproduces_the_golden_exchange` |
| session、role、channel、joinの改変 | `any_tampered_binding_fails` |
| 別server、旧`AUTH`の再送 | `foreign_server_and_replayed_auth_are_rejected` |
| 2秒の境界 | `handshake_budget_ends_at_two_seconds` |
| 組み合わせ、鍵、相手の不一致 | `only_listed_combinations_and_the_expected_peer_pass` |
| 認証待ちと接続の上限 | `pending_and_active_slots_are_bounded` |
| 認可表、RESULTのRearm拒否 | `each_role_and_channel_has_its_own_allow_list` |
| stop未接続のRearm拒否、切断で失効 | `rearm_needs_both_channels_and_disconnect_revokes` |
| transportを通す認証と失敗時の切断 | `authenticate_closes_the_connection_on_failure` |
| 秘密の非表示 | `debug_output_never_contains_the_secret` |
| recordの不足と余り | `bootstrap_records_are_strict` |
| stopだけの切断で停止し、sessionは残る | `losing_the_stop_channel_latches_but_keeps_the_session` |
| 実際の子processへの継承と相互認証、一覧外handleの非継承、切断後の再接続と失効 | `inherited_bootstrap_authenticates_the_launching_process` |
| EOFと途中終了 | `bootstrap_eof_and_child_crash_grant_nothing` |
| 相手handleの生成時刻と種別、受け取り後の非継承 | `receive_checks_the_peer_handle_and_stops_inheritance` |

## 残件

- OS境界と暗号境界の独立レビューは未実施です。Pull Requestで実施します。
- 本番のlauncher、Coreの実行file、Qtのclientは後続です。
- pipeは系統ごとに1 instanceです。workerが`control`を使うとUIと同時に接続できません。worker用の経路は後続で決めます。
- 同じprocessの別threadが、handle一覧を使わずに子を起動すると、継承可能なhandleが漏れる可能性があります。本番のlauncherは全ての起動で一覧を指定してください。
- 秘密をmemoryから消去する処理は入れていません。
- `ipc_bootstrap`の認証だけは、製品の2秒の期限を実時間で使います。期限の境界は偽の時計の試験で確認します。

## 完了条件

相互認証、sessionへの参加、役割の分離、切断時の失効が、正負の試験とgoldenで一致することです。
認証済みは入力の許可を意味しません。

## 未決事項

ありません。
