from dataclasses import dataclass
from typing import Any

from ai_game_player.perceptual_hasher import PerceptualHasher
from ai_game_player.screen_capture import ScreenFrame

# 初期しきい値。同一ゲームのfixtureで調整するまでの暫定値（設計書の未決事項を参照）。
FINGERPRINT_MIN_SIMILARITY = 0.80
DHASH_MATCH_SIMILARITY = 0.90
DHASH_REJECT_SIMILARITY = 0.75


# {
#   "責務": "1段のcascade判定の結果（段の名前、類似度、判定）を保持する",
#   "フィールド": {
#     "name": "段の名前（fingerprint / dhash / ssim）",
#     "score": "類似度。実行していない段はNone",
#     "decision": "pass / accept / reject / ambiguous / skipped / not_implemented のいずれか"
#   },
#   "補足": "Provider confidenceとは別の画像照合上の値である"
# }
@dataclass(frozen=True)
class CascadeStage:
    name: str
    score: float | None
    decision: str

    # {
    #   "責務": "段の結果を辞書にする",
    #   "処理": "全フィールドをそのまま辞書へ写す",
    #   "引数": [],
    #   "戻り値": ["dict[str, Any]: name, score, decision"]
    # }
    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "score": self.score, "decision": self.decision}


# {
#   "責務": "既知UIの照合に使う参照値（4x4明るさfingerprintと任意のdHash）を保持する",
#   "フィールド": {
#     "fingerprint": "格子の明るさを16進1桁ずつ並べた文字列。長さはgrid * grid",
#     "dhash": "参照画像のdHash（16桁の16進）。Noneなら知覚照合段を実行できない",
#     "grid": "fingerprintの格子の一辺（2以上）"
#   },
#   "補足": "dhashを持たない参照は、安全側としてundecidedになる"
# }
@dataclass(frozen=True)
class UiCascadeReference:
    fingerprint: str
    dhash: str | None = None
    grid: int = 4

    # {
    #   "責務": "参照値の形式が正しいことを生成時に保証する",
    #   "処理": "gridが2以上か、fingerprintが長さgrid*gridの16進文字列か、dhashが16桁の16進かを確かめる",
    #   "引数": [],
    #   "戻り値": ["None: 不正なら ValueError を送出する"]
    # }
    def __post_init__(self) -> None:
        if self.grid < 2:
            raise ValueError("fingerprint grid must be at least 2")
        if len(self.fingerprint) != self.grid * self.grid or not _is_hex(
            self.fingerprint
        ):
            raise ValueError("fingerprint must contain grid * grid hexadecimal digits")
        if self.dhash is not None and (
            len(self.dhash) != 16 or not _is_hex(self.dhash)
        ):
            raise ValueError("dhash must contain 16 hexadecimal characters")


# {
#   "責務": "cascade全体の判定（match / no_match / undecided）と理由、段ごとのevidenceを返す",
#   "フィールド": {
#     "status": "match: 既知UIと一致 / no_match: 一致しないと確定 / undecided: 確定できず呼出し側がfallbackする",
#     "reason": "判定理由の短い識別子",
#     "stages": "実行した段の列（先頭から順）"
#   },
#   "補足": "undecidedとno_matchは別物で、undecidedは既存の汎用検出器・embedding経路へ回す"
# }
@dataclass(frozen=True)
class UiCascadeDecision:
    status: str
    reason: str
    stages: tuple[CascadeStage, ...]

    # {
    #   "責務": "判定結果をログ・Trace向けの辞書にする",
    #   "処理": "status、reason、各段のto_dictを並べる",
    #   "引数": [],
    #   "戻り値": ["dict[str, Any]: status, reason, stages"]
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "stages": [stage.to_dict() for stage in self.stages],
        }


# {
#   "責務": "安い順に段を試し、既知UIの一致を確定できる時だけmatchを返すcascadeを提供する",
#   "処理": "1 fingerprint段で明らかに違うものを除き、2 dHash段で一致・不一致を判定し、3 SSIM段は未実装としてundecidedへ落とす",
#   "フィールド": {
#     "hasher": "dHashを計算・比較するPerceptualHasher"
#   },
#   "補足": "fingerprintだけでは一致と確定しない（fail-closed）。実行経路へは接続しない"
# }
class KnownUiCascade:
    def __init__(self, hasher: PerceptualHasher | None = None) -> None:
        self.hasher = hasher or PerceptualHasher()

    # {
    #   "責務": "bbox内が参照の既知UIと一致するかを段ごとに判定する",
    #   "処理": "bboxを検証し、fingerprint段で下限未満を即no_match、dHash段で一致・不一致を確定、dHashが無いか中間値ならundecidedにする",
    #   "引数": [
    #     "frame: 対象の画面",
    #     "bbox: (left, top, width, height)、画面内の正の矩形",
    #     "reference: 参照のfingerprintと任意のdHash"
    #   ],
    #   "戻り値": ["UiCascadeDecision: 判定、理由、段ごとのevidence"]
    # }
    def decide(
        self,
        frame: ScreenFrame,
        bbox: tuple[int, int, int, int],
        reference: UiCascadeReference,
    ) -> UiCascadeDecision:
        try:
            _validate_bbox(frame, bbox)
        except ValueError:
            return UiCascadeDecision("undecided", "invalid_region", ())

        fingerprint_score = fingerprint_similarity(
            reference.fingerprint,
            brightness_fingerprint(frame, bbox, reference.grid),
        )
        if fingerprint_score < FINGERPRINT_MIN_SIMILARITY:
            stage = CascadeStage("fingerprint", fingerprint_score, "reject")
            return UiCascadeDecision("no_match", "fingerprint_below_min", (stage,))
        fingerprint_stage = CascadeStage("fingerprint", fingerprint_score, "pass")

        if reference.dhash is None:
            skipped = CascadeStage("dhash", None, "skipped")
            return UiCascadeDecision(
                "undecided", "no_perceptual_reference", (fingerprint_stage, skipped)
            )

        dhash_score = self.hasher.similarity(
            reference.dhash, self.hasher.hash_region(frame, bbox)
        )
        if dhash_score >= DHASH_MATCH_SIMILARITY:
            dhash_stage = CascadeStage("dhash", dhash_score, "accept")
            return UiCascadeDecision(
                "match", "dhash_accept", (fingerprint_stage, dhash_stage)
            )
        if dhash_score <= DHASH_REJECT_SIMILARITY:
            dhash_stage = CascadeStage("dhash", dhash_score, "reject")
            return UiCascadeDecision(
                "no_match", "dhash_reject", (fingerprint_stage, dhash_stage)
            )

        dhash_stage = CascadeStage("dhash", dhash_score, "ambiguous")
        ssim_stage = CascadeStage("ssim", None, "not_implemented")
        return UiCascadeDecision(
            "undecided",
            "ssim_not_implemented",
            (fingerprint_stage, dhash_stage, ssim_stage),
        )


# {
#   "責務": "bbox内を格子で標本化した明るさfingerprintを作る（UiRecognitionMemoryと同じ式）",
#   "処理": "各格子の中心画素の輝度を求め、16段階へ量子化して16進1桁ずつ連結する",
#   "引数": [
#     "frame: 対象の画面",
#     "bbox: (left, top, width, height)、画面内の正の矩形",
#     "grid: 格子の一辺"
#   ],
#   "戻り値": ["str: grid * grid 桁の16進文字列"]
# }
def brightness_fingerprint(
    frame: ScreenFrame, bbox: tuple[int, int, int, int], grid: int = 4
) -> str:
    _validate_bbox(frame, bbox)
    left, top, width, height = bbox
    values: list[str] = []
    for grid_y in range(grid):
        y = min(frame.height - 1, top + ((2 * grid_y + 1) * height) // (2 * grid))
        for grid_x in range(grid):
            x = min(frame.width - 1, left + ((2 * grid_x + 1) * width) // (2 * grid))
            offset = (y * frame.width + x) * 4
            blue, green, red = frame.bgra[offset : offset + 3]
            brightness = (red * 299 + green * 587 + blue * 114) // 1000
            values.append(format(min(15, brightness // 16), "x"))
    return "".join(values)


# {
#   "責務": "2つの明るさfingerprintの類似度を、各桁の差の合計から0〜1で返す",
#   "処理": "同じ長さの場合に各桁の差の総和を最大差（15 * 桁数）で割り、1から引く",
#   "引数": ["left: 参照のfingerprint", "right: 比較するfingerprint"],
#   "戻り値": ["float: 1.0が完全一致。長さ違い・空は0.0"]
# }
def fingerprint_similarity(left: str, right: str) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    distance = sum(abs(int(a, 16) - int(b, 16)) for a, b in zip(left, right))
    return 1.0 - distance / (15 * len(left))


# {
#   "責務": "bboxが画面内の正の矩形であることを確かめる",
#   "処理": "4個の整数（boolを除く）、幅と高さが1以上、画面の範囲内にあるかを確かめる",
#   "引数": ["frame: 対象の画面", "bbox: 検証する矩形"],
#   "戻り値": ["None: 不正なら ValueError を送出する"]
# }
def _validate_bbox(frame: ScreenFrame, bbox: tuple[int, int, int, int]) -> None:
    if len(bbox) != 4 or any(
        isinstance(part, bool) or not isinstance(part, int) for part in bbox
    ):
        raise ValueError("bbox must contain four integers")
    left, top, width, height = bbox
    if width <= 0 or height <= 0 or left < 0 or top < 0:
        raise ValueError("bbox must be a positive rectangle inside the frame")
    if left + width > frame.width or top + height > frame.height:
        raise ValueError("bbox must be a positive rectangle inside the frame")


# {
#   "責務": "文字列が16進数字だけで構成されるかを返す",
#   "処理": "空でなく、各文字が16進数字であるかを確かめる",
#   "引数": ["value: 確かめる文字列"],
#   "戻り値": ["bool: 16進数字だけなら True"]
# }
def _is_hex(value: str) -> bool:
    return bool(value) and all(char in "0123456789abcdefABCDEF" for char in value)
