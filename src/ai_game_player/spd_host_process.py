"""外部プロセスをプロセスグループごと起動・停止する。孫プロセスを残さないための下層。"""

from collections.abc import Mapping, Sequence
import os
from pathlib import Path
import signal
import subprocess

KILL_WAIT_SECONDS = 5.0


# {
#   責務: [start_process_group: コマンドを新しいセッション（プロセスグループ）で起動し、出力をログファイルへ追記する]
#   引数: [command: シェルを介さず実行するコマンド, env: 環境変数, log_path: 標準出力・標準エラーの追記先,
#     cwd: 実行時の作業ディレクトリ。Noneなら呼び出し側のものを引き継ぐ（gradlewはチェックアウトの中で動かす必要がある）]
#   戻り値: [subprocess.Popen。標準入力は閉じる]
#   副作用: [log_pathの親ディレクトリを作り、ログファイルを開く（Popenへ渡した後、親側は閉じる）]
#   エラー: [OSError: コマンドが見つからない・起動できない]
# }
def start_process_group(
    command: Sequence[str],
    env: Mapping[str, str],
    log_path: Path,
    cwd: Path | None = None,
) -> subprocess.Popen[bytes]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log:
        return subprocess.Popen(
            list(command),
            env=dict(env),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
        )


# {
#   責務: [_signal_group: プロセスグループ全体へシグナルを送る。既に無ければ何もしない]
#   引数: [process: 対象のPopen, sig: 送るシグナル] 戻り値: [なし]
# }
def _signal_group(process: subprocess.Popen[bytes], sig: int) -> None:
    try:
        if os.name == "nt":
            process.send_signal(sig)
        else:
            os.killpg(process.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


# {
#   責務: [stop_process_group: 停止要求（SIGTERM）→猶予→強制停止（SIGKILL）の順で、グループ全体を止める]
#   引数: [process: 対象のPopen, grace_s: 停止要求から強制停止までの猶予秒]
#   戻り値: [リーダープロセスが終了していればTrue。強制停止の後も終了しなければFalse]
#   副作用: [プロセスグループへシグナルを送り、リーダーの終了を待つ]
# }
def stop_process_group(process: subprocess.Popen[bytes], grace_s: float) -> bool:
    if process.poll() is None:
        _signal_group(process, signal.SIGTERM)
        try:
            process.wait(timeout=grace_s)
        except subprocess.TimeoutExpired:
            pass
    kill_signal = getattr(signal, "SIGKILL", signal.SIGTERM)
    # リーダーが終了していても孫プロセスが残りうるので、グループへ強制停止を送る。
    # リーダーを回収した後はpgidが他のプロセスに再利用される可能性がごく小さく残るが、
    # 孫プロセス（Gradleが起動するJava）を残さないことを優先する。
    _signal_group(process, kill_signal)
    try:
        process.wait(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    return True
