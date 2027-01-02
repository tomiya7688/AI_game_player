"""SPDのHUD字形の学習と、ホスト起動からSessionの周回までを行う起動口。

runは--executeを指定した時だけキーを送る。判断は外部通信をしないローカル規則を使う。
"""

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.bounded_file import read_regular_file
from ai_game_player.run_control import RunController
from ai_game_player.runtime.session_composition import (
    RuntimeComposition,
    SessionRuntimeConfiguration,
)
from ai_game_player.spd_adapter import MAX_PNG_BYTES, SpdFrame, SpdScreenInputAdapter
from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_host import SpdHost
from ai_game_player.spd_host_config import (
    SUPPORTED_HEIGHT,
    SUPPORTED_WIDTH,
    SpdHostConfig,
)
from ai_game_player.spd_host_failure import SpdHostFailure
from ai_game_player.spd_hud_failure import SpdHudFailure
from ai_game_player.spd_hud_glyphs import Pixels
from ai_game_player.spd_hud_image import decode_png
from ai_game_player.spd_hud_models import SpdRecognition
from ai_game_player.spd_hud_recognizer import SpdHudRecognizer
from ai_game_player.spd_hud_store import load_hud_templates, save_hud_templates
from ai_game_player.spd_save_failure import SpdSaveFailure
from ai_game_player.spd_save_reader import read_game_state
from ai_game_player.spd_screen_driver import SpdScreenDriver
from ai_game_player.spd_session import (
    SpdFocusCheck,
    SpdLiveExecutor,
    SpdObservationSource,
    spd_pipeline_factory,
    validate_allowed_keys,
)
from ai_game_player.spd_ui_layout import SpdUiLayout
from ai_game_player.spd_x11_driver import Runner, X11Driver, run_command

MAX_STEPS = 50
MAX_LAYOUT_BYTES = 1_048_576
DEFAULT_WINDOW_TITLE = "Shattered Pixel Dungeon"
PROVIDER_NAME = "ローカル規則"


# {
#   "責務": "_Parser: 引数の誤りを、終了せずに例外にする",
#   "フィールド": []
# }
class _Parser(argparse.ArgumentParser):
    # {
    #   "責務": "引数の誤りを失敗として送出する",
    #   "処理": ["ValueErrorにする"],
    #   "引数": {"message": "argparseの説明"},
    #   "戻り値": [],
    #   "エラー": ["ValueError"]
    # }
    def error(self, message: str) -> NoReturn:
        raise ValueError(message)


# {
#   "責務": "_Hud: 認識部へ、差し替えられるPNGの復号を組み合わせる",
#   "フィールド": {"_recognizer": "学習済みの認識部", "_decode": "PNGの復号の関数"}
# }
class _Hud:
    # {
    #   "責務": "認識部と復号の関数を保持する",
    #   "処理": ["渡された2つを保持する"],
    #   "引数": {"recognizer": "認識部", "decode": "復号の関数"},
    #   "戻り値": []
    # }
    def __init__(
        self, recognizer: SpdHudRecognizer, decode: Callable[[bytes], Pixels]
    ) -> None:
        self._recognizer = recognizer
        self._decode = decode

    # {
    #   "責務": "画面のHUDを読む",
    #   "処理": ["PNGを復号して認識部へ渡す"],
    #   "引数": {"frame": "取得した画面"},
    #   "戻り値": {"recognition": "SpdRecognition"},
    #   "エラー": ["SpdHudFailure"]
    # }
    def recognize_frame(self, frame: SpdFrame) -> SpdRecognition:
        return self._recognizer.recognize(self._decode(frame.png), frame.captured_at)


# {
#   "責務": "起動口の引数を解析する",
#   "処理": ["learn-hudとrunの引数を定義し、周回の回数の範囲を確かめる"],
#   "引数": {"argv": "引数の一覧（Noneは実行時の引数）"},
#   "戻り値": {"args": "解析結果"},
#   "エラー": ["ValueError: 引数の誤り"]
# }
def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _Parser(
        prog="python -m ai_game_player.spd_run_cli",
        description="SPDのHUDの字を覚え、画面を見て周回します。",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    learn = commands.add_parser("learn-hud")
    learn.add_argument("--screen", type=Path, required=True)
    learn.add_argument("--save", type=Path, required=True)
    run = commands.add_parser("run")
    run.add_argument("--spd-root", type=Path, required=True)
    run.add_argument("--work-dir", type=Path, required=True)
    run.add_argument("--layout", type=Path, required=True)
    run.add_argument("--allow", nargs="+", action="extend", required=True)
    run.add_argument("--steps", type=int, default=1)
    run.add_argument("--execute", action="store_true")
    run.add_argument("--display", default=":90")
    run.add_argument("--window-title", default=DEFAULT_WINDOW_TITLE)
    for command in (learn, run):
        command.add_argument("--hud-templates", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "run":
        if not 1 <= args.steps <= MAX_STEPS:
            raise ValueError(f"--steps must be 1..{MAX_STEPS}")
        if not args.window_title.strip():
            raise ValueError("--window-title must not be empty")
    return args


# {
#   "責務": "座標表のJSONを上限つきで読む",
#   "処理": ["通常ファイルを上限まで読み、JSONにして座標表を作る"],
#   "引数": {"path": "座標表のJSON"},
#   "戻り値": {"layout": "SpdUiLayout"},
#   "エラー": ["OSError・ValueError: 読めない・JSONでない", "SpdAdapterFailure: 座標表の形式の誤り"]
# }
def _load_layout(path: Path) -> SpdUiLayout:
    payload = read_regular_file(path, max_bytes=MAX_LAYOUT_BYTES)
    try:
        value = json.loads(payload.decode("utf-8"))
    except RecursionError as error:
        raise SpdAdapterFailure(
            SpdAdapterFailureKind.INVALID_LAYOUT, "layout is nested too deeply"
        ) from error
    return SpdUiLayout.from_dict(value)


# {
#   "責務": "画面とセーブの組から字を覚えて保存する",
#   "処理": ["保存ファイルがあれば先に読む（壊れていれば上書きしない）", "画面とセーブを読んで学習する", "1項目も覚えられなければ保存せず失敗にする"],
#   "引数": {"args": "解析結果", "decode": "PNGの復号の関数"},
#   "戻り値": [],
#   "エラー": ["SpdHudFailure", "SpdSaveFailure", "OSError", "ValueError"]
# }
def _learn_hud(
    args: argparse.Namespace, decode: Callable[[bytes], Pixels]
) -> None:
    recognizer = (
        load_hud_templates(args.hud_templates)
        if os.path.lexists(args.hud_templates)
        else SpdHudRecognizer()
    )
    png = read_regular_file(args.screen, max_bytes=MAX_PNG_BYTES)
    learned = recognizer.learn(decode(png), read_game_state(args.save))
    if not learned:
        raise ValueError("画面の字の数がセーブの値と合わず、何も覚えられません")
    save_hud_templates(recognizer, args.hud_templates)
    print(json.dumps({"learned": learned}))


# {
#   "責務": "起動済みのゲームへSessionをつなぎ、指定の回数だけ周回する",
#   "処理": [
#     "画面Adapter・観測Source・実行器を組み立て、標準Sessionを作る",
#     "毎回ホストの生存を確かめてから1手を実行し、結果を1行で出す",
#     "操作を見送った時は失敗にする",
#     "終わりにSessionを閉じる"
#   ],
#   "引数": {"args": "解析結果", "host": "起動済みのホスト", "display": "確定したdisplay", "layout": "座標表", "hud": "HUD認識部", "driver_factory": "displayから画面と入力の担当を作る関数", "runner": "対象確認のコマンド実行"},
#   "戻り値": [],
#   "エラー": ["SpdHostFailure", "SpdAdapterFailure", "SpdHudFailure", "RuntimeError", "ValueError", "OSError"]
# }
def _run_steps(
    args: argparse.Namespace,
    host: Any,
    display: str,
    layout: SpdUiLayout,
    hud: _Hud,
    driver_factory: Callable[[str], SpdScreenDriver],
    runner: Runner,
) -> None:
    adapter = SpdScreenInputAdapter(driver_factory(display), layout)

    # {
    #   "責務": "Pipelineごとの実行器を作る",
    #   "処理": ["許可キーと対象確認を持つ実行器を作る"],
    #   "引数": [],
    #   "戻り値": {"executor": "SpdLiveExecutor"}
    # }
    def make_executor() -> SpdLiveExecutor:
        return SpdLiveExecutor(
            adapter,
            layout,
            args.allow,
            SpdFocusCheck(display, args.window_title, runner),
        )

    runtime = RuntimeComposition(
        pipeline_factory=spd_pipeline_factory(make_executor)
    ).create_session_runtime(
        SessionRuntimeConfiguration(
            PROVIDER_NAME,
            "",
            "",
            args.work_dir / "session",
            not args.execute,
            None,
            "mouse",
            None,
        ),
        source=SpdObservationSource(adapter, layout, hud, args.allow),
        controller=RunController(),
    )
    try:
        for step in range(1, args.steps + 1):
            host.ensure_running()
            result = runtime.run_and_execute()
            if not isinstance(result, ExecutionResult):
                raise RuntimeError(f"step {step}: 操作を見送りました")
            print(
                json.dumps(
                    {
                        "step": step,
                        "action_id": result.action_id,
                        "mode": result.mode,
                        "executed": result.executed,
                    }
                )
            )
    finally:
        runtime.close()


# {
#   "責務": "設定を検査してからホストを起動し、周回して必ず停止する",
#   "処理": [
#     "字形・座標表（大きさはホストの固定解像度と一致）・許可キーをホストの起動より先に検査する",
#     "spd_rootとwork_dirを絶対パスにする（ゲームはspd_rootを作業ディレクトリにして起動するため）",
#     "ホストを起動して周回する",
#     "成功・失敗・中断のどれでもホストを停止する。停止の失敗は、元の失敗を隠さないよう表示して失敗にする"
#   ],
#   "引数": {"args": "解析結果", "decode": "PNGの復号の関数", "host_factory": "設定からホストを作る関数", "driver_factory": "displayから画面と入力の担当を作る関数", "runner": "対象確認のコマンド実行"},
#   "戻り値": {"stopped": "ホストを停止できればTrue"},
#   "エラー": ["SpdHostFailure", "SpdAdapterFailure", "SpdHudFailure", "RuntimeError", "ValueError", "OSError"]
# }
def _run(
    args: argparse.Namespace,
    decode: Callable[[bytes], Pixels],
    host_factory: Callable[[SpdHostConfig], Any],
    driver_factory: Callable[[str], SpdScreenDriver],
    runner: Runner,
) -> bool:
    hud = _Hud(load_hud_templates(args.hud_templates), decode)
    layout = _load_layout(args.layout)
    if (layout.width, layout.height) != (SUPPORTED_WIDTH, SUPPORTED_HEIGHT):
        raise SpdAdapterFailure(
            SpdAdapterFailureKind.INVALID_LAYOUT,
            f"layout size must be {SUPPORTED_WIDTH}x{SUPPORTED_HEIGHT}",
        )
    validate_allowed_keys(layout, args.allow)
    args.spd_root = args.spd_root.absolute()
    args.work_dir = args.work_dir.absolute()
    host = host_factory(
        SpdHostConfig(args.spd_root, args.work_dir, display=args.display)
    )
    stopped = True
    try:
        session = host.start()
        _run_steps(args, host, session.display, layout, hud, driver_factory, runner)
    finally:
        try:
            host.stop()
        except SpdHostFailure as error:
            print(str(error), file=sys.stderr)
            stopped = False
    return stopped


# {
#   "責務": "learn-hudかrunを実行する",
#   "処理": ["引数を解析して命令を実行する", "失敗と中断は説明を標準エラーへ出して終了コード1にする"],
#   "引数": {"argv": "引数の一覧", "decode": "PNGの復号の関数", "host_factory": "ホストを作る関数", "driver_factory": "画面と入力の担当を作る関数", "runner": "対象確認のコマンド実行"},
#   "戻り値": {"code": "成功は0、失敗は1"}
# }
def main(
    argv: Sequence[str] | None = None,
    *,
    decode: Callable[[bytes], Pixels] = decode_png,
    host_factory: Callable[[SpdHostConfig], Any] = SpdHost,
    driver_factory: Callable[[str], SpdScreenDriver] = X11Driver,
    runner: Runner = run_command,
) -> int:
    try:
        args = _parse(argv)
        if args.command == "learn-hud":
            _learn_hud(args, decode)
        elif not _run(args, decode, host_factory, driver_factory, runner):
            return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 1
    except (
        SpdHostFailure,
        SpdAdapterFailure,
        SpdHudFailure,
        SpdSaveFailure,
        RuntimeError,
        ValueError,
        OSError,
    ) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
