"""SPDのHUDの合成画面（1280×720）を作る試験用の部品。字形は架空の七セグ風で、実機の素材ではない。数字0〜9と「/」「+」を持つ。"""

import io

from ai_game_player.spd_hud_glyphs import REGIONS, SCREEN_HEIGHT, SCREEN_WIDTH
from ai_game_player.spd_save_models import SpdGameState

# 七セグ風の7本の線。幅6・高さ9の行列のどこを塗るか（行の範囲, 列の範囲）
_SEGMENTS = {
    "a": (range(0, 1), range(0, 6)),
    "b": (range(0, 5), range(5, 6)),
    "c": (range(4, 9), range(5, 6)),
    "d": (range(8, 9), range(0, 6)),
    "e": (range(4, 9), range(0, 1)),
    "f": (range(0, 5), range(0, 1)),
    "g": (range(4, 5), range(0, 6)),
}
_DIGIT_SEGMENTS = {
    "0": "abcdef",
    "1": "bc",
    "2": "abged",
    "3": "abgcd",
    "4": "fgbc",
    "5": "afgcd",
    "6": "afgedc",
    "7": "abc",
    "8": "abcdefg",
    "9": "abcdfg",
}


# {
#   責務: [_digit_rows: 七セグ風の数字1つを、幅6・高さ9の0/1の行へ変換する]
#   引数: [digit: 数字1文字] 戻り値: [list[str]: 9行の「0」「1」の文字列]
# }
def _digit_rows(digit: str) -> list[str]:
    cells = [[0] * 6 for _ in range(9)]
    for name in _DIGIT_SEGMENTS[digit]:
        rows, columns = _SEGMENTS[name]
        for row in rows:
            for column in columns:
                cells[row][column] = 1
    return ["".join(str(bit) for bit in row) for row in cells]


SHAPES = {digit: _digit_rows(digit) for digit in _DIGIT_SEGMENTS}
SHAPES["/"] = [
    "000001",
    "000011",
    "000110",
    "000100",
    "001100",
    "001000",
    "011000",
    "010000",
    "100000",
]
SHAPES["+"] = [
    "000000",
    "001000",
    "001000",
    "111110",
    "001000",
    "001000",
    "000000",
    "000000",
    "000000",
]
BACKGROUND = {"hp": (150, 40, 50), "exp": (242, 213, 136), "depth": (0, 0, 0)}
TEXT = {"hp": (215, 175, 180), "exp": (168, 169, 115), "depth": (205, 210, 200)}
# 字の送り幅（字の幅6＋隙間2）
ADVANCE = 8


# {
#   責務: [blank_screen: 全画素が黒の1280×720の画面を作る] 戻り値: [list[list[tuple]]]
# }
def blank_screen() -> list[list[tuple[int, int, int]]]:
    return [[(0, 0, 0)] * SCREEN_WIDTH for _ in range(SCREEN_HEIGHT)]


# {
#   責務: [draw: 項目の領域へ、背景と文字を描く。実機に似せ、経験値は左端の塗り（黄）と暗い帯を作る]
#   引数: [pixels: 画面, field: hp・exp・depth, text: 描く文字列, top_offset: 領域の上端から字の上端までの行数, left: 字の左端の領域内の列（省略時は項目ごとの既定）]
#   戻り値: [画面（同じ物）]
# }
def draw(pixels, field: str, text: str, top_offset: int = 2, left: int | None = None):
    x0, y0, x1, y1 = REGIONS[field]
    for y in range(y0, y1):
        for x in range(x0, x1):
            pixels[y][x] = (
                BACKGROUND[field] if field != "exp" or x < x0 + 20 else (15, 16, 13)
            )
    x = x0 + (left if left is not None else (40 if field != "depth" else 3))
    for char in text:
        for dy, row in enumerate(SHAPES[char]):
            for dx, bit in enumerate(row):
                if bit == "1":
                    pixels[y0 + top_offset + dy][x + dx] = TEXT[field]
        x += ADVANCE
    return pixels


# {
#   責務: [screen: HP・経験値・階の3項目を描いた画面を作る] 戻り値: [画面]
# }
def screen(hp: str = "20/20", exp: str = "0/10", depth: str = "1"):
    pixels = blank_screen()
    for field, text in (("hp", hp), ("exp", exp), ("depth", depth)):
        draw(pixels, field, text)
    return pixels


# {
#   責務: [state: 学習の正解にするセーブの状態を作る（レベル1・戦士）] 戻り値: [SpdGameState]
# }
def state(
    depth: int = 1, hp: int = 20, ht: int = 20, level: int = 1, experience: int = 0
) -> SpdGameState:
    return SpdGameState(
        1, depth, 0, False, "WARRIOR", hp, ht, level, experience, 10, 0, 0
    )


# {
#   責務: [png_bytes: 画面をPNGのバイト列にする（実機のスクリーンショットと同じ経路を通すため）]
#   エラー: [ImportError: Pillowが無い]
# }
def png_bytes(pixels) -> bytes:
    from PIL import Image

    image = Image.new("RGB", (SCREEN_WIDTH, SCREEN_HEIGHT))
    image.putdata([p for row in pixels for p in row])
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
