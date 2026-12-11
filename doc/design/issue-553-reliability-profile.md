<!-- textlint-disable -->
Spec-Status: DONE
Depends-On: #187（校正器）、#409（Utility推定）、#441（Method登録）はいずれも未実装。値は呼出し側が渡し、無い値は「不明」「未校正」のまま扱います
Decision-Gaps: なし
Parent: #407
Last-Checked: 2026-12-11
<!-- textlint-enable -->

# Issue #553 手法の信頼度プロファイルと、証拠の相関グループ

## 要約

同じ画面を複数の認識手法で読むと、似た結果が何件も出ます。これを独立した証拠として数えると、自信を持ちすぎます。この変更は、後段の統合（#554）が使う2つの型を作ります。1つは「どの手法が、どの種類の問題で、どれだけ当たるか」の表です。もう1つは「どの証拠が同じ出所か」のグループです。状態は、型と検索とグループ化の実装まで（実行経路への接続は#555）です。

## 成果物

- `src/ai_game_player/method_reliability.py`（新規）
- `tests/test_method_reliability.py`（新規）

## 現状調査

- `belief_contract.BeliefEvidenceRef`は、`correlation_id`（同じ観測に由来する票をまとめるID）と`frame_id`を持ちます。今回の相関グループは、このIDを同じ意味で使います。
- `knowledge_scope.validate_identifier`が、識別子の形式（小文字・数字・`_.:-`、128文字まで）と認証情報の混入を検査します。再利用します。
- `light_utility.update_utility`は手法ごとの時間と成果の移動平均です。#409の本体ではないため、今回は依存しません。
- `decision_reliability`は1回の候補選択の検査結果で、手法の信頼度とは別の概念です。
- 校正器と手法登録の実装はありません。

## 入出力

識別子はすべて`validate_identifier`で検査します。数値は`int`か`float`（`bool`は不可）で、有限値だけを受け付けます。違反は`ValueError`です。

### `TaskCategory`（文字列Enum）

`text` / `numeric` / `icon` / `region` / `scene` / `transition` / `semantic` / `action_selection`

### `ReliabilityKind`（文字列Enum）

- `declared`: 事前に決めた値。測っていません。
- `measured`: 実測値。校正していないので確率ではありません。
- `calibrated`: 校正の版がある実測値。この種類だけを確率として扱えます。
- `unknown`: 該当するプロファイルがありません。値は`None`です。

### `MethodKey`（frozen dataclass）

| フィールド | 型 | 条件 |
| --- | --- | --- |
| `method_id` | str | 識別子 |
| `method_version` | str | 識別子 |
| `source_id` | str | 識別子（提供元） |
| `model_id` | str または None | 識別子 |
| `preprocessing_id` | str または None | 識別子 |

### `MethodReliabilityProfile`（frozen dataclass）

| フィールド | 型 | 条件 |
| --- | --- | --- |
| `method` | MethodKey | 必須 |
| `task` | TaskCategory | 必須 |
| `base_reliability` | float | 0以上1以下 |
| `game_id` | str または None | Noneは全ゲーム |
| `scene_id` | str または None | Noneは全場面。指定するなら`game_id`も必須 |
| `measured_reliability` | float または None | 0以上1以下 |
| `sample_count` | int | 実測値がある時は1以上、無い時は0 |
| `calibration_id` | str または None | 指定できるのは実測値がある時だけ |
| `latency_ms` | float または None | 0以上 |
| `cost_units` | float または None | 0以上 |

`schema`は`method-reliability-profile/v1`です。`to_dict()`で全フィールドを辞書にします。

### `ResolvedReliability`（frozen dataclass）

`kind: ReliabilityKind`、`value: float | None`、`profile: MethodReliabilityProfile | None`。プロファイルが無ければ`unknown`と値なしだけを許します。プロファイルがあれば、そこから導いた由来と値に一致しない組み合わせは`ValueError`です。

### `MethodReliabilityTable`（frozen dataclass）

- フィールドは`version: str`（識別子）と`profiles: tuple[MethodReliabilityProfile, ...]`です。
- プロファイルは256件までです。超えたら`ValueError`で、黙って切り捨てません。
- 同じ`(method, task, game_id, scene_id)`が2件あれば`ValueError`です。
- `resolve(method, task, *, game_id=None, scene_id=None) -> ResolvedReliability`

### `MethodEvidence`（frozen dataclass）

| フィールド | 型 | 条件 |
| --- | --- | --- |
| `evidence_id` | str | 識別子。元のOCR/UI結果を指す参照です |
| `method` | MethodKey | 必須 |
| `task` | TaskCategory | 必須 |
| `game_id` / `scene_id` | str | 識別子 |
| `frame_generation` | int | 0以上。`bool`は不可 |
| `turn` | int | 0以上。`bool`は不可 |
| `captured_at_ns` | int | 0以上。`bool`は不可 |
| `frame_id` | str または None | 画面から得た証拠だけが持ちます |
| `score` | float または None | 0以上1以下。手法が自分で申告した値です |
| `calibration_id` | str または None | `score`がある時だけ指定できます |
| `roi` | tuple[int, int, int, int] または None | `(left, top, width, height)`。left/topは0以上、width/heightは1以上 |
| `correlation_id` | str または None | `BeliefEvidenceRef.correlation_id`と同じ意味 |
| `cost_ms` | float または None | 0以上 |

`score`は自己申告の値で、`MethodReliabilityProfile`の信頼度とは別の欄です。`declares_calibration`は`calibration_id`がある時だけ真です。これは呼出し側の申告で、この部品は校正の真偽を確かめません。確率として使う側（#554）は、信頼する校正器（#187）の版と照合してから使います。`schema`は`method-evidence/v1`で、`to_dict()`を持ちます。

### `CorrelationGroup` と `CorrelationResult`（frozen dataclass）

- `CorrelationGroup(correlation_id: str, evidence_ids: tuple[str, ...])`。`evidence_ids`は昇順です。
- `CorrelationResult(groups: tuple[CorrelationGroup, ...], stale_ids: tuple[str, ...])`。`groups`は先頭の`evidence_ids`の昇順、`stale_ids`は昇順です。

## 手順

### 信頼度の検索

1. `method`の5項目と`task`がすべて一致するプロファイルだけを候補にします。版・モデル・前処理が違えば別の手法です。
2. 次の順で最初に見つかったものを使います。`(game_id, scene_id)`の一致、`(game_id, None)`、`(None, None)`。
3. 見つからなければ`kind=unknown`、`value=None`、`profile=None`を返します。0や0.5で埋めません。
4. 見つかれば、実測値と`calibration_id`の両方がある時は`calibrated`、実測値だけの時は`measured`、無い時は`declared`です。`value`は、`declared`では`base_reliability`、他では`measured_reliability`です。
5. `scene_id`だけを指定した検索は`ValueError`です。

### 相関グループ化

関数は`group_evidence(evidence, *, current_frame_generation) -> CorrelationResult`です。

1. 入力が256件を超える、`MethodEvidence`以外がある、`evidence_id`が重複する場合は`ValueError`です。
2. `current_frame_generation`と違う世代の証拠はグループから除き、`stale_ids`へ並べます。
3. 次のどれかに当たる2件は同じグループです。推移的にまとめます。
   - 両方の`correlation_id`があり、同じ値。
   - 両方の`frame_id`が同じ値で、次のどちらか。`model_id`が両方あって同じ値。`method_id`が同じ値。
   - 両方の`frame_id`が`None`で、`turn`が同じで、`method`の5項目がすべて同じ。
4. `frame_id`の一致を比べる時は、`game_id`と`scene_id`も一致していることを条件にします。
5. グループの`correlation_id`には、仲間が持つ`correlation_id`の最小値を使います。どの仲間も持たない場合は、`corr-`と、`evidence_ids`を改行でつないだ文字列のSHA-256の先頭32文字です。このIDが入力のどれかの`correlation_id`と同じ場合は、IDをもう一度ハッシュして重ならない値にします。
6. 1件だけの証拠も、1件のグループにします。元の証拠は削りません。

迷う場合はまとめる側に倒します。分けすぎると同じ出所を別々に数え、自信が上がるためです。

グループは「同じ出所」を表すだけで、同じ対象を述べているとは限りません。`task`や`roi`が違う証拠も同じグループに入ります。割り引きは、同じ対象への票の中で行います（#554）。違う`correlation_id`を持つ仲間が推移的にまとまる場合も、各証拠の元のIDは残ります。

限界があります。`model_id`と`correlation_id`を持たない別々の手法は、同じ画面を読んでいても別の出所とみなします。呼出し側は、共通の出所がある証拠にどちらかを渡します。

### 失敗時

入力の違反は`ValueError`です。この部品は画面とOS入力を扱いません。安全検査を上書きする値もありません。

## テスト

`tests/test_method_reliability.py`の`unittest.TestCase`で書きます。

| 受入条件（#553） | テスト |
| --- | --- |
| task/sceneで異なるProfileを選べる | `test_resolves_different_profiles_by_task_and_scene`、`test_falls_back_from_scene_to_game_to_global` |
| 同じFrame/Modelの証拠を束ねる | `test_groups_same_frame_and_model`、`test_groups_same_frame_and_method`、`test_grouping_is_transitive`、`test_groups_by_explicit_correlation_id`、`test_does_not_group_different_frames` |
| 自己申告と実測を区別する | `test_declared_measured_calibrated_are_distinct`、`test_calibration_is_declared_only_with_calibration_id` |
| 否定例（未知・雑音・誤り・古い画面） | `test_unknown_method_or_version_stays_unknown`、`test_stale_generation_is_listed_not_grouped`、`test_rejects_invalid_values`、`test_rejects_duplicates_and_over_capacity` |
| p50/p95と資源 | `test_lookup_and_grouping_stay_within_budget`（256件で各100回。p95が検索50ms未満、グループ化500ms未満） |

## 賢者ミスクへの寄与

人間に近さの判定基準のうち、「観測」を直接は変えません。基盤です。同じ画面の読み取りを何回数えても自信が増えない形にして、後段の判断が「分かっていないこと」を分かるようにします。判定基準の反例（内部状態の裏口、利用者入力のGoal化、特定ゲーム専用の分岐）は導入しません。

## 代替案と不採用理由

- 手法ごとに固定の重み表をコードに書く案: 場面ごとの得意分野と版の違いを表せないため不採用です。
- 該当なしを0.5にする案: 測っていない値が確率のように見えるため不採用です。
- `BeliefEvidenceRef`をそのまま使う案: 信念推定の文脈（`BeliefContext`）が必須で、OCR/UIの段では用意できないため不採用です。`correlation_id`の意味は合わせます。

## 範囲外・残件

- 重みを使った統合と衝突の扱い（0.6×2件が0.84にならないことの確認を含む）: #554
- OCR/UIの結果から`MethodEvidence`を作る接続、Trace記録: #555
- 校正器: #187、Utility推定: #409、手法登録: #441

## 完了条件

- 上の表のテストがすべて通ります。
- 追加した宣言にJSON風の日本語コメントがあります。
- `ruff check`と`ruff format --check`が追加ファイルで通ります。
- `python tools/generate_docs.py --check`が通ります。
