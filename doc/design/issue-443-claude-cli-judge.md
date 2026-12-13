# Issue #443 判断機をOllamaからClaude haiku（low）へ切り替える設計

- Spec-Status: READY（設計の骨格）。実装は子Issueへ分けます。ログイン後に実測が必要な項目は、末尾の「未検証」に並べ、「実装着手の前提条件」を満たすまで、該当する子Issueには着手しません。
- Depends-On: #443、#568、#569、#879、#864、#866、#226、#806。各Issueの役割は、後の「現状調査」に書きます。
- Decision-Gaps: なし。接続方式は利用者の指示で確定しています。ログインは利用者の操作です。
- Parent: #443。

## 要約

- 目的: 開発タスクが大量に走って計算資源に余裕がないため、判断機（LLM）をローカルのOllamaではなく、Claude haiku（推論effort `low`）に担当させます。接続は、利用者が導入・ログイン済みのClaude CLI（`claude -p`）を、#443のExternal Agent Bridgeの上の薄いAdapterとして使います。
- 状態: 設計のみ。実装は未着手（最終確認日 2026-12-12）。
- 関連: [#864 MacroTrigger](issue-864-macro-trigger.md)、[#866 統合設計](issue-866-decision-architecture.md)、`src/ai_game_player/provider.py`、`src/ai_game_player/runtime/session_composition.py`

## 成果物

1. `ClaudeCliRegistration`: #568の登録契約へ載せる、Claude CLIの登録（transport_kind=`cli_exec`、auth_kind=`app_account`）。
2. `ClaudeCliRunner`: #569の安全なCLI起動部品の上で、`claude -p` を1回だけ起動し、構造化JSONを受け取る部品。
3. `ClaudeMacroWorker`: #879のMacroProvider契約を実装するworker。結果は行動ではなくStrategicPriorの元（固定スキーマ）として返す。
4. `ClaudeCandidateProvider`: 既存の `choose` / `assess_outcome` の呼出し口に合わせた薄い互換層。非同期で得た最新の有効な結果を返し、無ければ棄権する（同期でCLIを待たない）。
5. `session_composition` の `provider_factories` へ「Claude haiku low」を追加（Ollamaは残すが、既定にしない）。

## 現状調査（2026-12-12に確認）

- `src` に claude / anthropic の記述は無く、LLM経路は `OllamaProvider`（`provider.py`）だけです。`session_composition.py` の `provider_factories` に `"Ollama"` と `"ローカル規則"` が登録されています。
- 接続の設計は既にあります。
  - #443: 対象にClaude Code CLIを明記しています。
  - #568: 登録とPermissionの契約です。
  - #569: Bounded Structured CLI Runnerです。
  - #445: Codex CLIの参照実装です。
  - #879: MacroProviderの契約です。
  - #864・#866: 重い判断機は非同期で動かし、結果はpriorとして後から渡します。
  - Claude用は、Coreへ固有の仕様を入れず、この汎用契約の上のAdapterにします。
- 既存のOllamaは、1操作ごとの同期呼出しです。1回の呼出しは数秒から数十秒かかり得ます。そのままClaudeへ置き換えると、観測の有効期限（5秒）を超えて安全停止します（#795で確認した失敗と同じ形です）。したがって、置き換えは非同期のMacroProviderとして行います。

### 実測（この開発環境、Claude Code 2.1.341）

- デスクトップアプリのセッションの子プロセスから実行した `claude auth status` は、`loggedIn: false`、`authMethod: none` でした。Claude関連の環境変数を外して実行しても同じでした。一方で、`~/.claude/.credentials.json` は存在します（中身は読んでいません）。利用者の通常のターミナルでの結果は未確認です。
- `claude -p --model haiku --effort low ...` を実行すると、認証エラー（`OAuth session expired and could not be refreshed`）で失敗しました。起動から失敗までの経過は約21〜26秒でした。成功時の遅延は、ログインできていないため未検証です。
- 使えるオプションは、`claude --help` で確認しました。
  - 基本: `-p`、`--model`、`--effort`（low、medium、high、xhigh、max）。
  - 安全: `--tools ""`（組込みツールなし）、`--disable-slash-commands`、`--no-session-persistence`、`--strict-mcp-config`、`--max-budget-usd`。
  - 出力: `--output-format json`、`--json-schema`。
  - 設定: `--bare`、`--setting-sources`、`--system-prompt`。
- PowerShellからJSON Schemaを渡すとき、内側の `"` を `\"` にしないと `--json-schema is not valid JSON` で失敗しました。実装は引数配列で渡し、文字列の連結を避けます。

## 前提条件（利用者の操作が必要）

- 利用者の通常のターミナルで `claude auth status` が `loggedIn: true` になることが前提です。ならない場合は、利用者が `claude auth login` を実行します。認証情報の入力は、エージェントが代行しません。
- 通常のターミナルでは `loggedIn: true` なのに、アプリのセッションの子プロセスでは `false` になる場合は、原因（認証トークンの更新をアプリが管理している等）を調べます。Adapterの起動前検査は、Adapterを動かす実行環境で `claude auth status` の `loggedIn: true` を確認する内容にします。
- APIキー（`ANTHROPIC_API_KEY`）による従量課金の経路は採用しません（課金・秘密の保管が生じるため）。

## 入出力

### 起動形式（確定案）

```text
claude -p
  --model haiku
  --effort low
  --tools ""                    # 組込みツールを持たせない（編集・shell・読取なし）
  --disable-slash-commands
  --no-session-persistence      # 会話を保存しない
  --strict-mcp-config           # MCPを読み込まない
  --output-format json
  --json-schema <固定スキーマ>
  <プロンプト（stdinまたは引数）>
```

- 作業ディレクトリは、実行ごとに空の専用ディレクトリ（`E:/program_files/soft/claude/tmp` 配下）にします。`CLAUDE.md` の自動探索で、プロジェクトの指示が混ざらないようにするためです。
- 環境変数は許可リスト方式で渡します。許可するのは、`PATH`、`SystemRoot`、`USERPROFILE`、`APPDATA`、`LOCALAPPDATA`、`TEMP`、`TMP` だけです（`TEMP` と `TMP` は専用の作業ディレクトリを指します）。`CLAUDE_CODE_USER_EMAIL` など個人識別情報を含む変数は、プロンプトへ入れず、子プロセスの入出力にも出しません。
- `--bare` は、hookとCLAUDE.mdの探索を省けます。ただし認証の扱いは通常と異なる可能性があるため、ログイン後に実測して採否を決めます（未検証）。

### 入力（プロンプトの中身）

- 画面の画像は、v1では送りません。送るのは、整理済みのDecisionContext要約（state class、候補の意味カテゴリ、現在のGoal参照、直近の結果の要約）と、呼出し理由（#864のTrigger）だけです。
- 送信前の処理は、次の順に行います。
  1. privacy区分（#226・#806）で許可されたdata classだけを残します。許可外の項目は、この時点で捨てます。
  2. 残した項目を、決定的な規則（LLMを使わない）で要約します。要約の入力は手順1の結果だけで、元の許可外の項目は渡しません。
  3. 全体の文字数が上限（初期値 4000文字）を超えたら、優先度の低い項目から切り捨てます。
  4. 送信直前に、メールアドレス形式・環境変数の値が含まれないことを検査します。含まれていれば、呼出しを中止して失敗として記録します。

### 出力（固定スキーマ）

```json
{
  "type": "object",
  "properties": {
    "preferred_categories": {"type": "array", "items": {"type": "string"}},
    "avoid_categories": {"type": "array", "items": {"type": "string"}},
    "goal_ref": {"type": "string"},
    "reason": {"type": "string"}
  },
  "required": ["preferred_categories", "avoid_categories", "goal_ref", "reason"],
  "additionalProperties": false
}
```

- 具体的な操作ID・座標は返させません。`PriorCompiler`（LLMを使わない）が、次の規則で検証します。1つでも満たさない応答は、priorを作らず失敗として扱います。
  - `preferred_categories` と `avoid_categories` は、各最大8件で、現在の候補が持つ意味カテゴリのどれかと一致します。候補外のカテゴリは捨て、残りが0件なら失敗です。
  - 2つの配列に同じカテゴリが入っていれば、矛盾として失敗です。両方が空なら、priorを作りません。
  - 重複する要素は1つにまとめます。
  - `goal_ref` は、現在のGoal権限が持つ有効なGoalの参照と一致します。存在しない・失効している場合は失敗です。
  - `reason` は最大500文字で、記録用です。priorの重みには使いません。
- `claude -p --output-format json` の結果は、`result`・`is_error`・`total_cost_usd`・`usage` を含みます。`is_error: true`、スキーマ違反、解析不能は、すべて失敗として扱います。

## 手順（処理の流れ）

```mermaid
sequenceDiagram
    participant M as ミクロ層（同期）
    participant T as MacroTrigger（決定的）
    participant Q as Background Queue（#162）
    participant W as ClaudeMacroWorker
    participant C as claude -p（haiku low）
    M->>M: priorが有効ならそれを使う、無ければBaseline
    T->>Q: 理由つきで依頼（同時1件、request_id）
    Q->>W: 依頼（deadline・世代つき）
    W->>C: 構造化プロンプト（ツールなし）
    C-->>W: JSON結果
    W->>Q: PriorCompilerで検証後のprior
    Q-->>M: 世代・TTL・state classが一致する間だけ有効
```

1. ミクロ層は、Claudeを待たずに進みます。有効なpriorがあればそれを使い、なければBaselineで続けます。
2. MacroTriggerが成立した時だけ、呼出しを依頼します（時間では呼びません）。同時に1件までで、不応期と回数上限があります。
3. Workerは、起動前検査（ログイン済みか）を行い、`claude -p` を1回だけ起動します。timeoutとcancelでは子プロセスを必ず終了し、孤児プロセスを残しません（#569）。
4. 結果は `PriorCompiler` で検証し、`request_id`・episode世代・state class・`goal_ref`・TTLが一致する間だけ有効にします。
5. Claude側の失敗はすべて、Baselineへ降格します。停止はしません。

### 失敗時の動作

| 状況 | 動作 |
|---|---|
| 未ログイン・認証期限切れ | 呼出しを行わず、`claude_not_authenticated` として記録。Baselineで継続。利用者へ `claude auth login` が必要と通知 |
| timeout・非0終了・`is_error` | 失敗を記録し、同じ理由での再呼出しは新しいTrigger成立まで行わない |
| スキーマ違反・解析不能 | priorを作らず失敗として記録。即時の再呼出しなし |
| 利用枠の上限・レート制限 | 理由を記録し、不応期を延ばす。連続再試行・課金経路への切替なし |
| Admission（#425）が不承認 | 呼出しを行わない。ミクロ層だけで継続 |

### 時間・通知・遅着の規則

- timeoutの初期値は60秒です。到達したら子プロセスを終了し、失敗として扱います。成功時の遅延をログイン後に実測してから、値を見直します。
- 回数上限と不応期の初期値は、1時間あたり12回、直前の呼出しから最低60秒です。実測後に見直します。
- 未ログインの通知は、状態が変わるまで1回だけ出します。同じ状態の間は繰り返しません。ログイン後に `loggedIn: true` を確認したら、通知を解除します。
- timeoutやcancelの後に届いた応答は、`request_id` が拒否リストにあるため採用しません。Queue上のrequestは、完了・失敗・破棄のどれでも、Workerの状態と合わせて閉じます（#162・#569の契約に従います）。

## フォールバック候補: BazaarLink（接続できる形だけを用意する）

Claude CLIが使えない時（未ログイン、利用枠の上限）の代替として、BazaarLinkを候補に加えます。利用者は課金したくないため、**手元では使いません**。接続の口だけを用意し、既定は無効です。

調査はCodex CLI（gpt-6-luna、2026-12-12）に依頼しました。紹介された投稿（X）の本文は取得できなかったため、投稿固有の主張は確認できていません。公式の資料（[API仕様](https://bazaarlink.ai/en/docs/api)、[モデル・無料枠](https://bazaarlink.ai/en/docs)、[モデル一覧・料金](https://bazaarlink.ai/en/docs/models-api)、[利用規約](https://bazaarlink.ai/en/terms)）から、次の点が分かりました。いずれも未検証の要約で、実装時に原文で確認します。

- 複数社のモデルを1つのAPIで呼べるサービスです。Chat CompletionsはOpenAI互換です。
- 選択制の無料モデルには、毎分と1日の回数上限があります。上限後に有料へ切り替わる場合があります。
- 入力は上流のモデル提供者へ送られます。成功した通常のリクエストは保存しないとされていますが、失敗時や安全確認では入力を保持する場合があります。

接続の条件は次のとおりです。

1. 既定は無効です。利用者が明示的に有効にするまで呼出ししません。
2. 無料枠のモデルだけを使います。有料モデルへの切替と、課金が発生する設定は、使いません。上限に近い、または超えた場合は、呼出しせずに降格します。
3. APIキーは、設定ファイル・ログ・Gitへ書きません。秘密の保管場所から読み、無い時は無効のままにします。
4. 送信するのはClaude CLIと同じ要約だけで、画像・個人識別情報は含めません。上流提供者に入力が渡ることを、privacy区分（#226）へ登録し、同意（opt-in）が無ければ呼出ししません。
5. 契約は#568の登録（transport_kind=`local_http` または `provider_api`）に載せ、Coreへ固有の仕様を入れません。

## 実装着手の前提条件

次を満たすまで、子Issueの3以降（Worker・組込み）には着手しません。1と2は、前提条件の確認と並行して進められます。

1. 利用者が `claude auth login` を済ませ、`claude auth status` が `loggedIn: true` になっている。**確認済み（2026-12-13）**: アプリのセッションの子プロセスでも `loggedIn: true` でした。
2. ログイン済みの環境で、`claude -p` の成功応答（構造化結果のフィールド名、`usage`、遅延）を1回確認し、本書の「出力」を確定する。**確認済み（2026-12-13）**: 結果は `structured_output` に入り、遅延は約23秒（`duration_ms` 約10秒）、キャッシュ作成の入力は約34,000トークンです。詳細は [issue-1005-claude-cli-registration.md](issue-1005-claude-cli-registration.md) の「実機での確認結果」です。
3. Windowsでの実行ファイル解決と、timeout・cancel時の子プロセス終了を、fake CLIと実機で確認する。

## 代替案と不採用理由

| 案 | 不採用の理由 |
|---|---|
| Anthropic APIを直接呼ぶ | 従量課金とAPIキー保管が生じる。利用者は、導入・ログイン済みのCLIを使う方針（#443） |
| 同期の1操作ごとに `claude -p` を呼ぶ | 起動だけで数十秒かかり得る（失敗時の実測で21〜26秒）。観測の期限（5秒）を超える |
| Ollamaを使い続ける | 開発タスクで計算資源に余裕がない（利用者の指示） |
| CLIを常駐させる（stream-json入力） | 有望だが、v1の範囲外。起動遅延がログイン後の実測で問題になった場合に、別Issueで評価する |
| Agent SDKをPythonから使う | SDKは同じログイン・課金経路を使う可能性があり、依存が増える。CLIの方が登録契約（#568）に合う |

## privacy・使用量・安全

- 画面の画像・OCR全文・利用者の非公開データは、v1では送りません。送信するdata classは、`privacy_data_inventory` へ「Claude CLI（Anthropic）へ送る要約」として登録します。#226の同意（opt-in）が無い時は呼出ししません。メールアドレス・氏名・アカウントIDは入力へ入れません。
- Claudeの利用枠は、他の開発作業と共有されます。呼出しはTrigger成立時だけに限り、1時間あたりの回数上限と不応期を持ちます（数値は実測で決める）。枠を使い切った場合は、降格して続けます。
- 安全: `--tools ""` でツールを持たせず、結果は行動ではなくpriorとして扱います。Safetyと実操作は、どの結果よりも優先します。

## テスト

実際のClaudeを呼ばない決定的なテストを基本にします。

1. 起動形式: Runnerの引数配列は、上の確定案と一致する（`--tools ""`、`--json-schema`、`--no-session-persistence` を含む）。
2. fake CLI（stdin/stdout JSONのサブプロセス）: 正常、`is_error: true`、不正JSON、timeout、cancelで、子プロセスが確実に止まり、孤児が残らない。
3. 環境変数: 許可リスト以外（個人識別情報を含む変数）が子プロセスへ渡らない。
4. 未ログイン検査: `loggedIn: false` のとき、呼出しせずBaselineへ降格する。
5. PriorCompiler: 候補外のカテゴリ・過大な入力・スキーマ違反を拒否する。
6. 世代・TTL: 応答が遅れて届いても、`request_id` が不一致なら採用しない。
7. 手数に依らない: 呼出しが同期経路のstepの遅延に加わらない（待たないこと）を、呼出し回数と待ち時間の計測で確認する。
8. 実機（任意・手動）: ログイン済みの環境で、実際に `claude -p` を1回呼び、遅延・`usage`・結果の形を記録する（CIでは行わない）。

## 実装の分割（子Issue案）

| 順 | 内容 | 依存 |
|---|---|---|
| 1 | `ClaudeCliRegistration` と起動前検査（ログイン確認） | #568 |
| 2 | `ClaudeCliRunner`（引数配列、環境変数の許可リスト、timeout/cancel/孤児なし） | #569 |
| 3 | `ClaudeMacroWorker` と固定スキーマ、`PriorCompiler` への接続 | #879 |
| 4 | `session_composition` の `provider_factories` へ追加、設定画面の選択肢 | 1〜3 |
| 5 | 実機の計測（ログイン後）と、常駐CLIの要否の評価 | 利用者のログイン |

## 範囲外・残件

- 画面画像（VLM）の送信、常駐CLI、Claude以外のCLI（Codexは#445）。
- 非同期結果を使う側（MacroTrigger、StrategicPrior、Background Queue）の実装は、#864・#879・#162の各Issueで進めます。

## 未検証（ログイン後に確認する項目）

- 成功時の1回あたりの遅延（起動を含む）、`--bare` との認証の相性、`--effort low` での応答品質。
- `--output-format json` と `--json-schema` を併用したときの、構造化結果が入るフィールド名。
- Windowsでの `claude` 実行ファイルの解決（`claude.exe` / `.cmd`）と、子プロセスの終了処理。
- 同時に複数の `claude -p` を起動したときの利用枠への影響（v1は同時1件で回避する）。

## 賢者ミスクへの寄与

賢者ミスクは、ローカル資源を使い切らずに、状況の解釈や方針の選び直しという重い判断をClaude haikuへ任せられます。画面ごとの判断は、待たずに進むミクロ層が続けます。そのため思考が遅くても動きは止まらず、人間に近い「考えながら動く」振る舞いに近づきます。
