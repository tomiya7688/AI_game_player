# Issue #568 External Agent の登録・Permission・Request契約

- Spec-Status: READY
- Depends-On: #443（親）、#569（起動部品。マージ済み）。同意の実体（#226）は、判定関数を差し込む形で受け取ります。
- Decision-Gaps: なし。
- Parent: #443。最初の使い手は [issue-443-claude-cli-judge.md](issue-443-claude-cli-judge.md)（Claude haiku判断機）です。

## 要約

- 目的: 外部のAgent（Claude CLI、Codex CLIなど）を、同じ形で登録し、実行を許可するかを決める契約を作ります。許可が確認できない時は、呼ばずに止めます。
- 状態: 実装済み。実装は、この設計書と同じPRで行います（最終確認日 2026-12-13）。
- 範囲: 登録・Permission・Requestの型と、実行前の検問（admission）です。実際の起動は #569 の部品が行い、この部品は #569 へ渡す制限値を作るだけです。
- 範囲外: Claude CLI固有の登録値（#1005）、同意の保存と画面（#226）、結果を使う側（#879）です。

## 成果物

1. `src/ai_game_player/external_agent_registration.py`: 登録・Permission・Requestの型、`ExternalAgentRegistry`、検問の結果型。
2. `tests/test_external_agent_registration.py`: fake登録だけを使う試験。ログインも実在のCLIも使いません。
3. 計測の記録: 検問1回あたりの時間（p50・p95）を、この設計書の「計測」へ書きます。

## 入出力

### ExternalAgentPermissionProfile（何を許すか。不変）

| 項目 | 型 | 規則 |
|---|---|---|
| `read_only` | `bool` | v1は `True` のみ。`False` は `ValueError` |
| `side_effects` | `str` | v1は `none` のみ。ファイルの書込み・ツール実行は許しません |
| `data_classes` | `tuple[str, ...]` | 送る可能性があるprivacy区分のID。1件以上。形式は `data_class_policy` のIDと同じ |
| `session_policy` | `str` | `ephemeral`（1回ごとに会話を残さない）のみ許可。v1は他を拒否 |
| `max_concurrency` | `int` | 1〜4。既定1 |
| `max_calls_per_hour` | `int` | 1〜120。利用枠の回避をしないための上限 |
| `timeout_s` | `float` | 0より大きく600以下。#569 の `RunnerPolicy` へそのまま渡します |

### ExternalAgentRegistration（誰を、どう呼ぶか。不変）

| 項目 | 型 | 規則 |
|---|---|---|
| `registration_id` | `str` | 小文字英字で始まる識別子（英小文字・数字・`_`・`-`）、64文字以下 |
| `transport_kind` | 列挙 | `cli_exec`（v1で実行可能）/ `local_ipc` / `app_server` / `sdk` / `local_http` / `desktop_workflow`（型のみ。v1は検問で `transport_unsupported`） |
| `executable` | `str` | `cli_exec` では絶対パス。ほかのtransportでは `None` |
| `endpoint` | `str` | `local_http` では `127.0.0.1` / `localhost` / `[::1]` のURLだけ。ポートは省略か1〜65535。ほかでは `None` |
| `app_id` | `str` | `desktop_workflow` / `app_server` の識別子。ほかでは `None` |
| `auth_kind` | 列挙 | `none` / `app_account`（そのCLIの利用者ログインに任せる）。**キーやトークンの参照は、v1では拒否** |
| `capabilities` | `frozenset[str]` | 識別子。1件以上。各要素が文字列でなければ `ValueError` |
| `modalities` | `frozenset[str]` | `text` / `json`。`image` は、画像を送るprivacy区分を宣言した時だけ許可 |
| `stdin_format` / `stdout_format` | `str` | v1は `json` のみ |
| `argv_template` | `tuple[str, ...]` | `cli_exec` の引数。`executable` を除いた並び。登録時に固定します。依頼の値は引数へ展開しません（`--json-schema` へ固定のJSONを渡せます） |
| `env_allowlist` | `tuple[str, ...]` | 環境変数名の形式 `^[A-Za-z_][A-Za-z0-9_]*$` に合うものだけ。重複は拒否。#569 と同じ規則（秘密に当たる名前は拒否） |
| `permission` | `ExternalAgentPermissionProfile` | 上記 |
| `provenance` | `str` | `user_installed` / `bundled`。実行ファイルの出所の宣言。文字列以外は `ValueError` |

どの項目にも、秘密の値を持たせません。値が `sk-` で始まる、または秘密に当たる名前のキーは、読込み時（`from_dict`）に拒否します。

### ExternalAgentRequest（1回の依頼。不変）

| 項目 | 型 | 規則 |
|---|---|---|
| `request_id` | `str` | #569 の `RunnerRequest` と同じ規則 |
| `registration_id` | `str` | 登録済みであること |
| `capability` | `str` | 登録の `capabilities` に含まれること |
| `data_classes` | `tuple[str, ...]` | この依頼で実際に送るprivacy区分。登録の `permission.data_classes` の部分集合 |
| `payload` | `Mapping[str, object]` | 送る要約。生成時に入れ子ごと不変のスナップショット（dictは読み取り専用、listはtuple）へ固め、検問と送信の内容を同じにします。画像バイト列・メールアドレス様の文字列を含むと `payload_rejected`。深さは8まで、ノード数はルートを含めて10000までで、超えても `payload_rejected` です |

### AdmissionDecision（検問の結果。例外にしません）

| 項目 | 内容 |
|---|---|
| `allowed` | 実行してよいなら `True` |
| `reason_code` | 許可は `ok`。拒否は下の固定コード |
| `runner_policy_args` | 許可時だけ。#569 の `RunnerPolicy` を作る値（argv・env_allowlist・timeout_s）。拒否時は `None` |
| `lease_id` | 許可時だけ発行する不透明な文字列。`release` で枠を結びつけます。拒否時は `None` |

拒否コード（固定）は、次の14個です。

- 登録まわり: `unknown_registration`、`registration_disabled`、`capability_not_registered`、`transport_unsupported`、`executable_missing`
- privacyまわり: `data_class_not_declared`、`data_class_forbidden`、`remote_not_allowed`、`consent_missing`、`payload_rejected`
- 事前確認・上限まわり: `precheck_unconfirmed`、`precheck_stale`、`concurrency_exceeded`、`rate_limited`

## 手順

### 1. 登録（`ExternalAgentRegistry.register`）

1. 型の検査は、各dataclassの `__post_init__` で行います。契約外は `ValueError`。
2. `registration_id` の重複は `ValueError`。後から上書きできません（差し替えは `unregister` してから）。
3. 登録した時点では、実行を許しません。**検問を通る前に、事前確認（precheck）を1回済ませる必要があります**（手順3）。

### 2. 同意と区分の判定（注入）

- 判定関数を2つ、レジストリ生成時に受け取ります。
- `consent_lookup(data_class_id) -> bool`: 同意の有無です。
- `policy_lookup(data_class_id) -> DataClassPolicy | None`: 区分の方針です。
- `policy_lookup` が `None`（未知の区分）なら `data_class_not_declared`。区分の `sensitivity` が `forbidden` なら `data_class_forbidden`。区分の `remote` が `never` なら `remote_not_allowed`（同意があっても送りません）。
- 同意の保存と画面は #226 の担当です。本番の配線は、#226 と #1005 で行います。この部品は、関数が `False` を返す間は実行しません（未確認はfail-closed）。
- 2つの関数が例外（`OSError` など）を投げた時も、呼び出し側へ出さず拒否します。`consent_lookup` の失敗は `consent_missing`、`policy_lookup` の失敗は `data_class_not_declared` です。

### 3. 事前確認（precheck）

- `record_precheck(registration_id, ok, checked_at_ms, detail, revision=None)` で、呼び出し側が結果を登録します。Claude CLIなら、ログイン確認の結果です。
- 確認の開始時に `registration_revision(registration_id)` で登録の世代番号を控え、`revision` へ渡します。世代が今と違う時は、記録せず `False` を返します。確認中に `unregister` して再登録しても、古い確認が新しい登録を有効にしません。`revision=None` は、今の登録へ記録します。
- `checked_at_ms` が `NaN` か無限大なら `ValueError` です。
- 事前確認が1度も無い、または `ok=False` なら、`precheck_unconfirmed`。確認から `precheck_ttl_ms`（既定600000ms）を過ぎたら `precheck_stale`。時計は注入します（テストで固定するため）。`admit` と `capabilities` の `now_ms` が `NaN` か無限大の時は、時計が不正なので `precheck_stale`（`capabilities` は空）で拒否します。
- この部品は、precheckの実行そのものはしません。実行は、registrationごとの Issue（Claudeは #1005）が担います。

### 4. 検問（`admit(request, now_ms)`）

次の順に調べ、最初に当たった拒否コードで止めます。

1. 登録の有無 → 無効化の有無 → capability → transport（`cli_exec` 以外は拒否）→ 実行ファイル。
   - `executable` が通常のファイルとして存在しなければ `executable_missing` です。
   - 窓と同時実行は記録しません。Runnerの検査も残します。
2. 依頼の `data_classes` が、登録の宣言の部分集合か。
3. 各区分について、手順2の判定（未知・forbidden・remote never・同意なし）。
4. `payload` の検査（画像バイト列、メールアドレス様の文字列。画像キーは、登録が `image` を持ち、かつ依頼の `data_classes` に画像区分が宣言され、手順3を通った時だけ許可）。子要素は、積む前にノード数の上限を確認します。
5. 事前確認の有無と鮮度（手順3）。
6. 同時実行数と、直近1時間の呼出し回数（スライディング窓。窓の記録は、最大 `max_calls_per_hour` 件で有界）。

すべて通れば、同時実行数を1つ増やし、呼出しを記録し、`allowed=True`・`runner_policy_args`・`lease_id` を返します。

### 5. 解放（`release(request_id, lease_id=None)`）

実行が終わったら必ず呼びます。呼ばれない場合に備え、各依頼は `timeout_s` の2倍に5秒を足した時間で、自動的に解放されます（時計は注入）。5秒は、Runnerが停止後に子プロセスの終了を待つ最大時間で、終了確認の前に枠を空けないための余裕です。二重解放は、何もしません。

`lease_id` を渡した時は、今の枠の `lease_id` と一致する時だけ解放します。自動解放の後に同じ `request_id` が再び許可された時、遅れた `release` が新しい枠を消さないためです。`None` は `request_id` だけで解放します。1時間の呼出し回数の窓は、`release` しても戻しません。

### 6. 能力の問合せ（`capabilities(registration_id, now_ms)`）

事前確認が有効（ok かつ鮮度内）な登録だけ、`capabilities` と `modalities` を返します。それ以外は空の集合です。fake登録でも同じ経路で試験できます。

### 7. #569 への受け渡し

`runner_policy_args` は、`argv`（`executable` + `argv_template`）・`env_allowlist`・`timeout_s` を持ちます。`cwd`・上限バイト数・`request_id`・`validator` は、呼び出し側が足します。

### 実装で補った点

- `set_enabled(registration_id, enabled)` で無効化できます（`registration_disabled` の元）。
- `runner_policy_args` は `RunnerPolicyArgs`（`argv`・`env_allowlist`・`timeout_s`）、`capabilities()` は `AgentCapabilities` を返します。
- 実行中の `request_id` を再度 `admit` すると `concurrency_exceeded` です。依頼の `data_classes` は1件以上です。
- メールアドレス様の判定は、`@` を探してから前後を調べる線形時間の方法です。`@` の無い長い文字列で、正規表現を使いません。
- 1時間の窓の掃除は、先頭だけでなく全件を見ます。窓は最大 `max_calls_per_hour` 件で有界です。
- 画像を送るprivacy区分は、IDに `image`・`screenshot`・`screen_capture` を含むものとみなします。
- 秘密名の判定は、#569 の `is_secret_name`（公開名）を共有します。

## テスト

| # | 内容 | 期待 |
|---|---|---|
| 1 | 正常なfake登録を `admit` | `allowed=True`、`reason_code=ok`、`runner_policy_args` あり |
| 2 | 未登録のID | `unknown_registration` |
| 3 | 登録に無い capability | `capability_not_registered` |
| 4 | `local_http` など型のみの transport | `transport_unsupported` |
| 5 | 宣言に無い data class を送る | `data_class_not_declared` |
| 6 | `policy_lookup` が `None` / forbidden / remote never | それぞれ `data_class_not_declared` / `data_class_forbidden` / `remote_not_allowed` |
| 7 | `consent_lookup` が `False` | `consent_missing`（同意が無い時は、実行しない） |
| 8 | 事前確認なし / `ok=False` | `precheck_unconfirmed` |
| 9 | 事前確認が `precheck_ttl_ms` 超 | `precheck_stale` |
| 10 | 同時実行が上限 | `concurrency_exceeded`。`release` 後は通る |
| 11 | 1時間の呼出し回数が上限 | `rate_limited`。窓を過ぎると通る |
| 12 | `payload` にメールアドレス様・画像バイト列 | `payload_rejected` |
| 13 | 自動解放（`timeout_s` の2倍 + 5秒） | 直前は埋まり、その時刻に解放されて通る |
| 14 | 登録の拒否（`read_only=False`、秘密の値、キー参照のauth、秘密名のenv、不正なポート、文字列でない `provenance`・要素） | `ValueError`。固定JSONを含む引数は登録できる |
| 15 | `from_dict` の未知キー・不足キー | `ValueError` |
| 16 | `capabilities()` | 有効な事前確認がある時だけ値を返す |
| 17 | 検問の順序 | 複数の違反が重なる時は、上の順で最初のコード |
| 18 | `runner_policy_args` から `RunnerPolicy` を作れる | 例外なし（fakeの実行ファイルで） |
| 20 | 依頼の生成後に元のpayloadを変える | 依頼の中身は変わらない |
| 21〜22 | 深さ・ノード数の上限超過、巨大配列 | `payload_rejected`。大きなキューを作らない |
| 23 | `@` の無い2万文字のメール様判定 | 線形時間で終わる |
| 24 | 確認中に登録が差し替わる | 古い世代の確認は記録されず、新登録は `precheck_unconfirmed` |
| 25 | `NaN`・無限大の時刻 | 記録は `ValueError`、検問は `precheck_stale`、能力問合せは空 |
| 26 | 時刻が逆順の窓 | 期限切れが残らない |
| 27 | 判定関数が例外 | `consent_missing` / `data_class_not_declared` |
| 28 | 画像キー | 依頼が画像区分を宣言し検査を通った時だけ許可 |
| 29 | 実行ファイルが無い | `executable_missing`。窓・同時実行は記録しない |
| 30〜31 | 遅れた `release`、`release` 後の窓 | 新しい枠を消さない。窓は戻らない |

## 完了条件

- [x] 外部CLI/IPC/local serviceを共通契約で表現（型は全transport、実行はcli_execのみ）
- [x] Privacy/Permission/Read-onlyの確認が無い時は、実行しない（テスト7・8・9）
- [x] fake登録で、能力を問い合わせられる（テスト16）
- [x] 失敗・古い確認・時間切れの負例と、検問のp50・p95を記録
- [x] Method Fidelity Matrixを記録し、残件のIssue番号を書く

## 現状調査（2026-12-13に確認）

- 外部Agent用の登録契約は、`src` に存在しません。#569 の `ExternalAgentRunner` だけがあります。
- #441（推論の登録・選択の親）は未実装で、`src` に推論用レジストリはありません。既存の `runtime/manifest.py` の `CapabilityManifestRegistry` は機能宣言の登録だけです。provider選択とprivacy判定は持ちません。
- privacy区分は `data_class_policy.py` の `DataClassPolicy`（`remote` が `never` / `opt_in`）と、そのinventoryがあります。同意（opt-in）の保存は未実装です。
- 二重Registryを避けるため、この部品は「外部Agentの登録と検問」だけを持ち、provider選択はしません。#441 が実装される時は、この `ExternalAgentRegistry` を1つの供給元として取り込みます。

## 代替案と不採用理由

| 案 | 不採用の理由 |
|---|---|
| `CapabilityManifestRegistry` へ登録を足す | 機能宣言用で、同意・事前確認・同時実行の状態を持たない。責務が混ざる |
| 検問をRunnerの中に入れる | Runnerは起動と後始末だけの部品にしたい（#569の設計）。許可の判断は、起動の前段に分ける |
| 同意を登録の中に保存する | 同意は利用者の状態で、#226の担当。登録の不変値に混ぜると、同意の取消しが反映されない |
| 認証キーの参照（`local_token_ref`）をv1で許可する | BazaarLink等の接続時に、鍵の置き場所・課金の確認が必要。v1は拒否し、別設計で足す |

## 範囲外・残件

- Claude CLIの登録値と、ログイン確認のprecheck: #1005。
- 同意の保存・画面・本番の `consent_lookup` 配線: #226。
- `local_http`・`local_ipc`・`app_server`・`sdk`の実行: #1006。`desktop_workflow` は #444。
- #441 への取込み: #441。
- Router（Reasoner/Decisionへの接続）とMethod Fidelity Matrixの全体: #569 / #443。
- 実行ファイルの改ざん対策（ハッシュ・署名の固定。`provenance` は宣言のみ）と、登録内容の版に紐づく precheck: #1005。今回は、`unregister` で precheck を消すことで、差し替え後に古い確認が残らないようにしています。

## Method Fidelity Matrix

| 元Issueの方法 | この実装での扱い | 残件 |
|---|---|---|
| supported local IPC/app-server/SDK優先 | 型のみ（`transport_unsupported` で拒否） | #1006 |
| structured CLI | 登録・検問・#569への受け渡しまで実装 | Claude: #1005、Codex: #445 |
| local_http | 型と、ループバックのendpoint検査のみ | #1006 |
| desktop_workflow（#444） | 型のみ | #444 |
| secretを平文へ含めない | 秘密名・`sk-`値を拒否。キー参照はv1拒否 | #1006（キー参照は別設計。起票は必要になった時） |
| Terms/Quotaを回避しない | `max_calls_per_hour`・`max_concurrency` を必須化 | #1005（実機の計測） |
| #441 Registryを拡張し二重Registryを作らない | #441が未実装のため、供給元として取り込まれる形にする | #441 |

## 計測

fake登録で `admit` を1000回続けた時間（2026-12-13、このPC、`time.perf_counter`）です。実行ファイルの存在確認（`stat`）を含みます。

| 指標 | 値 |
|---|---|
| p50 | 約480マイクロ秒 |
| p95 | 約740マイクロ秒 |

測ったのは `admit` だけです（事前確認の更新は含みません）。検問へ実行ファイルの存在確認が加わったため、以前の約25マイクロ秒から増えています。時計は1回ごとに130秒進めて注入し、窓が上限へ達しないようにしました。

## 賢者ミスクへの寄与

賢者ミスクは、自分でGoalを選ぶ独立した遊び手です。重い判断を外部のAgent（Claude haiku）へ頼む時、**何を送ってよいか・誰の同意があるか・どれだけ呼んでよいか**が曖昧だと、利用者の私的な画面や利用枠を勝手に使ってしまいます。この契約は、その確認が取れない時に呼ばない（fail-closed）ことを、1か所で保証します。確認が取れない時は、モデルを使わない判断（Baseline）で遊びを続けられます。
