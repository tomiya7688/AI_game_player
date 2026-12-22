Spec-Status: BLOCKED（フレームの区分は確定。macro_decisionの項目は#882待ち）
Depends-On: #882（子C。macro_decisionの型）。参照: #877・#878・#879（MacroRequestの入出力）
Decision-Gaps: (1) macro_decisionのフィールド名と型は#882で決めます。(2) 保存期間の数値は#225・#18で決めます。(3) redactの対象フィールドの一覧は#882で決めます。(4) goal_refが画面由来の文字を含むかは#877・#882で確かめます。(5) 遠隔送信は#226（Remote Consent）が実装されるまで行いません。
Parent: #866（D8）、#868。

# Issue #875 マクロ判断の記録（macro_decision）とVLMへ渡すフレームのprivacy区分

## 要約

- 目的: マクロ判断の記録（`macro_decision`）と、VLMへ渡す画面フレームのprivacy区分を決めます。
- 結論1: VLMへ渡すフレームは、既存のdata class（`raw_frame`・`cropped_image`）で表せます。新しい区分は追加しません。
- 結論2: `macro_decision`は`high`・`local_bounded`・`remote: never`の区分として追加します。保存するのはpriorの識別情報だけです。
- 最終確認日: 2026-12-22です。
- 状態: フレームの区分は確定です。`macro_decision`の項目は#882の型が決まるまで保留します。
- 関連: [#866の判断構造](issue-866-decision-architecture.md)、[#879のMacroProvider契約](issue-879-macro-provider-contract.md)、[#224のdata inventory](issue-224-data-inventory.md)、[#806の送信data class](issue-806-provider-wire-data-classes.md)

## 成果物

- 設計書（本文書）。コードは変更しません。
- 実装は#882と、Remote Consent（#226）の後に別Issueで行います。

## 目的と背景

マクロ判断（#864・#866）は、画面由来の文字を含み得る要求・応答・priorを扱います。
また、VLMへ画面のサンプルを渡す経路も検討されています。
どちらも、保存・送信の区分が決まっていないと、Provider・記録・学習で判断がずれます。
本設計は、既存のprivacy inventory（#224）の区分を使い、足りない部分だけを決めます。

## 現状調査

調査は、`origin/main`（commit `6cad2f6`）の作業ツリーを、rgと原文の読取で行いました。

### data inventory（#224）

| 項目 | 根拠（ファイルと行） | 内容 |
|---|---|---|
| `raw_frame` | `src/ai_game_player/assets/privacy/data_inventory.json` 6〜16行 | 機微度`high`、既定保存`off`、既定TTL 1日、`remote: opt_in`、実装済み |
| `cropped_image` | 同 17〜27行 | `raw_frame`と同じ性質。frameから切り出した領域 |
| `frame.raw`・`frame.crop` | 同 246〜247行 | artifact種別からclassへの対応 |
| `trace` | 同 83行付近 | `decision_context`と`model_output`を内包し、`remote: opt_in` |
| 送信箇所 | 同 300行以降 | `transmitters`は4件。`raw_frame`・`cropped_image`を送る箇所はありません |
| 保存箇所 | 同 258行以降 | `writers`。`macro_decision`の保存箇所はありません |

### coverage test

| テスト | 根拠 | 役割 |
|---|---|---|
| `test_every_persistence_site_is_classified` | `tests/test_data_inventory.py`（`SCAN.writers`の比較） | 新しい保存箇所が`writers`に無いと失敗します |
| `test_every_transmission_site_is_classified_and_remote_eligible` | 同 337〜355行 | 送信箇所のclassが`remote: opt_in`であることを検査します |
| `test_wire_enums_equal_remote_eligible_classes` | 同 312〜320行 | Provider契約のdata class列挙と`opt_in`の集合が一致することを検査します |
| `KNOWN_REMOTE_GAP` | 同 74〜78行 | `knowledge`だけが例外で、#226で解消する予定です |

### Provider契約

- `inference_request.schema.json`の`privacy.data_classes`（115〜125行）は、`opt_in`の8 classを列挙します。
- `provider_manifest.schema.json`の`declared_data_classes`（96〜106行）も、同じ8 classを列挙します。
- どちらも`macro_decision`は含めません。
- `provider_manifest.schema.json` の`deployment.kind`（37行）は、`bundled_local`・`local_external`・`remote_direct`です。
- 同じファイルの`modalities`（78行）には`image`があります。VLMは、この能力で表せます。
- `provider_manifest.schema.json` の`may_transmit_off_device`は、送信の宣言です。`bazaarlink_provider.py` の193〜196行で`remote_direct`と`true`を宣言しています。
- `inference_request.schema.json` の`image`部品（220〜235行付近）は、`artifact_ref`か`data_base64`を持ちます。部品とdata classの対応は、スキーマに書かれていません。
- `tests/test_provider_wire_data_classes.py` には`image`・`raw_frame`・`cropped_image`の語が出ません（rgで確認）。

### 未実装の部品

| 対象 | 確認方法 | 結果 |
|---|---|---|
| `macro_decision` | `rg -n macro_decision src` と `.` 全体 | `src`には無く、設計書（#864・#866・#868）にだけあります |
| `MacroProvider`・`StrategicPrior`・`PriorCompiler` | #879の「現状調査」（origin/mainで確認済み） | `src`には無いです |
| redact | `rg -in redact src` | 該当なしです。画面由来の文字をredactする処理は未実装です |
| Remote Consent（#226） | `KNOWN_REMOTE_GAP`の記述 | 未実装です |
| 画像部品とdata classの対応 | 上記スキーマと検査の結果 | 検査はありません |

### 設計の根拠

- #866 D8（`doc/design/issue-866-decision-architecture.md` 129〜130行）: `macro_decision`は`local_bounded`です。
  画面由来の文字はredactし、遠隔へ送りません（local-only）。
- #866 D5（同 96行）: マクロ判断の記録は、Experience eventとして保存します。
- #866 124行: 記録は、priorの本体を永続せず、prior id・ハッシュ・要約・失効時刻だけを残します。TTLを過ぎたpriorは読み出せません。
- #879（`doc/design/issue-879-macro-provider-contract.md`）: MacroRequestのpayloadは「固定スキーマに従う入力」で、「画像は含めない」と定めています。

## フレームは既存のdata classで足りるかの結論

**結論: 足ります。`raw_frame`と`cropped_image`を使い、新しい区分は作りません。**

根拠は次のとおりです。

1. 性質が一致します。VLMへ渡す画面の画素は、`raw_frame`（全体）か`cropped_image`（領域）です。両者とも機微度`high`、既定保存`off`、`remote: opt_in`です（data_inventory.json 6〜27行）。
2. 「ローカルのVLMだけに限る」は、classではなく接続先の制限です。
   Providerの`deployment.kind`を`bundled_local`か`local_external`に限ります。
   `may_transmit_off_device`を`false`と宣言すれば表せます（provider_manifest.schema.json 37行・96〜106行）。
3. 「VRAMはAdmissionで承認する」は資源の制御です。プライバシーの区分ではありません。#425のAdmissionで扱います。
4. 遠隔への送信は、`opt_in`の規則と#226のconsentで止めます。既定では送りません。
5. 新しいclassを作ると、列挙（`inference_request`・`provider_manifest`の2つ）、既定値の表、テストを同時に変える必要があります。得られる利点はありません。

設計上の制約は次のとおりです。

- VLMの経路は、`deployment.kind`が`bundled_local`か`local_external`で、`may_transmit_off_device`が`false`のProviderだけに許します。このProviderの`modalities`に`image`を宣言する場合に限ります。
  宣言だけでは通信先を保証できません。`local_external`は、接続先がloopbackだと検査できる場合だけ画像を送ります。
  検査できない場合は送りません（fail-closed）。
- 遠隔のVLMは、本設計の対象外です。#226の後に別の設計で扱います。
- 画像部品を送る時は、`privacy.data_classes`に`raw_frame`か`cropped_image`を必ず含めます。この対応は、画像送信の実装Issueで試験します（後述の試験5）。

## macro_decisionの区分（案）

| 項目 | 値 | 根拠 |
|---|---|---|
| `id` | `macro_decision` | #866 D8 |
| `sensitivity` | `high` | 画面由来の文字を含み得るため。redactが未検証の間は`high`のままにします |
| `default_persistence` | `local_bounded` | #866 D8 |
| `default_retention_ms` | 未決（#225・#18） | `trace`と同じ`local_bounded`の扱いです。数値は決めません |
| `remote` | `never` | #866 D8。遠隔へ送るのは、後述の「遠隔送信の条件」の要求であり、record自体ではありません |
| `contains` | `[]` | redactした後の記録には、画面由来の文字を入れない方針です。redactが検証できない時は`ocr_text`を宣言する必要があります |
| `owner_modules` | `[]`（`implemented: false`） | 実装前は空にします（`implemented: false`のclassは空、の不変条件） |
| `implemented` | `false` | #882の実装後に`true`にします |

注意点は次のとおりです。

- `macro_decision`を`trace`の`contains`へ入れてはいけません。`trace`は`opt_in`で、`never`のclassを内包できません（`doc/architecture/privacy_data_inventory.md`の検証で拒否する不変条件）。
- `writers`は、#882の実装で保存箇所を登録します。登録前の保存は、coverage testで失敗します。

## 保存する項目と保存しない項目

### 保存する（すべてredact後）

| 項目 | 理由 |
|---|---|
| `request_id`・`prior_id`・`task_kind` | 追跡に必要な識別子。画面由来ではありません |
| `episode_generation`・`state_class`・`turn_id` | 世代と場面の識別子。`state_class`は決定的な関数で算出します（#866 D9）。画面の文字は含みません |
| `reasons`（Trigger理由の集合） | 理由の種類だけを保存します |
| `status`（`ok`・`failed`・`cancelled`）・`error_code` | #879の固定値です |
| prior要約 | 保存しません。#882で、記録は自由記述を持たない追記専用と決めました |
| prior body のハッシュ | メモリ上だけに置き、永続化しません。下記の「ハッシュ」に従います |
| 失効時刻（`expires_at`） | TTLの判定に使います |
| 呼出し回数・遅延・失敗の計測 | 集計値だけを保存します（#866 124行） |

### 保存しない

| 項目 | 理由 |
|---|---|
| prior本体（候補ごとの重み・値） | #866 124行。失効後に読めないことを保証するため |
| 画面由来の文字（OCR全文・抜粋） | #224の`ocr_text`は単独で保存しない |
| フレームの画素（`raw_frame`・`cropped_image`） | `off`。1.0では保存しません |
| マクロ要求のpayload全体 | 画面由来の文字が入り得るため。必要な識別子だけを残します |
| 秘密・認証情報 | `credential`は禁止です |

### redact

- 対象: #882の設計では、記録に自由記述と`goal_ref`を含めないため、記録側のredact対象はありません。要求の自由記述を送る場合にだけ適用します。
- 方法: 画面由来の文字は、保存と送信の前に除きます。除いた箇所は、固定の伏せ字（例: `[redacted]`）に置き換えます。
- 検査: 保存と送信の直前に、redact済みかを確かめます。未確認の値は保存しません（fail-closed）。
- 未実装: redact関数はまだ無いです（現状調査）。#882の実装Issueで作ります。

### ハッシュ（決定）

- prior body のハッシュは、SHA-256を、**セッションごとのランダムな塩（salt）**と合わせて計算します。
- 塩はメモリ上だけに置き、保存しません。セッションが終われば、ハッシュは照合できなくなります。
- 理由: prior の値は候補数が少なく、ハッシュだけでは推測されやすいからです。塩を保存しないことで、記録だけから本体を推測できなくします。
- 用途は、同じセッション内で同じpriorかを確かめることだけです。セッション後は照合できないので、永続化しません。
- 塩を永続化する案は、秘密の管理が増えるため採りません。

### 失効（決定）

- 読み出しの経路でも毎回`expires_at`を判定します。消去が遅れても、失効した値は返しません。
- 消去に失敗した場合は失敗を記録し、その値は返しません。
- 失効時刻（`expires_at`）を過ぎたら、次の処理を行います。
  1. メモリ上のprior本体を破棄します（永続化していないため、ここでは何も消えません）。
  2. メモリ上のハッシュを破棄します。記録は追記専用で要約を持たないため、書き換えません。
  3. `prior_id`・`expired_at`・`status: expired`だけを残します。
- 履歴から読み出す関数は、要約とハッシュを返しません。失効済みのpriorの本体は、どの経路でも読めません。
- 理由: #866 124行の「TTLを過ぎたpriorは読み出せない」を、要約とハッシュの消去で満たすためです。

## 遠隔送信の条件

`macro_decision`は、遠隔へ送りません（`remote: never`）。遠隔Providerへ送るのは、マクロ要求の**payload**です。その送信は、次の条件をすべて満たす時だけ許します。

1. 接続先のmanifestが`may_transmit_off_device: true`を宣言していること。
2. `declared_data_classes`が、payloadに含まれるclassをすべて含むこと。
3. `inference_request`の`privacy.data_classes`が、実際のpayloadと一致すること。
4. 画面由来の文字をredact済みであること（上記）。
5. 利用者の明示的な同意（#226 Remote Consent）があること。#226が未実装の間は、遠隔送信しません。
6. 既定は送信しないこと（`opt_in`の規則）。

条件を1つでも満たさない時は、送信せずにローカルの判断（Baseline）へ降格します（#879の降格）。

## 今決められることと、#882待ちのこと

| 項目 | 状態 | 内容 |
|---|---|---|
| フレームの区分 | 決定 | 既存の`raw_frame`・`cropped_image`を使います |
| VLMの接続先の制限 | 決定 | `bundled_local`・`local_external`かつ`may_transmit_off_device: false`だけに許します |
| `macro_decision`の区分 | 決定（項目を除く） | `high`・`local_bounded`・`remote: never`・`contains: []`です |
| `trace`への内包 | 決定 | 行いません |
| ハッシュと失効 | 決定 | 上記の規則に従います |
| redactの対象一覧・方法 | 決定（#882） | 記録には対象がありません |
| フィールド名と型 | #882待ち | #882の型に合わせます |
| 保存期間の数値 | #225・#18待ち | 数値は決めません |
| `goal_ref` | 決定（#882） | 保存しません |
| 遠隔送信の実装 | #226待ち | 実装されるまで行いません |

## 受入条件と試験方法

Issueの受入条件を、試験に対応させます。試験は、時間とネットワークに依存しない決定的な形で行います。合成データだけを使います。

| 受入条件 | 試験 | 対象 |
|---|---|---|
| data_inventoryのcoverage testを通る | 既存の`test_every_persistence_site_is_classified`・`test_wire_enums_equal_remote_eligible_classes`・`test_1_0_default_table_is_pinned`を通すこと。`macro_decision`を追加した時は、既定値の表を更新します | `tests/test_data_inventory.py` |
| 画面由来の文字が、保存前にredactされる | 試験1: 合成の文字列（例: `TEST_SECRET_TEXT`）をprior要約に入れ、保存されたファイルのバイト列に含まれないことを確かめます | 新規テスト（#882） |
| 画面由来の文字が、送信前にredactされる | 試験2: 同じ合成文字列を遠隔向けのpayloadに入れ、送信内容に含まれないことを確かめます | 新規テスト（#882） |
| 遠隔へ送る場合は、privacy宣言が必須 | 試験3: `may_transmit_off_device: false`またはconsentなしのProviderへは、送信を拒否することを確かめます | 新規テスト（#226・#882） |
| 期限切れのpriorの本体が、履歴から読み出せない | 試験4: 偽の時計で失効時刻を過ぎた後、履歴の読出し関数が要約とハッシュを返さないことを確かめます。永続化の箇所を走査し、prior本体を書く箇所が無いことも確かめます（`SourceScan`の利用） | 新規テスト（#882） |
| VLMへ渡すフレームが、既存のclassで扱われ、既定でlocal-only | 試験5: 画像部品を含む要求が、`privacy.data_classes`に`raw_frame`か`cropped_image`を含むことを確かめます。`bundled_local`・`local_external`以外のProviderへは、画像を送らないことを確かめます | 新規テスト（画像送信の実装Issue） |

## 代替案と不採用理由

| 代替案 | 不採用の理由 |
|---|---|
| VLM用の新しいclass（例: `frame_for_vlm`、local-only） | 既存のclassと同じ性質です。列挙と既定値の表を2つ変える必要があり、得られる利点がありません。VLMの制限は接続先で表せます |
| `raw_frame`を`remote: never`に変える | #226のopt-in設計と矛盾します。遠隔の利用を全て閉じてしまいます |
| `macro_decision`を`trace`へ内包させる | `trace`は`opt_in`で、`never`のclassを内包できません |
| prior本体を永続化して、失効時だけ削除する | 削除の失敗で本体が残ります。#866 124行の「永続しない」に反します |
| ハッシュに塩を使わない | 候補が少ない値は推測されやすくなります |
| 塩を永続化する | 秘密の管理が増えます。セッション内だけで十分です |

## 範囲外

- `macro_decision`の実装（フィールド・writer・redact関数）。#882で行います。
- Remote Consent（#226）の実装。
- 保存期間の数値（#225・#18）。
- VLMのProvider実装と画像送信の実装。
- Admissionの資源予算（#425）。
- `data_inventory.json`の変更。本設計では変更しません。
- 既存のコードの変更。本設計では変更しません。

## 賢者ミスクへの寄与

- マクロ判断の記録が、画面の文字を残さないことで、利用者の画面に映った個人情報が、判断の記録から漏れにくくなります。
- 失効したpriorは読めないので、古い判断が後の判断に混ざりにくくなります。
- VLMの画面は、ローカルの接続先だけに送るので、画面の内容が端末の外へ出ません。
