Spec-Status: READY
Depends-On: none
Decision-Gaps: none

# WGC契約試験の間欠失敗への対処（Issue #1123）

署名はTomiyaです。

## 要約

- 目的: Windows CIの `kadoka_wgc_capture_test` の間欠失敗を直します。直らない場合は原因を見分けられるようにします。
- 状態: 失敗するAPIとHRESULTは確定しました。そのHRESULTが返る理由は仮説の段階です。
- 最終確認日: 2026-12-25
- 関連: `native/tests/wgc_capture_test.cpp`、`native/src/wgc_capture.cpp`、[診断を追加した時の設計](wgc-capture-test-flake.md)

## 確定した事実

- [run 51631634442](https://github.com/tomiya7688/AI_game_player/actions/runs/51631634442)のjob 159592176440で、5回の繰り返しのうち2回目が0.36秒で失敗しました。
- `CreateForWindow` が `HRESULT 0x80070057`（E_INVALIDARG）を返しました。`open_window` はstatus -7を返しました。
- その時の `IsWindowVisible` は1でした。`IsWindow` の検査も通っています。
- 診断を追加する前の失敗4件も、`open_window` の中で起きています。2回目が3件、5回目が1件です。APIは記録されていません。
- 試験は、windowを作った直後に、messageを処理せずにcaptureを始めていました。

## 仮説（未確定）

| 仮説 | 支持する点 | 合わない点 |
| --- | --- | --- |
| 作成直後のwindowがdesktop合成に未反映である | 試験は反映を待っていません | 1回目の失敗が記録にありません |
| 直前のプロセスのcaptureやwindowの状態が残っている | 失敗は2回目以降だけです | 直接の記録はありません |

失敗は5件だけなので、偏りから原因は断定できません。

## 修正

- 試験は、`open_window` の前にmessageを処理し、`DwmFlush` で合成の反映を待ちます。これは仮説に基づく前提条件の待ち合わせです。原因を確認した修正ではありません。
- 実装は変更しません。openの失敗を `CAPTURE_FAILED` で返し、呼び出し側が代替の取得手段へ切り替える動作は保ちます。
- 再試行で成功にする処理、skip、repeat回数の削減はしません。

## 次の失敗で分かること

open失敗時は、次を出力してから失敗のまま終了します。

| 出力 | 見分けること |
| --- | --- |
| `WGC window:` の行 | HWND、可視、最小化、top-level、style、矩形、cloakedが正常か |
| `WGC stage: window settled dwm_flush=` | 合成の待ち合わせが成功していたか |
| `WGC diagnostic: second open status=` | 0なら一時的な失敗、0以外なら持続する失敗 |

## テスト

このPCではnativeのビルドをしていません。CIの `C++20 native (windows-latest)` でビルドと5回の繰り返しを確認します。成功が1回だけでは、間欠失敗が直った証拠になりません。

## 残件

- E_INVALIDARGが返る理由は未確定です。再発した場合は、上の出力で仮説を見直します。
- ローカルで観測したaccess violationと最初のframeのtimeoutは別の症状です。今回は直していません。

## 賢者ミスクへの寄与

画面の取り込みは、賢者ミスクがゲーム画面を見るための入口です。この変更は取り込みの試験の信頼性を扱い、判断の能力は変えません。直接の寄与は知覚の土台の確認です。
