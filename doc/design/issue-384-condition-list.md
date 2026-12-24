# Issue #384 Condition List Core: 終了・再起動ルールを versioned list として評価する

- Spec-Status: READY
- Depends-On: #145（GameSessionController。今回は接続しない）
- Decision-Gaps: 外部の曖昧画面判定（#385）の結果形式は本設計の `MatchResult` を契約とする。#385 側の実装で変わる場合は #385 で合わせる。
- Parent: #383（Session Completion Parent）。兄弟: #385 Fuzzy Screen Condition Matcher、#386 Transition Actions、#387 List Editor
- 最終確認日: 2026-12-24

## 要約

- 目的: 1つのSessionを終える・止める・作り直す条件を、順序付きの versioned list として読み込み、検証し、評価する純粋な Core を作る。
- 状態: 今回のスライスは core だけである。実入力（プロセス・窓・画面）の取得、アプリ再起動、Session への接続は範囲外（#386）。
- 実装: [条件listの型と読込](../../src/ai_game_player/condition_list_model.py)、[評価](../../src/ai_game_player/condition_list_evaluator.py)。
- 試験: [tests/test_condition_list.py](../../tests/test_condition_list.py)。
- 関連: [判断パイプライン](../判断パイプライン機能説明書.md)、[Session制御](../../src/ai_game_player/game_session.py)（接続は #386）。

## 目的と範囲

- Game / Application ごとの終了条件を、Session 制御側の if 文ではなく data で定義できるようにする。
- 「条件（when）」と「成立時の行動（then）」を分ける。
- deterministic な信号と外部の曖昧判定（matcher）の結果を、同じ契約で評価できるようにする。
- 優先順位、連続フレーム確認（persistence）、解除の確認（release）、冷却時間（cooldown）を一元管理する。

範囲外: 曖昧画面の認識本体（#385）、プロセス起動・再起動本体（#386）、GUI エディタ（#387）、SafetyGuard、ファイルの読み書き、ネットワーク送信。

## 入出力と schema version

入力（JSON 文字列。UTF-8 のバイト数で上限 65536 バイト。重複キーと深すぎる入れ子は拒否）:

```json
{
  "schema_version": 1,
  "rules": [
    {
      "rule_id": "login_screen",
      "display_name": "ログイン画面なら再起動",
      "enabled": true,
      "when": {"kind": "matcher", "matcher_id": "login_screen", "deterministic": false, "expect": true},
      "then": "RESTART_APP",
      "priority": 100,
      "min_confidence": 0.8,
      "persistence_frames": 3,
      "release_frames": 1,
      "cooldown_seconds": 60.0
    }
  ]
}
```

- top level: `schema_version`（必ず `1`）、`rules`（配列）。追加キーは拒否する。未知の version は読み込まない。
- rule 必須: `rule_id`、`when`、`then`。任意（既定値あり）: `display_name`（既定は `rule_id`）、`enabled`（既定 `true`）、`priority`（既定 `500`）、`min_confidence`、`persistence_frames`、`release_frames`、`cooldown_seconds`。
- `when.kind` と条件の値:
  - `process_exited`: 対象プロセスが終了した。
  - `window_lost`: 選択中の窓を失った。
  - `outcome_status`（`status`: 文字列）: 構造化された Outcome の状態が一致する。
  - `elapsed_at_least`（`seconds`: 0 以上の数）: 経過秒数以上。
  - `steps_at_least`（`steps`: 0 以上の整数）: Step 数以上。
  - `manual_completion`: 利用者の明示的な完了信号。
  - `matcher`（`matcher_id`、`deterministic`: bool、`expect`: bool 既定 `true`）: 外部 matcher の `matched` が `expect` と一致する。
- `then`（Action）: `COMPLETE`（目的達成として終了）、`STOP`（完了扱いにせず停止）、`RESTART_SESSION`（同じ対象で runtime を作り直す）、`RESTART_APP`（アプリを再起動して新 Session へ移る）。`COMPLETE` と `STOP` は別の値であり、混同しない。

出力: `ConditionDecision`（成立した行動 `action` と `rule_id`、判定の根拠 `evidence`）と、更新された `ConditionState`。Journal 用の値の辞書は `ConditionDecision.to_journal_event(now, frame_index)` が返す（クラスは作らない）。

## 上限

| 項目 | 上限 |
|---|---|
| 入力 JSON | UTF-8 で 65536 バイト（文字数ではなくバイト数で数える） |
| rule 数 | 64 |
| `rule_id` | 英小文字始まり、英小文字・数字・`_`、64 文字以内 |
| `display_name` | 80 文字以内 |
| `priority` | 0〜1000 の整数 |
| `persistence_frames` / `release_frames` | 1〜100 の整数 |
| `cooldown_seconds` | 0〜86400 の数 |
| `elapsed_at_least.seconds` | 0〜86400 の数 |
| `steps_at_least.steps` | 0〜1000000000 の整数 |
| `min_confidence` | 0〜1 の有限な数 |
| matcher の `evidence` | 200 文字以内（超えたら切り詰める） |

## fail-closed と fail-loud

- 読込（fail-loud）: 全 rule を検証し、問題を全部まとめて `ConditionListError` で返す。不正な rule を黙って無視しない。部分的な list を返さない。
- 不正の例: 未知の schema version、重複 `rule_id`、未知の `then` や `when.kind`、範囲外の値、必須キーの欠落、追加キー、重複キーの JSON、`matcher` の `persistence_frames` が 1 で `then` が `COMPLETE` または `RESTART_APP`（曖昧判定の一回だけの一致で終了させない）。
- 評価（fail-closed）: 信号が無い（`None`）、matcher の結果が無い、`matched` が `None`、`confidence` が有限でない、または 0〜1 の外、未知の条件種別。これらはすべて「不成立」として扱う。成立にしない。判定の理由（`reason`）を `evidence` に残す。
- deterministic の扱い: `deterministic: true` の matcher は、`matched` が `True` / `False` のとき confidence を 1.0 とみなす。`deterministic: false`（外部）は `min_confidence` と比べる。既定の `min_confidence` は外部 0.8、deterministic 1.0。既定の `persistence_frames` は外部 3、deterministic 1。外部 matcher の既定は3回で、`STOP` と `RESTART_SESSION` は `persistence_frames=1` も設定できる（一回の一致で採用）。`COMPLETE` と `RESTART_APP` は外部 matcher で最低2回が必須（1回の設定は読込時に拒否）。

## 手順（評価）

1. 有効な rule（`enabled: true`）を `(priority, 入力順の index)` で並べる。
2. 各 rule の条件を信号から判定し、成立と根拠を得る。
3. 成立が連続 `persistence_frames` 回に達し、冷却が終わっている（`now >= cooldown_until`）rule を発火させる。発火後は同じ rule を `fired` として記録し、解除（不成立が連続 `release_frames` 回）まで再発火させない。発火時に `cooldown_until = now + cooldown_seconds` を設定する。
4. 同じ frame で発火した rule の中から、並べ順で最初の rule の `then` を採用する（first match）。採用されなかった発火は、その frame で発火したものとして状態に残し、評価の結果（`evidence`）には含める。
5. 時刻（`now`）だけを引数で受け取る。`time` 系の関数は呼ばない。評価は新しい状態を返し、入力の状態を変更しない。
6. frame 番号は呼出し側が管理し、`to_journal_event(now, frame_index)` に渡す。`evaluate_condition_list` は同じ frame に対して1回だけ呼ぶ。同じ frame を複数回評価すると連続回数が重複して数えられるため、呼出し側がこの規則を守る。

## 受入条件と試験

| 受入条件 | 試験（`tests/test_condition_list.py`） |
|---|---|
| 複数条件を順序付き list として読み込み・検証できる | 正常な list が順序どおり読めること。`rule_id` 重複で拒否すること |
| 条件ごとに Action を指定できる | 4 つの `then` がそれぞれ正しく採用されること |
| deterministic と外部 matcher を同じ契約で評価できる | `MatchResult` を両方の経路で評価し、同じ結果型になること |
| confidence / persistence / hysteresis を扱える | 閾値未満で不成立、連続回数未満で不発火、解除前に再発火しないこと |
| 同時成立時の解決順が決定論的 | 優先度が同じ場合は入力順、違う場合は priority の小さい順で、入力の並びを変えても結果が変わらないこと |
| COMPLETE と STOP を区別できる | 同じ条件で `then` だけ変えると `action` が変わること |
| RESTART_SESSION / RESTART_APP を Policy 結果として返せる | 両方の `action` が `ConditionDecision` に入ること |
| match evidence / rule ID / action を Journal 用 event へ渡せる | `ConditionDecision.to_journal_event()` の辞書に `rule_id`、`action`、`judgements` の `evidence` が入ること |
| 上限の境界 | 各上限の境界値は通り、境界を 1 超えると拒否されること |
| fail-closed | 信号 `None`、`matched` `None`、NaN confidence、範囲外 confidence、未知の kind が不成立になること |
| 曖昧判定の既定 | 外部 matcher の一回だけの一致では `COMPLETE` / `RESTART_APP` が発火しないこと |

試験は実時間・ネットワーク・ファイル I/O に依存しない。`now` と frame 番号は試験が直接与える。巨大な整数・深い入れ子・UTF-8 のバイト上限・規則内の独立した問題の収集も試験する。

## 残件（今回の範囲外）

- 実入力（プロセス終了、窓喪失、Outcome、経過時間、Step 数）から `SessionSignals` を作る処理は #386 で行う。
- `ConditionDecision` を `GameSessionController` へ渡す接続は #386。
- 曖昧画面判定の `MatchResult` を作る処理は #385。
- Journal への実際の書き込みは未接続。`to_journal_event` が返す値の辞書だけを定義する。
- 実際のゲームでの動作は未確認。

## 賢者ミスクへの寄与

終了と再起動の判断を、利用者が読める data の条件として分けて書けるようにします。条件が判定できない時は成立にしないため、賢者ミスクが根拠のない画面で遊びを終えたり、アプリを再起動したりすることを防ぎます。判断の根拠を Journal へ残せるので、人間が後から遊びの区切りを確かめられます。
