# Issue #426 Adaptation Aggressiveness（適応の積極度）

- Spec-Status: READY（スライス: 純粋な写像のみ）
- Depends-On: #427（`SearchPlan.from_aggressiveness`を再利用）。#170・#171・#173・#187は既存の契約を変えない。
- Decision-Gaps: 個別Adapter（Knowledge・Calibration・Model Trainer）への接続方法、per-game/per-componentのoverride保存（#279）、UI sliderは本スライスでは未決。残件に記録する。
- 最終確認日: 2026-12-25

## 要約

- 目的: ユーザーの0..100の積極度を、各Adapterの更新量・証拠量・更新間隔・探索幅の上限へ安全に写す。
- 状態: 外部副作用の無い純粋な型と関数を追加した。設定の保存、UI、Adapterへの接続は未実装。
- 関連: `src/ai_game_player/adaptation_aggressiveness.py`、`tests/test_adaptation_aggressiveness.py`、[#427設計](issue-427-challenger-search.md)

## 現状調査

| 既存 | 使い方 |
|---|---|
| `SearchPlan.from_aggressiveness` (#427) | 0..1の積極度から探索の評価回数・歩幅・上限levelを写す。本スライスはこれを再利用し、写像の式を重複させない |
| `ChallengerUpdatePolicy.intensity` (#170) | 数値strategyの更新量上限（0..1）。本スライスの`max_update_fraction`はこの上限の候補値になる |
| `ChampionRegistry.decide` (#171) | 採否のGate。積極度では変えない |

## 入出力

| 操作 | 入力 | 出力 |
|---|---|---|
| `AggressivenessSetting(percent)` | 0..100の数値（既定50） | 検証済みの設定。`normalized`で0..1 |
| `map_to_bounds(setting, max_evaluations, max_cost, seed)` | 設定と予算 | `AdapterBounds` |
| `diagnostic(bounds)` | 上限の組 | JSON互換の写像内容（診断表示用） |

## 写像の規則と上限

`a`は0..1の正規化値とする。すべて`a`に対して単調で、積極度が増えると緩くなる方向だけに動く。

| 上限 | 式 | 範囲 | 安全上の境界 |
|---|---|---|---|
| `max_update_fraction` | `min(0.05 + 0.25a, 0.3)` | 0.05..0.3 | `SAFE_MAX_UPDATE_FRACTION`=0.3を超えない |
| `min_evidence_samples` | `max(10, round(200 - 150a))` | 200..50 | `MIN_EVIDENCE_FLOOR`=10を下回らない |
| `update_interval_snapshots` | `max(1, round(10 - 9a))` | 10..1 | 1以上 |
| `search_plan` | `SearchPlan.from_aggressiveness(a, ...)` | #427の範囲 | 評価回数は予算`max_evaluations`を超えない。`max_level`は1以下 |

## fail-closed

- 積極度は`bool`・文字列・`None`・NaN・無限大・範囲外を拒否する（`ValueError`）。
- `AdapterBounds`は安全上限を超える更新量、0以下の更新量、下限を割る証拠数、0以下の間隔を作れない。
- 予算（評価回数・費用）が不正なら`SearchPlan`の検査で拒否する。

## テストと完了条件の対応（`tests/test_adaptation_aggressiveness.py`）

| 完了条件 | 試験 |
|---|---|
| 0..100の積極度がある | `test_default_is_balanced_and_normalized`、`test_invalid_settings_are_rejected` |
| Balanced defaultがある | `test_default_is_balanced_and_normalized`（既定50） |
| 更新量・証拠量・間隔へ写せる | `test_mapping_is_monotone_and_strict_between_ends` |
| 安全上限・下限が積極度で超えない | `test_safety_ceilings_and_floors_hold_at_maximum`、`test_adapter_bounds_reject_values_beyond_safety` |
| 探索幅は#427と整合し予算を超えない | `test_search_plan_is_reused_from_challenger_search`、`test_search_budget_is_never_exceeded` |
| 診断へ写像内容を出せる | `test_diagnostic_is_json_compatible_and_lists_mapping` |
| 不正な予算を拒否する | `test_invalid_budget_is_rejected` |

## 決定事項

- 写像は一次式で、非線形の調整は行わない。根拠の無い曲線を仮定しないため。
- 上限の値（0.05..0.3、200..50、10..1）は本設計の初期値である。実ゲームでの効果は未確認で、#187等の評価で調整する。
- 探索部分は#427に任せ、式を複製しない。

## 代替案

- Adapterごとに別の写像表を持つ案: 設定の増加と重複を招くため不採用。Adapter固有の解釈は接続時に行う。

## 範囲外・残件

- Knowledge・Calibration・Model TrainerのAdapterへの接続（各Adapterが`AdapterBounds`を読む変更）。
- per-game/per-component overrideの保存（#279 Settings Profile Store）と、UI sliderおよび表示ラベル（Conservative/Balanced/Active/Aggressive）。
- 写像の値の実測による調整（実ゲームでの確認は未実施）。
- 積極度を上げても安全・回帰・資源の条件が弱まらないことの、Adapter接続後の統合試験。
