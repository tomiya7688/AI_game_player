# Issue #872 非同期の重い判断機のAdmission統合とResource Budget設定

Spec-Status: READY（スライス1だけ。スライス2〜4はDepends-Onの完了待ち）

Depends-On: #871（設計済み・未実装）、#425（#544〜#546、未実装）、#161・#162（未実装）

Decision-Gaps: 回収不能の再起動後の持ち越し、Ollamaの停止根拠、遠隔の実行上限の検証、実測による予算値を残す。

Parent: #866（子Issue A、D2/D3）

Last-Checked: 2026-12-22

## 要約

非同期の重い判断機を1つの予約台帳で承認し、停止を確認できない資源は解放しない設計です。

- 目的: 非同期の重い判断機が、1つの予約台帳で承認を受けてから動くようにします。
- 決定: 台帳は `ResourceAdmissionLedger` です。承認と予約は、同じlockの中の1操作にします。
- 決定: 解放には停止の根拠が必要です。根拠がない予約は、占有中のまま残します。
- 決定: 「Resource Budget設定」の実体は `ResourceBudgetSettings` v1（本書で定義）です。
- 状態: 設計のみです。コードは変更していません。

## 利用者の操作

このIssueでは、利用者の操作は増えません。予算の画面は#547が扱います。

## 現状調査

`origin/main` で確認しました。全ての判断機を束ねるAdmissionは、`src`にありません。

| 対象 | 場所（`src/ai_game_player/`） | 現状 |
|---|---|---|
| 軽量適応の予算 | `light_adaptation_budget.py:14`、`:68` | 独自の予算と資源sampleで判定します |
| 軽量適応の資源入力 | `light_adaptation.py:206` | `set_resources`の呼出し元は`src`にありません |
| 軽量適応の停止 | `light_adaptation.py:288` | joinできない場合は例外です |
| 軽量適応の接続 | `runtime/session_composition.py:1118` | Sessionに接続済みです |
| Plannerの予算 | `planning_contract.py:135`、`planning_worker_limits.py:16` | メモリと時間をworkerごとに制限します |
| Plannerの停止 | `bounded_planner.py:468`、`:676` | 回収できないworkerがあると、新規起動を止めます |
| 外部CLIの検問 | `external_agent_registration.py:185`、`:927` | 方針・同時数・回数の検問です。資源は見ません |
| 外部CLIのlease | `external_agent_registration.py:879`、`:989` | 時刻が過ぎると自動で失効します |
| 外部CLIの停止 | `external_agent_runner.py:167`、`:573`、`:581` | `cleanup`は`clean`・`killed`・`failed`です |
| 判断の降格連鎖 | `judge_fallback.py:305`、`:386`、`:426` | `admit`して実行し、`finally`で枠を返します |
| Mode | `runtime_mode_config.py:202`、`runtime_mode_controller.py:321` | LEARN段階は`INFERENCE`を許しません |
| Ollama | `runtime/session_composition.py:781` | 同期の判断です。要求ごとの停止の根拠はありません |
| Provider APIの取消し | `schemas/inference_provider/v1/cancel_response.schema.json` | 応答は4種類です |
| 資源圧の型 | `runtime/resource_lifecycle.py:166`、`:884` | 消費側だけがあり、発生源は未接続です |

次の点は未実装です。

- #871で`main`に入ったのは設計書だけです。タスクとworkerの型は`src`にありません。
- Macro LLMとVLM/OCRの非同期workerは、ありません。
- PlannerはSessionの構成に接続されていません。`planner_factory.py`と`tools/`が使います。

### 似た名前の部品との区別

| 部品 | 見るもの | 本書との関係 |
|---|---|---|
| `ExternalAgentRegistry.admit`（#568） | 登録・同意・同時数・回数 | 予約の後に呼びます。置き換えません |
| `ArtifactAdmissionCoordinator`（#789） | 保存容量 | 別の責務です。変更しません |
| `ResourceAdmissionLedger`（本書） | RAM・VRAM・計算・費用 | 新設します |
| `SessionResourceRegistry`（#786） | 確保済み資源のleaseと解放 | 別の責務です。台帳は持ち込みません |

なお、#568のleaseは同時実行の枠です。leaseの失効は、資源予約を解放する根拠にしません。

## Resource Budget設定の実体

`ResourceBudgetSettings` v1は、解決済みの絶対値を持つ不変の値です。
つまり、#544のprofileとpresetは、この値を作る側です。台帳は割合やpresetを解釈しません。

| 項目 | 意味 |
|---|---|
| `schema_version` | 1です。未知の版は拒否します |
| `policy_id` | `RuntimeModeConfig.resource_policy_id`と対応させます |
| `max_ram_bytes`・`reserve_ram_bytes` | 判断機に使える量は、差（0以上）です |
| `max_vram_bytes`・`reserve_vram_bytes` | 同上です |
| `max_cpu_percent`・`max_gpu_percent` | host全体に対する割合の合計の上限です |
| `max_cost_microusd_per_hour` | 直近1時間の費用の上限です |
| `workers` | worker IDごとの`WorkerBound`です |

`WorkerBound`は次を持ちます。

- `requirement`: RAM・VRAM・CPU・GPU・費用の必要量です。
- `max_execution_ms`: 1要求あたりの最大実行時間です。未宣言は`None`です。
- `bound_enforced_verified`: Provider側の強制を、適合試験（#240など）で確認した場合だけ真です。

必要量が未宣言のworkerは、`unknown_requirement`で拒否します。0とみなしません。
最大実行時間は、Provider API v1に標準の欄がありません。そのためv1では、この設定で与えます。
将来、#447のv2で欄ができたら、値の出所だけを差し替えます。

## 接続する型と流れ

新しいmoduleは`resource_admission.py`です。標準libraryだけを使い、時計は注入します。

| 型 | 内容 |
|---|---|
| `ResourceAmount` | RAM・VRAM・CPU・GPU・費用です。負の値と非有限値は拒否します |
| `ResourceRequest` | `request_id`・`worker_id`・`kind`・`holding`（常駐か要求ごと） |
| `ResourceReservation` | 予約のtokenです。偽造や二重解放を台帳が検査します |
| `ReservationDecision` | 承認の可否、固定の理由コード、tokenです |
| `StopEvidence` | 停止を確認した根拠の列挙です |
| `ResourceAdmissionLedger` | `reserve`・`mark_dispatched`・`release`・`mark_unconfirmed`・`sweep`・`snapshot` |

`kind`は`macro`・`vision`・`planner`・`light`・`learning`です。
必要量は呼出し側の申告ではなく、`worker_id`の`WorkerBound`から台帳が引きます。
拒否の理由コードは次の固定値です。

- `over_ram`・`over_vram`・`over_cpu`・`over_gpu`・`over_cost`
- `unknown_requirement`・`worker_isolated`・`duplicate_request`

```mermaid
sequenceDiagram
    participant Q as Queue（#162）
    participant R as Router（#161）
    participant M as Modeの検問
    participant L as ResourceAdmissionLedger
    participant A as Adapter
    participant W as Worker
    Q->>M: 提出（run_if_allowed、INFERENCE）
    Q->>R: workerを選ぶ
    R->>L: reserve(request)
    alt 不承認
        L-->>R: 理由コード
        R-->>Q: 次の候補、なければ割当てなし（ミクロ層で継続）
    else 承認
        L-->>A: token
        A->>L: mark_dispatched(token)
        A->>W: 起動
        W-->>A: 結果または停止の状態
        alt 停止の根拠あり
            A->>L: release(token, evidence)
        else 根拠なし
            A->>L: mark_unconfirmed(token, reason)
        end
    end
```

順序は、Router、台帳の予約、#568の`admit`、Runnerです。
`admit`が拒否した場合は未起動です。`NOT_STARTED`で直ちに解放します。
台帳は待ちません。load待ちなどの待機は、Queueの責務です。

### 判断機ごとの接続

| 判断機 | 予約の単位 | 停止の根拠 |
|---|---|---|
| Macro LLM（外部CLI） | 要求ごと | `cleanup`が`clean`か`killed` |
| Macro LLM（遠隔API） | 要求ごと | 完了応答、または検証済みの実行上限の経過 |
| VLM/OCRの非同期worker | 要求ごと | process終了、または処理中の要求なしの報告 |
| Planner | 要求ごと | `_stop_owned_process`が真 |
| 軽量適応 | 常駐 | `close`のjoin成功 |
| LEARN | 常駐（job単位） | jobのprocessかthreadの終了確認 |

軽量適応の更新ごとの判定は、今の`LightResourceSample`を使い続けます。
利用可能RAMは、台帳の残量に軽量適応自身の予約分を足して作り、`set_resources`へ渡します。
常駐モデルの予約とload/unloadは、[#873](issue-873-local-model-lifecycle.md)が同じ台帳を使って扱います。

## 予算と上限

- 判定は「占有中の合計＋必要量」が上限以下かです。占有中には回収不能を含みます。
- 2つの要求が同じ残量を取り合った場合は、先にlockを得た1件だけを承認します。
- RAM・VRAM・CPU・GPUは、解放で戻ります。
- 費用は予約時に見積りの上限を計上し、1時間後に窓から外します。
- 費用を戻すのは`NOT_STARTED`だけです。停止未確認の費用は、停止を確認するまで窓から外しません。
- 停止を確認した後は、その時点から1時間で窓から外します。確認できない分は、プロセスの終了まで保持します。
- 予算超過は例外にしません。拒否の理由を返し、ミクロ層はBaselineで続けます。
- LEARNの予約が残量に収まらない場合は、LEARNを始めず、理由を記録して延期します。

### 既定値

設定がない場合は、既存の上限を持つ2つのworkerだけを、既定の`WorkerBound`として持ちます。

| 既定のworker | RAM | CPU | VRAM・GPU・費用 |
|---|---|---|---|
| 軽量適応 | 8 MiB（`max_memory_bytes`） | 5%（`max_cpu_percent`） | 0 |
| Planner | 256 MiB（`worker_memory_bytes`） | `ceil(100 / 論理core数)`% | 0 |

表の値は、各workerが今持っている上限です。台帳では、その上限をそのまま必要量として予約します。

既定の`ResourceBudgetSettings`は次のとおりです。`workers`は上の表の2件です。

| フィールド | 既定値 |
|---|---|
| `schema_version` | 1 |
| `policy_id` | `RuntimeModeConfig.resource_policy_id`の値 |
| `max_ram_bytes` | 264 MiB（8 MiBと256 MiBの和） |
| `reserve_ram_bytes` | 0 |
| `max_vram_bytes`・`reserve_vram_bytes` | 0 |
| `max_cpu_percent` | `5 + ceil(100 / 論理core数)`。core数が不明なら1とします |
| `max_gpu_percent` | 0 |
| `max_cost_microusd_per_hour` | 0（課金は既定で許しません） |

承認の条件は、占有中の合計と必要量の和が、全項目で上限と予備の差以下であることです。

Plannerのadapterは、`SearchBudget.worker_memory_bytes`が必要量を超える場合は起動しません。

macro・VLM/OCR・LEARNの`WorkerBound`は、既定では持ちません。
利用者や呼出し元が予算とworkerを設定するまで、`unknown_requirement`か予算超過で起動しません。
外部CLIの降格連鎖（`judge_fallback.py`）も同じです。この連鎖はSessionに未接続のため、今の挙動は変わりません。
Sessionに接続済みの軽量適応は、既定値で承認されます。

これらは工程値で、実測値ではありません。#544の実測で置き換えます。

## cancel・期限・古い結果の扱い

`request_id`による応答の拒否は、結果の安全のためです。資源は解放しません。

| 事象 | 予約の扱い |
|---|---|
| 完了応答、`already_finished` | 解放します |
| process終了を確認（`clean`・`killed`） | 解放します |
| adapterの記録で送信前と分かる`not_found` | `NOT_STARTED`で解放します |
| `accepted` | 受付だけです。終了か「処理中なし」の確認まで保持します |
| 送信後の`not_found`、`unsupported` | 停止未確認です |
| deadline超過、timeout、leaseの失効 | それだけでは解放しません |
| `cleanup`が`failed` | 停止未確認です |

停止未確認のローカルworkerは、adapterが強制終了か再起動を試み、終了を確認します。
できない場合は`mark_unconfirmed`で回収不能にします。
回収不能は予約を保持したまま、以後の承認から差し引きます。同じworkerは隔離し、新規に承認しません。
後から停止の根拠が届いた場合は解放し、隔離を解きます。

時間の経過で解放できるのは、次の全てを満たす場合だけです。

- `max_execution_ms`が宣言されています。
- `bound_enforced_verified`が真です。
- `mark_dispatched`の時刻から、その時間が過ぎています。

この解放は`sweep`が行います。呼出し側は、この根拠を指定できません。
古い結果の破棄は#879と#162が扱います。破棄した結果でも、停止の根拠にはできます。

## LEARNの扱い

- マクロ呼出しの提出は、`run_if_allowed(RuntimeOperation.INFERENCE, epoch, commit)`で直列化します。
- LEARN段階は`INFERENCE`を許さないため、新しい操作の種類は足しません。
- dispatchの直前にも同じ検問を通します。提出後にLEARNへ移った要求は、起動しません。
- `run_if_allowed`が`RuntimeModeTransitionError`か`ExecutionCancelled`を出した場合は、提出せず、起動しません。
- Queueの所有者は、Phaseか`epoch`の変化を検知した後に、飛行中の背景要求を取り消します。
- 取消しの対象は`macro`・`vision`・`planner`です。`transition`に移行前のhookはありません。
- 取り消した結果は破棄し、priorは失効してBaselineに降格します。
- 停止を確認できるまで予約は残ります。LEARNは、残りの資源だけで予約します。
- INFERで並行する重い学習（`INFERENCE_WITH_LEARNING`）も、`learning`で予約します。

## 失敗時の挙動

| 失敗 | 挙動 |
|---|---|
| 設定が不正、未知の版 | 読み込みを拒否し、既定値を使います。理由を記録します |
| 台帳の内部不整合（未知のtoken、二重解放） | 何も解放せず、固定コードを返します |
| 予約後、起動に失敗 | 未起動と確認できれば`NOT_STARTED`、できなければ停止未確認です |
| adapterの例外 | `finally`で根拠を確認します。根拠がなければ停止未確認にします |
| 台帳が渡されていない | 非同期の重い判断機は起動しません（fail-closed） |

記録には、ID・種類・量・理由コードだけを残します。payloadと画面の文字は残しません。

## 受入条件ごとの試験

時間とnetworkに依存しないfake workerと、注入した時計で確かめます。

| 受入条件 | 試験 |
|---|---|
| 非同期の重い判断機が全てAdmissionを通る | 台帳が拒否すると、各adapterの起動関数が呼ばれません |
| 同上 | tokenなしでは起動関数を呼べません |
| 同上 | `Popen`とthread起動の一覧を検査し、許可一覧にない起動を失敗にします |
| 予算超過でミクロ層だけで継続する | 全候補を拒否しても、Baselineの判断と操作が同じです |
| LEARN中に新しいマクロ呼出しを提出しない | 全Modeで、LEARN段階の提出とdispatchが拒否されます |
| 飛行中の呼出しは破棄し、停止を確認する | 結果が反映されず、根拠が届くまで予約が残ります |
| 上限の根拠がない資源は解放しない | `accepted`の後に時計を進めても、占有量が変わりません |
| 同上 | 上限が未宣言か未検証なら、時間では解放されません |

追加で、次を確かめます。

- 残量が1件分の時、同時の2要求は1件だけ承認されます。
- 送信後の`not_found`と、leaseの失効は、停止の根拠になりません。
- #568の`admit`が拒否した場合、資源と費用の予約が戻ります。
- 検証済みの上限が過ぎた場合だけ、`sweep`が解放します。

## 実装スライス

| 順 | 内容 | 前提 |
|---|---|---|
| 1 | `resource_admission.py`（設定v1と台帳）と単体試験 | なし |
| 2 | 軽量適応・Planner・外部CLI連鎖のadapterと、起動経路の検査 | 1 |
| 3 | Queue・Router・LEARNの接続。マクロ呼出しは#879が使います | 1、#161、#162、#871 |
| 4 | #545・#546の分類と資源圧、#873の常駐予約の接続 | 2、#545、#546 |

最初の実装はスライス1です。既存の経路は変更しないため、挙動は変わりません。
Issueの受入条件は、スライス3まで終わった時点で全て満たします。

## 代替案と不採用理由

| 案 | 不採用理由 |
|---|---|
| 各部品の予算を残し、合計だけを後で監視する | 同時の承認で予算を超えます |
| #568の`admit`に資源の判定を足す | 外部CLI以外が通りません。leaseは時刻で失効します |
| #786のRegistryを台帳にする | 確保後の解放の責務で、承認と費用を持ちません |
| 期限が来たら一律に解放する | 実際には処理が残り、二重に承認する恐れがあります |
| 停止未確認の資源がある間、全ての承認を止める | 残量がある別のworkerまで使えなくなります |
| 背景判断用のMode操作を新設する | LEARN段階は既存の`INFERENCE`の検問で拒否できます |

## 範囲外と残件

範囲外は次のとおりです。

- ResourceBudgetのprofileとpreset（#544）、LIGHT/HEAVY分類とhysteresis（#545）です。
- Mode別の上限と資源圧の発生（#546）、設定画面（#547）です。
- モデルの常駐・退避（#873）、呼出し間隔と追従呼出し（#879）です。
- 同期のProvider（ミクロ層のOllamaやOCR）の承認です。ただし常駐分は#873で予約します。

[#873](issue-873-local-model-lifecycle.md)は、スライス1へ`kind`の`micro`と台帳の`restore`の追加を求めています。

残件（Decision-Gaps）は次のとおりです。

- 回収不能の再起動後の持ち越し: スライス1はmemory内だけです。残るprocessは#873で扱います。
- Ollamaの停止の根拠: adapterが確認手段を持つまでは、停止未確認として扱います。
- 遠隔Providerの実行上限の検証: #240の適合試験で判定基準を決めます。
- 予算の値: macro・VLM/OCR・LEARNの必要量を含め、#544の実測で決めます。

## 賢者ミスクへの寄与

- 重い判断を増やしても、操作を担うミクロ層の資源を守ります。
- 予算が足りない時や停止を確認できない時も、Baselineで遊び続けられます。
- 承認・拒否・回収不能の理由を記録し、後で割当てを改善する材料にします。
