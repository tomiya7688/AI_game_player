# Issue #392 クリック候補を操作可能領域として扱う Click Target Resolver（最初のスライス）

- Spec-Status: READY（最初のスライスのみ。残りは「制約と残件」に分けた）
- Depends-On: #337（候補統合）、`DetectedElement` / `ActionCandidate` の `bbox`（既存）
- Related: #388 Player-like Input Parent、#389 Input Motion Profile、#390 Smooth Cursor Trajectory、#402 Temporal Target Stabilizer、#22 Action Safety Evaluator、#33 SafetyGuard
- Decision-Gaps: 「最初のスライス」の範囲は本文の目的のうち純粋な点解決だけとし、残りは残件とした（下記「未決事項と判断」）
- 最終確認日: 2026-12-24

## 要約

- 目的: `bbox` を持つクリック候補から、矩形中央ではなく操作可能領域の内側の一点を、乱数 `seed` と除外矩形から決める純粋な関数を作る。
- 状態: 設計確定・実装中。入力・実クリック・Safety・Trace・既存の中央固定経路は変更しない。
- 関連: [目次](../README.md)

## 賢者ミスクへの寄与

ボタンを認識した後に、機械的に矩形中央を押すのではなく、領域の内側の安全な位置を一点選ぶ土台を作る。認識は領域を正確に保ち、操作点だけを一点へ固定しない。これはプレイヤーらしい自然な入力へ近づけるための最初の部品であり、認識精度そのものは変えない。

## 背景と目的

現状は `ConfiguredRegionDetector` が `x + width // 2, y + height // 2` を `ActionCandidate.x/y` に入れ、`CandidateMerger._view()` も bbox 中央を使う。そのため、領域情報が実行契約の段階で中央一点へ縮退する。

このスライスの目的は、縮退させずに「領域と除外条件から一点を決める」処理を、入力実行や既存経路から切り離した純粋関数として用意することである。後段（Input Motion、Safety、Trace）は、この結果を受けて接続する。

## 入出力

### 入力

- `bbox`: `(x, y, width, height)`。`width` と `height` は正の整数。
- `seed`: 整数。同じ入力と同じ `seed` からは必ず同じ点を返す。
- `margin_px`: 既定値 3。0以上の整数。領域の縁からこの距離より内側だけを候補にする。
- `exclusions`: 除外する矩形の列（重なりや不確かな縁を表す）。各矩形は `margin_px` だけ外側へ広げて扱う。上限は64個。
- `client_area`: 省略可。`(x, y, width, height)`。指定時は `bbox` 全体がこの内側にある必要がある。
- `candidate`: `ActionCandidate` を渡す場合は、`bbox` の有無で経路を選ぶ。

### 出力

`ClickPointResolution`（不変の値）。

- `status`: `resolved`（bboxから一点を決めた）、`legacy_xy`（`bbox` が無く既存の `x/y` を互換として返した）、`blocked`（安全に決められず、実行へ進めない）。
- `reason`: `ok`、`invalid_region`、`region_too_small`、`outside_client_area`、`too_many_exclusions`、`no_safe_point`、`no_target`、`legacy_xy` のいずれか。
- `point`: `(x, y)` または `None`。`resolved` と `legacy_xy` のときだけ値を持つ。
- `region`: 入力の `bbox`。`inner`: 縁を除いた内側の矩形（`blocked` で求められない場合は `None`）。
- `seed`、`margin_px`: 再現に使った値。

`to_dict()` で上記を辞書にできる。Trace・Journal への記録は後段で行う。

### 上限

- 候補点は、内側矩形の全域を横方向・縦方向とも最大33点の格子で標本化する。格子の点数は最大 33 × 33 = 1089点。
- 除外矩形は最大64個。超える場合は `too_many_exclusions` で止める。

## 処理の流れ

1. `candidate` の場合は `bbox` の有無を見る。`bbox` が無く `x/y` があれば `legacy_xy` で返す。両方とも無ければ `no_target` で `blocked` にする。
2. `bbox` が正の整数4個でなければ `invalid_region`。`client_area` が与えられ、`bbox` がはみ出すなら `outside_client_area`。
3. 内側矩形 `(x + m, y + m, x + w - m, y + h - m)`（右下は含まない）を求める。幅か高さが0以下なら `region_too_small`。
4. `seed` から乱数生成器を作り、内側矩形の中の1点（anchor）を選ぶ。
5. 内側の格子点とanchorを集め、anchorからの距離（二乗）の昇順、同距離は `(y, x)` の昇順で並べる。
6. 先頭から順に、どの除外矩形（`m` だけ広げたもの）にも入らない点を選ぶ。全て入るなら `no_safe_point`。
7. 選んだ点が内側矩形と `client_area` の内側にあることを、返す前にもう一度確認する。外れていれば `blocked` にする（fail-closed）。

anchorは `seed` だけで決まるため、同じ `seed` は同じ点になる。`seed` を変えれば点は変わるが、中央が選ばれ続けることはない。

## fail-closed

- 不正な `bbox`、狭すぎる領域、領域の外へはみ出す場合、除外の上限超過、安全な点が無い場合は、必ず `blocked` を返し、点を返さない。
- 呼び出し側の設定ミス（`seed` が整数でない、`margin_px` が負、`exclusions` の型が不正）は `ValueError` とする。
- 古い領域の判定（staleness）はこのスライスでは扱わない。入力の `bbox` は呼び出し側が現在の観測から渡すものとする。

## テスト

`tests/test_click_target_resolver.py`（決定論的。乱数は `seed` を明示する）。

| 受入条件 | 試験 |
| --- | --- |
| bboxを持つ候補が中央へ縮退しない | 同じ bbox で多数の `seed` を試し、中央以外の点が多く出ること、全 seed で中央だけにならないこと |
| 内側の一点を選べる | 結果の点が内側矩形に入ること（縁から `margin_px` 以上離れていること） |
| 同じ入力・seedは同じ点 | 同じ入力を2回呼び、点と `to_dict()` が一致すること |
| 除外の回避 | 除外矩形で大部分を覆い、点が除外の外にあること。全面を覆う場合は `no_safe_point` |
| 境界・不正・stale相当 | 幅0、負の値、`bool`、領域のはみ出し、狭すぎる領域で `blocked` と reason を確認 |
| legacy x/y互換 | `bbox` の無い候補は `legacy_xy` で同じ `x/y` を返し、どちらも無い候補は `no_target` |
| 記録 | `to_dict()` が region・inner・point・seed・margin を含むこと |
| 上限 | 除外64個は通り、65個は `too_many_exclusions` |

## 制約と残件

- 残件（このスライスでは扱わない）:
  - `ConfiguredRegionDetector` と `CandidateMerger._view()` の中央 `x/y` 固定を、この resolver の結果へ置き換える接続。
  - `#390` のカーソル軌道（現在位置と進入方向）を点の選択へ使うこと。このスライスは `cursor` を受け取らない。
  - SafetyGuard への接続（解決点が領域とclient area内にあることの独立した検査）。
  - Trace / Journal への記録の接続。
  - 将来のmask・polygon・confidence mapへの拡張。
  - プレイヤープロファイルに応じた点の癖。
- このスライスは実入力（OS入力、クリック送信）をしない。`windows_input.py` は変更しない。
- 矩形の一様な標本化と距離順の選択は、自然さの品質ではなく決定性と安全性を確かめる最小の方式である。

## 未決事項と判断

- 既定の `margin_px` は3とした。根拠は、既存の候補の大きさが不明なため、少なくとも縁の1-2pxを避ける最小の値として選んだことによる。実際のUI要素の大きさに応じた比率への変更は、実測の後に決める。
- 中央固定の廃止は、接続スライスで既存の利用者（候補統合・既存試験）への影響を確認してから行う。このスライスでは既存の `x/y` を変えない。
