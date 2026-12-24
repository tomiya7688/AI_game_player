# Issue #171 Promotion / Rollback Gate 設計と検証

Parent: #36（兄弟: #170 Challenger Update、#173 Candidate Evaluation Runner）。最終確認日: 2026-11-07。

## 目的と範囲

#170の`ChallengerArtifact`を、比較評価の数値から採否（promote/reject）し、Champion pointerの版追跡・rollback・監査を提供する。Knowledge Snapshot専用の`KnowledgePromotionGate`（#532、[knowledge_promotion](../architecture/knowledge_promotion.md)）とは別で、認識・判断の校正parameter（`ComponentParameters`）を対象にする。

対象外: 比較評価そのものの実行（#173）、実runtimeからのpointer読取り・自動学習配線（#422等）、test synthesis、無制御なオンライン自己更新。

## 入口

| 入口 | 役割 |
|---|---|
| `ChampionRegistry(path).initialize(champion, at=)` | component×scopeの初回Championを登録 |
| `.decide(artifact, evaluation, criteria, at=, publish_guard=)` | 採否を計算し、昇格ならpointerを切替。結果は`PromotionDecision`。任意の`publish_guard`には状態ファイルの置換だけを渡し、許可された時に呼ぶ |
| `.rollback(component, scope, reason=, at=)` | 直前のChampionへ戻す。reasonは`operator_request`/`regression_detected`/`safety_stop` |
| `.champion(component, scope)` / `.audit_events()` | 現在のChampion・監査の読取り |

## 採否の規則（`decide`）

外部の`passed`フラグは受け付けず、`CandidateEvaluation`の数値からGateが計算する。却下理由は固定コードで、1〜3の前提（stale・評価不一致・評価の鮮度）は他の条件を調べずに単独の理由で返し、4〜7の数値条件は満たさないものをすべて列挙する。

1. 現在のChampionが`artifact.parent`と一致しない → `stale_champion`（同じartifactの二重昇格もここで拒否）
2. 評価の`artifact_id`・champion/challenger hashがartifactと一致しない → `evaluation_mismatch`
3. 評価の`evaluated_at`が、そのtargetの最後の変更（初期化・昇格・rollback）の時刻`last_change_at`以前 → `stale_evaluation`（rollback後に、変更前に測った評価で再昇格させない。再評価は変更後に測り直す）。判定時刻より後の`evaluated_at`は`evaluation_in_future`
4. 件数が`min_target_cases`/`min_regression_cases`未満 → `insufficient_*_cases`（失敗・Timeoutを母数に含めて渡す前提）
   - 故障(例外・時間超過・型違反)の数はarmごとに`target_failures_*`/`regression_failures_*`として別に受け取る。件数は実測の母数のまま渡し、故障の増加は件数ではなく故障数で表す。Challengerの故障がChampionより増えた群は、accuracyが同じでも`target_failures`/`regression_failures`で却下する（4〜7の数値条件と同様、満たさないものをすべて列挙する）。
5. 対象指標の改善が`min_target_gain`未満 → `no_target_improvement`
6. 回帰指標の低下が`max_regression_drop`（既定0）を超える → `regression`（対象指標が大きく改善しても昇格しない）
7. `resource_cost`が`max_parameter_bytes`/`max_delta_bytes`を超える → `resource_exceeded`

指標の差は9桁へ丸めて基準と比べる（浮動小数の誤差で境界値の昇格を落とさないため。基準との差が4e-10未満の改善は基準を満たすとみなす許容誤差）。全て満たした時だけ昇格し、旧Championを履歴（最大32）へ積んでpointerを切り替える。却下もaudit eventに残る。

## 状態と監査

`publish_guard`は却下の監査の公開にも通ります。guardが拒否した場合は、却下の監査も記録されません（#1015）。

1ファイルのJSON（`schema: challenger-champion-registry`）。targetごとにChampion・rollback履歴・`last_change_at`を持つ。評価の再利用防止は監査ログではなくこの`last_change_at`（targetごとに1つの単調な時刻）で行うので、監査の保持上限(128件)に依存せず永続的に効き、状態は増えない。各操作は`cross_process_file_lock`内で状態を読み直し、検証し、一時ファイル経由で原子的に置換する（失敗時は旧状態）。audit eventは`prev_digest`/`digest`のhash連鎖で、保持上限128件。切り詰めた分は`audit_base_digest`に連鎖を引き継ぐ。rollbackの`at`は直前の`last_change_at`より前にできない（時刻の巻戻しで使用済みの評価を再利用させないため、`invalid_input`で拒否。同じ秒は許すが、評価は`last_change_at`より厳密に後でなければ使えないので再利用はできない）。各audit event（却下を含む）は`state_digest`として、確定直後の全targetのChampion・rollback履歴(全要素)・`last_change_at`へのcommitmentを持つ。読込時は最新eventの`state_digest`を現在の状態から再計算して照合するので、最新が`reject`でも、昇格eventが監査の保持上限から落ちた後でも、rollback履歴の差し替え・差し込みを検出する（保存形式はschema_version 2）。読込時にkeyとparameterの整合、連鎖、重複key、NaNを検査し、不整合は`PromotionError(invalid_state)`にする。

## テスト（`tests/test_challenger_promotion.py`）

| 完了条件 | 試験 |
|---|---|
| 評価結果から採否できる | `test_improvement_promotes_and_moves_pointer`、`test_no_improvement_is_rejected_and_pointer_stays` |
| regression時rejectできる | `test_regression_is_rejected_even_with_big_gain`、`test_too_few_cases_are_rejected`、`test_resource_limit_is_rejected`、`test_evaluation_of_other_artifact_is_rejected` |
| promoted versionを追跡できる | `test_state_survives_new_registry_instance`、`test_stale_champion_is_rejected_after_another_promotion`、`test_targets_are_isolated_by_component_and_scope` |
| rollbackできる | `test_rollback_restores_previous_champion`、`test_rollback_reason_is_a_fixed_code` |
| audit trailがある | `test_audit_records_every_outcome_with_chain`、`test_tampered_state_is_rejected`、`test_audit_is_bounded_and_chain_stays_valid` |

## 制限と未実装

- 実runtime（Decision等）が`ChampionRegistry`のpointerを読む配線は未実装。
- 評価値の真正性は呼出側（#173）の責務。Gateは数値の範囲・対象一致・件数だけ検査する。
- 履歴32世代・監査128件を超えた古い分は保持しない。読込時にChampion pointerと世代は、保持している監査eventの最新状態と一致することを検査する。rollback履歴は最新eventの`state_digest`で全targetぶん照合する。ただしhash連鎖は署名ではないので、監査と状態をまとめて再計算できる書換えは検出できない（外部署名・外部anchorは範囲外）。
- Windows実機・複数processの同時書込みの実測は未実施（lockはdependency-freeなadvisory lock）。
- #426のaggressivenessは生成側にだけ影響し、本Gateの最低条件は弱めない。#427の複数candidateは、best candidateを1件ずつ`decide`へ渡す。
