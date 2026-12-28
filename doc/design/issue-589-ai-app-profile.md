# Issue #589 Versioned AI App Profile（Step・Window Identity・Schema）とPreflight

- Spec-Status: READY（最初の縦切りのみ）
- Depends-On: #568（External Agentの登録・検問。変更しない）、#226（同意の判定は関数で注入）
- Parent: #444（External Desktop Parent）。#444のStep種別の一部だけを本Issueで扱う。
- Decision-Gaps: 実ウィンドウ操作、Login画面の検出器、structured transport、#226・#435への配線は未決（残件）。

## 要約

- 目的: 外部のデスクトップAIアプリを操作するための「版つきProfile」を、不変の型と検証で表します。Profileの検証とPreflightは、実機のウィンドウに触れずに結果を返します。
- 状態: 最初の縦切りを実装中。最終確認日 2026-12-28。
- 範囲: Profile・Step・App Identity・Window Identity・Selectorの型と検証（`external_app_profile.py`）、実機操作をしないPreflight（`external_app_preflight.py`）。
- 範囲外: 実際のクリック・キー入力・ウィンドウ列挙、Login画面の検出、結果の抽出、Game Inputとの隔離の実装、#568の検問への配線。

## 成果物

1. `src/ai_game_player/external_app_profile.py`: 版つきProfileの型、`ExternalAppProfile.from_dict`、`ProfileError`。
2. `src/ai_game_player/external_app_preflight.py`: 観測値の型、`PreflightStatus`、`PreflightResult`、`run_preflight`。
3. `tests/test_external_app_profile.py`、`tests/test_external_app_preflight.py`: fakeの入力だけを使う試験。
4. `doc/versions.md` に追記。

## 方針の根拠

- #568の `desktop_workflow` は検問で `transport_unsupported` として拒否される。本Issueはこの挙動を変えない。したがって、外部Desktop transportは検問を通らず、Realtime Defaultに自動では参加しない。
- 型の規則は #568 と同じく `__post_init__` と `from_dict` で検査し、契約外は `ValueError`（`ProfileError`）にする。
- 識別子の形式は `external_agent_registration.IDENTIFIER_PATTERN` を再利用し、秘密らしい名前は `external_agent_runner.is_secret_name` で拒否する。
- 同意と区分の判定は関数を注入する（#568と同じ形）。例外は拒否に変換する（fail-closed）。
- Python 3.10以上を対象にする（`pyproject.toml` の `requires-python >= 3.10`）。列挙は `str, Enum` で書く。

## 型（不変）

### AppIdentity

| 項目 | 型 | 規則 |
|---|---|---|
| `app_id` | `str` | `IDENTIFIER_PATTERN` に合う識別子 |
| `process_image_name` | `str` | 実行ファイル名。空でなく、パス区切りを含まず、260文字以下 |
| `allowed_versions` | `tuple[str, ...]` | 検証済みのアプリ版。1件以上、重複なし、各要素は空でない文字列 |

### WindowIdentity

| 項目 | 型 | 規則 |
|---|---|---|
| `process_image_name` | `str` | `AppIdentity` と同じ。一致しなければ不一致 |
| `window_class` | `str` | 空でなく256文字以下 |
| `title` | `str` | 完全一致で比較する。空でなく256文字以下 |

HWNDやPIDは実行時の値なので、Profileには入れません。

### Selector

| 項目 | 型 | 規則 |
|---|---|---|
| `selector_id` | `str` | 識別子。Profile内で一意 |
| `app_version` | `str` | この Selector を検証した版。`AppIdentity.allowed_versions` に含まれること |
| `revision` | `int` | 1以上（boolは不可） |
| `status` | `str` | `valid` または `revoked` のみ |

### Step

| 項目 | 型 | 規則 |
|---|---|---|
| `step_id` | `str` | 識別子。Profile内で一意 |
| `kind` | `StepKind` | 下表の9種類のみ |
| `selector_id` | `str \| None` | `focus`・`click`・`text_submit`・`wait_completion`・`result_extraction` は必須。それ以外は任意。指定時はProfileのSelectorに存在すること |
| `timeout_ms` | `float` | 有限かつ0より大きく600000以下。NaN・無限大・bool・文字列は `ValueError` |

| kind | 意味 |
|---|---|
| `activate` | 対象アプリを前面にする（先頭でなければならない） |
| `window_wait` | 対象ウィンドウの出現を待つ |
| `focus` | 要素にフォーカスする |
| `click` | 要素をクリックする |
| `key` | キーを送る |
| `text_submit` | 文字列を入力して送信する |
| `wait_completion` | 完了を待つ |
| `result_extraction` | 結果を取り出す |
| `focus_restore` | 元のフォーカスへ戻す（末尾でなければならない） |

PASTE・OCR・Accessibility読取など#444の他の種別は、本Issueでは扱いません（残件）。

### PermissionPolicy

| 項目 | 型 | 規則 |
|---|---|---|
| `data_classes` | `tuple[str, ...]` | 送る可能性のあるprivacy区分ID。形式は `[a-z][a-z0-9_]*`。空でもよい |
| `login_handling` | `str` | `needs_user` のみ。自動で同意・ログインしない |

### ExternalAppProfile

| 項目 | 型 | 規則 |
|---|---|---|
| `schema_version` | `int` | `1` のみ（`PROFILE_SCHEMA_VERSION`）。他の版は拒否 |
| `profile_id` | `str` | 識別子 |
| `provenance` | `str` | `user_installed` / `bundled` |
| `app` / `window` | `AppIdentity` / `WindowIdentity` | `process_image_name` が一致すること |
| `selectors` | `tuple[Selector, ...]` | 一意なID |
| `steps` | `tuple[Step, ...]` | 1件以上。順序規則は下 |
| `permission` | `PermissionPolicy` | 上記 |

## 検証（構築時、`ProfileError` は `ValueError` の子）

`ProfileError.reason` に固定コードを入れる。

| reason | 条件 |
|---|---|
| `schema_version_unsupported` | `schema_version` が1でない、またはboolや文字列 |
| `unknown_key` | `from_dict` で既知以外のキー（`script`・`command`・`exec` などを含む） |
| `raw_script_rejected` | 上記のうち実行系のキー名 |
| `unknown_step_kind` | `kind` が9種類にない |
| `invalid_value` | 識別子・長さ・timeout・revision・status等の形式違反 |
| `secret_like_value` | 値が `sk-` で始まる、または秘密らしい名前 |
| `duplicate_id` | `selector_id`・`step_id` の重複 |
| `selector_missing` | Stepが参照するSelectorが無い |
| `step_order_invalid` | 先頭が `activate` でない、末尾が `focus_restore` でない、`text_submit` の後に `wait_completion` と `result_extraction` の順が無い、`result_extraction` が `wait_completion` より前にある |
| `identity_mismatch` | `window.process_image_name` と `app.process_image_name` が違う |

## Preflight（純関数）

- 入力: `ExternalAppProfile`、`PreflightObservation`（観測値。全項目が `None` 可）、`consent_lookup(区分ID) -> bool`、`policy_lookup(区分ID) -> DataClassPolicy | None`。
- 出力: `PreflightResult(status, reasons)`。`status` は `pass` / `fail` / `needs_user`。例外は投げない（注入関数の例外は拒否に変換する）。
- 実ウィンドウ・`ctypes`・`window_selector` を import しない。試験で import していないことを確かめる。

### 観測値（PreflightObservation）

`app_version`、`process_image_name`、`window_class`、`window_title`、`screen`（`main` / `login` / `permission` / `unknown` / `None`）、`valid_selector_ids`（frozenset / `None`）、`game_window_active`（bool / `None`）、`structured_transport_available`（bool / `None`）。

### 判定の順序（最初の拒否で止めず、理由をすべて集める）

| reason | status | 条件 |
|---|---|---|
| `observation_missing` | fail | 判定に必要な観測値が `None` |
| `app_version_mismatch` | fail | 観測版が `allowed_versions` に無い |
| `process_mismatch` | fail | 観測プロセス名が `process_image_name` と違う |
| `window_identity_mismatch` | fail | 観測のclass・titleが一致しない |
| `selector_stale` | fail | Stepの Selector が `valid_selector_ids` に無い、または版が観測版と違う、または `revoked` |
| `game_window_conflict` | fail | `game_window_active` が真（Tool WindowとGame Inputを分けるため） |
| `structured_transport_available` | fail | 構造化transportが使えるのにGUI fallbackを選ぼうとした（fallbackは使わない） |
| `data_class_not_declared` | fail | 区分の方針が `None` |
| `data_class_forbidden` | fail | 区分の `sensitivity` が `forbidden` |
| `consent_missing` | fail | 同意が無い、または同意関数が例外 |
| `login_required` | needs_user | 観測画面が `login` |
| `permission_required` | needs_user | 観測画面が `permission` |

- `fail` の理由が1件でもあれば `status = fail`。`fail` が無く `needs_user` の理由があれば `needs_user`。どちらも無ければ `pass`。
- 観測画面が `unknown` の時は `observation_missing` として `fail` にする（fail-closed）。
- `pass` でも実操作はしない。Preflightは「実行してよい前提が揃ったか」の結果だけを返す。

## 試験

- 型と検証: 版違い・未知キー・raw script・未知のkind・順序違反・NaN/無限大・境界値（timeout 600000は通り600001は拒否）・重複・識別不一致・秘密らしい値。
- Preflight: 理由コードごとに否定の試験を1件以上。`observation` が `None`、同意関数と方針関数の例外、`login`・`permission` の `needs_user`、全部揃った時の `pass`。
- 互換性のfixture: 版1のJSON（dict）から読める。版2は拒否される。
- 副作用なし: `external_app_preflight` が `ctypes`・`window_selector` を import しないことを確かめる。

## 計測

- preflight 1回の時間は、試験内で p50 と p95 を記録する（fakeの入力のみ。実機の計測は残件）。
- 実測（2026-12-28、`test_latency_is_measured_with_fake_inputs`、n=200、3回の実行）: p50 は 0.014〜0.022 ms、p95 は 0.023〜0.059 ms。実機の計測は残件。

## 残件（#589 に残す）

- 実ウィンドウの検出と操作（activate・focus・click・key・text_submit）。
- Login・権限画面の検出器（`screen` の観測元）。
- 結果抽出（result_extraction）とschema再validation。
- PASTE・OCR・Accessibility読取などの#444の残りのStep種別。
- structured transport（#443）と、本Profileの配線。#568の検問での `desktop_workflow` の扱いは変えない。
- #226（同意の保存と画面）と #435（Input Origin）への配線。Game Inputとの隔離の実装。
- Integration試験と遅延（latency）の実機計測。
