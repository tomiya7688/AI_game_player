"""Collect a fresh, bounded window of frames already published by the shared producer."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from threading import Lock
from time import monotonic

from ai_game_player.frame_stream import FramePacket, FrameProducerError
from ai_game_player.frame_subscriber import FrameSubscriber

DEFAULT_WINDOW_FRAMES = 3
MAX_WINDOW_FRAMES = 5
DEFAULT_MAX_AGE_SECONDS = 1.0
MAX_WINDOW_BYTES = 32 * 1024 * 1024


# {
#   "責務": {"FrameWindowStatus": "Windowに使えるFrameの枚数区分を示す"},
#   "フィールド": {"WINDOW": "2枚以上", "SINGLE": "1枚だけ", "UNAVAILABLE": "使えるFrameが無い"}
# }
class FrameWindowStatus(str, Enum):
    WINDOW = "WINDOW"
    SINGLE = "SINGLE"
    UNAVAILABLE = "UNAVAILABLE"


# {
#   "責務": {"FrameWindowScope": "呼び出し元が今のWindowに許す対象・世代・境界時刻を保持する"},
#   "フィールド": {"target_id・source_id": "対象とcapture streamの識別子", "source_generation": "今のproducerのsource世代", "action_generation": "今のAction世代", "scene_id": "今の場面ID", "not_before": "Action開始や場面切替の時刻。これより前のFrameは使わない。ScreenFrame.captured_atと同じmonotonic時計の秒"}
# }
@dataclass(frozen=True)
class FrameWindowScope:
    target_id: str
    source_id: str
    source_generation: int
    action_generation: int
    scene_id: str
    not_before: float

    # {
    #   "責務": {"__post_init__": "境界条件の欠けたscopeを拒否する"},
    #   "処理": ["IDが空でない文字列、世代が非負整数、境界時刻が有限値であることを確認する"],
    #   "引数": [],
    #   "戻り値": [],
    #   "エラー": {"型・値域の不正": "ValueError"}
    # }
    def __post_init__(self) -> None:
        for value in (self.target_id, self.source_id, self.scene_id):
            if not isinstance(value, str) or not value:
                raise ValueError("scope ids must be non-empty strings")
        for generation in (self.source_generation, self.action_generation):
            if type(generation) is not int or generation < 0:
                raise ValueError("scope generations must be non-negative integers")
        if isinstance(self.not_before, bool) or not isfinite(self.not_before):
            raise ValueError("not_before must be a finite monotonic time")


# {
#   "責務": {"FrameWindow": "収集結果を不変の値として返す"},
#   "フィールド": {"packets": "古い順のFramePacket。画素はcopyせず参照する", "source_generation・source_id・scene_id・action_generation": "収集時のscope", "age_ms": "最新Frameの経過ミリ秒。0枚ならNone", "dropped": "この呼び出しで捨てた枚数", "status": "枚数区分", "drop_reasons": "理由と件数の組。UNAVAILABLEの原因(件数0)も含む"}
# }
@dataclass(frozen=True)
class FrameWindow:
    packets: tuple[FramePacket, ...]
    source_generation: int
    source_id: str
    scene_id: str
    action_generation: int
    age_ms: float | None
    dropped: int
    status: FrameWindowStatus
    drop_reasons: tuple[tuple[str, int], ...] = ()


# {
#   "責務": {"FrameWindowCollector": "1 Sessionのsubscriptionから境界を跨がない直近Frameを有界に集める"},
#   "フィールド": {"_clock": "現在のmonotonic秒を返す関数", "_subscriber": "使用中のsubscription", "_scope": "直前のscope", "_last": "次回の予備にする最新packet 1件", "_watermark": "受理済みの最大frame IDと取得時刻", "_seen_drops": "計上済みのsubscription破棄数", "_closed": "close済みか", "_lock": "collect・reset・closeを直列にする"}
# }
class FrameWindowCollector:
    # {
    #   "責務": {"__init__": "空の収集状態を作る"},
    #   "処理": ["時計を保持し、状態を初期化する"],
    #   "引数": {"clock": "ScreenFrame.captured_atと同じ時計。試験で差し替える"},
    #   "戻り値": []
    # }
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = Lock()
        self._subscriber: FrameSubscriber | None = None
        self._scope: FrameWindowScope | None = None
        self._last: FramePacket | None = None
        self._watermark: tuple[int, float] | None = None
        self._seen_drops = 0
        self._closed = False

    # {
    #   "責務": {"collect": "届き済みのFrameから現在のscopeに合うWindowを作る"},
    #   "処理": ["subscriptionやscopeの変化で古い状態を捨てる", "待たずに最大5件を読み、世代・境界・期限・順序・座標で選ぶ", "新しいFrameが無ければ期限内の予備1枚を使う", "枚数とbyte数の上限へ縮める"],
    #   "引数": {"subscriber": "保持上限5以下のsubscription", "current_scope": "今の対象・世代・境界時刻", "max_frames": "返す上限。1から5", "max_age_seconds": "許す経過秒。有限の正値"},
    #   "戻り値": {"FrameWindow": "収集結果。失敗時はUNAVAILABLEでpacketsは空"},
    #   "エラー": {"引数の型・範囲の不正": "ValueError"}
    # }
    def collect(
        self,
        *,
        subscriber: FrameSubscriber,
        current_scope: FrameWindowScope,
        max_frames: int = DEFAULT_WINDOW_FRAMES,
        max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS,
    ) -> FrameWindow:
        if type(max_frames) is not int or not 1 <= max_frames <= MAX_WINDOW_FRAMES:
            raise ValueError("max_frames must be an integer in 1..5")
        if (
            isinstance(max_age_seconds, bool)
            or not isfinite(max_age_seconds)
            or max_age_seconds <= 0
        ):
            raise ValueError("max_age_seconds must be finite and greater than zero")
        if subscriber.max_pending > MAX_WINDOW_FRAMES:
            raise ValueError("subscriber must keep at most 5 pending frames")
        with self._lock:
            reasons: Counter[str] = Counter()
            if self._closed:
                return self._unavailable(current_scope, reasons, "closed")
            if subscriber is not self._subscriber:
                self._forget()
                self._subscriber = subscriber
                self._seen_drops = 0
            if current_scope != self._scope:
                self._scope = current_scope
                self._last = None

            drained: list[FramePacket] = []
            try:
                for _ in range(MAX_WINDOW_FRAMES):
                    packet = subscriber.get(timeout=0)
                    if packet is None:
                        break
                    drained.append(packet)
            except FrameProducerError:
                self._last = None
                reasons["discarded"] += len(drained)
                return self._unavailable(current_scope, reasons, "producer_error")

            total_drops = subscriber.dropped_frames
            reasons["queue_overflow"] += max(0, total_drops - self._seen_drops)
            self._seen_drops = total_drops
            if subscriber.is_closed:
                self._last = None
                reasons["discarded"] += len(drained)
                return self._unavailable(current_scope, reasons, "producer_closed")
            # scopeより新しい世代が届いた場合はsourceが切り替わっている。
            if any(
                p.source_generation > current_scope.source_generation for p in drained
            ):
                self._last = None
                reasons["source_generation"] += len(drained)
                return self._unavailable(current_scope, reasons, "stale_scope")

            now = self._clock()
            accepted: list[FramePacket] = []
            for packet in drained:
                reason = self._rejection(packet, current_scope, now, max_age_seconds)
                if reason is None:
                    accepted.append(packet)
                    self._watermark = (packet.frame_id, packet.frame.captured_at)
                else:
                    reasons[reason] += 1

            if accepted:
                # 寸法やROI座標が違うFrameは同じ座標系で比較できない。
                newest = accepted[-1].frame
                layout = (newest.width, newest.height, newest.capture_geometry)
                matching = [
                    p
                    for p in accepted
                    if (p.frame.width, p.frame.height, p.frame.capture_geometry)
                    == layout
                ]
                reasons["geometry_mismatch"] += len(accepted) - len(matching)
                reasons["excess"] += max(0, len(matching) - max_frames)
                selected = matching[-max_frames:]
            elif (
                self._last is not None
                and 0 <= now - self._last.frame.captured_at <= max_age_seconds
            ):
                selected = [self._last]
            else:
                self._last = None
                return self._unavailable(current_scope, reasons, "no_fresh_frame")

            if sum(len(p.frame.bgra) for p in selected) > MAX_WINDOW_BYTES:
                if len(selected[-1].frame.bgra) > MAX_WINDOW_BYTES:
                    self._last = None
                    reasons["capacity"] += len(selected)
                    return self._unavailable(current_scope, reasons, "no_fresh_frame")
                reasons["capacity"] += len(selected) - 1
                selected = selected[-1:]
            self._last = selected[-1]
            return self._window(current_scope, tuple(selected), reasons, now)

    # {
    #   "責務": {"reset": "Stopやtarget切替の前のFrameを再利用できないようにする"},
    #   "処理": ["予備と受理記録を捨て、未読Frameを最大5件読み捨てる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def reset(self) -> None:
        with self._lock:
            self._forget()
            if self._subscriber is None:
                return
            try:
                for _ in range(MAX_WINDOW_FRAMES):
                    if self._subscriber.get(timeout=0) is None:
                        break
            except FrameProducerError:
                # 終了済みの失敗は次回のcollectがUNAVAILABLEとして返す。
                return

    # {
    #   "責務": {"close": "収集を終了し、subscriptionと保持Frameを解放する"},
    #   "処理": ["状態を捨て、使用中のsubscriptionを閉じる。2回目以降は何もしない"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._forget()
            subscriber, self._subscriber = self._subscriber, None
        if subscriber is not None:
            subscriber.close()

    # {
    #   "責務": {"_forget": "保持中の予備Frameと受理記録を捨てる"},
    #   "処理": ["scope、予備、watermarkを空にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def _forget(self) -> None:
        self._scope = None
        self._last = None
        self._watermark = None

    # {
    #   "責務": {"_rejection": "1件のpacketを捨てる理由を判定する"},
    #   "処理": ["世代、境界、未来時刻、期限、ID順序、時刻順序を順に確認する"],
    #   "引数": {"packet": "判定対象", "scope": "今のscope", "now": "現在時刻", "max_age_seconds": "許す経過秒"},
    #   "戻り値": {"str": "捨てる理由", "None": "受理"}
    # }
    def _rejection(
        self,
        packet: FramePacket,
        scope: FrameWindowScope,
        now: float,
        max_age_seconds: float,
    ) -> str | None:
        captured_at = packet.frame.captured_at
        if packet.source_generation != scope.source_generation:
            return "source_generation"
        if not isfinite(captured_at) or captured_at > now:
            return "future"
        if captured_at < scope.not_before:
            return "before_boundary"
        if now - captured_at > max_age_seconds:
            return "expired"
        if self._watermark is not None:
            if packet.frame_id <= self._watermark[0]:
                return "duplicate_frame_id"
            if captured_at < self._watermark[1]:
                return "time_rollback"
        return None

    # {
    #   "責務": {"_unavailable": "Frameを持たないWindowを原因つきで作る"},
    #   "処理": ["原因を件数0で理由へ加える"],
    #   "引数": {"scope": "今のscope", "reasons": "ここまでの破棄件数", "cause": "利用できない原因"},
    #   "戻り値": {"FrameWindow": "statusがUNAVAILABLEの結果"}
    # }
    def _unavailable(
        self, scope: FrameWindowScope, reasons: Counter[str], cause: str
    ) -> FrameWindow:
        reasons[cause] += 0
        return self._window(scope, (), reasons, 0.0)

    # {
    #   "責務": {"_window": "選んだpacketと破棄件数から結果を組み立てる"},
    #   "処理": ["枚数でstatusを決め、件数0の破棄理由は原因以外を省く"],
    #   "引数": {"scope": "今のscope", "packets": "返すFrame", "reasons": "破棄件数", "now": "現在時刻"},
    #   "戻り値": {"FrameWindow": "不変の収集結果"}
    # }
    def _window(
        self,
        scope: FrameWindowScope,
        packets: tuple[FramePacket, ...],
        reasons: Counter[str],
        now: float,
    ) -> FrameWindow:
        if not packets:
            status = FrameWindowStatus.UNAVAILABLE
        elif len(packets) == 1:
            status = FrameWindowStatus.SINGLE
        else:
            status = FrameWindowStatus.WINDOW
        causes = {
            "closed",
            "producer_error",
            "producer_closed",
            "stale_scope",
            "no_fresh_frame",
        }
        return FrameWindow(
            packets=packets,
            source_generation=scope.source_generation,
            source_id=scope.source_id,
            scene_id=scope.scene_id,
            action_generation=scope.action_generation,
            age_ms=(now - packets[-1].frame.captured_at) * 1000 if packets else None,
            dropped=sum(reasons.values()),
            status=status,
            drop_reasons=tuple(
                sorted((k, v) for k, v in reasons.items() if v or k in causes)
            ),
        )
