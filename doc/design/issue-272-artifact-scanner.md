Spec-Status: READY
Depends-On: #119（親）, #271（受入manifest/quarantine。未実装）
Decision-Gaps: なし（下記の判断はすべて拒否側・人の確認側の既定で、後から緩められる）
Parent: #119

# Issue #272 設計：External Artifact Scanner（最初の縦切り）

外部から来たModel・MOD・Plugin・Replayを静的に検査し、版つきのscan reportを返します。対象を展開してdiskへ書かず、実行もしません。これは「安全の保証」ではなく、既知の危険を落とすGateです。

## 目的と範囲

今回作るのは次の範囲です。

- 共通のscan report（版、判定、理由コード、severity）
- hashとsizeの整合、license・provenanceの欠落
- archiveのpath traversal、link、件数・展開サイズ・圧縮比の上限
- 実行ファイル・script・任意code実行が可能な直列化形式の検出
- 未知の型・形式は人の確認（manual review）へ送る

reportは判定材料です。承認や昇格はしません。

## 現状と再利用

| 対象 | 事実 | 扱い |
|---|---|---|
| `artifact_quarantine.py` | Retentionが壊れた未索引objectを移す仕組みで、外部受入のquarantineではない | 変更しない。書き方（不変の値、理由コードの`Final`、版番号）を揃える |
| #271の受入manifest | 未実装（source・license・type・stateの型がない） | scannerが最小の入力`ArtifactDeclaration`を定義する。#271は後でこれを渡す |
| `ArtifactMetadata` | sha256・size・artifact_typeはあるが、license・provenanceがない | 流用しない |
| `bounded_file.read_regular_file` | linkと非通常fileを拒否し、上限つきで読む | 対象の読込みに使う |

## 構成

```mermaid
flowchart LR
  A[対象file + 宣言] --> B[上限つき読込み]
  B --> C[hash・size・license・provenance]
  C --> D[形式判定]
  D --> E[zip / tar の中身をmemory内で走査]
  E --> F[ScanReport]
```

実装は`src/ai_game_player/artifact_scanner.py`の1fileです。入口は`scan_artifact(path, declaration, limits=..., clock=...)`です。

## データ

### 入力 `ArtifactDeclaration`

`artifact_type`・`sha256`・`size_bytes`・`license`・`source`・`publisher`を持ちます。値の欠落や不正は例外にせず、reportの理由にします。

### 出力 `ScanReport`（版1）

`schema_version`・`verdict`・`artifact_type`・`sha256`（実測）・`size_bytes`（実測）・`findings`・`truncated`・`scanned_at_ms`を持ちます。`findings`は`code`・`severity`・`entry`の組です。`entry`はarchive内の名前で、未信頼なのでescapeして長さを切ります。

| verdict | 条件 |
|---|---|
| `rejected` | severityが`deny`の所見が1件以上 |
| `manual_review` | `deny`がなく、`review`の所見が1件以上 |
| `no_findings` | 所見なし。承認ではない |

### 理由コード

| severity | code |
|---|---|
| deny | `artifact_unreadable`, `artifact_too_large`, `hash_missing`, `hash_mismatch`, `size_mismatch`, `license_missing`, `provenance_missing`, `archive_broken`, `entry_limit`, `size_limit`, `ratio_limit`, `path_absolute`, `path_drive`, `path_traversal`, `path_invalid`, `duplicate_entry`, `link_entry`, `special_entry`, `executable` |
| review | `unknown_artifact_type`, `unknown_format`, `unsupported_container`, `unsupported_compression`, `nested_archive`, `encrypted_entry`, `unsafe_serialization` |
| 型で変わる | `script`: `model`・`replay`はdeny、`plugin`・`mod`・未知の型はreview |

## 処理の流れと判断

1. 読む前にfileのsizeを上限と比べます。
2. zipは、中央ディレクトリの署名数で件数を先に数え、宣言された展開合計と圧縮比を判定してから無圧縮とdeflateのentryだけを読みます。実際のbyte数が宣言sizeと違う場合、CRCが違う場合、deflateの圧縮dataが余る場合は`archive_broken`です。bzip2・lzmaなどは、Pythonの版によって展開量を抑えられないため開かず、`unsupported_compression`にします。上限違反が出た時点で走査を打ち切ります。
3. zipは、中央ディレクトリ外のdataを許しません。local entryは先頭から隙間なく並び、名前・方式・size・CRCが中央ディレクトリと一致し、終端recordがfileの末尾にある必要があります。孤立entry、前後の付加data、unicode path拡張の別名、無圧縮entryのdata descriptor、zip64の終端recordは`archive_broken`です。展開側の解釈の違いで、検査していない内容が使われるのを防ぐためです。
4. entry名は`/`と`\`の両方で分割します。`..`、先頭の区切り、`:`、制御文字、空要素、末尾の`.`や空白を拒否します。大文字小文字だけが違う名前は重複とします。
5. tarは非圧縮だけを読みます。終端の後ろに0以外のbyteがあれば`archive_broken`です（tarfileは途中の壊れたheaderを終端とみなすためです）。sparse memberは拒否します。
6. gzip・bzip2・xz・7z・rarは、読む前に上限を効かせられないので`unsupported_container`にします。入れ子のarchiveは再帰しません。

既知の型は`model`・`mod`・`plugin`・`replay`、中身を検査できる形式はzip・非圧縮tar・JSONです。それ以外は人の確認へ送ります。

既定の上限は、対象64MiB、entry 10,000件、1 entry 128MiB、展開合計256MiB、圧縮比200倍（展開合計1MiBを超える場合）、所見100件です。`ScanLimits`で変えられます。

## 代替案と不採用理由

- **`ArtifactQuarantine`へ理由を追加する**: orphan隔離の意味とrecordの版が変わるため、採りません。
- **一時directoryへ展開して検査する**: 展開そのものがpath traversalとbombの経路になるため、採りません。
- **圧縮tarを読む**: headerだけでは上限を効かせられないため、人の確認にします。

## テスト

`tests/test_artifact_scanner.py`が、悪性のfixtureをmemory上で作って、各理由コード、判定の優先順、上限の打ち切り、fileを書かないことを確認します。binaryのfixtureはcommitしません。

## 制約と残件

- #271（受入manifest、quarantineへの保存、state遷移）と、reportからapprove/rejectへの接続は未実装です。
- model・plugin・replayごとのschema adapterは未実装です。
- 64MiBを超える対象は拒否します。大きいModelにはstreaming読込みが必要です。
- zipの構造検査は厳格です。自己展開形式、comment内に`PK`を含むzip、zip64の終端recordを持つzipは拒否します。
- 拡張子とmagicによる検出なので、偽装されたscriptは見逃し得ます。malwareの検出やsandbox実行はしません。
