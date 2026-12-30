# Issue #880: 期待と操作結果の比較（outcome_surprise）と MacroTrigger の証拠拡張

- Spec-Status: READY
- Depends-On: #877（MacroTrigger、マージ済み）、#1014（unknownness・recovery_session_adapter の主経路接続、マージ済み）
- Decision-Gaps: しきい値（`DEFAULT_SURPRISE_THRESHOLD=0.5`）と最小信頼度（`DEFAULT_MIN_PREDICTION_CONFIDENCE=0.5`）は仮値です。確定は #881 で行います。
- Parent: #864、#868
- Last-Checked: 2026-12-30

## 要約

- 目的: 評価予測（`CandidatePrediction`）と実際の操作結果を比較して期待と結果の食い違い（驚き）を判定し、`MacroTrigger` で `unknownness_high`・`outcome_surprise` を扱えるようにします。
- 状態: 比較器と Trigger 証拠の受け口を実装済みです。`MacroTriggerMonitor` 自体は外部部品を import せず、未接続時（既定値 `False`）は発火しません。
- 関連: [MacroTrigger 設計](issue-877-macro-trigger.md)、[unknownness・recovery 接続](issue-1014-unknownness-recovery-wiring.md)。

## 成果物

| ファイル | 内容 |
|---|---|
| [outcome_surprise.py](../../src/ai_game_player/outcome_surprise.py) | `OutcomeSurpriseResult`、`compare_prediction_to_actual`、`evaluate_outcome_surprise` |
| [macro_trigger.py](../../src/ai_game_player/macro_trigger.py) | `TriggerReason` に `UNKNOWNNESS_HIGH`・`OUTCOME_SURPRISE`、`TriggerEvidence` に同名の任意項目（既定 `False`）を追加 |
| [test_outcome_surprise.py](../../tests/test_outcome_surprise.py) | 比較器・境界値・誤検出防止・MacroTrigger 連携の単体テスト |

## 賢者ミスクへの寄与

予測した改善が外れたときや未知度が高まったときに、定時のポーリングに頼らず大局判断を再起動できる証拠を揃えます。低信頼な予測や未確定の `ongoing` 結果では発火しないため、無駄な再計画を防ぎます。

## 設計の要点

1. **比較器（`compare_prediction_to_actual`）**: 信頼度が `min_confidence` 以上かつ実測値が有限数値（`bool` を除く）の軸だけを比較し、1軸でも絶対誤差が `threshold` 以上なら `surprised=True` を返します。
2. **OutcomeAssessment 変換（`evaluate_outcome_surprise`）**: `status == "success"` は `progress=1.0`、`status == "failure"` は `progress=-1.0` へ写像します。`ongoing` など未確定状態は実測軸を空にして誤検出を防ぎます。
3. **非破壊の受け口（`MacroTrigger`）**: `macro_trigger.py` には新しい import を増やさず、`TriggerEvidence` の既定値 `False` で未接続時は絶対に発火させません。不応期中に解消した理由は保留から捨てます。

## 受入条件とテスト対応

| 受入条件 | 試験 |
|---|---|
| 未接続時は Trigger が成立しない | `test_outcome_surprise.py::test_macro_trigger_accepts_unknownness_and_outcome_surprise` および既存 `test_macro_trigger.py` |
| 期待と結果の食い違いが Trigger の証拠になる | `test_failure_after_positive_prediction_triggers_surprise`、`test_macro_trigger_accepts_unknownness_and_outcome_surprise` |
| 低信頼・未確定・非有限値で誤検出しない | `test_low_confidence_prediction_is_ignored`、`test_ongoing_outcome_has_no_comparable_axes`、`test_non_finite_and_bool_actuals_are_ignored` |
| `macro_trigger.py` が未接続部品へ依存しない | `test_macro_trigger.py::test_detection_imports_no_model_or_unconnected_parts` |

## 範囲外・残件

- しきい値・最小信頼度の実測による確定（#881）。
- 実行ループ全体から `MacroTriggerMonitor` を常時駆動する統合（#879 以降の呼出し制御）。
