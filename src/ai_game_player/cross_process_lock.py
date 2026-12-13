from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


# {
#   "責務": "プロセス間で排他するadvisoryファイルロックを提供するコンテキストマネージャ",
#   "処理": "ファイルを開き、NTでは空ならロック用番兵1バイトを書き、deadlineまで非ブロッキングロックを再試行する",
#   "引数": ["path: ロックファイル", "timeout_seconds: 取得期限(秒)", "poll_seconds: 再試行間隔(秒)"],
#   "戻り値": [],
#   "副作用": "ロックファイルの作成と、NTでの番兵1バイト書込み",
#   "エラー": "期限超過でTimeoutError、タイミング不正でValueError",
#   "補足": "NTで別ハンドルがロック中の番兵書込みPermissionErrorは無視し、ロック再試行に任せる。それ以外のOSErrorは再送出する"
# }
@contextmanager
def cross_process_file_lock(
    path: Path,
    *,
    timeout_seconds: float = 0.5,
    poll_seconds: float = 0.005,
) -> Iterator[None]:
    """Dependency-free advisory file lock released automatically on process exit."""

    if timeout_seconds <= 0 or poll_seconds <= 0:
        raise ValueError("file lock timing must be positive")
    path = Path(path)
    # 既存directoryでは毎回のmkdir/statを省く（heartbeatのGIL再取得回数を減らす、Issue #794）。
    try:
        stream = path.open("a+b")
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a+b")
    locked = False
    try:
        if os.name == "nt":
            # 番兵は空ファイルの時だけ書く。別ハンドルが先頭バイトをロック済みだと
            # 書込みがPermissionErrorになるが、その場合は他者が書込み済みなので無視する。
            # PermissionError以外のOSErrorは想定外の障害なので再送出する。
            # Pythonのバッファに残すとclose時に再失敗するため、os.writeで直接書く。
            if os.fstat(stream.fileno()).st_size == 0:
                try:
                    os.write(stream.fileno(), b"\0")
                except PermissionError:
                    pass
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                _lock(stream)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"cross-process file lock timed out: {path}")
                time.sleep(poll_seconds)
        yield
    finally:
        try:
            if locked:
                _unlock(stream)
        finally:
            stream.close()


def _lock(stream) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        return
    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(stream) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
