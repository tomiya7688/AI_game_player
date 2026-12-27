# 自己送信入力の印と停止キーの起源境界（Issue #557）

## 要約

- 目的: AIが自分で送ったキーを、利用者の物理入力と区別できるようにします。
- 状態: 印の付与と分類ロジックは実装しました。起源を読む監視（#556）は未配線のため、F12の拒否は解除していません。
- 最終確認日: 2026-12-27
- 関連: #435（親）、#556（起源を分類する停止監視）、#434、#33

## 問題と結論

停止の監視は `GetAsyncKeyState(F12)` の2か所です（`EmergencyStopMonitor` と `Application._poll_global_stop`）。この値はキーの状態だけを返し、誰が送ったかは分かりません。印を付けても、この監視はAIのF12で停止します。

そのためF12の拒否（`SafetyGuard.DENIED_KEY_LABELS`、キー計画、Nativeの `denied_key`）はすべて残します。解除の条件は次の3つです。

1. #556の低レベルhookが分類結果で停止を決め、`GetAsyncKeyState`だけの2か所を置き換える。
2. hookの異常がFail-safeへ通知される。
3. 実機で、AIのF12が停止せず、物理F12が停止することを確認する。

## 構成

| 部品 | 内容 | 配線 |
|---|---|---|
| `input_origin.SELF_INPUT_MARKER` | `0x4B444B41`。0とペン・タッチの署名帯を避けた固定値 | 送信側で使用中 |
| `input_origin.SENT_KEYS` | このprocessが直近1秒に送った仮想キー | 送信側で記録中。読む側は未配線 |
| `classify_keyboard_event` | `flags`・`dwExtraInfo`・送信記録から起源を分類 | 未配線（#556） |
| `stop_hotkey_should_stop` | 停止キーで停止するかを決める | 未配線（#556） |

印は `keybd_event` と `mouse_event` の第4・5引数に付けます。対象は `windows_input.py` の4か所と、`fail_safe_runtime.py` の緊急解放2か所です。`keybd_event` は `dwExtraInfo` を低レベルhookの `KBDLLHOOKSTRUCT` へ渡す想定です（実機では未確認）。`SendInput` への置き換えはしません。

`window_message` 方式の `PostMessageW` は、印を付ける引数がありません。対象windowへmessageを置くだけで全体のキー状態を変えないため、全体の物理停止キーとは解釈されない想定です（実機では未確認）。

## 分類と停止の方針

| flags | 印 | 直近の送信記録 | 分類 | 停止 |
|---|---|---|---|---|
| 注入なし | なし | 問わない | `USER_PHYSICAL` | する |
| 注入 | 一致 | あり | `SELF_INJECTED` | しない |
| 注入 | 一致 | なし | `UNKNOWN` | する |
| 注入なし | 一致 | 問わない | `UNKNOWN` | する |
| 注入 | 不一致 | 問わない | `OTHER_INJECTED` | する |
| 低い整合性レベルの注入 | 問わない | 問わない | `OTHER_INJECTED` | する |
| 整数でない、負の値 | - | - | `UNKNOWN` | する |

`OTHER_INJECTED` でも停止するのは、画面キーボードや遠隔操作からの利用者の停止を落とさないためです。誤停止は入力を止める側の誤りです。

## 制約

- 印は固定の公開値で、認証ではありません。別のprocessは同じ印を付けられます。AIが同じキーを送った直後の偽装は区別できません。偽装できるのは注入入力の扱いだけで、物理キーの停止には影響しません。
- 送信記録はprocess内だけです。別processが送った解放は `UNKNOWN` になり、停止側へ倒れます。
- 1秒の有効期間は暫定値です。hook配送の遅れは測っていません。

## 試験

`tests/test_input_origin.py` で、分類の表、印の付与、`window_message`の経路、F12の拒否維持をfakeで確かめます。実際の入力APIとhookは動かしません。

## 未確認

- `KBDLLHOOKSTRUCT`へ印と注入flagが届くこと
- `PostMessageW`が全体のキー状態を変えないこと
- hookを含む停止の遅延（p50・p95）

## 代替案

- `SendInput`へ置き換える: 利点がなく、ABI定義と試験の変更が増えるため見送ります。
- この変更でhookも足す: #556の成果物で、Issueが積み重ねを禁じているため見送ります。
- 先にF12を解除する: AIのF12で停止するため採りません。
