"""#426 共通の積極度(0..100)を、各Adapterの更新量・証拠量・探索幅の上限へ写す純粋な関数。

設定の保存・UI・Adapterへの接続はしない。写像の結果は上限(bounds)だけで、
採否(#171 Gate)・安全・資源・回帰の条件は変えない。探索部分は#427の`SearchPlan.from_aggressiveness`を再利用する。
"""

from dataclasses import dataclass
from math import isfinite

from ai_game_player.challenger_search import SearchPlan

ADAPTATION_SCHEMA_VERSION = 1
# 既定はBalanced。0が最も消極的、100が最も積極的。
DEFAULT_AGGRESSIVENESS = 50.0
# 積極度に関係なく超えない、一回の更新量(Championに対する比)の上限。
SAFE_MAX_UPDATE_FRACTION = 0.3
# 積極度に関係なく下回らない、更新に必要な証拠数の下限。
MIN_EVIDENCE_FLOOR = 10


# {
#   "責務": ["AggressivenessSetting: ユーザーの0..100の積極度を検証して保持する"],
#   "フィールド": ["percent: 0..100の連続値（既定はBalanced=50）"]
# }
@dataclass(frozen=True, slots=True)
class AggressivenessSetting:
    percent: float = DEFAULT_AGGRESSIVENESS

    # {
    #   "責務": ["__post_init__: 有限でない値や範囲外の積極度を拒否する"],
    #   "処理": ["型がintかfloatで、boolではなく、有限で0..100の範囲かを検査する"],
    #   "引数": ["self: 積極度の設定"],
    #   "戻り値": [],
    #   "エラー": ["ValueError: 契約外の積極度"]
    # }
    def __post_init__(self) -> None:
        if not _in_range(self.percent, 0.0, 100.0):
            raise ValueError("percent must be in [0, 100]")

    # {
    #   "責務": ["normalized: 0..100の積極度を0..1へ正規化する"],
    #   "処理": ["percentを100で割る"],
    #   "引数": ["self: 積極度の設定"],
    #   "戻り値": ["float: 0..1"]
    # }
    @property
    def normalized(self) -> float:
        return self.percent / 100.0


# {
#   "責務": ["AdapterBounds: 一つのAdapterが使ってよい更新量・証拠量・探索幅の上限を保持する"],
#   "フィールド": ["percent: 元の積極度, max_update_fraction: 一回の更新量の上限（Championに対する比）, min_evidence_samples: 更新に必要な最小の証拠数, update_interval_snapshots: 更新提案を出す間隔（snapshot数）, search_plan: #427の探索計画（評価回数・歩幅・上限level）"]
# }
@dataclass(frozen=True, slots=True)
class AdapterBounds:
    percent: float
    max_update_fraction: float
    min_evidence_samples: int
    update_interval_snapshots: int
    search_plan: SearchPlan

    # {
    #   "責務": ["__post_init__: 安全上限を超える・下限を割る上限を作らせない。直接構築でも積極度を検証する"],
    #   "処理": ["percentが有限で0..100か、更新量が0より大きく安全上限以下か、証拠数が下限以上か、間隔が1以上かを検査する"],
    #   "引数": ["self: 上限の組"],
    #   "戻り値": [],
    #   "エラー": ["ValueError: 安全上限や下限を破る値、契約外の積極度"]
    # }
    def __post_init__(self) -> None:
        if not _in_range(self.percent, 0.0, 100.0):
            raise ValueError("percent must be in [0, 100]")
        if not _in_range(self.max_update_fraction, 0.0, SAFE_MAX_UPDATE_FRACTION) or (
            self.max_update_fraction <= 0.0
        ):
            raise ValueError("max_update_fraction breaks the safe ceiling")
        if type(self.min_evidence_samples) is not int or (
            self.min_evidence_samples < MIN_EVIDENCE_FLOOR
        ):
            raise ValueError("min_evidence_samples breaks the floor")
        if type(self.update_interval_snapshots) is not int or (
            self.update_interval_snapshots < 1
        ):
            raise ValueError("update_interval_snapshots must be at least 1")


# {
#   "責務": ["map_to_bounds: 積極度を各Adapterの上限へ単調に写す"],
#   "処理": ["更新量の上限・証拠数・更新間隔を積極度の一次式で決め、安全上限・下限で切る。探索計画はSearchPlan.from_aggressivenessに任せる。積極度が増えても各上限は緩くなるだけで、安全・回帰・資源の条件は変えない"],
#   "引数": ["setting: 積極度の設定, max_evaluations: 評価回数の予算（#425）, max_cost: 費用の予算, seed: 再現用seed"],
#   "戻り値": ["AdapterBounds: 予算内の上限の組"],
#   "エラー": ["ValueError: 範囲外の予算や積極度"]
# }
def map_to_bounds(
    setting: AggressivenessSetting,
    *,
    max_evaluations: int,
    max_cost: float,
    seed: int = 0,
) -> AdapterBounds:
    a = setting.normalized
    return AdapterBounds(
        percent=setting.percent,
        max_update_fraction=min(round(0.05 + 0.25 * a, 6), SAFE_MAX_UPDATE_FRACTION),
        min_evidence_samples=max(MIN_EVIDENCE_FLOOR, round(200 - 150 * a)),
        update_interval_snapshots=max(1, round(10 - 9 * a)),
        search_plan=SearchPlan.from_aggressiveness(
            a, max_evaluations=max_evaluations, max_cost=max_cost, seed=seed
        ),
    )


# {
#   "責務": ["diagnostic: 上限の写像内容を診断へ表示できるJSON互換の値にする"],
#   "処理": ["元の積極度・正規化値・各上限・探索計画の主要値を辞書にまとめる。永続化はしない"],
#   "引数": ["bounds: 上限の組"],
#   "戻り値": ["dict: JSON互換の診断値"]
# }
def diagnostic(bounds: AdapterBounds) -> dict:
    plan = bounds.search_plan
    return {
        "schema_version": ADAPTATION_SCHEMA_VERSION,
        "percent": bounds.percent,
        "normalized": round(bounds.percent / 100.0, 6),
        "max_update_fraction": bounds.max_update_fraction,
        "min_evidence_samples": bounds.min_evidence_samples,
        "update_interval_snapshots": bounds.update_interval_snapshots,
        "search": {
            "max_evaluations": plan.max_evaluations,
            "initial_step": plan.initial_step,
            "max_level": plan.max_level,
            "expansion": plan.expansion,
            "patience": plan.patience,
        },
    }


# {
#   "責務": ["_in_range: 数値が有限で範囲内かつbool以外かを判定する"],
#   "処理": ["型がintかfloatかを確かめ、範囲比較を先に行い、最後に有限かを確かめる。巨大な整数をisfiniteへ渡して OverflowError を起こさないため順序を守る"],
#   "引数": ["value: 検査する値, low: 下限, high: 上限"],
#   "戻り値": ["bool"]
# }
def _in_range(value: object, low: float, high: float) -> bool:
    # 型検査を先に行い、boolや文字列を数値として扱わない。
    if type(value) not in (int, float):
        return False
    # 範囲比較を先に行う。巨大な整数はここで範囲外と判定され、isfiniteへ渡らない。
    if not (low <= value <= high):
        return False
    # NaNは上の比較で除外済みのため、最後に有限性を確かめる。
    return isfinite(value)
