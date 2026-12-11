"""Shattered Pixel Dungeonを、別プロセスのXvfb上で起動・監視・強制停止するホスト。

評価側のTimeout（#173は同期呼び出しを強制停止できない）から切り離すため、ゲームは別プロセスで動かし、
停止はプロセスグループ全体への強制停止で行う。ゲーム本体・素材・ビルド成果物は扱わない。
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from ai_game_player.spd_host_commands import (
    data_home,
    game_command,
    host_environment,
    mark_spd_built,
    spd_is_built,
    spd_revision,
    window_manager_command,
    xvfb_command,
)
from ai_game_player.spd_host_config import SpdHostConfig
from ai_game_player.spd_host_display import (
    CLAIM_DIR,
    claim_display,
    display_accepts_connections,
    display_in_use,
    display_number,
)
from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind
from ai_game_player.spd_host_lock import FileLock
from ai_game_player.spd_host_process import start_process_group, stop_process_group
from ai_game_player.spd_host_workspace import log_path, prepare_workspace

LOGGER = logging.getLogger(__name__)
# autoのdisplayで、Xvfbの準備が間に合わない時に番号を取り直す上限の回数です。
AUTO_DISPLAY_ATTEMPTS = 3
POLL_SECONDS = 0.2
MAX_LOG_BYTES = 1_048_576


# {
#   責務: [SpdHostSession: 起動が済んだゲームへ、画面と入力のAdapter（#919）やセーブ読取（#920）が接続するために必要な場所を渡す]
#   フィールド: [display: Xvfbのdisplay, data_home: 隔離した保存先の親ディレクトリ（XDG_DATA_HOME）,
#     game_log: ゲームの標準出力・標準エラーのログファイル, game_pid: ゲームを起動したプロセスのpid]
# }
@dataclass(frozen=True)
class SpdHostSession:
    display: str
    data_home: Path
    game_log: Path
    game_pid: int


# {
#   責務: [SpdHost: Xvfb・ウィンドウマネージャ・ゲームを順に起動し、準備の完了を確かめ、異常終了を検出し、逆順に止める。
#     失敗は型つきで返し、起動に失敗したときは起動済みのプロセスを残さない]
#   フィールド: [_config: 検査済みの設定, _base_env: 子プロセスの環境変数の元, _starter/_stopper: プロセスの起動・停止（試験で差し替える）,
#     _display_ready: ディスプレイの接続確認, _clock/_sleeper: 待機の時計（試験で差し替える）,
#     _display_in_use/_claim_dir: displayの使用中判定と確保の目印の置き場（試験で差し替える）,
#     _lifecycle: start・stop・__exit__を、同じSpdHostを複数のスレッドから呼んでも1つずつ進めるための再入可能ロック,
#     _requested_display: 設定で指定されたdisplay（"auto"のまま保ち、再起動のたびに空きを探し直す）,
#     _work_lock/_display_lock: work_dirとdisplayの排他ロック。起動中だけ持つ,
#     _processes: 起動順の(名前, Popen)。空なら未起動]
# }
class SpdHost:
    # {
    #   責務: [__init__: 設定と、外部との接点（起動・停止・ディスプレイ確認・時計）を受け取る。既定は実プロセスと実時計]
    #   処理: [受け取った値を保持し、起動済みプロセスの一覧とロックを空にする。この時点では何も起動・確保しない]
    #   引数: [config: 検査済みの設定, base_env: 環境変数の元。Noneならos.environ, is_built: SPDがビルド済みかの判定, mark_built: 起動に成功した印を残す処理, 他は試験用の差し替え口] 戻り値: [なし]
    # }
    def __init__(
        self,
        config: SpdHostConfig,
        *,
        base_env: Mapping[str, str] | None = None,
        starter: Callable[..., Any] = start_process_group,
        stopper: Callable[[Any, float], bool] = stop_process_group,
        display_ready: Callable[[str], bool] = display_accepts_connections,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        in_use: Callable[[str], bool] = display_in_use,
        claim_dir: Path = CLAIM_DIR,
        is_built: Callable[[SpdHostConfig], bool] = spd_is_built,
        mark_built: Callable[[SpdHostConfig, str | None], bool] = mark_spd_built,
    ) -> None:
        self._config = config
        self._base_env = dict(os.environ if base_env is None else base_env)
        self._starter = starter
        self._stopper = stopper
        self._display_ready = display_ready
        self._clock = clock
        self._sleeper = sleeper
        self._display_in_use = in_use
        self._claim_dir = claim_dir
        self._is_built = is_built
        self._mark_built = mark_built
        self._work_lock: FileLock | None = None
        self._display_lock: FileLock | None = None
        self._requested_display = config.display
        self._lifecycle = threading.RLock()
        self._processes: list[tuple[str, Any]] = []
        self._display_fd: int | None = None  # Xvfbが準備完了を書く読み取り側。起動中だけ開く
        self._display_report = b""  # 読んだが改行まで届いていない途中の文字列

    # {
    #   責務: [start: work_dirとdisplayを他のホストと取り合わないよう確保し、作業領域を用意し、Xvfb→ウィンドウマネージャ→ゲームの順に起動して、ゲームの描画の準備を待つ]
    #   処理: [_lifecycleを持って_startを呼ぶ（同じSpdHostの同時startを1つずつにする）]
    #   処理: [準備待ちに成功したら、ビルド済みの目印を残す（次回から短い上限にする）]
    #   処理: [displayが"auto"なら空きを探して設定へ反映する。失敗した時は、起動済みのプロセスを止め、止まりきったらロックも手放す]
    #   引数: [なし] 戻り値: [SpdHostSession]
    #   副作用: [外部プロセスを起動し、作業領域を書き換え、ロックファイルを作る]
    #   エラー: [SpdHostFailure: UNSUPPORTED_PLATFORM・INVALID_CONFIG・START_FAILED・DISPLAY_NOT_READY・GAME_NOT_READY・DISPLAY_IN_USE・WORK_DIR_BUSY]
    # }
    def start(self) -> SpdHostSession:
        with self._lifecycle:
            return self._start()

    # {
    #   責務: [_start: startの本体。_lifecycleを持った状態で呼ぶ]
    #   処理: [startと同じ。ロックの確保→作業領域→3つのプロセスの起動→準備待ち→成功したらビルド済みの目印を（起動前のSPDの版で）残す。失敗・中断（KeyboardInterruptなど）では起動済みのプロセスを止め、止まりきったらロックを手放して、元の例外を投げ直す]
    #   引数: [なし] 戻り値: [SpdHostSession]
    #   エラー: [startと同じ]
    # }
    def _start(self) -> SpdHostSession:
        if os.name == "nt":
            raise SpdHostFailure(
                SpdHostFailureKind.UNSUPPORTED_PLATFORM,
                "SpdHost needs Xvfb and runs on Linux only",
            )
        if self._processes:
            raise SpdHostFailure(
                SpdHostFailureKind.START_FAILED, "host is already started"
            )
        try:
            revision = spd_revision(self._config)  # 起動前のSPDの版。起動中に更新されたビルドを「済み」にしないため
            env = self._start_display()
            if self._config.use_window_manager:
                self._launch(
                    "window_manager", window_manager_command(self._config), env
                )
            game = self._launch(
                "game", game_command(self._config), env, self._config.spd_root
            )
            self._wait_for_game_ready(game)
            self._mark_built(self._config, revision)  # 描画まで起動できた＝初回ビルドは済んだ。次回から短い上限にする
        except BaseException:
            # 型つきの失敗以外（作業領域を作れないOSError等）や中断（Ctrl+C）でも、起動済みのプロセスとロックを残さない
            self._stop_all_quietly()
            self._close_display_fd()
            self._release_locks_if_idle()
            raise
        return SpdHostSession(
            display=self._config.display,
            data_home=data_home(self._config),
            game_log=log_path(self._config, "game"),
            game_pid=game.pid,
        )

    # {
    #   責務: [_start_display: Xvfbを、確保したdisplayで起動して準備完了を待つ。autoでは、別のXサーバーに取られた時だけ空きを探し直す]
    #   処理: [autoなら最大AUTO_DISPLAY_ATTEMPTS回まで、ロックの確保→作業領域→Xvfb→準備完了の確認を繰り返す。失敗したら起動したものと目印を手放して次へ。固定のdisplayは1回だけ試す]
    #   引数: [なし] 戻り値: [起動に使った環境変数]
    #   副作用: [ロックとプロセスを確保する。失敗した回の分は手放す]
    #   エラー: [SpdHostFailure(DISPLAY_NOT_READY): 最後の回まで準備できない、または固定のdisplayが準備できない。他の型は再送出する]
    #   補足: [番号の取り直しは、Xvfbが準備できなかった時だけ。ゲームの失敗では取り直さない]
    # }
    def _start_display(self) -> dict[str, str]:
        attempts = AUTO_DISPLAY_ATTEMPTS if self._requested_display == "auto" else 1
        for attempt in range(1, attempts + 1):
            self._acquire_locks()
            prepare_workspace(self._config)
            env = host_environment(self._base_env, self._config)
            self._launch_xvfb(env)
            try:
                self._wait_for_display()
                return env
            except SpdHostFailure as failure:
                if failure.kind is not SpdHostFailureKind.DISPLAY_NOT_READY or attempt == attempts:
                    raise
                LOGGER.info("SpdHost: display %s not ready (attempt %d/%d), retrying", self._config.display, attempt, attempts)
                self._stop_all_quietly()
                if self._processes:
                    raise  # 止まらないものが残るなら、別の番号で試すとプロセスを増やすため、ここで止める
                self._close_display_fd()
                self._release_locks_if_idle()
        raise AssertionError("unreachable: the loop returns or raises")

    # {
    #   責務: [ensure_running: 起動した全プロセスが生きているかを確かめ、終了したものがあれば型つきで通知する]
    #   引数: [なし] 戻り値: [なし]
    #   エラー: [SpdHostFailure(START_FAILED): 未起動, SpdHostFailure(UNEXPECTED_EXIT): いずれかのプロセスが終了済み]
    # }
    def ensure_running(self) -> None:
        if not self._processes:
            raise SpdHostFailure(SpdHostFailureKind.START_FAILED, "host is not started")
        for name, process in self._processes:
            code = process.poll()
            if code is not None:
                raise SpdHostFailure(
                    SpdHostFailureKind.UNEXPECTED_EXIT,
                    f"{name} exited with code {code}",
                )

    # {
    #   責務: [stop: 起動と逆の順（ゲーム→ウィンドウマネージャ→Xvfb）に、プロセスグループごと止める。1つが止まらなくても残りを止める]
    #   処理: [_lifecycleを持って全プロセスを止める。止まりきったらロックも手放す。止まらないものが残れば、ロックを保ったままSTOP_FAILEDにする]
    #   引数: [なし] 戻り値: [なし。未起動なら何もしない]
    #   副作用: [プロセスグループへ停止要求と強制停止を送る]
    #   エラー: [SpdHostFailure(STOP_FAILED): 強制停止の後も終了しないプロセスがあった]
    # }
    def stop(self) -> None:
        with self._lifecycle:
            survivors = self._stop_all()
            self._release_locks_if_idle()
        if survivors:
            raise SpdHostFailure(
                SpdHostFailureKind.STOP_FAILED, "did not exit: " + ", ".join(survivors)
            )

    # {
    #   責務: [__enter__/__exit__: with文でstartとstopを対にする。exitは本文の例外を握りつぶさず、停止の失敗は例外にせず、警告のログへ残す（本文の例外を隠さないため。残プロセスに気づけるようにする）]
    #   処理: [enterはstartを呼ぶ。exitは_lifecycleを持って全プロセスを止め、ロックを手放し、止まらなかったものの名前を警告のログへ残す]
    #   引数: [例外情報] 戻り値: [enter: SpdHostSession, exit: None]
    # }
    def __enter__(self) -> SpdHostSession:
        return self.start()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        with self._lifecycle:
            survivors = self._stop_all()
            self._release_locks_if_idle()
        if survivors:
            LOGGER.warning("SpdHost: processes did not exit and may remain: %s", ", ".join(survivors))

    # {
    #   補足: ["auto"で確定したdisplayは、停止後の再起動では使い回さず、_requested_displayから探し直す]
    #   責務: [_acquire_locks: work_dirの排他ロックとdisplayの確保を行い、"auto"のdisplayを確定値にする]
    #   処理: [ロックはwork_dirの外（隣の<work_dir名>.lock）に置く。別名（シンボリックリンクや相対パス）でも同じ実体が同じロックになるよう、resolveした実パスから決める。work_dir内に置くと「目印が無く空でないwork_dirは拒否」の判定を壊すため]
    #   引数: [なし] 戻り値: [なし]
    #   副作用: [ロックファイルを作る。self._configのdisplayを確定値で置き換える]
    #   エラー: [SpdHostFailure(WORK_DIR_BUSY): 同じwork_dirを他のSpdHostが使用中・ロックを作れない, SpdHostFailure(DISPLAY_IN_USE): 使えるdisplayが無い]
    # }
    def _acquire_locks(self) -> None:
        if self._work_lock is None:
            work_dir = self._config.work_dir.resolve()
            lock = FileLock(work_dir.parent / f"{work_dir.name}.lock")
            try:
                acquired = lock.acquire()
            except OSError as error:
                raise SpdHostFailure(SpdHostFailureKind.WORK_DIR_BUSY, f"cannot create work_dir lock: {error}") from error
            if not acquired:
                raise SpdHostFailure(SpdHostFailureKind.WORK_DIR_BUSY, "work_dir is used by another SpdHost")
            self._work_lock = lock
        if self._display_lock is None:
            display, lock = claim_display(self._requested_display, self._display_in_use, self._claim_dir)
            self._display_lock = lock
            self._config = replace(self._config, display=display)

    # {
    #   責務: [_release_locks_if_idle: 管理中のプロセスが無い時だけ、work_dirとdisplayのロックを手放す。
    #     止まらないプロセスが残る間は、別のホストが同じdisplayやwork_dirを使って壊さないようロックを持ち続ける]
    #   処理: [管理中のプロセスが残っていれば何もしない。無ければdisplay・work_dirの順にロックを手放し、保持を空にする]
    #   引数: [なし] 戻り値: [なし]
    # }
    def _release_locks_if_idle(self) -> None:
        if self._processes:
            return
        for lock in (self._display_lock, self._work_lock):
            if lock is not None:
                lock.release()
        self._display_lock = None
        self._work_lock = None

    # {
    #   責務: [_launch: 1つのプロセスを新しいログつきで起動し、起動順の一覧へ記録する。
    #     前回のログに準備完了の目印が残っていても誤判定しないよう、起動前に同名のログを消す]
    #   引数: [name: 名前, command: コマンド, env: 環境変数, cwd: 作業ディレクトリ。Noneなら引き継ぐ] 戻り値: [Popen相当]
    #   エラー: [SpdHostFailure(START_FAILED): 実行ファイルが無い・起動できない]
    # }
    def _launch(
        self,
        name: str,
        command: tuple[str, ...],
        env: dict[str, str],
        cwd: Path | None = None,
        pass_fds: tuple[int, ...] = (),
    ) -> Any:
        path = log_path(self._config, name)
        path.unlink(missing_ok=True)
        try:
            process = self._starter(command, env, path, cwd, pass_fds=pass_fds)
        except OSError as error:
            raise SpdHostFailure(
                SpdHostFailureKind.START_FAILED,
                f"cannot start {name} ({command[0]}): {error}",
            ) from error
        self._processes.append((name, process))
        return process

    # {
    #   責務: [_launch_xvfb: Xvfbを、準備完了をfdで報告させる形で起動する]
    #   処理: [準備完了の報告用のパイプを作り、書き込み側だけをXvfbへ渡す。読み取り側は非ブロッキングにする]
    #   引数: [env: 子プロセスの環境変数] 戻り値: [なし]
    #   副作用: [パイプを2本開く。書き込み側は起動後に閉じ、読み取り側は起動中だけ保持する]
    #   エラー: [SpdHostFailure(START_FAILED): 起動できない。パイプは閉じる]
    #   補足: [ソケットの接続確認だけでは、別のXサーバーを自分のものと誤認するため、報告を主な証拠にする]
    # }
    def _launch_xvfb(self, env: dict[str, str]) -> None:
        """Xvfbを、準備完了をfdで報告させる形で起動します。

        処理: 準備完了の報告用のパイプを作り、書き込み側だけをXvfbへ渡します。読み取り側は非ブロッキングにします。
        引数: env は子プロセスの環境変数です。
        戻り値: なし。
        副作用: パイプを2本開き、書き込み側は起動後に閉じ、読み取り側は起動中だけ保持します。
        エラー: 起動できない場合は SpdHostFailure(START_FAILED) を送出し、パイプを閉じます。
        補足: 接続の確認（ソケット）だけでは、別のXサーバーを自分のものと誤認するため、報告を主な証拠にします。
        """
        read_fd, write_fd = os.pipe()
        try:
            os.set_blocking(read_fd, False)
            self._display_fd = read_fd
            self._display_report = b""
            self._launch("xvfb", xvfb_command(self._config, write_fd), env, pass_fds=(write_fd,))
        finally:
            os.close(write_fd)  # 子プロセスが持つ写しだけで書き込み側を保つ（親の写しを残すと、Xvfbの終了を検出できない）

    # {
    #   責務: [_close_display_fd: 準備完了の報告用の読み取り側を閉じる]
    #   処理: [開いていれば閉じ、保持を空にする。何度呼んでも安全]
    #   引数: [なし] 戻り値: [なし]
    #   副作用: [fdを1つ閉じる]
    #   エラー: [閉じられなくても握りつぶす。起動の失敗理由を隠さないため]
    # }
    def _close_display_fd(self) -> None:
        """準備完了の報告用の読み取り側を閉じます。

        処理: 開いていれば閉じ、保持を空にします。
        引数: なし。戻り値: なし。
        副作用: fdを1つ閉じます。
        エラー: 閉じられない場合は握りつぶします（起動の失敗理由を隠さないため）。
        補足: 何度呼んでも安全です。
        """
        if self._display_fd is None:
            return
        try:
            os.close(self._display_fd)
        except OSError:
            pass
        self._display_fd = None

    # {
    #   責務: [_read_reported_display: Xvfbが書いた番号を、改行まで読めた時だけ返す]
    #   処理: [非ブロッキングに読み、改行までたまった文字列の先頭を返す]
    #   引数: [なし] 戻り値: [改行までたまった番号（例 "90"）。まだ届いていなければNone]
    #   副作用: [読み取り側のfdから読み、途中の文字列を保持する]
    #   エラー: [データが無い時（EAGAIN）は何も受け取らなかったものとする]
    #   補足: [書き込み側が閉じて0バイトになった場合も何も受け取らなかったものとし、終了は別に検出する]
    # }
    def _read_reported_display(self) -> str | None:
        """Xvfbが書いた番号を、改行まで読めた時だけ返します。

        処理: 非ブロッキングに読み、改行までたまった文字列の先頭を返します。
        引数: なし。
        戻り値: 改行までたまった番号（例 "90"）。まだ届いていなければNone。
        副作用: 読み取り側のfdから読み、途中の文字列を保持します。
        エラー: 読めるデータが無い時（EAGAIN）は、何も受け取らなかったものとして扱います。
        補足: 書き込み側が閉じて0バイトになった場合も、何も受け取らなかったものとして扱い、終了は別に検出します。
        """
        if self._display_fd is None:
            return None
        try:
            chunk = os.read(self._display_fd, 64)
        except BlockingIOError:
            chunk = b""
        self._display_report += chunk
        if b"\n" not in self._display_report:
            return None
        return self._display_report.split(b"\n", 1)[0].decode("ascii", "replace").strip()

    # {
    #   責務: [_wait_for_display: Xvfbが自分の番号を報告し、その番号で接続を受け付けるまで待つ]
    #   処理: [終了・報告・時間切れの順に調べて繰り返す。報告が来たら番号を照合し、接続も確かめる]
    #   引数: [なし] 戻り値: [なし]
    #   副作用: [報告の読み取り側を、待ちが終わったときに閉じる]
    #   エラー: [SpdHostFailure(DISPLAY_NOT_READY): Xvfbが終了した、報告の番号が違う、時間内に接続できない]
    #   補足: [報告の番号が違うのは、別のXサーバーが同じ番号を取った場合。自分のXvfbの報告だけを準備完了の証拠にする]
    # }
    def _wait_for_display(self) -> None:
        """Xvfbが自分の番号を報告し、その番号で接続を受け付けるまで待ちます。

        処理: 終了・報告・時間切れの順に調べて繰り返します。報告が来たら番号を照合し、接続も確かめます。
        引数: なし。戻り値: なし。
        副作用: 報告の読み取り側を、待ちが終わったときに閉じます。
        エラー: SpdHostFailure(DISPLAY_NOT_READY): Xvfbが終了した、報告の番号が違う、時間内に接続できない
        補足: 報告の番号が違うのは、別のXサーバーが同じ番号を取った場合です。自分のXvfbの報告だけを準備完了の証拠にします。
        """
        xvfb = self._processes[-1][1]
        expected = display_number(self._config.display)
        deadline = self._clock() + self._config.startup_timeout_s
        try:
            while True:
                code = xvfb.poll()
                if code is not None:
                    raise SpdHostFailure(
                        SpdHostFailureKind.DISPLAY_NOT_READY,
                        f"Xvfb exited with code {code}",
                    )
                reported = self._read_reported_display()
                if reported is not None:
                    if reported != expected:
                        raise SpdHostFailure(
                            SpdHostFailureKind.DISPLAY_NOT_READY,
                            f"Xvfb reported display {reported}, expected {expected}",
                        )
                    if self._display_ready(self._config.display):
                        return
                if self._clock() >= deadline:
                    raise SpdHostFailure(
                        SpdHostFailureKind.DISPLAY_NOT_READY,
                        f"display {self._config.display} did not accept connections in time",
                    )
                self._sleeper(POLL_SECONDS)
        finally:
            self._close_display_fd()

    # {
    #   責務: [_wait_for_game_ready: ゲームのログに描画の初期化の目印が出るまで待つ。未ビルドに見え、first_build_timeout_sがあれば、その上限（startup_timeout_sより短くならない）で待つ]
    #   処理: [上限を決めてから、ログの目印・ゲームの終了・時間切れの順に調べて繰り返す]
    #   引数: [game: ゲームのPopen相当] 戻り値: [なし]
    #   エラー: [SpdHostFailure(START_FAILED): 準備の前にゲームが終了, SpdHostFailure(GAME_NOT_READY): 時間内に目印が出ない]
    # }
    def _wait_for_game_ready(self, game: Any) -> None:
        limit = self._config.startup_timeout_s
        first_build = self._config.first_build_timeout_s
        if first_build is not None and not self._is_built(self._config):
            limit = max(limit, first_build)
        deadline = self._clock() + limit
        path = log_path(self._config, "game")
        while True:
            if self._config.ready_marker in self._read_log(path):
                return
            code = game.poll()
            if code is not None:
                raise SpdHostFailure(
                    SpdHostFailureKind.START_FAILED,
                    f"game exited with code {code} before it was ready",
                )
            if self._clock() >= deadline:
                raise SpdHostFailure(
                    SpdHostFailureKind.GAME_NOT_READY,
                    f"log did not show {self._config.ready_marker!r} in time",
                )
            self._sleeper(POLL_SECONDS)

    # {
    #   責務: [_read_log: ログの先頭からMAX_LOG_BYTESまでを文字列で読む。無ければ空文字列。
    #     目印が上限より後ろに出る場合は見つからず、時間切れ（GAME_NOT_READY）になる]
    #   引数: [path: ログファイル] 戻り値: [文字列。不正なバイトは置換する]
    # }
    @staticmethod
    def _read_log(path: Path) -> str:
        try:
            with path.open("rb") as handle:
                return handle.read(MAX_LOG_BYTES).decode("utf-8", errors="replace")
        except OSError:
            return ""

    # {
    #   責務: [_stop_all: 起動と逆の順に全プロセスを止め、止まらなかったものの名前を返す。停止関数が例外を出したものも、止まらなかったものとして扱う。
    #   処理: [起動と逆の順に停止関数を呼ぶ。Falseを返したものと、例外を出したものを、残プロセスとして一覧に残す]
    #     止まらなかったプロセスは一覧に残し、再度のstopで止め直せるようにする（追跡を失わない）]
    #   引数: [なし] 戻り値: [止まらなかったプロセスの名前のlist]
    # }
    def _stop_all(self) -> list[str]:
        survivors = []
        remaining = []
        for name, process in reversed(self._processes):
            try:
                stopped = self._stopper(process, self._config.stop_grace_s)
            except Exception as error:
                # 停止関数が例外を出した場合も、止まらなかったものとして記録する（他のプロセスの停止と、本文の例外を妨げない）
                LOGGER.warning("SpdHost: stopping %s raised %r", name, error)
                stopped = False
            if not stopped:
                survivors.append(name)
                remaining.append((name, process))
        self._processes = list(reversed(remaining))
        return survivors

    # {
    #   責務: [_stop_all_quietly: 起動失敗の後始末で、止まらないプロセスがあっても例外を出さずに全部止める]
    #   処理: [_stop_allを呼び、結果の名前の一覧は捨てる]
    #   引数: [なし] 戻り値: [なし]
    # }
    def _stop_all_quietly(self) -> None:
        self._stop_all()
