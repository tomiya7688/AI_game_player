# Issue #683 変更前後の観測参照・要素・coverageを不変Snapshotへ正規化する

- Spec-Status: READY
- Depends-On: なし（`models.py`、`frame_stream.py`、`observation_service.py` の型を読むだけで、変更しない）
- Decision-Gaps: none
- Parent: #680 / #644

## 要約

- 目的: 操作前後の観測を、後から変わらない `ChangeSnapshot` に正規化し、後続（#687 の操作後の画面境界）が測定値だけで判断できるようにする。
- 状態: 実装中。純粋な変換層だけを作り、パイプライン・Runtime・意味づけへは接続しない。
- 最終確認日: 2026-12-23
- 関連: #683（本件）、#687（操作後の画面境界）、#691（認識の見落とし率の測定）、`src/ai_game_player/change_snapshot.py`、`tests/test_change_snapshot.py`

## 賢者ミスクへの寄与

操作の前後を比べる時に、「どの画面を、いつ、どこまで見て比べたか」を型で固定します。時刻・frame順序・観測範囲が不明な時は、0や現在時刻で埋めず「不明」と記録します。これにより、後段が「見えていない範囲で変化が無かった」ことを成功と取り違える事態を防ぎます。成功・失敗の意味づけは本層では行わず、後続の判断へ任せます。

## 背景と目的

`ScreenObservation` は画面の `features` を辞書で持ち、観測の出所・時刻・範囲は観測の外に散らばっています。そのまま比べると、次の誤りが起きます。

1. 変更前後の参照（どの frame・どの世代か）が無く、古い画面を新しい画面と取り違える。
2. 時刻や frame 順序が欠けている時に、0 で補い、順序や経過時間を捏造する。
3. 観測した範囲（coverage）が不明なのに、要素が無いことを「無い」と確定する。

目的は次の3点です。

1. 観測の参照・要素・数値・coverageを、生成後に変更できない型へ写す。
2. 欠けた時刻・順序・座標系・coverageは、補完せず `UNKNOWN` または `None` で残す。
3. 入力の上限（要素数・文字数・全体サイズ）を超えたら、捨てた事実を `PARTIAL` と理由で示す。

## 構成

| 要素 | 役割 |
| --- | --- |
| `ObservationRef` | host が渡す観測の参照（session、target、source、世代、frame、screen、署名、時刻、座標系、寸法） |
| `ElementSnapshot` | 要素1件（ref、種類、bbox、文字、数値、意味キー、確信度、出所） |
| `ObservedScalar` | 観測された数値1件（キー、値、元の要素、bbox、出所、根拠参照） |
| `CoverageRecord` | 観測した範囲1件（bbox、COMPLETE/PARTIAL/UNKNOWN、能力ID、根拠参照、遮蔽） |
| `ChangeSnapshot` | 上記をまとめた不変の結果（ref、要素、数値、coverage、status、reasons） |
| `freeze_observation(observation, ref, *, coverage=())` | `ScreenObservation` を `ChangeSnapshot` へ変換する関数 |

既存の `DetectedElement.from_dict`（`models.py`）を、要素の型・bbox・確信度の検証に再利用する。

## 入出力

### 入力

- `observation`: `ScreenObservation`。`features["signature"]` は画像のSHA256、`features["detected_elements"]` は要素の辞書一覧、`features["state"]` は数値の辞書。
- `ref`: `ObservationRef`。host が決める（frame順序、時刻、世代を含む）。
- `coverage`: `CoverageRecord` の列。既定は空。

### 出力

- `ChangeSnapshot`。全フィールドは tuple・frozen dataclass で、元の辞書の変更に影響されない。

### 上限

| 項目 | 上限 | 超過時 |
| --- | --- | --- |
| 要素数 | 128 | 超えた分を捨て、`PARTIAL` / `capacity` |
| 数値数 | 128 | 超えた分を捨て、`PARTIAL` / `capacity` |
| 文字 | 256文字 | その要素を捨て、`PARTIAL` / `text_too_long` |
| ID | 256 UTF-8 bytes | `ValueError`（host の型・値の不正） |
| 署名 | 512 UTF-8 bytes | `ValueError` |
| 全体表現 | 64KiB（JSON UTF-8） | `UNKNOWN` / `capacity` |

64KiB は表現の大きさの上限であり、Python のヒープ使用量の上限ではない。ヒープ量は別に測定して報告する。

## 処理の流れ

1. `ObservationRef` の型・値域を検査する（bool は int とみなさない）。`VERIFIED` の時刻は `clock_id`・`captured_ns`・`frame_sequence` がすべて必要。
2. 観測の署名（`features["signature"]`）と `ref.state_signature` を比べる。違えば `UNKNOWN` / `signature_mismatch`。
3. 座標系が `screen` 以外なら `UNKNOWN` / `coordinate_space_unknown`。
4. 要素を `DetectedElement.from_dict` で検査し、通ったものだけ `ElementSnapshot` にする。範囲外bbox・不正な確信度は捨て `PARTIAL`。
5. 同じ `ref` で位置が違う要素は両方捨てる（`PARTIAL` / `ref_collision`）。同じ位置の重複は1件にする。
6. 数値は `features["state"]` と、数値を持つ要素の `value` から作る。同じキーで値が違えば両方残し `PARTIAL` / `scalar_conflict`。OCR文字から数値を作らない。候補は state のキー昇順、続けて要素の採用順に並べ、先頭128件だけを生成する（不正な候補も枠を使う）。候補が128件を超えたら `PARTIAL` / `capacity`。
7. coverage が空か全件 `UNKNOWN` なら `UNKNOWN` / `coverage_unknown`。`COMPLETE` の coverage は、能力ID・根拠参照を持ち、遮蔽を `False` と確認できた時だけ作れる（遮蔽ありの `COMPLETE` は `ValueError`）。
8. 全体の表現が 64KiB を超えたら `UNKNOWN` / `capacity`。
9. 全体の `status` は次の「coverageの集約」と、捨てた事実の有無で決める。`UNKNOWN` の理由が1件でもあれば `UNKNOWN`、次に捨てた事実か一部の coverage があれば `PARTIAL`、どちらも無ければ `COMPLETE`。

### coverageの集約

画面外などで捨てた後に残った coverage で判定します。

| 残った coverage | status への影響 | reason |
| --- | --- | --- |
| 0件、または全件 `UNKNOWN` | `UNKNOWN` | `coverage_unknown` |
| `COMPLETE` 以外が混ざり、全件 `UNKNOWN` ではない（`UNKNOWN` と `COMPLETE` の混在を含む） | `PARTIAL` | `coverage_partial` |
| 全件 `COMPLETE` | 影響なし | なし |

確認できた範囲が1件も無い場合は、空と同じ「不明」にします。一部でも確認できた場合は、残りを「無い」と確定できないため「一部」にします。

## テスト

`tests/test_change_snapshot.py`（`python -m unittest discover -s tests -p test_change_snapshot.py`）で、受入条件を次のとおり確かめる。

- 32x32 の観測と bbox(1,2,10,10) が保持される。
- 世代0・時刻0・sequence 0 は合法。
- clock 無しは `timing_status` が `UNKNOWN`。`VERIFIED` なのに `None` があれば `ValueError`。
- `frame_id` が `'99'` でも `frame_sequence` が未指定なら `None`。
- bbox が負・confidence が NaN なら要素を捨てる。
- 要素 128 は合法、129 は超過として `PARTIAL` / `capacity`。
- 署名が違えば `UNKNOWN`。
- freeze 後に元の dict を変えても結果は変わらない。
- 同じ ref で位置が違う要素は双方捨てる。
- 位置の無い数値は `bbox` が `None`。型付き要素の数値と競合すれば `PARTIAL`。
- coverage の混在（`COMPLETE`+`UNKNOWN`、全件 `PARTIAL`）は `PARTIAL` / `coverage_partial`、全件 `UNKNOWN` は `UNKNOWN`。
- 数値は128件が合法、129件は超過し、キー昇順の先頭128件だけが残る。
- 文字257文字、座標系の不明、寸法の不一致、要素一覧の型不正は、理由つきで記録する。
- coverage が無ければ `UNKNOWN`。遮蔽ありの `COMPLETE` は拒否。
- 生の画素（BGRA）は結果に含まれない。

## 制約

- 実際の認識精度や時計の適合は、この層の fixture だけでは保証しない（#691 で別測定）。
- `COMPLETE` は host が確認した範囲だけを表し、操作の因果や成功を保証しない。
- 入力の上限性能（100回反復の時間・ヒープ・直列化バイト数）は実装後に測定して完了報告へ書く。

## 未決事項

- なし。
