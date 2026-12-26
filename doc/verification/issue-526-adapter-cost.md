# Decision Provider Adapterの処理時間（#526）

## 結論

固定値のFakeを使うと、Adapterの1回の判断は、候補256件でも中央値が約0.12ミリ秒、95パーセンタイルが約0.25ミリ秒でした。これはAdapterと契約検査だけの時間です。実モデルの推論時間は含みません。

## 条件

- 日付: 2026-12-26
- 環境: Windows 10、Python 3.14.11。他の処理も動いている開発PCです。
- 入力: 同じ種類の候補を並べた固定の判断文脈です。
- 測る範囲: `DecisionProviderAdapter.choose_context`の全体です。EngineとVerifierとJournal記録は含みません。
- 回数: 各条件1000回を1回の実行で測りました。`time.perf_counter`と`statistics.quantiles`を使いました。

## 結果

| 候補数 | p50 | p95 |
|---|---|---|
| 3 | 0.036 ms | 0.082 ms |
| 32 | 0.048 ms | 0.102 ms |
| 256 | 0.119 ms | 0.247 ms |

## 考え

- Adapterの追加時間は、数十ミリ秒の判断周期に比べて小さいと考えます。
- 合否の閾値は置きません。実行間のばらつきは確かめていません。

## 再現

```text
PYTHONPATH=src python tools/benchmark_decision_provider_adapter.py
```

設計: [issue-526](../design/issue-526-provider-wiring.md)
