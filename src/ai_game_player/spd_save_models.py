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


# {
#   責務: [SpdMob: depth*.datの敵1体。種類（クラス名）と位置だけを持つ]
#   フィールド: [class_name: 敵のクラス名, position: 階の中の位置]
# }
@dataclass(frozen=True)
class SpdMob:
    class_name: str
    position: int


# {
#   責務: [SpdLevelState: depth*.datから読んだ、1つの階の地形・敵・アイテムの位置（階の生成の再現性の確認に使う）]
#   フィールド: [width/height: 階の大きさ, terrain: 地形の番号をwidth×height個、行ごとに並べた列, mobs: 敵の一覧, heap_positions: アイテムの山の位置]
# }
@dataclass(frozen=True)
class SpdLevelState:
    width: int
    height: int
    terrain: tuple[int, ...]
    mobs: tuple[SpdMob, ...]
    heap_positions: tuple[int, ...]
