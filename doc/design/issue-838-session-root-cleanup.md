# Issue #838: 終了済みSession rootの掃除

Spec-Status: DESIGN_NEEDED

Depends-On: #788（PR #835、PR #1053 の保持GC）
Decision-Gaps: 終了後Sessionの参照を保持するか（下記「未決事項」1・2）

Parent: #788。

## 目的

Session 終了後も `game_directory/session_artifacts/<session_id>/` に残る Artifact の root を、安全に回収できる仕組みを決める。本書は設計の確定までを扱い、実装は未決事項が決まってから行う。

## 賢者ミスクへの寄与

終了済み Session の Artifact を溜めたままにすると、ディスクを圧迫し、長時間運用の安定性（#787）を損なう。安全に回収できれば、学習や評価に使う Artifact の保存量を一定に保てる。回収の判断は参照（Journal と Experience）に基づくので、判断機の入力を壊さない。

## 現状調査

- Session の root は `_create_retention_adapter`（`src/ai_game_player/runtime/session_composition.py`）が決める。
  保存先は `game_directory/session_artifacts/<session_id>` である。
- Session ごとに分けているのは、他 Session の参照を snapshot に含められないためである。根拠は `doc/design/issue-788-runtime-retention-adapter.md` の決定 2 を参照する。
- 終了時は `RuntimeRetentionAdapter.close_session()`（`src/ai_game_player/runtime/retention_adapter.py`）が最終 GC を行う。ただし GC は root の中身を消すだけで、root ディレクトリ自体は残る。
- Journal には「Session が終わった」ことを示す event が無い（`src/ai_game_player/event_journal.py` を確認）。retention の `retention.gc/v1` event は残るが、Session の終了そのものを表さない。そのため、終了済みかどうかを Journal だけから判定できない。
- 既存の統合試験 `tests/test_runtime_retention_integration.py` は、close 後に `session_artifacts` の下へ root が1つ残ることを確かめている。あわせて、参照中の Artifact が残ることも確かめている。
- #788 の設計書は、終了済み root の掃除を「Session 外の maintenance tool で、後続 Issue として扱う」と決めている（同書の決定 2）。本 Issue はその後続である。

## 手順（案）

1. **終了マーカー**: `ManagedSessionRuntime.close()` が、最終 GC と Journal の flush が成功した後に、root 直下へ終了マーカーを1つ書く（原子的な書込み）。マーカーには session_id・終了時刻・最終 GC の結果の要約だけを入れる。
2. **掃除ツール**: `session_artifacts/` を列挙し、終了マーカーのある root だけを対象にする。マーカーの無い root（クラッシュ等で未終了の Session）には触らない。
3. **削除条件**: 対象 root の Artifact は、次の全てに当たらない時だけ削除する。
   - その Session の Journal が参照している（参照は保持する。未決事項 1 の結論で変わる）。
   - Experience の参照源（`experience_paths`）が参照している。
   - pin が残っている。
4. **安全検査**: 削除前に計画を作り、削除先を全件検査する。検査に1件でも失敗したら全体を中止する（`RetentionCollector` の既存の検査と同じ流儀）。
5. **後片付け**: 中身が空になった root だけ、索引とマーカーを含めて削除する。

## テスト（受入条件と対応）

| 受入条件 | 試験 |
|---|---|
| 終了マーカーのある root だけ掃除の対象になる | マーカー無し（未終了）の root が削除されないことを確かめる |
| 参照中の Artifact は削除されない | Journal 参照・Experience 参照・pin のそれぞれについて、参照が残ることを確かめる |
| 安全検査に失敗すると何も消えない | 検査失敗を注入し、root の内容が変わらないことを確かめる |
| 空の root だけ消える | 中身が残る root は残り、空の root だけが消えることを確かめる |
| 既存の close 試験が壊れない | `tests/test_runtime_retention_integration.py` が通る |

テストはネットワーク・GPU を使わず、一時ディレクトリで決定論的に行う。

## 完了条件

- 未決事項 1・2 の所有者の判断が記録されている。
- 判断に従って、上記の手順と試験が実装されている。
- 設計書と実装が一致している（実装後に本書を更新する）。

## 代替案と不採用理由

- **Session の終了直後に root を消す案**: 参照中の Artifact も消えてしまうおそれがあるため不採用。
  参照中の Artifact とは、Journal と Experience が使うものを指す。
- **Session root を Session 間で共有する**: #788 の決定 2 で、他 Session の参照を守れないため不採用。
- **マーカーを作らず、最終更新時刻で古い root を消す**: 未終了の Session を誤って消すおそれがあるため不採用。

## 未決事項（所有者の判断が必要）

1. **終了した Session の Journal が参照する Artifact を、いつまで残すか**。現在は Journal の参照をそのまま保持する設計で、そのため掃除しても Artifact は残り続ける。残す期間（TTL）を決めるか、参照の期限を終了時に切るかを決める必要がある。これは保持・削除の方針で、利用者の確認が要る。
2. **Experience の参照源が終了済み Session の Artifact を使い続けてよいか**。参照が残る限り削除できないため、1 と合わせて決める必要がある。

未決事項 1・2 が決まるまで、実装には進まない。決まったら、本書の「手順」と「テスト」を確定して実装する。

## 範囲外・残件

- Session root の暗号化や、Artifact の内容の検査は対象外。
- 未終了（クラッシュ後）の root の回収は、#840（Orphan Reconciliation）の範囲で扱う。
