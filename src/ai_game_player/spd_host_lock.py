"""プロセス間の排他に使う、ファイルのロック（flock）。持ち主のプロセスが落ちるとOSが自動で解放する。"""

import errno
import os
from pathlib import Path
import stat


# {
#   責務: [FileLock: 1つのロックファイルを、非ブロッキングで排他的に確保・解放する。
#     flockはプロセスの終了（異常終了を含む）でOSが解放するため、古いPIDファイルのように残骸が居座らない]
#   フィールド: [_path: ロックファイルの場所, _fd: 確保中のファイル記述子。未確保ならNone]
# }
class FileLock:
    # {
    #   責務: [__init__: ロックファイルの場所を受け取る。この時点では何も確保しない]
    #   処理: [パスを保持し、確保状態を未確保にする]
    #   引数: [path: ロックファイルのパス] 戻り値: [なし]
    # }
    def __init__(self, path: Path) -> None:
        self._path = path
        self._fd: int | None = None

    # {
    #   責務: [_open: ロックファイルを、他のユーザーも開けて、悪用されにくい形で開く]
    #   処理: [読み取り専用で開く（flockは読み取り専用でも確保できるため、別のユーザーが作ったファイルも開ける）。
    #     まず作成せずに開き、無ければ排他的に作成する（他人のファイルへのO_CREAT拒否に当たらない）。
    #     シンボリックリンクは辿らず、待たずに開き、通常のファイルでなければ拒否する（FIFOでの停止を防ぐ）]
    #   引数: [なし] 戻り値: [ファイル記述子]
    #   副作用: [ロックファイルを作る（中身は空）]
    #   エラー: [OSError: 開けない・通常のファイルでない]
    # }
    def _open(self) -> int:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        try:
            fd = os.open(self._path, flags)
        except FileNotFoundError:
            try:
                fd = os.open(self._path, flags | os.O_CREAT | os.O_EXCL, 0o666)
            except FileExistsError:
                fd = os.open(self._path, flags)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            raise OSError(errno.EINVAL, f"lock path is not a regular file: {self._path}")
        return fd

    # {
    #   責務: [acquire: ロックを待たずに確保を試みる。確保済みなら何もせずTrue]
    #   処理: [親ディレクトリを作り、ロックファイルを開いて、非ブロッキングでflockする。
    #     他のプロセスが持っている時（BlockingIOError）だけFalseにし、それ以外のOSErrorは原因を隠さず伝える。
    #     Linux以外ではfcntlが無いので、ここで読み込む]
    #   引数: [なし] 戻り値: [確保できればTrue。他のプロセスが持っていればFalse]
    #   副作用: [ロックファイルを作る（中身は空）]
    #   エラー: [OSError: ロックファイルを開けない・通常のファイルでない・flockが競合以外で失敗。呼び出し側が型つきの失敗へ変える]
    # }
    def acquire(self) -> bool:
        import fcntl

        if self._fd is not None:
            return True
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd = self._open()
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        except OSError:
            os.close(fd)
            raise
        self._fd = fd
        return True

    # {
    #   責務: [release: 確保中のロックを手放す。未確保なら何もしない]
    #   処理: [記述子を閉じる（flockも解放される）。ロックファイル自体は消さない（消すと別プロセスと別のファイルをロックしてしまうため）]
    #   引数: [なし] 戻り値: [なし]
    #   副作用: [ファイル記述子を閉じる]
    # }
    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
