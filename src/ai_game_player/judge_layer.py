from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum


# 判断機の層（JudgeLayer）。段階1〜12（#864）を層の名前で表す。段階5はmacroとmicroに分かれる。


# {
#   "責務": {"JudgeLayer": "判断機が属する層の値を定義する。"},
#   "フィールド": {
#     "RECOGNITION": "認識の層（recognition）",
#     "FEASIBILITY": "実行可能性の層（feasibility）",
#     "SEMANTICS": "意味の層（semantics）",
#     "MACRO": "マクロ判断の層（macro）",
#     "MICRO": "ミクロ判断の層（micro）",
#     "ACTUATION": "実操作の層（actuation）",
#     "EVALUATION": "評価の層（evaluation）",
#     "IMPROVEMENT": "改善の層（improvement）",
#     "KNOWLEDGE": "知識の層（knowledge）"
#   },
#   "補足": ["値は判断機の宣言・検証・依存の検査で使う。", "段階番号ではなく層の名前で表す（設計書の代替案を参照）。"]
# }
class JudgeLayer(Enum):
    RECOGNITION = "recognition"
    FEASIBILITY = "feasibility"
    SEMANTICS = "semantics"
    MACRO = "macro"
    MICRO = "micro"
    ACTUATION = "actuation"
    EVALUATION = "evaluation"
    IMPROVEMENT = "improvement"
    KNOWLEDGE = "knowledge"


# 同期方式（SyncMode）。sync はhot pathで同期に呼ぶ。async は非同期に呼び、snapshotに結び付けて取り込む。anytime は途中結果を期限内に採用する。


# {
#   "責務": {"SyncMode": "判断機の呼出し方式の値を定義する。"},
#   "フィールド": {
#     "SYNC": "同期に呼ぶ（sync）",
#     "ASYNC": "非同期に呼び、snapshotに結び付けて取り込む（async）",
#     "ANYTIME": "途中結果を期限内に採用する（anytime）"
#   },
#   "補足": ["sync は期限内に終わる見込みが必要。", "macro は async のみ、actuation は sync のみ（検証で確認する）。"]
# }
class SyncMode(Enum):
    SYNC = "sync"
    ASYNC = "async"
    ANYTIME = "anytime"


# ゲームの種類（GameProfile）。手番制（turn_based）とリアルタイム（realtime）を表す。


# {
#   "責務": {"GameProfile": "ゲームの種類の値を定義する。未定義・不明な値は realtime に解決する。"},
#   "フィールド": {
#     "TURN_BASED": "手番制（turn_based）",
#     "REALTIME": "リアルタイム（realtime）"
#   },
#   "補足": ["resolve_game_profile で解決する。"]
# }
class GameProfile(Enum):
    TURN_BASED = "turn_based"
    REALTIME = "realtime"


# 関数 resolve_game_profile の戻り値で使う、安全側の既定のGame Profile。
# 未定義・不明な値は、この値（realtime）として扱う。
_DEFAULT_GAME_PROFILE = GameProfile.REALTIME


# 関数 resolve_game_profile の値の照合に使う、GameProfileの値から列挙子への対応。
_GAME_PROFILE_BY_VALUE = {profile.value: profile for profile in GameProfile}


# 判断機の宣言（JudgeDeclaration）。判断機の名前・層・同期方式・期限・想定の所要時間・モデル使用の有無を保持する。


# {
#   "責務": {"JudgeDeclaration": "判断機1件の宣言を不変の値として保持する。検証は validate_declaration が行う。"},
#   "フィールド": {
#     "name": "判断機の名前（空文字は不可）",
#     "layer": "属する層（JudgeLayer）",
#     "sync_mode": "同期方式（SyncMode）",
#     "deadline_ms": "期限の目安（ミリ秒、1以上）",
#     "expected_latency_ms": "想定の所要時間（ミリ秒、0以上）。実測ではなく宣言値",
#     "uses_model": "モデル（LLM/VLM/OCR等）を使うか"
#   },
#   "補足": ["frozen dataclassのため生成後は変更できない。"]
# }
@dataclass(frozen=True)
class JudgeDeclaration:
    name: str
    layer: JudgeLayer
    sync_mode: SyncMode
    deadline_ms: int
    expected_latency_ms: int
    uses_model: bool


# 関数 resolve_game_profile で宣言値を解決し、Game Profileを返す。


# {
#   "責務": "宣言されたゲームの種類を GameProfile に解決する。",
#   "処理": ["GameProfile の列挙子ならそのまま返す", "文字列の値が turn_based / realtime なら対応を返す", "None・不明な値は realtime を返す"],
#   "引数": {"declared": "宣言されたゲームの種類（GameProfile、文字列、またはNone）"},
#   "戻り値": {"GameProfile": "解決されたゲームの種類。不明な値は realtime"},
#   "副作用": [],
#   "エラー": {},
#   "補足": ["例外は投げない。未定義は安全側の realtime とする。"]
# }
def resolve_game_profile(declared: object) -> GameProfile:
    # GameProfile の列挙子が渡された場合は、そのまま返す。
    if isinstance(declared, GameProfile):
        return declared
    # 文字列の値（turn_based / realtime）以外、および None は安全側の既定値に解決する。
    if isinstance(declared, str):
        return _GAME_PROFILE_BY_VALUE.get(declared, _DEFAULT_GAME_PROFILE)
    return _DEFAULT_GAME_PROFILE


# 関数 validate_declaration で宣言の違反を集め、説明文の一覧を返す。


# {
#   "責務": "判断機の宣言が設計の規則に反していないかを検査する。",
#   "処理": ["name の空を検査する", "deadline_ms が1未満を検査する", "expected_latency_ms が0未満を検査する", "sync かつ想定時間が期限を超えるものを検査する", "actuation の sync 以外・モデル使用を検査する", "macro の async 以外を検査する"],
#   "引数": {"decl": "検査する判断機の宣言（JudgeDeclaration）"},
#   "戻り値": {"違反の説明": "違反の日本語の説明文の一覧。違反が無ければ []"},
#   "副作用": [],
#   "エラー": {},
#   "補足": ["例外は投げない。違反の有無は戻り値の長さで判定する。"]
# }
def validate_declaration(decl: JudgeDeclaration) -> list[str]:
    violations: list[str] = []
    # 空の名前（空白だけを含む名前を含む）は、判断機を特定できないため違反とする。
    if not decl.name or not decl.name.strip():
        violations.append("name が空です。")
    # 期限の目安は1ミリ秒以上である必要がある。
    if decl.deadline_ms < 1:
        violations.append(f"deadline_ms が 1 未満です（{decl.deadline_ms}）。")
    # 想定の所要時間は、層・同期方式に関係なく0ミリ秒以上である必要がある。
    if decl.expected_latency_ms < 0:
        violations.append(
            f"expected_latency_ms が 0 未満です（{decl.expected_latency_ms}）。"
        )
    # 同期呼出しは、想定の所要時間が期限内に収まる必要がある。
    if decl.sync_mode is SyncMode.SYNC and decl.expected_latency_ms > decl.deadline_ms:
        violations.append(
            f"sync の想定時間（{decl.expected_latency_ms}ms）が期限（{decl.deadline_ms}ms）を超えています。"
        )
    # 実操作は、同期・決定的で、モデルを使わない必要がある。
    if decl.layer is JudgeLayer.ACTUATION:
        if decl.sync_mode is not SyncMode.SYNC:
            violations.append("actuation の判断機は sync である必要があります。")
        if decl.uses_model:
            violations.append("actuation の判断機はモデルを使えません。")
    # マクロ判断は、非同期である必要がある。
    if decl.layer is JudgeLayer.MACRO and decl.sync_mode is not SyncMode.ASYNC:
        violations.append("macro の判断機は async である必要があります。")
    return violations


# クラス JudgeRegistry は、宣言済みの判断機を名前で登録し、未宣言の判断機を拒否する登録簿。


# {
#   "責務": {"JudgeRegistry": "判断機の宣言を登録し、未宣言の名前を拒否する。"},
#   "フィールド": {
#     "_declarations": "登録済みの判断機の宣言（名前から宣言への対応）"
#   },
#   "補足": ["同じ名前の再登録は拒否する。", "登録時に validate_declaration で検証する。"]
# }
class JudgeRegistry:
    def __init__(self) -> None:
        # 登録済みの宣言を名前で引けるように保持する。
        self._declarations: dict[str, JudgeDeclaration] = {}

    # メソッド register は、検証に通った宣言を登録する。

    # {
    #   "責務": "判断機の宣言を検証したうえで登録簿へ追加する。",
    #   "処理": ["validate_declaration で違反を集める", "違反があれば ValueError", "同じ名前が登録済みなら ValueError", "登録簿へ追加する"],
    #   "引数": {"decl": "登録する判断機の宣言（JudgeDeclaration）"},
    #   "戻り値": [],
    #   "副作用": {"_declarations": "宣言を1件追加する"},
    #   "エラー": {"ValueError": "宣言に違反がある、または同じ名前が登録済み"},
    #   "補足": ["違反の内容は例外メッセージに含める。"]
    # }
    def register(self, decl: JudgeDeclaration) -> None:
        violations = validate_declaration(decl)
        if violations:
            raise ValueError(
                f"判断機 {decl.name!r} の宣言に違反があります: {' '.join(violations)}"
            )
        if decl.name in self._declarations:
            raise ValueError(f"判断機 {decl.name!r} は既に登録されています。")
        self._declarations[decl.name] = decl

    # メソッド require は、宣言済みの判断機を名前で取得する。

    # {
    #   "責務": "宣言の無い判断機を拒否し、宣言済みの判断機だけを返す。",
    #   "処理": ["名前で登録簿を引く", "未登録なら KeyError"],
    #   "引数": {"name": "取得する判断機の名前"},
    #   "戻り値": {"JudgeDeclaration": "登録済みの判断機の宣言"},
    #   "副作用": [],
    #   "エラー": {"KeyError": "未宣言の名前"},
    #   "補足": []
    # }
    def require(self, name: str) -> JudgeDeclaration:
        # 未宣言の判断機は、期限の見えない呼出しになるため拒否する。
        if name not in self._declarations:
            raise KeyError(f"判断機 {name!r} は宣言されていません。")
        return self._declarations[name]

    # メソッド declared_names は、登録済みの判断機の名前を名前順に返す。

    # {
    #   "責務": "登録済みの判断機の名前の一覧を安定した順序で返す。",
    #   "処理": ["登録済みの名前を集める", "名前順に並べて返す"],
    #   "引数": {},
    #   "戻り値": {"名前の一覧": "登録済みの判断機の名前（名前順）"},
    #   "副作用": [],
    #   "エラー": {},
    #   "補足": []
    # }
    def declared_names(self) -> list[str]:
        return sorted(self._declarations)


# 関数 find_model_calls_from_actuation は、実操作の層からモデルを使う判断機への呼出しの辺を返す。


# {
#   "責務": "実操作から、モデルを使う判断機への依存を見つける。",
#   "処理": ["各辺の両端を登録簿で引く（未登録は KeyError）", "呼出元が actuation かつ呼出先が uses_model の辺を集める"],
#   "引数": {
#     "registry": "判断機の登録簿（JudgeRegistry）",
#     "edges": "呼出しの辺の一覧。各要素は (呼出元の名前, 呼出先の名前)"
#   },
#   "戻り値": {"違反の辺": "呼出元が actuation、呼出先が uses_model の辺の一覧（(呼出元, 呼出先)）"},
#   "副作用": [],
#   "エラー": {"KeyError": "辺の名前が登録簿に無い"},
#   "補足": ["辺の一覧は呼出し元の解析結果から呼出し側が作る。"]
# }
def find_model_calls_from_actuation(
    registry: JudgeRegistry, edges: Iterable[tuple[str, str]]
) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for caller_name, callee_name in edges:
        # 両端とも登録簿で引き、未宣言の名前は KeyError にする。
        caller = registry.require(caller_name)
        callee = registry.require(callee_name)
        if caller.layer is JudgeLayer.ACTUATION and callee.uses_model:
            found.append((caller_name, callee_name))
    return found
