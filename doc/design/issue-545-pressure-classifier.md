# Issue #545 LIGHT・MODERATE・HEAVY・BLOCKEDの負荷分類とHysteresis

Spec-Status: DONE（判定の純粋関数・状態つきadmission・試験まで。実行経路への接続は残件）
Decision-Gaps: 閾値・cooldown・scene係数はすべて仮の値で未測定。p50/p95の実測は検証記録に書く。
Parent: #425
Depends-On: #544 `resource_budget.py`（ResourceBudget・ResolvedBudget・OperationCost・classify_operation・apply_hysteresis）
Last-Checked: 2026-12-27

# Issue #545 負荷分類とHysteresis

## 要約

#544 の予算（`ResolvedBudget`）と操作の実測コスト（`OperationCost`）に、いま観測している資源の圧迫（RAM・VRAM・CPU・GPU・I/O・推論p95・キュー待ち）を重ねて、操作を LIGHT・MODERATE・HEAVY・BLOCKED のどれかに分類します。分類は同じ操作でも、ホスト・場面・資源の状態で変わります。

判定結果は admission（ADMIT・DEFER・REJECT）に変換します。圧迫が境界付近で揺れても admission が速く反転しないように、圧迫の入り・出にヒステリシスを、admission の緩和には cooldown を使います。

目的は、後続の#425（Mode admission・pipeline配線）が使う判定と理由の型を先に固定することです。pipeline・perception_stage・safety_guard には接続しません。

## 成果物

- `src/ai_game_player/pressure_classifier.py`（新規）: 観測値の正規化、圧迫の評価、操作の分類、状態つきadmission
- `tests/test_pressure_classifier.py`（新規）: 受入条件ごとの決定論的試験（12件）
- `doc/design/issue-545-pressure-classifier.md`（本文書）
- `doc/versions.md` への1項、[検証記録](../verification/issue-545-pressure-classifier.md)（測定と試験の記録）、`doc/guide/terms.md` への用語

## 関連

- 親の設計: [資源予算の設計（#544）](issue-544-resource-budget.md)
- 検証の記録: [issue-545-pressure-classifier.md](../verification/issue-545-pressure-classifier.md)

## 現状調査

- `resource_budget.py`（#544）は予算の型と「操作の静的な分類」（`classify_operation`）を持ちます。資源の観測値（空き量・使用率・p95）は扱いません。今回はこの関数を基底の分類として再利用します。
- `apply_hysteresis(was_active, value, limit, hysteresis)` は「値が大きいほど悪い」前提の関数です。今回は、RAM・VRAM の空きを「使用量と（総量−余力）」の比較に変換してから渡します。
- `ResourceBudget.from_mapping` は項目集合の完全一致を求めます。予算の型には項目を足しません。cooldown などは新モジュールの設定 `PressureTiming` に置きます。
- `OperationCost` は操作の実測コストです。種別（GPU学習・Journal I/O・Optional学習）は持たせず、新モジュールの `WorkItem` が持ちます。`OperationCost` は変えません。

## 入出力

### 入力

- `WorkItem`: `cost`（`OperationCost`）、`kind`（`WorkKind`: GENERIC・GPU_JOB・JOURNAL_IO・OPTIONAL_LEARNING）、`scene`（場面の識別子。未知は厳しい側）
- `ResolvedBudget`: #544 の解決済み予算。ホストの総量（`host.total_ram_bytes`・`host.total_vram_bytes`）を含む
- 生の観測値（辞書）: `sampled_at`・`available_ram_bytes`・`available_vram_bytes`・`cpu_percent`・`gpu_percent`・`disk_write_bytes_per_s`・`inference_p95_ms`・`queue_wait_ms`。欠けた項目・異常値は未知（None）として扱う
- `now`: 判定時刻（秒）。呼出し側が注入する。モジュールは時計を読まない

### 出力

- `AdmissionEvent`: 操作名、要求された分類（`desired`）、適用された決定（`decision`）、変化の有無、理由の列、時刻。`to_mapping()` で完全一致の比較ができる

## 処理の流れ

```mermaid
flowchart TD
    raw[生の観測値] --> san[sanitize_sample: 欠測・異常・古い値を未知にする]
    san --> ev[evaluate_pressure: 資源ごとの圧迫をヒステリシスで判定]
    prev[前回の圧迫集合] --> ev
    ev --> cls[classify_work: #544の基底分類に圧迫による格上げを重ねる]
    cls --> map[決定の対応: LIGHT/MODERATE→ADMIT, HEAVY→DEFER, BLOCKED→REJECT]
    map --> gate[AdmissionGate: 緩和はcooldown経過後だけ、厳格化は即時]
    gate --> evt[AdmissionEvent]
```

1. `sanitize_sample` が観測値を検査します。型違い・非有限・範囲外・空き量が総量を超える値は未知にします。`sampled_at` が無い、古すぎる、未来の場合は全項目を未知にします。
2. `evaluate_pressure` が資源ごとに圧迫の有無を決めます。前回圧迫していた資源は、値が「上限×(1−ヒステリシス)」を下回るまで圧迫のままにします。未知の資源は圧迫扱い（安全側）にし、理由を `*_UNKNOWN` で残します。
3. `classify_work` は `classify_operation`（#544）で基底の分類を求め、圧迫中の資源をその操作が使う場合だけ格上げします。格下げはしません。
4. `AdmissionGate` が決定を適用します。厳格化（ADMIT→DEFER、DEFER→REJECT など）は即時です。緩和は前回の決定から `cooldown_s` 以上経過した場合だけです。

### 圧迫の定義と格上げの表

| 資源 | 圧迫の判定 | 格上げ（この操作が使う場合） | 理由コード |
|---|---|---|---|
| RAM | 使用量 ≥ 総量−余力（ヒステリシスあり） | RAMを使う操作 → HEAVY | RAM_PRESSURE / RAM_UNKNOWN |
| VRAM | 使用量 ≥ 総量−余力 | GPU_JOB、またはVRAMを使う操作 → HEAVY | VRAM_PRESSURE / VRAM_UNKNOWN |
| CPU | CPU使用率 ≥ 上限 | 全操作 → MODERATE | CPU_PRESSURE / CPU_UNKNOWN |
| GPU | GPU使用率 ≥ 上限（GPU不在なら対象外） | GPU_JOB → HEAVY | GPU_PRESSURE / GPU_UNKNOWN |
| I/O | 書込み量 ≥ 上限 | JOURNAL_IO、または書込みを行う操作 → HEAVY | IO_PRESSURE / IO_UNKNOWN |
| 推論 | 推論p95 > 上限×場面係数。場面ごとに前回圧迫中なら、上限×場面係数×(1−ヒステリシス)を下回るまで圧迫のまま（場面別の状態を`AdmissionGate`が持つ。振動はadmissionのcooldownでも抑える） | OPTIONAL_LEARNING → HEAVY | INFERENCE_LATENCY / INFERENCE_UNKNOWN |
| キュー | キュー待ち ≥ 上限 | OPTIONAL_LEARNING → HEAVY | QUEUE_WAIT / QUEUE_UNKNOWN |

基底の分類（#544の `classify_operation`）でBLOCKEDになった操作は、圧迫の有無にかかわらずBLOCKEDです。理由は UNMEASURED_COST・GPU_TRAINING_DISABLED・OVER_HARD_LIMIT・OVER_AVAILABLE_RAM のいずれかで残します。VRAMの空き不足はBLOCKEDにせず、VRAM_PRESSURE（DEFER）として扱います。基底がMODERATE・HEAVYでも圧迫が無い場合は COST_OVER_BUDGET の理由を残します。

### 場面（scene）

場面は、推論の遅延をどこまで許すかを表す係数です。仮の値で、未測定です。

| 場面 | 推論p95の許容倍率 | 用途 |
|---|---|---|
| `realtime` | 0.5 | 操作の応答が直接見える場面（厳格） |
| `default` | 1.0 | 既定 |
| `turn_based` | 4.0 | 手番制で待てる場面 |

未知の場面は `realtime` として扱います（安全側）。

### 時刻と状態

- 時刻は注入します。判定で時計を読みません。
- `now` が有限でない場合は `ValueError` です（呼出し側の不具合）。観測値の異常は例外にせず未知として扱います。
- 時刻が逆行した場合は経過時間を0とみなし、緩和を止めます。
- 状態は「圧迫中の資源名の集合」と「操作ごとの直近の決定と時刻」だけです。イベント履歴は持ちません。操作ごとの状態は上限（256件）を超えると最も古いものから捨てます。

## 欠測・異常値の扱い（安全側）

| 状態 | 扱い |
|---|---|
| 観測値が無い・型違い・非有限・範囲外 | 当該資源を未知として圧迫扱い |
| 空き量が総量を超える | 当該資源の空き量を未知にする |
| 観測が古い（`max_sample_age_s` 超）または未来 | 全項目を未知 |
| 操作のコストが未測定（RAM・VRAMがNone） | BLOCKED（#544の規則を継承） |
| 場面が未知 | `realtime` の係数 |

## 仮の値（未測定）

| 項目 | 値 | 所在 |
|---|---|---|
| cooldown_s（admissionの緩和の最短間隔） | 10.0秒 | `PressureTiming` |
| max_sample_age_s（観測の鮮度上限） | 5.0秒 | `PressureTiming` |
| 場面係数 | 0.5 / 1.0 / 4.0 | `SCENE_INFERENCE_FACTORS` |

## テスト（受入条件ごと）

決定論的な試験にします。時刻は注入した値だけを使い、wall-clock のしきい値は assert しません。

| 受入条件 | 試験 |
|---|---|
| 同じ操作もホスト・場面・資源で分類が変わる | 同じ `WorkItem` を、ホストの総量・場面・観測値を変えて比べる |
| 圧迫の振動でadmissionが無制限に振動しない | 帯の幅を毎ティック超えるのこぎり波を入れ、反転回数が `期間/cooldown + 1` 以下であることを確かめる。帯の内側だけで振れる入力で、圧迫が反転しないことも確かめる |
| fake resource streamで理由と分類を再現できる | 固定の観測列を2回流し、イベント列を完全一致で比べる |
| 欠測・異常値・古い値は安全側 | NaN・負値・範囲外・空き＞総量・sampled_at欠落・古い値・未来の値で、ADMITにならないことを確かめる |
| 失敗ケース | 時刻が逆行しても緩和しない。非有限の時刻は ValueError |

p50・p95・オーバーヘッドは、`perf_counter` で測って `doc/verification/issue-545-pressure-classifier.md` に記録します。unittest には wall-clock の閾値 assert を入れません。

## 制約

- #544 の `ResourceBudget` 項目と保存形式は変えません。
- 実行経路（pipeline・perception_stage・safety_guard）への接続はしません。Safety hard rules・remote privacy・allowed inputs は変えません。
- 観測の取得元（OS API・GPU管理ライブラリ）は実装しません。呼出し側が辞書で渡します。

## 残件（次の作業）

- pipeline への配線（admission の結果を実際の実行可否に使う処理）。#425 の子 Issue で扱います。
- 観測の取得元（RAM・VRAM・CPU・GPU・I/O・推論p95・キュー待ち）の実装。
- 閾値・cooldown・場面係数の実機での測定。
- #221・#222 の hardware・model cost profile の実装（現状は呼出し側が値を渡します）。
