# Issue #879 MacroProvider 契約と呼出し制御

- Spec-Status: BLOCKED
- Depends-On（いずれも未実装）:
  - #877（Macro 1: state class・MacroTrigger）
  - #878（Macro 2: StrategicPrior・PriorCompiler）
  - #871（タスクとworkerの登録）
  - #872（Admission統合）
  - #161（Router）、#162（Background Queue）、#425（Resource Budget）
- Decision-Gaps: 呼出し頻度の数値（不応期・1時間あたりの上限・TTL）は、#881 の実測で決めます。この設計は構造と規則だけを決めます。
- Parent: #864（重い判断機の非同期化）、#443（Claude CLI 判断機）。

## 要約

- 目的: マクロ判断タスクを実行する worker の共通契約（MacroProvider）と、その呼出し制御（request_id、同時1件、世代破棄、失敗の消費、降格、計測）を定めます。Claude CLI（#443）と Ollama 等は、この契約の実装です。
- 状態: 設計のみ（最終確認日 2026-12-13）。実装は #877・#878 の後に行います。
- 範囲: 契約の型、呼出し制御の規則、計測項目、降格の条件です。Trigger の検出（#877）、StrategicPrior の作成（#878）、Claude の登録（#1005、マージ済み）は範囲外です。

## 成果物

- 設計書（本文書）。コードは変更しません。
- 実装Issue（#879 の本体）で作るもの: `MacroProvider` 契約の型、`MacroCallController`（呼出し制御）、計測記録、テストです。

## 入出力

### MacroProvider 契約

| 項目 | 内容 |
|---|---|
| 入力 `MacroRequest` | `request_id`（一意）、`task_kind`（#871 のタスク種別）、`episode_generation`、`state_class`、`goal_ref`、`turn_id`（手番ゲームのみ）、`reasons`（Trigger 理由の集合）、`deadline_ms`、`payload`（固定スキーマに従う入力。画像は含めない） |
| 出力 `MacroResponse` | `request_id`（入力と同じ）、`status`（`ok` / `failed` / `cancelled`）、`result`（タスク種別の固定スキーマに従う値。行動は含めない）、`error_code`（固定コード） |
| 行動の禁止 | MacroProvider の結果は Action ではなく StrategicPrior の元です（#864）。Action を返す型を作りません。 |
| 同期・非同期 | 非同期（Background Queue、#162）でだけ実行します。ミクロ層の観測期限（5秒）を待たせません。 |

### MacroCallController の状態

- `idle` → `in_flight`（1件だけ）→ `idle`。
- 停止要求（LEARN 開始、利用者の停止、Safety）は `in_flight` → `cancelling` へ移します。`cancelling` 中は新規提出しません。Worker の停止を確認した時だけ `idle` へ戻し、保留理由を再評価します（条件を満たせば1回だけ提出）。
- 不一致の `request_id` の応答は、どの状態も変えません。`in_flight` の遷移は、現行 request の完了・失敗・deadline 到達・停止確認だけが起こします。
- `in_flight` 中に新しい Trigger が来たら、呼出しを増やさず、待ち状態 `pending_reasons` に統合します（理由の集合として保持）。
- 完了（成功・失敗・破棄のどれでも）のたびに `pending_reasons` を再評価し、まだ有効なら追従の呼出しを最大1回だけ行います。

## 手順

1. **提出**: Trigger 成立時、`in_flight` がなければ `request_id` を採番して Queue（#162）へ提出します。`in_flight` があれば統合します。
   - 提出では Admission を通しません。Admission は次の手順で、実行直前に行います。
2. **Router と Admission（dispatch 時）**: Queue が Router（#161）で Worker を選びます。
   - その Worker が宣言する資源の必要量で、Admission（#425、#872）に原子的に予約を求めます（#866 D2 の順序）。
   - 承認されなければ、その呼出しは失敗として扱い（手順 6 の消費）、Baseline 側だけで続けます（降格）。
3. **LEARN 中**: 学習中（LEARN）は新規提出しません。飛行中の呼出しは `cancelling` へ移し、停止を確認するまで新規提出しません（#864）。
4. **応答の受理**: 応答の `request_id` が現在の `in_flight` と一致しない場合は拒否します。`cancelling` 中で停止を確認していない request の一致応答も拒否します（取消済みの結果は、停止確認の前でも prior に反映しません）。拒否したことは記録し、現行 request の状態は変えません（遅れた応答が新しい prior を上書きせず、現行 request の完了・deadline を待つため）。
5. **期限と世代の検査**: 受理には2つを満たす必要があります。(a) `deadline_ms` は提出時刻から数えた、応答の受理期限です。値は 1 以上 600000 以下とし、範囲外は提出時に拒否します。Runner（#569）へは、dispatch 時点の残り時間（秒、小数は切り上げ）と、登録済みの `timeout_s`（#568、既定 30 秒）の小さい方を `timeout_s` に渡します。残りが 0 以下なら起動せず `cancelled` として破棄します。Queue の deadline は提出時刻から継続して数えます。(b) 受理時点で `episode_generation`・`state_class`・`goal_ref`・`turn_id` が提出時と同じで、かつ prior の TTL が切れていないこと。どちらかを満たさない結果は破棄し、理由を記録します。
6. **失敗の消費**: 失敗した呼出しは、消費キー（Trigger の発生 ID、理由の集合、提出時の `episode_generation`・`state_class`・`goal_ref`・`turn_id` の組）を消費済みにします。同じキーでは再呼出ししません。Trigger の発生 ID は Trigger が成立するたびに新しく採番するため、新しい Trigger（利用者の提案を含む）は、前の失敗と理由や場面が同じでも1回は評価できます。キーのどれかが変われば新しいキーとして再評価します。
7. **不応期と上限**: 直前の呼出しから最小の不応期を空けます。一定時間あたりの呼出し回数にも上限を置きます（理由を変えても回避できないように、理由に関係なく全体で数えます）。
8. **連続破棄の停止**: 同じ場面（`episode_generation`・`state_class`・`goal_ref`・`turn_id` の組）で、結果の破棄が続く場合は場面ごとに記録します。単発の破棄の後に追従の呼出しを1回行う規則（手順 1 と `pending_reasons` の再評価）は残します。破棄が不応期のあとも続く場合は、その場面での提出を止め、ミクロ層の Baseline だけで続けます（#864 の連続破棄の規則）。場面が変わった時に、提出の判定を再開します。
9. **timeout・cancel**: deadline を超えた呼出しは `cancelled` とし、`cancelling` を経て、Worker の子プロセス（外部 CLI の場合）を必ず終了させます（#569 の Runner が担います）。最終応答が届かなかった場合も、deadline で同じ経路に入ります。
10. **停止未確認の扱い**: Runner が `cleanup=failed`（停止を確認できない）を返した場合、その Worker を隔離します。隔離中は Admission の予約と登録上の占有を解放せず、新規の提出もしません。#568 の lease は停止確認とは無関係に期限切れになるため、期限切れだけで解放しません。停止が確認できた時にだけ解放します（#866 の「停止未確認の資源は保持」に従います）。
11. **降格**: 呼出しが失敗・拒否・上限超過・隔離になっても、ミクロ層は Baseline で続けます。賢者ミスクは止まりません。

## テスト

実装Issueで、次を決定論的な試験（時間・ネットワーク不要、fake Worker）で確かめます。

1. 古い `request_id` の応答は、どの状態でも prior に反映されない。
2. `in_flight` 中の新しい Trigger は、呼出しを増やさず統合される。
3. 完了のたびに、統合された `pending_reasons` が再評価される（追従の呼出しは最大1回）。
4. 失敗した消費キーは、キーが変わらない限り再呼出しされない。キーが変われば再評価される。
5. 世代・state class・goal_ref・turn_id のどれかが変わった応答は破棄され、その記録が残る。
6. TTL 切れの応答は破棄される。
7. 不応期と上限の内では、理由を変えても呼出しが増えない。
8. Admission が承認しない場合、呼出しは行われず、Baseline で続く。Admission は Worker の選択後に、その Worker の必要量で行われる。
9. LEARN 中は新規提出されない。停止要求から停止確認までは `cancelling` で、新規提出されない。
10. 不一致の `request_id` の応答は、現行 request の状態を変えない。
11. 受理は、deadline 内で、かつ世代・state class・goal_ref・turn_id と TTL が提出時と一致する場合だけ成立する（どちらか一方だけでは受理しない）。
12. timeout・cancel で、子プロセスが残らない（#569 の試験を流用）。
13. 呼出し回数・遅延・失敗が計測項目として記録される。
14. 同じ場面で破棄が不応期の後も続く場合、その場面では提出されず、単発の破棄では追従が1回だけ行われる。
15. `cancelling` 中で停止を確認していない request の一致応答は破棄され、prior に反映されない。
16. dispatch 時の残り時間が 0 以下なら起動されず `cancelled` になる。Runner の `timeout_s` は、残り時間と登録済みの `timeout_s` の小さい方になり、0 より大きく 600 以下に収まる（deadline_ms の範囲外は提出時に拒否される）。
17. Runner が `cleanup=failed` を返した Worker は隔離され、lease の期限切れだけでは予約と占有が解放されない。停止確認の後にだけ解放される。
18. 失敗の後、同じ場面・同じ理由でも新しい Trigger（発生 ID が新しい）は1回評価される。同じ発生 ID の再試行は行われない。

## 完了条件

- 上の試験がすべて通り、終了コードを報告する。
- `Check-Docs`、`generate_docs --check`、日本語コメント検査が通る。
- 呼出し間隔と上限の数値は #881 の実測で決め、この設計書に書き戻す（未確定の数値を仮に入れない）。

## 現状調査

- `src` に `MacroProvider`・`StrategicPrior`・`MacroTrigger`・`PriorCompiler` はありません（origin/main で確認）。
- 既存の判断経路は `provider`（1操作ごとの同期判断、`ActionDecision` を返す）です。マクロ経路とは別の契約にします（#864）。
- 外部 CLI の起動は #569（`ExternalAgentRunner`）、登録と検問は #568（`admit`）が担います。Claude の登録値は #1005 で作りました（ログイン確認済み、実測 約23秒・キャッシュ作成の入力 約34,000トークン・約0.0069ドル/回）。
- Background Queue（#162）と Router（#161）は未実装です。これらの後でないと、呼出し制御の実体を載せられません。

## 代替案と不採用理由

- **同期の呼出し（ミクロ層で待つ）**: 採りません。Claude 1回は約23秒かかるため、観測の期限（5秒）を超えます。
- **時間ごとに定期的に呼ぶ**: 採りません。Trigger の成立時だけ呼びます（#864）。定期呼出しは、状況が安定しているのに料金と遅延だけを増やします。
- **MacroProvider を LLM 専用にする**: 採りません。規則・分類モデル・探索も同じ契約で実装できるようにします（#864）。

## 範囲外・残件

- Trigger の検出（#877）、StrategicPrior と PriorCompiler（#878）、未接続部品の接続（#880）、数値の実測（#881）。
- BazaarLink の接続（フォールバック候補。既定で無効、課金なし）。
- 判断機の登録と設定画面（session_composition の provider_factories）。

## 賢者ミスクへの寄与

- 賢者ミスクが、重い判断（LLM 等）を待たずに進むための契約です。重い判断は非同期で行い、結果が来た時にだけ次の行動計画（StrategicPrior）へ反映します。
- 遅れた・古い・失敗した応答は、採用しません。そのためミクロ層の判断が、古い情報に引きずられません。
- 呼出し回数と上限を計測して決めるので、料金と遅延を抑えたまま、必要な時だけ重い判断を使えます。
