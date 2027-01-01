"""Xvfb上の画面取得（ImageMagickのimport）と入力（xdotool＝XTEST）を、外部コマンドとして実行する。"""

from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
import math
import random
import re
import subprocess
import time

from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_motion import MotionSettings, plan_mouse_path

Runner = Callable[[Sequence[str], Mapping[str, str], float], bytes]
COMMAND_TIMEOUT_SECONDS = 10.0
# 1回の連打で受け付ける回数の上限
MAX_KEY_REPEATS = 50
# 保持する送信記録の件数の上限（超えた分は古いものから捨てる）
MAX_SENT_INPUTS = 1000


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
#   "責務": "SpdSentInput: 送った入力1件の記録。どの動きの設定で操作したかを後で報告できるようにする",
#   "フィールド": {"kind": "「click」または「key」", "target": "クリックは「x,y」、キーはキー名", "motion": "使った動きの設定（無しはNone）", "completed": "最後まで送れたか"},
#   "副作用": "なし（不変）"
# }
@dataclass(frozen=True)
class SpdSentInput:
    kind: str
    target: str
    motion: MotionSettings | None
    completed: bool


# {
#   責務: [X11Driver: 指定displayの画面をPNGで取り、クリックとキーをXTESTで送る。ゲーム内部には触れない。SpdScreenDriver（差し替え口）のLinux実装]
#   フィールド: [_display: 対象display, _runner: コマンド実行（試験で差し替える）, _motion: 動きの設定（Noneは瞬間移動と即時の押下）, _sleeper: 待ち（試験で差し替える）, _rng: 経路の揺れの乱数, _sent: 送信記録（MAX_SENT_INPUTS件まで）]
# }
class X11Driver:
    # {
    #   責務: [__init__: 対象display・実行関数・動きの設定を受け取る]
    #   引数: [display: 例 ":90", runner: 既定は実コマンド, motion: 動きの設定（既定None）, sleeper: 待ちの関数, rng: 乱数（Noneなら新規）]
    #   戻り値: [なし]
    # }
    def __init__(
        self,
        display: str,
        runner: Runner = run_command,
        *,
        motion: MotionSettings | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._display = display
        self._runner = runner
        self._motion = motion
        self._sleeper = sleeper
        self._rng = rng if rng is not None else random.Random()
        self._sent: deque[SpdSentInput] = deque(maxlen=MAX_SENT_INPUTS)

    # {
    #   責務: [sent_inputs: 送った入力の記録を古い順に返す] 引数: [なし] 戻り値: [SpdSentInputのtuple（写し）]
    # }
    @property
    def sent_inputs(self) -> tuple[SpdSentInput, ...]:
        return tuple(self._sent)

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
    #   責務: [click: 座標を左クリックして記録する]
    #   処理: [動きの設定が無ければ瞬間移動して即クリック。あれば負の座標を拒否し、経路に沿って移動してから、待ってクリックする]
    #   引数: [x, y: 画面座標] 戻り値: [なし]
    #   エラー: [ValueError: 動きの設定がありxかyが負（何も送らず、記録もしない）, SpdAdapterFailure: 現在位置が読めない、または送信の失敗（残りは送らない）]
    # }
    def click(self, x: int, y: int) -> None:
        if self._motion is not None and (x < 0 or y < 0):
            raise ValueError(f"click coordinates must be non-negative with motion settings, got ({x}, {y})")
        with self._recording("click", f"{x},{y}"):
            if self._motion is None:
                self._input(("xdotool", "mousemove", str(x), str(y), "click", "1"))
                return
            self._move_along_path(x, y, self._motion)
            self._sleeper(self._motion.click_delay_s)
            self._input(("xdotool", "click", "1"))

    # {
    #   責務: [press_key: キーを1回押して記録する]
    #   処理: [動きの設定が無ければxdotool key。あれば押下・押下時間の待ち・解放を送る]
    #   引数: [key: xdotoolのキー名] 戻り値: [なし] エラー: [SpdAdapterFailure]
    # }
    def press_key(self, key: str) -> None:
        with self._recording("key", key):
            if self._motion is None:
                self._input(("xdotool", "key", "--", key))
                return
            self._hold_key(key, self._motion.key_hold_s)

    # {
    #   "責務": "press_key_repeated: 同じキーを、設定の間隔を空けて連打する",
    #   "処理": ["press_keyをtimes回呼ぶ", "間にrepeat_interval_sだけ待つ（最後の後は待たない）", "失敗したら残りは送らない"],
    #   "引数": {"key": "xdotoolのキー名", "times": "回数（1からMAX_KEY_REPEATSまでのint）"},
    #   "戻り値": "なし",
    #   "エラー": {"ValueError": "動きの設定が無い、または回数が範囲外（何も送らない）", "SpdAdapterFailure": "送信の失敗"}
    # }
    def press_key_repeated(self, key: str, times: int) -> None:
        if self._motion is None:
            raise ValueError("press_key_repeated requires motion settings")
        if type(times) is not int or not 1 <= times <= MAX_KEY_REPEATS:
            raise ValueError(f"times must be an int within [1, {MAX_KEY_REPEATS}], got {times!r}")
        for index in range(times):
            if index:
                self._sleeper(self._motion.repeat_interval_s)
            self.press_key(key)

    # {
    #   "責務": "_recording: 囲んだ送信の成否を1件記録する",
    #   "処理": ["yieldで囲んだ送信を実行する", "正常に終わればcompletedをTrueにする", "finallyで1件追記し、例外はそのまま送出する"],
    #   "引数": {"kind": "「click」または「key」", "target": "対象の文字列"},
    #   "戻り値": "コンテキストマネージャ",
    #   "副作用": "_sentに追記する。例外（中断を含む）はcompleted=Falseで記録し、そのまま送出する"
    # }
    @contextmanager
    def _recording(self, kind: str, target: str) -> Iterator[None]:
        completed = False
        try:
            yield
            completed = True
        finally:
            self._sent.append(SpdSentInput(kind, target, self._motion, completed))

    # {
    #   "責務": "_move_along_path: 現在位置から目標まで、揺らぎのある経路を少しずつ移動する",
    #   "処理": ["目標はclickで非負と確認済み", "途中の点は揺らぎで負になり得るので、丸めて0未満は0にする（負の値はxdotoolがオプションと解釈する）", "直前と同じ画素は飛ばす", "各移動の前に、移動距離/速さだけ待つ"],
    #   "引数": {"x": "目標の画面x座標", "y": "目標の画面y座標", "motion": "動きの設定"},
    #   "戻り値": "なし",
    #   "エラー": "SpdAdapterFailure"
    # }
    def _move_along_path(self, x: int, y: int, motion: MotionSettings) -> None:
        previous = self._pointer_position()
        # 経路の末尾は目標ちょうどなので、途中の点を飛ばしても最後は目標に着く
        for point_x, point_y in plan_mouse_path(previous, (x, y), motion, self._rng):
            pixel = (max(0, round(point_x)), max(0, round(point_y)))
            if pixel == previous:
                continue
            self._sleeper(math.dist(previous, pixel) / motion.speed_px_per_s)
            self._input(("xdotool", "mousemove", str(pixel[0]), str(pixel[1])))
            previous = pixel

    # {
    #   "責務": "_pointer_position: マウスの現在位置を読む",
    #   "処理": ["getmouselocation --shellの出力を得る", "行頭のX=とY=の整数を探す", "どちらか無ければ失敗にする"],
    #   "引数": "なし",
    #   "戻り値": "(x, y)の整数タプル",
    #   "エラー": {"SpdAdapterFailure(INPUT_FAILED)": "取得の失敗、または出力にX=とY=の整数が無い"}
    # }
    def _pointer_position(self) -> tuple[int, int]:
        output = self._input(("xdotool", "getmouselocation", "--shell")).decode("utf-8", "replace")
        found_x = re.search(r"^X=(-?\d+)$", output, re.MULTILINE)
        found_y = re.search(r"^Y=(-?\d+)$", output, re.MULTILINE)
        if found_x is None or found_y is None:
            raise SpdAdapterFailure(SpdAdapterFailureKind.INPUT_FAILED, "cannot parse mouse location")
        return int(found_x[1]), int(found_y[1])

    # {
    #   "責務": "_hold_key: キーを押し、指定時間の後に離す",
    #   "処理": ["押下や待ちが失敗・中断した時も解放を一度試み、その解放の失敗は捨てて元の例外を送出する"],
    #   "引数": {"key": "xdotoolのキー名", "hold_s": "押下時間"},
    #   "戻り値": "なし",
    #   "エラー": {"SpdAdapterFailure": "押下または解放の失敗"}
    # }
    def _hold_key(self, key: str, hold_s: float) -> None:
        release = ("xdotool", "keyup", "--", key)
        try:
            self._input(("xdotool", "keydown", "--", key))
            self._sleeper(hold_s)
        except BaseException:
            with suppress(Exception):
                self._input(release)
            raise
        self._input(release)

    # {
    #   "責務": "_input: 入力用のコマンドを実行し、失敗を入力の失敗に変換する",
    #   "処理": ["runnerでコマンドを実行する", "TOOL_MISSINGはそのまま送出する", "それ以外の失敗はINPUT_FAILEDに変換する"],
    #   "引数": {"command": "コマンド"},
    #   "戻り値": "標準出力のbytes",
    #   "エラー": {"SpdAdapterFailure": "TOOL_MISSINGまたはINPUT_FAILED"}
    # }
    def _input(self, command: Sequence[str]) -> bytes:
        try:
            return self._runner(command, self._env(), COMMAND_TIMEOUT_SECONDS)
        except SpdAdapterFailure as error:
            if error.kind is SpdAdapterFailureKind.TOOL_MISSING:
                raise
            raise SpdAdapterFailure(SpdAdapterFailureKind.INPUT_FAILED, error.detail) from error
