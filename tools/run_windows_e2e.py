import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

from ai_game_player.action_safety import ActionSafetyEvaluator
from ai_game_player.cross_process_lock import cross_process_file_lock
from ai_game_player.e2e_runner import run_continuous_e2e
from ai_game_player.frame_analyzer import FrameAnalyzer
from ai_game_player.models import ActionCandidate, ScreenObservation
from ai_game_player.pipeline import DecisionPipeline
from ai_game_player.provider import RuleProvider
from ai_game_player.screen_capture import WindowsScreenCapture
from ai_game_player.semantic_risk import SemanticRiskAdapter, SemanticRiskLexicon
from ai_game_player.window_selector import WindowInfo, WindowsWindowSelector


TITLE = "Kadoka E2E Sample Game"
SAMPLE_CONTROL_CONFIDENCE = 1.0
SAMPLE_CONTROL_ASPECT_RATIO_RELATIVE_TOLERANCE = 0.12
# 実行ごとの成果物を置く既定の親ディレクトリです（build/e2e/runs/<run_id>/）。
DEFAULT_RUNS_DIRECTORY = Path("build/e2e/runs")
# 同じ状態ファイルを別実行が使っている時に待つ秒数です。待ち切れば即失敗します。
STATE_LOCK_WAIT_SECONDS = 0.05


# {
#   "責務": "sample_safety_evaluator: サンプルゲーム固有の安全語を足したSafety評価器を作る",
#   "処理": ["サンプルゲームのProfileとしてadvanceを同梱辞書へ追加する"],
#   "引数": [],
#   "戻り値": ["ActionSafetyEvaluator: サンプルゲーム用の評価器"]
# }
def sample_safety_evaluator() -> ActionSafetyEvaluator:
    lexicon = SemanticRiskLexicon.load().extended(benign_words=("advance",))
    return ActionSafetyEvaluator(semantic_adapter=SemanticRiskAdapter(lexicon))


# {
#   "責務": "1回のE2E実行を識別する一意な実行IDを作る",
#   "処理": "UTCの時刻とuuid4の先頭8桁を組み合わせる",
#   "引数": [],
#   "戻り値": "時刻と乱数から作る実行ID（ディレクトリ名やウィンドウタイトルに使える英数字とハイフン）"
# }
def new_run_id() -> str:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


# {
#   "責務": "実行IDを含むウィンドウタイトルを作り、同じタイトルの別実行と区別する",
#   "処理": "基本タイトルの末尾に角括弧つきの実行IDを連結する",
#   "引数": ["base_title: 基本タイトル", "run_id: 実行ID"],
#   "戻り値": "実行ごとに異なるウィンドウタイトル"
# }
def run_window_title(base_title: str, run_id: str) -> str:
    return f"{base_title} [{run_id}]"


# {
#   "責務": "1回の実行が使う状態・ログ・データのパスを実行IDの下にまとめる",
#   "処理": "runs_directory/run_id を実行専用ディレクトリとし、その下にファイル名を割り当てる",
#   "引数": ["runs_directory: 実行ディレクトリの親", "run_id: 実行ID"],
#   "戻り値": "run_dir・state・log・data_dirのパスを持つdict"
# }
def build_run_paths(runs_directory: Path, run_id: str) -> dict[str, Path]:
    run_directory = runs_directory / run_id
    return {
        "run_dir": run_directory,
        "state": run_directory / "sample_state.json",
        "log": run_directory / "e2e_trace.jsonl",
        "data_dir": run_directory / "game",
    }


# {
#   "責務": "状態JSONから、サンプルが書いた実行IDとPIDを読む",
#   "処理": "ファイルを読み、run_idとpidを取り出す。未作成・書込み途中の不正JSONはNoneにする",
#   "引数": ["path: サンプルの状態JSONのパス"],
#   "戻り値": "run_idとpidを持つ所有者情報のdict。読めない時はNone"
# }
def read_sample_owner(path: Path) -> dict[str, object] | None:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(state, dict):
        return None
    run_id = state.get("run_id")
    pid = state.get("pid")
    if not isinstance(run_id, str) or type(pid) is not int:
        return None
    return {"run_id": run_id, "pid": pid}


# {
#   責務: [WindowsSampleObservationSource: サンプルゲーム画面を観測し操作候補を抽出する]
#   フィールド: [window_handle: キャプチャ対象HWND, capture: Windows画面取得器, analyzer: フレーム解析器]
# }
class WindowsSampleObservationSource:
    """Capture the sample UI and confirm a detected region with the sample game's active-control metadata."""

    # {
    #   責務: [__init__: 指定HWND用の画面取得・解析器とsample stateを接続する]
    #   処理: [対象handle・active controlを読むstate path・capture/analyzerを保持する]
    #   引数: [window_handle: キャプチャする対象HWND, state_file: sample gameが宣言する操作対象JSON]
    #   戻り値: []
    # }
    def __init__(self, window_handle: int, state_file: Path) -> None:
        self.window_handle = window_handle
        self.state_file = state_file
        self.capture = WindowsScreenCapture()
        self.analyzer = FrameAnalyzer()

    # {
    #   責務: [read: sample gameが意味を宣言し、画面検出も一致する操作候補を返す]
    #   処理: [画面を取得し、active controlと縦横比が一致する検出領域を一意に選びsample metadataで確認する]
    #   引数: []
    #   戻り値: [tuple[ScreenObservation, list[ActionCandidate]]: 観測と意味が確認済みのsample操作候補]
    # }
    def read(self) -> tuple[ScreenObservation, list[ActionCandidate]]:
        frame = self.capture.capture(self.window_handle)
        observation = self.analyzer.analyze(frame, "windows-e2e-sample")
        features = dict(observation.features)
        image_candidates = []
        for value in features.get("image_candidates", []):
            if not isinstance(value, dict):
                continue
            bbox = value.get("bbox")
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                continue
            _, y, width, height = (int(part) for part in bbox)
            if y < 30 or width < 80 or height < 40:
                continue
            if width >= frame.width * 0.9 or height >= frame.height * 0.7:
                continue
            image_candidates.append(value)
        features["image_candidates"] = image_candidates
        active_control = read_active_control(self.state_file)
        candidate = match_sample_control_to_image(active_control, image_candidates)
        return ScreenObservation(
            observation.screen_id,
            observation.width,
            observation.height,
            observation.ocr_text,
            features,
        ), [candidate] if candidate is not None else []


def read_active_control(path: Path) -> dict[str, object] | None:
    """Read the current control meaning declared by the deterministic sample game."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"sample game state could not be read: {path}") from error
    if not isinstance(state, dict):
        raise RuntimeError("sample game state must be a JSON object")
    if state.get("completed") is True:
        return None
    control = state.get("active_control")
    if not isinstance(control, dict):
        raise RuntimeError("sample game state has no active control description")
    action_id = control.get("action_id")
    label = control.get("label")
    bbox_size = control.get("bbox_size")
    if (
        not isinstance(action_id, str)
        or not action_id.strip()
        or not isinstance(label, str)
        or not label.strip()
        or not isinstance(bbox_size, list)
        or len(bbox_size) != 2
        or any(type(value) is not int or value <= 0 for value in bbox_size)
    ):
        raise RuntimeError(
            "sample game active control has invalid identity, label, or dimensions"
        )
    return {"action_id": action_id, "label": label, "bbox_size": tuple(bbox_size)}


def match_sample_control_to_image(
    active_control: dict[str, object] | None,
    image_candidates: object,
) -> ActionCandidate | None:
    """Promote one detected rectangle only when sample semantics confirm that control."""
    if active_control is None or not isinstance(image_candidates, list):
        return None
    bbox_size = active_control.get("bbox_size")
    if not isinstance(bbox_size, tuple) or len(bbox_size) != 2:
        return None
    expected_width, expected_height = bbox_size
    matching_candidates: list[dict[str, object]] = []
    for value in image_candidates:
        if not isinstance(value, dict):
            continue
        bbox = value.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            continue
        try:
            actual_width, actual_height = int(bbox[2]), int(bbox[3])
        except (TypeError, ValueError):
            continue
        width_scale = actual_width / expected_width
        height_scale = actual_height / expected_height
        scale_difference = abs(width_scale - height_scale)
        largest_scale = max(width_scale, height_scale)
        if largest_scale <= 0:
            continue
        if (
            scale_difference
            <= largest_scale * SAMPLE_CONTROL_ASPECT_RATIO_RELATIVE_TOLERANCE
        ):
            matching_candidates.append(value)
    if len(matching_candidates) != 1:
        return None

    match = matching_candidates[0]
    try:
        action_id = str(active_control["action_id"])
        label = str(active_control["label"])
        x = int(match["x"])
        y = int(match["y"])
        raw_bbox = match["bbox"]
        if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
            return None
        bbox = tuple(int(value) for value in raw_bbox)
    except (KeyError, TypeError, ValueError):
        return None
    return ActionCandidate(
        action_id,
        "click",
        label,
        x,
        y,
        SAMPLE_CONTROL_CONFIDENCE,
        bbox=bbox,
    )


# {
#   責務: [read_completed: サンプルゲームが公開したJSONから完了状態の真偽値を読み取る]
#   処理: [状態ファイルを読み、JSONオブジェクトのcompletedがbool型であることを検証する]
#   引数: [path: 今回のサンプルゲームが書き出す状態JSONのパス]
#   戻り値: [bool: completedがTrueなら完了、Falseなら未完了]
#   エラー: [OSError: 状態ファイルを読めない場合, ValueError: JSON不正、オブジェクト以外、completedの欠落または非bool値の場合。未完了へ変換しない]
# }
def read_completed(path: Path) -> bool:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("completed"), bool):
        raise ValueError("sample completion state requires a boolean completed field")
    return value["completed"]


# {
#   "責務": "同じ実行のsample stateとタイトルとPIDが一致するウィンドウだけを対象として取得する",
#   "処理": "一定時間、state fileの所有者を読みrun_idが一致する時だけウィンドウ一覧を照合する。window.process_idは状態JSONのpidと一致しなければならない",
#   "引数": ["title: 実行IDを含む対象タイトル", "state_file: この実行のsample UI stateのパス", "timeout_seconds: 検索上限秒", "expected_run_id: 期待する実行ID（Noneなら所有者照合を省く）", "selector: ウィンドウ一覧の取得器（試験で差し替え可能）", "monotonic: 時計（試験用）", "sleep: 待機関数（試験用）"],
#   "戻り値": "HWNDと所有PIDを含むWindowInfo",
#   "エラー": "期限内に対象が見つからない場合RuntimeError",
#   "補足": "別実行や同名の別ウィンドウは、run_idかPIDが合わないため選ばれない。実GUIの同時起動は未検証"
# }
def find_window(
    title: str,
    state_file: Path,
    timeout_seconds: float = 15.0,
    *,
    expected_run_id: str | None = None,
    selector=None,
    monotonic=time.monotonic,
    sleep=time.sleep,
) -> WindowInfo:
    deadline = monotonic() + timeout_seconds
    if selector is None:
        selector = WindowsWindowSelector()
    while monotonic() < deadline:
        owner = read_sample_owner(state_file) if state_file.is_file() else None
        owner_matches = owner is not None and (
            expected_run_id is None or owner["run_id"] == expected_run_id
        )
        if owner_matches:
            for window in selector.list_windows():
                if window.title == title and (
                    expected_run_id is None or window.process_id == owner["pid"]
                ):
                    return window
        sleep(0.1)
    raise RuntimeError(f"sample window not found: {title}")


# {
#   責務: [wait_for_sample_ready: sample UIが最初の確認済み操作候補を描画するまで読取専用で待つ]
#   処理: [windowの出現とstate fileだけでは最初の描画が済んでいないことがあり（#794で観測: 起動0.3秒の初回captureが
#     候補0件で即失敗）、観測の読取だけを短周期で繰り返す。入力は一切送らず、期限内に候補が得られなければ失敗する]
#   引数: [source: read()が(観測, 候補list)を返す観測源, timeout_seconds: 起動待ち予算, poll_seconds: 読取周期,
#     monotonic/sleep: 試験用の時計差し替え]
#   戻り値: [int: 候補が得られるまでの読取回数]
#   エラー: [RuntimeError: 期限内に確認済み候補が得られない。読取の例外は握り潰さず期限まで再試行しない]
# }
def wait_for_sample_ready(
    source,
    timeout_seconds: float = 20.0,
    poll_seconds: float = 0.1,
    monotonic=time.monotonic,
    sleep=time.sleep,
) -> int:
    deadline = monotonic() + timeout_seconds
    reads = 0
    while True:
        reads += 1
        _, candidates = source.read()
        if candidates:
            return reads
        if monotonic() >= deadline:
            raise RuntimeError(
                f"sample UI did not render a confirmed control within {timeout_seconds:g}s ({reads} reads)"
            )
        sleep(poll_seconds)


# {
#   責務: [main: Windows上で自動候補によるサンプルゲームE2Eを実行する]
#   処理: [サンプルを起動し、HWND/PIDを結び付けてlive閉ループを検証する]
#   引数: []
#   戻り値: [int: 成功・失敗を示す終了コード]
# }
def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Kadoka closed-loop Windows E2E acceptance"
    )
    parser.add_argument("--steps", type=int, default=24, help="sample milestone length")
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="optional minimum run duration in seconds",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="省略時は build/e2e/runs/<run_id>/game（実行ごとに分離）",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=None,
        help="省略時は build/e2e/runs/<run_id>/e2e_trace.jsonl",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="省略時は build/e2e/runs/<run_id>/sample_state.json。明示した場合は同じパスの同時実行をロックで拒否",
    )
    args = parser.parse_args()
    if os.name != "nt":
        raise RuntimeError("Windows E2E acceptance requires Windows")
    if args.steps < 1:
        raise ValueError("steps must be positive")
    if args.duration < 0:
        raise ValueError("duration must not be negative")

    root = Path(__file__).resolve().parents[1]
    run_id = new_run_id()
    paths = build_run_paths(root / DEFAULT_RUNS_DIRECTORY, run_id)
    paths["run_dir"].mkdir(parents=True, exist_ok=False)
    state_file = (args.state_file or paths["state"]).resolve()
    log_path = (args.log or paths["log"]).resolve()
    data_dir = (args.data_dir or paths["data_dir"]).resolve()
    lock_path = state_file.with_name(state_file.name + ".lock")
    with ExitStack() as stack:
        try:
            stack.enter_context(
                cross_process_file_lock(
                    lock_path, timeout_seconds=STATE_LOCK_WAIT_SECONDS
                )
            )
        except TimeoutError as error:
            raise RuntimeError(
                f"E2E state is in use by another run: {state_file}"
            ) from error
        # ロック取得後に古い成果物を消す。順序を逆にすると、先行実行のファイルを消してから衝突に気づく。
        for path in (state_file, log_path):
            if path.exists():
                path.unlink()
        return run_sample_session(
            root=root,
            run_id=run_id,
            state_file=state_file,
            log_path=log_path,
            data_dir=data_dir,
            steps=args.steps,
            duration=args.duration,
        )


# {
#   "責務": "1回の実行でサンプルを起動し、同じ実行のウィンドウだけに接続してライブ閉ループを検証する",
#   "処理": "サンプルを実行ID付きで起動し、所有者照合でHWNDを得て、観測・判断・入力を行い、終了時にサンプルを停止する",
#   "引数": ["root: リポジトリのルート", "run_id: 実行ID", "state_file: この実行の状態JSON", "log_path: この実行のトレース", "data_dir: この実行のデータ", "steps: 手順数", "duration: 最小実行秒数（0で手順数のみ）"],
#   "戻り値": "成功0、失敗1、ライブ入力未検証2",
#   "副作用": "サンプルのGUIプロセスを起動し、終了時に停止する"
# }
def run_sample_session(
    *,
    root: Path,
    run_id: str,
    state_file: Path,
    log_path: Path,
    data_dir: Path,
    steps: int,
    duration: float,
) -> int:
    sample_script = root / "tools" / "e2e_sample_game.py"
    title = run_window_title(TITLE, run_id)
    sample_steps = max(steps, 100000 if duration else steps)
    process = subprocess.Popen(
        [
            sys.executable,
            str(sample_script),
            "--state-file",
            str(state_file),
            "--steps",
            str(sample_steps),
            "--title",
            title,
            "--run-id",
            run_id,
        ],
        cwd=root,
    )
    pipeline: DecisionPipeline | None = None
    try:
        window = find_window(title, state_file, expected_run_id=run_id)
        handle = window.handle
        sample_owner = read_sample_owner(state_file) or {}
        source = WindowsSampleObservationSource(handle, state_file)
        wait_for_sample_ready(source)
        pipeline = DecisionPipeline(
            source,
            data_dir,
            RuleProvider(),
            dry_run=False,
            window_handle=handle,
            window_process_id=window.process_id,
            input_mode="mouse",
            safety_evaluator=sample_safety_evaluator(),
        )
        # Live input starts SAFE_IDLE by design. E2E must model the user's explicit Start/re-arm action.
        pipeline.rearm_safety()
        report = run_continuous_e2e(
            pipeline,
            lambda: source.read()[0],
            log_path,
            milestone_probe=lambda: read_completed(state_file),
            max_steps=max(steps + 5, 100000 if duration else steps + 5),
            max_wall_seconds=max(120.0, duration + 60.0),
            minimum_duration_seconds=duration,
            settle_seconds=0.08,
            step_delay_seconds=0.02,
            purpose="advance the visible sample-game control until the milestone",
        )
        # 実行単位の対応（実行ID・サンプルPID・HWND・ファイル）を報告に残し、ログを後から突き合わせられるようにする。
        report["isolation"] = {
            "run_id": run_id,
            "window_title": title,
            "window_handle": handle,
            "sample_process_id": sample_owner.get("pid"),
            "state_file": str(state_file),
            "log_path": str(log_path),
            "data_dir": str(data_dir),
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not report["success"]:
            return 1
        if not report["live_input_verified"]:
            print("E2E completed without verifying live Windows input", file=sys.stderr)
            return 2
        return 0
    finally:
        if pipeline is not None:
            pipeline.close()
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
