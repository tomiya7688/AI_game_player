# Issue #877 state class・候補の意味カテゴリ・MacroTrigger

- Spec-Status: READY
- Depends-On: #870（層・Game Profileの型。マージ済み）
- Decision-Gaps: しきい値と不応期は仮値です。確定は #881 で行います。
- Parent: #864、#866
- Last-Checked: 2026-12-22

## 要約

- 目的: マクロ判断を依頼する契機を、LLMを使わず決定的な証拠だけで検出します。
- 状態: 実装済みです。主経路には接続せず、計測のための部品です（最終確認日 2026-12-22）。
- 関連: [MacroTriggerの親設計](issue-864-macro-trigger.md)、[統合設計](issue-866-decision-architecture.md)、[呼出し制御](issue-879-macro-provider-contract.md)。

## 成果物

| ファイル | 内容 |
|---|---|
| [state_class.py](../../src/ai_game_player/state_class.py) | `StateClassifier`。画面の状態を種類（state class）にまとめます。 |
| [candidate_category.py](../../src/ai_game_player/candidate_category.py) | 候補の意味カテゴリを決定的な規則で付けます。 |
| [macro_trigger.py](../../src/ai_game_player/macro_trigger.py) | `MacroTrigger`型と監視役の`MacroTriggerMonitor`です。 |
| [test_macro_trigger.py](../../tests/test_macro_trigger.py) | 受入条件の試験です。 |

## 利用者の操作

利用者の操作はありません。画面の動きも変わりません。

## 入出力

### state class

入力は`DecisionContext.state`です。使う項目は`screen_id`、`perceptual_hash`、`signature`です。
出力は`state-000001`の形の文字列です。実行中だけ有効な番号で、恒久IDではありません。

- `signature`は画素全体のSHA-256です。1画素の違いで変わるため、揺れを吸収できません。
- そこで`perceptual_hash`（64bitのdHash）の近さで判定します。
- 同じ`screen_id`の代表のうち、違うbit数がしきい値以内で最も近いものに割り当てます。
- 距離が同じ場合は、先に登録した代表を選びます。
- 代表は最初に見た値のままです。更新しないため、少しずつの変化で別の場面へ流れません。
- ハッシュが無いか不正な場合は、`signature`の完全一致で判定します。
- 代表の数が上限を超えたら、最も長く使われていないものを捨てます。番号は再利用しません。捨てた場面が再び現れると、新しい番号になります。

### 候補の意味カテゴリ

入力は候補の`action_id`、`kind`、`label`です。出力は`kind`とは別の値を持つ`CandidateCategory`です。
`kind`が`wait`なら`wait`です。それ以外は`label`を正規化して、次の順で照合し、最初に当たるものを選びます。

| 順 | 値 | 意味と例 |
|---|---|---|
| 1 | `purchase` | 購入（buy、shop、購入） |
| 2 | `attack` | 攻撃（attack、攻撃） |
| 3 | `back` | 戻る・取消し（back、cancel、戻る） |
| 4 | `advance` | 進む・開始（next、start、次へ） |
| 5 | `confirm` | 決定（ok、yes、決定） |
| 6 | `menu` | メニュー・設定（menu、settings、設定） |
| 7 | `move` | 方向の操作（label全体がup、left、上などの場合） |
| 8 | `unknown` | どれにも当たらない |

英字は単語単位で照合します。たとえば`background`は`back`になりません。
候補の型`ActionCandidate`は変えません。`action_id`をキーにした対応表で返します。

### MacroTrigger

監視役への入力は、`state`と呼び出し側が渡す証拠`TriggerEvidence`だけです。

| 証拠の項目 | 意味 |
|---|---|
| `now_ms` | 単調時計の時刻（ミリ秒）。逆戻りは`ValueError`です。 |
| `episode_generation` | episodeの世代番号 |
| `terminal` | 終了状態かどうか |
| `has_valid_prior` | 有効なpriorがあるかどうか |
| `micro_abstained` | 今回ミクロ層が棄権したかどうか |
| `unchanged_action_count` | 状態が変わらないまま続いた実操作の回数 |
| `goal_events` | 今回起きた目標の達成・失敗・利用者の提案 |
| `goal_ref`、`turn_id` | #879の呼出しに引き継ぐ値 |

出力は`MacroTrigger`か`None`です。項目は次のとおりです。

- `trigger_id`: 1から始まる連番です。
- `reasons`: 成立した理由の一覧です。順序は固定です。
- `state_class`、`episode_generation`、`goal_ref`、`turn_id`: #879の`MacroRequest`と同じ名前です。
- `now_ms`: 事象を作った時刻です。

| 理由 | 成立条件 |
|---|---|
| `no_valid_prior` | episodeの最初の観測か、確定した場面の変化の時に、有効なpriorが無い |
| `scene_changed` | 確定したstate classと違う同じclassが、連続2観測続いた |
| `no_progress` | `unchanged_action_count`がしきい値に達した（達した時に1回だけ） |
| `micro_abstain` | 棄権が連続してしきい値に達した（達した時に1回だけ） |
| `goal_event` | `goal_events`が1件以上ある |

## 仮値

| 定数 | 仮値 | 意味 |
|---|---|---|
| `HASH_DISTANCE_THRESHOLD` | 6bit | 同じ場面とみなす距離の上限 |
| `MAX_STATE_CLASSES` | 256 | 保持する代表の上限 |
| `NO_PROGRESS_ACTION_LIMIT` | 8回 | 停滞とみなす回数 |
| `MICRO_ABSTAIN_LIMIT` | 3回 | 連続棄権の回数 |
| `REFRACTORY_MS` | 30000ms | 全体の不応期 |

連続2観測のデバウンスは、親設計で決まった値です。
priorのTTLは#878の型が持つため、本Issueは値を持ちません。どの値も#881の実測で確定します。

## 手順

1. `state`からstate classを算出します。scene_changedとpriorの参照は`confirmed_state_class`を使います。
2. episodeの世代が変わったら、場面と連続回数をリセットします。
3. 終了状態では何も出しません。場面に関する保留理由は捨てます。
   終了状態の次の観測は、世代が同じでも新しいepisodeとして扱います。呼び出し側は終了後に世代を進めます。
4. 理由を集め、保留中の理由と合わせます。
5. 解消した理由は捨てます。priorができた、棄権が止まった、停滞が解けた場合です。
6. 不応期中は出さず、理由を保持します。
7. 不応期が明けた後の観測で、保持した理由を1件の事象にまとめて出します。

目標の出来事（達成・失敗・提案）は、終了状態やepisodeの切り替わりでも保持します。
不応期は理由に関係なく全体で数えます。理由を交互に変えても回避できません。
TTL切れだけ（`has_valid_prior`が偽になるだけ）では、何も出しません。
監視役は観測回数、理由ごとの成立回数、事象数、不応期で保留した回数を`metrics()`で返します。

## テストと受入条件の対応

| 受入条件 | 試験 |
|---|---|
| 同じ状態が同じclassになる | 同じ状態の繰り返し、同じ入力列の再実行 |
| 揺れで別classにならない | 1bitや2bitの揺れの列。場面の変化も出ないこと |
| 未接続部品を前提にしない | import文の検査（unknownness、provider、recovery等が無いこと） |
| 計測のみ | 監視役が呼出し先を持たないこと（同じimport検査） |
| 不応期と統合 | 理由を変えても回避できないこと、保留が1件にまとまること |
| TTL切れだけでは呼ばない | priorの失効だけでは事象が出ないこと |

## 範囲外

- StrategicPriorとPriorCompiler（#878）。
- MacroProviderと呼出し制御（#879）。飛行中の統合と失敗の消費も含みます。
- `unknownness_high`と`outcome_surprise`、未接続部品の接続（#880）。
- 数値の実測と確定（#881）。
- 主経路（`DecisionPipeline`など）への組み込みと、`turn_decision_required`。

## 制約

- dHashは明るさの横方向の差だけを見ます。色だけの違いや、無地の画面どうしは区別できません。
- しきい値の妥当性は、実画面では未確認です。#881で測ります。
- 監視役は時計を持ちません。保留した理由は、次の観測で出ます。

## 賢者ミスクへの寄与

賢者ミスクは、人間のように「場面が変わった」「行き詰まった」時だけ大局を考え直せます。
時間で呼ばないため、状況が安定している間は、重い判断を待たずに手元の操作を続けます。
