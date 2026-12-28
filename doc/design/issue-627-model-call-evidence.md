# モデル選択と実際の呼び出しの記録（Issue #627）

目的は、選んだモデルの設定と、実際に起きた呼び出しを分けて記録し、読み取れるようにすることです。状態は、判断呼び出し1経路の最初の縦切りです。最終確認日は2026-12-28です。関連は Issue #606・#609・#277・#226・#498 です。

## 賢者ミスクへの寄与

賢者ミスクが何を考えて手を選んだかを、後から事実で確かめられるようにします。判断の能力は変えません。設定だけのモデルと実際に応答したモデルを分けることで、改善の比較を誤らないようにします。

## 範囲

対象は `GamePlayerEngine.step` が呼ぶ判断Provider（`choose_context` / `choose`）だけです。OutcomeDetectorの条件付き意味評価、GUIの直接状態評価、OCRは未接続です。種別の値だけを定義します。モデル台帳（#277）は複製せず、Capability Manifestの `manifest_id` を参照します。

## 区別する5つの事実

各事実は `state`（`confirmed` 確認、`unconfirmed` 未確認、`not_applicable` 対象外）、`value`、`reason` を持ちます。

| 項目 | 根拠 | 確認できない時 |
|---|---|---|
| 対応可能 `supported` | 選んだManifestが宣言するCapability（登録上の宣言） | Session構成を通らなければ未確認 |
| 設定済み `configured` | 要求したProvider名と、Providerが保持する設定モデル | 同上 |
| 今回選択 `selected` | 解決結果の `manifest_id` | 同上 |
| 読込み確認 `load_confirmed` | 問い合わせる手段を持たないため常に未確認 | 理由を記録 |
| 実際の呼び出し `actual` | 要求の送出と応答。モデル名は応答の `model` だけ | 設定値で代用せず未確認 |

ローカル規則はモデルを使わないため、モデル欄は対象外です。モデル版（digest）は取得していないため未確認です。

## 流れ

```mermaid
flowchart LR
  A[Catalog.resolve] --> B[選択の事実をProviderへ付ける]
  B --> C[engine.step]
  C --> D[model_call.started]
  D --> E[Provider呼び出し]
  E --> F[model_call.finished]
  F --> G[読取りCLI]
```

`finished` の結果は `completed`・`failed`・`timed_out`・`withheld`（非操作の保留）です。応答を受けた後の検証拒否は、呼び出しの失敗にしません。`finished` が無い呼び出しは、表示側で未完了（結果未確認）にします。開始記録の書込み後にRun世代を確かめ直し、停止していればProviderを呼びません。

代替の「使用」は、要求と違うManifestを選んだ場合だけです。依存の未確認などの機能低下（`degraded`）は別の値です。理由は許可した分類コードだけを残し、未知の文言は `other` にします。

## 安全と上限

- prompt、観測内容、判断理由、画像、接続先URL、例外の文言は記録しません。例外は型名だけです。
- 接続先は `local` / `remote` / `in_process` の区分と、送る情報の範囲の文言だけを残します。
- 文字列は128文字、代替の理由は8件までです。artifact参照は持ちません。
- 応答のモデル名は、識別子の形式（英数字と `.` `_` `:` `/` `-`、URL形式を除く、128文字以内）の時だけ残します。
- 記録用の識別・証拠の読取りと属性の付与に失敗しても、呼び出しとSession開始は続けます。該当する事実は未確認になります。
- 追記の保存状態を確定できない障害では、Event Journalは以後の追記を拒否します（`best_effort` の既存仕様）。この時は判断履歴も公開されません。
- 「送信」は設定上の範囲です。送信の関門が拒否した場合など、実際の送出を示すものではありません。
- 保存先と保持は、既存のSession Event Journal（`trace` 区分）のままです。1呼び出しで小さいeventが2件増えます。
- 記録は観測専用です。`best_effort=True` で追記し、失敗しても判断と安全判定を変えません。

## 表示

`python -m ai_game_player.model_call_view <session.sqlite3> [--limit 件数]` で表示します。SQLiteを読取り専用で開き、新規作成も追記もしません。件数は既定20、上限200です。順序は呼び出しの開始順です。形式が壊れた記録は型名を表示して終了コード1にします。

## 試験

偽の `urlopen` を使う単体試験です（`tests/test_model_call_record.py`）。ローカル規則、Ollama成功、通信失敗、時間切れ、代替、応答にモデル名がない場合を確認します。実モデルでの確認は未実施です。

## 残件

- OutcomeDetectorの意味評価、GUIの直接状態評価、OCR、BazaarLinkとjudge fallbackの接続。
- Plannerなど他のProviderを包むProviderは、呼び出し証拠が未確認になります。
- 読込み確認とモデル版の取得、GUI画面での表示、実モデルでの確認。
