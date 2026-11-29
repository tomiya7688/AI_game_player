"""仮想ディスプレイ（X11）が接続を受け付けるかを調べる。"""

import socket

X11_SOCKET_DIR = "/tmp/.X11-unix"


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
