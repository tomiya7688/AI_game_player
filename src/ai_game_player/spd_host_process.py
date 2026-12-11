"""外部プロセスをプロセスグループごと起動・停止する。孫プロセスを残さないための下層。"""

from collections.abc import Mapping, Sequence
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import weakref

KILL_WAIT_SECONDS = 5.0
# 番人（watchdog）の処理。標準入力に1バイトも来ない（持ち主が死んで閉じた）か、"b"（正常な停止）かで分ける。
# 持ち主が死んだ時だけ、プロセスグループ全体を強制停止する。正常な停止の後は何もせず終わる。
WATCHDOG_CODE = (
    "import os, signal, sys\n"
    "data = os.read(0, 1)\n"
    "if data == b'b':\n"
    "    sys.exit(0)\n"
    "try:\n"
    "    os.killpg(int(sys.argv[1]), signal.SIGKILL)\n"
    "except (ProcessLookupError, PermissionError):\n"
    "    pass\n"
)
BYE = b"b"
# 起動したプロセス → その番人。停止が済むまで保持する（持ち主が死んだ時に子を残さないため）
# 起動したプロセスの参照が無くなった（持ち主が手放した）時は、番人の書き込み側も解放され、番人がグループを止める（意図した動作）。
_GUARDS: "weakref.WeakKeyDictionary[subprocess.Popen[bytes], subprocess.Popen[bytes]]" = weakref.WeakKeyDictionary()


# {
#   責務: [start_process_group: コマンドを新しいセッション（プロセスグループ）で起動し、出力をログファイルへ追記する]
#   引数: [command: シェルを介さず実行するコマンド, env: 環境変数, log_path: 標準出力・標準エラーの追記先,
#     cwd: 実行時の作業ディレクトリ。Noneなら呼び出し側のものを引き継ぐ（gradlewはチェックアウトの中で動かす必要がある）]
#   戻り値: [subprocess.Popen。標準入力は閉じる]
#   副作用: [log_pathの親ディレクトリを作り、ログファイルを開く（Popenへ渡した後、親側は閉じる）]
#   補足: [持ち主（このPythonプロセス）が停止を経ずに終わる、またはPopenの参照を手放しても、番人がグループを強制停止する（孤児の防止）。Windowsでは番人を作らない]
#   エラー: [OSError: コマンドが見つからない・起動できない・番人を作れない（その時は起動したグループを止めてから投げる）]
# }
def start_process_group(
    command: Sequence[str],
    env: Mapping[str, str],
    log_path: Path,
    cwd: Path | None = None,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen[bytes]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("ab") as log:
        process = subprocess.Popen(
            list(command),
            env=dict(env),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=os.name != "nt",
            pass_fds=tuple(pass_fds),
        )
    if os.name != "nt":
        try:
            _GUARDS[process] = _start_watchdog(process.pid)
        except OSError:
            _signal_group(process, getattr(signal, "SIGKILL", signal.SIGTERM))
            raise
    return process


# {
#   責務: [_start_watchdog: プロセスグループの番人を1つ起動する。持ち主が死ぬと、標準入力が閉じて番人がグループを止める]
#   処理: [番人を別セッションで起動する（Ctrl+Cの影響を受けないため）。持ち主は標準入力（書き込み側）を保持し、停止時に"b"を送って閉じる]
#   引数: [pgid: 守るプロセスグループ（リーダーのpid）] 戻り値: [番人のPopen（標準入力は書き込み側）]
#   エラー: [OSError: 番人を起動できない]
# }
def _start_watchdog(pgid: int) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-c", WATCHDOG_CODE, str(pgid)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


# {
#   責務: [_release_watchdog: 正常に止まったプロセスの番人を、停止を知らせて終わらせる]
#   処理: [番人が無ければ何もしない。"b"を送って標準入力を閉じ、番人の終了を短く待つ]
#   引数: [process: 停止が済んだプロセス] 戻り値: [なし]
#   副作用: [番人のプロセスを回収する]
# }
def _release_watchdog(process: subprocess.Popen[bytes]) -> None:
    guard = _GUARDS.pop(process, None)
    if guard is None:
        return
    try:
        if guard.stdin is not None:
            guard.stdin.write(BYE)
            guard.stdin.close()
        guard.wait(timeout=KILL_WAIT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        pass  # 番人は既に終わっている、または終わらない場合も、グループは止まっているので無害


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
#   戻り値: [グループの全員（孫を含む）が止まり、リーダーも回収できたならTrue。残りが止まらなければFalse]
#   処理: [リーダーの終了→グループに生きた子孫が残っていないこと、の順に確かめる。残っていれば番人は残し、Falseを返す]
#   副作用: [プロセスグループへシグナルを送り、リーダーの終了を待つ。成功した時だけ番人を終わらせる]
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
    # 孫プロセス（Gradleが起動するJava）を残さないことを優先する。
    # リーダーを回収し、グループが空になった後で番人を終わらせる。その間に持ち主が死ぬと、再利用されたpgidを番人が殺す可能性が極めて小さく残る（残存リスク）。
    _signal_group(process, kill_signal)
    try:
        process.wait(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        return False
    if os.name != "nt" and not _wait_group_gone(process.pid, KILL_WAIT_SECONDS):
        return False  # 孫が残っている。番人は残し、止まったとはしない
    _release_watchdog(process)
    return True


# {
#   責務: [_wait_group_gone: プロセスグループに生きた（ゾンビでない）メンバーが無くなるまで、上限秒だけ待つ]
#   処理: [生きたメンバーが無ければ真。あれば短い間隔で確かめ直し、上限を過ぎたら偽]
#   引数: [pgid: プロセスグループ, timeout_s: 待つ上限秒] 戻り値: [bool]
# }
def _wait_group_gone(pgid: int, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while group_has_live_members(pgid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


# {
#   責務: [group_has_live_members: プロセスグループに、まだ動いているメンバー（ゾンビを除く）がいるかを返す。/proc（Linux）で見る]
#   処理: [/procの各プロセスのpgrpを読み、一致して状態がZ（ゾンビ）・X（消滅中）でないものがあればTrue。/procが無ければkillで存在だけ見る]
#   引数: [pgid: プロセスグループ] 戻り値: [bool]
#   補足: [ゾンビは親が回収するまで残るが、もう動いていないので止まったとみなす（PID1が回収しない環境でも誤って止まらないため）]
# }
def group_has_live_members(pgid: int) -> bool:
    proc = Path("/proc")
    if not proc.is_dir():
        try:
            os.killpg(pgid, 0)
            return True
        except PermissionError:
            return True  # 存在するが権限が無い（別の利用者のグループ）
        except ProcessLookupError:
            return False
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (
                (entry / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
            )
        except (OSError, IndexError):
            continue  # 読んでいる間に終わった
        if len(fields) > 2 and int(fields[2]) == pgid and fields[0] not in ("Z", "X"):
            return True
    return False
