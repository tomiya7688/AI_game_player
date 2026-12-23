# Issue #951 テストの skip 件数を集計し、増加を検知する

- Spec-Status: READY
- Depends-On: なし
- Decision-Gaps: Windows・Xvfb 環境の基準値（未決事項を参照）
- Parent: #731（関連）

## 要約

- 目的: unit-tests の skip 件数と理由を CI で集計し、基準値より増えたら失敗させる。skip の増加で検証範囲が狭まっても気づけるようにする。
- 状態: 設計確定。ubuntu の unit-tests（Python 3.10・3.14）に適用。Windows・Xvfb の集計は未適用（未決事項）。
- 最終確認日: 2026-12-18
- 関連: Issue #951、#731。
  - 対象ファイル: `.github/workflows/tests.yml`、`tools/ci/skip_gate.py`、`tools/ci/skip_baseline.json`、`tests/test_skip_gate.py`。

## 背景と目的

`tests/` には skip を使う箇所が84件（40ファイル）あります。main の CI（`tests.yml` の unit-tests）では、Python 3.14 と 3.10 の両方で `OK (skipped=85)` でした（run 49998623681、2026-12-17）。skip の内訳は Tk デスクトップ無し 32、Windows 限定 17、オプション依存（Pillow・jsonschema 等）31、ネイティブライブラリ 5 です。

従来の `python -m unittest discover -s tests -v` は skip 件数を出すだけで、増えても CI は成功のままでした。本件は件数を基準値と比べ、増加を CI の失敗にします。

## 範囲

- 対象: `tests.yml` の unit-tests ジョブ（ubuntu-latest、Python 3.10 と 3.14）。
- 含む: skip の総数と分類別件数の集計、基準値との比較、増加時の失敗、JSON と Markdown のレポート、artifact と Step Summary への出力。
- 含まない: Tk テストの Xvfb 化、Tk 非依存ロジックの分離、Windows の全件実行（未決事項へ）。

## 構成

| ファイル | 役割 |
| --- | --- |
| `tools/ci/skip_gate.py` | テスト実行、skip の収集・分類、基準値比較、レポート出力、終了コード |
| `tools/ci/skip_baseline.json` | ラベル（例: `ubuntu-python3.14`）ごとの基準値と取得元 |
| `tests/test_skip_gate.py` | 分類・比較・集計・実行の単体テスト |
| `.github/workflows/tests.yml` | unit-tests ジョブの実行を `skip_gate.py` に置き換え、レポートを保存 |

## データ

- 基準値: `labels.<ラベル>` に `total`（skip 総数）、`by_category`（分類別件数）、`tests_run`、`source`（取得元の run と job）を持つ。
- 分類（`CATEGORIES`）: `tk`、`windows`、`native`、`optional_dependency`、`linux_only`、`other`。
- 分類規則: skip 理由文の語で判定する（`_CLASSIFY_RULES`）。上から順に判定し、最初に一致した分類を採用する。Windows の語を native より先に判定する。どれにも当たらなければ `other`。
- レポート: `build/skip-report/<ラベル>.json`（件数、テストの成否、skip の ID・分類・理由、増減の説明）と `.md`（件数表と分類別の一覧）。

## 処理の流れ

1. `tests.yml` の unit-tests ジョブが `python tools/ci/skip_gate.py --label ubuntu-python<版>` を実行する。
2. スクリプトは `unittest.TestLoader.discover("tests", pattern="test*.py")` で集める。
   `SkipRecordingResult` を使う `TextTestRunner`（verbosity 2）で実行する。
3. `addSkip` で、テストの ID・理由・分類を記録する。件数はログの文字列ではなく、unittest の結果オブジェクトから数える。
4. 基準値の `total` と `by_category` を現在値と比べる。
5. JSON と Markdown を書く。Markdown は `$GITHUB_STEP_SUMMARY` に追記し、artifact `skip-report-<版>` として保存する（`if: always()`）。
6. 終了コードで判定する。

| 終了コード | 意味 | CI |
| --- | --- | --- |
| 0 | テスト成功、skip 件数は基準値以内（減少は注記のみ） | 成功 |
| 1 | テストに失敗かエラーがある | 失敗 |
| 2 | skip の総数、または分類のどれかが基準値より増えた | 失敗 |
| 3 | 基準値ファイルかラベルが無い | 失敗 |

同時に失敗した場合は 1 を返す（テスト失敗を優先する）。

## 基準値の取得

基準値は main の実際の CI ログから取りました。ローカルの Windows 実行は使っていません。Windows では Windows 限定の skip 数が変わるため、CI の基準値にできません。

実測コマンドは次のとおりです。

```text
gh run list --repo tomiya7688/AI_game_player --workflow tests.yml --branch main --limit 5
gh run view 49998623681 --repo tomiya7688/AI_game_player --json jobs --jq '.jobs[] | select(.name|test("^Python 3")) | .databaseId'
gh run view 49998623681 --repo tomiya7688/AI_game_player --job 154119231416 --log | grep -E "Ran [0-9]+ tests|OK \(skipped"
gh run view 49998623681 --repo tomiya7688/AI_game_player --job 154119231449 --log | grep -E "Ran [0-9]+ tests|OK \(skipped"
```

結果は次のとおりです。

- Python 3.14（job 154119231416）: `Ran 2921 tests`、`OK (skipped=85)`
- Python 3.10（job 154119231449）: `Ran 2921 tests`、`OK (skipped=85)`
- 分類の内訳は、ログの `skipped '<理由>'` 行を `classify_reason` で分類して求めました。
  両版とも tk 32、windows 17、native 5、optional_dependency 31、linux_only 0、other 0で、合計は 85 です。
  3.10 のログは出力の混ざりで、行頭の `...` の欠けた行があります。そこで `(?:^|\s)skipped '...'` で数えました。

## テスト

- `tests/test_skip_gate.py`: 分類規則、増加・減少の判定、件数集計、メモリ上のスイートで skip を記録する実行、基準値の読み込みと設定誤り、レポートの内容。
- 実行: `PYTHONPATH="src;." PYTHONUTF8=1 python -m unittest tests.test_skip_gate`
- skip を発生させるテストケースは関数内で定義する。モジュール直下に置くと discover が拾い、CI の skip 件数を増やすため。
- 終了コードの経路（0・2）は、ローカルの実行で基準値を差し替えて確認する。

## 制約

- Python 3.10 で動くこと（`tomllib`、`ExceptionGroup`、`typing.Self` を使わない）。
- `tools/` の追加はリポジトリの生成物（`tools/generate_docs.py --check`）に影響するため、コミット前に確認する。
- 基準値は増えた時に自動で上げない。減った時は注記のみで、基準値の更新は人が行う（ラチェット方式）。

## 基準値の更新理由（PR #731）

現在の基準値（`tools/ci/skip_baseline.json`、両ラベル共通）は、総数 85、tk 33、windows 21、native 5、optional_dependency 26です。

- tk を 32 から 33 に上げた理由: PR #731 が追加した `test_live_input_tooltip` の再開ボタン試験は、Tk 窓で操作ボタンが表示されることを確かめる回帰試験です。DISPLAY の無い CI runner では他の Tk 試験と同じく skip されます。試験を消す・分類を変えることはしていません。
- 無画面 runner で実行するには Xvfb の導入が必要です。本件では導入せず、未決事項の Xvfb 案に含めます。
- optional_dependency 31 から 26、総数 89 から 85 は減少の実測値です（run 51223930623 の 3.10 と 3.14 の両ジョブで skipped=85 を確認）。
- 検証: 上記2ジョブのログから分類した件数を `compare_with_baseline` と `compare_decreases` に通し、増加 0、減少 0 を確認しました。`tests.test_skip_gate` は 25 件が成功しています。

## 賢者ミスクへの寄与

skip が静かに増えると、判断機の検証に使われるテストが実行されないまま CI が緑になります。本件は skip の増加を失敗として検知し、検証範囲の縮小に人が気づけるようにします。判断機の性能や挙動は変えません。

## 未決事項

- Windows の unit-tests 集計: Windows で全テストを実行する CI ジョブは無い。Windows の基準値は、CI で全件を実行する仕組みを作ってから決める。
- Xvfb: Tk の 33 件は `DISPLAY` の未設定が理由です。Xvfb で実行するか、Tk 非依存ロジックを分離すると skip は減ります。
  本件では行いません。改善案であり、完了条件ではありません。
- ネイティブ（5件）と Windows 限定（17件）の検証は、既存の `safety-ci.yml` や `language-ci.yml` の別ジョブで行われている。その分類の結果を一覧に統合するかは後続で決める。
