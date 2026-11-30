"""SPDのセーブから読み取った値の型。読み取り専用で、ゲームのセーブを書き換えない。"""

from dataclasses import dataclass


# {
#   責務: [SpdGameState: game.datから読んだ、ゲームの状態の正解（書き出しの直後だけ現在と一致する）]
#   フィールド: [seed: 乱数の種, depth: 階層, score: スコア, amulet_obtained: アミュレット所持, hero_class: ヒーローの職業,
#     hp/ht: 現在・最大のHP, level/experience/strength: レベル・経験値・力, position: 階の中の位置, inventory_size: 持ち物の数]
# }
@dataclass(frozen=True)
class SpdGameState:
    seed: int
    depth: int
    score: int
    amulet_obtained: bool
    hero_class: str
    hp: int
    ht: int
    level: int
    experience: int
    strength: int
    position: int
    inventory_size: int


# {
#   責務: [SpdRunRecord: rankings.datの1件の記録。対局の終了（死亡・勝利）の正解]
#   フィールド: [win: 勝利か, depth: 到達階, level: ヒーローのレベル, score: スコア, cause: 終了の原因（クラス名の文字列。記録に無ければNone）,
#     custom_seed: カスタムシード（カスタムシードの対局でなければNone）, hero_class: 職業, version: ゲームの版]
# }
@dataclass(frozen=True)
class SpdRunRecord:
    win: bool
    depth: int
    level: int
    score: int
    cause: str | None
    custom_seed: str | None
    hero_class: str
    version: str
