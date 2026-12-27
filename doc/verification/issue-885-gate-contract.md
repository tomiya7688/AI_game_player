# 昇格Gateの食い違いの確認（#885）

要約: 2026-12-27に、`origin/main`（`8083a66`）で2つの昇格Gateの挙動を1回ずつ実行しました。3件の食い違いを確認しました。性能は測っていません。

## 何を、どう調べたか

コードを読んで立てた仮説を、一時ディレクトリの状態ファイルと合成のSnapshotで確かめました。
データは`tests/test_knowledge_promotion.py`の`snapshot`・`cases`・`provider_factory`です。
環境はWindows 10、Python 3.14.11です。時間と資源の倍率は、揺れを避けるため1000にしました。

## 結果

| 仮説 | 操作 | 出力 |
|---|---|---|
| 無関係な却下で評価が無効になる | 評価中に、存在しない版の評価を1件実行する | 別の呼出しは`invalid_challenger`、元の評価は`rejected stale_evaluation`。単独でやり直すと`promoted accepted` |
| #532の差し戻しは往復する | 昇格後に`rollback(scope)`を3回呼ぶ | `old`、`new`、`old` |
| #171の基準は弱められる | 改善`1e-9`、低下`1.0`、件数1で`PromotionCriteria`を作る | 例外なく作成できる |

## 考えたこと

1件目は安全側（昇格しない側）の失敗ですが、有効な更新が失われます。
2件目は、差し戻した版が評価なしで本番へ戻るため、安全側ではありません。
3件目は、呼出側が条件を緩めても止まりません。`src`内には`PromotionCriteria`を直接作る呼出しがありません（`grep "PromotionCriteria("`で0件）。

対応は[設計](../design/issue-885-gate-contract.md)の子単位U2・U3・U4です。

## 再現手順

次の内容をファイルに保存し、リポジトリ直下で`PYTHONPATH="src;." python <ファイル>`を実行します（Linuxでは`src:.`）。

```python
import tempfile, sys
from pathlib import Path
from tests.test_knowledge_promotion import *
with tempfile.TemporaryDirectory() as d:
    store = KnowledgeSnapshotStore(Path(d)/"s"); gate = KnowledgePromotionGate(store, Path(d)/"p")
    old, new = snapshot("old"), snapshot("new", True); store.save(old); store.save(new)
    policy = KnowledgePromotionPolicy(max_latency_ratio=1000, max_memory_ratio=1000)
    gate.initialize_champion(old.scope, "old")
    def factory(k):
        # 評価中に別の却下を1件だけ確定させる
        if not getattr(factory, "done", False):
            factory.done = True
            print("concurrent", gate.evaluate_and_promote(old.scope, "missing", (), provider_factory, policy).reason)
        return provider_factory(k)
    r = gate.evaluate_and_promote(old.scope, "new", cases(old.scope), factory, policy); print(r.status, r.reason)
    r = gate.evaluate_and_promote(old.scope, "new", cases(old.scope), provider_factory, policy); print(r.status, r.reason)
    for _ in range(3):
        r = gate.rollback(old.scope); print(r.status, r.champion_version)
from ai_game_player.challenger_promotion_models import PromotionCriteria
print(PromotionCriteria(min_target_gain=1e-9, max_regression_drop=1.0, min_target_cases=1, min_regression_cases=1).fingerprint)
```
