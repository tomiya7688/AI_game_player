# Issue #873 ローカルモデルのlifecycle（常駐・退避・warm）の正本

Spec-Status: BLOCKED（スライス1は#872スライス1の台帳の実装が前提）

Depends-On: #872（設計済み・台帳は未実装）、#871（設計済み・未実装）、#161・#162・#241・#242（未実装）

Decision-Gaps: Ollamaのload・unload指定と停止確認の実挙動、空きVRAMの取得手段、実測による必要量・load時間・idle時間の値を残す。

Parent: #866（子Issue B、D3）

Last-Checked: 2026-12-27

## 要約

ローカルで動かすモデルを「いつ載せ、いつまで残し、何を退避するか」を、1つの調停者が決める設計です。

- 目的: モデルの常駐を、予約と停止確認を伴う明示的な状態にします。今はOllama任せです。
- 決定: 調停者は `ModelResidencyCoordinator`（新設）です。常駐状態を書き換えるのは、これだけです。
- 決定: 載せてよいかはAdmission（#872の台帳）、何を残すかはRouter（#161）の優先度で決めます。
- 決定: loadを待つ呼出しはQueue（#162）で待ち、deadlineを超えれば失敗として降格します。
- 決定: 既定では、ローカルモデルを1つも常駐させません。利用者が予算とworkerを設定した時だけ動きます。
- 状態: 設計のみです。コードは変更していません。

## 目的

[#866 D3](issue-866-decision-architecture.md)は、lifecycleの所有者を分けました。
本書は、その分担を状態・型・手順にします。
受入は次の2つです。

- loadを待つ呼出しがQueueで待ち、deadlineを超えれば失敗として降格します。
- マクロ用と、ミクロ・OCR・VLM用のモデルが同時に載るかを決める調停者がいます。

## 範囲

対象は、このPCで動き、重みを使い回せる全てのモデルです。LLMに限りません。

| 扱う内容 | 扱わない内容（所有者） |
|---|---|
| 常駐・退避・warmの状態と判断 | モデルの取得・検証・版・cache（#242） |
| 常駐分の予約と解放の時機 | 台帳と停止確認の規則（[#872](issue-872-async-admission.md)） |
| load・unloadのadapter契約 | serviceのprocess起動と復旧（#241） |
| 再起動後の常駐の突き合わせ | 呼出しの提出・取消し・結果の破棄（[#879](issue-879-macro-provider-contract.md)、#162） |
| 開発時の実測の手順上の制約 | 遠隔GPU worker内部のcacheとscheduler（#534） |

遠隔側の#534の本文は、Worker側のload・unload・evictionを#534の正本としています。
本書が正本なのは、ローカル（アプリ本体と同梱service）の決定だけです。
遠隔workerの内部は、本書の調停者から操作しません。

## 現状

`origin/main`で確認しました。常駐を管理するコードはありません。

| 対象 | 根拠（`src/ai_game_player/`） | 常駐の現状 |
|---|---|---|
| OllamaのLLM | `provider.py:134`の`OllamaProvider`、`:178`と`:312`の`/api/generate` | `keep_alive`を指定せず、load・unloadはOllama任せです。`close`もありません |
| Providerの終了 | `runtime/composition.py:252`の`_close_provider` | `close`か`shutdown`がある場合だけ呼ぶため、Ollamaには何もしません |
| Providerの登録 | `runtime/provider_selection.py:334` | `decision.ollama`を登録します。資源の必要量の宣言はありません |
| OCR | `ocr_recognizer.py:11`の`TesseractOcrRecognizer` | `pytesseract`経由の呼出しです。このprocessに重みを常駐させません |
| 埋め込み | `ui_embedding.py:107`、`:153` | 輝度の格子とtokenのhashです。重みを持ちません |
| Claude CLI | `claude_cli_registration.py` | 推論は遠隔です。要求ごとのprocessで、ローカルモデルではありません |
| 資源の予算 | `resource_budget.py:296`の`HostFacts` | VRAMは総量だけで、空き量の欄はありません |

開発PCのOllama 0.32.6では、`GET /api/ps`が`models`の配列を返すことを確認しました。
確認時は空だったため、要素の欄は未検証です。

このため、今の対象はOllamaのモデルだけです。
将来の分類モデル・VLM・ONNX等は、同じadapter契約で追加します。
軽量適応の常駐は、#872の予約で扱うため、本書の対象外です。

## 方針

- 判断機の既定はClaude CLI（haiku、effort low）です（[#443](issue-443-claude-cli-judge.md)）。開発PCの計算資源に余裕がないためです。
- ローカルモデルは任意の追加です。#872の既定設定は`max_vram_bytes`が0で、macro・VLMの`WorkerBound`を持ちません。そのため、設定がなければ常駐の予約は承認されません。
- 予算が足りない場合も、ミクロ層はBaselineで遊び続けます。モデルの小型化や別の有料経路への切替は、自動で行いません。

## 構成

```mermaid
flowchart LR
    Q["Queue（#162）"] --> R["Router（#161）"]
    R --> C["ModelResidencyCoordinator"]
    C --> L["ResourceAdmissionLedger（#872）"]
    C --> A["ModelRuntimeAdapter"]
    A --> O["Ollama / 同梱service（#241）"]
    M["Artifact Manager（#242）"] --> C
    C --> J["常駐の記録（JSON）"]
```

調停者は、Application全体で1つです。Composition Rootが持ちます。
常駐はGame Sessionより長く残せるため、Sessionには持たせません。

### 型

| 型 | 内容 |
|---|---|
| `ModelKey` | runtime種別・endpoint・モデル名・artifactのdigest。digestが取れないruntimeは「不明」とします |
| `ModelResidencySpec` | `worker_id`・優先の区分・idle時間・load上限・load時間の見込み |
| `ResidencyState` | 下の状態遷移の値です |
| `ModelRuntimeAdapter` | `list_loaded`・`load`・`unload`。対応できる操作を宣言します |
| `ModelLease` | 呼出し中の印です。leaseがあるモデルは退避しません |

### 予約の分け方

台帳は、必要量を`worker_id`の`WorkerBound`から引きます。
二重に数えないため、常駐分と要求分を別の`worker_id`にします。

| 予約 | `worker_id` | `holding` | 必要量 |
|---|---|---|---|
| 常駐（重みと文脈の領域） | `<worker_id>.resident` | 常駐 | RAM・VRAM |
| 要求（推論中の追加分） | `<worker_id>` | 要求ごと | CPU・GPU・費用。追加の領域があればRAM・VRAM |

台帳の`kind`（#872）には、ミクロ層の常駐を表す値がありません。
台帳は未実装のため、`micro`の追加を#872のスライス1へ提案します。

台帳（#872）は、同じ`worker_id`の予約を合算します。調停者は、予約の解放を次の時機に行います。

- 常駐分は、状態が`ABSENT`になった時に解放します。
- 要求分は、要求の停止の根拠が得られた時に解放します。停止を確認できない要求分は`UNCONFIRMED`として保持します（#872の回収不能と同じ扱いです）。
- 要求分の記録は、外部processを起動する前に作ります。再起動後の突き合わせの対象にするためです。

## 状態遷移

状態は`ModelKey`ごとに持ちます。

```mermaid
stateDiagram-v2
    [*] --> ABSENT
    ABSENT --> LOADING: 常駐の予約が承認された
    LOADING --> WARM: loadの完了を確認した
    LOADING --> UNLOADING: load失敗、load上限の超過、または待ち手0件のdeadline起点のload完了
    WARM --> BUSY: leaseを1件以上発行した
    BUSY --> WARM: leaseがすべて返った
    WARM --> UNLOADING: idle時間の経過か退避
    UNLOADING --> ABSENT: 停止の根拠があり予約を解放した
    UNLOADING --> UNCONFIRMED: 停止を確認できない
    UNCONFIRMED --> ABSENT: 後から停止の根拠が届いた
```

- 同じ`ModelKey`への同時のloadは、1回にまとめます。
- `ABSENT`以外の状態は、常駐の予約を保持します。
- `UNCONFIRMED`は、#872の回収不能と同じです。以後の承認から差し引き、同じモデルは載せません。`UNCONFIRMED`の要求分は、そのworker_idを隔離し、新規の承認を止めます（#872と同じです）。
- 要求の取消しで停止を確認できない場合は、#866 D3と#872の規則に従います。`BUSY`のまま扱い、退避の候補にしません。
- 待ち手0件で完了したloadは、deadline起点のものだけ`UNLOADING`へ進みます。ただし、完了前に`acquire`が来ていれば`WARM`のまま使います。背景のwarm要求で始めたloadは、待ち手がなくても退避しません（idle時間で管理します）。
- `UNLOADING`中の`acquire`は待たせず、`model_unloading`で降格します。Routerは別の候補を試します。新しい予約は、`ABSENT`になってから求めます。
- 予算不足のための退避（下の調停）は、優先が低いモデルに限ります。idle時間・LEARN・資源圧による退避は、区分に関係なく候補にします。どの契機でも、leaseのあるモデルとpinしたモデルは候補にしません。

## 処理の流れ

### loadを待つ呼出し

1. Queueは、提出時刻から数えるdeadlineを持ちます（#879の手順5）。load時間は、この中に含みます。
2. Routerがworkerを選び、調停者へ`acquire(spec, deadline)`を求めます。
3. `WARM`か`BUSY`なら、すぐにleaseを返します。
4. `ABSENT`で、load時間の見込みが残り時間以上なら、この呼出しのためのloadを始めません。`load_exceeds_deadline`を返し、Routerは別の候補を試します。
5. それ以外は予約してloadを始め、呼出しは`LOADING`の間Queueで待ちます。待つ件数の上限はQueueが持ちます。
6. deadlineを超えた呼出しは、失敗として降格します。要求分の予約は作りません。
7. 始まったloadは、呼出しの失敗では止めません。load上限まで状態を追い、完了を確認します。待ち手があるか背景のwarmなら`WARM`にします。待ち手0件でdeadline起点のloadなら、`UNLOADING`へ進めます（状態遷移の注記のとおりです）。

見込みが未測定の場合は、残り時間の範囲で待ち、実測値を記録します。
load時間がdeadlineより長いモデルを使えるように、次の呼出しに備える背景のwarm要求を別に許します。
背景のwarmも、同じ予約と調停を通します。

同期の呼出し口（ミクロ層の`choose`と`assess_outcome`）は、loadを待ちません。
`WARM`でなければ棄権してBaselineへ降格し、背景のwarmを要求します。
調停者へ接続するまでは、今のOllamaの挙動を変えません。

### 同時に載るかの調停

調停者は、次の順に判断します。

1. 台帳に常駐の予約を求めます。承認されれば載せます。
2. `over_ram`か`over_vram`なら、退避の候補を選びます。
3. 候補の条件は、`WARM`・leaseなし・固定指定（pin）なしです。さらに、要求側より優先が低いモデルに限ります。
4. 候補をすべて退避しても足りない場合は、何も退避せず、割当てなしにします。
5. 足りる場合は、優先が低い順、同じなら最後の利用が古い順に退避します。
6. 停止の根拠で予約が解放された後に、もう1回だけ予約を求めます。

| 優先の区分 | 対象 | 既定のidle時間 | 理由 |
|---|---|---|---|
| 1（最優先） | ミクロ層の判断・OCR・VLM | 予算内なら残す | 期限が短く、cold loadを待てません |
| 2 | 辞典作成などの背景タスク | 短く残す | 続けて呼ぶことがあります |
| 3 | マクロ用の大きいモデル | 使い終えたら退避する | 呼出しが少なく、loadをdeadlineに含められます |

時間の値は、実測の前は仮の値とします。
同じ区分どうしは退避し合いません。これで載せ替えの往復を防ぎます。
区分の正本はRouterです。Routerが未実装の間は、`ModelResidencySpec`の値を使います。

### 退避を始める他のきっかけ

| きっかけ | 動作 |
|---|---|
| idle時間の経過 | 退避します |
| LEARNの開始（#872のLEARNの扱い） | 推論を取り消した後、`WARM`の常駐を退避してから、LEARNの予約を求めます |
| RAM・VRAMの資源圧（#546） | 区分3、2、1の順に退避します |
| Applicationの終了 | この製品がloadしたモデルを退避します。上限時間内に確認できなければ記録を残します |
| Game Sessionの終了 | 何もしません。idle時間に任せます |

### runtimeの所有と外部の利用者

利用者のOllamaは、他のアプリも使います。

- この製品がloadを指示し、記録に残したモデルだけを退避します。
- 他者がloadしたモデルは退避せず、空き容量の減少として扱います。
- この製品が起動していないserver processは、終了させません。
- 実際の空きが必要量より少ない場合は、台帳が承認してもloadしません。
- GPUのモデルで空きVRAMが分からない場合は、loadしません（fail-closed）。取得手段の追加はスライス2です。

学習など他の処理がGPUを使う場合も、空き容量の測定で反映します。
製品は、開発PCの共通キューを参照しません。

### adapterの契約と停止の根拠

| adapterの能力 | 例 | 扱い |
|---|---|---|
| 制御可能 | 同梱service（#241） | load・unload・一覧を使います。process終了も根拠になります |
| 観測と指示 | Ollama | 指示と`/api/ps`の一覧を使います |
| 不透明 | 一覧もunloadもないruntime | 常駐を管理しません。予約は停止を確認するまで残ります |

Ollamaの停止の根拠は、次の案です。#872の残件「Ollamaの停止の根拠」への回答です。

- この製品のleaseが0件で、unloadの指示後に`/api/ps`の一覧からそのモデルが消えた場合、常駐の予約を解放します。
- server processの終了を確認した場合も、解放します。
- 一覧の取得に失敗した場合は、根拠になりません。
- 一覧から消えても、取り消した要求の停止の根拠にはしません。

`keep_alive`などの指定方法と、この根拠が実際に成り立つことは未検証です。
スライス3で確認し、成り立たなければOllamaを「不透明」にします。

### 再起動後の突き合わせ

残るprocessと回収不能の持ち越しは、#872が本書に任せています。

調停者は、loadの指示や要求分の外部process起動より前に、記録を`atomic_json`で保存します。
記録は、常駐分と要求分の両方を持ちます。項目は、`ModelKey`またはrequest_id・`kind`（常駐か要求か）・`holding`・予約量・状態・起動の識別子・OSの起動時刻です。
要求分は、停止を確認して予約を解放するまで記録を残します。停止未確認の要求分も、この記録で持ち越します。
起動の識別子は、PIDとprocess開始時刻の組です。PIDだけでは一致と判定しません。

起動時は、新しい予約より先に突き合わせます。

| 記録と実際 | 扱い |
|---|---|
| OSを再起動した後 | 記録を破棄します。processは残らないためです |
| 一覧にある、またはPIDと開始時刻の両方が一致するprocessが生きている | 予約を復元し、`UNCONFIRMED`にします。unloadまたは停止を1回試します |
| 一覧にない、または該当processがない | 記録を破棄します |
| 確認できない | 予約を復元し、`UNCONFIRMED`にします |
| 記録が壊れている | 一覧を確認し、載っているモデルがあれば新規のloadを止めます |

復元と解放の所有者は調停者です。台帳へは、復元を`restore`、停止の根拠の後の解放を`release`で書きます。
停止の根拠（一覧から消えた、またはprocess終了を確認した）が得られた時だけ`ABSENT`にして予約を解放し、記録を消します。得られない場合は`UNCONFIRMED`のまま予約を保持します。
要求分の`UNCONFIRMED`は、#872と同じくそのworker_idを隔離し、新規の承認を止めます。
復元する量は、予算を超えても台帳へ記録します。
そのため、台帳に`restore`を追加する必要があります。#872のスライス1への追加点です。

## 資源の上限

- 上限は#872の`ResourceBudgetSettings`が正本です。本書は別の予算を持ちません。
- 常駐と要求の合計が、上限と予備の差以下の場合だけ載せます。
- 必要量が未宣言のモデルは、`unknown_requirement`で載せません。0とみなしません。
- `Ollama`の内部設定（同時に載せる数など）には依存せず、この上限を超えない指示だけを出します。
- 開発PCはRAM 32GBで、GPUは学習と共有します。

開発時の制約は次のとおりです。

- 単体試験は、fakeのadapterで行います。実モデルは不要です。
- 実モデルのload時間とVRAMの測定（#881、#544の残件）は、重い推論として共通キュー`gpu-training`の利用ルールに従います。学習と合わせて同時1件です。

## 失敗時の動作

| 失敗 | 動作 | 理由コード |
|---|---|---|
| 予算が足りない | 退避を試し、だめなら次の候補かBaseline | `over_ram`・`over_vram` |
| 実際のRAMの空きが足りない、空きが不明 | loadしません | `host_memory_unavailable` |
| GPUモデルで実際の空きVRAMが足りない、空きが不明 | loadしません | `host_vram_unavailable` |
| artifactが未取得か検証失敗（#242） | 予約せず、割当てなし | `artifact_unavailable` |
| load時間が残り時間以上 | loadせず、次の候補 | `load_exceeds_deadline` |
| deadline超過（load待ち） | 呼出しは失敗。loadは追跡を継続 | `deadline_exceeded` |
| load失敗、load上限の超過 | unloadして停止を確認。できなければ`UNCONFIRMED` | `load_failed` |
| loadの失敗が続く | 一定時間は同じモデルを載せません | `load_cooldown` |
| runtimeに接続できない | 割当てなし。予約済みなら`UNCONFIRMED` | `runtime_unreachable` |
| 調停者が接続されていない | 非同期のローカルモデルは起動しません | - |

記録するのは、ID・状態・量・時間・理由コードだけです。payloadと画面の文字は残しません。
計測するのは、load回数・load時間・待ち時間・退避回数・回収不能の量です。

Artifact Manager（#242）は、`ABSENT`以外のモデルのartifactを削除してはいけません（#866 D6）。
調停者は、使用中のdigestの一覧を返します。

## 試験

fakeのadapterと台帳、注入した時計で確かめます。時間とnetworkに依存しません。

| 受入条件 | 試験 |
|---|---|
| loadを待つ呼出しがQueueで待つ | loadが終わるまで結果が出ず、完了後にleaseを得ます |
| deadline超過は失敗として降格する | 時計を進めると失敗し、Baselineで続きます。loadの予約は残ります |
| 同上 | 見込みが残り時間以上なら、この呼出しのためのloadは始まりません |
| 同時に載るかの調停者がいる | 両方が収まる予算では、ミクロとマクロが同時に`WARM`になります |
| 同上 | 収まらない予算では、idleのマクロを退避してミクロを載せます |
| 同上 | マクロは、ミクロ・OCRのモデルを退避できません |
| 同上 | 全候補を退避しても足りない場合、1件も退避しません |

追加で次を確かめます。

- leaseがあるモデルと、pinしたモデルは退避されません。
- 同じモデルへの同時の要求で、loadは1回です。
- unloadの停止を確認できない場合、予約が残ります。
- 他者がloadしたモデルへ、unloadを指示しません。
- 再起動の突き合わせが、上の表の各行のとおりになります。
- 空きVRAMが不明な場合、GPUのモデルを載せません。
- 既定の設定では、loadの指示が0回です。
- 待ち手0件でdeadline起点のloadが完了すると`UNLOADING`へ進み、完了前に`acquire`があれば`WARM`のまま使われます。背景のwarmのloadは退避されません。
- `UNLOADING`中の`acquire`は`model_unloading`で降格し、待ちません。
- 再起動後、停止未確認の要求分が`UNCONFIRMED`として復元され、停止の根拠が得られるまで同じworker_idの承認を止めます。
- PIDだけが一致し開始時刻が異なる場合は、同じprocessと判定しません。

## 代替案と不採用理由

| 案 | 不採用理由 |
|---|---|
| Ollamaの自動管理に任せる | 予算とOCR・VLMを含めた調停ができず、停止も確認できません |
| 各adapterが常駐を決める | runtimeをまたぐ退避の判断ができません |
| 台帳に退避の判断を持たせる | #872の台帳は承認と予約の部品で、優先度やloadを扱いません |
| 全モデルを起動時に常駐させる | このPCの資源に余裕がありません |
| 要求ごとに毎回loadする | ミクロ層の期限を守れません |
| 共通キューを製品の実行時にも使う | 開発PCの道具で、利用者の環境にはありません |

## 未決事項

- Ollamaのload・unload指定、`/api/ps`の要素の欄、停止の根拠の成立（スライス3）。
- 空きVRAMの取得手段と`HostFacts`への欄の追加（スライス2、#544側の変更）。
- 必要量・load時間・idle時間・load上限の値（#881、#544の実測）。
- 同じOllamaを複数のApplication instanceが使う場合の排他。初版は対象外です。
- Providerの取得元endpointが遠隔の場合。ローカルではないため、調停の対象外とします。

## 実装子単位

| 順 | 内容 | 前提 | 完了の確認 |
|---|---|---|---|
| 1 | `model_residency.py`（型・状態遷移・調停）とfakeのadapter | #872スライス1（`micro`と`restore`を含む） | 上の受入条件の表の試験 |
| 2 | 空き容量の取得と、load前の確認 | 1、#544 | 不明と不足でloadしないこと |
| 3 | Ollamaのadapterと実挙動の確認 | 1 | 実測の記録と停止の根拠の判定 |
| 4 | 常駐の記録と再起動の突き合わせ | 1 | 突き合わせの表の試験 |
| 5 | Queue・Router・LEARN・資源圧との接続 | 2、3、4、#161、#162、#546（2は空き容量の確認がloadの前提のため） | loadの待ちと降格の統合試験 |
| 6 | 同梱serviceとartifactの接続 | 5、#241、#242 | process終了の根拠、使用中のartifactを削除しないこと |

## 賢者ミスクへの寄与

- 重いモデルのloadで、操作を担うミクロ層を止めません。
- 資源が足りない時も、Baselineで遊び続けられます。
- load時間と退避の記録を、workerの割当ての改善に使えます。
