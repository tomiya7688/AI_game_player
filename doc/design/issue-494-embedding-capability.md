# Issue #494: 埋め込みの能力の正しい宣言と、任意の検索Adapter

- Spec-Status: READY（最初のスライスのみ。Live接続と実測は残件）
- Depends-On: #11 UI Embedding（[機能説明書](../UI埋め込み機能説明書.md)）
- Related: #1013 認識の接続、#152 Capability Manifest
- 最終確認日: 2026-12-26

## 要約

- 目的: 文字のハッシュを「意味理解」と称さないようにし、任意で使える検索の入口を用意します。
- 状態: 能力の宣言の修正と、新しい検索Adapter（既定は無効）を実装します。Playerの本番の流れにはまだ接続しません。
- 関連: ソースは[ui_embedding.py](../../src/ai_game_player/ui_embedding.py)と[embedding_retrieval.py](../../src/ai_game_player/embedding_retrieval.py)、試験は[test_embedding_retrieval.py](../../tests/test_embedding_retrieval.py)です。

## 賢者ミスクへの寄与

[人間に近さの判定基準](../根本目標.md#人間に近さの判定基準)のうち「結果から学ぶ」の前提になります。過去に見たUIを引き直す入口を用意し、文字の一致を意味の理解と取り違えないようにします。本番の流れには未接続のため、現時点でミスクの行動は変わりません。

## 問題

`HashedTextEmbeddingProvider` は、単語のSHA-256を固定長のベクトルへ足し込むだけです。似た意味の別の単語は近くなりません。それなのに検索空間の名前（lane）が `semantic`（意味）でした。

## 能力の区分

| lane | 区分 | 意味の根拠として使えるか |
|---|---|---|
| `visual` | 見た目の一致 | 使えません |
| `lexical` | 文字の一致 | 使えません |
| `semantic` | 意味の一致（学習済みモデルを想定） | 検証済みと明示したモデルだけ使えます |
| その他 | 不明 | 使えません |

- ハッシュのProviderは lane を `lexical` に変えます。計算は変わらないため、`model` と `version` は変えません。
- 検証状態は、設定 `verified_semantic_models`（モデル名と版の組）に書いたものだけ `verified` です。既定は空なので、すべて `unverified` です。
- これにより、`EmbeddingPipeline` は文字の一致があっても、意味の予備Providerを実行します。以前は、ハッシュが予備を止めていました。

## 旧データの読み方

- 保存済みの記憶で lane が `semantic`、かつ model が `signed-token-hash` のものは、読む時に `lexical` として扱います。変換は `EmbeddingVector.from_dict` の1か所です。
- ファイルの形式は変えません。読むだけでは書き換えません。
- `build_from_ui_prototypes` を作り直すと、ハッシュ由来のprototypeのIDは変わります。IDの計算にlaneを使うためです。
- cacheのキーには lane が入っています。旧いキーは当たらず、再計算します。旧い項目は永続cacheのファイルに残ります。

## 検索Adapter

`EmbeddingRetrievalAdapter` は、既存の `EmbeddingPipeline` と `EmbeddingMemory` を使います。

```mermaid
flowchart LR
    A[画面と要素] --> B{有効か}
    B -- 無効 --> C[disabled を返す]
    B -- 有効 --> D[Providerで埋め込み]
    D --> E[同じ空間の記録と比較]
    E --> F[能力の区分を付けた結果]
```

- 既定は無効です。無効の時は、Providerと記憶のどちらも呼びません。
- 比較するのは、lane・model・version・前処理・次元が全て同じベクトルだけです。`similarity` は違う空間の計算を拒否します。
- lexicalの結果は、問い合わせと記録に同じ単語がある時だけ返します。ハッシュの衝突だけの一致は返しません。
- 範囲は、同じゲーム（`same_game`）と、他のゲーム（`cross_game`）を選べます。
- cacheはAdapterが持ち、件数の上限を超えると古いものから捨てます。Providerのmodel・版・次元が変わると空にします。
- 返す件数の上限は、laneごとに結果をまとめ、同じ記録の重複を除いた後で掛けます。同じlaneに複数のmodelがある場合は、類似度の値の順に並べます。modelの間の値は校正していません。
- 比較する記録は、新しい順に上限件数までです。
- 失敗しても例外を外へ出さず、状態 `error` を返します。
- 観測できる値は、cacheのhitとmiss、候補数、検索時間のp50とp95、cache内のベクトルのbyte数（概算）です。

Capability宣言（`EMBEDDING_RETRIEVAL_MANIFEST`）は `embedding.visual` と `embedding.lexical` だけを持ちます。`semantic` は持ちません。

## 採らなかった案

- lane名を変えず注記だけ足す案: 名前を読む側が意味理解と誤解するため、採りません。
- 保存ファイルを一括で書き換える案: 読む時の変換で足りるため、採りません。

## 試験

`tests/test_embedding_retrieval.py` で、偽のProviderと合成画面を使い確認します。実際のゲーム画面や学習済みモデルは使いません。

## 残件

- Live / Headless Sessionの段への接続（`pipeline.py` などは、別のPRが変更中のため今回は触りません）。
- Capability宣言の構成（composition）への登録と、画面への表示。
- UI Memory / Knowledgeの参照への統合。
- 実機での検索時間のp50 / p95とRAMの測定。今回は測る仕組みだけです。
- `EmbeddingMemory` は問い合わせのたびにファイル全体を読みます。記録が増えた場合の索引（ANNなど）は未実装です。
- 意味ベクトルの学習済みモデルのProviderは未実装です。
