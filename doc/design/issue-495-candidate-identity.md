# 候補の同一性ガード（CandidateIdentityGuard）仕様（#495）

## 要約

- 目的: `CandidateMerger`が「同じIDなら同一対象」と無条件に統合する誤りを廃し、別の画面要素を同じ候補として実入力へ結び付けない。
- 状態: 実装済み（Spec-Status: READY を実装）。候補UIへの理由表示は接続済み。Traceへの理由記録は後続。
- 最終確認日: 2026-12-06
- 親ページ: [architecture目次](../architecture/README.md)
- 関連: Issue [#495](https://github.com/tomiya7688/AI_game_player/issues/495)・[権限分離の正本](../architecture/autonomous_player_goal_authority.md)（候補の出所と採否の境界）

## 仕様

- 新規`src/ai_game_player/candidate_identity.py`: `CandidateIdentity`・`MergeContext`・`CandidateMergeReport`・`ground_pair`。
- `CandidateMerger.merge_detailed(automation, ocr, image, context=None)`を追加する。既存の`merge`と`merge_with_sources`は、衝突と拒否を除いた候補だけを返す互換アダプタです。どちらも省略可能な`context`を受け取り、`merge_detailed`へ渡します。
- `ground_pair`は`SAME`・`DIFFERENT`・`AMBIGUOUS`を返し、IDは判定に使わない。
  - 座標系・Frame・世代が両方既知で食い違う場合は`AMBIGUOUS`。入力元の世代が違う候補は統合せず拒否する。
  - 種別が違えば`DIFFERENT`。
  - 矩形の重なり率が閾値（既定0.5）以上、または中心距離が既定20px以内で、両方に文字があれば正規化後に一致する場合だけ`SAME`。重なっても文字が食い違えば`DIFFERENT`。
  - 位置の証拠がない候補（キー操作など）は統合しない。
- 同じ`action_id`が異なる対象として複数残る場合は、全てを`collisions`へ退避し、最終許可候補を0件にする。別IDの自動生成はしない。
- 異IDで同一対象と判定した候補は統合し、出所（`sources`）と元ID（`origin_ids`）を全て保持する。
- 上限は128候補・16,384比較。超えると全候補を保留し`reason`を`unknown/capacity`とする。NaNなど不正な座標は`rejected`に理由付きで入れる。
- `reason`は固定語彙。
  - 統合可: `ok`
  - 衝突: `collision/same_id_different_target`
  - 不明: `unknown/ambiguous_identity`、`unknown/capacity`
  - 棄却: `rejected/invalid_geometry`

## 入力検証と複数SAMEの規則（#1021）

- `ground_pair`は、`proximity`が0以上の整数（boolを除く）でない場合と、`iou_threshold`が0以上1以下の数（bool・NaNを除く）でない場合に`ValueError`を投げます。
- `valid_bbox`は、長さ4で4値がすべて整数（boolを除く）の矩形だけを有効とします。float・None・文字列を含む矩形は無効です。`CandidateMerger`は、無効な矩形と数値でない中心座標（`TypeError`）を例外にせず`rejected/invalid_geometry`へ入れます。
- 1候補が既存の複数グループとSAMEになる場合の規則（現在の挙動）: 候補は、先に作られたグループ（入力順に自動操作・文字認識・画像）1つだけへ統合します。他のグループとは統合せず、グループ同士も統合しません。後続のグループは別候補のまま残ります。
  - 統合先は、先頭から照合して最初に全メンバーがSAMEとなったグループです。それ以降のグループとは照合しません。
  - 元IDが重なる場合の衝突判定は、この結果のグループごとに従来どおり行います。
  - 代表の選択は入力元の優先度（自動操作、文字認識、画像の順）で、同じなら信頼度の高い方です。
- 未決事項: 複数のグループにまたがる候補を、統合・衝突・棄却のどれにするかは未決です。現在の挙動は`test_incoming_matching_multiple_groups_merges_into_first_only`で固定しています。

## 統合は1回だけ

統合で外した候補が、後の処理で戻らないようにします（[#967](https://github.com/tomiya7688/AI_game_player/issues/967)）。

- 問題: GUIの画面準備は統合と除外を済ませた候補を`MemorySource`へ登録します。`DecisionPipeline`がそれを未統合とみなして観測の認識文字・画像候補をもう一度統合すると、衝突相手や上限超過の原因になった候補がなくなるため、外した候補が許可候補に戻ります。
- 採用案: 統合済みの候補を返すsourceは`candidates_are_merged = True`を持ちます。`DecisionPipeline`はその候補をそのまま判断に使います。画面に表示した許可候補と、判断に使う候補が同じになります。
- 追加のOCR結果（`ocr_texts`）を統合済みの候補へ指定した場合は、`ValueError`で拒否します。混ぜると外した候補を戻せるためです。
- 未統合のsource（JSON観測など）は、従来どおりPipelineが1回だけ統合します。
- 不採用案: `MemorySource`が統合前の自動操作候補を保持して、Pipelineで再計算する方法は、同じ結果になるべき統合を2か所で保つ必要があるため選びません。観測の`features`から候補を消す方法は、他の読み手がいるため選びません。

## 処理の流れ

```mermaid
flowchart TD
    A[入力: automation / ocr / image] --> B{候補数 <= 128}
    B -- いいえ --> C[全保留: unknown/capacity]
    B -- はい --> D[幾何検証]
    D -- 不正 --> E[rejected]
    D -- 正常 --> F[既存候補とground_pair]
    F -- SAME --> G[統合し出所と元IDを保持]
    F -- AMBIGUOUS --> E
    F -- DIFFERENT --> H[別候補として追加]
    G --> I{同IDが複数残るか}
    H --> I
    I -- はい --> J[collisionsへ退避し許可候補から除外]
    I -- いいえ --> K[許可候補]
```

## テスト

`tests/test_candidate_identity.py`と既存`tests/test_candidate_merger.py`で次を検証します。

- 同ID別位置・同ID別種別の衝突
- 別ID同対象の統合と元ID保持、同文字別位置の独立
- 世代・座標系不一致、文字衝突、座標なし候補、NaN
- 上限超過、比較回数の上限

## 制約と未決事項

- 呼び出し元（`application_workflow`・`pipeline`）は、観測から作った`context`を渡します。ただしautomation候補には出所の文脈がないため、食い違い検出は実質的に未発動です（下記の#853）。
- 衝突・拒否理由のTrace記録と、p50/p95の実測は後続で扱います。
- #853（一部実装）: 新しい候補は、統合済みグループの全メンバーの証拠と照合します。全員がSAMEのときだけ統合し、1人でも食い違えば曖昧として保留します。
  - 比較回数はメンバー数だけ増えますが、総比較はn(n-1)/2回以下で、上限を超えません。
  - 矩形の重なり判定は、IoU閾値より先に行います。画像由来を含まず、両方に矩形があって重ならない候補は、中心が近くても統合しません。
- #853（接続を実装）: `merge_context_from_features`が、観測のcapture情報から入力元ごとのMergeContextを作ります。
  - 読む項目は`capture_region.coordinate_space`、`capture_metadata.frame_id`、`source_generation`です。
  - `application_workflow`と`pipeline`が、この文脈を`merge`と`merge_with_sources`へ渡します。
  - OCRと画像は同一Frameの解析結果なので文脈を付けます。`ocr_texts`を外部指定した場合は別Frameの可能性があるため、OCRには付けません。
  - automationは観測に出所の情報がないため、文脈を付けません。未指定の入力元は食い違い判定の対象外です。
  - 現状はOCRと画像が同じ値になるので、食い違いが検出されるのは、automation候補が出所の文脈を持つようになってからです。
- #853（候補UIの理由表示を実装）: 統合で外した候補を、`describe_withheld`が表示用の一覧にします。
  - 各項目は`action_id`・`label`・`status`（`withheld`固定）・`reason`・`explanation`・`sources`です。
  - 候補数の超過は、候補ごとではなく1件にまとめます。
  - 一覧は`PreparedObservation.withheld`と`PreparedSessionStep.withheld`で運び、画面の評価欄に評価結果と並べて表示します。
  - 表示専用です。操作候補、判断の保存先（memory）、候補の説明には渡しません。
- #853（未実装）: Traceへの理由記録、automation候補の出所文脈、ラベル空で矩形のない近接候補の扱いは、後続で扱います。
