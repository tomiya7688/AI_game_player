# Issue #1005 Claude CLI の登録値とログイン事前確認

- Spec-Status: READY
- Depends-On: #568（登録契約。マージ済み）、#569（起動部品。マージ済み）。
- Decision-Gaps: なし。ログイン済みの実機確認だけは利用者の操作待ちで、CIでは行いません。
- Parent: #443。判断機の全体設計は [issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md) です。

## 要約

- 目的: Claude CLI（haiku・effort low）を、#568 の登録契約に載せる登録値と、ログイン確認（precheck）を作ります。
- 状態: 設計済み。実装は同じPRで行います（最終確認日 2026-12-13）。
- 範囲: 登録値を作る関数、実行ファイルの解決、`claude auth status` の確認と結果の登録、未ログイン通知の「1回だけ」の規則です。
- 範囲外: `claude -p` で判断を呼ぶWorker（#879）、同意の保存と画面（#226）、BazaarLink、実機でのログイン確認です。

## 成果物

1. `src/ai_game_player/claude_cli_registration.py`: 登録値の組立て、実行ファイルの解決、precheck、未ログイン通知の状態。
2. `tests/test_claude_cli_registration.py`: fake CLIだけを使う試験。実在の `claude` とログインは使いません。
3. 本書の「実機で確認する項目」: ログイン後に利用者の環境で確かめる手順。

## 入出力

### 登録値（`build_claude_cli_registration`）

| 項目 | 値 |
|---|---|
| `registration_id` | `claude_cli_haiku_low` |
| `transport_kind` | `cli_exec` |
| `executable` | 引数で受けた絶対パス（解決は `resolve_claude_executable`） |
| `auth_kind` | `app_account`（CLIの利用者ログインに任せる。キー参照は使わない） |
| `capabilities` | `judge` |
| `modalities` | `text`、`json`（画像は送らない） |
| `argv_template` | 下記の固定引数 |
| `env_allowlist` | `PATH`、`SystemRoot`、`USERPROFILE`、`APPDATA`、`LOCALAPPDATA`、`TEMP`、`TMP` |
| `permission` | `read_only=True`、`side_effects=none`、`session_policy=ephemeral`、`max_concurrency=1`、`max_calls_per_hour=12`、`timeout_s=60` |
| `permission.data_classes` | 引数で受ける（既定 `("decision_context_summary",)`）。画像区分は拒否します |
| `provenance` | `user_installed` |

固定引数（`argv_template`）は、次の順です。登録時に固定し、依頼の値は展開しません。

```text
-p --model haiku --effort low --tools= --disable-slash-commands
--no-session-persistence --strict-mcp-config --output-format json
--json-schema <固定スキーマのJSON文字列>
```

- 登録契約（#568）と起動部品（#569）は空文字列の引数を拒否します。このため `--tools` の空は、`=` つきの1要素 `--tools=` で表します。実在の `claude` で、`--tools=` と `--tools ""` はどちらもツールなしになることを確認しました（2026-12-13、下の「実機での確認結果」）。
- JSON Schema は [issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md) の「出力」と同一で、定数 `CLAUDE_JUDGE_SCHEMA` として持ちます。文字列は `json.dumps(..., separators=(",", ":"), ensure_ascii=True)` で作り、引数配列の1要素として渡します（連結しません）。
- `data_classes` に `image`・`screenshot`・`screen_capture` を含む値を渡したら `ValueError` にします。Claude CLI へ画像は送らない方針だからです。
- 環境変数名は #569 の `is_secret_name` で拒否されない名前だけです。`CLAUDE_CODE_USER_EMAIL` や `ANTHROPIC_*` は許可リストに入れません。

### 実行ファイルの解決（`resolve_claude_executable`）

- 引数: `which`（既定 `shutil.which`。注入可能）、`names`（既定 `("claude.exe", "claude")`）。
- 戻り値: 実在する通常ファイルの絶対パス（`str`）。見つからなければ `None`。
- 規則: 相対パスが返ったら `Path.resolve()` で絶対化し、`is_file()` を確認します。見つからなくても例外にしません。

### precheck（`ClaudeAuthChecker.check`）

起動形式は `<executable> auth status` です。標準出力はJSONとして受けます。#569 の `ExternalAgentRunner` を、固定の `RunnerPolicy` で1回だけ呼びます。

| 項目 | 規則 |
|---|---|
| 引数 | `registry`、`registration_id`、`runner`（注入）、`now_ms`、`workdir`（空の専用ディレクトリ）。任意で `timeout_s`（既定20秒）を渡せます。`status_argv`（既定 `("auth", "status")`）は、`allow_custom_status_argv=True` を明示した時だけ既定と異なる値にできます（試験でfake CLIへ差し替えるため。本番では使いません） |
| 起動 | `RunnerPolicy(argv=(executable, *status_argv), cwd=workdir, env_allowlist=登録と同じ, timeout_s=20)` |
| 成功の判定 | 起動が `status=ok` で、標準出力JSONの `loggedIn` が `True`（真偽値そのもの）の時だけ |
| 記録 | `registry.record_precheck(id, ok, now_ms, detail, revision=開始時の世代)`。世代が変わっていたら記録しません |
| `detail` | 固定コードだけ。`ok`、`claude_not_authenticated`、`claude_precheck_failed` のどれか |
| 戻り値 | `ClaudeAuthResult(status, recorded, notify)` |

- `status` は `logged_in`、`not_authenticated`、`failed`（timeout、非0終了、不正JSON、実行ファイル無し）の3値です。
- **個人情報を残さない**: `claude auth status` の出力は、アカウント名やメールアドレスを含み得ます。
  - 標準出力と標準エラーの本文は、記録・`detail`・ログのどれにも入れません。
  - 読むのは `loggedIn` の真偽だけです。
- 例外にしません。Runnerが `ValueError` を投げる場合（実行ファイルが消えた等）も、`failed` を返し、`record_precheck` に `ok=False` を記録します。
- `loggedIn` が `False`、または真偽値でない（欠落・文字列）場合は `not_authenticated` ではなく、真偽値の `False` だけを `not_authenticated` とします。それ以外の不正な形は `failed` です。

- 登録簿に登録の取得口が無いため、実行ファイルと環境変数名は登録簿の内部辞書から読みます（#568のファイルは変更しません）。

### 未ログイン通知（`ClaudeAuthChecker` の状態）

- 状態は `unknown`、`logged_in`、`not_authenticated`、`failed` です。初期は `unknown` です。
- 「1回だけ」の範囲は、`ClaudeAuthChecker` のインスタンスが存続している間です。プロセスの再起動やインスタンスの再生成をまたぐ抑止は、v1では行いません（通知の保存は #879 の範囲）。
- `notify` は、状態が `not_authenticated` へ**変わった時だけ** `True` です。同じ状態が続く間は `False` です。
- `logged_in` を確認したら通知を解除します（次に `not_authenticated` になれば、再び1回だけ通知します）。
- `failed` では通知しません。環境の一時的な不調と、未ログインを区別するためです。

## 手順

```mermaid
sequenceDiagram
    participant W as 呼び出し側（#879のWorker）
    participant K as ClaudeAuthChecker
    participant R as ExternalAgentRunner
    participant G as ExternalAgentRegistry
    W->>K: check(now_ms)
    K->>G: registration_revision(id)
    K->>R: run(auth status、timeout 20秒)
    R-->>K: RunnerResult
    K->>K: loggedIn の真偽だけを読む
    K->>G: record_precheck(id, ok, detail固定コード, revision)
    K-->>W: ClaudeAuthResult(status, recorded, notify)
```

1. 呼び出し側（後続の #879）が、判断の呼出しの前に `check` を呼びます。有効な事前確認が残っている間は、呼ばなくても構いません。有効とみなす長さは、登録簿の `precheck_ttl_ms`（既定10分）です。期限が切れたら `admit` が `precheck_stale` で拒否します。
2. `check` は世代を控え、`auth status` を1回だけ起動し、結果を登録簿へ記録します。
3. 呼出しの許可は、これまでどおり `admit` が決めます。precheck が無い・古い・`ok=False` なら `admit` が拒否します。
4. 失敗は降格です。`admit` が拒否したら、呼び出し側は Baseline で続けます（停止しません）。

## テスト

実際の `claude` を呼ばない、決定的な試験です。

1. 登録値: `build_claude_cli_registration` の結果が `ExternalAgentRegistry.register` を通る。
   `argv_template` は上の固定引数と一致する（`--tools=` は1要素、`--json-schema` の次はスキーマのJSON）。
2. スキーマ: 引数のJSONが `CLAUDE_JUDGE_SCHEMA` と同じ内容へ戻せる。
3. 環境変数: `CLAUDE_CODE_USER_EMAIL`・`ANTHROPIC_API_KEY` を許可リストへ入れようとすると `ValueError`。既定の許可リストにも含まれない。
4. 画像区分: `data_classes` に画像区分を渡すと `ValueError`。
5. 実行ファイルの解決: `which` を注入し、見つかる・見つからない・相対パス・存在しないパスの各場合で、絶対パスまたは `None`。
6. precheck 成功: fake CLI（`{"loggedIn": true}` を出力）で `logged_in`、`record_precheck` が `ok=True`、`admit` が許可（他の条件を満たす時）。
7. 未ログイン: `{"loggedIn": false}` で `not_authenticated`、`admit` が `precheck_unconfirmed` 系で拒否。
8. 失敗: 非0終了・不正JSON・timeout・`loggedIn` 欠落・文字列の `"true"` で `failed`、`record_precheck` は `ok=False`。
9. 個人情報: fake CLI が出力にメールアドレス様の文字列を含めても、`ClaudeAuthResult`、`detail`、登録簿の保持値にその文字列が残らない。
10. 通知: `not_authenticated` が2回続いても `notify` は1回目だけ。`logged_in` を挟むと再び1回出る。`failed` では出ない。
11. 世代: 確認中に `unregister` → 再登録された場合、`recorded=False`（新しい登録に古い結果を付けない）。
12. 例外にしない: Runner が `ValueError` を投げても、`check` は例外を出さず `failed` を返す。

## 実機で確認する項目（利用者のログイン後・手動・CI対象外）

1. 利用者の通常のターミナルで `claude auth status` が `loggedIn: true` になること。
2. アプリのセッションの子プロセスでも `loggedIn: true` になること（2026-12-13 に確認済み）。ならない場合は、原因（トークンの更新をアプリが管理している等）を調べます。
3. `ClaudeAuthChecker` を実在の `claude` で1回呼び、`logged_in` になること、遅延（ms）を記録すること。

## 実機での確認結果（2026-12-13）

アプリのセッションの子プロセスから、ログイン済みの実在の `claude`（2.1.341）を使って確かめました。個人情報は読まず、記録していません。

| 項目 | 結果 |
|---|---|
| `claude auth status` | 終了コード 0、`loggedIn: true`。出力のJSONには、アカウント名・メールアドレス・組織名を含む項目があるため、`loggedIn` の真偽だけを読む設計が必要です |
| `claude -p`（haiku・effort low・固定スキーマ） | 終了コード 0、`is_error: false`。標準出力のJSONの `structured_output` に、スキーマどおりの結果が入ります。`result` にも文字列が入ります |
| 遅延 | 壁時間 約23秒、`duration_ms` 約10秒（起動に約13秒）。同期の1手ごとの呼出しには使えません。非同期の設計が正しいことの裏付けです |
| 使用量 | 入力のうちキャッシュ作成が約34,000トークン、出力約140トークン、`total_cost_usd` 約0.0069。CLI自体のシステム文脈が大きいため、呼出し回数の上限が重要です |
| ツール無効 | `--tools=` と `--tools ""` のどちらでも、Bashの実行を頼んでも実行されず（`NOTOOL`、`permission_denials` 0件）、同等でした |
| 標準入力 | 標準入力が無いと、3秒待つ警告が標準エラーに出ます。起動部品は標準入力を明示して渡す（または閉じる）ことで避けます |

- ログインの前提は満たされていました。通常のターミナルとアプリの子プロセスの差は、この確認では見えませんでした。
- 1回あたり約23秒の遅延と約34,000トークンの入力は、#879 の呼出し間隔と回数上限の根拠にします。`--bare` や `--system-prompt` で文脈を減らせるかは、別の実測で決めます（未実施）。

## 完了条件

- [x] 登録値が #568 の `register` を通り、固定引数が [issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md) の起動形式と一致する。
- [x] 環境変数の許可リストに秘密名・個人識別情報の名前が入らない。
- [x] precheck が `loggedIn` の真偽だけを読み、標準出力の本文を残さない。
- [x] 未ログイン通知が状態変化の時だけ1回出る。
- [x] 試験・`ruff`・`generate_docs.py --check`・日本語コメント検査・`Check-Docs` が通る。

## 現状調査

- `external_agent_registration.py`（#568）には、次が既にあります。この部品は、それらへ載せる値を作るだけです。
  - `ExternalAgentRegistration`
  - `record_precheck(..., revision)` と `registration_revision`
  - `admit`
- `external_agent_runner.py`（#569）: `RunnerPolicy` と `ExternalAgentRunner.run` が既にあります。`is_secret_name` を公開しています。
- `src` に claude / anthropic の記述はありません（Ollama のみ）。今回が最初の接続部品です。

## 代替案と不採用理由

| 案 | 不採用の理由 |
|---|---|
| `claude -p` を試しに呼んでログインを確かめる | 利用枠を使い、遅い（失敗時で21〜26秒）。`auth status` は呼出しではなく状態の確認で足りる |
| 標準出力の本文を `detail` へ残して診断に使う | アカウント名やメールアドレスが残り得る。固定コードだけにする |
| 環境変数を丸ごと渡す | `CLAUDE_CODE_USER_EMAIL` などが子プロセスへ渡る。許可リスト方式を維持する |
| `failed` でも未ログインとして通知する | 一時的な不調で利用者に `claude auth login` を促してしまう。区別する |

## 範囲外・残件

- `claude -p` の呼出しとWorker、PriorCompiler への配線: #879。
- 同意の保存・画面、`decision_context_summary` の privacy 区分の登録: #226、#806。
- BazaarLink の接続: 別Issue（既定無効、課金なし）。
- 実機の遅延・`usage` の記録と、`--bare` の採否: ログイン後。

## 賢者ミスクへの寄与

- 賢者ミスク（自分でGoalを選んで遊ぶ独立したプレイヤー）が、重い判断を安全に外部のClaudeへ任せるための入口です。この部品により、Claudeが使える状態かを、利用枠を使わずに確かめられます。
- 未ログインや不調の時は、判断を呼ばずに Baseline へ降格します。賢者ミスクのミクロ層は、Claudeを待たずに進み続けます。
- 利用者のメールアドレスなどの個人情報は、記録にも外部への送信にも出しません。
