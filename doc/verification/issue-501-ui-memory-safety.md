# 検証記録: Issue #501 UiRecognitionMemory の位置再照合と横断昇格の安全化

- 最終確認日: 2026-12-27
- 関連: [設計](../design/issue-501-ui-memory-safety.md)、Issue #501、#10、PR #71
- 対象: `src/ai_game_player/ui_recognition.py`（`UiRecognitionMemory`、`UiPrototype.validation`）

## 何を確かめたか

1. 保存位置から動いたUIを、近傍探索で再検出できるか（位置変化）。
2. 近傍に同じ見た目が複数ある時に、位置を確定しないか（曖昧）。
3. 4x4輝度が同じでも操作結果（transition）が違えば、横断昇格しないか（反例）。
4. 同じ輝度・同じtransitionなら昇格し、動いた位置へ転用できるか（正例）。
5. 同じ見た目の否定例があれば昇格しないか。
6. 未知ゲームで誤検出しないか（false positive）。
7. 旧データ（検証印なし）を読めて、転用しないか（互換）。
8. 探索の計算量（検索回数・時間）の概算。

## 試験

決定論的な合成画面（fake フレーム）を使う。実ゲーム・実画面は使っていない。

| 観点 | 試験 | 結果 |
| --- | --- | --- |
| 位置変化の再検出 | `test_moved_ui_is_redetected_near_saved_position` | 保存位置(4,3)から(6,4)へ動いたUIを(6,4)で再検出 |
| 曖昧な画面 | `test_uniform_screen_is_not_confirmed_as_known_ui` | 一様な画面では確定せず空 |
| 未知ゲーム | `test_unknown_game_has_no_false_positive` | 別ゲームIDでは検出0件 |
| 同輝度・別transition | `test_same_brightness_different_transition_is_not_promoted` | 昇格0件 |
| 同輝度・transition無し | `test_same_brightness_without_transition_is_not_promoted` | 昇格0件 |
| 正例 | `test_shared_transition_is_promoted_and_transferred_when_moved` | 昇格1件（印 transition_shared_v1）、動いた位置(6,4)へ転用 |
| 否定例あり | `test_hard_negative_with_same_appearance_blocks_promotion` | 昇格0件 |
| 旧データ | `test_legacy_prototype_loads_but_is_not_transferred` | 読み込めるが転用0件 |
| 欠落時の既定値 | `test_prototype_from_dict_accepts_missing_validation` | validation は None |
| 既存の横断昇格 | `tests/test_ui_recognition.py::test_cross_game_prototype_requires_multiple_games`（更新） | transition一致時のみ昇格 |

関連試験の実行結果（`PYTHONPATH="src;.;tests" PYTHONUTF8=1`）:

- `tests.test_ui_memory_safety`、`tests.test_ui_recognition`、`tests.test_known_ui_cascade`、`tests.test_ui_embedding`、`tests.test_perception_stage` の計56件、すべて成功（終了コード0）。

## 計算量の計測（合成・1920x1080）

`detect_game` を、200x60 の要素を各サンプルに1件ずつ持つ画面で5回測った（実機ではない）。

| サンプル数 | p50 | max |
| --- | --- | --- |
| 10 | 48.8 ms | 58.4 ms |
| 50 | 333.0 ms | 375.9 ms |
| 200 | 1500.3 ms | 2013.7 ms |

- 1サンプルあたり約75候補の指紋を計算するため、固定位置照合（1候補）より重い。
- `samples()` の全件JSON読込は、200件で約7.5ms（今回の範囲では支配的ではない）。
- 結論: サンプル数が増えると探索が律速になる。実用には、探索範囲の縮小、サンプル数の上限、索引、またはROI指定が要る。これは未実施（残件）。

## 分析と解釈

- 反例（同じ4x4輝度・別の操作結果）は、新しい昇格条件で昇格しない。根拠は transition_id の一致であり、実際の画面遷移の観測ではない。
- 位置の精度は4x4指紋の解像度に制約される。8px幅を2px動かした試験では、同点の中心化で元の位置へ戻った。数px未満は決まらない。
- 曖昧判定は一様な背景で確定を止めるため、false negative を増やす方向に働く。誤昇格より安全側として選んだ。

## 未検証・残件（完了条件の充足）

- 実Outcome（画面遷移の観測）によるvalidation: 未実装。transition_id の一致で代用しているため、完了条件を満たさない。
- 独立したObservation/Verifier/Safetyによる入力前確認、soft priorとしての接続: 未実装（完了条件を満たさない）。
- 探索回数・I/O・メモリ・p95の実運用計測、全sample再読込の対策: 合成の計測のみ。対策は未実施（完了条件を満たさない）。
- 実画面（位置移動・resize・scroll）での再現: 未確認。試験は合成画面のみ。
- 2ゲームの偶然一致の大規模fixture: 反例は少数の合成画面のみ。
- 既存の保存データ: 旧 prototypes は読めるが転用されない。次回 `promote_cross_game` で置き換わる。旧 samples の扱いは変えていない。
- レビュー（Codex、Claude、Antigravity、Jules、Continue、Qwen、Grok、PR時のCodeRabbit）: 本記録の時点では未実施。
