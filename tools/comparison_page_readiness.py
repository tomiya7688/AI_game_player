"""比較episodeの描画準備を、入力なしで確認して記録する(Issue #1019、診断はIssue #1111)。"""

import re
import time

from ai_game_player.screen_capture import ScreenFrame

# 生frameの異なる色がこの数以上なら描画済みとみなす。
PAGE_RENDERED_MIN_DISTINCT_COLORS = 4
PAGE_PROBE_SAMPLE_PIXELS = 4096
PAGE_READY_POLL_SECONDS = 0.25
# 連続してこの回数、描画済みと判定されたらreadyとする。
PAGE_READY_CONSECUTIVE_FRAMES = 2
# キャプチャ取得の失敗(capture_unavailable)が連続してこの回数続いたら、期限を待たずに打ち切る。
# 値8は poll 0.25秒で約2秒。WGCの起動直後の一時的な取得失敗は許容する。
PAGE_READY_CAPTURE_FAILURE_LIMIT = 8
# 状態・取得経路の変化点を残す上限。
PAGE_READY_TRANSITION_LIMIT = 8
# captureの失敗は「型名: 本文」で残る。例外の型名と読める先頭だけを採り、説明文は残さない。
BACKEND_ERROR_TYPE = re.compile(r"([A-Za-z_]\w{0,60}(?:Error|Exception)): ")


# {
#   "責務": {"classify_page_frame": "生frameの標本画素から、空白か描画済みかを判定する"},
#   "処理": ["全体へ均等に最大約4096画素を取り、BGRA4バイトの異なる色数を数える", "単色ならその色値も残す", "盤面認識・OCRはしない"],
#   "引数": {"frame": "width/height/bgraを持つ画面frame"},
#   "戻り値": {"state": "rendered または blank", "distinct_colors": "異なる色数", "frame_size": "[幅, 高さ]", "solid_color_bgra": "単色の時だけ、その色の16進"}
# }
def classify_page_frame(frame) -> dict[str, object]:
    pixel_count = len(frame.bgra) // 4
    if frame.width <= 0 or frame.height <= 0 or pixel_count <= 0:
        return {"state": "blank", "distinct_colors": 0, "frame_size": [0, 0]}
    stride = max(1, pixel_count // PAGE_PROBE_SAMPLE_PIXELS)
    colors = {
        bytes(frame.bgra[offset * 4 : offset * 4 + 4])
        for offset in range(0, pixel_count, stride)
    }
    result = {
        "state": "rendered"
        if len(colors) >= PAGE_RENDERED_MIN_DISTINCT_COLORS
        else "blank",
        "distinct_colors": len(colors),
        "frame_size": [frame.width, frame.height],
    }
    if len(colors) == 1:
        result["solid_color_bgra"] = next(iter(colors)).hex()
    return result


# {
#   "責務": {"probe_page_frame": "frameを1枚取って判定し、取得経路と失敗header用の参照値を返す"},
#   "処理": ["取得の前後で単調時計を読む", "判定結果へcaptureが公開する経路と失敗理由を足す", "例外の本文は残さず型名だけにし、型名と判定できない説明文はNoneにする"],
#   "引数": {"capture": "capture(handle)を持つ取得器", "window_handle": "所有window"},
#   "戻り値": {"probe": "[判定dict, 取得したframe, 取得参照値dict]"}
# }
def probe_page_frame(capture, window_handle):
    requested_ns = time.monotonic_ns()
    frame = capture.capture(window_handle)
    received_ns = time.monotonic_ns()
    result = classify_page_frame(frame)
    backend = getattr(capture, "last_capture_backend", None)
    result["capture_backend"] = backend
    result["gdi_method"] = getattr(capture, "last_gdi_method", None)
    result["backend_failure_reason"] = getattr(
        capture, "last_backend_failure_reason", None
    )
    error = getattr(capture, "last_backend_error", None)
    matched = BACKEND_ERROR_TYPE.match(error) if isinstance(error, str) else None
    result["backend_error_type"] = matched.group(1) if matched else None
    captured_at = getattr(frame, "captured_at", None)
    reference = {
        "backend": backend,
        "request_started_ns": requested_ns,
        "produced_at_ns": int(captured_at * 1_000_000_000)
        if isinstance(captured_at, (int, float))
        else None,
        "host_received_ns": received_ns,
    }
    return result, frame, reference


# {
#   "責務": {"require_startup_scripts": "描画済みでも、起動scriptが配信されていなければ準備未完にする"},
#   "処理": [
#     "renderedでない結果はそのまま返す",
#     "serverの配信counterが無ければ(診断無効)そのまま返す",
#     "固定の起動scriptでHTTP200の完了が無いものがあれば、stateをscripts_unservedにして名前を残す"
#   ],
#   "引数": {"launcher": "比較episodeのlauncher", "result": "画素による描画判定"},
#   "戻り値": {"result": "描画判定。未配信があればunserved_scriptsを足したdict"}
# }
def require_startup_scripts(launcher, result):
    if result.get("state") != "rendered":
        return result
    summary = getattr(
        getattr(launcher, "server", None), "resource_response_summary", None
    )
    resources = summary().get("resources") if callable(summary) else None
    if not isinstance(resources, dict):
        return result
    from tools.reference_browser_diagnostics import RESOURCE_NAMES

    # {
    #   "責務": {"served": "1件の配信counterがHTTP200の完了を示すか判定する"},
    #   "処理": ["dictでない値と整数でないcompletedは未配信にする", "completedが正でlast_statusが200ならTrue"],
    #   "引数": {"entry": "資源1件の配信counter"},
    #   "戻り値": {"served": "bool"}
    # }
    def served(entry):
        if not isinstance(entry, dict):
            return False
        completed = entry.get("completed")
        return (
            type(completed) is int
            and completed > 0
            and entry.get("last_status") == 200
        )

    # 静的なHTML/CSSは描けてもscriptが1本欠けるとゲームは始まらない(画素では区別できない)。
    unserved = sorted(
        name
        for name in set(RESOURCE_NAMES.values())
        if name.endswith("_js") and not served(resources.get(name))
    )
    if not unserved:
        return result
    return {**result, "state": "scripts_unserved", "unserved_scripts": unserved}


# {
#   "責務": {"page_probe_for": "episodeのlauncherが持つ入力なしの描画probeを返す"},
#   "処理": ["launcher.probe_page_render（所有windowの生frame標本を見る）を探す", "無ければNoneを返す", "結果へ起動scriptの配信確認を足す"],
#   "引数": {"episode": "比較episode"},
#   "戻り値": {"probe": "引数なしのcallable、またはNone"}
# }
def page_probe_for(episode):
    launcher = getattr(episode, "launcher", None)
    probe = getattr(launcher, "probe_page_render", None)
    if not callable(probe):
        return None
    return lambda: require_startup_scripts(launcher, probe())


# {
#   "責務": {"wait_for_comparison_page_ready": "初回観測の前に、描画準備を入力なしで待つ"},
#   "処理": [
#     "probeを一定間隔で呼び、probe直後の時刻を取る",
#     "状態と取得経路の組ごとの件数と、変化点(上限あり)を記録する",
#     "capture_unavailableがPAGE_READY_CAPTURE_FAILURE_LIMIT回連続したらcapture_unavailableで戻る(期限を待たない)",
#     "描画済みがPAGE_READY_CONSECUTIVE_FRAMES回連続し、かつprobe直後の時刻が期限より前ならreadyで戻る",
#     "期限以上ならtimeoutで戻る(期限後に得た連続成功もtimeout)。観測の期限は消費せず、例外は出さない",
#     "それ以外は次のprobeまでpoll_seconds待つ"
#   ],
#   "引数": {
#     "probe": "引数なしで状態dictを返す関数",
#     "deadline_monotonic": "待ちの期限(monotonic秒)",
#     "clock": "時計関数(テスト用に差し替え可能)",
#     "sleep": "待ち関数(テスト用に差し替え可能)",
#     "poll_seconds": "確認間隔"
#   },
#   "戻り値": {"result": "status(ready/timeout/capture_unavailable)、wait_ms、probe(直近の描画状態)、probe_count、state_counts、transitionsを持つdict"}
# }
def wait_for_comparison_page_ready(
    probe,
    deadline_monotonic,
    *,
    clock=time.monotonic,
    sleep=time.sleep,
    poll_seconds=PAGE_READY_POLL_SECONDS,
):
    started = clock()
    streak = 0
    # capture_unavailableが連続した回数。別の状態を観測したら0に戻し、一時的な失敗だけを許容する。
    capture_failures = 0
    last = {"state": "not_probed"}
    probe_count = 0
    state_counts: dict[str, int] = {}
    transitions: list[dict[str, object]] = []
    previous_key = None
    while True:
        last = probe()
        # probe完了後の時刻。期限後に得た成功をreadyにしないための判定基準。
        now = clock()
        state = last.get("state")
        probe_count += 1
        key = f"{state}:{last.get('capture_backend')}"
        state_counts[key] = state_counts.get(key, 0) + 1
        if key != previous_key and len(transitions) < PAGE_READY_TRANSITION_LIMIT:
            transitions.append(
                {
                    "probe_index": probe_count - 1,
                    "elapsed_ms": round((now - started) * 1000, 3),
                    "state_backend": key,
                }
            )
        previous_key = key
        streak = streak + 1 if state == "rendered" else 0
        capture_failures = capture_failures + 1 if state == "capture_unavailable" else 0
        if capture_failures >= PAGE_READY_CAPTURE_FAILURE_LIMIT:
            status = "capture_unavailable"
            break
        if streak >= PAGE_READY_CONSECUTIVE_FRAMES and now < deadline_monotonic:
            status = "ready"
            break
        if now >= deadline_monotonic:
            status = "timeout"
            break
        sleep(poll_seconds)
    return {
        "status": status,
        "wait_ms": round((clock() - started) * 1000, 3),
        "probe": last,
        "probe_count": probe_count,
        "state_counts": state_counts,
        "transitions": transitions,
    }


# {
#   "責務": {"page_readiness_context": "描画準備に失敗した時点のwindow・server・browserの状態を集める"},
#   "処理": ["項目ごとに読み、失敗した項目は例外の型名だけを残す", "入力・focus変更・URL・本文の取得はしない"],
#   "引数": {"launcher": "比較episodeのlauncher", "window_snapshot": "テスト用の差し替え。省略時はselected_window_snapshot"},
#   "戻り値": {"context": "window、server_resources、page_responses、browser_exit_codeを持つdict"}
# }
def page_readiness_context(launcher, *, window_snapshot=None):
    # {
    #   "責務": {"window": "所有windowの可視・前面・矩形を読む"},
    #   "処理": ["差し替えが無ければselected_window_snapshotを使う", "所有windowのhandleとpidを渡す"],
    #   "引数": {},
    #   "戻り値": {"snapshot": "windowの診断dict"}
    # }
    def window():
        snapshot = window_snapshot
        if snapshot is None:
            from tools.planning_window_snapshot import selected_window_snapshot

            snapshot = selected_window_snapshot
        return snapshot(launcher.window_info.handle, launcher.browser_process.pid)

    readers = {
        "window": window,
        "server_resources": lambda: launcher.server.resource_response_summary(),
        "page_responses": lambda: launcher.server.page_response_summary(),
        "browser_exit_code": lambda: launcher.browser_process.poll(),
    }
    context = {}
    for name, reader in readers.items():
        try:
            context[name] = reader()
        except Exception as error:
            context[name] = {
                "status": "unavailable",
                "error_type": type(error).__name__,
            }
    return context


# {
#   "責務": {"page_failure_frame": "描画確認が最後に取ったframeと参照値を、失敗header用に返す"},
#   "処理": ["launcherが保持するpage_probe_evidenceを読む", "ScreenFrameが無ければ空を返す"],
#   "引数": {"episode": "比較episode"},
#   "戻り値": {"evidence": "[frameまたはNone, 取得参照値dict]"}
# }
def page_failure_frame(episode):
    evidence = getattr(getattr(episode, "launcher", None), "page_probe_evidence", None)
    if (
        isinstance(evidence, tuple)
        and len(evidence) == 2
        and isinstance(evidence[0], ScreenFrame)
    ):
        return evidence
    return None, {}
