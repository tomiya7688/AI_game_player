# Issue #562 先行Stage/前Actionを次のRecognition/Decisionへ反映するAdapter

## 要約

- 目的: #561のHint Contextを、次の認識Method・OCR ROI・候補順位への反映案に変換する純粋なAdapterを作る。
- 状態: 縦切りの1本目。新規モジュールの関数だけを作り、実行経路（ActionCandidate・planner・run_control・認識の呼出し）には配線しない。
- 最終確認日: 2026-12-28
- 関連: [#561 Hint Context](issue-561-hint-context.md)、Issue #562、元Issue #408

## 問題と目標

#408の手法は、先行Stageの情報を次の認識と候補選択へ反映することを求める。
#561で型と鮮度検査は作ったが、それを認識・候補順位へ変える層がなかった。

目標は次の3点。

1. 鮮度が有効なHint Contextだけを反映し、無効なら何も反映しない。
2. HARD制約で候補を落とさない。真の候補を誤って消す経路を残さない（unfiltered path）。
3. Over-filter（ほぼ全候補がHARDで外れる状態）を検出し、再観測と追加検出器を要求できる形にする。

## 採用案と代替案

採用案は、#561の`check_freshness`と`apply_hints`を再利用する純粋関数`build_refinement_plan`である。

- `check_freshness`が`ACCEPTED`以外を返したら、入力順・提案なし・要求フラグなしで返す。
- 順位は`apply_hints`に`safety_blocked=frozenset()`と「SOFT項目だけを持つ複製Context」を渡して求める。除外はゼロになり、Soft順位の計算だけが残る。
- HARD項目の効果（外れる候補と理由）は、全項目を持つContextで`apply_hints`を呼んだ`excluded`を注記として返す。主リストには載せない。

代替案として、`apply_hints`の`excluded`をそのまま候補の除外に使う案を検討した。
この案は#561のHARD ROI・EXCLUDEが真の候補を消す危険を残すため採らなかった。

## 処理の流れ

```mermaid
flowchart TD
    A[入力: 候補・安全ブロック・HintContext・now_ms・期待版・現世代] --> B{check_freshness}
    B -- ACCEPTED以外 --> C[入力順のまま返す。提案なし・要求なし]
    B -- ACCEPTED --> D[SOFT項目だけでSoft順位を計算]
    D --> E[HARD違反候補を注記（除外しない）]
    E --> F[MODAL内の候補を先頭寄りへ]
    F --> G{残り0件、またはHARD違反の割合がOVERFILTER_RATIO以上か}
    G -- はい --> H[reobserve・extra detectorを要求]
    G -- いいえ --> I[認識Method・ROI提案を作る]
    H --> I
```

写像は次のとおり。

| 入力 | 反映先 | 制約 |
| --- | --- | --- |
| DETECTOR項目（detector_ref） | 次の認識方法の提案 | SOFTのみ（HARD不可） |
| ROI項目（box） | OCR ROIの提案 | HARDでも候補を除外しない |
| MODAL項目（box） | 前面の重なりに対する優先（順位） | 順位だけ |
| SOFT INCLUDE・PRIORITY・GOAL_REF | 候補順位 | 順位だけ。除外・復活しない |
| SOFT EXCLUDE | 減点 | 除外しない |
| HARD ROI外・HARD EXCLUDE | 注記（demoted） | 候補は残す |

## 型

- `RefinementPlan`（凍結dataclass）: 鮮度判定・反映の有無・候補順位・注記・検出器参照・ROI・MODAL・要求フラグ・Trace値を持つ。

## Trace

- Context項目数（`item_count`）と、HARDが想定する除外候補数（`hard_demoted_count`）を返す。
- 候補の削減率は、本縦切りでは常に0（除外しない）。`excluded`には安全ブロックだけが入る。

## 不変条件

- 出力の候補ID集合と件数は入力と一致する（並べ替えのみ）。
- 鮮度が有効でない場合、提案は空で、順位は入力順のまま。
- 安全ブロック（`safety_blocked`）はHintで覆せない。
- Soft項目は順位だけを変え、低confidenceのSoft EXCLUDEは候補を消さない。
- 時計は読まない。`now_ms`は引数で受け取る。

## Over-filter の閾値

- HARD違反の候補数 / 残り候補数（安全ブロック以外）が`OVERFILTER_RATIO`（0.8）以上なら、`reobserve_requested`と`extra_detector_requested`を立てる。ちょうど0.8で要求する。
- 残り候補が0件（全件が安全ブロック、または入力が空）の時も要求する。候補が残らないため、再観測が必要になる。

## Fidelity Matrix（#408との対比）

| #408の要求 | 本Issue（#562）での扱い | 状態 | 検証 |
| --- | --- | --- | --- |
| Scene→認識Method | DETECTOR項目を次の認識方法の提案へ写す | 実装（提案のみ） | 試験 |
| UI Region→OCR ROI | ROI項目のboxをOCR ROIの提案へ写す | 実装（提案のみ） | 試験 |
| 前Action→modal priority | MODAL項目の内側の候補を順位上位へ | 実装（順位のみ） | 試験 |
| 前Outcome→失敗Action低優先 | 自由文から失敗を判定しない。上流がSOFT EXCLUDE/PRIORITYで表す前提 | 後回し | 未実装 |
| Goal→Candidate Ranking | SOFT PRIORITY・GOAL_REFの重みで順位づけ | 実装（順位のみ） | 試験 |
| 候補のhard dropを避ける | HARDは注記にとどめ、候補を残す | 実装 | 不変条件試験 |
| Over-filter時のreobserve/extra detector | 閾値以上で要求フラグを立てる | 実装（要求のみ） | 境界試験 |
| 実Live/Headless Stageで効果 | 配線しない（#499/#500のCoverage fallbackを上書きしない） | 後回し | 未実施 |
| Decision Contextサイズ・候補削減率 | Trace値は返す。削減率は0 | 一部（削減率は配線後） | 試験 |
| p50/p95の測定 | 後回し。壁時計の閾値はテストで使わない | 後回し | 未実施 |
| User command/OS Key・allowed target・Privacy・Safety hard rule | 安全ブロックを覆さず、HARDの出所も変えない | 維持 | 試験 |

## テスト

- `tests/test_hint_refinement.py`で、鮮度の各判定、HARDの注記、Softの順位、MODALの優先、Over-filterの閾値、不変条件、候補の重複例外を確認する。
- 壁時計の閾値は使わない。

## 未決事項

- 前Outcomeの失敗判定の表現（上流のSOFT EXCLUDE/PRIORITYとしての表し方）。
- 実配線の位置（認識・ActionCandidate・planner）と、p50/p95の計測方法。
- `OVERFILTER_RATIO`の既定値は実機データで見直す。
