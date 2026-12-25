from ai_game_player.screen_capture import ScreenFrame


class PerceptualHasher:
    """Produces a compact dHash and compares visual similarity without dependencies."""

    _sample_columns = 9
    _sample_rows = 8

    # {
    #   "責務": "画面全体のdHashを返す既存の入口を維持する",
    #   "処理": "画面全体を矩形として hash_region へ渡す",
    #   "引数": ["frame: 対象の画面"],
    #   "戻り値": ["str: 16桁の16進dHash"]
    # }
    def hash(self, frame: ScreenFrame) -> str:
        return self.hash_region(frame, (0, 0, frame.width, frame.height))

    # {
    #   "責務": "画面内の矩形領域のdHashを返す",
    #   "処理": "矩形内を9x8の格子で輝度標本化し、横方向の隣接比較を64bitにまとめる",
    #   "引数": ["frame: 対象の画面", "bbox: (left, top, width, height)、画面内の正の矩形"],
    #   "戻り値": ["str: 16桁の16進dHash"]
    # }
    def hash_region(self, frame: ScreenFrame, bbox: tuple[int, int, int, int]) -> str:
        samples = [
            self._brightness(frame, bbox, column, row)
            for row in range(self._sample_rows)
            for column in range(self._sample_columns)
        ]
        value = 0
        for row in range(self._sample_rows):
            offset = row * self._sample_columns
            for column in range(self._sample_columns - 1):
                value = (value << 1) | int(
                    samples[offset + column] > samples[offset + column + 1]
                )
        return f"{value:016x}"

    def similarity(self, first_hash: str, second_hash: str) -> float:
        first = self._hash_value(first_hash)
        second = self._hash_value(second_hash)
        return 1.0 - ((first ^ second).bit_count() / 64)

    # {
    #   "責務": "矩形内の格子点1つの輝度を返す",
    #   "処理": "矩形の左上基準で格子座標を求め、画面の範囲内に丸めてBGRAから輝度を計算する",
    #   "引数": ["frame: 対象の画面", "bbox: (left, top, width, height)", "column: 格子の列", "row: 格子の行"],
    #   "戻り値": ["int: 0〜255の輝度"]
    # }
    def _brightness(
        self, frame: ScreenFrame, bbox: tuple[int, int, int, int], column: int, row: int
    ) -> int:
        left, top, width, height = bbox
        x = min(frame.width - 1, left + column * width // self._sample_columns)
        y = min(frame.height - 1, top + row * height // self._sample_rows)
        offset = (y * frame.width + x) * 4
        blue, green, red = frame.bgra[offset : offset + 3]
        return (red * 299 + green * 587 + blue * 114) // 1000

    def _hash_value(self, value: str) -> int:
        if len(value) != 16:
            raise ValueError("perceptual hash must contain 16 hexadecimal characters")
        try:
            return int(value, 16)
        except ValueError as exc:
            raise ValueError(
                "perceptual hash must contain 16 hexadecimal characters"
            ) from exc
