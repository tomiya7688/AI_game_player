"""Shattered Pixel Dungeonを、別プロセスのXvfb上で起動・監視・強制停止するホスト。

評価側のTimeout（#173は同期呼び出しを強制停止できない）から切り離すため、ゲームは別プロセスで動かし、
停止はプロセスグループ全体への強制停止で行う。ゲーム本体・素材・ビルド成果物は扱わない。
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import time
from typing import Any

from ai_game_player.spd_host_commands import (
    data_home,
    game_command,
    host_environment,
    window_manager_command,
    xvfb_command,
)
from ai_game_player.spd_host_config import SpdHostConfig
from ai_game_player.spd_host_display import display_accepts_connections
from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind
from ai_game_player.spd_host_process import start_process_group, stop_process_group
from ai_game_player.spd_host_workspace import log_path, prepare_workspace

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
#     _processes: 起動順の(名前, Popen)。空なら未起動]
# }
class SpdHost:
    # {
    #   責務: [__init__: 設定と、外部との接点（起動・停止・ディスプレイ確認・時計）を受け取る。既定は実プロセスと実時計]
    #   引数: [config: 検査済みの設定, base_env: 環境変数の元。Noneならos.environ, 他は試験用の差し替え口] 戻り値: [なし]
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
    ) -> None:
        self._config = config
        self._base_env = dict(os.environ if base_env is None else base_env)
        self._starter = starter
        self._stopper = stopper
        self._display_ready = display_ready
        self._clock = clock
        self._sleeper = sleeper
        self._processes: list[tuple[str, Any]] = []

    # {
    #   責務: [start: 作業領域を用意し、Xvfb→ウィンドウマネージャ→ゲームの順に起動して、ゲームの描画の準備を待つ]
    #   引数: [なし] 戻り値: [SpdHostSession]
    #   副作用: [外部プロセスを起動し、作業領域を書き換える。失敗時は起動済みのプロセスを止める]
    #   エラー: [SpdHostFailure: UNSUPPORTED_PLATFORM・INVALID_CONFIG・START_FAILED・DISPLAY_NOT_READY・GAME_NOT_READY]
    # }
    def start(self) -> SpdHostSession:
        if os.name == "nt":
            raise SpdHostFailure(
                SpdHostFailureKind.UNSUPPORTED_PLATFORM,
                "SpdHost needs Xvfb and runs on Linux only",
            )
        if self._processes:
            raise SpdHostFailure(
                SpdHostFailureKind.START_FAILED, "host is already started"
            )
        prepare_workspace(self._config)
        env = host_environment(self._base_env, self._config)
        try:
            self._launch("xvfb", xvfb_command(self._config), env)
            self._wait_for_display()
            if self._config.use_window_manager:
                self._launch(
                    "window_manager", window_manager_command(self._config), env
                )
            game = self._launch(
                "game", game_command(self._config), env, self._config.spd_root
            )
            self._wait_for_game_ready(game)
        except SpdHostFailure:
            self._stop_all_quietly()
            raise
        return SpdHostSession(
            display=self._config.display,
            data_home=data_home(self._config),
            game_log=log_path(self._config, "game"),
            game_pid=game.pid,
        )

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
    #   引数: [なし] 戻り値: [なし。未起動なら何もしない]
    #   副作用: [プロセスグループへ停止要求と強制停止を送る]
    #   エラー: [SpdHostFailure(STOP_FAILED): 強制停止の後も終了しないプロセスがあった]
    # }
    def stop(self) -> None:
        survivors = self._stop_all()
        if survivors:
            raise SpdHostFailure(
                SpdHostFailureKind.STOP_FAILED, "did not exit: " + ", ".join(survivors)
            )

    # {
    #   責務: [__enter__/__exit__: with文でstartとstopを対にする。exitは本文の例外を握りつぶさず、停止の失敗も通知しない（本文の例外を隠さないため）]
    #   引数: [例外情報] 戻り値: [enter: SpdHostSession, exit: None]
    # }
    def __enter__(self) -> SpdHostSession:
        return self.start()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._stop_all_quietly()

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
    ) -> Any:
        path = log_path(self._config, name)
        path.unlink(missing_ok=True)
        try:
            process = self._starter(command, env, path, cwd)
        except OSError as error:
            raise SpdHostFailure(
                SpdHostFailureKind.START_FAILED,
                f"cannot start {name} ({command[0]}): {error}",
            ) from error
        self._processes.append((name, process))
        return process

    # {
    #   責務: [_wait_for_display: Xvfbが接続を受け付けるまで、上限秒だけ待つ]
    #   引数: [なし] 戻り値: [なし]
    #   エラー: [SpdHostFailure(DISPLAY_NOT_READY): Xvfbが終了した、または時間内に接続できない]
    # }
    def _wait_for_display(self) -> None:
        xvfb = self._processes[-1][1]
        deadline = self._clock() + self._config.startup_timeout_s
        while not self._display_ready(self._config.display):
            code = xvfb.poll()
            if code is not None:
                raise SpdHostFailure(
                    SpdHostFailureKind.DISPLAY_NOT_READY,
                    f"Xvfb exited with code {code}",
                )
            if self._clock() >= deadline:
                raise SpdHostFailure(
                    SpdHostFailureKind.DISPLAY_NOT_READY,
                    f"display {self._config.display} did not accept connections in time",
                )
            self._sleeper(POLL_SECONDS)

    # {
    #   責務: [_wait_for_game_ready: ゲームのログに描画の初期化の目印が出るまで待つ]
    #   引数: [game: ゲームのPopen相当] 戻り値: [なし]
    #   エラー: [SpdHostFailure(START_FAILED): 準備の前にゲームが終了, SpdHostFailure(GAME_NOT_READY): 時間内に目印が出ない]
    # }
    def _wait_for_game_ready(self, game: Any) -> None:
        deadline = self._clock() + self._config.startup_timeout_s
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
    #   責務: [_stop_all: 起動と逆の順に全プロセスを止め、止まらなかったものの名前を返す。
    #     止まらなかったプロセスは一覧に残し、再度のstopで止め直せるようにする（追跡を失わない）]
    #   引数: [なし] 戻り値: [止まらなかったプロセスの名前のlist]
    # }
    def _stop_all(self) -> list[str]:
        survivors = []
        remaining = []
        for name, process in reversed(self._processes):
            if not self._stopper(process, self._config.stop_grace_s):
                survivors.append(name)
                remaining.append((name, process))
        self._processes = list(reversed(remaining))
        return survivors

    # {
    #   責務: [_stop_all_quietly: 失敗の後始末や__exit__で、止まらないプロセスがあっても例外を出さずに全部止める]
    #   引数: [なし] 戻り値: [なし]
    # }
    def _stop_all_quietly(self) -> None:
        self._stop_all()
