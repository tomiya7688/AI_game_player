"""SPDのHUDの数字（HP・経験値・階層）を、グリフのテンプレート照合で読む。Pillow・numpyもtesseractも不要（PNGの復号だけPillow）。"""

import re

from ai_game_player.spd_adapter import SpdFrame
from ai_game_player.spd_hud_glyphs import (
    REGIONS,
    Pixels,
    check_pixels_size,
    extract_glyphs,
)
from ai_game_player.spd_hud_image import decode_png
from ai_game_player.spd_hud_models import SpdRecognition
from ai_game_player.spd_hud_templates import SpdGlyphTemplates
from ai_game_player.spd_save_freshness import SpdSaveFreshness
from ai_game_player.spd_save_models import SpdGameState

# 確信度の既定の閾値。実機の交差検証（#929）では、読めた字は1.0（画素が同じ）、異なる字どうしの最大の類似度は約0.67だった。1画素違い（約0.97〜0.98）は通す。
DEFAULT_MIN_CONFIDENCE = 0.9
# 最良と2位の一致率の差の既定の閾値。最良0.9以上で異なる字が約0.67以下なら、差は0.15以上になる。
DEFAULT_MIN_MARGIN = 0.15
# 完全一致に近い確信度。これ以上なら2位との差を問わず採る。旧規則（閾値0.99）で読めた字を読めなくしないため。
EXACT_CONFIDENCE = 0.99
# レベル1の経験値の最大。レベル2以降は画面で測っていないため、経験値の学習はレベル1だけにする。
LEVEL1_MAX_EXPERIENCE = 10
_PAIR = re.compile(r"(\d+)/(\d+)")
# HPの文字列。盾があると「13+2/20」の形になる（盾は+の後の数）
_HP = re.compile(r"(\d+)(?:\+(\d+))?/(\d+)")
_NUMBER = re.compile(r"\d+")


# {
#   責務: [SpdHudRecognizer: セーブと同時に撮った画面から字のテンプレートを作り（learn）、画面からHP・経験値・階層を読む（recognize）。
#     読めない項目（未学習の字・確信度の不足・形式の不一致・盾の「+N」）は値に入れない。誤った値を返すより、返さないことを選ぶ]
#   フィールド: [_templates: 字のテンプレート, _min_confidence: 字の確信度の閾値, _min_margin: 最良と2位の一致率の差の閾値]
# }
class SpdHudRecognizer:
    # {
    #   責務: [__init__: 空のテンプレートと確信度・差の閾値を持つ認識部を作る]
    #   処理: [min_confidenceが0より大きく1以下、min_marginが0以上1未満かを確認し、空のテンプレート表を用意する]
    #   引数: [min_confidence: 字の確信度の閾値, min_margin: 最良と2位の一致率の差の閾値] 戻り値: [なし]  エラー: [ValueError: 閾値が範囲外]
    # }
    def __init__(
        self,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        min_margin: float = DEFAULT_MIN_MARGIN,
    ) -> None:
        if not 0 < min_confidence <= 1:
            raise ValueError("min_confidence must be in (0, 1]")
        if not 0 <= min_margin < 1:
            raise ValueError("min_margin must be in [0, 1)")
        self._templates = SpdGlyphTemplates()
        self._min_confidence = min_confidence
        self._min_margin = min_margin

    # {
    #   "責務": "字のテンプレートを保存・読込の部品へ渡す",
    #   "処理": ["保持している表をそのまま返す"],
    #   "引数": [],
    #   "戻り値": {"templates": "SpdGlyphTemplates"}
    # }
    @property
    def templates(self) -> SpdGlyphTemplates:
        return self._templates

    # {
    #   "責務": "セーブの値を正解にして画面の字を学習する。セーブが書き出し直後で画面と一致する時だけ呼ぶこと",
    #   "処理": ["HPは現在/最大の形を正解にし盾の値を与えた時だけ現在+盾/最大の形にする", "階層は数字を正解にする", "経験値はレベル1の時だけ現在/10を正解の文字列にする", "字の数が合う項目だけ学習する"],
    #   "引数": ["pixels 画面の画素", "state 画面と一致するセーブの状態", "shield 盾の値、盾の画面の時だけ与える、省略時は盾なしとして学習する"],
    #   "戻り値": ["list[str] 学習した項目名"],
    #   "エラー": ["SpdHudFailure 画素が1280×720でない"]
    # }
    def learn(
        self, pixels: Pixels, state: SpdGameState, shield: int | None = None
    ) -> list[str]:
        check_pixels_size(pixels)
        hp_label = (
            f"{state.hp}/{state.ht}"
            if shield is None
            else f"{state.hp}+{shield}/{state.ht}"
        )
        labels = {"hp": hp_label, "depth": str(state.depth)}
        if state.level == 1:
            labels["exp"] = f"{state.experience}/{LEVEL1_MAX_EXPERIENCE}"
        return [
            name
            for name, label in labels.items()
            if self._templates.learn(extract_glyphs(pixels, name), label)
        ]

    # {
    #   責務: [recognize: 画面から読める項目だけを値にして返す。値は depth・hp・ht・experience・shield（盾がある時だけ。レベルは未測定のため読まない）]
    #   処理: [HPは「現在(+盾)/最大」で解釈し、hp・htは盾を除いた値にする。盾があればshieldを別項目で入れ、確信度はHPと同じにする]
    #   引数: [pixels: 画面の画素, captured_at: 取得時刻] 戻り値: [SpdRecognition]  エラー: [SpdHudFailure: 画素が1280×720でない]
    # }
    def recognize(self, pixels: Pixels, captured_at: float) -> SpdRecognition:
        check_pixels_size(pixels)
        values: dict[str, int] = {}
        confidences: dict[str, float] = {}
        for name in REGIONS:
            text, confidence = self._read(pixels, name)
            if text is None:
                continue
            if name == "depth" and _NUMBER.fullmatch(text):
                values["depth"], confidences["depth"] = int(text), confidence
            elif name == "hp" and (hp_match := _HP.fullmatch(text)):
                hp, shield, ht = hp_match.groups()
                values["hp"], values["ht"] = int(hp), int(ht)
                confidences["hp"] = confidences["ht"] = confidence
                if shield is not None:
                    values["shield"], confidences["shield"] = int(shield), confidence
            elif name == "exp" and (pair := _PAIR.fullmatch(text)):
                values["experience"], confidences["experience"] = (
                    int(pair.group(1)),
                    confidence,
                )
        return SpdRecognition(values, confidences, captured_at)

    # {
    #   責務: [recognize_frame: SpdFrame（#919の画面）のPNGを復号して認識する。大きさ違い・壊れたPNG・Pillow無しは型つきの失敗]
    #   処理: [PNGを復号し、recognizeへ渡す（取得時刻はフレームの値）]
    #   引数: [frame: 取得した画面] 戻り値: [SpdRecognition]  エラー: [SpdHudFailure]
    # }
    def recognize_frame(self, frame: SpdFrame) -> SpdRecognition:
        return self.recognize(decode_png(frame.png), frame.captured_at)

    # {
    #   責務: [learn_fresh: セーブがfreshだと確認できた時だけ学習する。古いセーブでの誤学習を、入口で防ぐ]
    #   処理: [freshnessでセーブの鮮度を確認し（freshでなければ失敗）、learnへ渡す]
    #   引数: [pixels: 画面の画素, state: セーブの状態, freshness: 鮮度の判定, save_mtime_ns: いまのセーブの更新時刻（ナノ秒）]
    #   戻り値: [list[str]: 学習した項目名]  エラー: [SpdSaveFailure: freshでない（stale）, SpdHudFailure: 画素が1280×720でない]
    # }
    def learn_fresh(
        self,
        pixels: Pixels,
        state: SpdGameState,
        freshness: SpdSaveFreshness,
        save_mtime_ns: int,
    ) -> list[str]:
        freshness.require_fresh(save_mtime_ns)
        return self.learn(pixels, state)

    # {
    #   責務: [learn_frame: SpdFrameのPNGを復号して学習する] 処理: [PNGを復号し、learnへ渡す] 引数: [frame, state] 戻り値: [list[str]]  エラー: [SpdHudFailure]
    # }
    def learn_frame(self, frame: SpdFrame, state: SpdGameState) -> list[str]:
        return self.learn(decode_png(frame.png), state)

    # {
    #   責務: [_read: 項目の全文字が、最良の一致率が閾値以上かつ（最良がEXACT_CONFIDENCE以上、または最良と2位の差が閾値以上）で照合できた時だけ文字列と最小の確信度を返す。1字でも未学習・低確信・差の不足なら(None, 0.0)]
    #   処理: [字を切り出し、1字ずつ照合して、1字でも一致率が閾値未満・完全一致でなく差も不足・未学習なら中止する]
    #   引数: [pixels, name] 戻り値: [tuple[str|None, float]]
    # }
    def _read(self, pixels: Pixels, name: str) -> tuple[str | None, float]:
        glyphs = extract_glyphs(pixels, name)
        if not glyphs:
            return None, 0.0
        chars: list[str] = []
        lowest = 1.0
        for glyph in glyphs:
            char, confidence, runner_up = self._templates.match(glyph)
            if char is None or confidence < self._min_confidence:
                return None, 0.0
            # 完全一致（EXACT_CONFIDENCE以上）は差を問わず採る。それ未満は差の判定を行う
            # 浮動小数の誤差で境界が揺れないよう、わずかな許容を持たせて差を比べる
            is_exact = confidence >= EXACT_CONFIDENCE
            if not is_exact and confidence - runner_up < self._min_margin - 1e-9:
                return None, 0.0
            chars.append(char)
            lowest = min(lowest, confidence)
        return "".join(chars), lowest
