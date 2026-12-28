Spec-Status: READY
Depends-On: #272（scanner。実装済み）、#119（親）、#228、#152
Decision-Gaps: なし（下記の判断はすべて拒否側・人の確認側の既定で、後から緩められる）
Parent: #119

# Issue #271 設計：External Artifact Intake Manifest / Quarantine（最初の縦切り）

外部から来たModel・MOD・Plugin・Replayを、検査前に通常の保存先から参照されない隔離領域へ受け入れます。版つきmanifestで出所とhash・sizeとlicenseを記録し、状態遷移（received→scanning→approved/rejected）を通った`approved`だけをruntimeの参照解決で返します。

## 目的と範囲

今回作るのは次の範囲です。

- 版1のintake manifest（型・出所・発行者・hash・size・license・状態）
- 状態遷移の許可表と、期待する現在の状態を指定する遷移関数
- 隔離領域への受入（宣言したhash・sizeとの一致確認）
- scannerの結果による`approved`・`rejected`への遷移
- `approved`へのatomicな昇格（directory rename）
- runtimeの参照解決。`approved/`以外と`state != approved`を拒否する
- path traversal・symlink・junctionの拒否、失敗時の後始末

対象外です。

- malware・内容scannerの本体（#272の範囲）
- scannerの結果から承認までの自動接続（人の確認の仕組みは未実装）
- 既存のresolver（Composition・Model・Plugin）への配線
- プロセス間のlock（単一writer前提）

## 再利用

| 対象 | 扱い |
|---|---|
| `artifact_scanner.ArtifactDeclaration`・`scan_artifact`・`KNOWN_ARTIFACT_TYPES` | importして使う。scannerは変更しない |
| `bounded_file.read_regular_file` | manifestの上限つき読込みに使う |
| 通常fileのstream hash（`artifact_intake`内） | payloadの受入・昇格前・resolve時の再hashに使う。O_NOFOLLOWで開き、チャンク単位で読む |
| `atomic_json.stage_json_write` | manifestの原子的な書込みに使う |
| `retention_root_lock.require_plain_directory`・`is_junction` | 各段でlink・junctionを拒否する |
| `artifact_quarantine.py` | 変更しない。Retentionのorphan隔離用で、外部受入には使わない |

## 配置

```text
<root>/intake/quarantine/<artifact_id>/   受入後・scanning・rejected（runtimeは見ない）
<root>/intake/approved/<artifact_id>/     昇格済み（runtimeが見る唯一の場所）
<root>/intake/quarantine/.staging-<artifact_id>/   受入中の一時directory（失敗時に削除する）
```

- 1 artifactは1 directoryで、中身は固定名の`payload`と`manifest.json`だけです。外部のファイル名は使いません。
- `quarantine/`と`approved/`は同じ`intake/`の下に置きます。同一volumeなので`os.rename`は原子的です。
- `artifact_id`は`uuid4().hex`で作り、すべての入口で`^[0-9a-f]{32}$`を検証してからpathを組みます。

## データ

### manifest（版1）

| フィールド | 型 | 規則 |
|---|---|---|
| `schema_version` | int | 1 |
| `artifact_id` | str | 32桁小文字hex |
| `artifact_type` | str | `KNOWN_ARTIFACT_TYPES`のいずれか |
| `source` | str | 入手元。記入済みの文字列（scannerと同じ仮の値の扱い） |
| `publisher` | str | 発行者。記入済み |
| `license` | str | license表記。記入済み |
| `sha256` | str | 64桁小文字hex。受入時の実測と一致が必要 |
| `size_bytes` | int | 0以上。受入時の実測と一致が必要 |
| `state` | str | `received`・`scanning`・`approved`・`rejected`のいずれか |
| `scan_verdict` | str or null | scannerのverdict。scan後に入る |

読込みは未知の版・未知のkey・重複key（`object_pairs_hook`で拒否）・不正な値・上限超え（16 KiB）を拒否します。`to_declaration()`で`ArtifactDeclaration`を返し、scannerへ渡せます。

### 状態遷移

許可する遷移は次の3つだけです。

| 現在 | 次 |
|---|---|
| `received` | `scanning` |
| `scanning` | `approved` |
| `scanning` | `rejected` |

`received`からの`rejected`は許しません。受入の失敗は`received`を作る前に後始末するため、記録に残す必要がないからです。`approved`と`rejected`は終端です。遷移関数は期待する現在の状態を引数に取り、manifestの状態と違えば拒否します。

## 保存データ

`data_inventory.json`には`ai_game_player.artifact_intake:ArtifactIntake`を次のとおり分類します。

| 保存先 | class | 保持・削除の方針 |
|---|---|---|
| `intake/quarantine/<id>/payload` | null（artifact_typesで決まる。`FileSystemArtifactStore`と同じ扱い） | 外部の未信頼contentを隔離する。承認前はruntimeが読まない。rejectedの削除方針は未決事項 |
| `intake/quarantine/<id>/manifest.json` | null | 入手元・発行者・license・hash・size・状態のみ。利用者の個人データを持たない |
| `intake/approved/<id>/`（昇格後の同じ2つ） | null | 承認済みのみ。削除は利用者の操作に任せ、自動削除は今回の範囲外 |

`payload`という名前は`FileSystemArtifactStore`が既に分類しているため、`data_inventory.json`の`paths`には`manifest.json`だけを載せます。

## 処理の流れ

```mermaid
flowchart LR
  A[受入: staging] --> B[sha256/size照合]
  B --> C[quarantine/<id>/ へ確定 state=received]
  C --> D[state=scanning]
  D --> E[scan_artifact]
  E -->|no_findings| F[state=approved]
  E -->|rejected / manual_review| G[state=rejected]
  F --> H[昇格: 再hash, rename to approved/]
  H --> I[runtime resolver]
```

- 受入は、`.staging-<id>/`にpayloadを書き（O_EXCL）、manifestを書き、fsyncしてから`quarantine/<id>/`へrenameします。宣言したsha256・sizeと実測が違えば失敗し、stagingを削除します。
- scanの結果の対応は次のとおりです。`no_findings`は`approved`へ、`rejected`と`manual_review`は`rejected`へ進めます。`manual_review`を`approved`にしないのは、人の承認の仕組み（未実装）が無いまま通さないためです。
- 昇格は、`approved`の状態からだけ行います。手順は次のとおりです。(1) payloadを再hashしてmanifestと照合する。(2) `approved/<id>`が無いことを確認する。(3) `os.rename`で`approved/<id>/`へ移す。移動に失敗したら何も残さず失敗を返す。manifestは`approved`のままquarantineに残るが、runtimeは場所で見ないため使われず、昇格は再試行できる。
- 途中でcrashすると、`quarantine/`に`approved`のmanifestが残ることがあります。そのため、runtimeは場所（`approved/`）と状態（`approved`）の両方を確かめます。

### runtimeの参照解決

`resolve_approved(root, artifact_id)`は、次の順に確かめ、1つでも外れたら拒否します。

1. `artifact_id`の形式
2. `intake/`、`approved/`、`approved/<id>/`が通常のdirectoryであること（symlink・junctionは拒否）
3. `payload`が通常fileであること（O_NOFOLLOWで開いた後にfstatで確認）
4. manifestが読め、`state == approved`であること
5. payloadのsizeとsha256がmanifestと一致すること

## 失敗時の後始末

- 受入の途中で失敗したら、`.staging-<id>/`の中の自分が作ったファイルだけを削除し、rmdirします。`rmtree`はlinkを辿るため使いません。
- rename・書込みの注入失敗の後に、staging・quarantine・approvedへ残骸が無いことを試験で確かめます。

## テスト

試験は`tests/test_artifact_intake.py`です。

- 状態遷移の4×4の全ての組を表駆動で検査する。禁止の組では、manifestが変わっていないことを確かめる。
- 受入の正常系と、宣言したhash・sizeの不一致による拒否と後始末。
- manifestの拒否（未知の版、未知のkey、重複key、不正なsha・id・state、上限超え）。
- 昇格の正常系（approvedの後にapprovedへ移る）と、rename注入の失敗（approvedに残骸が無い、quarantineに残る）。
- 改ざん: quarantine中に書換えたら昇格を拒否し、approved後に書換えたらresolverが拒否する。
- runtimeは`received`・`rejected`・quarantine内のartifactを解決しない。
- symlinkとjunctionの拒否（作れない環境ではskip）。
- 不正な`artifact_id`（traversalを含む）の拒否。

## 制約

- 単一writer前提です。複数プロセスの同時受入・昇格には対応しません。
- 容量の上限は、受入時のsize上限（既定は1 GiB）で守ります。全体の容量管理はしません。
- payloadは全体を読み込まず、チャンク単位で書き、hashを同時に計算します。
- `IntakeError`の1種類で失敗を表します。clock（時刻）はmanifestに含めないため注入しません。

## 未決事項

- `manual_review`を人が承認する手順（#271の後続、または#152）。
- scannerの結果の自動接続と、既存resolverへの配線。
- 容量の総量管理と、rejectedの保持期間。
