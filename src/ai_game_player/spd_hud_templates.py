"""SPDのHUDの字のテンプレート。利用者のゲームの画面とセーブの組から実行時に作る（素材の画像はリポジトリへ置かない）。"""

from ai_game_player.spd_hud_glyphs import SpdGlyph


# {
#   責務: [SpdGlyphTemplates: 文字→形の対応を持ち、切り出した字を照合する。形の大きさと縦位置が同じものとだけ比べ、一致した画素の割合を確信度にする]
#   フィールド: [_by_shape: (高さ, 幅, 上端)→[(文字, 形)]]
# }
class SpdGlyphTemplates:
    # {
    #   責務: [__init__: 空のテンプレート表を作る] 処理: [形の大きさ・縦位置ごとの表を空で用意する] 引数: [なし] 戻り値: [なし]
    # }
    def __init__(self) -> None:
        self._by_shape: dict[
            tuple[int, int, int], list[tuple[str, tuple[tuple[int, ...], ...]]]
        ] = {}

    # {
    #   責務: [learn: 切り出した字と正解の文字列を対応づける。字の数と文字数が違えば何も学習せずFalseを返す（正解の文字列と画面が食い違うため。盾の「+2」など）]
    #   処理: [1: 字数と文字数を比べる, 2: 形の大きさ・縦位置ごとの表へ、同じ（文字, 形）が無ければ追加する]
    #   引数: [glyphs: 切り出した字, label: 正解の文字列] 戻り値: [bool: 学習したか]
    # }
    def learn(self, glyphs: list[SpdGlyph], label: str) -> bool:
        if len(glyphs) != len(label) or not glyphs:
            return False
        for glyph, char in zip(glyphs, label):
            self.add(char, glyph.top, glyph.bits)
        return True

    # {
    #   "責務": "1文字分の形を追加する",
    #   "処理": ["形の大きさ・縦位置ごとの表へ、同じ（文字, 形）が無ければ追加する"],
    #   "引数": {"char": "文字", "top": "領域内で形が始まる行", "bits": "行ごとの0/1"},
    #   "戻り値": []
    # }
    def add(self, char: str, top: int, bits: tuple[tuple[int, ...], ...]) -> None:
        known = self._by_shape.setdefault((len(bits), len(bits[0]), top), [])
        if not any(c == char and b == bits for c, b in known):
            known.append((char, bits))

    # {
    #   "責務": "学習済みの形を保存用に列挙する",
    #   "処理": ["追加した順のまま、(文字, 上端, 形)の一覧にする"],
    #   "引数": [],
    #   "戻り値": {"entries": "list[tuple[str, int, 形]]"}
    # }
    def entries(self) -> list[tuple[str, int, tuple[tuple[int, ...], ...]]]:
        return [
            (char, key[2], bits)
            for key, items in self._by_shape.items()
            for char, bits in items
        ]

    # {
    #   "責務": "字に最も近いテンプレートの文字・その一致率・別の字の最大の一致率（2位）を返す。同じ大きさ・縦位置のテンプレートが無い、または最も近い文字が複数ある（同じ形に別の文字を学習した）時は(None, 0.0, 0.0)",
    #   "処理": ["同じ大きさ・縦位置のテンプレートと一致率を計算する", "最大の一致率の文字が1種類だけなら、最良と、最良以外の字の最大一致率（無ければ0.0）を返す", "最良の文字が複数なら曖昧として棄却する"],
    #   "引数": {"glyph": "切り出した字"},
    #   "戻り値": {"result": "tuple[str|None, float, float]。(最良の字, 最良の一致率, 2位の一致率)"}
    # }
    def match(self, glyph: SpdGlyph) -> tuple[str | None, float, float]:
        key = (len(glyph.bits), len(glyph.bits[0]), glyph.top)
        total = key[0] * key[1]
        scores: dict[str, float] = {}
        for char, bits in self._by_shape.get(key, []):
            same = sum(
                a == b
                for row_a, row_b in zip(bits, glyph.bits)
                for a, b in zip(row_a, row_b)
            )
            scores[char] = max(scores.get(char, 0.0), same / total)
        if not scores:
            return None, 0.0, 0.0
        top_score = max(scores.values())
        leaders = [char for char, score in scores.items() if score == top_score]
        if len(leaders) != 1:
            return None, 0.0, 0.0
        # 最良と別の字の中での最大が2位
        runner_up = max(
            (score for char, score in scores.items() if char != leaders[0]),
            default=0.0,
        )
        return leaders[0], top_score, runner_up

    # {
    #   責務: [characters: 学習済みの文字の集合を返す（未測定の字の確認用）] 処理: [全テンプレートの文字を集める] 引数: [なし] 戻り値: [set[str]]
    # }
    def characters(self) -> set[str]:
        return {char for items in self._by_shape.values() for char, _ in items}
