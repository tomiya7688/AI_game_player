"""SPDのセーブが、いまの画面と同じ状態を表しているか（fresh）を判定する。画面の学習と照合の前提になる。"""

import os
from pathlib import Path

from ai_game_player.spd_save_failure import SpdSaveFailure, SpdSaveFailureKind


# {
#   責務: [file_mtime_ns: セーブファイルの更新時刻（ナノ秒）を返す。freshの判定の入力に使う]
#   処理: [ファイルの状態を読み、更新時刻を返す。読めなければ型つきの失敗にする]
#   引数: [path: セーブファイル（game.dat）] 戻り値: [int: 更新時刻（ナノ秒）]  エラー: [SpdSaveFailure: ファイルが無い（not_found）・状態を読めない（unreadable）]
# }
def file_mtime_ns(path: Path) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except FileNotFoundError as error:
        raise SpdSaveFailure(SpdSaveFailureKind.NOT_FOUND, f"{path.name} does not exist") from error
    except OSError as error:
        raise SpdSaveFailure(SpdSaveFailureKind.UNREADABLE, f"cannot stat {path.name}: {error.strerror}") from error


# {
#   責務: [SpdSaveFreshness: セーブが「いまの画面と同じ状態」かを、操作の有無とファイルの更新時刻で判定する。
#     SPDのセーブは、階の生成時とウィンドウを閉じた時にしか書かれず（#917）、移動などの途中では古いままになる。
#     そこで、(1)セーブが書かれたと確認した時点を基準にし、(2)基準の後に操作を1つも送っておらず、(3)ファイルが基準から変わっていない間だけ、freshとする。
#     迷う時（基準が無い・操作した・ファイルが変わった）は、freshにしない（古い値で学習するより、学習しない方を選ぶ）]
#   フィールド: [_baseline_mtime_ns: 基準の更新時刻（無ければNone）, _inputs_since_baseline: 基準の後に送った操作の数]
#   補足: [同じ階で操作を送らなければ、ターン制のSPDは状態が変わらない前提（実機で確認したのは、操作を送らない間にセーブの内容が変わらないこと。階の移動直後の書き出しは未確認で、#940の範囲外）]
# }
class SpdSaveFreshness:
    # {
    #   責務: [__init__: 基準が無い状態（freshではない）で作る]
    #   引数: [なし] 戻り値: [なし]
    # }
    def __init__(self) -> None:
        self._baseline_mtime_ns: int | None = None
        self._inputs_since_baseline = 0

    # {
    #   責務: [mark_saved: セーブが書かれた直後だと確認できた時点を、基準にする。操作の数は0に戻す]
    #   処理: [階の生成の直後（開始・階段の直後）に呼ぶ。前の更新時刻が分かる時はそれを渡し、前より新しくなければ「書き直されていない」として失敗にする。基準に更新時刻を記録し、操作の数を0にする]
    #   引数: [mtime_ns: その時点のセーブの更新時刻（ナノ秒）, previous_mtime_ns: 操作の前に読んだ更新時刻（任意）]
    #   戻り値: [なし]  エラー: [ValueError: 更新時刻が0以下, SpdSaveFailure: 前の更新時刻より新しくない（stale）]
    #   補足: [呼び出し側は、更新時刻を読んでからこの関数を呼ぶまでの間に、操作を送らないこと（同じ流れの中で続けて呼ぶ）。更新時刻の粒度が粗いファイルシステムでは、同じ時刻内の書き換えを見分けられない（実機のLinux・ext4はナノ秒）]
    # }
    def mark_saved(self, mtime_ns: int, *, previous_mtime_ns: int | None = None) -> None:
        if mtime_ns <= 0:
            raise ValueError("mtime_ns must be positive")
        if previous_mtime_ns is not None and mtime_ns <= previous_mtime_ns:
            raise SpdSaveFailure(SpdSaveFailureKind.STALE, "the save was not rewritten since the previous modification time")
        self._baseline_mtime_ns = mtime_ns
        self._inputs_since_baseline = 0

    # {
    #   責務: [note_input: ゲームへ操作（キー・クリック）を送ったことを記録する。1つでも送れば、セーブは古くなる]
    #   処理: [基準の後の操作の数を1増やす。基準が無くても数える]
    #   引数: [なし] 戻り値: [なし]
    # }
    def note_input(self) -> None:
        self._inputs_since_baseline += 1

    # {
    #   責務: [is_fresh: いまのセーブが、いまの画面と同じ状態かを返す]
    #   処理: [基準が有り、基準の後の操作が0で、ファイルの更新時刻が基準と同じ時だけ真を返す]
    #   引数: [current_mtime_ns: いまのセーブの更新時刻（ナノ秒）] 戻り値: [bool]
    # }
    def is_fresh(self, current_mtime_ns: int) -> bool:
        return (
            self._baseline_mtime_ns is not None
            and self._inputs_since_baseline == 0
            and current_mtime_ns == self._baseline_mtime_ns
        )

    # {
    #   責務: [require_fresh: freshでなければ型つきの失敗にする。学習の入口で、古いセーブでの学習を防ぐために使う]
    #   処理: [is_freshが偽なら、理由（基準なし・操作した・ファイルが変わった）を付けて失敗にする]
    #   引数: [current_mtime_ns: いまのセーブの更新時刻（ナノ秒）] 戻り値: [なし]  エラー: [SpdSaveFailure: freshでない（stale）]
    # }
    def require_fresh(self, current_mtime_ns: int) -> None:
        if self.is_fresh(current_mtime_ns):
            return
        if self._baseline_mtime_ns is None:
            reason = "no baseline: the save was never confirmed as just written"
        elif self._inputs_since_baseline:
            reason = f"{self._inputs_since_baseline} input(s) were sent after the save was written"
        else:
            reason = "the save file changed since the baseline"
        raise SpdSaveFailure(SpdSaveFailureKind.STALE, reason)
