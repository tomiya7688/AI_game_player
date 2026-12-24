# Issue #385 Fuzzy Screen Condition Matcher: 曖昧な画面条件を3値で判定する

- Spec-Status: READY
- Depends-On: #384（Condition List Coreの`MatchResult`契約）。#215（Scene Matcher）は未実装のため、Scene候補は外部から受け取る
- Decision-Gaps: 下の「未決事項」を参照
- Parent: #383（Session Completion Parent）
- 最終確認日: 2026-12-25

## 要約

- 目的: 「こういう画面になったら」という曖昧な条件を、完全一致に頼らず「成立・未成立・不明」で判定します。
- 状態: 入力契約と軽量な根拠の統合までを実装しました。意味判定ProviderとSession接続は未実装です。
- 実装: [入力契約と結果](../../src/ai_game_player/screen_condition_model.py)、[判定](../../src/ai_game_player/screen_condition_matcher.py)。
- 試験: [tests/test_screen_condition.py](../../tests/test_screen_condition.py)。
- 関連: [Condition List Core](issue-384-condition-list.md)。

## 現状調査

| 既存の部品 | 使い方 |
|---|---|
| `MatchResult`、`evaluate_condition_list`（#384） | 出力先として再利用します。連続frameの確定は#384が行います。 |
| `PerceptualHasher`（dHash） | 画面例との類似度に再利用します。 |
| `ScreenSimilarity.compare` | 使いません。`screen_id`や寸法が違うと0になり、参照例の比較に合わないためです。 |
| `FrameAnalyzer`の`features` | `perceptual_hash`、`ocr_candidates`、`detected_elements`を読みます。 |
| Scene Matcher（#215） | 未実装です。`SceneCandidate`を引数で受け取ります。 |
| `evidence_fusion.py` | 使いません。1つの認識値への投票で、信頼度表と`game_id`が必要です。反証と3値を表せません。 |
| `outcome_fusion.py` | 使いません。行動の成否を扱うためです。 |

## 入出力

入力は`ScreenCondition`と`ScreenObservation`、任意の`SceneCandidate`です。条件の手がかりはすべて任意で、最低1種類が必要です。

| 項目 | 意味 | 上限 |
|---|---|---|
| `condition_id` | #384の`matcher_id`に対応させる識別子 | `[a-z][a-z0-9_]*`、64文字 |
| `description` | 自然文 | 500文字 |
| `examples` | 画面例のperceptual hash（`from_frame`で作成。画素は保持しません） | 8件 |
| `ocr_hints` / `scene_hints` / `ui_hints` | 文字、Scene識別子、要素の`element_type` | 各16件、2〜80文字 |
| `roi` | OCRと検出要素を絞る矩形（幅と高さが正で、中心が内側の項目だけ） | 画面例とは併用不可 |

不正な条件は作成時に`ValueError`で拒否します。`MatchProfile`も、判定の閾値が0以下などの不正な値を拒否します。

出力は`ScreenMatch`です。状態、確信度、理由、正負の根拠（出所つき）、profileの版、`screen_id`を持ちます。根拠には画面の生の文字を含めません。`to_match_result()`は成立を`True`、未成立を`False`、不明を`None`（確信度0）にします。

## 手順

1. 指定された手がかりの種類ごとに、根拠を1件作ります。向きは正・負・中立・確認不能です。

| 根拠 | 正 | 負 | 中立 | 確認不能 |
|---|---|---|---|---|
| 画面例 | 類似度0.90以上（強さは類似度） | 0.65以下 | その間 | hashが無い・不正・単色に近い |
| OCR | hintを含む（0.9×OCR確信度。確信度が無い`ocr_text`は0.8） | なし | 見つからない | 文字が無い |
| UI | 種類が一致（0.6×要素の確信度） | なし | 見つからない | 要素が無い |
| Scene | hintと一致（候補の確信度） | 別Sceneで確信度0.8以上 | 別Sceneで0.8未満 | 候補が無い |
| 自然文 | なし | なし | なし | Provider未接続 |

2. 強さ0の正・負の根拠は中立にします（件数と加点に数えません）。正と負が両方あれば不明にします。
3. 正だけなら、最大の強さに、追加の正の根拠1件ごとに0.05を足します。0.8以上なら成立です。
4. 全ての根拠が負の時だけ未成立にします（確信度は画面例0.8、Sceneは候補の確信度）。手がかりはORのため、1つでも確かめられないものがあれば不明です。
5. それ以外は不明にします。

複数frameの確定は、`to_match_result()`を`SessionSignals.matchers`へ入れて#384に任せます。

## 意味判定Provider

`SemanticScreenProvider`（Protocol）だけを定義します。matcherは呼びません。自然文だけの条件は常に不明になり、根拠に`semantic_provider_not_connected`が残ります。接続する時も、Providerの自己申告だけを確信度にしない扱いが必要です。

## 受入条件と試験

| 受入条件 | 試験 |
|---|---|
| 自然文だけの条件を表現できる | `test_description_only_is_unknown` |
| 画面例だけ、自然文と画面例で表現できる | `test_example_only_tolerates_small_difference`、`test_description_with_example` |
| OCR hintは任意 | 画面例だけ・Sceneだけの試験 |
| confidence/evidence/provenanceがある | `test_trace_is_serializable_without_screen_text` |
| 完全一致が不要 | 3bit違いのhashが成立する試験 |
| 低確信度と不明を表現できる | 中間の類似度、弱いOCR、衝突、不正なhashの試験 |
| 複数frameの確定を#384へ渡せる | `test_condition_list_confirms_over_frames` |
| fixture testがある | 上の全試験（実時間・ファイル・ネットワークに依存しません） |
| 重複実装しない | 「現状調査」のとおり再利用します |

## 完了条件

新しい試験と`test_data_inventory`、日本語コメント検査、生成文書の検査が終了コード0であることです。

## 代替案

- 根拠の確率的な積（noisy-OR）: 根拠どうしが独立とは言えず、確信度が過大になるため採りません。
- OCR hintが無いことを反証にする: 読み落としで誤って未成立になるため採りません。
- 画像そのものを保持する比較: 画面の保存が増えるため、hashだけにします。

## 未決事項

- 閾値と強さ（`screen-match-v1`）は実ゲームで測っていません。実測して版を上げます。
- dHashは色と細部を区別しません。そのため、配置の似た別画面でも一致する可能性があります。
- OCR hintは部分一致です。`LOGIN`がメニューの`Login bonus`にも一致します。
- 自然文がある条件は、画面例が一致すれば成立にします。自然文は評価していないことが根拠に残ります。
- OCRの候補は単語ごとのことがあります。空白を含むhintは一致しない場合があります。
- OCR・UI・自然文を含む条件は、未成立になりません。そのため`expect: false`の規則は発火しません。#386で接続する側が前提にします。
- 単色に近い暗い画面は、画面例を作れないことがあります（`MIN_HASH_BITS`）。
- Scene Matcher（#215）の実装後に、`SceneCandidate`の形を合わせます。

## 範囲外・残件

- 意味判定Providerの実装と接続。
- Session制御（`SessionSignals`の組み立て）への接続と行動の実行（#386）。
- 条件のJSON読込・保存、編集画面とAdvanced UI（#387）。
- 画面例へのROI適用（切り出し領域のhashが必要です）。
- 実ゲームでの確認。

## 賢者ミスクへの寄与

利用者は「だいたいこんな画面」という指定で、遊びの区切りを伝えられます。根拠が足りない画面では終了や再起動を確定しないため、賢者ミスクが誤った画面で遊びを打ち切ることを防ぎます。根拠は後から人間が確かめられます。
