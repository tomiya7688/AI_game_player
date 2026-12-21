# Issue #761 汎用評価の信号・軸レジストリ v2 の契約

- Spec-Status: READY
- Depends-On: なし（v1 の `evaluation_primitives.py` を読むだけで、変更しない）
- Decision-Gaps: none
- Parent: #760 / #710

## 要約

- 目的: 汎用評価へ入る「測った値」（信号）と「評価軸」を、ゲーム名に依存せず登録・検証する純粋な契約を作る。
- 状態: 実装中。契約だけを作り、パイプラインやGUIへは接続しない。
- 最終確認日: 2026-12-21
- 関連: #761（本件）、#760、#710、`src/ai_game_player/evaluation_primitives.py`（v1、変更しない）

## 賢者ミスクへの寄与

評価の入口で「何を、どの確からしさで、どの出所から測ったか」を型で固定します。観測・予測・推測を別々に保つため、予測や推測が観測と混ざって事実のように扱われることを防ぎます。良し悪しの判断は信号に持たせず、後続の判断機へ任せます。これにより、人がゲームを見て判断する時と同じく、測った事実と見込みを区別できる土台になります。

## 背景と目的

v1（`evaluation_primitives.py`）は、6軸の固定の値（-1〜1）と信頼度だけを扱います。新しいゲームの値（体力、ダイアログの開閉、敵との距離など）を足すには、コア側の分岐が必要になります。

目的は次の3点です。

1. 信号は型・値域・出所・世代を持ち、不正な値を入口で拒否する。
2. 軸はレジストリに登録する。ゲーム固有の値は、コードの分岐ではなく登録で追加する。
3. v1 の6軸の結果（JSON）と順序・重みは変えない。

## 処理の流れ

```mermaid
flowchart LR
  A[ホストが測った値] --> B[EvaluationSignalV2 の検証]
  B --> C[SignalStep にまとめる]
  C --> D[世代・frame・容量の検査]
  D --> E[同一根拠の重複を除く]
  E --> F[軸レジストリで単位・較正の検査]
```

## 固定API（本文どおり）

- `EvaluationSignalV2`（frozen / slots）:
  - 種類と値: `key`、`kind`（NUMERIC・BOOLEAN・CATEGORY・VECTOR）、`value`、`availability`（OBSERVED・INFERRED・PREDICTED・UNKNOWN・UNOBSERVABLE）。
  - ホスト由来: `observation_ref`、`session_id`、`target_id`、`source_generation`、`run_generation`。
  - 時刻と位置（任意）: `frame_sequence`、`clock_id`、`captured_ns`、`entity_ref`、`region_ref`。
  - 単位と信頼度: `unit`、`confidence_kind`（UNASSESSED・HEURISTIC・CALIBRATED）、`confidence`。
  - 出所と根拠: `correlation_group`、`producer_id`、`producer_version`、`evidence_refs`。
- `EvaluationAxisSpecV2`（frozen / slots）:
  - 識別と向き: `axis_id`、`description`、`kind`（BENEFIT・COST・NEUTRAL_MEASURE）。
  - 入力と設定: `normalization_id`、`source_signal_keys`、`default_enabled`、`goal_dependent`、`operator_capabilities`。
- `EvaluationAxisRegistry.register(spec)`: 新しい `RegistrySnapshot` を返す。元の snapshot は変えない。
- `evaluate_signal_contract(signal, registry)`: `ValidationResult` を返す。

## 固定API外の補助型（本書で決定）

固定APIに「同じ step で複数の信号を保持する入れ物」がないため、次を追加します。

- `SignalStep`: 1 step の信号の集まり。`source_generation`・`run_generation`・`frame_sequence` の不一致を拒否する。同じ識別子（key・availability・target・entity・region・producer）の重複を拒否する。
- `ValidationResult`: 合否と理由の一覧。
- `RegistrySnapshot` / `ProducerSpec`: 登録時点の版と capability を固定する値。
- `EvaluationCapacityError`: 容量超過を表す例外。`reason` は `capacity_exceeded`。切り捨てず、分割して再評価する必要があることを示す。

## 決定事項

| 項目 | 決定 | 理由 |
|---|---|---|
| 値の正規化 | `__post_init__` では値を変えず、検証だけする | frozen の値を書き換えないため。整数の `45` と実数の `45.0` は等しく扱う |
| bool の扱い | NUMERIC と VECTOR の要素は `bool` を拒否する | Python では `bool` が `int` の子クラスのため |
| value と availability | UNKNOWN・UNOBSERVABLE だけ `value=None`。それ以外は value 必須 | 0 と未知を区別する |
| CATEGORY の値 | `[a-z0-9_.-]{1,128}` だけ | 空白や改行を含む文を値として通さない（生テキストの命令化を防ぐ） |
| key・unit | 正規表現の完全一致（`fullmatch`）。末尾の改行も拒否 | `re.match` の `$` は末尾改行を許すため |
| CALIBRATED | 較正 capability を持つ producer が、同じ版で登録されている時だけ ok | 自己申告の信頼度を較正済みへ格上げしない |
| 同一根拠の重複 | `(observation_ref, entity_ref, frame_sequence, correlation_group)` で1件に数える | 別モデルの同じ元データ由来の OCR を独立票にしない |
| 容量 | 1 step 128 信号、登録 128 軸、evidence 16 件、生データ 64KiB。超えたら例外 | 切り捨てて「変化なし」にしないため |
| 観測と予測 | 同じ key でも availability が違えば別の識別子として保持する | 予測を観測の値へ上書き・平均しないため |
| 旧6軸 | `builtin.progress` ほか6軸を投影する。順序は `PRIMITIVES`、重みは `DEFAULT_WEIGHTS` と一致させる | v1 互換を保つため |

## 受入条件と試験の対応

| 受入条件 | 試験（`tests/test_evaluation_signals.py`） |
|---|---|
| `state.health=45` と `45.0` は同じ unit で合法 | `test_integer_and_float_same_value_are_both_legal` |
| `False`・NaN・Inf は拒否 | `test_bool_nan_and_inf_are_rejected` |
| value=0 の OBSERVED と UNKNOWN の None は別 | `test_zero_observed_differs_from_unknown_none` |
| 健康 60→45 の良し悪しを信号が持たない | `test_signal_has_no_goodness_field` |
| 予測の HP 減を観測へ変換しない | `test_predicted_value_is_kept_separate_from_observed` |
| CALIBRATED は較正 producer が無い時に拒否 | `test_calibrated_requires_registered_calibrator` |
| dialog_open=true と score=110 を同じ step に保持 | `test_step_keeps_boolean_and_numeric_together` |
| 世代違い・frame 逆行は拒否 | `test_generation_mismatch_and_frame_regression_are_rejected` |
| 同じ根拠の OCR 2件は独立根拠 1件 | `test_correlated_ocr_counts_as_one_evidence` |
| `physics.velocity`・`quest.key_obtained` をゲーム名なしで登録 | `test_new_axes_register_without_game_specific_code` |
| 同じ axis_id の再登録は拒否し、旧 snapshot は変わらない | `test_duplicate_axis_is_rejected_and_old_snapshot_is_kept` |
| 改行・空白を含む key と CATEGORY の値を拒否 | `test_raw_text_is_rejected_as_key_or_category` |
| 容量超過は切り捨てず例外 | `test_capacity_limits_raise_instead_of_truncating` |
| 旧6軸の JSON 互換 | `test_v1_primitive_result_json_is_unchanged`、`test_builtin_projection_matches_v1_order_and_weights` |
| コアに特定ゲームの分岐がない | `test_new_modules_have_no_game_specific_branch` |

## 代替案

- 信号を `dict` で渡す案は、型と値域の検査を呼び出し側へ任せるため採らない。
- 登録を `EvaluationResult` に直接入れる案は、v1 の固定6軸を壊すため採らない。
- 信頼度の格上げを `confidence_kind` の変更だけで行う案は、自己申告を較正と偽れるため採らない。

## 残件

- 異なる epoch や無効な時刻を `UNKNOWN` へ変換する処理は、本Issueでは実装しない（取得元の実装が必要）。
- 生 JSON の 64KiB 検査は `check_raw_payload_size` として用意するが、取得側へ接続しない。
- 信号から価値判断・GUI・Goal式への接続は、後続子Issueで行う。
- 処理負荷の #425 profile 測定は未実施。
