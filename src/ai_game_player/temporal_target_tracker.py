from collections.abc import Sequence
from dataclasses import dataclass
from math import hypot, isfinite

from ai_game_player.candidate_identity import iou, valid_bbox
from ai_game_player.models import DetectedElement

# 1フレームで扱う検出要素の上限。超えたら全trackを捨てて再観測へ倒す。
MAX_DETECTIONS = 256
# IoU がこの値以上なら同一要素の候補にする。
MIN_IOU = 0.3
# IoU が足りなくても、中心距離が直前の大きい辺のこの割合以内なら候補にする。
MAX_CENTER_RATIO = 0.5
# 同じ要素の候補スコアがこの差以内の競合は、どちらにも割り当てず曖昧として扱う。
AMBIGUITY_MARGIN = 0.1
# EMA の新しい観測への重み（0より大きく1以下）。
EMA_ALPHA = 0.5
# 位置・大きさの変化がこの px 以下なら静止とみなす。平滑化値との差の許容にも使う。
STILL_TOLERANCE_PX = 2.0
# 連続してこの回数以上、静止として一致した track を stable とする（初回から2観測で確定）。
MIN_STABLE_MATCHES = 2
# この信頼度（0〜1）未満の track はクリックに使わない。
MIN_CLICK_CONFIDENCE = 0.5
# 見失ってから track を捨てるまでに許すフレーム数。
MAX_MISSED_FRAMES = 2

STATUS_TENTATIVE = "tentative"
STATUS_STABLE = "stable"
STATUS_MOVING = "moving"
STATUS_LOST = "lost"
STATUS_AMBIGUOUS = "ambiguous"

ACTION_CLICK = "click"
ACTION_OBSERVE = "observe_more"

REASON_STABLE = "stable"
REASON_NO_TRACK = "no_track"
REASON_UNCONFIRMED = "unconfirmed"
REASON_MOVING = "moving"
REASON_LOST = "lost"
REASON_AMBIGUOUS = "ambiguous_identity"
REASON_LOW_CONFIDENCE = "low_confidence"
REASON_SETTLING = "settling"

RESET_NON_MONOTONIC = "non_monotonic_frame"
RESET_TOO_MANY_DETECTIONS = "too_many_detections"


# {
#   "責務": {
#     "_check_int": "整数の引数を検査する（bool は整数として扱わない）"
#   },
#   "処理": [
#     "int かつ bool ではないことを確認し、違えば ValueError にする"
#   ],
#   "引数": {
#     "name": "エラー文に出す引数名",
#     "value": "検査する値"
#   },
#   "戻り値": []
# }
def _check_int(name: str, value: object) -> None:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")


# {
#   "責務": {
#     "_center": "矩形の中心を浮動小数点で求める"
#   },
#   "処理": [
#     "x + 幅/2、y + 高さ/2 を返す"
#   ],
#   "引数": {
#     "bbox": "矩形 (x, y, 幅, 高さ)"
#   },
#   "戻り値": {
#     "tuple[float, float]": "中心座標"
#   }
# }
def _center(bbox: tuple[int, int, int, int]) -> tuple[float, float]:
    x, y, width, height = bbox
    return (x + width / 2.0, y + height / 2.0)


# {
#   "責務": {
#     "TrackState": "1フレーム時点での1つの追跡対象の状態を不変の値として保持する"
#   },
#   "フィールド": {
#     "track_id": "短期の追跡ID。tracker内で再利用しない",
#     "element_id": "最新観測の検出要素ID",
#     "element_type": "検出要素の種別",
#     "status": "tentative、stable、moving、lost、ambiguous のいずれか",
#     "bbox": "最新観測の矩形。lost のときは最後に観測した矩形で古い可能性がある",
#     "center": "EMA で平滑化した中心 (x, y)",
#     "size": "EMA で平滑化した大きさ (幅, 高さ)",
#     "velocity_px_s": "EMA で平滑化した中心の速度 (vx, vy)、px/秒",
#     "matched_frames": "連続して静止または移動を観測したフレーム数（移動があると1に戻る）",
#     "missed_frames": "連続して見失ったフレーム数",
#     "confidence": "EMA で平滑化した信頼度",
#     "frame_id": "この状態を作ったフレームID",
#     "monotonic_s": "この状態を作ったフレームの単調時刻（秒）"
#   }
# }
@dataclass(frozen=True)
class TrackState:
    track_id: int
    element_id: str
    element_type: str
    status: str
    bbox: tuple[int, int, int, int]
    center: tuple[float, float]
    size: tuple[float, float]
    velocity_px_s: tuple[float, float]
    matched_frames: int
    missed_frames: int
    confidence: float
    frame_id: int
    monotonic_s: float

    # {
    #   "責務": {
    #     "to_dict": "状態を記録用の辞書にする（Trace へ残す用途）"
    #   },
    #   "処理": [
    #     "浮動小数点は小数第3位で丸め、タプルは並びを保ったままリストにする"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "dict[str, object]": "全フィールドを含む辞書"
    #   }
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "track_id": self.track_id,
            "element_id": self.element_id,
            "element_type": self.element_type,
            "status": self.status,
            "bbox": list(self.bbox),
            "center": [round(value, 3) for value in self.center],
            "size": [round(value, 3) for value in self.size],
            "velocity_px_s": [round(value, 3) for value in self.velocity_px_s],
            "matched_frames": self.matched_frames,
            "missed_frames": self.missed_frames,
            "confidence": round(self.confidence, 3),
            "frame_id": self.frame_id,
            "monotonic_s": self.monotonic_s,
        }


# {
#   "責務": {
#     "TrackingUpdate": "1フレーム分の追跡結果と、tracker を初期化した理由を保持する"
#   },
#   "フィールド": {
#     "frame_id": "処理したフレームID",
#     "monotonic_s": "処理したフレームの単調時刻（秒）",
#     "tracks": "見失っていない track と、今回見失った track の状態（track_id 昇順）",
#     "reset_reason": "全 track を捨てた理由。捨てていなければ None"
#   }
# }
@dataclass(frozen=True)
class TrackingUpdate:
    frame_id: int
    monotonic_s: float
    tracks: tuple[TrackState, ...]
    reset_reason: str | None

    # {
    #   "責務": {
    #     "to_dict": "追跡結果を記録用の辞書にする"
    #   },
    #   "処理": [
    #     "各 TrackState を to_dict で変換して並べる"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "dict[str, object]": "frame_id、monotonic_s、reset_reason、tracks を含む辞書"
    #   }
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "frame_id": self.frame_id,
            "monotonic_s": self.monotonic_s,
            "reset_reason": self.reset_reason,
            "tracks": [track.to_dict() for track in self.tracks],
        }


# {
#   "責務": {
#     "ClickDecision": "追跡状態からクリックしてよいか、再観測が必要かの判断を不変の値として保持する"
#   },
#   "フィールド": {
#     "action": "click（クリックしてよい）または observe_more（再観測する）",
#     "reason": "判断理由",
#     "track_id": "判断の元になった track_id。track が無いときは None",
#     "point": "クリックする点 (x, y)。observe_more のときは None",
#     "bbox": "判断の元になった最新観測の矩形。track が無いときは None"
#   }
# }
@dataclass(frozen=True)
class ClickDecision:
    action: str
    reason: str
    track_id: int | None
    point: tuple[int, int] | None
    bbox: tuple[int, int, int, int] | None

    # {
    #   "責務": {
    #     "to_dict": "判断を記録用の辞書にする"
    #   },
    #   "処理": [
    #     "各フィールドをそのまま写し、タプルは並びを保って返す"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "dict[str, object]": "action、reason、track_id、point、bbox を含む辞書"
    #   }
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "reason": self.reason,
            "track_id": self.track_id,
            "point": self.point,
            "bbox": self.bbox,
        }


# {
#   "責務": {
#     "_Track": "tracker 内部で1つの追跡対象の可変状態を保持する"
#   },
#   "フィールド": {
#     "track_id": "短期の追跡ID",
#     "element_id": "最新観測の検出要素ID",
#     "element_type": "検出要素の種別",
#     "text": "最新観測の文字（無ければ None）",
#     "raw_bbox": "最新観測の矩形",
#     "center": "EMA の中心 (x, y)",
#     "size": "EMA の大きさ (幅, 高さ)",
#     "velocity": "EMA の速度 (vx, vy)、px/秒",
#     "has_velocity": "速度を一度でも計算したか",
#     "confidence": "EMA の信頼度",
#     "matched_frames": "連続して一致したフレーム数",
#     "missed_frames": "連続して見失ったフレーム数",
#     "last_frame_id": "最後に観測したフレームID",
#     "last_monotonic_s": "最後に観測した単調時刻（秒）"
#   }
# }
class _Track:
    def __init__(
        self, track_id: int, element: DetectedElement, frame_id: int, monotonic_s: float
    ) -> None:
        # {
        #   "責務": {"__init__": "検出要素から新しい追跡対象を作る（初回観測）"},
        #   "処理": ["EMA の初期値を観測値にし、速度は未計算にする"],
        #   "引数": {"track_id": "追跡ID", "element": "初回の検出要素", "frame_id": "フレームID", "monotonic_s": "単調時刻"},
        #   "戻り値": []
        # }
        self.track_id = track_id
        self.element_id = element.element_id
        self.element_type = element.element_type
        self.text = element.text
        self.raw_bbox = element.bbox
        self.center = _center(element.bbox)
        self.size = (float(element.bbox[2]), float(element.bbox[3]))
        self.velocity = (0.0, 0.0)
        self.has_velocity = False
        self.confidence = element.confidence
        self.matched_frames = 1
        self.missed_frames = 0
        self.last_frame_id = frame_id
        self.last_monotonic_s = monotonic_s

    # {
    #   "責務": {
    #     "observe": "一致した新しい観測で追跡対象の状態を更新する"
    #   },
    #   "処理": [
    #     "中心の移動量と大きさの変化が許容値を超えたら移動ありとし、一致数を1へ戻す",
    #     "速度は前回からの変化量を経過時間で割り、EMA で平滑化する",
    #     "中心・大きさ・信頼度を EMA で更新し、見失いの数を0に戻す"
    #   ],
    #   "引数": {"element": "一致した検出要素", "frame_id": "フレームID", "monotonic_s": "単調時刻（前回より大きいこと）"},
    #   "戻り値": {"bool": "移動があったときTrue"}
    # }
    def observe(
        self, element: DetectedElement, frame_id: int, monotonic_s: float
    ) -> bool:
        dt = monotonic_s - self.last_monotonic_s
        new_center = _center(element.bbox)
        raw_dx = new_center[0] - _center(self.raw_bbox)[0]
        raw_dy = new_center[1] - _center(self.raw_bbox)[1]
        moved = max(abs(raw_dx), abs(raw_dy))
        size_changed = max(
            abs(element.bbox[2] - self.raw_bbox[2]),
            abs(element.bbox[3] - self.raw_bbox[3]),
        )
        motion = moved > STILL_TOLERANCE_PX or size_changed > STILL_TOLERANCE_PX

        instant_velocity = (raw_dx / dt, raw_dy / dt)
        if self.has_velocity:
            self.velocity = (
                EMA_ALPHA * instant_velocity[0] + (1 - EMA_ALPHA) * self.velocity[0],
                EMA_ALPHA * instant_velocity[1] + (1 - EMA_ALPHA) * self.velocity[1],
            )
        else:
            self.velocity = instant_velocity
            self.has_velocity = True

        self.center = (
            EMA_ALPHA * new_center[0] + (1 - EMA_ALPHA) * self.center[0],
            EMA_ALPHA * new_center[1] + (1 - EMA_ALPHA) * self.center[1],
        )
        self.size = (
            EMA_ALPHA * element.bbox[2] + (1 - EMA_ALPHA) * self.size[0],
            EMA_ALPHA * element.bbox[3] + (1 - EMA_ALPHA) * self.size[1],
        )
        self.confidence = (
            EMA_ALPHA * element.confidence + (1 - EMA_ALPHA) * self.confidence
        )
        # 移動した観測は「まだ動いている」ので、静止の連続数を1からやり直す
        self.matched_frames = 1 if motion else self.matched_frames + 1
        self.missed_frames = 0
        self.raw_bbox = element.bbox
        self.element_id = element.element_id
        self.text = element.text
        self.last_frame_id = frame_id
        self.last_monotonic_s = monotonic_s
        return motion


# {
#   "責務": {
#     "_pair_score": "追跡対象と検出要素の一致候補のスコアと、一致の可否を求める"
#   },
#   "処理": [
#     "種別が違えば不一致。両方に文字があり食い違えば不一致",
#     "IoU が MIN_IOU 以上、または中心距離が直前の大きい辺の MAX_CENTER_RATIO 倍以内なら一致候補",
#     "スコアは IoU と中心の近さの和にする"
#   ],
#   "引数": {"track": "追跡対象の直前の状態", "element": "今回の検出要素"},
#   "戻り値": {"float | None": "一致候補ならスコア、候補でなければ None"}
# }
def _pair_score(track: _Track, element: DetectedElement) -> float | None:
    if element.element_type != track.element_type:
        return None
    if (
        track.text is not None
        and element.text is not None
        and track.text != element.text
    ):
        return None
    overlap = iou(track.raw_bbox, element.bbox)
    new_center = _center(element.bbox)
    old_center = _center(track.raw_bbox)
    distance = hypot(new_center[0] - old_center[0], new_center[1] - old_center[1])
    reference = float(max(track.raw_bbox[2], track.raw_bbox[3]))
    if overlap < MIN_IOU and distance > MAX_CENTER_RATIO * reference:
        return None
    return overlap + 0.5 * max(0.0, 1.0 - distance / reference)


# {
#   "責務": {
#     "_contested_pairs": "同じ track または同じ検出を取り合い、スコア差が AMBIGUITY_MARGIN 未満の候補を競合として集める"
#   },
#   "処理": [
#     "track ごと・検出ごとに候補をスコア順に並べる",
#     "隣り合う候補のスコア差が AMBIGUITY_MARGIN 未満なら、その2候補を競合にする",
#     "スコア順で並べた隣接比較だけで、競合する候補を全件見つける（全組の二重走査をしない）"
#   ],
#   "引数": {
#     "pairs": "(スコア, track の添字, 検出の添字) の候補列。同じ (track, 検出) は重複しない"
#   },
#   "戻り値": {
#     "set[tuple[int, int]]": "競合に関係する (track の添字, 検出の添字) の集合"
#   }
# }
def _contested_pairs(
    pairs: Sequence[tuple[float, int, int]],
) -> set[tuple[int, int]]:
    contested: set[tuple[int, int]] = set()
    for key_index in (1, 2):
        groups: dict[int, list[tuple[float, int, int]]] = {}
        for pair in pairs:
            groups.setdefault(pair[key_index], []).append(pair)
        for group in groups.values():
            group.sort()
            for (score, track_index, det_index), (
                next_score,
                next_track,
                next_det,
            ) in zip(group, group[1:]):
                if next_score - score < AMBIGUITY_MARGIN:
                    contested.add((track_index, det_index))
                    contested.add((next_track, next_det))
    return contested


# {
#   "責務": {
#     "TemporalTargetTracker": "複数フレームの検出要素を短期の track として対応付け、平滑化し、安定性を判定する"
#   },
#   "フィールド": {
#     "_tracks": "現在保持している track（見失いを含む）",
#     "_next_track_id": "次に割り当てる track_id（リセットしても戻さない）",
#     "_last_frame_id": "最後に処理したフレームID。未処理なら None",
#     "_last_monotonic_s": "最後に処理した単調時刻。未処理なら None"
#   }
# }
class TemporalTargetTracker:
    def __init__(self) -> None:
        # {
        #   "責務": {"__init__": "空の tracker を作る"},
        #   "処理": ["track を空にし、track_id の採番を1から始める"],
        #   "引数": {},
        #   "戻り値": []
        # }
        self._tracks: list[_Track] = []
        self._next_track_id = 1
        self._last_frame_id: int | None = None
        self._last_monotonic_s: float | None = None

    # {
    #   "責務": {
    #     "update": "1フレームの検出要素を既存 track へ対応付け、状態を更新する"
    #   },
    #   "処理": [
    #     "引数の型と検出要素の幾何を検査し、不正なら ValueError にする",
    #     "フレームIDか単調時刻が前回以下なら全 track を捨て、このフレームの検出から新しく始める（reset_reason を残す）",
    #     "検出要素が MAX_DETECTIONS を超えるなら全 track を捨てて検出を採用しない",
    #     "一致候補を作り、スコア順に一対一で割り当てる。競合に関係する track と検出は、残りの候補も含めて割り当てない",
    #     "一致した track を更新し、未一致の track は見失いとして数える。MAX_MISSED_FRAMES を超えたら捨てる",
    #     "未一致で曖昧でない検出は新しい track にする",
    #     "各 track の状態（ambiguous、lost、moving、stable、tentative）を決め、track_id 昇順で返す"
    #   ],
    #   "引数": {
    #     "frame_id": "フレームID（整数）",
    #     "monotonic_s": "単調時刻（秒、有限な数）",
    #     "detections": "このフレームの検出要素の列"
    #   },
    #   "戻り値": {
    #     "TrackingUpdate": "今回の track 状態と、全 track を捨てた理由"
    #   }
    # }
    def update(
        self, frame_id: int, monotonic_s: float, detections: Sequence[DetectedElement]
    ) -> TrackingUpdate:
        _check_int("frame_id", frame_id)
        if (
            isinstance(monotonic_s, bool)
            or not isinstance(monotonic_s, (int, float))
            or not isfinite(monotonic_s)
        ):
            raise ValueError("monotonic_s must be a finite number")
        if isinstance(detections, (str, bytes)) or not isinstance(detections, Sequence):
            raise ValueError("detections must be a sequence of DetectedElement")
        if not all(
            isinstance(item, DetectedElement) and valid_bbox(item.bbox)
            for item in detections
        ):
            raise ValueError("detections must contain DetectedElement with valid bbox")

        reset_reason: str | None = None
        if self._last_frame_id is not None and (
            frame_id <= self._last_frame_id or monotonic_s <= self._last_monotonic_s
        ):
            # 順序が崩れた観測は古い位置の根拠にならないため、全 track を捨てて作り直す
            self._tracks = []
            reset_reason = RESET_NON_MONOTONIC
        self._last_frame_id = frame_id
        self._last_monotonic_s = monotonic_s

        if len(detections) > MAX_DETECTIONS:
            self._tracks = []
            return TrackingUpdate(frame_id, monotonic_s, (), RESET_TOO_MANY_DETECTIONS)

        pairs: list[tuple[float, int, int]] = []
        for track_index, track in enumerate(self._tracks):
            for det_index, element in enumerate(detections):
                score = _pair_score(track, element)
                if score is not None:
                    pairs.append((score, track_index, det_index))

        # 競合: 同じ検出を別の track と取り合う、または同じ track が別の検出と取り合う候補は割り当てない。
        # 競合に関係する track と検出は、残りの候補も含めて割り当てない（状態は ambiguous を優先する）
        contested = _contested_pairs(pairs)
        ambiguous_tracks = {t for t, _ in contested}
        ambiguous_dets = {d for _, d in contested}

        assigned_tracks: dict[int, int] = {}
        used_dets: set[int] = set()
        for score, track_index, det_index in sorted(
            pairs, key=lambda p: (-p[0], p[1], p[2])
        ):
            if track_index in ambiguous_tracks or det_index in ambiguous_dets:
                continue
            if track_index in assigned_tracks or det_index in used_dets:
                continue
            assigned_tracks[track_index] = det_index
            used_dets.add(det_index)

        statuses: dict[int, str] = {}
        motions: dict[int, bool] = {}
        survivors: list[_Track] = []
        for track_index, track in enumerate(self._tracks):
            if track_index in assigned_tracks:
                element = detections[assigned_tracks[track_index]]
                motions[track.track_id] = track.observe(element, frame_id, monotonic_s)
                survivors.append(track)
            elif track_index in ambiguous_tracks:
                track.missed_frames += 1
                track.matched_frames = 0
                statuses[track.track_id] = STATUS_AMBIGUOUS
                if track.missed_frames <= MAX_MISSED_FRAMES:
                    survivors.append(track)
            else:
                track.missed_frames += 1
                track.matched_frames = 0
                if track.missed_frames <= MAX_MISSED_FRAMES:
                    survivors.append(track)

        for det_index, element in enumerate(detections):
            if det_index in used_dets or det_index in ambiguous_dets:
                continue
            survivors.append(
                _Track(self._next_track_id, element, frame_id, monotonic_s)
            )
            self._next_track_id += 1

        self._tracks = sorted(survivors, key=lambda t: t.track_id)
        states = []
        for track in self._tracks:
            status = statuses.get(track.track_id)
            if status is None:
                if track.missed_frames > 0:
                    status = STATUS_LOST
                elif motions.get(track.track_id, False):
                    status = STATUS_MOVING
                elif track.matched_frames >= MIN_STABLE_MATCHES:
                    status = STATUS_STABLE
                else:
                    status = STATUS_TENTATIVE
            states.append(
                TrackState(
                    track_id=track.track_id,
                    element_id=track.element_id,
                    element_type=track.element_type,
                    status=status,
                    bbox=track.raw_bbox,
                    center=track.center,
                    size=track.size,
                    velocity_px_s=track.velocity,
                    matched_frames=track.matched_frames,
                    missed_frames=track.missed_frames,
                    confidence=track.confidence,
                    frame_id=track.last_frame_id,
                    monotonic_s=track.last_monotonic_s,
                )
            )
        return TrackingUpdate(frame_id, monotonic_s, tuple(states), reset_reason)


# {
#   "責務": {
#     "decide_click": "追跡状態からクリックしてよいか、再観測すべきかを決める（副作用なし）"
#   },
#   "処理": [
#     "track が無い、曖昧、見失い、移動中、未確定の場合は observe_more にする",
#     "信頼度が MIN_CLICK_CONFIDENCE 未満なら observe_more にする",
#     "平滑化した中心と最新の中心の差が STILL_TOLERANCE_PX を超える（まだ落ち着いていない）なら observe_more にする",
#     "上記を全て満たす stable だけ、平滑化した中心を四捨五入し、最新の矩形の内側に収めた点で click にする"
#   ],
#   "引数": {
#     "state": "判断する track の状態。track が無いときは None"
#   },
#   "戻り値": {
#     "ClickDecision": "クリックしてよいか、再観測が必要かの判断"
#   }
# }
def decide_click(state: TrackState | None) -> ClickDecision:
    if state is None:
        return ClickDecision(ACTION_OBSERVE, REASON_NO_TRACK, None, None, None)
    if state.status == STATUS_AMBIGUOUS:
        return _observe(state, REASON_AMBIGUOUS)
    if state.status == STATUS_LOST:
        return _observe(state, REASON_LOST)
    if state.status == STATUS_MOVING:
        return _observe(state, REASON_MOVING)
    if state.status != STATUS_STABLE:
        return _observe(state, REASON_UNCONFIRMED)
    if state.confidence < MIN_CLICK_CONFIDENCE:
        return _observe(state, REASON_LOW_CONFIDENCE)
    raw_center = _center(state.bbox)
    if (
        max(abs(state.center[0] - raw_center[0]), abs(state.center[1] - raw_center[1]))
        > STILL_TOLERANCE_PX
    ):
        return _observe(state, REASON_SETTLING)
    # 丸めた点が最新の矩形の外に出ないよう、x は [x, x+幅-1]、y は [y, y+高さ-1] に収める
    x, y, width, height = state.bbox
    point = (
        min(max(round(state.center[0]), x), x + width - 1),
        min(max(round(state.center[1]), y), y + height - 1),
    )
    return ClickDecision(ACTION_CLICK, REASON_STABLE, state.track_id, point, state.bbox)


# {
#   "責務": {
#     "_observe": "再観測が必要な判断を、track の情報つきで作る"
#   },
#   "処理": [
#     "action を observe_more にし、点は持たせない"
#   ],
#   "引数": {
#     "state": "判断の元になった track 状態",
#     "reason": "再観測の理由"
#   },
#   "戻り値": {
#     "ClickDecision": "observe_more の判断"
#   }
# }
def _observe(state: TrackState, reason: str) -> ClickDecision:
    return ClickDecision(ACTION_OBSERVE, reason, state.track_id, None, state.bbox)
