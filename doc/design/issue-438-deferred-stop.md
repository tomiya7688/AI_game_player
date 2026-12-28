# Issue #438 Deferred Stop Policy（区切り・条件つき停止の判定）

- Spec-Status: READY（スライス: 版つきStopIntentの型と、境界イベントを受けて停止すべきかを返す純粋policy。配線なし）
- Depends-On: #437（自然言語の解釈。本slice外）、#434・#435（Emergency Stop。入力として受けるだけ）、#145（GameSessionController。配線は残件）
- Decision-Gaps: cancel/replace、profile既定値、boundaryの解決、Outcomeとの接続、GameSessionControllerへの配線は未決。残件に記録する。
- 最終確認日: 2026-12-28（レビュー指摘によりfallbackの判定を修正）

## 要約

- 目的: 「今すぐ」「キリのよい所で」「このTaskが終わったら」「条件が成立したら」の停止を、境界イベントを受けて判定する。
- 状態: 外部副作用のない型・関数・試験を追加する。実行経路（GameSessionController・run_control）には接続しない。
- 関連: `src/ai_game_player/deferred_stop_policy.py`、`tests/test_deferred_stop_policy.py`、[Unknown Action Policy（#206）](issue-206-unknown-action-policy.md)、[Run Control](../guide/implementation_status.md)

## 責務の分離

- 運用制御（ホストの明示操作、Emergency Stop、ホストのPause/Stop）だけを強制停止の対象にする。
- 友達の発言（GUIのChatで「止まって」と言った内容）は、そのまま停止の根拠にしない。Playerが受諾した提案は `PLAYER_ACCEPTED_SUGGESTION` として別の発信元にする。
- 自然言語の意味解釈（#437）はこの設計の外にある。本policyはStopIntentを入力として受け取るだけである。

## 型

| 型 | 役割 |
|---|---|
| `StopMode` | NOW、AFTER_CURRENT_ACTION、AT_SAFE_BOUNDARY、AFTER_CURRENT_TASK、AFTER_CONDITIONの5値 |
| `FallbackPolicy` | 期限超過時の扱い。STOP_NOW（停止）、ASK_USER（停止せず確認待ち）、KEEP_WAITING_BOUNDED（延長期限まで継続し、過ぎたら停止）の3値 |
| `StopSource` | 発信元。HOST_OPERATOR、EMERGENCY_HOTKEY、PLAYER_ACCEPTED_SUGGESTION、FRIEND_UTTERANCE |
| `StopProvenance` | 発信元と参照ID（秘密を含まない識別子） |
| `StopIntent` | 版（schema_version = 1）つきの停止指示。mode、拘束ID（action_id・task_id・condition_id・boundary_type）、deadline、fallback、session_id、generationを持つ |
| `BoundaryKind` | 境界イベントの種類。NONE（tick）、ACTION_COMPLETED、SAFE_BOUNDARY、TASK_COMPLETED、TASK_FAILED、TASK_CANCELLED、CONDITION_MET |
| `BoundaryEvent` | 境界イベント。注入された時刻（now_ms）、session_id、generation、Emergencyの有無、境界の種類と拘束ID |
| `StopDecision` | 判定。CONTINUE（継続）、STOP_NOW（停止）、ASK_USER（停止せず確認待ち）、REJECT、DISCARD_STALE |
| `StopIntentState` | Journal向けの状態。WAITING_FOR_BOUNDARY、WAITING_FOR_CONDITION、STOPPING_NOW、EXPIRED_STOP、ASKING_USER、EXTENDED_WAITING、REJECTED、DISCARDED_STALE |

`StopIntent`の生成時に、型・非負の整数・空でないID・modeごとの必須ID（AFTER_CURRENT_ACTIONはaction_id、AT_SAFE_BOUNDARYはboundary_type、AFTER_CURRENT_TASKはtask_id、AFTER_CONDITIONはcondition_id）を検査する。bool値は整数として受け付けない。KEEP_WAITING_BOUNDEDはdeadline_msとextension_deadline_msの両方を要求し、延長期限は期限より後でなければならない。延長期限はKEEP_WAITING_BOUNDEDでだけ使う。

## 不明な値の扱い（決定事項）

不明な値は `parse_stop_intent` で `None` として持ち込み、policyで次のとおり扱う。

| 不明な値 | 扱い | 理由 |
|---|---|---|
| provenanceの発信元が不明（None） | REJECT（停止しない） | 発信元を確かめられない指示で強制停止しない。友達の発言の強制停止を防ぐ |
| FRIEND_UTTERANCE | REJECT（停止しない） | 仕様修正（2026-11-07）どおり、受諾されていない友達の発言は停止の根拠にしない |
| modeが不明（None）、またはschema_versionが1以外 | STOP_NOW | 停止の意図は残っている可能性が高いため、安全側（停止）に倒す |

REJECTは停止しないが、Emergency StopとFatal safety stopは別に常に有効である。

## 判定順

1. Emergency（emergency_active）またはFatal safety stop（fatal_safety_stop）があれば、intentの検証より前に全intentをSTOP_NOWにする。待機中の境界は待たない。
2. provenanceが不明、または友達の発言ならREJECT。
3. mode不明またはschema_version不一致ならSTOP_NOW。
4. session_idまたはgenerationが境界イベントと一致しないならDISCARD_STALE。古い条件成立で止めない。
5. NOWは期限より先に処理し、即時で停止する（期限の設定で妨げない）。
6. deadlineがあり、`now_ms >= deadline_ms`（等号を含む）なら期限後の扱いをfallbackで決める。
   - STOP_NOW（または不明）: 停止する（state: EXPIRED_STOP）。
   - ASK_USER: 停止せず、ASK_USER判定を返す（state: ASKING_USER）。呼出し側は新しい行動を開始せず、ユーザーの確認を待つ。確認UIは残件。
   - KEEP_WAITING_BOUNDED: `now_ms < extension_deadline_ms` の間は境界待ちを続ける（state: EXTENDED_WAITING）。延長期限の等号以降は停止する。有限の待ちになるため、無限待ちにならない。
7. modeごとの成立判定（拘束IDが一致した境界だけを成立とみなす）
   - NOW: 次のtickで常にSTOP_NOW。
   - AFTER_CURRENT_ACTION: ACTION_COMPLETEDかつaction_id一致。
   - AT_SAFE_BOUNDARY: SAFE_BOUNDARYかつboundary_type一致。
   - AFTER_CURRENT_TASK: TASK_COMPLETED・TASK_FAILED・TASK_CANCELLEDのいずれかかつtask_id一致。
   - AFTER_CONDITION: CONDITION_METかつcondition_id一致。
8. 成立しなければCONTINUE（待機）。

集約結果は、いずれかのintentがSTOP_NOWなら全体をSTOP_NOWとする。STOP_NOWがなくASK_USERがあれば全体をASK_USERとし、停止とは区別する。結果は決定論的で、時刻は引数（now_ms）としてのみ受け取る。

## テスト

`tests/test_deferred_stop_policy.py` で、fake clock（整数のms）と固定のイベント列を使い、次を確かめる。

- 5種のmodeを表現でき、modeごとの必須IDが検査される。
- NOWは境界イベントがなくても次のtickで停止する。
- 各modeは、一致する境界で停止し、別のaction・task・conditionでは停止しない。
- Task終了の3種（完了・失敗・取消）がいずれも成立する。
- 期限の等号（`now == deadline`）で、STOP_NOWは停止、ASK_USERはASK_USER判定（停止しない）になり、1ms前では待機を続ける。
- KEEP_WAITING_BOUNDEDは延長期限まで継続し、延長期限の等号で停止する。延長期限が無い・期限より前の指示は生成時に拒否する。
- NOWは期限超過でも即時停止する。
- Emergencyは、待機中・友達の発言・古い世代のintentより優先して停止する。
- 友達の発言と不明な発信元はREJECTで停止しない。不明なmodeはSTOP_NOW。
- session・generationの不一致はDISCARD_STALEで停止しない。
- 不正な型・bool・負の値・必須ID欠落は生成時に拒否する。

## 受諾の入力契約

本policyは発信元の値だけで強制停止の可否を決める。友達の発言が受諾されたかどうかは本policyでは判定しない。受諾の判定（#843）は、受諾済みの提案を`PLAYER_ACCEPTED_SUGGESTION`として渡す責務を持つ。`FRIEND_UTTERANCE`は「未受諾」の意味で、受諾後は同じ指示を別の発信元で作り直す。

## 残件（本sliceでは未実装）

- cancel / replace（「やっぱ続けて」の取消と差し替え）
- profileの既定値（mode・fallback・deadline）
- boundary_type・Task・Conditionの解決（game・scene・presetから決める）
- Outcome Detection（#34）との接続
- GameSessionControllerとrun_controlへの配線、held inputのrelease保証
- ASK_USERの確認UIとJournal表示、ASK_USER判定を受けた呼出し側の新規行動の遮断
