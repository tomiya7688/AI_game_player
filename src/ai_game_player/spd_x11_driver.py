"""Xvfb上の画面取得（ImageMagickのimport）と入力（xdotool＝XTEST）を、外部コマンドとして実行する。"""

from collections.abc import Callable, Mapping, Sequence
import subprocess

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind

Runner = Callable[[Sequence[str], Mapping[str, str], float], bytes]
COMMAND_TIMEOUT_SECONDS = 10.0


# {
#   責務: [run_command: コマンドをシェルを介さず実行し、標準出力を返す。失敗は型つきで通知する]
#   引数: [command: コマンド, env: 環境変数, timeout_s: 上限秒] 戻り値: [標準出力のbytes]
#   処理: [subprocessで実行し、時間切れ・非ゼロ終了は再試行可、実行ファイルなし・OSErrorは再試行不可の失敗にする]
#   エラー: [SpdAdapterFailure(TOOL_MISSING): 実行ファイルが無い, (CAPTURE_FAILED): 非ゼロ終了・時間切れ（この2つは再試行可能 retryable=True）、実行権限なし等のOSError（再試行不可）]
# }
def run_command(command: Sequence[str], env: Mapping[str, str], timeout_s: float) -> bytes:
    try:
        done = subprocess.run(
            list(command), env=dict(env), capture_output=True, timeout=timeout_s, check=False, stdin=subprocess.DEVNULL
        )
    except FileNotFoundError as error:
        raise SpdAdapterFailure(SpdAdapterFailureKind.TOOL_MISSING, f"{command[0]} not found") from error
    except OSError as error:
        raise SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, f"cannot run {command[0]}: {error}") from error
    except subprocess.TimeoutExpired as error:
        raise SpdAdapterFailure(
            SpdAdapterFailureKind.CAPTURE_FAILED, f"{command[0]} timed out", retryable=True
        ) from error
    if done.returncode != 0:
        raise SpdAdapterFailure(
            SpdAdapterFailureKind.CAPTURE_FAILED,
            f"{command[0]} exited {done.returncode}: {done.stderr[:100].decode('utf-8', 'replace')}",
            retryable=True,
        )
    return done.stdout


# {
#   責務: [X11Driver: 指定displayの画面をPNGで取り、クリックとキーをXTESTで送る。ゲーム内部には触れない。SpdScreenDriver（差し替え口）のLinux実装]
#   フィールド: [_display: 対象display, _runner: コマンド実行（試験で差し替える）]
# }
class X11Driver:
    # {
    #   責務: [__init__: 対象displayと実行関数を受け取る] 引数: [display: 例 ":90", runner: 既定は実コマンド] 戻り値: [なし]
    # }
    def __init__(self, display: str, runner: Runner = run_command) -> None:
        self._display = display
        self._runner = runner

    def _env(self) -> dict[str, str]:
        return {"DISPLAY": self._display, "PATH": "/usr/local/bin:/usr/bin:/bin"}

    # {
    #   責務: [capture_png: 画面全体をPNGのbytesで返す]
    #   処理: [importで画面を取り、PNGの先頭の印を確かめる] 引数: [なし] 戻り値: [PNGのbytes] エラー: [SpdAdapterFailure]
    # }
    def capture_png(self) -> bytes:
        data = self._runner(("import", "-window", "root", "png:-"), self._env(), COMMAND_TIMEOUT_SECONDS)
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise SpdAdapterFailure(SpdAdapterFailureKind.CAPTURE_FAILED, "output is not a PNG", retryable=True)
        return data

    # {
    #   責務: [click: 座標へ移動して左クリックする] 引数: [x, y: 画面座標] 戻り値: [なし]
    # }
    def click(self, x: int, y: int) -> None:
        self._input(("xdotool", "mousemove", str(x), str(y), "click", "1"))

    # {
    #   責務: [press_key: キーを1回押す] 引数: [key: xdotoolのキー名] 戻り値: [なし]
    # }
    def press_key(self, key: str) -> None:
        self._input(("xdotool", "key", "--", key))

    def _input(self, command: Sequence[str]) -> None:
        try:
            self._runner(command, self._env(), COMMAND_TIMEOUT_SECONDS)
        except SpdAdapterFailure as error:
            if error.kind is SpdAdapterFailureKind.TOOL_MISSING:
                raise
            raise SpdAdapterFailure(SpdAdapterFailureKind.INPUT_FAILED, error.detail) from error
