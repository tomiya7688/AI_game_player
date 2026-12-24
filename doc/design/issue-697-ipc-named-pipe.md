# 制御用と停止用のローカルNamed Pipe（Issue 697）

- 目的: Coreと他プロセスを結ぶbytes通信路を、control用とstop用の2本に分け、現在のWindowsログオンに限定して、期限と寿命を閉じた形で用意します。
- 状態: 実装済み（byte transportだけです。認証、状態機械との接続、実入力は未実装です）。
- 最終確認日: 2026-12-24
- 関連: Issue #697（親 #665 / #680）、[core-ipc/v1 codec](issue-695-core-ipc.md)、[停止優先の状態機械](issue-696-runtime-state.md)、後続 #698 / #699、[実装](../../core/rust/src/ipc_windows.rs)、[試験](../../core/rust/tests/ipc_windows.rs)。

## 賢者ミスクへの寄与

人間の「止めて」がCoreへ届くための土台です。ほかの通信の渋滞や、別人のプロセスの邪魔を避けます。
stop用の通り道はcontrol用と別なので、control側が止まっていても停止要求を運べます。
ゲームの判断は変えません。停止の実行と認証は後続の層が担い、この変更だけでは安全完成とは呼びません。

## 範囲

含むもの: `core/rust/src/ipc_windows.rs`、`core/rust/tests/ipc_windows.rs`、`Cargo.toml`の依存、`lib.rs`の公開宣言、CIのWindows実行です。

含まないもの: 認証の計算、role判定、状態機械、OS入力、Qt、Python側のclientです。
読んだ`Envelope`は未認可です。このmoduleはCommandを実行しません。

## 公開型と入出力

| 型・関数 | 内容 |
|---|---|
| `LogonSid::current()` / `LogonSid::parse(text)` | 現在のtokenのlogon SID。`parse`は`S-1-5-5-X-Y`の形だけを受けます |
| `BootNonce::generate()` / `from_bytes(bytes)` | OSのCSPRNG（`BCryptGenRandom`）から128 bit。`from_bytes`はlauncherが引数で伝えた値を使います（#698） |
| `pipe_name(nonce, channel)` | `\\.\pipe\Kadoka.<32桁hex>.control` または `.stop` |
| `PipePair::bind(sid, nonce)` | 2本とも作れた時だけ成功し、`control`と`stop`を返します |
| `PipeChannel::accept(deadline)` | 1 peerの接続を待ちます |
| `read_frame(deadline)` / `write_frame(envelope, deadline)` | #695のframeを1件読み書きします |
| `handshake_complete()` | auth層が認証後に呼び、2秒の期限を外します |
| `available()` | 待たずに受信済みのbyte数を返します（`PeekNamedPipe`）。失敗は切断です（[#699](issue-699-rust-runtime.md)） |
| `peer()` / `server_peer(handle)` | 相手processのhandle、token、SID |
| `canceller()` / `disconnect()` / `close()` | 別threadからの中断、切断、終了 |

Issueの`read_frame(channel, deadline)`は、channelを値として持つ`PipeChannel`のmethodにします。
`control`と`stop`が別々の所有物になるため、片方の読込待ちが他方を塞ぎません。

## 構成と手順

```mermaid
flowchart LR
  L["LogonSid と BootNonce"] --> B["bind: control作成"]
  B --> S["bind: stop作成"]
  S -->|失敗| X["controlも閉じて全体失敗"]
  S --> A["accept"]
  A --> H["長さ4 byte"]
  H --> C{"1..65536"}
  C -->|範囲外| D["切断"]
  C --> R["本文をちょうど読む"]
  R --> E["decode_frame"]
```

1. `CreateNamedPipeW`は、instance数1、handle非継承で呼びます。
   - open mode: `PIPE_ACCESS_DUPLEX`、`FILE_FLAG_OVERLAPPED`、`FILE_FLAG_FIRST_PIPE_INSTANCE`
   - pipe mode: `PIPE_TYPE_BYTE`、`PIPE_REJECT_REMOTE_CLIENTS`
2. 読込bufferは、channelごとに65540 byteを`bind`の時点で確保します。長さは本文を読む前に検査し、受信で追加確保しません。
3. 1回の非同期I/Oは関数の中で閉じます。期限切れか中断では`CancelIoEx`の後、`GetOverlappedResult(wait=TRUE)`で完了を待ってから戻ります。そのため`OVERLAPPED`と借用bufferは、I/O完了まで生存します。
4. handleは`OwnedHandle`が1回だけ閉じます。`close`は所有権を取るので、読込中のchannelを閉じるコードはコンパイルできません。中断は`Canceller`が専用eventを立てて行います。

## アクセス制御と根拠

DACLは`D:P(A;;0x100083;;;<logon SID>)(A;;0x100083;;;SY)(A;;RC;;;OW)`です。

| 項目 | 内容 |
|---|---|
| `0x100083` | `FILE_READ_DATA`、`FILE_WRITE_DATA`、`FILE_READ_ATTRIBUTES`、`SYNCHRONIZE` |
| `OW`（OWNER RIGHTS） | 所有者が暗黙に持つDACL変更権を、`READ_CONTROL`へ絞ります。権限は追加しません |
| `D:P` | 継承ACEを受けない保護DACLです |

公式仕様で確認した内容です（2026-12-24に取得）。

- [Named Pipe Security and Access Rights](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights): DACLを指定しない場合、EveryoneとAnonymousに読取が付きます。`FILE_GENERIC_WRITE`は`FILE_CREATE_PIPE_INSTANCE`を含むため、個別の権利を使います。遠隔と別のterminal services sessionを防ぐには、DACLにlogon SIDを使います。
- [CreateNamedPipeW](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-createnamedpipew): `FILE_FLAG_FIRST_PIPE_INSTANCE`は2個目以降の作成を`ERROR_ACCESS_DENIED`にします。`PIPE_REJECT_REMOTE_CLIENTS`は遠隔clientの接続を自動で拒否します。

同じ理由で、clientは`GENERIC_WRITE`ではなく個別の権利で開く必要があります。
logon SIDがtokenに無い場合は、user SIDや既定DACLへ落とさず`bind`を失敗させます。

パイプ名の乱数は衝突と先回りを避けるためのもので、認証ではありません。
同じlogonの悪意あるprocessは接続でき、instanceを占有できます。認証は#698が担います。

## 失敗時の扱い（fail closed）

| 条件 | 返すError | 接続 |
|---|---|---|
| どちらかのpipeを作れない | `Os` | 2本とも閉じる |
| frame境界で0 byteのまま期限切れ（認証後） | `Timeout` | 維持 |
| frameの途中で期限切れ | `Timeout` | 切断 |
| 認証前の2秒を超過 | `Timeout` | 切断 |
| frameの途中でpeerが閉じた | `PartialFrame` | 切断 |
| frame境界でpeerが閉じた | `Disconnected` | 切断 |
| 受信した長さが0か65536超、codecの拒否 | `Protocol` | 切断 |
| 書込みの失敗や期限切れ | 理由ごと | 切断 |
| `Canceller`で中断 | `Closed` | 切断し、以後も`Closed` |
| 接続中の`accept` | `AlreadyConnected` | 既存の接続を維持 |

認証前の2秒は、次の`read_frame`、`write_frame`、`handshake_complete`で判定します。呼び出しの無い放置接続を自動では切りません。

切断後は、呼び出し側が明示して`accept`するまで次のpeerを受けません。
その間の接続は`ERROR_PIPE_BUSY`になるため、clientは期限内で再試行します。
`Error`の表示には、パイプ名、nonce、本文を含めません。

## peer情報

接続のPIDからprocess handleを開き、そのtokenのuser SIDとlogon SIDを返します。
PIDはclientの自己申告ではなくOSから取ります。
ただし情報の取得だけでは認証成功にしません。接続直後にclientが終了してPIDが再利用される可能性は残り、判定は#698が行います。

## 依存

| 対象 | 版 | 取得元 |
|---|---|---|
| windows-sys（Windowsだけ） | 0.61.2 | crates.io |
| windows-link（windows-sysの依存） | 0.2.1 | crates.io |

`lib.rs`の`forbid(unsafe_code)`は、crate全体から`protocol`と`runtime_state`の各moduleへ移します。
`unsafe`を許すのは`ipc_windows`だけで、`clippy::undocumented_unsafe_blocks`で理由の記載を検査します。

## テストと受入条件

```bash
cd core/rust
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --lib --test ipc_windows
```

CIはWindowsの既存job`Windows platform gate (no live input)`で、clippyと試験を走らせます。
ubuntuのjobは`ipc_windows`をcompileしないためです。job名と必須チェックは変えません。

先回りの失敗は、相手のinstance数が1なら`ERROR_PIPE_BUSY`、空きがあれば`ERROR_ACCESS_DENIED`です。
どちらも`bind`全体が失敗します。

| 受入条件 | 試験 |
|---|---|
| 自分のlogonで2本の読み書き | `own_logon_round_trips_on_both_channels` |
| DACLがlogon SIDとSYSTEMだけ | `dacl_grants_only_logon_system_and_restricted_owner` |
| 別SIDは拒否 | `other_logon_sid_is_denied` |
| 先回りした同名pipe | `squatted_name_fails_whole_bind` |
| `GENERIC_WRITE`で開くclientは拒否 | `generic_write_is_not_granted_to_clients` |
| 最大長と連続frameの切り出し | `maximum_length_frame_is_read_from_the_stream` |
| 読まない相手への書込みの期限切れ | `write_to_a_stalled_reader_times_out` |
| logon SIDの形の検査 | `logon_sid_accepts_only_logon_sessions` |
| 遠隔拒否flagの指定 | `server_pipe_mode_rejects_remote_clients` |
| 同じPCの遠隔経路の拒否（DACLによる拒否を含む） | `remote_path_is_rejected` |
| 期限前に満了した待機の待ち直し | `early_wait_expiry_is_retried_until_the_deadline` |
| 発行済みの書込みの中断 | `pending_write_is_cancelled` |
| 65537長を確保なしで拒否 | `oversize_length_is_rejected_without_allocation` |
| 途中切断 | `disconnect_mid_frame_is_partial_frame` |
| 期限と認証前2秒 | `deadlines_fail_closed` |
| control停止中のStop echo | `stop_channel_is_independent_of_blocked_control` |
| 接続の差し替え禁止 | `connected_channel_is_not_replaced` |
| peer情報 | `peer_information_comes_from_the_os` |
| close/cancel 100回でhandle増加0 | `cancel_and_close_do_not_leak_handles` |

## 制約と残件

- 実際の別ユーザーや別logon sessionからの接続試験は未達です。存在しないlogon SIDだけを許すDACLで、OSのaccess checkが拒否することを代わりに確認します。
- 実際の遠隔接続は未検証です。`\\localhost\pipe\`経由の拒否はDACLだけでも成立し得ます。そのため、本体pipeでflagが効いた証拠にはしません。
- 整合性ラベル（integrity label）は指定していません。低整合性のprocessは既定で書込みできませんが、worker隔離の境界は#698と後続で扱います。
- 同じ権限のmalware全体は防げません。
- QtやPythonのclientは、`0x100083`の個別権利で開く必要があります。対応は各clientの実装時に行います。
- IPCの遅延や常駐時のresourceの測定は#699以降です。

## 完了条件

権限制限と2系統transportの故障試験が揃い、上のコマンドが終了コード0になることです。
OS APIと安全境界の変更のため、独立レビューを必須にします。

## 未決事項

ありません。
