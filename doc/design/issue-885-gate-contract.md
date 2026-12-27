# Issue #885 昇格Gateの共通契約の評価と設計

要約: 目的は、#171の`ChampionRegistry`と#532の`KnowledgePromotionGate`を共通化するかを決めることです。結論は「実装は統合せず、判定・理由・昇格と差し戻しの契約を揃える」です。状態は設計のみで、コードは未変更です。最終確認日は2026-12-27です。関連は[#866のD4](issue-866-decision-architecture.md)（子Issue I）、[#171の設計](issue-171-promotion-gate.md)、[#532の説明](../architecture/knowledge_promotion.md)です。

## 目的と範囲

[#885](https://github.com/tomiya7688/AI_game_player/issues/885)の受入条件は「共通化する/しないの決定と理由が文書に残る」ことです。
結果は、#866の子Issue C（PriorとKnowledge Adapterの統合）・D（原本の忘却）・E（履歴の保持）が参照します。

対象は、2つのGateの入力、判定、理由コード、昇格、差し戻し、監査です。
対象外は、評価方法の本体（[#173](issue-173-evaluation-runner.md)、`KnowledgeEvaluationRunner`）、Championの保持期間（#866の子E）、コードの変更です。

## 決定

1. **共通のGateエンジンは作りません。** 2つのGateはそのまま残します。
2. **外から見える契約は揃えます。** 対象は、結果の状態、理由の分類、差し戻しの意味、評価の鮮度、公開の許可、監査の最小項目、基準の下限です。
3. **既存の理由コードは改名しません。** 保存済みの監査を読み続けるためです。分類への対応表を足します。

理由は次のとおりです。

- 対象が別です。#171は校正parameter、#532は不変のKnowledge Snapshotを扱います（#866のD4）。
- 根拠の作り方が別です。#171は測定済みの数値を受け取り、#532はGate自身が比較します。
- 状態ファイルの形式とscopeの分け方が別です。統合すると、両方の保存形式の移行が同時に必要になります。
- 一方で、利用者から見える意味がずれています。同じ操作名で結果が違うと、呼出側と子Issueが誤ります。

## 現状

行番号は2026-12-27の`origin/main`（`8083a66`）のものです。

| 観点 | #171 [`challenger_promotion.py`](../../src/ai_game_player/challenger_promotion.py) | #532 [`knowledge_promotion.py`](../../src/ai_game_player/knowledge_promotion.py) |
|---|---|---|
| 根拠 | 呼出側の`CandidateEvaluation`を受け取る（92行） | Gateがrunnerを実行し、報告を保存する（355〜367行） |
| 理由 | 前提は単独、数値は全件を整列して返す（320〜363行） | 最初に失敗した1件だけを返す（[`assess`](../../src/ai_game_player/knowledge_promotion_policy.py) 69〜117行） |
| 状態 | `promoted`/`rejected`。初期化と差し戻しも`promoted`（82、216行） | `initialized`/`promoted`/`rejected`/`rolled_back` |
| 鮮度 | `evaluated_at`が`last_change_at`より後（330行） | 世代と参照の一致（375〜381行）。世代は却下でも増える（506行） |
| 差し戻し | 直前の版を履歴から取り出す。固定の理由が必須（175〜217行） | 版を指定できる。現行版を履歴へ積む（416〜446行）。理由の入力はない |
| 失敗の伝え方 | 判定の却下は監査付きの結果。前提の不足や入力の違反は`PromotionError`の例外 | 初期化済み・戻し先なし・候補の欠落も`rejected`の結果（多くは監査に残る） |
| 公開の許可 | `publish_guard`を昇格と却下に使える（275行）。差し戻しには渡せない | 比較評価の経路にはない。軽量経路はpermitと確認（218〜264行） |
| 監査 | hash連鎖と`state_digest`。時刻は呼出側（371〜404行） | 連鎖なし。時刻はGate内（513行） |
| 基準の下限 | 型と範囲だけを検査する | 件数などの下限を一部持つ |
| 利用箇所 | [`improvement_path.py`](../../src/ai_game_player/improvement_path.py)（292〜304行） | [`light_adaptation.py`](../../src/ai_game_player/light_adaptation.py)（軽量経路だけ） |

どちらの`rollback`も、`src`内に呼出元がありません。
`evaluate_and_promote`も、`src`内に呼出元がありません。

### 確認した食い違い

次の3点は実行して確かめました。手順は[検証記録](../verification/issue-885-gate-contract.md)にあります。

1. **無関係な却下が、有効な評価を無効にします。** #532は、評価中に別の却下が1件確定すると`stale_evaluation`を返します。
2. **#532の差し戻しは往復します。** `rollback(scope)`を続けて呼ぶと、`old`、`new`、`old`と交互に切り替わります。差し戻した版が、評価なしで本番へ戻ります。
3. **#171の基準は弱められます。** 最小改善`1e-9`、許容低下`1.0`、最小件数1の`PromotionCriteria`を作れます。「強める方向にだけ変更する」はコメント上の前提です。

軽量経路の`acknowledge_publication`も世代を比べます（242行）。
ただし、軽量経路のGateで比較評価を呼ぶコードはないため、現状では1の影響を受けません。

## 共通契約

### 入力

| 項目 | 内容 |
|---|---|
| 対象キー | 何のChampionかを一意に決める値。#171は`component:scope`、#532はscope |
| 候補と現行版 | 内容hashで識別する不変の版 |
| 根拠 | 候補と現行版のhashに結び付いた測定。件数、群ごとの成果、故障数、資源 |
| 基準 | 型で固定した値。指紋または内容を監査から辿れること |
| 時刻 | UTC。呼出側かGateのどちらが決めたかを固定する |
| 公開の許可 | 実行中のruntimeでは、Modeの世代を確認する関数 |

外部の`passed`のような合否フラグは入力にしません。

### 判定

判定は次の順に行います。

1. 前提。現行版と対象の一致、根拠の鮮度を確かめます。失敗したら、ここで終わります。
2. 内容。件数、安全と故障、回帰、改善、資源を確かめます。
3. 公開。前提を再確認し、許可を得て参照先を原子的に切り替えます。

失敗した場合は、現行版を変えません。
理由は1件以上の固定コードの並びで表します。#532の単一の`reason`は、長さ1の並びとして扱います。

### 状態

共通の状態は`initialized`、`promoted`、`rejected`、`rolled_back`の4つです。
このうち#171の初期化と差し戻しは、今は`promoted`です。実装時に`initialized`と`rolled_back`へ直します。

### 理由コードの分類

| 分類 | 意味 | #171 | #532 |
|---|---|---|---|
| `precondition` | 対象や鮮度の前提が崩れた | `stale_champion`、`evaluation_mismatch`、`stale_evaluation`、`evaluation_in_future`、`not_initialized`※、`already_initialized`※ | `missing_champion`、`invalid_champion`、`invalid_challenger`、`invalid_initial_snapshot`、`already_initialized`、`scope_mismatch`、`snapshot_mismatch`、`stale_evaluation`、`stale_publication`、`champion_changed`、`challenger_changed` |
| `evidence` | 根拠が足りない、または壊れた | `insufficient_target_cases`、`insufficient_regression_cases`、`invalid_input`※ | `insufficient_knowledge`、`insufficient_cases`、`missing_evaluation_group`、`invalid_baseline_comparison`、`invalid_evaluation`、`invalid_publication_snapshot` |
| `safety` | 違反や故障が増えた | `target_failures`、`regression_failures` | `unsafe_or_failed_decision` |
| `quality` | 回帰した、または改善がない | `regression`、`no_target_improvement` | `quality_regression`、`no_target_improvement` |
| `resource` | 資源の上限を超えた | `resource_exceeded` | `latency_budget_exceeded`、`memory_budget_exceeded` |
| `rollback_target` | 戻す版がない、または使えない | `no_rollback_target`※ | `rollback_version_unavailable`、`invalid_rollback_snapshot` |

※は例外のコード（`PromotionError.code`）です。`PromotionDecision.reasons`には入りません。
本契約は伝え方を揃えません。呼出側の変更が大きいためです。分類の対応表だけを、例外のコードと結果の理由の両方に使います（U1）。
成功時のコード（`accepted`、`initial_baseline`、`validated_previous_snapshot`、`light_validation_v1`）は分類の対象外です。
軽量検証の却下理由（`last_prepare_reason`）は昇格の結果に含まれないため、対象外です。
状態ファイルの破損（`invalid_state`）は例外で伝え、判定の結果にしません。
分類関数は、コードと経路（例外か結果理由か）を受け取ります。例外専用のコード（`invalid_input`など）を結果理由の経路で受け取った場合は、例外にします。
知らないコードを分類しようとした場合は、例外にします。黙って成功扱いにしません。

### 昇格

- 参照先の切り替え、履歴、監査は1回の原子的な置換で確定します。
- 鮮度は「評価を始めた後に、参照先が変わっていないこと」で判定します。却下は参照先の変更に数えません。
- hashの一致だけでは判定しません。版がA、B、Aと戻る場合があるためです。参照先を変えた回数、または最後に変えた時刻を持ちます。
- 改善の計算とファイルの読み書きは、公開の許可の外で行います。許可の中は置換だけにします。

### 差し戻し

- 戻し先は、現行版より前の本番版です。続けて呼ぶと、さらに古い版へ戻ります。
- 差し戻された版は、戻し先の履歴に残しません。再び本番にするには、評価をやり直します。
- 版を指定した場合は、指定した版より後の履歴も取り除きます。
- 理由は`operator_request`、`regression_detected`、`safety_stop`のいずれかを必須にします。
- 戻し先のhashと期限を確かめます。使えない場合は現行版を保ちます。
- 差し戻しは安全側の操作なので、公開の許可（`run_if_allowed`の`PROMOTION`）を要求しません。停止中の`safety_stop`を妨げないためです。
- 差し戻しは参照先の切り替えだけを行い、学習や入力は始めません。読む側はStepの開始時に版を固定するので、実行中のStepの版は変わりません。

### 旧形式の読込み

- 既存の状態ファイルと監査は、読込み時に理由コードを上の分類表で分類します。保存済みの理由コード名は改名しません。
- 旧監査のイベントにはhashの連鎖がないため、連鎖の検査は新形式で書いたイベントから始めます。旧イベントは読み取り専用の履歴として扱い、連鎖の検査の対象にしません。
- 保存形式の版を上げる時（U2）に、旧状態を読み込んで新形式へ1回だけ書き直します。書き直しの前後で現行版のhashが一致することを確かめ、一致しない場合は上書きせず停止します。

### 監査の最小項目

操作、対象キー、変更前後のhash、理由の並び、基準の指紋、根拠の参照、時刻、通し番号を残します。
改ざんの検出には、直前のdigestの連鎖と、確定直後の状態のdigestを使います。
連鎖は署名ではありません。監査と状態をまとめて書き換える操作は検出できません。

## 安全条件

次の条件は共通化の前後で維持します。

- 合否フラグを外部から受け取りません。
- Safetyの規則と許可する操作の一覧は、昇格で変わりません。
- [#426](issue-426-aggressiveness.md)の更新積極度は、Gateの条件を弱めません。
- 件数、改善、回帰の基準は、既定値より弱くできないようにします（提案。現状は弱められます）。具体的には、`min_target_gain`は0.02以上、`max_regression_drop`は0.0以下、`min_target_cases`と`min_regression_cases`は10以上とし、範囲外は`PromotionError`で拒否します（U4。既定値は`challenger_promotion_models.py`の`PromotionCriteria`）。
- 資源の上限は、今のとおり用途に合わせて変えられます。
- Policyや基準の派生クラスで、判定を差し替えられないようにします。
- 状態ファイルが壊れている場合は上書きせず、静的な既定動作へ戻します。
- Modeの`evaluation_passed`は昇格の前提にすぎません。採否はGateが決めます。

最後の条件は、経路ごとに`record_evaluation`の値の意味が違うためです。
改善経路は#173の`signal == "escalate"`を渡し（`improvement_path.py`の288〜289行）、軽量経路は`True`を固定で渡します（`light_adaptation.py`の350〜352行）。

## 他の提案との関係

- **D19（PolicySnapshot #542の昇格Gate）。** [#800の提案](../architecture/self_improvement_loop.md)で、採否は未記録です。採用された場合は、本契約に従います。新しいGateを作る前に、#532の形を再利用できるかを確かめます。
- **D14（Quality-Diversity Archive）。** 同じく採否は未記録です。本契約は対象キーごとにChampionを1つとします。場面の特徴をキーに含めれば、Archiveを表せます。保持は子Eで決めます。
- **#756のArena条件。** #756は「実装しない」として閉じられています。#171のコメントにある条件は、本契約に入れません。

## 代替案

| 案 | 内容 | 採らない理由 |
|---|---|---|
| A. 1つのGateへ統合 | 状態ファイルと判定を共通化する | 対象と根拠の作り方が違い、移行の範囲が大きい |
| B. 何も揃えない | 現状のままにする | 差し戻しの往復と、無関係な却下の影響が残る |
| C. 基底クラスを作る | 継承で手順を共有する | 判定の差し替えの入口ができる。#532は派生Policyを拒否している |
| D. 契約と小さな型を共有（採用） | 状態、分類、試験を揃える | 実装の重複は残るが、保存形式の変更が小さい |

## 試験

実装時に、2つのGateへ同じ契約試験を当てます。

| 条件 | 確かめること |
|---|---|
| 理由の分類 | 両Gateの全コードが1つの分類に対応し、未知のコードは例外になる |
| 鮮度 | 評価中に別の候補の却下が確定しても昇格でき、評価の後に昇格または差し戻しが起きると拒否する |
| 差し戻し | 2回続けて呼んでも、差し戻した版へ戻らない |
| 基準の下限 | 既定値より弱い基準を拒否する |
| 公開の許可 | 許可が拒否した場合、参照先と監査が変わらない |
| 監査 | 途中のeventの削除と差し替えを読込時に検出する |
| 移行 | 旧形式の状態ファイルを読め、差し戻しと昇格ができる |

## 実装の子単位

| 順 | 単位 | 主な対象 | 依存 |
|---|---|---|---|
| U1 | 状態と理由分類の型、対応表、#171の状態名の修正 | 新規の`promotion_contract.py`、`challenger_promotion*.py` | なし |
| U2 | #532の鮮度を参照先の変更回数へ変える | `knowledge_promotion.py`（保存形式の版を上げる） | なし |
| U3 | #532の差し戻しを契約に合わせ、理由を必須にする | 同上 | U1、U2 |
| U4 | #171の基準の下限 | `challenger_promotion_models.py` | なし |
| U5 | #532の監査の連鎖と最小項目 | `knowledge_promotion.py` | U2 |
| U6 | 公開の許可を#532の比較評価へ追加（差し戻しには追加しない） | `knowledge_promotion.py` | U3 |

U2・U3・U5は同じファイルを変えるため、直列に進めます。
U1とU4はどちらも`challenger_promotion_models.py`を変えるため、直列に進めます。

### #866の子Issueへの影響

| 子 | 影響 | 根拠 |
|---|---|---|
| C（PriorとAdapterの統合） | 直接の影響はありません | #866のD5では、priorの結果はBuilderと既存のGateを通ります。本契約はGateの入力の作り方を変えません |
| D（原本の忘却） | retention holdの対象が変わります | 差し戻した版は履歴から外れます。「rollback履歴が参照する版」に含めません。公開と削除の排他（D6の6）は維持します |
| E（履歴の保持） | 履歴の意味が変わります | 履歴は「戻せる版」だけになります。外れた版は子Eの保持期限の対象です。上限は両Gateとも32、監査は128です |

親の#866は、依存順に「結果次第でE・Cに影響」と書いています。
Cを影響なしとしたのは、上の根拠のためです。

## 未決事項

- 差し戻した版を再び使いたい場合に、評価なしの復帰を別の操作として設けるか。本設計の既定は「設けない」です。
- D14とD19の採否（#800）。
- 軽量経路はmemory上の版（`_active`）を持つため、Gateの差し戻しだけでは実行中のSessionに反映されません。通知の方法はU3で決めます。
- 軽量経路の検証を、本契約の根拠として扱う範囲。比較Replayを行わないため、比較評価の合格とは呼びません。
