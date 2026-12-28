Spec-Status: READY

Depends-On: #33、#40、#43、#402の既存実装（mainにあります）。#434の子の最初の契約で、#519、#520、#521が後続です。

Decision-Gaps: なし。今回扱わない項目は「残件」に列挙します。

Parent: #434

Last-Checked: 2026-12-28

# Issue #518: 安全機能のLOCKED/GUARDED/OPTIONAL分類とPolicy契約

## 目的

今ある安全機能を3階層へ明示的に分類し、版つきの契約にします。何を外せないか、何を誰がどの条件で緩めてよいかを、後続の実装が同じ表から読めるようにします。

- `LOCKED`: 外せません。無効化、緩和、格下げ、削除のどれも拒否します。
- `GUARDED`: Expertが、必須条件をすべて満たした時だけ変えられます。
- `OPTIONAL`: 利用者が自由に切り替えられます。

## 現状

- 検査の実装はありますが、階層の区別がありません。
- `flow_profile_validator` は部品がGUARDEDかどうかを受け取りますが、どの安全機能がGUARDEDかは決めていません。`kernel.` で始まるIDは、Flowの中では使えません。

## 今回の範囲

| file | 内容 |
|---|---|
| `src/ai_game_player/safety_tier.py` | 階層、`PolicyCapability`、分類表v1、復号、更新検査、Profile検査 |
| `tests/test_safety_tier.py` | 表と実装の照合、否定系、版の互換 |

**実行経路には接続しません。** この契約が保証するのは分類と検査の結果だけです。LOCKEDに分類しても、実行時の設定が固定されるわけではありません。#519が終わるまで、実効的な固定として扱わないでください。

新しいmoduleは既存の実行部をimportせず、既存の実行部からも呼ばれません。安全の判定と既定値は変わりません。

## 分類表（schema版1、generation 1）

表の正本は `SAFETY_TIER_TABLE` です。IDが `kernel.` で始まるものだけがLOCKEDです。

| ID | 階層 | 対象 | 根拠 |
|---|---|---|---|
| `kernel.emergency_stop` | LOCKED | 停止経路 | #33、#434 |
| `kernel.input_release` | LOCKED | 長押しの上限、hold TTL、待機の上限、監視周期 | #40、#434 |
| `kernel.runtime_lease` | LOCKED | lease、保存失敗、外部watchdogの停止理由 | #40 |
| `kernel.target_boundary` | LOCKED | 対象のHWND・PID・前面・client領域、対象外へ及ぶ操作 | #33、#434 |
| `kernel.os_escape_keys` | LOCKED | Alt+Tab、Alt+F4、Ctrl+Alt+Delete、Windowsキー | #33、#434 |
| `kernel.command_freshness` | LOCKED | 観測とcommandの期限、epoch、sequence、session、待ち行列、画面との対応 | #40、#43 |
| `kernel.action_schema` | LOCKED | 操作の種類・座標・候補の一致、Native検査、明示された危険印 | #33、#43 |
| `kernel.fail_closed` | LOCKED | Guard自身の例外 | #33、#434 |
| `kernel.no_direct_input` | LOCKED | 直接入力と安全の上書きの禁止、Flowの必須stage | #434、#580 |
| `guard.semantic_risk` | GUARDED | 取引・終了・削除などの意味評価、目標と予測効果の照合 | #22、#434 |
| `guard.decision_reason` | GUARDED | 理由と操作の矛盾 | #43、#434 |
| `guard.repetition` | GUARDED | 同一操作・循環・進展なし・画面ループ | #33、#434 |
| `guard.session_limit` | GUARDED | 1回の操作数と時間の上限 | #434 |
| `guard.rate_limit` | GUARDED | 毎秒とburstの上限 | #33、#434 |
| `guard.target_stability` | GUARDED | 複数Frameの安定確認 | #402 |
| `guard.stop_hotkey_key` | GUARDED | F12の送信拒否 | #435、#557 |
| `optional.self_check` | OPTIONAL | Self-Check | #434 |
| `optional.unknownness` | OPTIONAL | 未知の度合いの評価と、未知時の行動選択 | #434 |

各行は `surfaces` を持ちます。これは実装が実際に使う拒否code、検査名、設定項目の名前です。例は `safety_guard.code:rate_limit` です。1つのsurfaceは1つの行だけに属します。

### 迷った項目の扱い

厳しい側へ分類しました。

- **ActionSafetyEvaluatorの検査を分けました。** 種類・座標の検査、対象との一致、明示された危険印、OSへ及ぶ操作（`target_scope`）はLOCKEDです。残りの意味評価は、#434の決定と#520に従いGUARDEDです。評価器全体を一括で外すことは、この契約では表せません。
- **`target_not_foreground` と `require_target`** はLOCKEDです。現在は設定で無効にでき、入力方式によって前面の確認が不要です。この扱いは変えていません。境界での固定は#519が決めます。
- **DecisionVerifier** は、`reason_action_consistency` だけをGUARDEDにしました。画面・状態との対応は、古い判断を止める検査なのでLOCKEDです。
- **`wait_timeout`** は入力を押し続けませんが、停止への応答を遅らせるためLOCKEDです。
- **F12はLOCKEDにしません（#435）。** 特定のキーではなく、停止経路がLOCKEDだからです。ただし停止監視は、まだ入力の出どころを区別できません。そのため `stop_origin_verified` を必須条件に加えました。この条件を確認する配線（#435、#556）ができるまで、契約上も外せません。
- **表にない機能は「未分類」です。** Brain Message、ensemble、追加観測などは、対応する検査の実装を確認していないため載せません。購入や送信の同意（#226など）も対象外です。未分類の項目は、変更もOPTIONAL扱いもできません。

## 型

| 型 | 内容 |
|---|---|
| `SafetyTier` | 3階層 |
| `PolicyAuthority` | 無効化権限。`none`、`user`、`expert` |
| `PolicyOperation` | 許す操作。`tighten`、`relax`、`disable`、`add`、`remove`、`reorder` |
| `PolicyCondition` | 変更前に必要な条件 |
| `PolicyCapability` | ID、階層、権限、許す操作、必須条件、surface、根拠 |
| `SafetyTierTable` | `schema_version`、`generation`、`PolicyCapability` の列 |
| `PolicyChange` / `PolicyProfile` | 変更したい項目。作った時の `generation` を持ちます |
| `SafetyTierError` | 固定の `code` を持つ例外 |

階層ごとの値は次のとおりです。

| 階層 | 権限 | 許す操作 | 必須条件 |
|---|---|---|---|
| LOCKED | `none` | なし | なし（満たしても変えられません） |
| GUARDED | `expert` | `tighten`、`relax`、`disable` | Expertの確認、危険の警告、Profileへの記録、対象ゲーム、有効期間の5つ |
| OPTIONAL | `user` | 上の6つすべて | なし |

個々の行は、階層の値より操作を減らすか、条件を増やすことだけができます。

「Allowed action」は、機能に対して許す操作の欄として実装しました。ゲーム操作の許可候補と、commandのepoch・session・sequenceは、既存の `DecisionVerifier` と `FailSafeCommand` が正本です。ここでは再定義せず、LOCKEDのsurfaceとして参照します。

## 検査

- `decode_safety_tier_table`: JSONの表を復号し、組み込みの表より弱い内容を拒否します。
- `check_table_upgrade`: 新しい表への更新を検査します。項目の消失、surfaceの消失と別項目への移動、格下げ、操作の追加、条件の削除、増えないgenerationを拒否します。新しい項目の追加は許します。
- `decode_policy_profile`: 変更したい項目の文書を復号します。
- `validate_policy_profile`: 変更を1件ずつ検査し、1件でも違反があれば全体を拒否します。
- `capability_for_surface`: 拒否codeなどから分類を引きます。未分類なら例外にします。

権限と満たした条件（`host_verified`）は、hostが引数で渡します。**文書に書かれた自己申告は使いません。** 文書に該当するfieldを書くと、未知のfieldとして拒否します。引数を省略すると、権限なし、条件なしとして扱います。

`host_verified` には、hostが直前に実物を検証した結果だけを渡します。契約は次のとおりです。

- 条件の名前は、満たした証明ではありません。この関数は、確認の記録が実在するか、期限内か、対象ゲームが合うかを検証できません。
- 検証していない値、期限切れの確認、別のゲームの確認を渡してはいけません。その検証は#520が実装します。
- 戻り値は「分類の契約に反しない」という意味です。適用の許可ではありません。Executor境界は、適用のたびに条件と期限を確かめ直します（#519）。
- 実行経路からの呼び出しは今はありません。#519と#520ができるまで、この結果で実行時の設定を変えてはいけません。

`validate_policy_profile` は組み込みの表だけを使います。呼び出し側が弱い表を渡すことはできません。

| code | 意味 |
|---|---|
| `malformed` / `limit_exceeded` | 形の違反、件数や大きさの超過 |
| `unsupported_version` / `generation_mismatch` | schema版の不一致、generationの不一致 |
| `unknown_capability` / `unknown_surface` / `duplicate` | 未知の項目、重複 |
| `misclassified` | IDと階層の食い違い、停止キーのLOCKED化 |
| `capability_removed` / `tier_weakened` | 項目の削除、格下げ・条件の削除・surfaceの消失や移動 |
| `locked` | LOCKEDへの変更 |
| `operation_denied` / `authority_denied` / `condition_missing` | 許されない操作、権限不足、条件不足 |

## 版の扱い

- `schema_version` は文書の形の版です。1だけを受け付けます。
- `generation` は分類内容の世代です。分類を変えたら1増やします。Profileの値が現在の値と違えば、確認した内容が古いため拒否します。自動変換はしません。

## 設計判断

1. **分類はhostのコードに固定します。** 設定ファイルに置く案は、書き換えで緩められるため採りません。
2. **実装との食い違いは試験で検出します。** 試験がソースの構文木から拒否codeと検査名を取り出し、表と完全に一致することを確かめます。実行部から表を参照する案は、今回の「挙動を変えない」に反するため採りません。
3. **LOCKEDは `tighten` も受け付けません。** 厳しくする変更だと確かめる手段が、この契約にないためです。つまりLOCKEDは、Profileからの変更そのものを禁止します。既存の設定で上限を下げる方法は、そのまま使えます。分類表の更新では、generationを増やしてsurfaceや項目を追加できます。
4. **surfaceは別の項目へ移せません。** 階層が同じでも、移動先の必須条件が少なければ保護が弱くなるためです。例えばF12を `guard.rate_limit` へ移すと、停止キーの確認が不要になります。項目の分割が必要になったら、検査の規則を設計から見直します。

## 試験

`tests/test_safety_tier.py` で確認します。

- 表と実装の一致（拒否code、検査名、設定項目、watchdogの停止理由、拒否キー、禁止権限）
- LOCKEDの削除・格下げ・変更、未知の項目、誤分類、F12のLOCKED化の拒否
- 版とgenerationの不一致、未知のfield、重複key、上限超過の拒否
- 権限不足、条件不足、自己申告の拒否
- 正しい表の往復、OPTIONALの切替、条件を満たしたGUARDEDの緩和
- `kernel.` の項目が既存のFlowでも拒否されること

## 残件

- Executor境界での強制、`require_target` などの設定の固定、迂回の試験（#519）。
- 期限・対象ゲーム・確認履歴の保存と、期限切れの復帰（#520）。`PolicyCondition` は条件の名前だけで、満たしたことの確認はしません。
- 画面への表示（#521）。
- 停止キーの出どころの識別を配線すること（#435、#556）。
- #402の安定確認は、この表で分類しただけです。実行経路への接続は#402で扱います。
- 実行経路と実機での確認。今回は純粋な契約の単体試験だけです。
