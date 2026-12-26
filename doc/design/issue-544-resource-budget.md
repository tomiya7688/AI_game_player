Spec-Status: DONE（実装と試験まで。実機の既定値測定と接続は残件）
Decision-Gaps: 既定値はすべて仮の値・未測定。reference hardware（GTX1080、32GB RAM）での実測は未実施。
Parent: #425
Last-Checked: 2026-12-25
Depends-On: #221 hardware profile・#222 model cost profile（いずれも本リポジトリに実装がないため、入力は呼出し側が渡す値として扱う）。#279 Profile Storeは未実装のため、保存は独立したJSONファイルで行う。

# Issue #544 版付きResourceBudgetとPreset契約

## 要約

#425 の複数成果物のうち、「資源予算の契約」だけを切り出します。予算は版付きの型で、絶対値と割合の両方を扱い、保存・読込・検証ができます。Preset（Auto・Lightweight・Balanced・Performance）は予算の既定値を選ぶだけです。ハードウェアの可否は、ユーザーのPresetより優先します。OSの強制上限と安全上限は、Presetや上書きで無効化できません。

目的は、後続の#425（Mode admission・設定UI）が使う型と判定関数を先に固定することです。実行経路（pipeline・perception_stage・safety_guard）には接続しません。

## 成果物

- `src/ai_game_player/resource_budget.py`（新規）: 予算の型、Preset解決、保存・読込、操作の分類、ボトルネックの判定
- `tests/test_resource_budget.py`（新規）: 受入条件ごとの試験
- `doc/design/issue-544-resource-budget.md`（本文書）
- `doc/versions.md` への1項

## 現状調査

- `runtime/resource_stability.py` と `runtime/resource_probes.py` は、プロセスの資源（RSS・ハンドル数）を観測するprobeです。予算の判定は行いません。今回は依存しません。
- `light_adaptation_budget.LightAdaptationBudget` は、軽量更新1回の件数・時間・メモリの上限です。全体の資源予算ではないため、今回は置き換えず、そのまま残します。
- `atomic_json.stage_json_write` は、同じディレクトリの一時ファイルへ書いてから `os.replace` で公開します。保存に再利用します。
- `knowledge_scope.validate_identifier` は、識別子の形式と認証情報の混入を検査します。Preset名などの識別子の検証に再利用します。
- `#221`（HardwareProfile）と `#222`（ModelCostProfile）の実装は本リポジトリにありません。今回は、hardwareの値（総量・空き量・VRAM）とmodelの実測コストを、`HostFacts` と `OperationCost` として呼出し側から受け取ります。値が無い項目は `None`（未知）として扱い、推測値は作りません。
- `tools/check_gpu_vram_budget.py` はGPUのVRAMの点検スクリプトで、予算の型ではありません。重複しません。

## 入出力

### 入力

- `HostFacts`（hardware）: `total_ram_bytes`・`available_ram_bytes`・`total_vram_bytes`・`gpu_present`・`cpu_percent`・`gpu_percent`。値が取れない項目は `None` です。`total_vram_bytes` が `0` のときは「VRAMなし」と扱い、`None` は「不明」と扱います。
- `Preset`: `AUTO` / `LIGHTWEIGHT` / `BALANCED` / `PERFORMANCE` のいずれか。
- `user_overrides`: 任意の上書き（`ResourceBudget` の一部の項目）。
- `OperationCost`（操作1件の実測コスト）: RAM・VRAM・CPU・GPU・推論p95・キュー待ち・ディスク書込み量。

### 出力

- `ResolvedBudget`: 解決後の `ResourceBudget`、Presetの名前、各項目の出所（`hardware` / `preset` / `user` / `hard_limit`）、補正の理由（診断）、`gpu_training_allowed`（真偽）。
- `OperationClass`（文字列Enum）: `LIGHT` / `MODERATE` / `HEAVY` / `BLOCKED`。
- `LoadResult`: 読込した予算、出所（`file` / `default`）、理由（固定語彙）。

## 予算の型（`ResourceBudget`）

版は `schema_version = 1` です。絶対値と割合は `ResourceAmount` で表します（`kind` は `absolute` か `ratio`。`ratio` の値は0より大きく1以下）。

| フィールド | 型 | 条件 |
| --- | --- | --- |
| `schema_version` | int | 1 のみ |
| `max_ram` / `reserve_ram` | ResourceAmount | 総量に対する割合、または絶対量（bytes、0以上） |
| `max_vram` / `reserve_vram` | ResourceAmount | 同上。VRAM総量が不明・0なら使用量は0 |
| `max_cpu_percent` | float | 0より大きく100以下 |
| `max_gpu_percent` | float | 0より大きく100以下 |
| `max_inference_p95_ms` | float | 0より大きく60000以下 |
| `max_queue_wait_ms` | float | 0以上60000以下 |
| `max_disk_write_bytes_per_s` | int | 0以上 |
| `training_priority` | int | 1以上9以下（小さいほど優先。shared-queueと同じ向き） |
| `pressure_hysteresis` | float | 0以上0.5未満（割合） |

## 上限（OS強制・安全）

Presetと上書きは、次の硬い上限の内側でしか動きません。契約外の型・範囲（負数、NaN、無限大、100超の割合など）は `ValueError` で拒否します。硬い上限を超える値は上限へ丸め、`hard_floor_applied:<項目>` または `hard_cap_applied:<項目>` を診断に残します。

- `reserve_ram` の下限: 総量の 10%、または絶対値で 2 GiB のうち大きい方（仮の値・未測定）
- `reserve_vram` の下限: VRAM総量の 10%（仮の値・未測定）
- `max_cpu_percent` の上限: 90（仮の値・未測定）
- `max_gpu_percent` の上限: 95（仮の値・未測定）

これらは「OS強制・安全の上限は preset で無効化できない」を守るための下限と上限です。実機の値ではありません。

## Presetの既定値（仮の値・未測定）

| 項目 | Lightweight | Auto（既定の中間） | Balanced | Performance |
| --- | --- | --- | --- | --- |
| `max_ram` | 40% | 50% | 60% | 70% |
| `reserve_ram` | 30% | 25% | 20% | 15% |
| `max_vram` | 40% | 60% | 75% | 85% |
| `reserve_vram` | 25% | 20% | 15% | 10% |
| `max_cpu_percent` | 50 | 70 | 80 | 90 |
| `max_gpu_percent` | 60 | 80 | 90 | 95 |
| `max_inference_p95_ms` | 500 | 1000 | 2000 | 4000 |
| `training_priority` | 9 | 5 | 5 | 3 |

- 上の数値はすべて仮の値です。reference hardwareでの測定はまだ行っていません。
- Auto は、ハードウェアが分かればその値で各項目を決め、不明な項目はBalancedの値を使います。実測から決める処理は未実装です。

## ハードウェアによる可否（優先順位）

優先順位は次の順です。

1. 硬い上限（OS強制・安全）
2. ハードウェアの可否（例: VRAMが0または不明なら、GPU学習は不可）
3. ユーザーの上書き
4. Preset
5. Presetの既定値

そのため、VRAMが0または不明の環境では、Performanceを選んでも `gpu_training_allowed` は偽のままです。

## 失敗時の扱い

- VRAMが0または不明: `gpu_training_allowed = False`、`max_vram` の使用量は0。Presetの値は無視せず診断に残します。
- RAMの総量が不明なら、割合の上限は仮の4GiBを使い、診断 `ram_total_unknown:fallback_4GiB` を残します。未測定（`None`）の実測値を0として扱うことはしません。
- 保存ファイルが無い: 既定値（Auto）を使い、理由 `missing` を返します。ファイルは作りません。
- 保存ファイルが壊れている・版が違う・サイズが64 KiBを超える: 既定値を使い、理由 `invalid` を返します。壊れたファイルは上書きせず、利用者が直せるように残します。
- 上書きが契約外（例: 負の値、無限大、NaN、硬い上限を外す値）: `ValueError` を返し、既定値へは黙って戻しません。

## 操作の分類

`classify_operation(cost, resolved)` は、次の順に判定します。最初に当たった規則で決まります。

1. 実測のRAM・VRAM必要量が未測定（`None`）なら `BLOCKED`
2. VRAMを使う操作で、GPU学習が不可なら `BLOCKED`
3. RAM・VRAMの必要量が上限（`max_*`）を超えるなら `BLOCKED`
4. 空きRAMが分かっていて、必要量が `空きRAM - 予約RAM` を超えるなら `BLOCKED`
5. CPU・GPU・推論p95・キュー待ち・書込み量のどれかが上限を超えるなら `HEAVY`。RAM・VRAMの使用率が 50% を超えても `HEAVY`
6. CPU・GPU・推論・キュー・書込みのどれかが未測定、またはRAM・VRAMの使用率が 25% を超えるなら `MODERATE`
7. それ以外は `LIGHT`

閾値（50%・25%）は仮の値です。

## ボトルネック

`dominant_bottleneck(cost_snapshot, budget)` は、予算の使用率が最も高い資源の名前を返します（`vram` / `ram` / `cpu` / `gpu` / `inference` / `queue` / `disk`）。どれも上限を超えなければ `None` を返します。

ヒステリシスは `apply_hysteresis(was_active, value, limit, hysteresis)` で判定します。入るのは `value >= limit`、出るのは `value < limit * (1 - hysteresis)` のときだけです。境界付近で振動しないようにします。

## テスト（受入条件ごと）

| 受入条件 | 試験 |
| --- | --- |
| Budget profileを保存・読込・validationできる | 往復で同じ値になること。版違い・サイズ超過・壊れたJSON・契約外の値を拒否すること |
| unknown GPUやVRAM 0でも安全な既定値へfallbackする | VRAM 0・None の両方で `gpu_training_allowed` が偽、VRAMを使う操作が `BLOCKED` になること |
| Hardwareによる可否・ユーザーpresetの優先順位を再現する | Performanceを選んでもVRAM 0なら学習不可。ユーザー上書きがPresetより優先し、硬い上限より優先しないこと |
| fake/negative/failure caseを追加する | 不正入力、保存失敗、読込失敗、ヒステリシスの振動 |
| p50/p95/resource/overheadの検証 | `resolve` と `classify_operation` の時間を1000回測り、p95が仮の上限（5 ms）未満であることを確認する。上限は仮の値で、実機の測定ではない |

## 残件（次の作業）

- #221 HardwareProfile の実装と接続（`HostFacts` を実測値で埋める）
- #222 ModelCostProfile の実装と接続（`OperationCost` を実測値で埋める）
- #279 Profile Store への保存先の移行
- reference hardware（GTX1080、32GB RAM）での既定値の実測と、本文書の仮の値の置き換え
- Mode admission・設定UIへの接続（#425 の残り）
- 実行経路（pipeline・perception_stage・safety_guard）への接続は、本Issueの対象外のため未実施
