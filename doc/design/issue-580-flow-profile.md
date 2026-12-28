Spec-Status: READY

Depends-On: #150（StageEnvelope v1のstage ID。mainに実装あり）。#432、#151、#434、#498は今回の範囲では必要としません。

Decision-Gaps: なし。今回扱わない項目は「残件」に列挙します。

Parent: #432

Last-Checked: 2026-12-28

# Issue #580: FlowProfile v1のSchemaとSafety/Capability Validator

## 目的

利用者がStageの追加・置換・並べ替えをできる構成を、版つきの型で表します。安全境界を外す構成と、検証できない構成は、起動前に拒否します。

## 現状

- `FlowProfile` に当たる型はありません。
- stage IDは `stage_envelope.CORE_STAGE_IDS` と `ext.` 接頭辞で定義されています。これを再利用します。
- #434のExecution Safety Kernelは未実装です。#434はKernelをFlowの外（Executorの入口）に置くと定めています。

## 今回の範囲

| file | 内容 |
|---|---|
| `src/ai_game_player/flow_profile.py` | FlowProfile v1の不変の型、厳密な復号、エラーcode、Baseとの差分 |
| `src/ai_game_player/flow_profile_validator.py` | hostの部品一覧 `FlowComponentCatalog`、検査と `FlowSnapshot` の生成 |
| `schemas/flow_profile/v1/flow_profile.schema.json` | 文書の形を示すJSON Schema。グラフとSafetyの規則はPythonの検査が正本です |
| `tests/test_flow_profile.py` | fakeの部品だけを使う正常系と否定系 |

実行経路には配線しません。

## データ

`FlowProfile` は `schema_version`（1だけ）、`profile_id`、`version`、`base_flow_id`、`nodes`、`edges`、`required_capabilities`、`relaxed_guards`、`resource_profile_id`、`provenance` を持ちます。全fieldが必須で、未知のfieldは拒否します。

nodeは `node_id`、`kind`、`stage`、`component`、`component_version`、`enabled`、`input_schema`、`output_schema`、`timeout_ms`、`failure_policy`、`resource_class`、`capabilities` を持ちます。

`relaxed_guards` は、外すGUARDED部品ごとに `component`、`reason`、`game_scope`、`persistence`（`session` か `persistent`）を記録します。

## 設計判断

1. **分類はhostが持ちます。** ProfileにSafety区分のfieldはありません。部品がGUARDEDかどうかは、hostが渡す部品一覧で決まります。Profileから緩められないようにするためです。
2. **LOCKED KernelはFlowに置けません。** `kernel.` で始まるnode ID、部品ID、能力は拒否します。
3. **必須のSafety stageは固定です。** `core.safety` と `core.execution` を1個ずつ必要とします。無効化、置換、複製は拒否します。`core.execution` への入力は `core.safety` からの1本だけです。分岐による迂回も、判定後の加工もできません。
   始点から終端までの全経路は `core.execution` を通る必要があります。判定の後や手前で行き止まる分岐、executionを飛ばして合流する分岐は、観測だけの目的でも拒否します。部品が効果を持つかを部品一覧は宣言していないため、安全側にしています。観測nodeはexecutionの後に置くか、safetyの前で本流へ合流させます。
4. **能力はfail-closedです。** 部品一覧に検証済みとして登録した能力だけを認めます。一覧が空なら全て拒否します。`input.direct` と `safety.override` は常に拒否します。
5. **GUARDED部品は、記録なしに外せません。** 有効な状態で `core.safety` へのすべての経路に入っていないGUARDED部品は、削除・無効化・置換・分岐による回避のどれでも `relaxed_guards` が必要です。使われない記録も拒否します。
6. **失敗時の扱い。** `failure_policy` は `safe_stop` か `skip` です。`skip` はSafety stageと有効なGUARDED部品には指定できません。入力と出力の契約が同じnodeだけに指定できます。
7. **graphは上限つきです。** node 64、edge 128、分岐数4まで。始点は1個です。循環は拒否します。
8. **順序。** capture、perception、state、reasoning、decision、safety、execution、outcomeの順を逆にできません。`evaluation` と `ext.` は順位を持たず、間に挿入できます。
9. **無効なnodeは前後をつないで検査します。** つないだ後の契約が合わなければ拒否します。

却下した案: Profile内にSafety区分を書く案は、書き換えで緩められるため採りません。無制限のDAGは、Issueが初期に求めないため採りません。

## 処理の流れ

```mermaid
flowchart LR
    A[JSON] --> B[厳密な復号] --> C[部品・能力の照合] --> D[graphとSafetyの検査] --> E[FlowSnapshot]
```

`FlowSnapshot` は、有効なnodeの実行順、つないだ後のedge、外したGUARDED部品、SHA256を持つ不変の値です。runtimeは後続でこれを使い、実行中にgraphを組み直しません。

## 試験と測定

`tests/test_flow_profile.py` で、fakeの部品だけを使います。実GUI、実Core、実環境での確認はしていません。

node 64の直列Profileを `compile_flow_profile` で1,000回検査した時間は、p50が1.8ミリ秒、p95が3.6ミリ秒です（2026-12-28、Windows 10、Python 3.14.11、1回の測定）。起動前の検査の値で、runtime hot pathの値ではありません。

## 残件

元の#432の完了条件のうち、今回終えるのはschema、Safety stageと能力とschemaと循環の拒否、Snapshotの契約だけです。

- Execution Safety Kernel本体と、Executor入口での強制（#434）。Validatorの拒否は、Kernelの代わりではありません。
- Snapshotをruntimeで使うことと、Hook/Scriptの実行（#151、#432）。
- StageEnvelopeのpayload契約との実行時照合（#150）。
- 部品一覧を実際のCapability登録から作ること（#498、#152）。
- Player DefinitionからのFlowProfile参照、Expert UI（#432）。
- Replayでの新旧比較（#153）。
- 実環境の確認と、runtime hot pathのp50/p95（#580、#432）。
