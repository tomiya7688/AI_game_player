"""SPDのHUD（1280×720）の数字を、画素から1文字ずつ切り出す。色で前景を判定する（輝度では、経験値バーの塗りと数字がつながる）。"""

from collections.abc import Sequence
from dataclasses import dataclass

from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind

Pixels = Sequence[Sequence[tuple[int, int, int]]]

SCREEN_WIDTH = 1280
SCREEN_HEIGHT = 720
# 項目名→(x0, y0, x1, y1)。文字は枠の中央に寄るため、バー全体でなく影の帯の付近に絞る（バーの端の明るい部分を拾わない）。実機で測った値（#929）。
REGIONS = {
    "hp": (200, 662, 365, 684),
    "exp": (200, 694, 365, 713),
    "depth": (1166, 46, 1183, 60),
}
GREEN_MIN = 140
RED_GREEN_MAX_DIFF = 10


# {
#   責務: [SpdGlyph: 切り出した1文字。形（0/1の行列）と、領域内の上端・左端を持つ]
#   フィールド: [bits: 行ごとの0/1（上下を詰めた形）, top: 領域内で形の上端が始まる行, left: 領域内で形が始まる列]
# }
@dataclass(frozen=True)
class SpdGlyph:
    bits: tuple[tuple[int, ...], ...]
    top: int
    left: int


# {
#   責務: [is_foreground: 1画素が文字の色かを返す。HPは緑の値が閾値を超えること。経験値・階層は、さらに赤と緑の差が小さいこと（黄色い塗りを除く）]
#   処理: [緑が閾値以下なら偽。HPなら真。それ以外は赤と緑の差が上限以内かを返す]
#   引数: [field_name: 項目名, red/green: 画素の赤・緑] 戻り値: [bool]
# }
def is_foreground(field_name: str, red: int, green: int) -> bool:
    if green <= GREEN_MIN:
        return False
    return field_name == "hp" or abs(red - green) <= RED_GREEN_MAX_DIFF


# {
#   責務: [extract_glyphs: 項目の領域から、前景のある列の連なりを1文字として左から順に切り出す。字の間は暗い線で分かれる]
#   処理: [1: 領域の前景の行列を作る（読む行の幅が1280でなければsize_mismatch）, 2: 前景のある列の連なりを探す, 3: 連なりごとに上下を詰めた形と上端・左端を切り出す]
#   引数: [pixels: 画面全体の画素（行→列→(R,G,B)）, field_name: hp・exp・depth] 戻り値: [list[SpdGlyph]]
#   エラー: [KeyError: 未知の項目名, SpdHudFailure: 読む行の幅が1280でない]
# }
def extract_glyphs(pixels: Pixels, field_name: str) -> list[SpdGlyph]:
    x0, y0, x1, y1 = REGIONS[field_name]
    mask = []
    for y in range(y0, y1):
        row = pixels[y]
        if len(row) != SCREEN_WIDTH:  # 読む行の幅が想定と違う（不揃いな入力）。全行は検査せず、読む行だけ確認する
            raise SpdHudFailure(SpdHudFailureKind.SIZE_MISMATCH, f"行{y}の幅{len(row)}（想定 {SCREEN_WIDTH}）")
        mask.append([1 if is_foreground(field_name, *row[x][:2]) else 0 for x in range(x0, x1)])
    column_has = [any(row[c] for row in mask) for c in range(x1 - x0)]
    glyphs: list[SpdGlyph] = []
    start: int | None = None
    for column, has in enumerate(column_has + [False]):
        if has and start is None:
            start = column
        elif not has and start is not None:
            rows = [index for index, row in enumerate(mask) if any(row[start:column])]
            bits = tuple(tuple(mask[r][start:column]) for r in range(rows[0], rows[-1] + 1))
            glyphs.append(SpdGlyph(bits, rows[0], start))
            start = None
    return glyphs


# {
#   責務: [check_pixels_size: 画素の行列が1280×720かを確認する。違えば型つきの失敗（PNG経由の検査と同じ失敗の種類を、画素を直接渡す経路にも適用する）]
#   処理: [行数と先頭行の列数を、想定の大きさと比べる（空の行列は行数0として拒否）]
#   引数: [pixels: 画面全体の画素] 戻り値: [なし]  エラー: [SpdHudFailure: size_mismatch]
# }
def check_pixels_size(pixels: Pixels) -> None:
    height = len(pixels)
    width = len(pixels[0]) if height else 0
    if (width, height) != (SCREEN_WIDTH, SCREEN_HEIGHT):
        raise SpdHudFailure(SpdHudFailureKind.SIZE_MISMATCH, f"({width}, {height})（想定 {SCREEN_WIDTH}×{SCREEN_HEIGHT}）")
