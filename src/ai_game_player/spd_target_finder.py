"""画面の画素から、覚えた対象（ボタンなど）の位置を見つける。テンプレートは利用者の画面から実行時に切り出す（素材の画像はリポジトリへ置かない）。

標準ライブラリだけで動く。輝度の正規化相互相関（NCC）を使い、縮小した画面で粗く探してから原寸で精密化する。
"""

import base64
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from itertools import repeat
from operator import add, mul
from pathlib import Path

from ai_game_player.atomic_json import stage_json_write
from ai_game_player.bounded_file import read_regular_file
from ai_game_player.spd_hud_glyphs import Pixels

DEFAULT_THRESHOLD = 0.85
DEFAULT_SCALES = (0.8, 0.9, 1.0, 1.1, 1.25)
MIN_SCALE = 0.5
MAX_SCALE = 2.0
MAX_SCALE_COUNT = 9
MIN_TEMPLATE_SIDE = 24
MAX_SCREEN_SIDE = 4096
MAX_CANDIDATES = 16
MAX_TEMPLATE_FILE_BYTES = 16_777_216
MAX_TEMPLATES = 64
_FILE_FORMAT = "spd_target_templates"
_FILE_VERSION = 1
# 粗い探索で精密化へ残す件数。似た模様が多くても本物が落ちないよう、返す上限より多くする
_COARSE_CANDIDATES = 64
# 輝度の標準偏差がこれ未満の切り出しは、模様が無いとみなす
_MIN_STDDEV = 6.0
_COARSE_MIN_STDDEV = 4.0
_COARSE_THRESHOLD = 0.45
_COARSE_POINTS = 48
# 標本点を区画内でずらす量（黄金比）。等間隔だと周期的な模様で数画素のずれを区別できない
_JITTER = 0.6180339887
_REFINE_SIDE = 16
_VERIFY_SIDE = 48


# {
#   "責務": {"SpdTargetFailureKind": "対象の学習と探索の失敗の種類を区別する"},
#   "フィールド": {"値": "不正な画面・画面外・大きさ不正・模様なし・不正な名前・不正な設定・ファイル操作の失敗・不正な保存ファイル・保存の上限超過"}
# }
class SpdTargetFailureKind(str, Enum):
    INVALID_IMAGE = "invalid_image"
    OUT_OF_BOUNDS = "out_of_bounds"
    INVALID_SIZE = "invalid_size"
    FLAT_TEMPLATE = "flat_template"
    INVALID_NAME = "invalid_name"
    INVALID_CONFIG = "invalid_config"
    FILE_ERROR = "file_error"
    INVALID_FILE = "invalid_file"
    LIMIT_EXCEEDED = "limit_exceeded"


# {
#   "責務": {"SpdTargetFailure": "対象の学習と探索の型つきの失敗を表す"},
#   "フィールド": {"kind": "失敗の種類", "detail": "補足の説明"}
# }
class SpdTargetFailure(Exception):
    # {
    #   "責務": {"__init__": "種類と説明を保持する"},
    #   "処理": ["例外の文面を作り、種類と説明を保持する"],
    #   "引数": {"kind": "失敗の種類", "detail": "補足の説明"},
    #   "戻り値": []
    # }
    def __init__(self, kind: SpdTargetFailureKind, detail: str) -> None:
        super().__init__(f"{kind.value}: {detail}")
        self.kind = kind
        self.detail = detail


# {
#   "責務": {"SpdTargetCandidate": "見つけた対象の候補1件を表す"},
#   "フィールド": {"center_x": "中心のx", "center_y": "中心のy", "width": "幅", "height": "高さ", "confidence": "確信度（正規化相互相関。最大1.0）"}
# }
@dataclass(frozen=True)
class SpdTargetCandidate:
    center_x: int
    center_y: int
    width: int
    height: int
    confidence: float


# {
#   "責務": {"_Gray": "輝度の画像を1次元の列で持つ"},
#   "フィールド": {"values": "行順に並べた輝度", "width": "幅", "height": "高さ"}
# }
@dataclass(frozen=True)
class _Gray:
    values: list[int]
    width: int
    height: int


# {
#   "責務": {"_to_gray": "画素の行列を輝度の画像へ変換し、形の不正は型つきの失敗にする"},
#   "処理": ["行数と幅の範囲を確かめる", "行ごとに幅が揃うことを確かめる", "RGBから整数の輝度を計算する"],
#   "引数": {"pixels": "行→(R,G,B)の行列"},
#   "戻り値": {"gray": "輝度の画像"}
# }
def _to_gray(pixels: Pixels) -> _Gray:
    try:
        height = len(pixels)
        width = len(pixels[0]) if height else 0
        if not 0 < width <= MAX_SCREEN_SIDE or not 0 < height <= MAX_SCREEN_SIDE:
            raise SpdTargetFailure(
                SpdTargetFailureKind.INVALID_IMAGE,
                f"画面の大きさが不正です: {width}×{height}",
            )
        values: list[int] = []
        for y in range(height):
            row = pixels[y]
            if len(row) != width:
                raise SpdTargetFailure(
                    SpdTargetFailureKind.INVALID_IMAGE, f"行の幅が揃いません: {y}行目"
                )
            values.extend([(r * 77 + g * 150 + b * 29) >> 8 for r, g, b in row])
    except (TypeError, ValueError, IndexError) as error:
        raise SpdTargetFailure(
            SpdTargetFailureKind.INVALID_IMAGE,
            f"画素の形が不正です: {type(error).__name__}",
        ) from error
    return _Gray(values, width, height)


# {
#   "責務": {"_stddev": "輝度の列の標準偏差を返す"},
#   "処理": ["平均との差の二乗平均の平方根を計算する"],
#   "引数": {"values": "輝度の列"},
#   "戻り値": {"stddev": "標準偏差"}
# }
def _stddev(values: list[int]) -> float:
    n = len(values)
    total = sum(values)
    return math.sqrt(max(0, n * sum(map(mul, values, values)) - total * total)) / n


# {
#   "責務": {"_check_name": "対象名が空でない文字列であることを確かめる"},
#   "処理": ["型と、空白を除いた長さを確かめる"],
#   "引数": {"name": "対象名"},
#   "戻り値": [],
#   "エラー": {"SpdTargetFailure": "invalid_name"}
# }
def _check_name(name: object) -> None:
    if not isinstance(name, str) or not name.strip():
        raise SpdTargetFailure(SpdTargetFailureKind.INVALID_NAME, "対象名が空です")


# {
#   "責務": {"_check_size": "テンプレートの幅と高さが許す範囲の整数であることを確かめる"},
#   "処理": ["整数（真偽値を除く）で、下限以上・画面の辺の上限以下かを確かめる"],
#   "引数": {"width": "幅", "height": "高さ"},
#   "戻り値": [],
#   "エラー": {"SpdTargetFailure": "invalid_size"}
# }
def _check_size(width: object, height: object) -> None:
    if not all(
        type(v) is int and MIN_TEMPLATE_SIDE <= v <= MAX_SCREEN_SIDE
        for v in (width, height)
    ):
        raise SpdTargetFailure(
            SpdTargetFailureKind.INVALID_SIZE, f"大きさが不正です: {width}×{height}"
        )


# {
#   "責務": {"_check_pattern": "模様の無いテンプレートを拒否する"},
#   "処理": ["輝度の標準偏差を下限と比べる"],
#   "引数": {"values": "テンプレートの輝度"},
#   "戻り値": [],
#   "エラー": {"SpdTargetFailure": "flat_template"}
# }
def _check_pattern(values: list[int]) -> None:
    if _stddev(values) < _MIN_STDDEV:
        raise SpdTargetFailure(
            SpdTargetFailureKind.FLAT_TEMPLATE, "模様が無く、どこにでも一致します"
        )


# {
#   "責務": {"_unique_object": "JSONの同じ項目名の重複を拒否して辞書にする"},
#   "処理": ["辞書にした件数が組の数と同じかを確かめる"],
#   "引数": {"pairs": "(項目名, 値)の一覧"},
#   "戻り値": {"result": "辞書"},
#   "エラー": {"ValueError": "項目名が重複"}
# }
def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


# {
#   "責務": {"_parse_templates": "保存ファイルの中身を検査し、全件が正しい時だけテンプレートの表にする"},
#   "処理": ["JSONを読み、形式・版・項目を確かめる", "件数を確かめる", "各件の名前・大きさ・データ長・模様を確かめる"],
#   "引数": {"payload": "ファイルのbytes"},
#   "戻り値": {"templates": "対象名→輝度のテンプレート"},
#   "エラー": {"SpdTargetFailure": "invalid_file・invalid_name・invalid_size・flat_template"}
# }
def _parse_templates(payload: bytes) -> dict[str, _Gray]:
    try:
        data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
        if (
            set(data) != {"format", "version", "templates"}
            or data["format"] != _FILE_FORMAT
            or type(data["version"]) is not int
            or data["version"] != _FILE_VERSION
            or not isinstance(data["templates"], dict)
            or len(data["templates"]) > MAX_TEMPLATES
        ):
            raise ValueError("unexpected format, version or template count")
        templates: dict[str, _Gray] = {}
        for name, entry in data["templates"].items():
            if set(entry) != {"width", "height", "gray_base64"}:
                raise ValueError("unexpected template fields")
            width, height = entry["width"], entry["height"]
            _check_name(name)
            _check_size(width, height)
            values = list(base64.b64decode(entry["gray_base64"], validate=True))
            if len(values) != width * height:
                raise ValueError("data length does not match size")
            _check_pattern(values)
            templates[name] = _Gray(values, width, height)
    except (TypeError, ValueError, RecursionError) as error:
        raise SpdTargetFailure(
            SpdTargetFailureKind.INVALID_FILE,
            f"保存ファイルが不正です: {type(error).__name__}",
        ) from error
    return templates


# {
#   "責務": {"_resize": "テンプレートを指定の倍率へ双線形補間で拡大・縮小する"},
#   "処理": ["出力の各画素に対応する元の座標を求める", "周囲4画素を重みつきで混ぜる"],
#   "引数": {"source": "元の輝度の画像", "scale": "倍率"},
#   "戻り値": {"gray": "変換後の輝度の画像"}
# }
def _resize(source: _Gray, scale: float) -> _Gray:
    if scale == 1.0:
        return source
    width = round(source.width * scale)
    height = round(source.height * scale)

    # {
    #   "責務": {"axis": "1軸分の参照先と混ぜる割合を作る"},
    #   "処理": ["出力の位置を元の座標へ戻し、端で丸める"],
    #   "引数": {"size": "出力の長さ", "limit": "元の長さ"},
    #   "戻り値": {"result": "(手前, 奥, 割合)の一覧"}
    # }
    def axis(size: int, limit: int) -> list[tuple[int, int, float]]:
        result = []
        for i in range(size):
            pos = min(max((i + 0.5) / scale - 0.5, 0.0), limit - 1.0)
            low = int(pos)
            result.append((low, min(low + 1, limit - 1), pos - low))
        return result

    columns = axis(width, source.width)
    values: list[int] = []
    for y0, y1, fy in axis(height, source.height):
        top = source.values[y0 * source.width : (y0 + 1) * source.width]
        bottom = source.values[y1 * source.width : (y1 + 1) * source.width]
        for x0, x1, fx in columns:
            upper = top[x0] + (top[x1] - top[x0]) * fx
            lower = bottom[x0] + (bottom[x1] - bottom[x0]) * fx
            values.append(round(upper + (lower - upper) * fy))
    return _Gray(values, width, height)


# {
#   "責務": {"_downsample": "k×kの区画ごとの輝度の和で、画像を縮小する"},
#   "処理": ["左上の位置をずらした範囲から、区画の和を行ごとに計算する"],
#   "引数": {"source": "輝度の画像", "k": "区画の辺", "left": "開始x", "top": "開始y", "width": "出力の幅", "height": "出力の高さ"},
#   "戻り値": {"rows": "出力の行の一覧"}
# }
def _downsample(
    source: _Gray, k: int, left: int, top: int, width: int, height: int
) -> list[list[int]]:
    rows = []
    for j in range(height):
        acc = [0] * width
        for dy in range(k):
            start = (top + j * k + dy) * source.width + left
            for dx in range(k):
                acc = list(
                    map(add, acc, source.values[start + dx : start + width * k : k])
                )
        rows.append(acc)
    return rows


# {
#   "責務": {"_grid": "テンプレート内に、区画ごとに1点ずつ、決定論的にずらした標本点を置く"},
#   "処理": ["縦横それぞれを区切り、黄金比の列で区画内の位置を決める"],
#   "引数": {"width": "幅", "height": "高さ", "nx": "横の点数の上限", "ny": "縦の点数の上限"},
#   "戻り値": {"points": "(x, y)の一覧"}
# }
def _grid(width: int, height: int, nx: int, ny: int) -> list[tuple[int, int]]:
    nx = min(nx, width)
    ny = min(ny, height)
    points = []
    for j in range(ny):
        for i in range(nx):
            index = j * nx + i + 1
            x = int((i + index * _JITTER % 1.0) * width / nx)
            y = int((j + index * _JITTER * _JITTER % 1.0) * height / ny)
            points.append((x, y))
    return points


# {
#   "責務": {"_cover_variance": "模様があるのに標本の輝度がすべて同じ時は、輝度の違う点を標本へ足す"},
#   "処理": ["標本の輝度が1種類かを確かめる", "標本と違う輝度の画素を、上限の数まで等間隔に選んで足す"],
#   "引数": {"values": "行順の輝度", "width": "画像の幅", "points": "標本点の(x, y)", "limit": "足す点数の上限"},
#   "戻り値": {"points": "(x, y)の一覧。足す必要がなければ元のまま"}
# }
def _cover_variance(
    values: list[int], width: int, points: list[tuple[int, int]], limit: int
) -> list[tuple[int, int]]:
    sampled = {values[y * width + x] for x, y in points}
    if len(sampled) > 1:
        return points
    others = [i for i, value in enumerate(values) if value not in sampled]
    step = max(1, math.ceil(len(others) / limit))
    return points + [(i % width, i // width) for i in others[::step]]


# {
#   "責務": {"_zero_mean": "標本の輝度から、平均0の整数の重みを作る"},
#   "処理": ["各値を点数倍して合計を引く"],
#   "引数": {"values": "標本の輝度"},
#   "戻り値": {"weights": "重みと、重みの二乗和"}
# }
def _zero_mean(values: list[int]) -> tuple[list[int], int]:
    n = len(values)
    total = sum(values)
    weights = [n * value - total for value in values]
    return weights, sum(map(mul, weights, weights))


# {
#   "責務": {"_Matcher": "原寸の画面の任意の位置で、標本点のNCCを計算する"},
#   "フィールド": {"_screen": "画面の輝度", "_offsets": "標本点の相対位置", "_weights": "平均0の重み", "_norm": "重みの二乗和", "width": "テンプレートの幅", "height": "テンプレートの高さ"}
# }
class _Matcher:
    # {
    #   "責務": {"__init__": "テンプレートの標本点と重みを用意する"},
    #   "処理": ["格子の標本点を置き、模様を拾えない時は点を足す", "平均0の重みを作る"],
    #   "引数": {"screen": "画面の輝度", "template": "倍率を適用したテンプレート", "side": "縦横の点数の上限"},
    #   "戻り値": []
    # }
    def __init__(self, screen: _Gray, template: _Gray, side: int) -> None:
        points = _cover_variance(
            template.values,
            template.width,
            _grid(template.width, template.height, side, side),
            side * side,
        )
        self._screen = screen
        self._offsets = [y * screen.width + x for x, y in points]
        self._weights, self._norm = _zero_mean(
            [template.values[y * template.width + x] for x, y in points]
        )
        self.width = template.width
        self.height = template.height

    # {
    #   "責務": {"best": "中心の位置の周囲で、最も一致する左上の位置と確信度を返す"},
    #   "処理": ["画面内に収まる範囲の全位置でNCCを計算する", "最大の位置を選ぶ"],
    #   "引数": {"x": "中心のx", "y": "中心のy", "radius": "探す半径"},
    #   "戻り値": {"result": "(確信度, x, y)"}
    # }
    def best(self, x: int, y: int, radius: int) -> tuple[float, int, int]:
        screen = self._screen
        max_x = screen.width - self.width
        max_y = screen.height - self.height
        x = min(max(x, 0), max_x)
        y = min(max(y, 0), max_y)
        n = len(self._offsets)
        found = (-1.0, x, y)
        for py in range(max(0, y - radius), min(max_y, y + radius) + 1):
            for px in range(max(0, x - radius), min(max_x, x + radius) + 1):
                base = py * screen.width + px
                values = list(
                    map(screen.values.__getitem__, map(base.__add__, self._offsets))
                )
                total = sum(values)
                variance = n * sum(map(mul, values, values)) - total * total
                if variance <= 0 or self._norm <= 0:
                    continue
                score = sum(map(mul, self._weights, values)) / math.sqrt(
                    self._norm * variance / n
                )
                if score > found[0]:
                    found = (score, px, py)
        return found


# {
#   "責務": {"_coarse_factor": "模様が残る範囲で、粗い探索の縮小率を選ぶ"},
#   "処理": ["大きさから上限を決める", "縮小後の模様が消えるなら小さい縮小率にする"],
#   "引数": {"template": "倍率を適用したテンプレート"},
#   "戻り値": {"k": "縮小の区画の辺"}
# }
def _coarse_factor(template: _Gray) -> int:
    k = max(2, min(6, min(template.width, template.height) // 6))
    while k > 1:
        width = (template.width - k // 2) // k
        height = (template.height - k // 2) // k
        if width >= 4 and height >= 4:
            cells = [
                v for row in _downsample(template, k, 0, 0, width, height) for v in row
            ]
            if _stddev(cells) / (k * k) >= _COARSE_MIN_STDDEV:
                break
        k -= 1
    return k


# {
#   "責務": {"_coarse_search": "縮小した画面を全域探索し、精密化の対象になる位置を返す"},
#   "処理": ["区画の位相をずらしたテンプレートを作る", "標本が模様を拾えない位相があれば点を足す", "標本点ごとに行単位で相関の和を積む", "閾値以上を高い順に取り、近い位置をまとめ、_COARSE_CANDIDATES件まで残す"],
#   "引数": {"rows": "縮小した画面の行", "template": "倍率を適用したテンプレート", "k": "縮小の区画の辺", "threshold": "利用者の確信度の下限"},
#   "戻り値": {"peaks": "原寸の左上の(x, y)の一覧"}
# }
def _coarse_search(
    rows: list[list[int]], template: _Gray, k: int, threshold: float
) -> list[tuple[int, int]]:
    half = k // 2
    width = (template.width - half) // k
    height = (template.height - half) // k
    screen_height = len(rows)
    screen_width = len(rows[0]) if rows else 0
    if width < 1 or height < 1 or width > screen_width or height > screen_height:
        return []
    nx = min(width, max(4, round(math.sqrt(_COARSE_POINTS * width / height))))
    points = _grid(width, height, nx, max(4, _COARSE_POINTS // nx))
    # 位相ごとの重み。標本点の位置は共通なので、画面側の和は1回の計算で足りる
    shifted = []
    for top in sorted({0, half}):
        for left in sorted({0, half}):
            cells = [
                v
                for row in _downsample(template, k, left, top, width, height)
                for v in row
            ]
            shifted.append((left, top, cells))
            points = _cover_variance(cells, width, points, _COARSE_POINTS)
    n = len(points)
    phases = []
    for left, top, cells in shifted:
        weights, norm = _zero_mean([cells[y * width + x] for x, y in points])
        if norm > 0:
            phases.append((left, top, weights, norm))
    squares = [list(map(mul, row, row)) for row in rows]
    columns = screen_width - width + 1
    scored: list[tuple[float, int, int, int, int]] = []
    for cy in range(screen_height - height + 1):
        total = [0] * columns
        square = [0] * columns
        numerators = [[0] * columns for _ in phases]
        for index, (dx, dy) in enumerate(points):
            segment = rows[cy + dy][dx : dx + columns]
            total = list(map(add, total, segment))
            square = list(map(add, square, squares[cy + dy][dx : dx + columns]))
            for p, (_, _, weights, _) in enumerate(phases):
                numerators[p] = list(
                    map(add, numerators[p], map(mul, repeat(weights[index]), segment))
                )
        inverse = [
            1.0 / math.sqrt(v / n) if v > 0 else 0.0
            for v in (n * s2 - s * s for s, s2 in zip(total, square))
        ]
        for p, (left, top, _, norm) in enumerate(phases):
            limit = min(_COARSE_THRESHOLD, threshold) * math.sqrt(norm)
            scored.extend(
                (value * inv / math.sqrt(norm), cx, cy, left, top)
                for cx, (value, inv) in enumerate(zip(numerators[p], inverse))
                if value * inv >= limit
            )
    scored.sort(reverse=True)
    kept: list[tuple[int, int]] = []
    peaks: list[tuple[int, int]] = []
    for _, cx, cy, left, top in scored:
        if any(
            abs(cx - ox) <= width // 2 and abs(cy - oy) <= height // 2
            for ox, oy in kept
        ):
            continue
        kept.append((cx, cy))
        peaks.append((cx * k - left, cy * k - top))
        if len(kept) == _COARSE_CANDIDATES:
            break
    return peaks


# {
#   "責務": {"_overlaps": "2つの候補が、同じ対象とみなせるほど重なるかを判定する"},
#   "処理": ["共通の面積を、小さい方の面積と比べる"],
#   "引数": {"a": "候補", "b": "候補"},
#   "戻り値": {"result": "重なりが3割を超えればTrue"}
# }
def _overlaps(a: SpdTargetCandidate, b: SpdTargetCandidate) -> bool:
    width = min(a.center_x + a.width / 2, b.center_x + b.width / 2) - max(
        a.center_x - a.width / 2, b.center_x - b.width / 2
    )
    height = min(a.center_y + a.height / 2, b.center_y + b.height / 2) - max(
        a.center_y - a.height / 2, b.center_y - b.height / 2
    )
    if width <= 0 or height <= 0:
        return False
    return width * height > 0.3 * min(a.width * a.height, b.width * b.height)


# {
#   "責務": {"SpdTargetFinder": "利用者の画面から切り出した対象を覚え、別の画面の中の位置と確信度を返す"},
#   "フィールド": {"_threshold": "候補にする確信度の下限", "_scales": "試す倍率", "_templates": "対象名→輝度のテンプレート"}
# }
class SpdTargetFinder:
    # {
    #   "責務": {"__init__": "閾値と倍率を検査して、空のテンプレート表を作る"},
    #   "処理": ["閾値が0より大きく1以下か確かめる", "倍率の個数と範囲を確かめる"],
    #   "引数": {"threshold": "確信度の下限", "scales": "試す倍率（0.5から2.0、9個まで）"},
    #   "戻り値": []
    # }
    def __init__(
        self,
        threshold: float = DEFAULT_THRESHOLD,
        scales: Sequence[float] = DEFAULT_SCALES,
    ) -> None:
        if not 0.0 < threshold <= 1.0:
            raise SpdTargetFailure(
                SpdTargetFailureKind.INVALID_CONFIG, f"閾値が範囲外です: {threshold}"
            )
        if not 0 < len(scales) <= MAX_SCALE_COUNT or not all(
            MIN_SCALE <= s <= MAX_SCALE for s in scales
        ):
            raise SpdTargetFailure(
                SpdTargetFailureKind.INVALID_CONFIG,
                f"倍率の指定が範囲外です: {tuple(scales)}",
            )
        self._threshold = threshold
        self._scales = tuple(sorted({float(s) for s in scales}))
        self._templates: dict[str, _Gray] = {}

    # {
    #   "責務": {"learn": "画面の矩形を切り出して、対象名のテンプレートとして覚える（同じ名前は置き換える）"},
    #   "処理": ["名前・大きさ・画面内かを確かめる", "輝度へ変換して切り出す", "模様の無い切り出しは拒否する"],
    #   "引数": {"name": "対象名", "pixels": "画面の画素", "x": "左端", "y": "上端", "width": "幅（24以上）", "height": "高さ（24以上）"},
    #   "戻り値": [],
    #   "エラー": {"SpdTargetFailure": "invalid_name・invalid_image・invalid_size・out_of_bounds・flat_template"}
    # }
    def learn(
        self, name: str, pixels: Pixels, x: int, y: int, width: int, height: int
    ) -> None:
        _check_name(name)
        _check_size(width, height)
        if not all(type(v) is int for v in (x, y)):
            raise SpdTargetFailure(
                SpdTargetFailureKind.INVALID_SIZE,
                f"位置が整数ではありません: ({x}, {y})",
            )
        screen = _to_gray(pixels)
        if x < 0 or y < 0 or x + width > screen.width or y + height > screen.height:
            raise SpdTargetFailure(
                SpdTargetFailureKind.OUT_OF_BOUNDS,
                f"画面外です: ({x}, {y}) {width}×{height}",
            )
        values: list[int] = []
        for row in range(y, y + height):
            start = row * screen.width + x
            values.extend(screen.values[start : start + width])
        _check_pattern(values)
        self._templates[name] = _Gray(values, width, height)

    # {
    #   "責務": {"save": "覚えたテンプレートを保存ファイルへ置き換えて書く。閾値と倍率は保存しない"},
    #   "処理": ["件数の上限を確かめる", "同じフォルダの一時ファイルへ書く", "大きさの上限を確かめる", "置き換える。失敗しても一時ファイルは残さない"],
    #   "引数": {"path": "保存先"},
    #   "戻り値": [],
    #   "エラー": {"SpdTargetFailure": "limit_exceeded・file_error"}
    # }
    def save(self, path: str | Path) -> None:
        if len(self._templates) > MAX_TEMPLATES:
            raise SpdTargetFailure(
                SpdTargetFailureKind.LIMIT_EXCEEDED,
                f"テンプレートは{MAX_TEMPLATES}個までです",
            )
        document = {
            "format": _FILE_FORMAT,
            "version": _FILE_VERSION,
            "templates": {
                name: {
                    "width": template.width,
                    "height": template.height,
                    "gray_base64": base64.b64encode(bytes(template.values)).decode(
                        "ascii"
                    ),
                }
                for name, template in self._templates.items()
            },
        }
        try:
            staged = stage_json_write(Path(path), document)
            try:
                if staged.temporary_path.stat().st_size > MAX_TEMPLATE_FILE_BYTES:
                    raise SpdTargetFailure(
                        SpdTargetFailureKind.LIMIT_EXCEEDED,
                        "保存ファイルが大きすぎます",
                    )
                staged.publish()
            finally:
                staged.discard()
        except (OSError, ValueError) as error:
            raise SpdTargetFailure(
                SpdTargetFailureKind.FILE_ERROR,
                f"保存できません: {type(error).__name__}",
            ) from error

    # {
    #   "責務": {"load": "保存ファイルを読み、テンプレートを持つ照合部品を作る。一部だけは読まない"},
    #   "処理": ["閾値と倍率を検査する", "上限つきで通常ファイルを読む", "全件を検査してから採用する"],
    #   "引数": {"path": "保存ファイル", "threshold": "確信度の下限", "scales": "試す倍率"},
    #   "戻り値": {"finder": "SpdTargetFinder"},
    #   "エラー": {"SpdTargetFailure": "invalid_config・file_error・invalid_file・invalid_name・invalid_size・flat_template"}
    # }
    @classmethod
    def load(
        cls,
        path: str | Path,
        threshold: float = DEFAULT_THRESHOLD,
        scales: Sequence[float] = DEFAULT_SCALES,
    ) -> "SpdTargetFinder":
        finder = cls(threshold, scales)
        try:
            payload = read_regular_file(Path(path), max_bytes=MAX_TEMPLATE_FILE_BYTES)
        except OSError as error:
            raise SpdTargetFailure(
                SpdTargetFailureKind.FILE_ERROR,
                f"読み込めません: {type(error).__name__}",
            ) from error
        except ValueError as error:
            raise SpdTargetFailure(
                SpdTargetFailureKind.INVALID_FILE, "通常ファイルでないか、大きすぎます"
            ) from error
        finder._templates = _parse_templates(payload)
        return finder

    # {
    #   "責務": {"find": "画面の中から対象を探し、閾値以上の候補を確信度の高い順に返す"},
    #   "処理": ["未学習の名前は空を返す", "画面に収まらない倍率は飛ばす", "倍率ごとに縮小画面で粗く探す", "原寸で位置を精密化して確信度を測る", "重なる候補を1つにまとめる"],
    #   "引数": {"pixels": "画面の画素", "name": "対象名"},
    #   "戻り値": {"candidates": "候補のタプル（最大16件）。無ければ空"},
    #   "エラー": {"SpdTargetFailure": "invalid_image"}
    # }
    def find(self, pixels: Pixels, name: str) -> tuple[SpdTargetCandidate, ...]:
        template = self._templates.get(name)
        if template is None:
            return ()
        screen = _to_gray(pixels)
        coarse_screens: dict[int, list[list[int]]] = {}
        found: list[SpdTargetCandidate] = []
        for scale in self._scales:
            if (
                round(template.width * scale) > screen.width
                or round(template.height * scale) > screen.height
            ):
                continue
            scaled = _resize(template, scale)
            k = _coarse_factor(scaled)
            if k not in coarse_screens:
                coarse_screens[k] = _downsample(
                    screen, k, 0, 0, screen.width // k, screen.height // k
                )
            peaks = _coarse_search(coarse_screens[k], scaled, k, self._threshold)
            if not peaks:
                continue
            refine = _Matcher(screen, scaled, _REFINE_SIDE)
            verify = _Matcher(screen, scaled, _VERIFY_SIDE)
            for px, py in peaks:
                _, x, y = refine.best(px, py, k)
                score, x, y = verify.best(x, y, 2)
                if score >= self._threshold:
                    found.append(
                        SpdTargetCandidate(
                            x + scaled.width // 2,
                            y + scaled.height // 2,
                            scaled.width,
                            scaled.height,
                            min(score, 1.0),
                        )
                    )
        found.sort(key=lambda c: (-c.confidence, c.center_y, c.center_x))
        merged: list[SpdTargetCandidate] = []
        for candidate in found:
            if not any(_overlaps(candidate, other) for other in merged):
                merged.append(candidate)
        return tuple(merged[:MAX_CANDIDATES])
