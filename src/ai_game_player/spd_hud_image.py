"""SPDの画面のPNGを画素の行列へ復号する。Pillowは、使う時だけ読み込む（無ければ型つきの失敗）。"""

import io

from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind
from ai_game_player.spd_hud_glyphs import SCREEN_HEIGHT, SCREEN_WIDTH, Pixels


# {
#   責務: [_LazyRows: 行を、読まれた時にだけ(R,G,B)のリストへ変換する。認識に使う行は全体の1割ほどなので、全画素を変換しない]
#   フィールド: [_raw: R,G,Bの順の1画素3バイトの画素列, _width: 幅, _height: 高さ, _cache: 変換済みの行]
# }
class _LazyRows:
    def __init__(self, raw: bytes, width: int, height: int) -> None:
        self._raw = raw
        self._width = width
        self._height = height
        self._cache: dict[int, list[tuple[int, int, int]]] = {}

    # {
    #   責務: [__getitem__: y行目を返す（初回だけ変換して保持する）]
    #   処理: [1: 範囲外はIndexError, 2: 未変換なら、その行の3バイトずつを(R,G,B)にして保持する]
    #   引数: [y: 行番号] 戻り値: [list[tuple[int,int,int]]]  エラー: [IndexError: 範囲外]
    # }
    def __getitem__(self, y: int) -> list[tuple[int, int, int]]:
        if not 0 <= y < self._height:
            raise IndexError(y)
        if y not in self._cache:
            start = y * self._width * 3
            row = self._raw[start : start + self._width * 3]
            self._cache[y] = [(row[i], row[i + 1], row[i + 2]) for i in range(0, len(row), 3)]
        return self._cache[y]

    # {
    #   責務: [__len__: 行数を返す] 引数: [なし] 戻り値: [int]
    # }
    def __len__(self) -> int:
        return self._height


# {
#   責務: [decode_png: PNGのbytesを、行→列→(R,G,B)の行列にする。1280×720以外・壊れたPNG・Pillow無しは型つきの失敗]
#   処理: [1: Pillowを読み込む（無ければpillow_missing）, 2: PNGを開く（読めなければimage_unreadable）,
#     3: 画素を展開する前に大きさを確認する（違えばsize_mismatch）, 4: RGBにする（失敗はimage_unreadable）,
#     5: 行を読まれた時にだけ変換する行列を返す]
#   引数: [png: PNGのbytes] 戻り値: [Pixels]
#   エラー: [SpdHudFailure: image_unreadable・size_mismatch・pillow_missing]
# }
def decode_png(png: bytes) -> Pixels:
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as error:
        raise SpdHudFailure(SpdHudFailureKind.PILLOW_MISSING, "PNGの復号にPillowが要ります") from error
    unreadable = (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError)
    try:
        opened = Image.open(io.BytesIO(png))
    except unreadable as error:
        raise SpdHudFailure(SpdHudFailureKind.IMAGE_UNREADABLE, f"PNGを読めません: {type(error).__name__}") from error
    # 画素を展開する前に寸法で断る（巨大な画像でメモリを使い切らないため）。
    if opened.size != (SCREEN_WIDTH, SCREEN_HEIGHT):
        raise SpdHudFailure(SpdHudFailureKind.SIZE_MISMATCH, f"{opened.size}（想定 {SCREEN_WIDTH}×{SCREEN_HEIGHT}）")
    try:
        image = opened.convert("RGB")
    except unreadable as error:
        raise SpdHudFailure(SpdHudFailureKind.IMAGE_UNREADABLE, f"PNGを読めません: {type(error).__name__}") from error
    return _LazyRows(image.tobytes(), image.width, image.height)
