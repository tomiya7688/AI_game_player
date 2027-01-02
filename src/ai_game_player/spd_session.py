"""SPDの画面取得・HUD認識・キー入力を、標準SessionのObservationSourceと実入力の実行器へつなぐ。"""

from collections.abc import Callable, Iterable
import hashlib
import inspect
from typing import Any, Protocol
from uuid import uuid4

from ai_game_player.action_executor import ExecutionResult
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.spd_adapter import SpdAction, SpdFrame, SpdScreenInputAdapter
from ai_game_player.spd_adapter_failure import SpdAdapterFailure, SpdAdapterFailureKind
from ai_game_player.spd_hud_models import SpdRecognition
from ai_game_player.spd_ui_layout import SpdUiLayout
from ai_game_player.spd_x11_driver import COMMAND_TIMEOUT_SECONDS, Runner, run_command

SCREEN_ID = "spd"
ACTION_PREFIX = "spd:key:"
# この項目が読めない画面はゲーム中と判断できないため、入力候補を出さない。
REQUIRED_HUD_VALUES = ("depth", "hp")


# {
#   "責務": "SpdHudReader: 画面1枚からHUDの値を読む認識部の約束",
#   "フィールド": []
# }
class SpdHudReader(Protocol):
    # {
    #   "責務": "画面のHUDを読む",
    #   "処理": ["読めた項目だけを値にして返す"],
    #   "引数": {"frame": "取得した画面"},
    #   "戻り値": {"recognition": "SpdRecognition"}
    # }
    def recognize_frame(self, frame: SpdFrame) -> SpdRecognition: ...


# {
#   "責務": "許可したキー操作の名前を検査し、行動IDとキー名の対応表にする",
#   "処理": ["空の指定を拒否する", "座標表のキーに無い名前と、実機で未確認の名前を拒否する"],
#   "引数": {"layout": "座標表", "allowed": "許可する操作名"},
#   "戻り値": {"table": "行動IDをキー、(操作名, キー名)を値にした辞書"},
#   "エラー": ["ValueError: 許可が空", "SpdAdapterFailure: 未知または未確認の操作名"]
# }
def _allowed_key_table(
    layout: SpdUiLayout, allowed: Iterable[str]
) -> dict[str, tuple[str, str]]:
    names = sorted(set(allowed))
    if not names:
        raise ValueError("allowed keys must not be empty")
    for name in names:
        if name not in layout.keys:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.INVALID_ACTION, f"unknown key {name!r}"
            )
        if name not in layout.confirmed:
            raise SpdAdapterFailure(
                SpdAdapterFailureKind.UNCONFIRMED_OPERATION,
                f"{name} has not been verified on the real game",
            )
    return {ACTION_PREFIX + name: (name, layout.keys[name]) for name in names}


# {
#   "責務": "ホストを起動する前に、許可する操作名を座標表で検査する",
#   "処理": ["行動の対応表を作れることを確かめる"],
#   "引数": {"layout": "座標表", "allowed": "許可する操作名"},
#   "戻り値": [],
#   "エラー": ["ValueError: 許可が空", "SpdAdapterFailure: 未知または未確認の操作名"]
# }
def validate_allowed_keys(layout: SpdUiLayout, allowed: Iterable[str]) -> None:
    _allowed_key_table(layout, allowed)


# {
#   "責務": "SpdObservationSource: SPDの画面とHUDを、標準Sessionの観測と行動候補にする",
#   "フィールド": {
#     "candidates_are_merged": "Pipelineに別の候補（OCR・画像）を混ぜさせない印",
#     "_adapter": "画面取得の担当",
#     "_hud": "HUDの認識部",
#     "_keys": "許可したキー操作の表",
#     "_source_id": "このsourceの取得系列の識別子",
#     "_sequence": "取得順の番号"
#   }
# }
class SpdObservationSource:
    candidates_are_merged = True

    # {
    #   "責務": "画面取得・HUD認識・許可キーを固定する",
    #   "処理": ["許可キーを座標表で検査する", "取得順を0にする"],
    #   "引数": {"adapter": "画面Adapter", "layout": "座標表", "hud": "HUD認識部", "allowed_keys": "許可する操作名"},
    #   "戻り値": [],
    #   "エラー": ["ValueError", "SpdAdapterFailure"]
    # }
    def __init__(
        self,
        adapter: SpdScreenInputAdapter,
        layout: SpdUiLayout,
        hud: SpdHudReader,
        allowed_keys: Iterable[str],
    ) -> None:
        self._adapter = adapter
        self._hud = hud
        self._keys = _allowed_key_table(layout, allowed_keys)
        self._source_id = "spd." + uuid4().hex
        self._sequence = 0

    # {
    #   "責務": "画面を1枚取り、観測と行動候補を返す",
    #   "処理": [
    #     "画面を取得してHUDを読む",
    #     "画像本体は残さず、内容の照合値と取得情報を観測へ入れる",
    #     "必須のHUD値が読めない時は候補を空にする"
    #   ],
    #   "引数": [],
    #   "戻り値": {"result": "(観測, 行動候補の一覧)"},
    #   "エラー": ["SpdAdapterFailure", "SpdHudFailure"]
    # }
    def read(self) -> tuple[ScreenObservation, list[ActionCandidate]]:
        frame = self._adapter.observe()
        recognition = self._hud.recognize_frame(frame)
        self._sequence += 1
        observation = ScreenObservation(
            SCREEN_ID,
            frame.width,
            frame.height,
            features={
                "signature": hashlib.sha256(frame.png).hexdigest(),
                "spd_hud": {
                    "values": dict(recognition.values),
                    "confidences": dict(recognition.confidences),
                },
                "capture_metadata": {
                    "source_id": self._source_id,
                    "frame_id": f"{self._source_id}:0:{self._sequence}",
                    "source_generation": 0,
                    "monotonic_ns": round(frame.captured_at * 1_000_000_000),
                },
            },
        )
        if any(name not in recognition.values for name in REQUIRED_HUD_VALUES):
            return observation, []
        candidates = [
            # labelはSafetyGuardが拒否キーを照合するため、キー名にする。
            ActionCandidate(action_id, "key", key)
            for action_id, (_, key) in self._keys.items()
        ]
        return observation, candidates

    # {
    #   "責務": "Pipelineの再観測へ、新しく取得した画面を返す",
    #   "処理": ["readを1回呼ぶ"],
    #   "引数": [],
    #   "戻り値": {"result": "(観測, 行動候補の一覧)"}
    # }
    def read_fresh(self) -> tuple[ScreenObservation, list[ActionCandidate]]:
        return self.read()


# {
#   "責務": "SpdFocusCheck: 入力を受けるウィンドウがSPDかを、X11の入力フォーカスの題名で確かめる",
#   "フィールド": {"_display": "対象display", "_title": "期待する題名（完全一致）", "_runner": "コマンド実行"}
# }
class SpdFocusCheck:
    # {
    #   "責務": "対象displayと期待する題名を固定する",
    #   "処理": ["空の題名を拒否する"],
    #   "引数": {"display": "Xvfbのdisplay", "window_title": "期待する題名", "runner": "試験で差し替える実行関数"},
    #   "戻り値": [],
    #   "エラー": ["ValueError: 題名が空"]
    # }
    def __init__(
        self, display: str, window_title: str, runner: Runner = run_command
    ) -> None:
        if not window_title.strip():
            raise ValueError("window_title must not be empty")
        self._display = display
        self._title = window_title
        self._runner = runner

    # {
    #   "責務": "フォーカス中のウィンドウが期待する題名かを返す",
    #   "処理": ["xdotoolで題名を取り、末尾の改行を除いて完全一致で比べる"],
    #   "引数": [],
    #   "戻り値": {"matched": "一致すればTrue"},
    #   "エラー": ["SpdAdapterFailure: コマンドの失敗"]
    # }
    def __call__(self) -> bool:
        output = self._runner(
            ("xdotool", "getwindowfocus", "getwindowname"),
            {"DISPLAY": self._display, "PATH": "/usr/local/bin:/usr/bin:/bin"},
            COMMAND_TIMEOUT_SECONDS,
        )
        return output.decode("utf-8", "replace").rstrip("\r\n") == self._title


# {
#   "責務": "SpdLiveExecutor: 選ばれた行動のうち、許可したキーだけをSPDへ送る",
#   "フィールド": {
#     "input_dispatch_started": "Falseは未送信、Noneは送信の成否が不明、Trueは送信済み",
#     "_adapter": "入力の担当",
#     "_keys": "許可したキー操作の表",
#     "_target_check": "対象ウィンドウの確認",
#     "_stop_checker": "停止要求の確認。接続前はNone",
#     "_input_admission": "送信直前の確認。接続前はNone"
#   }
# }
class SpdLiveExecutor:
    # {
    #   "責務": "入力先と許可キーと対象確認を固定する",
    #   "処理": ["許可キーを座標表で検査する", "停止確認は接続されるまで未設定にする"],
    #   "引数": {"adapter": "入力Adapter", "layout": "座標表", "allowed_keys": "許可する操作名", "target_check": "対象ウィンドウならTrueを返す関数"},
    #   "戻り値": [],
    #   "エラー": ["ValueError", "SpdAdapterFailure"]
    # }
    def __init__(
        self,
        adapter: SpdScreenInputAdapter,
        layout: SpdUiLayout,
        allowed_keys: Iterable[str],
        target_check: Callable[[], bool],
    ) -> None:
        self._adapter = adapter
        self._keys = _allowed_key_table(layout, allowed_keys)
        self._target_check = target_check
        self._stop_checker: Callable[[], bool] | None = None
        self._input_admission: Callable[[], None] | None = None
        self.input_dispatch_started: bool | None = False

    # {
    #   "責務": "Sessionの停止確認と送信直前の確認を接続する",
    #   "処理": ["渡された2つの関数を保持する"],
    #   "引数": {"stop_checker": "停止中ならTrue", "input_admission": "送信を認めない時は例外"},
    #   "戻り値": []
    # }
    def bind(
        self,
        stop_checker: Callable[[], bool],
        input_admission: Callable[[], None],
    ) -> None:
        self._stop_checker = stop_checker
        self._input_admission = input_admission

    # {
    #   "責務": "1件のキー操作を、確認がすべて通った時だけ送る",
    #   "処理": [
    #     "接続済みか、行動が許可表と一致するかを確かめる",
    #     "停止、対象ウィンドウ、送信直前の確認、停止の順に確かめる",
    #     "キーを1回送る"
    #   ],
    #   "引数": {"candidate": "選ばれた行動候補"},
    #   "戻り値": {"result": "ExecutionResult"},
    #   "エラー": ["RuntimeError: 確認に失敗（何も送らない）", "SpdAdapterFailure: 対象確認または入力の失敗"]
    # }
    def execute(self, candidate: ActionCandidate) -> ExecutionResult:
        self.input_dispatch_started = False
        if self._stop_checker is None or self._input_admission is None:
            raise RuntimeError("SPD executor is not bound to a session")
        entry = self._keys.get(candidate.action_id)
        if (
            entry is None
            or candidate.kind != "key"
            or candidate.label != entry[1]
            or candidate.hold_seconds is not None
        ):
            raise RuntimeError(f"SPD action is not allowed: {candidate.action_id}")
        self._ensure_not_stopped()
        if not self._target_check():
            raise RuntimeError("SPD window is not the input target")
        self._input_admission()
        # 対象確認には時間がかかるため、送る直前にもう一度停止を確かめる。
        self._ensure_not_stopped()
        self.input_dispatch_started = None
        self._adapter.act(SpdAction("key", entry[0]))
        self.input_dispatch_started = True
        return ExecutionResult(candidate.action_id, True, "live", "SPD key input sent")

    # {
    #   "責務": "停止要求があれば送信を止める",
    #   "処理": ["停止確認がTrueなら例外にする"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": ["RuntimeError: 停止中"]
    # }
    def _ensure_not_stopped(self) -> None:
        if self._stop_checker is None or self._stop_checker():
            raise RuntimeError("SPD input was cancelled by a stop request")


# {
#   "責務": "標準SessionのPipeline生成へ、SPDの実入力の実行器を差し込む工場を作る",
#   "処理": [
#     "DecisionPipelineを作り、実行器を作って停止確認と送信直前の確認を接続する",
#     "RuntimeCompositionが引数を欠かさず渡せるよう、DecisionPipelineと同じシグネチャにする"
#   ],
#   "引数": {"make_executor": "Pipelineごとに新しい実行器を作る関数"},
#   "戻り値": {"factory": "RuntimeCompositionのpipeline_factoryに渡す関数"}
# }
def spd_pipeline_factory(
    make_executor: Callable[[], SpdLiveExecutor],
) -> Callable[..., DecisionPipeline]:
    # {
    #   "責務": "SPD用の実行器を持つPipelineを1つ作る",
    #   "処理": ["Pipelineを生成し、live_executorを差し替える"],
    #   "引数": {"args": "DecisionPipelineの位置引数", "kwargs": "DecisionPipelineのキーワード引数"},
    #   "戻り値": {"pipeline": "DecisionPipeline"}
    # }
    def factory(*args: Any, **kwargs: Any) -> DecisionPipeline:
        pipeline = DecisionPipeline(*args, **kwargs)
        live = make_executor()
        # Windowsの実入力と同じ停止確認（停止・再開の世代と緊急停止を含む）を渡す。
        live.bind(
            pipeline.executor._stop_requested,
            pipeline.executor._check_input_admission,
        )
        pipeline.executor.live_executor = live
        return pipeline

    setattr(factory, "__signature__", inspect.signature(DecisionPipeline))
    return factory
