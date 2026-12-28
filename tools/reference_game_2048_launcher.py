"""Launch the locked 2048 game in an isolated, identifiable Windows browser window."""

from __future__ import annotations

import ctypes
import hashlib
from functools import partial
import json
import logging
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from tools.comparison_page_readiness import classify_page_frame, probe_page_frame  # noqa: F401
from tools.reference_game_seed import seeded_index
from tools.reference_game_http_server import ReferenceGameHTTPServer
from pathlib import Path
from ai_game_player.atomic_json import stage_json_write
from .reference_game_2048_source import PinnedGameSource
from .startup_failure_evidence import StartupFailureEvidence


WINDOW_WIDTH = 1180
WINDOW_HEIGHT = 850
GAME_DEVICE_SCALE_FACTOR = 0.75
WINDOW_LEFT = 60
WINDOW_TOP = 60
WINDOW_WAIT_SECONDS = 25.0
# 一時プロファイル削除の再試行は、合計の待ち時間をこの秒数で打ち切る。
PROFILE_CLEANUP_BUDGET_SECONDS = 10.0
# 再試行の待ち時間の初期値。失敗するたびに倍にする。
PROFILE_CLEANUP_RETRY_SECONDS = 0.1
# 再試行の待ち時間の上限。
PROFILE_CLEANUP_MAX_RETRY_SECONDS = 1.0
# 起動失敗時の診断用ブラウザログ。保存先は一時プロファイル内に限る。
BROWSER_STDERR_FILE_NAME = "browser-stderr.log"
NETLOG_FILE_NAME = "netlog.json"
BROWSER_STDERR_TAIL_BYTES = 256 * 1024
NETLOG_HEAD_BYTES = 8 * 1024 * 1024
COPY_CHUNK_BYTES = 1024 * 1024
BROWSER_LOG_MANIFEST_SCHEMA = "2048-startup-evidence/v1"
_LOGGER = logging.getLogger(__name__)
HWND_TOP = 0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040


# {
#   責務: [PageResponseCounts: 一回のローカルHTTPサーバー起動に属するページGET応答件数だけを保持する],
#   フィールド: [
#     _lock: HTTP処理スレッド間で件数の更新と参照を排他制御するロック,
#     _ok: HTTP200応答の件数,
#     _other: HTTP200以外の応答件数
#   ]
# }
class PageResponseCounts:
    """Keep only HTTP status counts for one server generation, including late handlers."""

    # {
    #   責務: [__init__: 一起動分の応答件数と専用ロックを初期化する],
    #   処理: [件数を0にし、別起動のカウンターとは共有しない],
    #   引数: [self: 初期化する応答件数の保持先],
    #   戻り値: [None: 初期化した状態をselfに保持する]
    # }
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ok = 0
        self._other = 0

    # {
    #   責務: [record: この起動に属するページGET応答を一件加算する],
    #   処理: [専用ロック内でHTTP200とそれ以外を分けて加算する],
    #   引数: [self: handlerが捕捉した起動別カウンター, status_code: 生成したHTTP応答コード],
    #   戻り値: [None: 件数だけを更新し、要求URLや本文は保存しない]
    # }
    def record(self, status_code: int) -> None:
        with self._lock:
            if status_code == 200:
                self._ok += 1
            else:
                self._other += 1

    # {
    #   責務: [summary: 同一起動のHTTP200件数と非200件数を診断文へ変換する],
    #   処理: [専用ロック内で二つの件数を読み、固定キーの文字列へまとめる],
    #   引数: [self: 参照する起動別カウンター],
    #   戻り値: [str: 応答生成件数。ブラウザーの受信や描画完了を示す値ではない]
    # }
    def summary(self) -> str:
        with self._lock:
            return f"game_page_http_200={self._ok}, game_page_http_other={self._other}"


# {
#   責務: [_expected_body_digests: 固定12資源の期待本文SHA256を、固定済みsourceから計算する],
#   処理: [pageはseed付き応答があればそのbyte列、無ければindex.html。他はsource配下の固定相対pathを読む。読めない資源は含めない],
#   引数: [source_path: materialize済みのgame directory, seeded_response: seed付きindexのbyte列またはNone]
#   戻り値: [dict[str, str]: 資源名からSHA256。検証できない資源は欠落させる]
# }
def _expected_body_digests(
    source_path: Path, seeded_response: bytes | None
) -> dict[str, str]:
    from tools.reference_browser_diagnostics import RESOURCE_NAMES

    digests: dict[str, str] = {}
    paths = {
        name: url_path
        for url_path, name in RESOURCE_NAMES.items()
        if url_path not in ("/", "/index.html")
    }
    paths["page"] = "/index.html"
    for name, url_path in paths.items():
        try:
            if name == "page" and seeded_response is not None:
                digests[name] = hashlib.sha256(seeded_response).hexdigest()
                continue
            file_path = source_path / url_path.lstrip("/")
            if file_path.is_file() and file_path.stat().st_size <= 1_048_576:
                digests[name] = hashlib.sha256(file_path.read_bytes()).hexdigest()
        except OSError:
            continue
    return digests


# {
#   責務: [browser_file_version: browser実行ファイルのWindows file versionを文字列で返す],
#   処理: [version.dllのGetFileVersionInfoで固定ファイル情報を読む。Windows以外・取得不能・形式不正はNone],
#   引数: [path: browser実行ファイルのpath]
#   戻り値: [str | None: 64字までの"a.b.c.d"形式、取得不能ならNone]
# }
def browser_file_version(path: Path) -> str | None:
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        api = getattr(ctypes, "WinDLL")("version", use_last_error=True)
        api.GetFileVersionInfoSizeW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        api.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        api.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        api.GetFileVersionInfoW.restype = wintypes.BOOL
        api.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        api.VerQueryValueW.restype = wintypes.BOOL
        size = api.GetFileVersionInfoSizeW(str(path), None)
        if not 0 < size <= 1_048_576:
            return None
        buffer = ctypes.create_string_buffer(size)
        if not api.GetFileVersionInfoW(str(path), 0, size, buffer):
            return None
        pointer = ctypes.c_void_p()
        length = wintypes.UINT()
        if (
            not api.VerQueryValueW(
                buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)
            )
            or length.value < 52
        ):
            return None
        values = ctypes.cast(pointer, ctypes.POINTER(wintypes.DWORD))
        if values[0] != 0xFEEF04BD:
            return None
        ms, ls = values[4], values[5]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"[:64]
    except Exception:
        return None


class LoopbackStaticServer:
    """Serve one materialized game directory on a private, ephemeral localhost port."""

    def __init__(self) -> None:
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._url: str | None = None
        self._lifecycle_lock = threading.Lock()
        self._page_responses = PageResponseCounts()
        self.test_seed: int | None = None
        self.test_seed_metadata: dict | None = None
        self.post_failure_render_diagnostics = False
        self._resource_responses = None
        self._correlation_id: str | None = None
        self._expected_sha256: dict[str, str] = {}

    def resource_response_summary(self) -> dict[str, object]:
        """Return optional allowlist write counts; never claim browser receipt."""
        with self._lifecycle_lock:
            counts = self._resource_responses
        return counts.snapshot() if counts is not None else {"status": "not_enabled"}

    # {
    #   責務: [correlation_snapshot: 明示診断時の起動世代ID・server counter・期待本文SHAを一度に返す],
    #   処理: [lifecycle lock内で世代の参照を取り、counterのsnapshotは専用lockで取る],
    #   引数: []
    #   戻り値: [dict | None: 相関記録が無効、または未起動ならNone。URLや本文は含まない]
    # }
    def correlation_snapshot(self) -> dict[str, object] | None:
        with self._lifecycle_lock:
            counts = self._resource_responses
            correlation_id = self._correlation_id
            expected = dict(self._expected_sha256)
        if counts is None or correlation_id is None:
            return None
        return {
            "correlation_id": correlation_id,
            "server": counts.snapshot(),
            "expected_body_sha256": expected,
            "now_ms": counts.now_ms(),
        }

    # {
    #   責務: [relative_ms: 親processの単調時計(ns)を、この世代のserver開始からの相対msへ変換する],
    #   引数: [monotonic_ns: time.monotonic_ns()と同じ時計の値]
    #   戻り値: [float | None: 小数1桁のms。相関記録が無効ならNone。範囲外は丸めず返し、分類側で拒否する]
    # }
    def relative_ms(self, monotonic_ns: int) -> float | None:
        with self._lifecycle_lock:
            counts = self._resource_responses
        if counts is None:
            return None
        return counts.relative_ms(monotonic_ns)

    def page_response_summary(self) -> str:
        """Return GET-page HTTP response counts, not proof of browser receipt or rendering.

        Only counters are retained: request URLs, query values, titles and response
        bodies are never copied into this diagnostic. Counts cover one server start.
        """
        with self._lifecycle_lock:
            return self._page_responses.summary()

    @property
    def url(self) -> str:
        if self._url is None:
            raise RuntimeError("local game server has not started")
        return self._url

    def start(self, source_path: Path) -> str:
        # Publish one complete server generation before another start or close proceeds.
        with self._lifecycle_lock:
            return self._start_locked(source_path)

    def _start_locked(self, source_path: Path) -> str:
        if self._server is not None:
            raise RuntimeError("local game server is already running")
        if not source_path.is_dir() or not (source_path / "index.html").is_file():
            raise FileNotFoundError(
                f"2048 source directory has no index.html: {source_path}"
            )
        # Old daemon handlers may finish after close; they retain only their own counters.
        page_responses = PageResponseCounts()
        seeded_response, self.test_seed_metadata = seeded_index(
            source_path, self.test_seed
        )
        resource_responses = None
        resource_names = {}
        if self.post_failure_render_diagnostics:
            from tools.reference_browser_diagnostics import (
                ResourceResponseCounts,
                RESOURCE_NAMES,
            )

            resource_responses = ResourceResponseCounts(correlation=True)
            resource_names = RESOURCE_NAMES

        class QuietRequestHandler(SimpleHTTPRequestHandler):
            # {
            #   責務: [handle_one_request: 明示診断時だけ、要求行を読む前後の接続状態を数える],
            #   処理: [要求行待ちを宣言し、parse_requestで解析済み/解析失敗へ遷移しなければ空/失敗として数える。診断無効時は親の処理だけを呼ぶ],
            #   引数: [self: handler],
            #   戻り値: [None]
            #   エラー: [親の例外はそのまま再送出し、counter更新の失敗で上書きしない]
            # }
            def handle_one_request(self) -> None:
                if resource_responses is None:
                    super().handle_one_request()
                    return
                self._startup_state = "awaiting"
                self.raw_requestline = b""
                try:
                    super().handle_one_request()
                finally:
                    state = self._startup_state
                    if state == "awaiting":
                        # 要求行が空のまま閉じた、または解析前に失敗した。
                        state = "empty" if not self.raw_requestline else "error"
                        self._startup_state = state
                        resource_responses.connection_event(state)
                    elif state == "parsed":
                        resource_responses.connection_event("done")

            def parse_request(self) -> bool:
                parsed = super().parse_request()
                if (
                    resource_responses is not None
                    and getattr(self, "_startup_state", None) == "awaiting"
                ):
                    self._startup_state = "parsed" if parsed else "error"
                    resource_responses.connection_event(self._startup_state)
                return parsed

            def do_GET(self) -> None:
                self._response_status = 0
                self._resource_name = resource_names.get(self.path.partition("?")[0])
                self._resource_phase = "request"
                if resource_responses is not None and self._resource_name is not None:
                    resource_responses.started(self._resource_name)
                try:
                    if seeded_response is not None and self.path.partition("?")[0] in (
                        "/",
                        "/index.html",
                    ):
                        completed = False
                        try:
                            self.send_response(200)
                            self.send_header("Content-Type", "text/html; charset=utf-8")
                            self.send_header(
                                "Content-Length", str(len(seeded_response))
                            )
                            self.end_headers()
                            self.wfile.write(seeded_response)
                            completed = True
                        finally:
                            if resource_responses is not None:
                                # A failed sendall may already have written a prefix.
                                # Its byte count is unknown: 0 is a lower bound only.
                                resource_responses.record(
                                    "page",
                                    200,
                                    len(seeded_response) if completed else 0,
                                    hashlib.sha256(seeded_response).hexdigest()
                                    if completed
                                    else None,
                                    completed,
                                    written_known=completed,
                                )
                    else:
                        super().do_GET()
                except BaseException:
                    if (
                        resource_responses is not None
                        and self._resource_name is not None
                    ):
                        resource_responses.failed(
                            self._resource_name, self._resource_phase
                        )
                    raise

            def end_headers(self) -> None:
                super().end_headers()
                self._resource_phase = "body"
                resource_name = getattr(self, "_resource_name", None)
                if resource_responses is not None and resource_name is not None:
                    resource_responses.headers_completed(resource_name)

            def copyfile(self, source, outputfile) -> None:
                if resource_responses is None or self._resource_name is None:
                    super().copyfile(source, outputfile)
                    return
                written = 0
                digest = hashlib.sha256()
                complete = False
                try:
                    while chunk := source.read(65536):
                        outputfile.write(chunk)
                        written += len(chunk)
                        digest.update(chunk)
                    complete = True
                finally:
                    resource_responses.record(
                        self._resource_name,
                        self._response_status,
                        written,
                        digest.hexdigest(),
                        complete,
                        written_known=complete,
                    )

            def log_message(self, format: str, *args: object) -> None:
                return

            def send_response(self, code: int, message: str | None = None) -> None:
                self._resource_phase = "headers"
                super().send_response(code, message)
                self._response_status = code
                if (
                    resource_responses is not None
                    and code != 200
                    and getattr(self, "_resource_name", None) is not None
                ):
                    # Error-body text is deliberately excluded; retain only its status.
                    resource_responses.record(
                        self._resource_name,
                        code,
                        0,
                        hashlib.sha256(b"").hexdigest(),
                        False,
                        written_known=False,
                    )
                # A response header is not evidence that the browser received or rendered it.
                if self.command == "GET" and self.path.partition("?")[0] in (
                    "/",
                    "/index.html",
                ):
                    page_responses.record(code)

        handler = partial(QuietRequestHandler, directory=str(source_path))
        server = ReferenceGameHTTPServer(("127.0.0.1", 0), handler)
        if resource_responses is not None:
            # 受理数だけを数える。classとlistenの設定は変えず、instanceの受理経路だけを包む。
            original_process_request = server.process_request

            def counting_process_request(request, client_address) -> None:
                resource_responses.connection_event("accepted")
                original_process_request(request, client_address)

            server.process_request = counting_process_request
        thread = threading.Thread(
            target=server.serve_forever, name="2048-static-server", daemon=True
        )
        try:
            thread.start()
        except RuntimeError:
            server.server_close()
            raise
        self._page_responses = page_responses
        self._resource_responses = resource_responses
        self._correlation_id = (
            secrets.token_hex(16) if resource_responses is not None else None
        )
        self._expected_sha256 = (
            _expected_body_digests(source_path, seeded_response)
            if resource_responses is not None
            else {}
        )
        self._server = server
        self._thread = thread
        self._url = f"http://127.0.0.1:{server.server_address[1]}/"
        return self._url

    def close(self) -> None:
        with self._lifecycle_lock:
            self._close_locked()

    def _close_locked(self) -> None:
        server = self._server
        thread = self._thread
        self._server = None
        self._thread = None
        self._url = None
        if server is None:
            return
        try:
            if thread is not None and thread.is_alive():
                server.shutdown()
        finally:
            server.server_close()
            if thread is not None:
                thread.join(timeout=3.0)


# {
#   "責務": {"_copy_limited_file": "ブラウザログを上限つきで診断用フォルダへ複製する"},
#   "処理": ["元サイズを取得する", "tailなら末尾、そうでなければ先頭から上限まで読む", "チャンク単位で書き込む"],
#   "引数": {
#     "source": "一時プロファイル内の元ファイル",
#     "destination": "manifestと同じディレクトリの複製先",
#     "limit": "複製する最大バイト数",
#     "keep_tail": "真なら末尾を、偽なら先頭を複製する"
#   },
#   "戻り値": {"entry": "bytes、original_bytes、truncatedを持つ辞書"}
# }
def _copy_limited_file(
    source: Path, destination: Path, limit: int, keep_tail: bool
) -> dict:
    original = source.stat().st_size
    start = max(0, original - limit) if keep_tail else 0
    # 上限と実サイズのうち小さい方だけを読み、メモリを上限内に保つ。
    remaining = min(limit, original - start)
    copied = 0
    with source.open("rb") as reader, destination.open("wb") as writer:
        reader.seek(start)
        while remaining > 0:
            chunk = reader.read(min(COPY_CHUNK_BYTES, remaining))
            if not chunk:
                break
            writer.write(chunk)
            copied += len(chunk)
            remaining -= len(chunk)
    return {
        "bytes": copied,
        "original_bytes": original,
        "truncated": original > limit,
    }


# {
#   "責務": {"_publish_browser_logs": "manifestの browser_logs キーを既存のatomic JSON保存で更新する"},
#   "処理": ["既存manifestを読み、スキーマを確かめる", "browser_logsを設定する", "atomicに公開する"],
#   "引数": {"manifest": "startup-failure用のmanifest.json", "logs": "ファイル名ごとの複製結果"},
#   "戻り値": []
# }
def _publish_browser_logs(manifest: Path, logs: dict) -> None:
    value = json.loads(manifest.read_bytes())
    if (
        not isinstance(value, dict)
        or value.get("schema") != BROWSER_LOG_MANIFEST_SCHEMA
    ):
        raise ValueError("invalid startup evidence manifest")
    value["browser_logs"] = logs
    staged = stage_json_write(manifest, value)
    try:
        staged.publish()
    finally:
        staged.discard()


class BrowserWindowSession:
    """Own the isolated browser process, profile, and Windows target window."""

    # {
    #   "責務": {"__init__": "ブラウザ起動の所有状態と診断設定を初期化する"},
    #   "処理": ["起動対象と証跡保存器を保持する", "診断用stderrハンドルを未作成にする"],
    #   "引数": {
    #     "browser_path": "起動するブラウザの実行ファイル",
    #     "source_path": "起動時の作業ディレクトリ",
    #     "failure_evidence": "起動失敗時の証跡保存器（省略可）",
    #     "post_failure_render_diagnostics": "真なら起動失敗時の診断ログを有効にする"
    #   },
    #   "戻り値": []
    # }
    def __init__(
        self,
        browser_path: Path,
        source_path: Path,
        *,
        failure_evidence: StartupFailureEvidence | None = None,
        post_failure_render_diagnostics: bool = False,
    ) -> None:
        self.browser_path = browser_path.resolve()
        self.source_path = source_path
        self.process: subprocess.Popen[bytes] | None = None
        self.window_info = None
        self.window_is_foreground: bool | None = None
        self._profile: tempfile.TemporaryDirectory[str] | None = None
        self.failure_evidence = failure_evidence
        self.failure_evidence_manifest: Path | None = None
        self.failure_evidence_error: str | None = None
        self.post_failure_render_diagnostics = post_failure_render_diagnostics
        self._diagnostic_url: str | None = None
        self._render_diagnostic_claimed = False
        self._render_diagnostic_lock = threading.Lock()
        # 診断時だけ開く、ブラウザstderrの書込みハンドル。
        self._stderr_handle = None

    # {
    #   "責務": {"start": "隔離プロファイルでブラウザを起動し、対象窓を待つ"},
    #   "処理": ["一時プロファイルを作る", "起動引数を組み立てる", "診断時だけログ引数とstderrファイルを追加する", "窓を待ち、失敗時は証跡とログを保存してから閉じる"],
    #   "引数": {
    #     "url": "ブラウザで開くローカルURL",
    #     "timeout_seconds": "窓を待つ最大秒数"
    #   },
    #   "戻り値": []
    # }
    def start(self, url: str, timeout_seconds: float = WINDOW_WAIT_SECONDS) -> None:
        if os.name != "nt":
            raise RuntimeError("browser window startup requires Windows")
        if timeout_seconds <= 0:
            raise ValueError("browser window timeout must be positive")
        if not self.browser_path.is_file():
            raise FileNotFoundError(
                f"browser executable was not found: {self.browser_path}"
            )
        started = time.monotonic()
        phase_durations_ms: dict[str, float] = {}
        wait_started: float | None = None
        self.failure_evidence_manifest = None
        self.failure_evidence_error = None
        try:
            self._profile = tempfile.TemporaryDirectory(prefix="kadoka-2048-browser-")
            arguments = [
                str(self.browser_path),
                f"--app={url}",
                f"--user-data-dir={self._profile.name}",
                f"--window-size={WINDOW_WIDTH},{WINDOW_HEIGHT}",
                f"--window-position={WINDOW_LEFT},{WINDOW_TOP}",
                f"--force-device-scale-factor={GAME_DEVICE_SCALE_FACTOR}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-default-apps",
                "--disable-extensions",
                "--disable-background-mode",
            ]
            if self.post_failure_render_diagnostics:
                # Validation-only opt-in; do not expose DevTools on a non-loopback interface.
                arguments.extend(
                    (
                        "--remote-debugging-address=127.0.0.1",
                        "--remote-debugging-port=0",
                    )
                )
            stderr_target = subprocess.DEVNULL
            if self.post_failure_render_diagnostics:
                # 診断時だけブラウザのログを出し、stderrを一時プロファイル内のファイルへ書く。
                profile_directory = Path(self._profile.name)
                arguments.extend(
                    (
                        "--enable-logging=stderr",
                        "--v=1",
                        f"--log-net-log={profile_directory / NETLOG_FILE_NAME}",
                    )
                )
                self._close_stderr_handle()
                self._stderr_handle = (
                    profile_directory / BROWSER_STDERR_FILE_NAME
                ).open("wb")
                stderr_target = self._stderr_handle
            self._diagnostic_url = url
            self.process = subprocess.Popen(
                arguments,
                cwd=self.source_path,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr_target,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            phase_durations_ms["browser_spawn"] = (time.monotonic() - started) * 1000
            wait_started = time.monotonic()
            self.window_info = self._wait_for_window(timeout_seconds)
            self.window_is_foreground = focus_resize_browser_window(
                self.window_info.handle, self.process.pid
            )
        except Exception as startup_error:
            try:
                if self.failure_evidence is not None and self.process is not None:
                    try:
                        phase_durations_ms["startup_total"] = (
                            time.monotonic() - started
                        ) * 1000
                        if wait_started is not None:
                            phase_durations_ms["window_wait"] = (
                                time.monotonic() - wait_started
                            ) * 1000
                        self.failure_evidence_manifest = self.failure_evidence.save(
                            self.process.pid, phase_durations_ms
                        )
                        if self.post_failure_render_diagnostics:
                            # 証跡と同じフォルダへ、診断ログを上限つきで複製する。
                            self._copy_browser_logs(self.failure_evidence_manifest)
                    except Exception as evidence_error:
                        # Diagnostics must never replace the original startup failure.
                        self.failure_evidence_error = type(evidence_error).__name__
            finally:
                # Capture interruption must not bypass owned browser/profile cleanup either.
                try:
                    self.close()
                except Exception:
                    raise startup_error
            raise

    def collect_failure_render_diagnostics(
        self, *, failure_confirmed: bool, frame_preserved: bool
    ) -> dict[str, object]:
        """Inspect once after the caller preserved the failed screenshot; never retry it."""
        if not self.post_failure_render_diagnostics:
            return {"status": "unavailable", "reason": "not_enabled"}
        if failure_confirmed is not True or frame_preserved is not True:
            return {"status": "unavailable", "reason": "failure_frame_not_preserved"}
        with self._render_diagnostic_lock:
            if self._render_diagnostic_claimed:
                return {"status": "unavailable", "reason": "already_attempted"}
            self._render_diagnostic_claimed = True
        if (
            self._profile is None
            or self.process is None
            or self.window_info is None
            or self._diagnostic_url is None
        ):
            return {"status": "unavailable", "reason": "owner_unavailable"}
        from tools.reference_browser_diagnostics import inspect_failed_browser

        return inspect_failed_browser(
            Path(self._profile.name),
            self._diagnostic_url,
            self.process,
            self.window_info.handle,
        )

    def wait_until_closed(self, poll_seconds: float = 0.25) -> int:
        if self.process is None:
            raise RuntimeError("browser session has not started")
        while self.process.poll() is None:
            time.sleep(poll_seconds)
        return int(self.process.returncode or 0)

    # {
    #   "責務": {"close": "ブラウザを止め、stderrハンドルと一時プロファイルを解放する"},
    #   "処理": ["プロセスツリーを止める", "stderrハンドルを閉じる", "プロファイルを削除し、窓の状態を消す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def close(self) -> None:
        try:
            self._stop_process_tree()
        finally:
            try:
                # プロファイル削除前に閉じないと、Windowsでログファイルがロックされる。
                self._close_stderr_handle()
            finally:
                try:
                    self._cleanup_profile()
                finally:
                    self.window_info = None
                    self.window_is_foreground = None

    # {
    #   "責務": {"_close_stderr_handle": "診断用stderrハンドルがあれば閉じて参照を消す"},
    #   "処理": ["ハンドルを取り出し、参照を消す", "開いていれば閉じる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _close_stderr_handle(self) -> None:
        handle = self._stderr_handle
        self._stderr_handle = None
        if handle is not None:
            handle.close()

    # {
    #   "責務": {"_copy_log_files": "一時profileのstderrとNetLogを、上限つきで指定フォルダへ複製する"},
    #   "処理": ["stderrの書込みを反映する", "stderrは末尾256KiB、netlogは先頭8MiBを複製する", "1ファイルの失敗は警告ログだけ残し、もう一方を続ける"],
    #   "引数": {"directory": "複製先の既存フォルダ"},
    #   "戻り値": {"logs": "複製できたファイル名ごとの結果"}
    # }
    def _copy_log_files(self, directory: Path) -> dict[str, dict]:
        profile_directory = Path(self._profile.name)
        logs: dict[str, dict] = {}
        for name, limit, keep_tail in (
            (BROWSER_STDERR_FILE_NAME, BROWSER_STDERR_TAIL_BYTES, True),
            (NETLOG_FILE_NAME, NETLOG_HEAD_BYTES, False),
        ):
            if name == BROWSER_STDERR_FILE_NAME and self._stderr_handle is not None:
                try:
                    # 複製前にstderrの書込みを反映する。失敗しても複製は続ける。
                    self._stderr_handle.flush()
                except Exception as flush_error:
                    _LOGGER.warning(
                        "startup browser stderr flush failed: %s",
                        type(flush_error).__name__,
                    )
            try:
                logs[name] = _copy_limited_file(
                    profile_directory / name, directory / name, limit, keep_tail
                )
            except Exception as copy_error:
                # 1ファイルの失敗で、もう一方の診断は止めない。
                _LOGGER.warning(
                    "startup browser log copy failed: %s", type(copy_error).__name__
                )
        return logs

    # {
    #   "責務": {"copy_failure_logs": "起動後の失敗episodeで、profile削除前にブラウザlogを残す"},
    #   "処理": ["診断が無効かprofileが無ければ何もしない", "_copy_log_filesで複製する"],
    #   "引数": {"directory": "episodeの出力フォルダ"},
    #   "戻り値": {"logs": "複製結果。対象が無ければ空のdict"}
    # }
    def copy_failure_logs(self, directory: Path) -> dict[str, dict]:
        if not self.post_failure_render_diagnostics or self._profile is None:
            return {}
        return self._copy_log_files(directory)

    # {
    #   "責務": {"_copy_browser_logs": "起動失敗時の診断ログを証跡フォルダへ複製し、manifestへ記録する"},
    #   "処理": ["stderrの書込みを反映する", "stderrは末尾256KiB、netlogは先頭8MiBを複製する", "切り詰め情報をmanifestへ書く", "失敗は警告ログだけ残し、元の起動例外を置き換えない"],
    #   "引数": {"manifest": "save()が返した証跡のmanifest.json"},
    #   "戻り値": []
    # }
    def _copy_browser_logs(self, manifest: Path) -> None:
        try:
            if self._profile is None:
                return
            logs = self._copy_log_files(manifest.parent)
            if logs:
                _publish_browser_logs(manifest, logs)
        except Exception as error:
            _LOGGER.warning(
                "startup browser log publish failed: %s", type(error).__name__
            )

    # {
    #   "責務": {"_cleanup_profile": "一時プロファイルを削除し、ロックによる失敗だけを上限時間まで再試行する"},
    #   "処理": ["プロファイルが無ければ何もしない", "PermissionErrorだけを対象に、待ち時間を0.1秒から倍にして1秒で頭打ちにする", "合計の待ちが約10秒を超えたら最後の例外を送出する", "他の例外は再試行せず送出する"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _cleanup_profile(self) -> None:
        if self._profile is None:
            return
        deadline = time.monotonic() + PROFILE_CLEANUP_BUDGET_SECONDS
        delay = PROFILE_CLEANUP_RETRY_SECONDS
        while True:
            try:
                self._profile.cleanup()
            except PermissionError:
                # Windowsの終了直後に残る一時ロックだけを待つ。上限を超えた失敗は隠さない。
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(delay, remaining))
                delay = min(delay * 2, PROFILE_CLEANUP_MAX_RETRY_SECONDS)
            else:
                self._profile = None
                return

    def _wait_for_window(self, timeout_seconds: float):
        if self.process is None:
            raise RuntimeError("browser process was not created")
        from ai_game_player.window_selector import WindowsWindowSelector

        deadline = time.monotonic() + timeout_seconds
        selector = WindowsWindowSelector()
        owned_titled_window_count = 0
        other_game_window_count = 0
        while time.monotonic() < deadline:
            exit_code = self.process.poll()
            if exit_code is not None:
                raise RuntimeError(
                    f"browser exited during startup: launched_pid={self.process.pid}, exit_code={exit_code}"
                )
            owned_titled_window_count = 0
            other_game_window_count = 0
            for window in selector.list_windows():
                if not window.title:
                    continue
                is_game_title = "2048" in window.title.casefold()
                if window.process_id == self.process.pid:
                    owned_titled_window_count += 1
                    if is_game_title:
                        return window
                elif is_game_title:
                    other_game_window_count += 1
            time.sleep(0.1)
        # 別アプリのタイトルは記録せず、直近の列挙結果の件数だけでPID不一致を切り分ける。
        raise TimeoutError(
            "the 2048 browser window was not found under the launched process ID; "
            "check the browser executable and Windows desktop session; "
            f"launched_pid={self.process.pid}, owned_titled_windows={owned_titled_window_count}, "
            f"other_2048_windows={other_game_window_count}"
        )

    # {
    #   "責務": {"_stop_process_tree": "起動したブラウザのプロセスツリーを止め、参照を消す"},
    #   "処理": ["参照を取り出して消す", "Windowsではルートが終了済みでも taskkill /T /F を1回実行し、失敗は無視する", "Windows以外では終了済みなら何もしない", "残っていれば terminate または kill し、終了を待つ"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def _stop_process_tree(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            return
        # ルートが先に終了しても、子プロセスが残ることがあるため Windows では taskkill を実行する。
        if os.name != "nt" and process.poll() is not None:
            return
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10.0,
            )
        except (OSError, subprocess.TimeoutExpired):
            process.terminate()
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5.0)


class ReferenceGame2048Launcher:
    """Compose source verification, local serving, and browser-window lifecycle for 2048."""

    def __init__(
        self,
        cache_root: Path,
        browser_path: Path | None = None,
        *,
        failure_evidence: StartupFailureEvidence | None = None,
        post_failure_render_diagnostics: bool = False,
    ) -> None:
        self.cache_root = cache_root
        self.browser_path = browser_path
        self.source_path: Path | None = None
        self.browser_executable: Path | None = None
        self.server = LoopbackStaticServer()
        self.server.post_failure_render_diagnostics = post_failure_render_diagnostics
        self.browser: BrowserWindowSession | None = None
        self.failure_evidence = failure_evidence
        self.post_failure_render_diagnostics = post_failure_render_diagnostics
        self._page_capture = None

    @property
    def url(self) -> str:
        return self.server.url

    # {
    #   "責務": {"probe_page_render": "所有windowが描画済みかを、入力を送らず1回だけ判定する"},
    #   "処理": ["launcher専用のWindowsScreenCaptureで生frameを1枚取り、probe_page_frameで判定する",
    #     "最後のframeと取得参照値は失敗header用にpage_probe_evidenceへ保持する",
    #     "観測source・lease・cacheとは共有せず、入力経路・盤面認識・OCRは呼ばない",
    #     "取得例外は状態に変換する"],
    #   "引数": {"capture": "テスト用のcapture差し替え。省略時はlauncher専用のWindowsScreenCapture"},
    #   "戻り値": {"state": "rendered、blank、capture_unavailableのいずれか", "distinct_colors": "異なる色数", "frame_size": "[幅, 高さ]", "capture_backend": "取得経路と失敗理由(probe_page_frameを参照)", "failure_type": "取得失敗時の例外種別"}
    # }
    def probe_page_render(self, capture=None) -> dict[str, object]:
        window = self.window_info
        if window is None or not window.handle:
            return {"state": "capture_unavailable", "failure_type": "no_window"}
        try:
            if capture is None:
                if getattr(self, "_page_capture", None) is None:
                    from ai_game_player.screen_capture import WindowsScreenCapture

                    self._page_capture = WindowsScreenCapture(wgc_timeout_ms=250)
                capture = self._page_capture
            result, frame, reference = probe_page_frame(capture, window.handle)
            self.page_probe_evidence = (frame, reference)
            return result
        except Exception as error:
            return {
                "state": "capture_unavailable",
                "failure_type": type(error).__name__,
            }

    @property
    def window_info(self):
        return self.browser.window_info if self.browser is not None else None

    @property
    def browser_process(self) -> subprocess.Popen[bytes] | None:
        return self.browser.process if self.browser is not None else None

    @property
    def window_is_foreground(self) -> bool | None:
        return self.browser.window_is_foreground if self.browser is not None else None

    def start(self, window_wait_seconds: float = WINDOW_WAIT_SECONDS) -> None:
        if os.name != "nt":
            raise RuntimeError("the 2048 reference-game launcher requires Windows")
        try:
            self.source_path = PinnedGameSource(self.cache_root).materialize()
            browser_path = self.browser_path or find_browser_executable()
            self.browser_executable = browser_path
            self.server.start(self.source_path)
            self.browser = BrowserWindowSession(browser_path, self.source_path)
            self.browser.failure_evidence = self.failure_evidence
            self.browser.post_failure_render_diagnostics = (
                self.post_failure_render_diagnostics
            )
            self.browser.start(self.server.url, window_wait_seconds)
        except Exception as startup_error:
            if (
                self.browser is not None
                and type(startup_error) is TimeoutError
                and len(startup_error.args) == 1
                and isinstance(startup_error.args[0], str)
            ):
                # Only the window wait's plain-message exception may gain log context.
                # Preserve errno/filename arguments and custom exception contracts untouched.
                startup_error.args = (
                    f"{startup_error}; {self.server.page_response_summary()}",
                )
                if self.browser.failure_evidence_manifest is not None:
                    startup_error.args = (
                        f"{startup_error}; startup_evidence={self.browser.failure_evidence_manifest}",
                    )
                elif self.browser.failure_evidence_error is not None:
                    startup_error.args = (
                        f"{startup_error}; startup_evidence_error={self.browser.failure_evidence_error}",
                    )
            try:
                self.close()
            except Exception:
                raise startup_error
            raise

    def collect_failure_render_diagnostics(
        self, *, failure_confirmed: bool, frame_preserved: bool
    ) -> dict[str, object]:
        """Forward the post-failure-only diagnostic without changing episode status."""
        if self.browser is None:
            return {"status": "unavailable", "reason": "owner_unavailable"}
        enabled = (
            failure_confirmed is True
            and frame_preserved is True
            and self.post_failure_render_diagnostics
        )
        # CDPの前後に同じserver世代のsnapshotを取り、その間に変化が無いことを確認する。
        before = self.server.correlation_snapshot() if enabled else None
        started_ms = before["now_ms"] if before is not None else None
        result = self.browser.collect_failure_render_diagnostics(
            failure_confirmed=failure_confirmed, frame_preserved=frame_preserved
        )
        if enabled:
            result["server_responses"] = self.server.resource_response_summary()
            after = self.server.correlation_snapshot()
            if before is not None and after is not None:
                result["correlation_parts"] = {
                    "correlation_id": before["correlation_id"],
                    "server": {
                        **after["server"],
                        "snapshots_equal": (before["server"] == after["server"]),
                    },
                    "expected_body_sha256": before["expected_body_sha256"],
                    "cdp_started_ms": started_ms,
                    "cdp_finished_ms": after["now_ms"],
                    # inspect_failed_browserは対象URLの完全一致を要求するため、
                    # 観測できた時だけ、この世代のURLと一致したと言える。
                    "target_matches_generation": (
                        result.get("status") == "observed"
                        and self.browser._diagnostic_url == self.server._url
                    ),
                    "browser_version": (
                        browser_file_version(self.browser_executable)
                        if self.browser_executable is not None
                        else None
                    ),
                }
        return result

    # {
    #   "責務": {"copy_failure_browser_logs": "所有ブラウザの診断logをepisodeフォルダへ複製する"},
    #   "処理": ["ブラウザが無ければ空を返す", "sessionのcopy_failure_logsへ渡す"],
    #   "引数": {"directory": "episodeの出力フォルダ"},
    #   "戻り値": {"logs": "複製結果"}
    # }
    def copy_failure_browser_logs(self, directory: Path) -> dict[str, dict]:
        if self.browser is None:
            return {}
        return self.browser.copy_failure_logs(directory)

    def wait_until_closed(self) -> int:
        if self.browser is None:
            raise RuntimeError("2048 launcher has not started its browser")
        return self.browser.wait_until_closed()

    def close(self) -> None:
        try:
            if self.browser is not None:
                # cleanup失敗時も所有者を残し、利用者がcloseを再実行できるようにする。
                self.browser.close()
                self.browser = None
        finally:
            page_capture = getattr(self, "_page_capture", None)
            self._page_capture = None
            try:
                if page_capture is not None:
                    page_capture.close()
            finally:
                self.server.close()

    def __enter__(self) -> ReferenceGame2048Launcher:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()


def find_browser_executable() -> Path:
    """Choose the first installed Edge or Chrome executable from known Windows locations."""
    roots = [
        os.environ.get("PROGRAMFILES(X86)"),
        os.environ.get("PROGRAMFILES"),
        os.environ.get("LOCALAPPDATA"),
    ]
    browser_locations = (
        ("msedge", Path("Microsoft/Edge/Application/msedge.exe")),
        ("chrome", Path("Google/Chrome/Application/chrome.exe")),
    )
    for command, relative_path in browser_locations:
        found = shutil.which(command)
        if found:
            return Path(found)
        for root in roots:
            if root is None:
                continue
            candidate = Path(root) / relative_path
            if candidate.is_file():
                return candidate
    raise FileNotFoundError(
        "Microsoft Edge or Google Chrome was not found; install one or pass its executable path with --browser"
    )


def focus_resize_browser_window(window_handle: int, expected_process_id: int) -> bool:
    """Restore, size, and foreground only the window owned by the launched browser process."""
    if os.name != "nt":
        raise RuntimeError("browser window focus and sizing require Windows")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.MoveWindow.argtypes = [
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.BOOL,
    ]
    user32.MoveWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
    user32.InvalidateRect.restype = wintypes.BOOL
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.UpdateWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    handle = wintypes.HWND(window_handle)
    actual_process_id = wintypes.DWORD()
    if not user32.IsWindow(handle) or not user32.GetWindowThreadProcessId(
        handle, ctypes.byref(actual_process_id)
    ):
        raise RuntimeError("the selected 2048 browser window is no longer valid")
    if actual_process_id.value != expected_process_id:
        raise RuntimeError(
            "the selected 2048 browser window belongs to a different process"
        )
    screen_width = user32.GetSystemMetrics(0)
    screen_height = user32.GetSystemMetrics(1)
    width = min(WINDOW_WIDTH, screen_width - 2 * WINDOW_LEFT)
    height = min(WINDOW_HEIGHT, screen_height - 2 * WINDOW_TOP)
    if width < 640 or height < 480:
        raise RuntimeError(
            "the Windows desktop must be at least 640×480 to display the 2048 game"
        )
    left = min(WINDOW_LEFT, screen_width - width)
    top = min(WINDOW_TOP, screen_height - height)
    user32.ShowWindow(handle, 9)
    if not user32.MoveWindow(handle, left, top, width, height, True):
        raise ctypes.WinError(ctypes.get_last_error())
    z_order_flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
    if not user32.SetWindowPos(
        handle, wintypes.HWND(HWND_TOP), 0, 0, 0, 0, z_order_flags
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    if not user32.InvalidateRect(handle, None, True) or not user32.UpdateWindow(handle):
        raise ctypes.WinError(ctypes.get_last_error())
    user32.SetForegroundWindow(handle)
    return user32.GetForegroundWindow() == window_handle
