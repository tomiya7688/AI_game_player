"""セーブの値（正解）と、画面から認識した値の照合。書き出しの遅れを前提に、比較できない項目は比較不能とする。"""

from collections.abc import Mapping
from dataclasses import asdict
from enum import Enum

from ai_game_player.spd_save_models import SpdGameState

# 対局の間は変わらない項目。セーブが古くても比較できる。階層は、階の移動の直後にセーブが書かれるかを実機で確かめていないため、含めない。
STABLE_FIELDS = frozenset({"seed", "hero_class"})
# 行動のたびに変わるのに、セーブは階の生成時とウィンドウを閉じたときにしか書かれない項目（#917）。
VOLATILE_FIELDS = frozenset(
    {"depth", "score", "amulet_obtained", "hp", "ht", "level", "experience", "strength", "position", "inventory_size"}
)


# {
#   責務: [SpdFieldVerdict: 1項目の照合の結果]
#   フィールド: [match: 一致, mismatch: 不一致（認識の誤りの候補）, uncheckable: 比較できない（認識していない・セーブが古くて信頼できない）]
# }
class SpdFieldVerdict(str, Enum):
    MATCH = "match"
    MISMATCH = "mismatch"
    UNCHECKABLE = "uncheckable"


# {
#   責務: [compare_state: セーブの状態と認識した値を、項目ごとに照合する。
#     セーブが書き出し直後でない（fresh=False）ときは、変わりうる項目を比較せず比較不能にする（古い値との不一致を誤りと判定しないため）。
#     認識していない項目も比較不能にする。不一致は認識の誤りであり、ゲームの失敗ではない]
#   引数: [state: セーブから読んだ状態, recognized: 画面から認識した項目名→値（無い項目は認識していない）,
#     fresh: セーブが、いまの状態の書き出し直後かどうか]
#   戻り値: [項目名→SpdFieldVerdict]
# }
def compare_state(
    state: SpdGameState, recognized: Mapping[str, object], *, fresh: bool
) -> dict[str, SpdFieldVerdict]:
    verdicts: dict[str, SpdFieldVerdict] = {}
    for name, truth in asdict(state).items():
        if name not in recognized or (not fresh and name in VOLATILE_FIELDS):
            verdicts[name] = SpdFieldVerdict.UNCHECKABLE
        elif recognized[name] == truth and type(recognized[name]) is type(truth):
            verdicts[name] = SpdFieldVerdict.MATCH
        else:
            verdicts[name] = SpdFieldVerdict.MISMATCH
    return verdicts
