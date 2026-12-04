"""プロセス間の排他に使う、ファイルのロック（flock）。持ち主のプロセスが落ちるとOSが自動で解放する。"""

from pathlib import Path
from typing import Any


# {
#   責務: [FileLock: 1つのロックファイルを、非ブロッキングで排他的に確保・解放する。
#     flockはプロセスの終了（異常終了を含む）でOSが解放するため、古いPIDファイルのように残骸が居座らない]
#   フィールド: [_path: ロックファイルの場所, _handle: 確保中のファイルオブジェクト。未確保ならNone]
# }
class FileLock:
    # {
    #   責務: [__init__: ロックファイルの場所を受け取る。この時点では何も確保しない]
    #   引数: [path: ロックファイルのパス] 戻り値: [なし]
    # }
    def __init__(self, path: Path) -> None:
        self._path = path
        self._handle: Any = None

    # {
    #   責務: [acquire: ロックを待たずに確保を試みる。確保済みなら何もせずTrue]
    #   処理: [親ディレクトリを作り、ロックファイルを開いて、非ブロッキングでflockする。Linux以外ではfcntlが無いのでここで読み込む]
    #   引数: [なし] 戻り値: [確保できればTrue。他のプロセスが持っていればFalse]
    #   副作用: [ロックファイルを作る（中身は空）]
    #   エラー: [OSError: ロックファイルを開けない（権限など）。呼び出し側が型つきの失敗へ変える]
    # }
    def acquire(self) -> bool:
        import fcntl

        if self._handle is not None:
            return True
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = self._path.open("a")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    # {
    #   責務: [release: 確保中のロックを手放す。未確保なら何もしない]
    #   引数: [なし] 戻り値: [なし]
    #   副作用: [ファイルを閉じる（flockも解放される）。ロックファイル自体は消さない（消すと別プロセスと別のファイルをロックしてしまうため）]
    # }
    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None
