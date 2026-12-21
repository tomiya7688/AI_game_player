# 証拠の統合（#554）の処理時間とメモリ

## 結論

入力8件なら中央値は1ms未満です。上限の256件では中央値が約0.11秒、95パーセンタイルが約0.2秒です。上限の件数は、毎stepで使うには遅いです。

## 条件

- 日付: 2026-12-11
- 環境: Windows 10、Python 3.14.7、Intel64 Family 6 Model 158。他の処理も動いている開発PCです。
- 入力: 手法ごとに別の信頼度プロファイル。値は4種類。件数と同じ数のグループができます。
- 回数: 各条件200回。メモリは`tracemalloc`で1回の追加分の最大値を測りました。

## 結果

| 件数 | 条件 | p50 | p95 | 追加メモリ |
|---|---|---|---|---|
| 8 | 独立グループ | 0.48 ms | 1.26 ms | 4 KiB |
| 8 | 同じFrameで手法別 | 0.61 ms | 4.50 ms | 4 KiB |
| 256 | 独立グループ | 114 ms | 205 ms | 90 KiB |
| 256 | 同じFrameで手法別 | 111 ms | 202 ms | 90 KiB |

## 分析

`cProfile`では、256件の時間の約7割が`MethodReliabilityTable.resolve`でした。全プロファイルを順に比べるためです。次に大きいのは、`group_evidence`の総当たりです。

## 考え

実際の1回の入力は数件を想定しており、今は直しません。件数が増える配線（#555、#411）の時は、`resolve`に索引を付けます。

## 再現

次の内容を一時ファイルに保存し、`PYTHONPATH=src`で件数を引数にして実行します。

```python
"""#554: 上限256件の処理時間と追加メモリを測る。"""
import platform, statistics, time, tracemalloc
from ai_game_player.evidence_fusion import FusionInput, FusionPolicy, fuse_evidence
from ai_game_player.method_reliability import (
    MethodEvidence, MethodKey, MethodReliabilityProfile, MethodReliabilityTable, TaskCategory,
)

keys = [MethodKey(f"m{i}", "1", f"s{i}") for i in range(256)]
import sys
N = int(sys.argv[1]) if len(sys.argv) > 1 else 256
table = MethodReliabilityTable("t1", tuple(MethodReliabilityProfile(k, TaskCategory.TEXT, 0.6) for k in keys[:N]))
policy = FusionPolicy("p1")

def inputs(shared_frame):
    return tuple(
        FusionInput(MethodEvidence(f"e{i:03}", keys[i], TaskCategory.TEXT, "g", "s", 1, 1, 1,
                                   frame_id="f1" if shared_frame else f"f{i}", score=0.5), f"v{i % 4}")
        for i in range(N))

for name, data in (("独立グループ", inputs(False)), ("同じFrameで手法別", inputs(True))):
    times = []
    for _ in range(200):
        start = time.perf_counter()
        result = fuse_evidence(data, table=table, policy=policy, current_frame_generation=1)
        times.append((time.perf_counter() - start) * 1000)
    tracemalloc.start()
    fuse_evidence(data, table=table, policy=policy, current_frame_generation=1)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    q = statistics.quantiles(times, n=100)
    print(f"{name}: N={N} p50={q[49]:.2f}ms p95={q[94]:.2f}ms peak={peak / 1024:.0f}KiB groups={sum(r.group_count for r in result.ranking)}")
print(platform.python_version(), platform.processor())
```
