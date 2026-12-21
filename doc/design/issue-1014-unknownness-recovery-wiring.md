# Issue #1014: 未知の検出（unknownness）と回復（recovery_session_adapter）の主経路への接続

Spec-Status: READY

Depends-On: #870（判断機の宣言。main に型は入っているが Issue は OPEN のため、宣言の検証を使う場合はその完了を待つ）、#1012（判断可能性、マージ済み）

Decision-Gaps: なし（接続点と優先順位は本書で決める。根拠は下記）

Parent: #864、#866

## 目的

`UnknownnessMonitor`（`src/ai_game_player/unknownness.py`）と `RecoverySessionAdapter`（`src/ai_game_player/recovery_session_adapter.py`）は、部品として存在するが、主経路（`DecisionPipeline`）から使われていない。
本 Issue は、判断の各段で未知を評価し、回復の計画を主経路から起動できるようにする。
安全（Action Safety）の判定は、常に未知の判定より優先する。

## 賢者ミスクへの寄与

未知の状況で、確信の無い操作を続けると、誤った入力で状態を壊すおそれがある。未知を検出して操作を止め、回復の計画に従えば、誤操作の連鎖を防げる。Safety を優先するので、未知の判定が安全判定を覆すことはない。

## 現状調査

- `UnknownnessMonitor.evaluate(observation_id, evidence)` は、検出器の根拠（`UnknownnessEvidence`）を範囲ごとに融合する。呼出元は無い（`rg` で確認）。
- `RecoverySessionAdapter` は、`handle_event`（`SelfCheckEvent` を受ける）と `handle_result`・`handle_poll` を持つ。呼出元は `recovery_controller` 経由の self_check のみ。
- `DecisionPipeline`（`src/ai_game_player/pipeline.py`）の主経路は、`run`（判断）と `run_and_execute`（判断と入力）である。`run_and_execute` では、Action Safety の判定が入力の前にある。
- `UnknownnessResult` と `SelfCheckEvent` は型が違う。そのまま渡せないため、変換の層が要る。

## 手順

1. **評価の位置**: `run_and_execute` で、観測（`_read_candidates`）の後、候補を選ぶ前に `UnknownnessMonitor.evaluate` を呼ぶ。根拠は観測と同じ経路で集める。根拠が無い時は未知なし（score なし）として扱い、判断を止めない。
2. **変換**: `UnknownnessResult` が持続的な未知（`persistent_unknown`）を示した時だけ、`SelfCheckEvent` の一種として `RecoverySessionAdapter.handle_event` へ渡す。瞬間的な未知（`instant_unknown`）は、その 1 回の操作を見送る（入力しない）。
3. **優先順位**: 順番は、(a) Action Safety の BLOCK、(b) 未知の評価、(c) 候補の選択。(a) で止まれば (b) は行わない。未知で見送った場合も、Safety の記録は残す。
4. **回復**: `handle_event` が返した `RecoveryPlan` に従う。`REQUEST_STOP` は既存の停止要求の経路を使い、新しい停止経路は作らない。
5. **記録**: 未知の評価結果と回復計画は、既存の Event Journal へ記録する。Journal が書けない時は、Recovery の既存の fail-closed（停止要求へ昇格）に従う。

## テスト（受入条件と対応）

テストは決定論的な fake の観測と検出器で行う。ネットワークと GPU は使わない。

| 受入条件 | 試験 |
|---|---|
| 未知の検出が主経路で評価される | `run_and_execute` で `UnknownnessMonitor.evaluate` が 1 回呼ばれることを確かめる |
| 瞬間的な未知は、その回の入力を行わない | 瞬間的な未知の根拠を与え、入力 executor が呼ばれないことを確かめる |
| 持続的な未知は、回復計画を主経路から起動する | 持続的な未知で `RecoverySessionAdapter.handle_event` が呼ばれ、返された計画に従うことを確かめる |
| Safety の BLOCK は未知の判定より優先する | Safety が BLOCK の時、未知の評価が呼ばれず、入力も行われないことを確かめる |
| 根拠が無いときは判断を止めない | 根拠を空にして、従来どおり候補が選ばれることを確かめる |
| 既存の判断・実行の試験が壊れない | 既存の `pipeline` と `recovery` の試験が通る |

## 完了条件

- 上の試験が通る。
- 設計書と実装が一致している（実装後に本書を更新する）。
- 未接続の evidence 生成元（検出器から根拠を作る部分）は、本 Issue では扱わない。残件として Issue に書く。

## 代替案と不採用理由

- **未知の判定を Safety より先に置く**: 未知の判定が Safety の拒否を覆すおそれがあるため不採用。
- **未知を全て停止要求にする**: 瞬間的な未知で止まりすぎ、判断が進まなくなるため不採用。瞬間は見送り、持続だけ回復へ回す。
- **`UnknownnessResult` を `SelfCheckEvent` に作り替える**: 既存の self_check の型を変えるおそれがあるため不採用。変換の層を別に置く。

## 未決事項

なし（上の手順の決定は本書で行った）。

## 範囲外・残件

- 検出器から `UnknownnessEvidence` を作る部分（evidence 生成元）。別 Issue。
- 回復計画の実行の細部（`handle_result` の往復）。既存の試験で守られている範囲に限る。
- `DecisionPipeline` の別の経路（`run` のみの呼出し）への接続。主経路（`run_and_execute`）から始める。
