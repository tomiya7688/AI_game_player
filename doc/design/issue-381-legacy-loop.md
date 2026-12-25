Spec-Status: READY
Depends-On: #145（GameSessionController）、#32（Application責務分割。旧loop経路を削除した6b3d4d7を含む）。
Decision-Gaps: なし
Parent: #381
Last-Checked: 2026-12-25

# Issue #381 旧Tk loop互換経路の削除と実行状態機械の一本化

## 要約

Issueが挙げた旧loopの3メソッドは、#32（コミット6b3d4d7）で削除済みでした。今回は、Applicationに残っていた「Session controllerが無い場合」の分岐を取り除き、停止条件の回帰テストを足します。実行状態機械はGameSessionControllerだけです。

- 状態: 実装済み
- 最終確認日: 2026-12-25

## 現状調査

旧経路はsrcにありません。6b3d4d7の削除内容と現在のController経路の対応は次のとおりです。

| 旧経路の条件・安全確認 | 現在の対応 |
| --- | --- |
| loop停止中やRunControl停止中は何もしない | `_run_loop_step`が世代と`is_looping`を確認する |
| 画面取得の失敗で停止する | `_observe_for_loop`がterminal理由を返し、`_apply_loop_observation`が終了する |
| 観測JSONが不正なら停止する | 同上 |
| 古い世代の評価結果を捨てる | `_poll_background_results`の`_run_is_current`と`complete_loop_observation`の世代確認 |
| 同じ画面の反復、success、failureで停止する | `_apply_loop_observation`の`LoopGuard`とoutcome判定 |
| stepを開始できなければ停止する | `_perform_session_step`が例外を出し、SessionがFAILEDになる |
| 予約callbackを取り消す | `_cancel_scheduled`と`TkAfterScheduler.cancel`。古いcallbackは世代で無効になる |
| 再開前に旧loopを解除する | `Application.start`がRUNNINGなら`stop("rearmed")`を呼ぶ |
| 開始前の実入力検証とカーソル基準位置の初期化 | `Application.start_loop` |
| `LoopGuard`の初期化 | `GameSessionController.start_loop` |

対応先のない停止条件はありません。差が1つあります。旧経路は`after_cancel`の`TclError`をログに残しましたが、`_cancel_scheduled`は無視します。停止の成否には影響しません。また、旧経路はcapture失敗などをSTOPPEDと旧理由文字列で記録しましたが、Controller経路はCOMPLETEDと別の理由文字列です。旧経路は#145以降の本番では到達しないため、今回の変更で観測できる振る舞いは変わりません。

今回残っていた分岐は次の3つです。

| 場所 | 内容 |
| --- | --- |
| `_refresh_execution_controls` | `session_controller`が無い場合を想定した`getattr` |
| `_assess_observation` | 同じく`getattr`と`None`判定 |
| `_perform_session_step` | `_validate_live_execution`が無い場合を想定した`hasattr` |

## 削除と移行の手順

1. `__init__`の`_refresh_execution_controls()`呼出しを、Controller生成の後へ移します。生成前に呼んでいたことが、`getattr`が必要だった理由です。
2. 3つの分岐を削除します。`_assess_observation`の「実行中でなければworkflow serviceで評価する」分岐は、手動取得の正規の機能なので残します。
3. Tkの`after`のうちloop予約は`TkAfterScheduler`だけです。モデル一覧の更新、結果の受取り、F12と手動マウスの監視はloopの状態機械ではないため残します。

## テスト

| 性質 | テスト |
| --- | --- |
| stop、terminal、capture失敗、反復、outcome、step失敗 | `tests/test_game_session.py` |
| F12、Escape、対象喪失 | `tests/test_app_stop_paths.py`（今回追加） |
| 手動マウス移動、rearm、開始拒否 | `tests/test_live_execution_validation.py` |
| 実入力許可の変更と再検証、終了処理 | `tests/test_app_session_safety.py` |

## 範囲外・残件

- `_closing`、`_execution_in_progress`、`_session_dry_run`、`shell`の`getattr`は、部分初期化したApplicationのテスト向けです。loopの状態機械ではないため、#340の責務分離で扱います。
- F12と手動マウスの監視は`Application._poll_global_stop`のままです。
- `_poll_background_results`は候補や評価結果が不正な時にApplication側から`stop`を呼びます。停止はController経由ですが、判断の移設は残件です。
- F12の判定は`GetAsyncKeyState`の最下位ビットだけを見るため、押下を見逃す可能性があります。既存の挙動で、今回は変えていません。
- 実ゲームと実入力での確認はしていません。
