# Reasoner Cascade Executor（安い段から順に呼び、早期終了・期限・キャンセル・呼出し上限・fallbackを扱う）の設計（Issue #560）

Spec-Status: PARTIAL（注入された段を決定論的に実行する縦切りを実装します。実行経路への配線、実モデル呼出し、昇格信号の発行、Deferred Queue、実測のp50/p95は未実装です）。
Last-Checked: 2026-12-28
Depends-On: #559（`ReasonerTier`・`TierSpec`・`ReasonerSignal`・`MAX_LATENCY_MS`を再利用します）、#43（`DecisionVerifier`・`ReliabilityStatus`を検査の結果として再利用します）、#525（`DecisionContractError`を再利用します）。
Parent: #440（Reasoner Cascade。元Issueの手法を分割した成果物の1つ）。関連: #161（Router・未実装）、#162（Deferred Queue・未実装）、#409（utility・未実装）、#411（fast gate・未実装）、#539（CostStats・未実装）。

## 要約

- 目的: Tier0〜4の段を安い順に呼び、検査を通った最初の結果で終わる（early exit）実行器を、注入された関数だけで決定論的に作ります。
- 結論1: 段は`ReasonerTier`の厳密に増える順で並べます。順序が違う、同じTierが重なる場合は`DecisionContractError`で拒否します。
- 結論2: 採用の条件は検査（`ReliabilityStatus.TRUST`）だけです。`CAUTION`・`VERIFY`・`REJECT`・検査の例外は採用せず、上位の段へ進みます（fail closed）。
- 結論3: 全体の期限（ms）・呼出し回数の上限・キャンセルを、各呼出しの前、呼出しの後、検査の後の3か所で確かめます。期限を超えた後の結果は、有効に見えても採用しません。
- 結論4: 推定p95が残り時間を超える段は呼ばず、`DEFERRED`として止めます（Heavy処理の停止・defer）。
- 結論5: 採用されなかった時は、呼び出し側が渡した`fallback_output`を返し、理由コードで理由を示します。新しい例外型は作りません。

## 利用者の操作

利用者の操作はありません。型と実行関数だけを提供します。実行経路への配線、UI、保存は後続のIssueで扱います。

## 範囲

- 追加: `src/ai_game_player/reasoner_cascade.py`（段・予算・試行記録・結果の型、実行関数）。
- 追加: `tests/test_reasoner_cascade.py`（注入した偽の段、偽の時計、固定の入力だけを使います。実モデル・ネットワーク・GPU・実時間には触れません。`DecisionVerifier`の試験では既存の`DecisionContextBuilder`で組んだ文脈を使います）。
- 追加・更新: 本設計書、`doc/versions.md`の1項、`generated/`の再生成。
- 対象外: 実行経路への配線、`GamePlayerEngine`の変更、実モデルの呼出し、昇格信号（`EscalationSignal`）の発行、Deferred Queueへの投入（#162）、utility・コストの記録（#409）、実測のp50/p95（#539）。
- 変更しない: `reasoner_tier.py`、`decision_verifier.py`、`decision_reliability.py`、`decision_provider_contract.py`、安全Kernel、許可対象。

## Decision-Gaps（判断の記録）

1. 段の並びの扱い: 並べ替えず、順序が違えば拒否します。理由は、呼び出し側の意図と違う順で高いコストを呼ぶ事故を防ぐためです（fail closed）。同じ段の中のp95順は、呼び出し側が決めます。
2. 早期終了の条件: 検査の`TRUST`だけにします。`CAUTION`を採用すると、注意の付いた結果が上位の検査なしに使われるためです。
3. 同期呼出しの中断: Pythonの同期呼出しは途中で止められません。よって「タイムアウトで止める」とは書かず、「超過後の結果を採用しない」と書きます。呼出しに残り時間（ms）を渡し、呼出し側が自分の制限に使えるようにします。
4. 時計: `Callable[[], int]`（ms、単調増加）を注入します。時刻が戻った時は、その段で`clock_regressed`として止めます。
5. 呼出し回数: 全体の上限だけを持ちます。同じ段は1回だけ呼ぶので、段ごとの上限は1回で代替します。VRAM・utilityの上限は#559の配置判定と#409へ残します。
6. 検査の例外: 採用しないで次の段へ進みます（`verifier_error`）。検査が返した値が`ReliabilityStatus`でない時も同じです。
7. 段の呼出しの例外: `Exception`だけを捕まえ、`provider_error`として次の段へ進みます。`BaseException`（キャンセル・終了など）は捕まえず通します。

## データ

### CascadeStage（段）

- `tier`: `ReasonerTier`。
- `model_id`: 空でない文字列。
- `invoke`: `Callable[[int], object]`。引数は残り時間（ms）。戻り値は未検証の出力。
- `verify`: `Callable[[object], ReliabilityStatus]`。`DecisionVerifier.verify`を文脈と画面で包んだ関数を渡します。
- `estimated_p95_ms`: 推定p95（ms）。無い時は`None`。ある時は残り時間と比べて呼ぶかを決めます。

### CascadeBudget（予算）

- `deadline_ms`: 全体の期限（ms）。`MIN_DEADLINE_MS`〜`MAX_DEADLINE_MS`。
- `max_calls`: 呼出し回数の上限（1〜`MAX_CASCADE_CALLS`）。

### CascadeAttempt（試行の記録）

- `tier`・`model_id`・`reason_code`・`elapsed_ms`（開始からの経過ms）。

### CascadeResult（結果）

- `outcome`: `ADOPTED`（採用）・`FALLBACK`（不採用。fallbackを返す）・`DEFERRED`（推定で期限を超えるため呼ばずに止めた）。
- `tier`・`model_id`: 採用した段（不採用の時は無し）。
- `early_exit`: 採用した段の後ろに未実行の段が残っていたか。
- `output`: 採用した出力、または`fallback_output`。
- `reason_code`: 採用は`adopted`、不採用・延期は下の理由コード。
- `calls`: 実際に呼んだ回数。`elapsed_ms`: 終了時の経過ms。
- `attempts`: 試行の記録（呼んだ順）。

### 理由コード

`adopted`・`no_stage_accepted`（全段が検査を通らなかった）・`no_stages`・`deadline_exceeded`・`deferred_over_deadline`・`cancelled`・`call_limit`・`provider_error`・`verifier_error`・`clock_regressed`。
検査の不合格の試行は`verify_caution`・`verify_verify`・`verify_reject`のように、検査の状態から作ります。

## 処理の流れ

1. 段と予算を検査します（型・順序・範囲）。違反は`DecisionContractError`。
2. 開始時刻を読みます。以後の経過は、読むたびに単調性を確かめます。
3. 検査点では時刻を1回だけ読みます。判定（時刻の逆行・キャンセル・期限）と、残り時間・試行の記録・結果の経過には、その同じ値を使います（CodeRabbitのレビュー指摘への対応）。
4. 段ごとに次の順で確かめます。
   1. 検査点で、キャンセル・期限・時刻の逆行を確かめます。停止なら止めます。
   2. 呼出し回数が上限に達していれば止めます（`call_limit`）。
   3. 残り時間は、検査点の時刻から求めます（期限未満なので正になります）。推定p95が残り時間を超えれば、呼ばずに延期します（`DEFERRED`）。
   4. `invoke(残り時間)`を呼びます。例外は`provider_error`として記録し、検査点で停止条件を確かめてから次の段へ進みます。
   5. 呼出しの後、検査点を通します。停止なら出力を捨てて止めます。
   6. `verify(出力)`を呼びます。例外・型の違う結果は`verifier_error`として記録し、検査点を通してから次の段へ進みます。
   7. 検査の後、検査点を通します。停止なら捨てて止めます。
   8. `TRUST`なら採用し、残りの段を呼ばずに終えます（early exit）。採用の経過は検査点の時刻です。
   9. それ以外は試行を記録して次の段へ進みます。
5. 全段の終了後にも検査点を通します。停止条件があればその理由を最終理由にします。なければ`no_stage_accepted`として`fallback_output`を返します。

## テスト

- 偽の段と偽の時計（呼ばれるたびに決まった時刻を返す）で、決定論的に試験します。
- easy・medium・hardの固定の入力で、段の切替とearly exitを確かめます。
- 期限の前、呼出し中の超過、検査後の超過をそれぞれ試験し、超過後の出力が採用されないことを確かめます。
- キャンセル、呼出し回数の上限、推定p95による延期、例外、時計の逆行、不正な設定を試験します。
- 実際の`DecisionVerifier`を通す試験を含めます。古い・別セッションの文脈の決定は`TRUST`にならず採用されないことを確かめます。

## Method Fidelity Matrix（元#440に対する実装・検証・後回し）

| 元#440の手法・完了条件 | 状態 | 対応 |
| --- | --- | --- |
| Tier0/1で成功したら上位を呼ばない | 実装 | 段の順に呼び、`TRUST`で終了（early exit）。検証: 上位段が呼ばれないこと |
| 低confidence・重要・難解だけ上位へ昇格 | 後回し | `EscalationSignal`の発行は#559の範囲外。#161（Router）で扱う |
| max calls（呼出し回数） | 実装 | `max_calls`。検証: 上限で止まる |
| max time（時間） | 実装 | `deadline_ms`。呼出しの前後・検査の後で確かめる。検証: 期限の試験 |
| max tier（段ごとの上限） | 実装（1回） | 同じ段は1回だけ呼ぶ。段ごとの別の上限は設けない |
| max VRAM | 後回し | 配置判定は#559（`place_task`）で扱う。段の実行時のVRAM計測は未実装 |
| max utility | 後回し | #409で扱う |
| Reasoner選択・Context圧縮の強制 | 後回し | #161・#440の契約で扱う。段は注入された関数 |
| Deferred Heavy結果を古い行動として使わない（#162） | 部分 | 推定で期限を超える段は`DEFERRED`で止める。Deferred Queueへの投入と版つきhintは#162 |
| versioned strategic hint | 後回し | #162 |
| PolicySnapshot参照（#411） | 後回し | #411のfast gateで扱う |
| cost・utilityのtrace（#409） | 部分 | 試行の経過msを記録。utilityとコストの記録は#409・#539 |
| Verifierの再利用（#43） | 実装 | `verify`に`DecisionVerifier`を文脈で包んで渡す。検証: 実際のVerifierを通す試験 |
| User command・OS Key・allowed target・Privacy・Safety hard ruleの保持 | 実装（採用条件） | 採用は検査の`TRUST`だけ。安全Kernelと許可対象は変更しない |
| stale・cross-session hintがSafetyを通り抜けない | 部分 | 検査で`TRUST`にならない結果は採用しない。hint固有の鮮度・セッション検査は#162 |
| fake easy/medium/hardでの2以上のProvider切替 | 実装 | 偽の段で試験 |
| Heavy処理がdeadlineを超えたら停止・defer | 実装（同期の制約あり） | 推定超過は延期。呼出し後の超過は採用しない。同期呼出しの途中停止はできない |
| negative fixture・failure・error・timeout・stop | 実装 | 試験で、例外・検査不合格・期限・キャンセル・上限を確かめる |
| p50・p95の実機検証 | 後回し | #539（CostStats）と実機測定で扱う。この縦切りでは推定値を注入するだけ |

## 制約

- 同期呼出しは途中で止められません。期限は呼出しの前後と検査の後の確認で守ります。
- 実行経路へは配線しません。実モデル・ネットワーク・GPUを使いません。
- 永続化・パス文字列を追加しません。`data_inventory.json`の分類は変更しません。

## 未決事項

- 昇格信号（`EscalationSignal`）を段の結果から作る規則（#161）。
- Deferred Queueへの投入と版つきhint（#162）。
- 段の実測コストの取り込み（#539）。
