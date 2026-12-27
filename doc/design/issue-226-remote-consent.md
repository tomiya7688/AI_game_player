# Issue #226 外部送信の同意をruntimeで強制する

- 目的: 端末外への送信を、データ区分と宛先の組ごとの同意がある内容だけに制限します。
- 状態: 最初のスライス（現行の送信経路）を実装しました。残件は末尾です。
- 最終確認日: 2026-12-28
- 関連: #123、#224、#806、#1017、#1027、[データ一覧](../architecture/privacy_data_inventory.md)

## 問題

`OllamaProvider` は、endpointを端末外へ変えると、同意の確認なしに画面の文字列・候補・履歴・知識の抜粋を送っていました。同意の仕組みは判断機の連鎖（#1027）にしかありませんでした。

## 範囲

対象は現行の送信経路（`OllamaProvider` の判断と状態評価、`JudgeFallbackChain`）です。`list_models` は利用者dataを送らないGETのため対象外です。loopback宛ては送信ではないため変えません。

## 設定（利用者が行うこと）

既定は何も送りません。設定場所は `config/remote_consent.json`（Gitに入れません。雛形は `config/remote_consent.example.json`）です。アプリは読むだけです。

```bash
python tools/remote_consent.py list
python tools/remote_consent.py allow <宛先ホスト> decision_context ocr_text ui_metadata history model_output
python tools/remote_consent.py auto <宛先ホスト> ocr_text
python tools/remote_consent.py revoke <宛先ホスト>
```

- 組は「データ区分 x 宛先ホスト名」です。portとschemeは区別しません。IPv6は指定できず、送りません。
- `allow` は常に可です。`auto` は判断側（賢者ミスク等）が `True` を返した時だけ可です。判断関数が未接続・例外・`True` 以外なら送りません。設定にない組は判断側へ聞かず、広げません。
- 変更は次の問合せから効きます。
- 拒否時の例外文は、宛先・区分・設定ファイル・コマンドを示します。

`decision_context` はOCR抜粋・画面の要素・履歴を内包するため、その4区分すべての同意が必要です（#224の内包区分）。

## 処理の流れ

```mermaid
flowchart TD
  A[送信直前のpayload] --> B{loopback?}
  B -- はい --> S[そのまま送る]
  B -- いいえ --> C[knowledgeを除去]
  C --> D{認証情報・未分類・未宣言・remote不可・同意なし・範囲拡大}
  D -- 該当 --> E[拒否して監査event]
  D -- なし --> F[監査eventを出して送る]
```

- manifestはdata inventoryの `transmitters` です。区分はProviderの申告ではなく、実payloadの全fieldを `remote_transmission.FIELD_RULES` で分類して決めます。
- 空のdict・listは区分に数えません。ただし、分類できず分類規則の途中でもないfieldは、空でも拒否します（field名が送られるためです）。
- 認証情報は、禁止field名と、endpointのuserinfo・queryで拒否します。OCR文字列の中身の秘密は検出しません（非対象のredaction）。
- 知識の抜粋（停止候補の抜粋を含む）は `knowledge`（`remote: never`）のため、外部宛てからは常に除きます。
- 再試行は、同じ `snapshot_id` と宛先で最初に許可した区分を超えると拒否します（記憶は上限256件、プロセス内）。
- 監査eventは `ai_game_player.remote_consent` のloggingへ出します。区分名・宛先・理由だけで、本文は持ちません。新しい保存はありません。
- 検査そのものが失敗した場合も拒否します。

## 代替案

- Providerの宣言だけを信じる: 自己申告に依存するため不採用です。
- 未同意の区分だけを削って送る: 判断材料が黙って欠けるため不採用です。`knowledge` だけは同意できない区分なので除去します。
- アプリやモデルから同意を書けるようにする: 自分へ権限を与えられるため不採用です。

## 試験

`tests/test_remote_transmission.py`（既定拒否、宛先・区分ごとの同意、knowledge除去、認証情報、未分類、空の項目、LAN・private address宛て、再試行、auto、道具）、`tests/test_judge_fallback.py`、`tests/test_provider_wire_data_classes.py`。実ネットワークは使いません。

## 残件

- 賢者ミスクの判断関数を `ConsentStore` の `auto_judge` へ接続すること（未接続の間、`auto` は拒否）。
- #447/#448のResourceRef（full frame・ROI・mask・embedding・file）の検査と、#449のLAN workerの送信経路（経路が未実装）。
- 監査eventの永続化とGUIからの同意設定。
- 外部宛ての平文HTTPの扱い、環境のproxy設定がloopback宛てに効く場合の扱い。
- `BazaarLinkProvider.choose` を連鎖の外から直接呼ぶ場合は、privacyの真偽値だけを確認します（現在の呼出しは連鎖だけ）。
