from collections import deque

from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame

DEFAULT_BRIGHTNESS_THRESHOLD = 220
DEFAULT_MIN_REGION_PIXELS = 9
BGRA_BYTES_PER_PIXEL = 4
RGB_CHANNEL_COUNT = 3
MAX_CHANNEL_VALUE = 255
RED_LUMA_WEIGHT = 299
GREEN_LUMA_WEIGHT = 587
BLUE_LUMA_WEIGHT = 114
LUMA_WEIGHT_TOTAL = 1000
MIN_BRIGHT_REGION_EXTENT = 3
UNVERIFIED_BRIGHT_REGION_CONFIDENCE = 0.0
VISITED_PIXEL_MARKER = 1


# {
#   "責務": "輝度が高い連結領域を検出し、UI要素かどうかは未確認の要素として返す",
#   "フィールド": {
#     "brightness_threshold": "明画素とみなす輝度の下限（0から255）",
#     "min_pixels": "領域として残す最小画素数"
#   },
#   "制約": "領域の明るさと密度は画素領域の検出にだけ使い、クリック可能性や実行信頼度の根拠には使わない"
# }
class BrightRegionDetector:
    """Return bright connected pixel regions without claiming that they are UI controls."""

    # {
    #   "責務": "明画素の閾値と最小画素数を検査して保持する",
    #   "処理": [
    #     "brightness_thresholdが0から255の範囲か検査する",
    #     "min_pixelsが1以上か検査する",
    #     "両方を属性に保存する"
    #   ],
    #   "引数": {
    #     "brightness_threshold": "明画素とみなす輝度の下限（既定220）",
    #     "min_pixels": "領域として残す最小画素数（既定9）"
    #   },
    #   "戻り値": [],
    #   "エラー": {
    #     "ValueError": "閾値が0から255の範囲外、または最小画素数が1未満"
    #   }
    # }
    def __init__(
        self,
        brightness_threshold: int = DEFAULT_BRIGHTNESS_THRESHOLD,
        min_pixels: int = DEFAULT_MIN_REGION_PIXELS,
    ) -> None:
        if not 0 <= brightness_threshold <= MAX_CHANNEL_VALUE:
            raise ValueError("brightness threshold must be between 0 and 255")
        if min_pixels < 1:
            raise ValueError("minimum pixels must be positive")
        self.brightness_threshold = brightness_threshold
        self.min_pixels = min_pixels

    # {
    #   "責務": "フレーム全体から明画素の連結領域を見つけ、条件を満たす領域だけを要素にする",
    #   "処理": [
    #     "訪問済みを記録するバッファを画素数分用意する",
    #     "未訪問の明画素を先頭から探し、_componentで連結領域を集める",
    #     "_elementで最小画素数と最小寸法を満たす領域だけを要素にする",
    #     "要素の検出順に番号を振る"
    #   ],
    #   "引数": {"frame": "解析するBGRA画素を持つScreenFrame"},
    #   "戻り値": {"list[DetectedElement]": "条件を満たす明領域の要素一覧（UI確信度は0の未確認値）"}
    # }
    def detect(self, frame: ScreenFrame) -> list[DetectedElement]:
        visited = bytearray(frame.width * frame.height)
        elements: list[DetectedElement] = []
        for index in range(frame.width * frame.height):
            if visited[index] or not self._is_bright(frame, index):
                continue
            component = self._component(frame, index, visited)
            element = self._element(component, frame.width, len(elements))
            if element is not None:
                elements.append(element)
        return elements

    # {
    #   "責務": "開始画素から上下左右に連結した明画素を幅優先で集める",
    #   "処理": [
    #     "開始画素を訪問済みにして待ち行列へ入れる",
    #     "取り出した画素を成分へ加え、未訪問の明るい隣接画素を訪問済みにして入れる",
    #     "待ち行列が空になるまで繰り返す"
    #   ],
    #   "引数": {
    #     "frame": "解析するBGRA画素を持つScreenFrame",
    #     "start": "起点画素のframe内index",
    #     "visited": "訪問済みを1で示すバッファ（この処理で書き換える）"
    #   },
    #   "戻り値": {"list[int]": "連結した明画素のframe内index列"},
    #   "副作用": "visitedの該当画素を1にする"
    # }
    def _component(
        self, frame: ScreenFrame, start: int, visited: bytearray
    ) -> list[int]:
        pending = deque([start])
        visited[start] = VISITED_PIXEL_MARKER
        component: list[int] = []
        while pending:
            index = pending.popleft()
            component.append(index)
            x, y = index % frame.width, index // frame.width
            for neighbor_x, neighbor_y in (
                (x - 1, y),
                (x + 1, y),
                (x, y - 1),
                (x, y + 1),
            ):
                if not (
                    0 <= neighbor_x < frame.width and 0 <= neighbor_y < frame.height
                ):
                    continue
                neighbor = neighbor_y * frame.width + neighbor_x
                if not visited[neighbor] and self._is_bright(frame, neighbor):
                    visited[neighbor] = VISITED_PIXEL_MARKER
                    pending.append(neighbor)
        return component

    # {
    #   "責務": "有効な画素領域を、UI未確認のDetectedElementへ変換する",
    #   "処理": [
    #     "画素数がmin_pixels未満ならNoneを返す",
    #     "画素indexから外接矩形（左・上・幅・高さ）を求める",
    #     "幅または高さがMIN_BRIGHT_REGION_EXTENT未満ならNoneを返す",
    #     "矩形と検出順のIDを持ち、UI確信度を0.0（未確認）にした要素を作る"
    #   ],
    #   "引数": {
    #     "component": "連結した明画素のframe内index列",
    #     "width": "frameの幅（画素数）",
    #     "index": "要素の検出順を示す番号"
    #   },
    #   "戻り値": {"DetectedElement | None": "領域の要素。サイズ条件を満たさない場合はNone"}
    # }
    def _element(
        self, component: list[int], width: int, index: int
    ) -> DetectedElement | None:
        if len(component) < self.min_pixels:
            return None
        xs = [pixel % width for pixel in component]
        ys = [pixel // width for pixel in component]
        left, right, top, bottom = min(xs), max(xs), min(ys), max(ys)
        region_width, region_height = right - left + 1, bottom - top + 1
        if (
            region_width < MIN_BRIGHT_REGION_EXTENT
            or region_height < MIN_BRIGHT_REGION_EXTENT
        ):
            return None
        return DetectedElement(
            f"bright-region-{index}",
            "region",
            (left, top, region_width, region_height),
            "bright_region",
            UNVERIFIED_BRIGHT_REGION_CONFIDENCE,
        )

    # {
    #   "責務": "1画素が輝度の閾値以上の明画素かを判定する",
    #   "処理": [
    #     "BGRA配列から画素の青・緑・赤を取り出す",
    #     "整数の輝度係数（赤299・緑587・青114）で輝度を求める",
    #     "輝度がbrightness_threshold以上ならTrueにする"
    #   ],
    #   "引数": {
    #     "frame": "解析するBGRA画素を持つScreenFrame",
    #     "index": "判定する画素のframe内index"
    #   },
    #   "戻り値": {"bool": "明画素ならTrue"}
    # }
    def _is_bright(self, frame: ScreenFrame, index: int) -> bool:
        offset = index * BGRA_BYTES_PER_PIXEL
        blue, green, red = frame.bgra[offset : offset + RGB_CHANNEL_COUNT]
        brightness = (
            red * RED_LUMA_WEIGHT + green * GREEN_LUMA_WEIGHT + blue * BLUE_LUMA_WEIGHT
        ) // LUMA_WEIGHT_TOTAL
        return brightness >= self.brightness_threshold
