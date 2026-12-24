import random
from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil

from ai_game_player.candidate_identity import valid_bbox
from ai_game_player.models import ActionCandidate

# 矩形は (x, y, 幅, 高さ) の整数4個で表す。
Rect = tuple[int, int, int, int]

# 領域の縁からこの距離（px）より内側だけを操作点の候補にする。
DEFAULT_MARGIN_PX = 3
# 内側矩形を横・縦それぞれ最大この個数の格子で標本化する。
MAX_SAMPLES_PER_AXIS = 33
# 除外矩形の上限。超えたら安全側に倒して blocked にする。
MAX_EXCLUSIONS = 64

STATUS_RESOLVED = "resolved"
STATUS_LEGACY_XY = "legacy_xy"
STATUS_BLOCKED = "blocked"

REASON_OK = "ok"
REASON_LEGACY_XY = "legacy_xy"
REASON_NO_TARGET = "no_target"
REASON_INVALID_REGION = "invalid_region"
REASON_INVALID_EXCLUSION = "invalid_exclusion"
REASON_REGION_TOO_SMALL = "region_too_small"
REASON_OUTSIDE_CLIENT_AREA = "outside_client_area"
REASON_TOO_MANY_EXCLUSIONS = "too_many_exclusions"
REASON_NO_SAFE_POINT = "no_safe_point"


# {
#   "責務": {
#     "ClickPointResolution": "操作点の解決結果を不変の値として保持する"
#   },
#   "フィールド": {
#     "status": "resolved、legacy_xy、blocked のいずれか",
#     "reason": "判定理由。成功時は ok、互換経路は legacy_xy",
#     "point": "操作点 (x, y)。blocked のときは None",
#     "region": "入力の領域 bbox。互換経路と no_target のときは None",
#     "inner": "縁を除いた内側矩形。求められなかったときは None",
#     "seed": "再現に使った乱数の種",
#     "margin_px": "縁から避けた距離"
#   }
# }
@dataclass(frozen=True)
class ClickPointResolution:
    status: str
    reason: str
    point: tuple[int, int] | None
    region: Rect | None
    inner: Rect | None
    seed: int
    margin_px: int

    # {
    #   "責務": {
    #     "to_dict": "解決結果を記録用の辞書にする"
    #   },
    #   "処理": [
    #     "各フィールドをそのまま写し、タプルは並びを保って返す"
    #   ],
    #   "引数": {},
    #   "戻り値": {
    #     "dict[str, object]": "status、reason、point、region、inner、seed、margin_px を含む辞書"
    #   }
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "reason": self.reason,
            "point": self.point,
            "region": self.region,
            "inner": self.inner,
            "seed": self.seed,
            "margin_px": self.margin_px,
        }


# {
#   "責務": {
#     "resolve_click_point": "領域 bbox と除外矩形から、領域の内側の安全な一点を seed で決める"
#   },
#   "処理": [
#     "引数の型を検査する。seed と margin_px の型・負の値は ValueError にする",
#     "bbox が不正、除外が上限超過・不正、領域が狭すぎる、client_area の外へはみ出す場合は blocked を返す",
#     "縁を margin_px 除いた内側矩形を求める",
#     "seed から内側の anchor を1点選び、格子点と合わせて anchor からの距離順に並べる",
#     "除外矩形を margin_px 広げたものに入らない最初の点を選ぶ",
#     "返す前に点が内側矩形と client_area の内側にあることを再確認し、外れていれば blocked にする"
#   ],
#   "引数": {
#     "bbox": "領域 (x, y, 幅, 高さ)。幅と高さは正の整数",
#     "seed": "乱数の種（整数）。同じ入力と seed からは同じ点になる",
#     "margin_px": "縁から避ける距離（0以上の整数）",
#     "exclusions": "避ける矩形の列（重なりや不確かな縁）",
#     "client_area": "省略可。指定時は bbox 全体がこの内側になければならない"
#   },
#   "戻り値": {
#     "ClickPointResolution": "status が resolved なら点を持つ。失敗時は blocked と理由を持つ"
#   }
# }
def resolve_click_point(
    bbox: Rect,
    *,
    seed: int,
    margin_px: int = DEFAULT_MARGIN_PX,
    exclusions: Sequence[Rect] = (),
    client_area: Rect | None = None,
) -> ClickPointResolution:
    _check_int("seed", seed)
    _check_int("margin_px", margin_px)
    if margin_px < 0:
        raise ValueError("margin_px must be non-negative")
    if isinstance(exclusions, (str, bytes)) or not isinstance(exclusions, Sequence):
        raise ValueError("exclusions must be a sequence of bboxes")
    if not _is_rect(bbox):
        return _blocked(REASON_INVALID_REGION, seed, margin_px)
    if client_area is not None and not _is_rect(client_area):
        raise ValueError("client_area must be (x, y, width, height)")
    if client_area is not None and not _rect_contains(client_area, bbox):
        return _blocked(REASON_OUTSIDE_CLIENT_AREA, seed, margin_px, region=bbox)
    if len(exclusions) > MAX_EXCLUSIONS:
        return _blocked(REASON_TOO_MANY_EXCLUSIONS, seed, margin_px, region=bbox)
    if not all(_is_rect(item) for item in exclusions):
        return _blocked(REASON_INVALID_EXCLUSION, seed, margin_px, region=bbox)

    x, y, width, height = bbox
    left, top = x + margin_px, y + margin_px
    right, bottom = x + width - margin_px, y + height - margin_px
    if right <= left or bottom <= top:
        return _blocked(REASON_REGION_TOO_SMALL, seed, margin_px, region=bbox)
    inner = (left, top, right - left, bottom - top)

    # 除外矩形は margin_px だけ広げ、縁の近くの点も避ける。[l, r) と [t, b) の半開区間で持つ。
    expanded = [
        (ex - margin_px, ey - margin_px, ex + ew + margin_px, ey + eh + margin_px)
        for ex, ey, ew, eh in exclusions
    ]

    anchor_rng = random.Random(seed)
    anchor = (anchor_rng.randrange(left, right), anchor_rng.randrange(top, bottom))
    grid = {
        (px, py)
        for px in _axis_samples(left, right)
        for py in _axis_samples(top, bottom)
    }
    grid.add(anchor)
    ordered = sorted(
        grid,
        key=lambda p: ((p[0] - anchor[0]) ** 2 + (p[1] - anchor[1]) ** 2, p[1], p[0]),
    )
    for point in ordered:
        if _point_excluded(point, expanded):
            continue
        if not _point_in_rect(point, inner):
            break
        if client_area is not None and not _point_in_rect(point, client_area):
            break
        return ClickPointResolution(
            STATUS_RESOLVED, REASON_OK, point, bbox, inner, seed, margin_px
        )
    return _blocked(REASON_NO_SAFE_POINT, seed, margin_px, region=bbox, inner=inner)


# {
#   "責務": {
#     "resolve_candidate_click": "操作候補から操作点を決める。bbox を持つ候補は領域から解決し、bbox の無い候補は既存の x/y を互換として返す"
#   },
#   "処理": [
#     "bbox があれば resolve_click_point へ委譲する",
#     "bbox が無く x/y があれば legacy_xy として、client_area の内側なら点をそのまま返す",
#     "どちらも無ければ no_target の blocked を返す"
#   ],
#   "引数": {
#     "candidate": "操作候補",
#     "seed": "乱数の種（整数）",
#     "margin_px": "縁から避ける距離（0以上の整数）",
#     "exclusions": "避ける矩形の列",
#     "client_area": "省略可。指定時は点と領域がこの内側になければならない"
#   },
#   "戻り値": {
#     "ClickPointResolution": "操作点の解決結果"
#   }
# }
def resolve_candidate_click(
    candidate: ActionCandidate,
    *,
    seed: int,
    margin_px: int = DEFAULT_MARGIN_PX,
    exclusions: Sequence[Rect] = (),
    client_area: Rect | None = None,
) -> ClickPointResolution:
    if not isinstance(candidate, ActionCandidate):
        raise ValueError("candidate must be an ActionCandidate")
    if candidate.bbox is not None:
        return resolve_click_point(
            candidate.bbox,
            seed=seed,
            margin_px=margin_px,
            exclusions=exclusions,
            client_area=client_area,
        )
    if candidate.x is None or candidate.y is None:
        return _blocked(REASON_NO_TARGET, seed, margin_px)
    point = (candidate.x, candidate.y)
    if client_area is not None and not _point_in_rect(point, client_area):
        return _blocked(REASON_OUTSIDE_CLIENT_AREA, seed, margin_px)
    return ClickPointResolution(
        STATUS_LEGACY_XY, REASON_LEGACY_XY, point, None, None, seed, margin_px
    )


# {
#   "責務": {
#     "_blocked": "安全に決められなかった結果を作る"
#   },
#   "処理": [
#     "点を持たない blocked の結果を組み立てる"
#   ],
#   "引数": {
#     "reason": "判定理由",
#     "seed": "乱数の種",
#     "margin_px": "縁から避ける距離",
#     "region": "入力の領域。無ければ None",
#     "inner": "内側矩形。無ければ None"
#   },
#   "戻り値": {
#     "ClickPointResolution": "status が blocked で point が None の結果"
#   }
# }
def _blocked(
    reason: str,
    seed: int,
    margin_px: int,
    region: Rect | None = None,
    inner: Rect | None = None,
) -> ClickPointResolution:
    return ClickPointResolution(
        STATUS_BLOCKED, reason, None, region, inner, seed, margin_px
    )


# {
#   "責務": {
#     "_check_int": "整数であることを検査し、bool は整数として扱わない"
#   },
#   "処理": [
#     "型が int で bool でなければ ValueError にする"
#   ],
#   "引数": {
#     "name": "検査する引数の名前",
#     "value": "検査する値"
#   },
#   "戻り値": []
# }
def _check_int(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int")


# {
#   "責務": {
#     "_is_rect": "値が (x, y, 幅, 高さ) の正の整数矩形かを判定する"
#   },
#   "処理": [
#     "tuple かつ valid_bbox が真なら True を返す"
#   ],
#   "引数": {
#     "value": "検査する値"
#   },
#   "戻り値": {
#     "bool": "正しい矩形なら True"
#   }
# }
def _is_rect(value: object) -> bool:
    return isinstance(value, tuple) and valid_bbox(value)


# {
#   "責務": {
#     "_rect_contains": "内側の矩形が外側の矩形の中に完全に入るかを判定する"
#   },
#   "処理": [
#     "内側の四辺が外側の四辺の範囲に収まるかを比べる"
#   ],
#   "引数": {
#     "outer": "外側の矩形",
#     "inner": "内側の矩形"
#   },
#   "戻り値": {
#     "bool": "完全に入るなら True"
#   }
# }
def _rect_contains(outer: Rect, inner: Rect) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return ix >= ox and iy >= oy and ix + iw <= ox + ow and iy + ih <= oy + oh


# {
#   "責務": {
#     "_point_in_rect": "点が矩形の内側にあるかを判定する"
#   },
#   "処理": [
#     "左上を含み右下を含まない半開区間で判定する"
#   ],
#   "引数": {
#     "point": "点 (x, y)",
#     "rect": "矩形 (x, y, 幅, 高さ)"
#   },
#   "戻り値": {
#     "bool": "内側にあれば True"
#   }
# }
def _point_in_rect(point: tuple[int, int], rect: Rect) -> bool:
    px, py = point
    x, y, width, height = rect
    return x <= px < x + width and y <= py < y + height


# {
#   "責務": {
#     "_point_excluded": "点がいずれかの除外区間に入るかを判定する"
#   },
#   "処理": [
#     "各除外区間 (左, 上, 右, 下) の半開区間に点が入るか調べる"
#   ],
#   "引数": {
#     "point": "点 (x, y)",
#     "expanded": "margin_px を広げた除外区間の列"
#   },
#   "戻り値": {
#     "bool": "いずれかに入れば True"
#   }
# }
def _point_excluded(
    point: tuple[int, int], expanded: Sequence[tuple[int, int, int, int]]
) -> bool:
    px, py = point
    return any(
        left <= px < right and top <= py < bottom
        for left, top, right, bottom in expanded
    )


# {
#   "責務": {
#     "_axis_samples": "1軸の半開区間を、上限つきの格子点へ標本化する"
#   },
#   "処理": [
#     "区間の長さを MAX_SAMPLES_PER_AXIS で割った刻み幅で並べる",
#     "終端の一つ手前の点も必ず加え、端の近くを試せるようにする"
#   ],
#   "引数": {
#     "low": "区間の開始（含む）",
#     "high": "区間の終端（含まない）"
#   },
#   "戻り値": {
#     "list[int]": "昇順の標本点"
#   }
# }
def _axis_samples(low: int, high: int) -> list[int]:
    step = max(1, ceil((high - low) / MAX_SAMPLES_PER_AXIS))
    values = set(range(low, high, step))
    values.add(high - 1)
    return sorted(values)
