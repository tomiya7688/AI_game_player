"""Issue #553: 認識手法の信頼度プロファイルと、証拠の相関グループ化。

同じ画面を複数の手法で読んだ結果が同じ出所かを判定し、信頼度の由来（宣言・実測・校正）を区別します。
画面もOS入力も扱わない純粋な部品です。値は呼出し側が渡し、無い値は不明のまま返します。
"""

from dataclasses import dataclass
from enum import Enum
from hashlib import sha256
from math import isfinite

from ai_game_player.knowledge_scope import validate_identifier

# 信頼度プロファイルと証拠の上限。超えたら黙って切り捨てず ValueError にする。
MAX_PROFILES = 256
MAX_EVIDENCE = 256
PROFILE_SCHEMA = "method-reliability-profile/v1"
EVIDENCE_SCHEMA = "method-evidence/v1"


# {
#   "責務": {"_require_real": "数値が有限の実数（bool除く）であることを検査する"},
#   "処理": ["型がintかfloatかを確かめ、NaNと無限大を拒否する", "floatに収まらない整数も同じ扱いにする"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型または有限性が不正"}
# }
def _require_real(value: object, name: str) -> None:
    if type(value) not in (int, float):
        raise ValueError(f"{name} must be a finite number")
    try:
        finite = isfinite(value)
    except OverflowError:
        # 巨大な整数はfloat化できない。呼出し側がValueErrorだけを扱えるようにそろえる
        finite = False
    if not finite:
        raise ValueError(f"{name} must be a finite number")


# {
#   "責務": {"_require_unit": "0以上1以下の有限実数であることを検査する"},
#   "処理": ["有限実数か確かめた後、範囲を比べる"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型または範囲が不正"}
# }
def _require_unit(value: object, name: str) -> None:
    _require_real(value, name)
    if not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1")


# {
#   "責務": {"_require_nonnegative_real": "0以上の有限実数であることを検査する"},
#   "処理": ["有限実数か確かめた後、0未満を拒否する"],
#   "引数": {"value": "検査する値", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型または範囲が不正"}
# }
def _require_nonnegative_real(value: object, name: str) -> None:
    _require_real(value, name)
    if value < 0:
        raise ValueError(f"{name} must not be negative")


# {
#   "責務": {"_require_int_at_least": "指定の下限以上の整数（bool除く）であることを検査する"},
#   "処理": ["型がintそのものかを確かめ、下限と比べる"],
#   "引数": {"value": "検査する値", "minimum": "下限", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "型または下限が不正"}
# }
def _require_int_at_least(value: object, minimum: int, name: str) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an int >= {minimum}")


# {
#   "責務": {"_optional_identifier": "指定がある時だけ識別子として検査する"},
#   "処理": ["Noneは検査せず通し、値があれば validate_identifier に渡す"],
#   "引数": {"value": "検査する値またはNone", "name": "エラーに出す項目名"},
#   "戻り値": [],
#   "エラー": {"ValueError": "識別子の形式や認証情報の混入"}
# }
def _optional_identifier(value: object, name: str) -> None:
    if value is not None:
        validate_identifier(value, name)


# {
#   "責務": {"_method_payload": "手法の5項目を辞書にする"},
#   "処理": ["各フィールドをそのままキーに入れる"],
#   "引数": {"method": "手法の識別情報"},
#   "戻り値": {"dict": "手法の5項目"}
# }
def _method_payload(method: "MethodKey") -> dict[str, str | None]:
    return {
        "method_id": method.method_id,
        "method_version": method.method_version,
        "source_id": method.source_id,
        "model_id": method.model_id,
        "preprocessing_id": method.preprocessing_id,
    }


# {
#   "責務": {"TaskCategory": "認識が扱う問題の種類を固定語彙で表す"},
#   "フィールド": {"TEXT": "文字", "NUMERIC": "数値", "ICON": "アイコン", "REGION": "領域", "SCENE": "場面", "TRANSITION": "画面遷移", "SEMANTIC": "意味判定", "ACTION_SELECTION": "行動選択"}
# }
class TaskCategory(str, Enum):
    TEXT = "text"
    NUMERIC = "numeric"
    ICON = "icon"
    REGION = "region"
    SCENE = "scene"
    TRANSITION = "transition"
    SEMANTIC = "semantic"
    ACTION_SELECTION = "action_selection"


# {
#   "責務": {"ReliabilityKind": "信頼度の値がどの由来かを示す"},
#   "フィールド": {"DECLARED": "事前に決めた値（測っていない）", "MEASURED": "実測値（確率ではない）", "CALIBRATED": "校正の版がある実測値（確率として扱える）", "UNKNOWN": "該当プロファイルなし"}
# }
class ReliabilityKind(str, Enum):
    DECLARED = "declared"
    MEASURED = "measured"
    CALIBRATED = "calibrated"
    UNKNOWN = "unknown"


# {
#   "責務": {"MethodKey": "手法の同一性を版・モデル・前処理まで含めて表す"},
#   "フィールド": {"method_id": "手法ID", "method_version": "版", "source_id": "提供元", "model_id": "モデルID（任意）", "preprocessing_id": "前処理ID（任意）"}
# }
@dataclass(frozen=True, slots=True)
class MethodKey:
    method_id: str
    method_version: str
    source_id: str
    model_id: str | None = None
    preprocessing_id: str | None = None

    # {
    #   "責務": {"__post_init__": "手法の全識別子を検査する"},
    #   "処理": ["必須の3項目と任意の2項目を validate_identifier で検査する"],
    #   "引数": {"self": "構築中の手法キー"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "識別子の形式が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.method_id, "method_id")
        validate_identifier(self.method_version, "method_version")
        validate_identifier(self.source_id, "source_id")
        _optional_identifier(self.model_id, "model_id")
        _optional_identifier(self.preprocessing_id, "preprocessing_id")


# {
#   "責務": {"MethodReliabilityProfile": "手法・問題種別・場面ごとの信頼度と計測の出どころを保持する"},
#   "フィールド": {"method": "手法キー", "task": "問題種別", "base_reliability": "宣言値", "game_id/scene_id": "適用範囲（Noneは全体）", "measured_reliability": "実測値", "sample_count": "実測の件数", "calibration_id": "校正版", "latency_ms": "時間", "cost_units": "費用"}
# }
@dataclass(frozen=True, slots=True)
class MethodReliabilityProfile:
    method: MethodKey
    task: TaskCategory
    base_reliability: float
    game_id: str | None = None
    scene_id: str | None = None
    measured_reliability: float | None = None
    sample_count: int = 0
    calibration_id: str | None = None
    latency_ms: float | None = None
    cost_units: float | None = None

    # {
    #   "責務": {"__post_init__": "信頼度プロファイルの整合性を検査する"},
    #   "処理": ["型と範囲を確かめ、場面に対するゲーム必須、件数と実測の対応、校正版と実測の対応を検査する"],
    #   "引数": {"self": "構築中のプロファイル"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・範囲・組み合わせが不正"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.method, MethodKey):
            raise ValueError("method must be a MethodKey")
        if not isinstance(self.task, TaskCategory):
            raise ValueError("task must be a TaskCategory")
        _require_unit(self.base_reliability, "base_reliability")
        _optional_identifier(self.game_id, "game_id")
        _optional_identifier(self.scene_id, "scene_id")
        if self.scene_id is not None and self.game_id is None:
            raise ValueError("scene_id requires game_id")
        if self.measured_reliability is not None:
            _require_unit(self.measured_reliability, "measured_reliability")
            _require_int_at_least(self.sample_count, 1, "sample_count")
        elif self.sample_count != 0 or type(self.sample_count) is not int:
            raise ValueError("sample_count must be 0 without a measured value")
        _optional_identifier(self.calibration_id, "calibration_id")
        if self.calibration_id is not None and self.measured_reliability is None:
            raise ValueError("calibration_id requires a measured value")
        if self.latency_ms is not None:
            _require_nonnegative_real(self.latency_ms, "latency_ms")
        if self.cost_units is not None:
            _require_nonnegative_real(self.cost_units, "cost_units")

    # {
    #   "責務": {"to_dict": "プロファイルの全フィールドを辞書にする"},
    #   "処理": ["schemaを先頭に入れ、列挙型は値の文字列で出す"],
    #   "引数": {"self": "プロファイル"},
    #   "戻り値": {"dict": "全フィールドを含む辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "schema": PROFILE_SCHEMA,
            "method": _method_payload(self.method),
            "task": self.task.value,
            "base_reliability": self.base_reliability,
            "game_id": self.game_id,
            "scene_id": self.scene_id,
            "measured_reliability": self.measured_reliability,
            "sample_count": self.sample_count,
            "calibration_id": self.calibration_id,
            "latency_ms": self.latency_ms,
            "cost_units": self.cost_units,
        }


# {
#   "責務": {"ResolvedReliability": "検索結果の信頼度と、その元になったプロファイルを返す"},
#   "フィールド": {"kind": "値の由来", "value": "信頼度（不明時はNone）", "profile": "元のプロファイル（不明時はNone）"}
# }
@dataclass(frozen=True, slots=True)
class ResolvedReliability:
    kind: ReliabilityKind
    value: float | None
    profile: MethodReliabilityProfile | None

    # {
    #   "責務": {"__post_init__": "由来・値・プロファイルが矛盾する検索結果を作らせない"},
    #   "処理": ["プロファイルが無ければ不明かつ値なしだけを許す", "プロファイルがあれば、そこから導いた由来と値に一致することを確かめる"],
    #   "引数": {"self": "構築中の検索結果"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型が不正、または由来・値・プロファイルが対応しない"}
    # }
    def __post_init__(self) -> None:
        if not isinstance(self.kind, ReliabilityKind):
            raise ValueError("kind must be a ReliabilityKind")
        if self.profile is None:
            expected = (ReliabilityKind.UNKNOWN, None)
        elif isinstance(self.profile, MethodReliabilityProfile):
            expected = _profile_reliability(self.profile)
        else:
            raise ValueError("profile must be a MethodReliabilityProfile or None")
        if self.value is not None:
            _require_unit(self.value, "value")
        if (self.kind, self.value) != expected:
            raise ValueError("kind and value must match the profile")


# {
#   "責務": {"_profile_reliability": "プロファイルから信頼度の由来と値を決める"},
#   "処理": ["実測が無ければ宣言値を返す", "実測があれば校正版の有無で由来を分ける"],
#   "引数": {"profile": "信頼度プロファイル"},
#   "戻り値": {"tuple": "由来と値"}
# }
def _profile_reliability(
    profile: MethodReliabilityProfile,
) -> tuple[ReliabilityKind, float]:
    if profile.measured_reliability is None:
        return ReliabilityKind.DECLARED, profile.base_reliability
    kind = (
        ReliabilityKind.CALIBRATED
        if profile.calibration_id is not None
        else ReliabilityKind.MEASURED
    )
    return kind, profile.measured_reliability


# {
#   "責務": {"MethodReliabilityTable": "版付きの信頼度表を保持し、手法・問題・場面で検索する"},
#   "フィールド": {"version": "表の版", "profiles": "信頼度プロファイルの不変列（最大256件）"}
# }
@dataclass(frozen=True, slots=True)
class MethodReliabilityTable:
    version: str
    profiles: tuple[MethodReliabilityProfile, ...]

    # {
    #   "責務": {"__post_init__": "表の版・件数・重複を検査する"},
    #   "処理": ["版を検査し、tupleで256件以下か、(手法,問題,ゲーム,場面)が重複しないかを確かめる"],
    #   "引数": {"self": "構築中の表"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・件数超過・重複"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.version, "version")
        if type(self.profiles) is not tuple:
            raise ValueError("profiles must be a tuple")
        if len(self.profiles) > MAX_PROFILES:
            raise ValueError(f"profiles must not exceed {MAX_PROFILES} entries")
        keys: set[tuple[object, ...]] = set()
        for profile in self.profiles:
            if not isinstance(profile, MethodReliabilityProfile):
                raise ValueError("profiles must contain MethodReliabilityProfile only")
            key = (profile.method, profile.task, profile.game_id, profile.scene_id)
            if key in keys:
                raise ValueError("duplicate profile for method, task and scope")
            keys.add(key)

    # {
    #   "責務": {"resolve": "手法・問題・場面に最も近い信頼度を返す"},
    #   "処理": ["場面→ゲーム→全体の順に、5項目と問題が一致する最初のプロファイルを探す", "無ければ不明を返す"],
    #   "引数": {"method": "手法キー", "task": "問題種別", "game_id": "ゲームID（任意）", "scene_id": "場面ID（任意）"},
    #   "戻り値": {"ResolvedReliability": "由来・値・元プロファイル"},
    #   "エラー": {"ValueError": "型・識別子が不正、またはgame_idなしのscene_id"}
    # }
    def resolve(
        self,
        method: MethodKey,
        task: TaskCategory,
        *,
        game_id: str | None = None,
        scene_id: str | None = None,
    ) -> ResolvedReliability:
        if not isinstance(method, MethodKey):
            raise ValueError("method must be a MethodKey")
        if not isinstance(task, TaskCategory):
            raise ValueError("task must be a TaskCategory")
        _optional_identifier(game_id, "game_id")
        _optional_identifier(scene_id, "scene_id")
        if scene_id is not None and game_id is None:
            raise ValueError("scene_id requires game_id")
        # 検索順。重複する候補（game_idがNoneのときなど）は一度だけ調べる
        scopes = list(
            dict.fromkeys([(game_id, scene_id), (game_id, None), (None, None)])
        )
        for scope in scopes:
            for profile in self.profiles:
                if (
                    profile.method == method
                    and profile.task == task
                    and (profile.game_id, profile.scene_id) == scope
                ):
                    return ResolvedReliability(*_profile_reliability(profile), profile)
        # 該当なしは0や0.5で埋めず、不明として返す
        return ResolvedReliability(ReliabilityKind.UNKNOWN, None, None)


# {
#   "責務": {"MethodEvidence": "1つの手法が1つの画面・問題について返した結果の参照情報"},
#   "フィールド": {"evidence_id": "元の結果の参照ID", "method": "手法キー", "task": "問題種別", "game_id/scene_id": "適用範囲", "frame_generation/turn/captured_at_ns": "世代・手番・取得時刻", "frame_id": "画面ID（任意）", "score": "手法の自己申告値（任意）", "calibration_id": "校正版（任意）", "roi": "領域 (left, top, width, height)（任意）", "correlation_id": "相関ID（任意）", "cost_ms": "時間（任意）"}
# }
@dataclass(frozen=True, slots=True)
class MethodEvidence:
    evidence_id: str
    method: MethodKey
    task: TaskCategory
    game_id: str
    scene_id: str
    frame_generation: int
    turn: int
    captured_at_ns: int
    frame_id: str | None = None
    score: float | None = None
    calibration_id: str | None = None
    roi: tuple[int, int, int, int] | None = None
    correlation_id: str | None = None
    cost_ms: float | None = None

    # {
    #   "責務": {"__post_init__": "証拠の全項目を検査する"},
    #   "処理": ["識別子・整数・範囲を確かめ、校正版はscoreがある時だけ、roiは4整数の範囲内だけ許す"],
    #   "引数": {"self": "構築中の証拠"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・範囲・組み合わせが不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.evidence_id, "evidence_id")
        if not isinstance(self.method, MethodKey):
            raise ValueError("method must be a MethodKey")
        if not isinstance(self.task, TaskCategory):
            raise ValueError("task must be a TaskCategory")
        validate_identifier(self.game_id, "game_id")
        validate_identifier(self.scene_id, "scene_id")
        _require_int_at_least(self.frame_generation, 0, "frame_generation")
        _require_int_at_least(self.turn, 0, "turn")
        _require_int_at_least(self.captured_at_ns, 0, "captured_at_ns")
        _optional_identifier(self.frame_id, "frame_id")
        if self.score is not None:
            _require_unit(self.score, "score")
        _optional_identifier(self.calibration_id, "calibration_id")
        if self.calibration_id is not None and self.score is None:
            raise ValueError("calibration_id requires a score")
        if self.roi is not None:
            if type(self.roi) is not tuple or len(self.roi) != 4:
                raise ValueError("roi must be a tuple of four ints")
            for item in self.roi:
                if type(item) is not int:
                    raise ValueError("roi must be a tuple of four ints")
            left, top, width, height = self.roi
            if left < 0 or top < 0 or width < 1 or height < 1:
                raise ValueError("roi needs left/top >= 0 and width/height >= 1")
        _optional_identifier(self.correlation_id, "correlation_id")
        if self.cost_ms is not None:
            _require_nonnegative_real(self.cost_ms, "cost_ms")

    # {
    #   "責務": {"declares_calibration": "呼出し側がscoreの校正版を申告しているかを返す"},
    #   "処理": ["校正版の指定の有無だけを見る", "校正の真偽はここでは確かめない"],
    #   "引数": {"self": "証拠"},
    #   "戻り値": {"bool": "校正版の申告があれば真"}
    # }
    @property
    def declares_calibration(self) -> bool:
        return self.calibration_id is not None

    # {
    #   "責務": {"to_dict": "証拠の全フィールドを辞書にする"},
    #   "処理": ["schemaを先頭に入れ、領域はJSONで扱える列にする"],
    #   "引数": {"self": "証拠"},
    #   "戻り値": {"dict": "全フィールドを含む辞書"}
    # }
    def to_dict(self) -> dict[str, object]:
        return {
            "schema": EVIDENCE_SCHEMA,
            "evidence_id": self.evidence_id,
            "method": _method_payload(self.method),
            "task": self.task.value,
            "game_id": self.game_id,
            "scene_id": self.scene_id,
            "frame_generation": self.frame_generation,
            "turn": self.turn,
            "captured_at_ns": self.captured_at_ns,
            "frame_id": self.frame_id,
            "score": self.score,
            "calibration_id": self.calibration_id,
            "roi": None if self.roi is None else list(self.roi),
            "correlation_id": self.correlation_id,
            "cost_ms": self.cost_ms,
        }


# {
#   "責務": {"CorrelationGroup": "同じ出所とみなした証拠の集まり"},
#   "フィールド": {"correlation_id": "グループID", "evidence_ids": "所属する証拠IDの昇順列"}
# }
@dataclass(frozen=True, slots=True)
class CorrelationGroup:
    correlation_id: str
    evidence_ids: tuple[str, ...]

    # {
    #   "責務": {"__post_init__": "グループIDと証拠ID列の形式を検査する"},
    #   "処理": ["IDを検査し、証拠ID列が空でなく厳密な昇順かを確かめる"],
    #   "引数": {"self": "構築中のグループ"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・識別子・順序が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.correlation_id, "correlation_id")
        if type(self.evidence_ids) is not tuple or not self.evidence_ids:
            raise ValueError("evidence_ids must be a non-empty tuple")
        for evidence_id in self.evidence_ids:
            validate_identifier(evidence_id, "evidence_id")
        if any(a >= b for a, b in zip(self.evidence_ids, self.evidence_ids[1:])):
            raise ValueError("evidence_ids must be strictly ascending")


# {
#   "責務": {"CorrelationResult": "グループ化の結果と、世代違いで除外した証拠を保持する"},
#   "フィールド": {"groups": "相関グループ（先頭の証拠IDの昇順）", "stale_ids": "世代違いの証拠IDの昇順"}
# }
@dataclass(frozen=True, slots=True)
class CorrelationResult:
    groups: tuple[CorrelationGroup, ...]
    stale_ids: tuple[str, ...]

    # {
    #   "責務": {"__post_init__": "結果の型と並び順を検査する"},
    #   "処理": ["groupsの型と先頭IDの昇順、stale_idsの型と昇順を確かめる"],
    #   "引数": {"self": "構築中の結果"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型・識別子・順序が不正"}
    # }
    def __post_init__(self) -> None:
        if type(self.groups) is not tuple:
            raise ValueError("groups must be a tuple")
        for group in self.groups:
            if not isinstance(group, CorrelationGroup):
                raise ValueError("groups must contain CorrelationGroup only")
        heads = [group.evidence_ids[0] for group in self.groups]
        if any(a >= b for a, b in zip(heads, heads[1:])):
            raise ValueError("groups must be ordered by their first evidence_id")
        if type(self.stale_ids) is not tuple:
            raise ValueError("stale_ids must be a tuple")
        for evidence_id in self.stale_ids:
            validate_identifier(evidence_id, "stale_id")
        if any(a >= b for a, b in zip(self.stale_ids, self.stale_ids[1:])):
            raise ValueError("stale_ids must be strictly ascending")


# {
#   "責務": {"_find_root": "素集合の根を探す"},
#   "処理": ["親を2段ずつ縮めながら根まで進む"],
#   "引数": {"parent": "親の配列", "index": "探す要素の番号"},
#   "戻り値": {"int": "根の番号"}
# }
def _find_root(parent: list[int], index: int) -> int:
    while parent[index] != index:
        parent[index] = parent[parent[index]]
        index = parent[index]
    return index


# {
#   "責務": {"_linked": "2件の証拠が同じ出所かを判定する"},
#   "処理": ["相関ID一致、同じ画面かつ同じモデルまたは同じ手法、画面なし同手番同手法の3条件のいずれかを確かめる"],
#   "引数": {"a": "証拠", "b": "証拠"},
#   "戻り値": {"bool": "同じ出所とみなせる時は真"}
# }
def _linked(a: MethodEvidence, b: MethodEvidence) -> bool:
    if a.correlation_id is not None and a.correlation_id == b.correlation_id:
        return True
    if (
        a.frame_id is not None
        and a.frame_id == b.frame_id
        and a.game_id == b.game_id
        and a.scene_id == b.scene_id
    ):
        if a.method.model_id is not None and a.method.model_id == b.method.model_id:
            return True
        if a.method.method_id == b.method.method_id:
            return True
    if (
        a.frame_id is None
        and b.frame_id is None
        and a.turn == b.turn
        and a.method == b.method
    ):
        return True
    return False


# {
#   "責務": {"group_evidence": "同じ出所とみなせる証拠をまとめ、古い世代の証拠を分けて返す"},
#   "処理": ["入力を検査し、現在世代以外をstale_idsへ分ける", "残りを union-find で連結成分にまとめ、 グループIDを決める", "入力順に依存しないよう、証拠IDとグループを昇順に並べる"],
#   "引数": {"evidence": "MethodEvidenceのtuple（最大256件）", "current_frame_generation": "現在の画面世代"},
#   "戻り値": {"CorrelationResult": "グループと世代違いのID"},
#   "エラー": {"ValueError": "型・件数超過・証拠ID重複"}
# }
def group_evidence(
    evidence: tuple[MethodEvidence, ...], *, current_frame_generation: int
) -> CorrelationResult:
    if type(evidence) is not tuple:
        raise ValueError("evidence must be a tuple")
    if len(evidence) > MAX_EVIDENCE:
        raise ValueError(f"evidence must not exceed {MAX_EVIDENCE} entries")
    _require_int_at_least(current_frame_generation, 0, "current_frame_generation")
    seen: set[str] = set()
    for item in evidence:
        if not isinstance(item, MethodEvidence):
            raise ValueError("evidence must contain MethodEvidence only")
        if item.evidence_id in seen:
            raise ValueError("duplicate evidence_id")
        seen.add(item.evidence_id)

    stale_ids = tuple(
        sorted(
            item.evidence_id
            for item in evidence
            if item.frame_generation != current_frame_generation
        )
    )
    current = [
        item for item in evidence if item.frame_generation == current_frame_generation
    ]

    # 同じ出所の証拠どうしを素集合でつなぐ。推移的に連結される
    parent = list(range(len(current)))
    for i in range(len(current)):
        for j in range(i + 1, len(current)):
            if _linked(current[i], current[j]):
                root_i = _find_root(parent, i)
                root_j = _find_root(parent, j)
                if root_i != root_j:
                    parent[max(root_i, root_j)] = min(root_i, root_j)

    members_by_root: dict[int, list[int]] = {}
    for index in range(len(current)):
        members_by_root.setdefault(_find_root(parent, index), []).append(index)

    # 申告された相関ID。自動生成のIDが同じ値になると、別の出所が一つに見える
    declared = {item.correlation_id for item in evidence if item.correlation_id}
    groups: list[CorrelationGroup] = []
    for members in members_by_root.values():
        ids = sorted(current[index].evidence_id for index in members)
        # 仲間が相関IDを持つなら最小値を使い、無ければ証拠ID列から決定的に作る
        correlation_ids = sorted(
            current[index].correlation_id
            for index in members
            if current[index].correlation_id is not None
        )
        if correlation_ids:
            group_id = correlation_ids[0]
        else:
            digest = sha256("\n".join(ids).encode("utf-8")).hexdigest()
            group_id = "corr-" + digest[:32]
            # 以前の結果のIDが別の証拠に申告されていたら、決定的に別のIDへ進める
            while group_id in declared:
                group_id = "corr-" + sha256(group_id.encode("utf-8")).hexdigest()[:32]
        groups.append(CorrelationGroup(group_id, tuple(ids)))
    groups.sort(key=lambda group: group.evidence_ids[0])
    return CorrelationResult(tuple(groups), stale_ids)
