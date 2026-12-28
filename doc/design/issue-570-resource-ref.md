# Issue #570 版つきResourceEnvelopeとlifetime契約（最初のスライス）

- 状態: 実装中（新規モジュールのみ。実行経路への配線なし）
- 最終確認日: 2026-12-28
- 関連: 親 #448（ResourceDescriptor・LocalHandleStore）、#522（ResourceRef）、#571（Frame共有）、#572（Remote upload）、#786（runtime/resource_lifecycleのResourceLease）

## 要約

#448の最初のスライスで、kind 8種・media・上限・ROI座標・期限・SHA256・解放後の参照拒否は実装済みです。本スライスは、そこに不足していた「版つきの封筒（wire schema）」と「lease単位の寿命」だけを追加します。bytesの保持は`LocalHandleStore`に任せ、記述の検査は`ResourceDescriptor`に任せます。

## 利用者の操作

利用者（開発者）はこのモジュールを直接使いません。今後の実行経路（#571・#572）が、資源を相手へ渡す時に次を呼びます。

1. `ResourceEnvelopeTable.issue(descriptor, owner_id, ttl_ms)`でleaseを発行する。
2. 相手へは`ResourceEnvelope.to_dict()`の辞書を送る。受け取り側は`ResourceEnvelope.from_dict()`で検査する。
3. 使う前に`ResourceEnvelopeTable.check(envelope)`で生きているか確かめる。解放・失効済みなら拒否する。

本スライスでは、どの実行経路からも呼ばれません。

## 現状調査

| 既存の部品 | 役割 | 本スライスでの扱い |
| --- | --- | --- |
| `inference_resource.ResourceDescriptor`（#448） | kind・媒体・大きさ・SHA256・期限・扱い区分・ROI座標を検査する | 封筒の中身として埋め込み、`from_dict`へ委ねる |
| `inference_task_v2.ResourceRef`（#522） | id・media・sha256の最小参照 | 変更しない。`ResourceEnvelope.ref`で得る |
| `local_handle_store.LocalHandleStore`（#448） | bytesを上限つきで保持し、期限と解放を扱う | bytesは扱わない。重複を避けるため時計・期限の作りだけ同じ形にする |
| `runtime/resource_lifecycle.ResourceLease`（#786） | Session・Generation単位の解放順を管理する | 名前と責務が衝突するため使わない。本スライスの型は`ResourceEnvelope`とする |
| `frame_ref_adapter.FrameLease`（#571） | Frame本体の借用 | 本体を持たない封筒とは責務が異なるため変更しない |

#786の登録簿とは、解放順・Generation・pressureの管理を担当する点で分けます。本スライスは資源1件の「版・記述・期限」だけを担当します。

## 構成

- `src/ai_game_player/resource_envelope.py`: `ResourceEnvelope`（版1の封筒）と`ResourceEnvelopeTable`（lease寿命の表）。
- `tests/test_resource_envelope.py`: 正常系、否定試験、寿命、上限。

## データ

### ResourceEnvelope（schema_version = 1）

| 項目 | 型 | 規則 |
| --- | --- | --- |
| `schema_version` | int | 値は1だけ。boolは拒否する |
| `lease_id` | str | 空でない文字列、128字以内 |
| `owner_id` | str | 空でない文字列、128字以内。解放をまとめる単位 |
| `descriptor` | ResourceDescriptor | `from_dict`の全検査を通すこと |

- 辞書の項目は上の4つだけ。未知の項目とnullは拒否する。
- `expires_at`は記述側の値を使う。leaseは記述の期限を超えて生きられない。

### ResourceEnvelopeTable

- 上限: 既定の件数64、硬上限1024。件数は「生きている封筒」の数で、発行前に期限切れを取り除いてから数える。TTLは既定5分（`issue`の`ttl_ms`を省略すると使う）、上限1時間（`MAX_TTL_MS`と同じ）。
- 時計: 壁時計（epochミリ秒）と単調時計（秒）を注入できる。どちらか一方でも期限に達したら失効とする。
- 読み取り順: 発行でも失効判定でも、単調時計を壁時計より先に読む。読み取りの間に止まっても、単調時計の期限が遅れない（壁時計の後退と組み合わせても延びない）。
- 発行する`lease_id`は、表ごとの乱数の接頭辞と通し番号で作る。通し番号は再利用しない。

## 処理の流れ

### 発行時の期限（ttl_msと記述の期限）

- lease期限 = `min(発行時刻 + ttl_ms, descriptor.expires_at)`。壁時計の期限は、この値を使う。単調時計の期限は発行時の単調時計の基準値に、同じ残り時間を足した値にする。
- 記述の期限に達している（`発行時刻 >= expires_at`）場合は、ttlに関係なく発行を拒否する。ttlは1ms以上なので、期限を検査した後の`min`は必ず発行時刻より後になる。
- 試験: `tests/test_resource_envelope.py`の`test_default_ttl`・`test_descriptor_expiry_caps_ttl`・`test_stall_between_clock_reads_does_not_extend_deadline`。

```mermaid
flowchart TD
  A[issue: descriptor・owner・ttl] --> B{閉じていないか・期限内か・ttlは上限内か}
  B -->|no| X[拒否]
  B -->|yes| C{resource_id重複・生きている件数が上限未満か}
  C -->|no| D[lease_idを発行して登録]
  C -->|yes| X
  E[check: envelope] --> F{失効分を除く後、登録内容と完全一致か}
  F -->|no| X
  F -->|yes| G[descriptorを返す]
```

- `release(envelope)`は一致した時だけ外す。二重解放は`False`を返す。
- `release_owner(owner_id)`は同じ`owner_id`の封筒をまとめて外し、件数を返す。
- `close()`は全件を外し、以後の発行を拒否する。

## 失敗時の扱い

- 版の不一致・未知のキー・null・型違い・記述の不正: `DecisionContractError`で拒否する。
- 期限切れ・解放済み・別の表の封筒: `check`で拒否する。
- 上限超過: `limit_exceeded`で拒否する。既存のleaseは変えない。
- 内容の改変: 表に保持している値と完全一致しない限り拒否する（dataclassの等価性）。

## テスト

`tests/test_resource_envelope.py`で次を確かめます。

- 正常系: 辞書との往復、版1の受理、`ref`がResourceRefと一致すること。
- 否定: 版2・版の欠落・bool版、未知のキー、null、記述の不正（bad media、oversize、NaN shape、ROI座標の不一致）。
- 寿命: 発行・確認・解放、二重解放、期限（等号を含む）、壁時計だけ・単調時計だけの失効、解放後の`check`、`close`後の発行。
- 上限: 件数上限、TTL上限、resource_idの衝突、owner単位の解放。

## 制約と残件

- 実行経路（#571のFrame共有、#572のRemote upload）への配線は未実装です。
- bytesの保持・解放連動は`LocalHandleStore`の既存の経路を使うため、本スライスでは行いません。
- ファイルへの永続化、パス文字列は追加しません。`data_inventory.json`の変更はありません。
- resource・latencyの実測証拠、Method Fidelity Matrix、本番接続は残件です（親Issue #448・#570に残します）。
