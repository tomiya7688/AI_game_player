"""仮想ディスプレイ（X11）が接続を受け付けるかを調べる。"""

import os
from pathlib import Path
import socket

from ai_game_player.spd_host_failure import SpdHostFailure, SpdHostFailureKind
from ai_game_player.spd_host_lock import FileLock

X11_SOCKET_DIR = "/tmp/.X11-unix"
X11_LOCK_DIR = "/tmp"


# {
#   責務: [default_claim_dir: display確保の目印（ロックファイル）を置く場所を返す。/tmpは掃除（tmpfiles）で保持中のロックが消されうるため使わない]
#   処理: [XDG_RUNTIME_DIRがあれば（利用者ごとの実行時領域。ログアウトまで消えない）その下、無ければ~/.cache の下の専用ディレクトリ]
#   引数: [なし] 戻り値: [Path]
#   補足: [X11の目印（/tmp/.X<番号>-lock）はXサーバーが作るもので、ここでは変えられない。このロックは、SpdHost同士の確保だけに使う]
# }
def default_claim_dir() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime) if runtime else Path.home() / ".cache"
    return base / "ai_game_player" / "spd_host_claims"


CLAIM_DIR = default_claim_dir()
AUTO_FIRST_DISPLAY, AUTO_LAST_DISPLAY = 90, 99


# {
#   責務: [display_accepts_connections: Xサーバーのunixソケットへ接続でき、ディスプレイが使える状態かを返す]
#   引数: [display: ":90" のようなdisplay名] 戻り値: [接続できればTrue。ソケットが無い・拒否されればFalse]
#   副作用: [ソケットへ一瞬接続して閉じる。データは送らない]
# }
def display_accepts_connections(display: str) -> bool:
    path = f"{X11_SOCKET_DIR}/X{display.lstrip(':')}"
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(1.0)
    try:
        probe.connect(path)
    except OSError:
        return False
    finally:
        probe.close()
    return True


# {
#   責務: [display_number: displayの番号を、先頭の0を除いた1つの表記にそろえる（":090"と":90"は同じdisplay）]
#   処理: [":"を除いた数字を整数にして、文字列に戻す]
#   引数: [display: ":90" のようなdisplay名] 戻り値: [番号の文字列（例 "90"）]
# }
def display_number(display: str) -> str:
    return str(int(display.lstrip(":")))


# {
#   責務: [display_in_use: 他のXサーバー（このホスト以外を含む）が、そのdisplayを使っているように見えるかを返す]
#   処理: [/tmp/.X<番号>-lock（Xサーバーが作る目印）か、/tmp/.X11-unix/X<番号>（unixソケット）のどちらかがあれば使用中とする]
#   引数: [display: ":90" のようなdisplay名, lock_dir: 目印の置き場, socket_dir: ソケットの置き場（試験で差し替える）] 戻り値: [使用中に見えればTrue]
#   補足: [Xサーバーが落ちて目印だけ残った場合も使用中と扱う（安全側。別のdisplayへ逃がせばよい）]
# }
def display_in_use(
    display: str, lock_dir: str = X11_LOCK_DIR, socket_dir: str = X11_SOCKET_DIR
) -> bool:
    number = display_number(display)
    return (
        Path(f"{lock_dir}/.X{number}-lock").exists()
        or Path(f"{socket_dir}/X{number}").exists()
    )


# {
#   責務: [claim_display: Xvfbに使うdisplayを1つ確保し、他のSpdHostと取り合わないよう、確保の目印（flock）を持つ]
#   処理: [requestedが"auto"なら:90〜:99を順に探し、固定のdisplayならそれだけを調べる。他のXサーバーが使用中、または他のSpdHostが確保済みなら採用しない]
#   引数: [requested: ":90" のような固定値、または"auto", is_in_use: 使用中の判定（試験で差し替える）, claim_dir: 確保の目印を置く場所] 戻り値: [(確定したdisplay, 確保したFileLock)]
#   副作用: [claim_dir/.spd_host_display_<番号>.lock を作ってflockする。呼び出し側がrelease()する]
#   エラー: [SpdHostFailure(DISPLAY_IN_USE): 固定のdisplayが使用中、autoで空きが無い、確保の目印を作れない（権限など）]
# }
def claim_display(
    requested: str,
    is_in_use=display_in_use,
    claim_dir: Path = CLAIM_DIR,
) -> tuple[str, FileLock]:
    if requested == "auto":
        candidates = [
            f":{number}" for number in range(AUTO_FIRST_DISPLAY, AUTO_LAST_DISPLAY + 1)
        ]
    else:
        candidates = [requested]
    for candidate in candidates:
        display = f":{display_number(candidate)}"
        if is_in_use(display):
            continue
        lock = FileLock(claim_dir / f".spd_host_display_{display_number(display)}.lock")
        try:
            claimed = lock.acquire()
        except OSError as error:
            raise SpdHostFailure(
                SpdHostFailureKind.DISPLAY_IN_USE,
                f"cannot create display claim file: {error}",
            ) from error
        if claimed:
            return display, lock
    raise SpdHostFailure(
        SpdHostFailureKind.DISPLAY_IN_USE,
        f"no free display for {requested!r} (in use by another X server or SpdHost; "
        "if no X server runs, remove the stale /tmp/.X<number>-lock and /tmp/.X11-unix/X<number>)",
    )
