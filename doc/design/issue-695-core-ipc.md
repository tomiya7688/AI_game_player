# core-ipc/v1の厳密codec（Issue 695）

- 目的: Rust Coreと他プロセスが交わすメッセージを、長さ上限・厳密なJSON・型で検査します。
- 状態: 実装済み（codecだけです。pipe・認証・状態機械は未実装です）。
- 最終確認日: 2026-12-23
- 関連: Issue #695（親 #665 / #680）、[schema](../../schemas/core_ipc_v1.schema.json)、後続 #696 / #697 / #698。

## 賢者ミスクへの寄与

人間の「止めて」という声が、壊れた入力や古い指示と混ざらず、確実に届くための土台です。
ゲームの判断は変えません。OS入力やStopを扱う常駐Coreが、解釈の曖昧なメッセージで動かないようにします。
実際の停止と安全は後続の層が担い、この変更だけでは達成しません。

## 範囲

含むもの: `core/rust`のlibrary、frameの符号化と復号、全22 typeのDTO、schema、golden fixtureです。

含まないもの: I/O、named pipe、Win32、認証の計算、状態機械、Qt、OS入力です。
復号に成功しても、認証済みや入力許可を意味しません。

## 構成

| ファイル | 責務 |
|---|---|
| `core/rust/src/protocol.rs` | frame、Envelope、段階の規則 |
| `core/rust/src/protocol/strict_json.rs` | 重複キー、深さ、配列、文字列、数値の形の拒否 |
| `core/rust/src/protocol/types.rs` | ID、hex、u64文字列、上限付き整数、列挙値 |
| `core/rust/src/protocol/payload.rs` | typeごとのpayload DTOと対応表 |
| `schemas/core_ipc_v1.schema.json` | 本文のJSON Schema（2020-12） |

schemaは、Issueの指定どおりrepository直下の`schemas/`に置きます。

## 処理の流れ

```mermaid
flowchart LR
  A["4 byteの長さ確認"] --> B["UTF-8"]
  B --> C["厳密JSON"]
  C --> D["Envelope"]
  D --> E["version / type / payload"]
  E --> F["段階の規則"]
```

1. 本文長は、解析と確保の前に1から65536の範囲か確認します。不足は`NeedMore`、余りは`TrailingData`です。
2. JSONはrootを深さ1として16まで、配列は128要素まで、復号後の文字列は4096 byteまでです。
3. 重複キーは復号後の文字列で比べます。小数、指数、負数、u64を超える整数は拒否します。
4. `HELLO`、`CHALLENGE`は`sequence`が`1`、`AUTH`、`AUTH_OK`は`2`で、世代は全て`0`です。
5. それ以外のtypeは`sequence`が`3`以上です。`HELLO`以外は`boot_id`と`session_id`が必要です。
6. 符号化はfield順を固定し、出力を復号と同じ検査に通します。

## 判断と理由

- `Option`のfieldは欠落を拒否し、`null`だけを許します。
- serdeはstructを配列からも、列挙値をobjectからも読みます。objectの確認と文字列からの変換で拒否します。
- AUDITの`code`はIssueに文字種の指定がないため、`reason_code`と同じ規則にします。
- IssueのIDの文字種「ASCII英数+._-」は、英数と`._-`の意味に読み、`+`自体は許しません。後から広げても互換を壊さないためです。
- nonceとMACの型は、`Debug`表示で値を出しません。
- 連番の単調性、期限、role別の許可は状態が必要なので、#696と#698で扱います。
- CIは新しいjobを作らず、`Python quality`のjobにstepを足します。必須チェックの名前とrulesetを変えずに済むためです。

## 依存

crates.ioから取得し、`=`で版を固定して`Cargo.lock`を含めます。

| 対象 | 版 |
|---|---|
| Rust（`rust-toolchain.toml`） | 1.98.1 |
| serde | 1.0.230 |
| serde_json | 1.0.157 |

## テスト

```bash
cd core/rust
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked
cd ../..
python -m unittest tests.test_core_ipc_schema
```

| 受入条件 | 試験 |
|---|---|
| 全typeのgolden | `every_type_round_trips_byte_exactly` |
| Session発行順序 | `handshake_echoes_server_session_without_cycle` |
| u64の厳密表記 | `u64_text_is_exact_and_canonical` |
| 長さと切り出し | `length_boundaries_and_framing` |
| 重複キー、不正な数値、不正なUTF-8 | `strict_json_rejects_ambiguous_input` |
| 深さ、配列、文字列 | `depth_array_and_string_limits` |
| schemaと負例の一致 | `shared_invalid_fixtures_are_rejected`、`tests/test_core_ipc_schema.py` |

goldenは製品の出力から作らず、Issueの表から組み立てています。

## 制約

- schemaは、frameの長さ、深さ、復号後の文字列長、重複キー、`1.0`のような整数の小数表記を表せません。decoderが正です。
- 最大入力の時間とheapは、`tests/max_input.rs`が出力します。計測値はPull Requestで報告します。性能の保証ではありません。

## 完了条件

全DTO、schema、goldenが一致し、Session発行順序に循環がなく、上のコマンドが終了コード0になることです。

## 未決事項

ありません。
