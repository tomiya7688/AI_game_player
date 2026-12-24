Spec-Status: READY
Depends-On: none
Decision-Gaps: none

# WGC契約試験の間欠失敗の診断

署名はTomiyaです。

## 要約

- 目的: Windows CIの `kadoka_wgc_capture_test` が間欠的に失敗する原因を特定できるようにします。
- 状態: 診断の追加後に、失敗するAPIとHRESULTを確認しました。続きは[Issue #1123の設計](issue-1123-wgc-capture-flaky.md)に書きます。
- 最終確認日: 2026-12-24
- 関連: `native/src/wgc_capture.cpp`、`native/tests/wgc_capture_test.cpp`、`.github/workflows/language-ci.yml`

## 確認した事実

直近の失敗したWindowsジョブ4件を調べました。

| Run ID | 失敗した回 | 失敗した回の時間 | 最後の出力 |
| --- | --- | --- | --- |
| 51403128005 | 2回目 | 0.13秒 | `test window created` |
| 50300321972 | 2回目 | 0.10秒 | `test window created` |
| 49574467923 | 2回目 | 0.14秒 | `test window created` |
| 48963877217 | 5回目 | 2.10秒 | `test window created` |

`capture session opened` が出ていないため、`kadoka_wgc_open_window` の中で失敗しています。起動処理の失敗はHRESULTを出力せずにstatus codeへ変換していました。このため、ログから原因のAPIを特定できませんでした。

## 原因の候補（未確認）

直前のプロセスの終了直後に残るwindowやcaptureの状態は、影響した可能性があります。ログだけでは、`CreateForWindow`、windowの寸法取得、Direct3D deviceの作成、`StartCapture` のどれかを区別できません。

## ローカルの再現結果

Windows 10のReleaseビルドで確認しました。CIと同じ `open_window` の失敗は再現していません。CIとは別の失敗を2種類確認しました。

| 失敗 | 最後の出力 | 回数 |
| --- | --- | --- |
| access violation（終了コード139） | `capture session closed` | 150回中1回 |
| 最初のframeがtimeout（status -6） | `capture session opened` | 150回中1回 |

`ctest --repeat until-fail:50` でも、診断の追加前後の最初の実行で1回失敗しました。`capture session closed` が最後の出力でした。次の50回の実行は全て成功しました。

クラッシュ位置の出力を追加した後、200回を追加で実行しました。失敗は1回です（120回目）。最初のframeがtimeoutし、その後の後片付けでaccess violationになりました。クラッシュ位置の行は出力されませんでした。出力されない理由は未確認です。

access violationは、worker threadの終了後、`DestroyWindow` の完了を示す出力の前に起きました。原因は未特定です。COMのMTA（複数threadで共有するapartment）の寿命は候補の1つで、未確認です。timeoutは、試験がmessageを処理せず再描画もしないことが候補で、未確認です。

## 対応

- 起動の各段階を、段階名とHRESULTを出力する処理で包みます。
- `kadoka_wgc_open_window` は、すべての例外の理由を出力してからstatus codeを返します。
- 試験は、失敗した段階とstatus codeを出力します。
- 試験は、例外で落ちた場合に、例外code、module、offsetを出力します。
- 再試行、skip、repeat回数の削減はしません。失敗を隠すためです。

## 次の手順

[Issue #1123の設計](issue-1123-wgc-capture-flaky.md)に移しました。

## 検証

```powershell
cmake -S native -B build/native
cmake --build build/native --config Release --parallel 2
ctest --test-dir build/native -C Release -R kadoka_wgc_capture_test --repeat until-fail:50 --output-on-failure
```

ローカルの再現結果は[版の記録](../versions.md)に書きます。

## 賢者ミスクへの寄与

画面の取り込みは、賢者ミスクがゲーム画面を見るための入口です。この変更は、取り込みの試験がまれに失敗する原因を調べられるようにするもので、判断の能力は変えません。直接の寄与は、知覚の土台の信頼性を確かめられることです。
