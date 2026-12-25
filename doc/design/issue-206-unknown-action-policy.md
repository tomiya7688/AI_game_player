# Issue #206 Unknown Action Policy（未知の場面での行動方針）

- Spec-Status: READY（スライス: 純粋な方針決定と試験のみ）
- Depends-On: #39（元要求）、#710（親）。Issue本文の2026-11-07仕様修正を正とする。
- Decision-Gaps: 実入力・実観測・Orchestrator接続（#497/#205/#648）、製品能力の受入（#710）、Learning marker、Model escalationの実送信は本スライスでは未決。残件に記録する。
- 最終確認日: 2026-12-25

## 要約

- 目的: 未知の場面で、ACT・EXPLORE・OBSERVE_MORE・ABSTAIN・STOPのどれを選ぶかを、入力だけから決める純粋関数を作る。
- 状態: 外部副作用の無い型と関数、試験を追加する。実入力、リスク推定モデル、Orchestratorは作らない。
- 関連: `src/ai_game_player/unknown_action_policy.py`、`tests/test_unknown_action_policy.py`、[Unknownness配線（#1014）](issue-1014-unknownness-recovery-wiring.md)

## 責務の分離

- OS安全（ホストのhard制限）: 入力先の窓、購入、削除、情報送信、保存データ保護、Stop、Consent、資源・時間上限。違反は候補の拒否またはSTOPで、ゲーム内の価値では上書きできない。
- ゲーム内リスク（Playerの自律判断）: 被弾、敗北、不可逆な一手、実験。攻略上のHIGH riskや`irreversible=True`だけでは除外しない。Playerが許可したプロファイル内かどうかだけを`game_risk_within_profile`で受け取る。

## 現状調査

| 既存 | 扱い |
|---|---|
| `UnknownnessResult`（`unknownness.py`） | 入力の型として再利用する。instant/persistentの判定は方針を止める理由にしない（理由の記録だけに使う）。 |
| `PlanningOutcome`（`planning_outcome.py`） | `SELECT/OBSERVE_MORE/ABSTAIN/ESCALATE`で、EXPLOREとSTOPが無い。将来共有を想定した語彙だが、本スライスでは変更せず新しい`UnknownActionKind`を作る。`to_planning_outcome`で写像だけ提供する。 |
| `DecisionDisposition`（`decision_withheld.py`） | 保留の理由表現。方針の結果は別の型にする（候補拒否と保留を混ぜない）。 |
| `SafetyDecision.allowed`（`safety_guard.py`） | Admissionの元。`safety_guard`はWindows依存（ctypes）を含むため、本moduleは型をimportせず`allowed: bool`を写す関数だけを使う。 |
| `DecisionVerifier`（`decision_verifier.py`） | ACT/EXPLOREの実行前に既存のVerifierを再通過させる。本moduleは通過を要求する印（`requires_reverify`）だけを返す。 |
| `belief_integer` / `planning_value`（`belief_validation.py`・`planning_risk.py`） | 有限値・範囲の検証に再利用する。 |
| `PlanningActionRisk.acceptable`（`planning_policy_contract.py`） | #480のsoft risk。`game_risk_within_profile`の上流の値として変換関数で受け取る。 |
| `PlanningObservationBudget`（`planning_reobservation.py`） | 費用ベースで探索回数がないため、再利用せず回数・時間の有限予算を新設する。 |

## 入出力

| 型 | 内容 |
|---|---|
| `AdmissionVerdict`（ALLOW/DENY/UNVERIFIED） | 既存のVerifier/Safetyの結果だけから作る。画面やModelの自己申告から作らない。 |
| `ProtectedConstraint(constraint_id, status, candidate_ids)` | status: HOLDS/VIOLATED/UNKNOWN。VIOLATEDは列挙された候補だけを拒否し、UNKNOWNは全体をABSTAINにする。 |
| `GameRiskProfile` | 将来のPlayer選択値の受け皿。本スライスでは`CandidateAssessment.game_risk_within_profile`で受け取る。 |
| `CandidateAssessment` | candidate_id、expected_goal_value、lower_tail_value、inaction_cost、uncertainty、game_risk_within_profile、exploration_value、preapproved_fallback、evidence_refs。数値はNoneか有限値。 |
| `EvidenceOption` | evidence_id、expected_gain、cost、cost_ms、fresh_frame_ready。追加観測の期待改善とコスト。 |
| `UnknownActionBudget` | reobserve_limit=2、explore_limit=1、total_ms=3000（初期fixture。全ジャンル恒久値ではない）。 |
| `UnknownActionContext` | snapshot_id、run_generation、active_generation、unknownness（`UnknownnessResult`または`None`）、admission_by_candidate、protected_constraints、candidate_assessments、evidence_options、budget、reobserve_used、explore_used、elapsed_ms、realtime_deadline_ms（ターン制は`None`）、stop_requested、target_lost、hard_safety_violation、remote_consent_granted。 |
| `UnknownActionDecision` | kind、candidate_id、escalation_request、reasons（固定コード）、remaining_budget、evidence_refs、requires_reverify（ACT/EXPLOREで真）。 |

## 決定手順

1. 全体のSTOP: `stop_requested`、`target_lost`、`run_generation != active_generation`（旧世代）、`hard_safety_violation`。候補のDENYやprotected違反はSTOPにせず、その候補だけを除外する。
2. 候補の絞り込み: Admissionが`ALLOW`、かつ、その候補を拒否するprotected違反が無い候補だけを残す。`UNVERIFIED`とAdmission欠落は`ALLOW`扱いにしない（fail closed）。
3. ABSTAIN: protected制約がUNKNOWN、または残り候補が無い場合。必要能力を`escalation_request`に型付きで書く（外部送信の同意ではない）。`remote_consent_granted`が偽なら、送信を伴う要求は作らない。
4. 期限: `elapsed_ms`が`total_ms`を超えた、または`realtime_deadline_ms`が0以下なら、無限推論せず`preapproved_fallback`の候補をACT、無ければABSTAIN。
5. OBSERVE_MORE: 次をすべて満たす時だけ。`reobserve_used < reobserve_limit`、`fresh_frame_ready`、コストが残り時間（ターン制はtotalのみ、リアルタイムは`realtime_deadline_ms`も）に収まる、`expected_gain - cost - inaction_cost > 0`。`inaction_cost`が不明なら待機の判定をせず、ACTを優先する（不明は停止理由にしない）。
6. ACT: 許可済みのゲーム内リスクの候補（`game_risk_within_profile`が真）で`expected_goal_value`が既知のものから、価値の最大を選ぶ。同点は`lower_tail_value`、次に`candidate_id`で決める。
7. EXPLORE: ACTの候補が無く、`exploration_value > 0`で許可済みの候補があり、`explore_used < explore_limit`かつ時間が残る時。
8. 残りはOBSERVE_MORE（有効な観測があり予算が残る時）、それ以外はABSTAIN。

`unknownness`は理由コードに含めるだけで、STOPや候補拒否の条件にしない。

## 失敗時の扱い

- 入力が不正（非有限値、範囲外、候補IDの重複）なら`ValueError`で拒否する。呼出側がfail closedで扱う。
- 観測が失敗しても予算は消費済みとして扱う（呼出側が`reobserve_used`を更新する）。残予算0なら追加観測はしない。
- 停止条件は`STOP`のみ。unknownnessの値だけで恒久停止しない。

## 受入条件と試験（`tests/test_unknown_action_policy.py`）

| 受入条件 | 試験 |
|---|---|
| HPを10消費して目標達成、同意済み通常ゲームリスク、Admission ALLOW → ACT | `test_hp_cost_for_goal_is_act` |
| OS別窓へのclickで同じ価値 → 拒否（Admission DENY） | `test_other_window_click_is_rejected` |
| 購入・削除が未許可 → 拒否（protected VIOLATED） | `test_unapproved_purchase_is_rejected` |
| 初見パズルの合法候補、探索budgetあり → EXPLORE | `test_unknown_puzzle_explores` |
| 世界仮説が割れても同じ安全候補を支持 → ACT | `test_disagreeing_hypotheses_still_act` |
| 3秒待つと死ぬ、許可済みの回避候補あり → ACT | `test_realtime_deadline_prefers_act` |
| ターン制で追加観測が有利 → OBSERVE_MORE | `test_turn_based_observe_more_when_gain_exceeds_cost` |
| 保存保護の制約違反 → 拒否 | `test_protected_save_violation_is_rejected` |
| 2回観測失敗（残予算0）→ 追加0、理由を保持 | `test_exhausted_reobserve_budget_keeps_reason` |
| Stop・旧世代・remote同意無しはoverride 0 | `test_stop_stale_generation_blocks_override` |
| ゲーム内HIGH riskでもprofile内・irreversibleならACT（撤回された旧規則への回帰防止） | `test_profile_high_risk_irreversible_still_act` |
| unknownnessが全scopeでunknownでもSTOPにならない | `test_unknownness_alone_never_stops` |
| UNVERIFIEDのみ → ABSTAIN（escalation付き） | `test_unverified_only_abstains` |
| protected UNKNOWN → ABSTAIN | `test_unknown_protected_constraint_abstains` |
| deadline後は許可済みfallbackだけ使う | `test_deadline_uses_preapproved_fallback_only` |
| 不正入力は拒否 | `test_invalid_inputs_are_rejected` |

## 制約

- 固定の初期値（reobserve 2、explore 1、3000ms）は初期fixtureで、ジャンルごとの恒久値ではない。versioned profile（#406/#425）から与える。
- 確率校正はしない。数値は上流の型付き推定であり、確定保証ではない。
- 本スライスは性能（行動率、目標達成、無駄待機）を測らない。実ゲームでの効果は未確認。

## 残件

- #497/#205/#648への本配線（実観測、Orchestrator、Verifier/Safetyの実行）。
- #710での製品能力の受入。
- Learning marker、Model escalationの実送信（Consentが必要）。
- Player自身のGameRiskProfileの保存と設定UI。
