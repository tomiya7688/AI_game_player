# Issue #569 External Agent CLI Runner（安全なCLI起動部品）

- Spec-Status: READY
- Depends-On: #443（親）。#568（登録契約）には依存しません。この部品は、登録契約が決める値を、引数として受け取るだけです。
- Decision-Gaps: なし。
- Parent: #443。使い手は [issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md)（Claude haiku判断機）と #445（Codex CLI）です。

## 要約

- 目的: 外部のCLI（Claude CLI、Codex CLIなど）を1回だけ安全に起動し、JSONの結果を受け取る部品を作ります。外部CLIは、遅い、固まる、出力が巨大、孫を残すなどの失敗を起こします。この部品が、それらを止めて必ず後始末をします。
- 状態: 設計済み。実装は、この設計書と同じPRで行います（最終確認日 2026-12-12）。
- 範囲: プロセスの起動・制限・停止と、標準出力のJSON検査までです。Reasoner/Decisionへの接続（Router）と、登録契約（#568）は含みません。
- 関連: `src/ai_game_player/spd_host_process.py`（POSIXのグループ停止の先行実装）、`src/ai_game_player/bounded_planner.py`（Windowsの起動フラグの先行実装）

## 成果物

1. `src/ai_game_player/external_agent_runner.py`: `RunnerPolicy`、`RunnerRequest`、`RunnerResult`、`ExternalAgentRunner`。
2. `tests/test_external_agent_runner.py`: fake CLI（Pythonスクリプト）を使った試験。ログインや実在のCLIを使いません。
3. 計測の記録: fakeの起動1回あたりの時間（p50・p95）を、この設計書の「計測」へ書きます。

## 入出力

### RunnerPolicy（呼び出し側が決める制限。不変）

| 項目 | 型 | 規則 |
|---|---|---|
| `argv` | `tuple[str, ...]` | 1個目は実行ファイルの絶対パスで、実在するファイルであること。シェルを経由しません（`shell=False`固定）。空文字を含む場合は `ValueError` |
| `cwd` | `Path` | 実在するディレクトリ。呼び出し側が、この呼出し専用の空ディレクトリを渡します |
| `env_allowlist` | `tuple[str, ...]` | 子プロセスへ渡す環境変数の名前。値は、起動時に `os.environ` から読みます。秘密に当たる名前（下記）が入っていたら `ValueError` |
| `timeout_s` | `float` | 0より大きく600以下 |
| `grace_s` | `float` | 停止要求から強制終了までの猶予。既定0.5。0以上5以下 |
| `max_stdin_bytes` | `int` | 既定65536 |
| `max_stdout_bytes` | `int` | 既定262144 |
| `max_stderr_bytes` | `int` | 既定16384。超えた分は捨てます（停止はしません） |

秘密に当たる名前は、大文字小文字を区別せず、`KEY`・`TOKEN`・`SECRET`・`PASSWORD`・`EMAIL`・`CREDENTIAL`・`ANTHROPIC_`・`OPENAI_` のどれかを含むものです。許可リストに入っていても拒否します（利用者の個人情報と認証情報を、子プロセスへ渡さないためです）。

### RunnerRequest

| 項目 | 型 | 規則 |
|---|---|---|
| `request_id` | `str` | 1〜64文字の英数字・`-`・`_`。結果に、そのまま戻します |
| `stdin_payload` | `str` | UTF-8で `max_stdin_bytes` 以下。空でも構いません |
| `validator` | `Callable[[object], str \| None]` または `None` | 標準出力のJSONを受け取り、不正ならエラーコードの文字列を返します。`None` は、JSONのオブジェクトであれば通します |

### RunnerResult（不変。例外では失敗を返しません）

| 項目 | 内容 |
|---|---|
| `request_id` | 要求のまま |
| `status` | `ok` / `timeout` / `cancelled` / `nonzero_exit` / `invalid_output` / `output_too_large` / `stdin_too_large` / `spawn_failed` |
| `exit_code` | 終了コード。起動できなかった・強制終了した場合は `None` |
| `value` | `status=ok` のときだけ、検査を通したJSONのオブジェクト |
| `error_code` | `validator` が返したコード、または状態ごとの固定コード。`ok` では `None` |
| `stdout_excerpt` | 標準出力の先頭2000文字まで。失敗時の診断用 |
| `stderr_excerpt` | 標準エラーの先頭2000文字まで。失敗時の診断用 |
| `elapsed_ms` | 起動から結果までの時間（ミリ秒） |
| `cleanup` | `clean`（子孫が残っていない）/ `killed`（強制終了して消えた）/ `failed`（消えたと確認できない） |

## 手順

```mermaid
flowchart TD
    A[run呼出し] --> B{policyと要求の検査}
    B -- 不正 --> X1[stdin_too_large または ValueError]
    B -- 正常 --> C[環境変数を許可リストだけで組み立てる]
    C --> D[プロセスをグループ/Jobで起動]
    D -- 起動失敗 --> X2[spawn_failed]
    D --> E[stdinへ書き込んで閉じる]
    E --> F[stdout/stderrを上限付きで読む]
    F --> G{終了・期限・取消・上限超過}
    G -- 正常終了 --> H[JSON検査]
    G -- 期限 --> X3[timeout]
    G -- 取消 --> X4[cancelled]
    G -- 上限超過 --> X5[output_too_large]
    H --> R[ok または invalid_output / nonzero_exit]
    X3 --> K[グループ全体を停止]
    X4 --> K
    X5 --> K
    R --> K
    X2 --> K
    K --> L[子孫の残りを確認して cleanup を決める]
```

1. **検査**: `stdin_payload` が上限を超える場合は、起動せずに `stdin_too_large` を返します。`RunnerPolicy` の不正は、構築時に `ValueError` です。
2. **環境変数**: 許可リストの名前だけを、`os.environ` から値つきで子へ渡します。存在しない名前は渡しません。`PATH` などを子に渡すかは、呼び出し側が許可リストで決めます（既定の許可リストはありません）。
3. **起動**: 標準入力・出力・エラーはパイプにします。`shell=False` です。
   - Windows: `CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP` で起動し、起動直後に子をJob Object（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）へ入れます。Job Objectを閉じると、子孫がすべて終了します。作成には `ctypes` の `kernel32` を使います。
   - POSIX: `start_new_session=True` で起動し、停止にはプロセスグループへのシグナルを使います（`spd_host_process.stop_process_group` を再利用します）。
4. **入出力**: 標準入力への書き込みと、標準出力・標準エラーの読み取りは、別スレッドで行います（パイプの詰まりで固まらないためです）。標準出力が `max_stdout_bytes` を超えたら、その場で停止して `output_too_large` を返します。
5. **待機**: 呼び出し元のスレッドは、50ms以下の間隔で、プロセスの終了・期限（`time.monotonic()`）・取消イベントを見ます。取消は、`run` の引数 `cancel_event: threading.Event | None` で受け取ります。
6. **停止**: 期限・取消・上限超過・正常終了のあとは、必ず `finally` で後始末をします。最初に穏やかな停止（POSIXはSIGTERM、WindowsはCTRL_BREAK_EVENT）を送り、`grace_s` 待ってから、Job Objectを閉じる（POSIXはSIGKILL）ことで子孫を含めて強制終了します。
7. **後始末の確認**: 停止後に、子孫が残っていないかを確認します。残っていない場合は、穏やかな停止で済んだなら `clean`、強制終了したなら `killed` です。確認できない場合は `failed` で、呼び出し側は、その結果を採用せずに降格します。
8. **JSON検査**: 終了コード0で、標準出力がUTF-8として読め、JSONのオブジェクト1個であり、`validator` が `None` を返したときだけ `ok` です。終了コードが0以外なら `nonzero_exit`、JSONでない・オブジェクトでない・`validator` が拒否した場合は `invalid_output` です。

### 失敗時の方針（fail-closed）

- どの失敗でも、結果の `value` は `None` です。呼び出し側は、Baseline（モデルを使わない判断）へ降格します。この部品は、降格先を決めません。
- 実行中の例外（`OSError` など）は、`spawn_failed` または `cleanup=failed` として結果に載せます。`run` が例外を投げるのは、`RunnerPolicy` の不正のみです。
- 標準入力・標準出力の内容は、ログへ出しません。`stdout_excerpt`・`stderr_excerpt` は、呼び出し側が診断に使う場合だけ読みます。呼び出し側が、記録前にプライバシー規則（#226）を適用します。

## テスト

fake CLIは、`sys.executable` で動くPythonスクリプトです。引数の1個目で振る舞いを切り替えます。時間の上限は、すべて0.5〜2秒に抑えます。

| 試験 | 確認すること |
|---|---|
| 正常 | JSONのオブジェクトを返すと `ok`・`value` が一致し、`cleanup` が `clean` |
| validatorの拒否 | `invalid_output`、`error_code` が validator の返したコード |
| 不正なJSON・配列・空出力 | `invalid_output` |
| 終了コード1 | `nonzero_exit`、`stderr_excerpt` に標準エラーが入る |
| 期限 | 眠り続けるCLIが `timeout` になり、`elapsed_ms` が期限＋猶予＋余裕以内 |
| 取消 | 別スレッドで `cancel_event` を立てると、`cancelled` で止まる |
| 孫プロセス | 孫プロセスを起こして眠るCLIの期限超過のあと、孫のpidが存在しない（Windowsも） |
| 出力の上限 | 巨大な標準出力で、`output_too_large`、メモリが上限を大きく超えない |
| 標準エラーの上限 | 巨大な標準エラーでも、停止せず、`stderr_excerpt` が2000文字以内 |
| 標準入力の上限 | `stdin_too_large` で、プロセスを起動しない |
| 環境変数 | `ANTHROPIC_API_KEY`・`CLAUDE_CODE_USER_EMAIL` を親に設定しても、子から見えない。許可リストに入れると `ValueError` |
| 許可リスト | 許可した名前だけが子に見える |
| 起動失敗 | 存在しない実行ファイルで `spawn_failed` |
| 不正なpolicy | 相対パス、空のargv、秘密名、範囲外のtimeoutで `ValueError` |
| 連続実行 | 20回続けて、`ok` で、子プロセスが残らない（計測も兼ねる） |

## 完了条件

- [x] 上の試験が、Windowsで通る（16件。POSIXの分岐は、この環境では実行していません）。
- [x] fake CLIが、期限・取消・不正JSON・巨大出力のどれでも、確実に止まる。
- [x] 孫プロセスが残らない（Job Objectによる）。
- [x] `RunnerResult.cleanup` が `failed` のときの呼び出し側の扱い（降格）を、このPRの試験で例示する。
- [x] 計測（p50・p95）を、この設計書へ記録する。

## 現状調査（2026-12-12に確認）

- `spd_host_process.py` に、POSIXのプロセスグループ停止と番人の仕組みがあります。Windowsの分岐は、ほぼありません。
- `bounded_planner.py` に、Windowsの起動フラグ（`CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP`）と、terminate→kill の2段階停止があります。ただし、孫プロセスは止めません。
- 外部CLIを起動する共通の部品は、現状ありません。Issue #569 と #445 が、これを必要としています。

## 代替案と不採用理由

| 案 | 不採用の理由 |
|---|---|
| `taskkill /T /F` だけで子孫を止める | 親が先に死んだあとの孫は、辿れず残る。Job Objectなら、閉じるだけで全員を止められる |
| 親が落ちたときの番人プロセス（POSIXの方式）をWindowsにも入れる | Job Object の `KILL_ON_JOB_CLOSE` が、同じ効果をOS側で保証する |
| 出力をファイルへ書かせて、あとで読む | 上限を、書き込み中に強制できない。パイプのほうが、超過を即時に検知できる |
| JSONスキーマ検査を、この部品に組み込む | 依存が増える。検査は `validator` で呼び出し側が注入する（Claude用は #443 の設計書の規則を使う） |
| `asyncio.create_subprocess_exec` を使う | 既存の実行経路は同期のスレッドである。取消と期限は、同期のループで足りる |

## 範囲外・残件

- 登録契約（実行ファイルの登録・承認・Permission Profile）: #568。
- Reasoner/Decisionへの接続（Router）、Method Fidelity Matrix: #569 の残り。この部品を使って、別のPRで行います。
- Claude CLI固有の引数・結果の読み取り: [issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md) の子Issue。
- Codex CLI: #445。
- 同時に複数のCLIを起動する制御: 呼び出し側（#879 のMacroProvider）が、同時1件を保証します。

## 計測

fake CLI（Pythonスクリプト）を、Windowsで20回続けて起動した結果です（2026-12-12、1回目の計測）。

| 指標 | 値 |
|---|---|
| p50 | 356ms |
| p95 | 460ms |
| 結果 | 20回すべて `ok`、`cleanup` は `clean` |

時間の大半はPythonの起動です。子の終了後、Jobの生存数が0になるまでは約20msでした。実在のCLIでの値は、ログイン後の実測（[issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md)）で確認します。

## 実装時に決めた補足

- `request_id` の不正も、構築時に `ValueError` です。`run` は例外を投げません。
- Jobへの割当てに失敗したときは、子を終了して `spawn_failed` を返します。
- 親の終了直後はJobの生存数の集計が遅れるため、子孫の残りを判断する前に最大0.3秒待ちます。待たないと、連続実行で `killed` と誤判定しました。
- Windowsでは、穏やかな停止（CTRL_BREAK_EVENT）が子に届かない場合があります。そのときは猶予を使い切ってからJobを終了し、`cleanup` は `killed` になります。
- 読み書きスレッドの開始に失敗したときは、開始できたものだけを待ち、子を止めて、`error_code` が `thread_start_failed` の `spawn_failed` を返します。
- 期限後も読み取りスレッドが生きているときは、そのパイプを閉じません。閉じるとロック待ちになり戻れなくなるためです。このとき `cleanup` は `failed` になります。
- JSONの `NaN`、`Infinity`、`-Infinity` は不正として扱い、`invalid_output` にします。
- 試験の `pid_alive` は、POSIXで回収前のゾンビ（状態Zか状態X）を停止済みとして扱います。
- `cleanup` が `failed` のときの降格は、試験の `adopt()` で例示しました。`status` が `ok` でも、`failed` なら結果を採用しません。

## 賢者ミスクへの寄与

賢者ミスクが、Claude haikuなどの外部の頭脳に重い判断を頼むときの土台です。外部CLIが固まっても出力が巨大でも、プロセスが残っても、ミスク本体は止まらず、後始末も確実です。これで外部の頭脳を使う判断を、安心して「考えながら動く」仕組みに組み込めます。
