"""Issue #555: OCRの手法ごとの寄与を、判断材料と記録へつなぐ。

#553の信頼度表と#554の統合計算を、画面観測のOCR結果へ適用します。
観測と記録だけを行い、候補・許可・選択は変えません。統合が使えない時は理由だけを記録します。
"""

import copy
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from ai_game_player.decision_context import DecisionContext
from ai_game_player.evidence_fusion import (
    MAX_FAILURES,
    MAX_INPUTS,
    FailureReason,
    FusionFailure,
    FusionInput,
    FusionPolicy,
    fuse_evidence,
)
from ai_game_player.knowledge_scope import validate_identifier
from ai_game_player.live_ocr_fusion import FUSION_STATUS_PROVIDER
from ai_game_player.method_reliability import (
    MethodEvidence,
    MethodKey,
    MethodReliabilityTable,
    TaskCategory,
)
from ai_game_player.models import ScreenObservation
from ai_game_player.ocr_provider import OcrResult

REPORT_SCHEMA = "method-contribution/v1"
# OcrResultは手法の版を持たないため固定値にする。版を持つ項目が増えたら置き換える
OCR_METHOD_VERSION = "1"
OCR_METHOD_ID_PREFIX = "ocr"
# 同じ問いとみなすIoUの下限。ちょうど0.5も同じ問い
IOU_NUMERATOR = 1
IOU_DENOMINATOR = 2

STATUS_OK = "ok"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUS_UNAVAILABLE = "fusion_unavailable"
REASON_INVALID_INPUT = "invalid_input"
REASON_INTERNAL_ERROR = "internal_error"

# OcrProviderStatus.state の実在値（ocr_provider.py）: success / error / disabled / skipped。
# timeout・dependency_missing は将来の語彙で、今の提供元は出さない。
# 失敗系の対応表。success は結果0件の時だけ no_result、disabled / skipped は実行していないので失敗ではない
_FAILURE_STATES = {
    "error": FailureReason.ERROR,
    "timeout": FailureReason.TIMEOUT,
    "dependency_missing": FailureReason.DEPENDENCY_MISSING,
}
_NOT_RUN_STATES = frozenset({"disabled", "skipped"})

_INVALID_CHARS = re.compile(r"[^a-z0-9_.:-]")
_VALID_IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,127}")
_HASH_LENGTH = 12
# 正規化した本体の最大長。"." と短縮ハッシュを付けて128文字以内にする
_BODY_LENGTH = 128 - 1 - _HASH_LENGTH


# {
#   "責務": {"_identifier": "OCRの名前をMethodKeyで使える識別子へ、異なる名前が衝突しないよう決定的にそろえる"},
#   "処理": ["前後の空白を除いた名前がそのまま識別子として有効ならそのまま返す", "そうでなければ小文字化・不正文字の_置換・先頭のx付与で本体を作り115文字までに切る", "元の名前のSHA-256先頭12桁を.で付けて128文字以内にする", "validate_identifierで検査する"],
#   "引数": {"raw": "提供元・モデル・前処理の名前"},
#   "戻り値": {"str": "識別子（同じ名前は常に同じ、異なる名前は別の値）"},
#   "エラー": {"ValueError": "文字列でない、空、または識別子として不正"}
# }
def _identifier(raw: object) -> str:
    if type(raw) is not str or not raw.strip():
        raise ValueError("OCR name must be a non-empty str")
    stripped = raw.strip()
    if _VALID_IDENTIFIER.fullmatch(stripped):
        return validate_identifier(stripped, "ocr_name")
    body = _INVALID_CHARS.sub("_", stripped.lower())
    if not body[0].isalnum():
        body = "x" + body
    digest = hashlib.sha256(stripped.encode("utf-8")).hexdigest()[:_HASH_LENGTH]
    return validate_identifier(f"{body[:_BODY_LENGTH]}.{digest}", "ocr_name")


# {
#   "責務": {"ocr_method_key": "OCRの提供元・モデル・前処理から手法キーを作る"},
#   "処理": ["名前を識別子へそろえ、method_idとsource_idに提供元を使う", "method_idが128文字を超える時は末尾のハッシュを保つよう本体を切って短縮ハッシュを付ける", "手法の版は固定値にする"],
#   "引数": {"source": "提供元名", "model": "モデル名", "preprocessing": "前処理名（任意）"},
#   "戻り値": {"MethodKey": "手法キー"},
#   "エラー": {"ValueError": "名前が識別子にできない"}
# }
def ocr_method_key(
    source: str, model: str, preprocessing: str | None = None
) -> MethodKey:
    source_id = _identifier(source)
    method_id = f"{OCR_METHOD_ID_PREFIX}.{source_id}"
    if len(method_id) > 128:
        # 単純に切るとsource_id末尾のハッシュが欠けて衝突するため、全体のハッシュで一意性を保つ
        digest = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:_HASH_LENGTH]
        method_id = f"{method_id[:_BODY_LENGTH]}.{digest}"
    return MethodKey(
        method_id=method_id,
        method_version=OCR_METHOD_VERSION,
        source_id=source_id,
        model_id=_identifier(model),
        preprocessing_id=None if preprocessing is None else _identifier(preprocessing),
    )


# {
#   "責務": {"FusionScope": "統合に必要な、画面観測に無い範囲情報を表す"},
#   "フィールド": {"game_id": "ゲームID", "scene_id": "場面ID", "frame_generation": "現在の画面世代", "turn": "手番", "captured_at_ns": "取得時刻（ns）"}
# }
@dataclass(frozen=True, slots=True)
class FusionScope:
    game_id: str
    scene_id: str
    frame_generation: int
    turn: int
    captured_at_ns: int

    # {
    #   "責務": {"__post_init__": "範囲情報をMethodEvidenceと同じ規則で検査する"},
    #   "処理": ["識別子を検査し、3つの整数がbool以外で0以上かを確かめる"],
    #   "引数": {"self": "構築中の範囲"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "識別子または整数が不正"}
    # }
    def __post_init__(self) -> None:
        validate_identifier(self.game_id, "game_id")
        validate_identifier(self.scene_id, "scene_id")
        for name in ("frame_generation", "turn", "captured_at_ns"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be an int of at least 0")


# {
#   "責務": {"MethodContributionReport": "OCR手法ごとの寄与の観測記録（版付き）を表す。行動や許可は持たない"},
#   "フィールド": {"status": "ok / not_applicable / fusion_unavailable", "fallback": "統合が使えず独立した結果をそのまま使う時は真", "unavailable_reason": "fusion_unavailableの時だけ。invalid_input / internal_error", "error_type": "例外の型名だけ（文面は記録しない）", "groups": "同じ文字の位置ごとの統合結果（bboxとFusionResult辞書）", "provider_states": "OCR提供元の状態の写し（エラー文面は除く）", "ocr_fallback_used": "OCR側のフォールバックを使ったか", "policy_version": "方針の版", "table_version": "信頼度表の版"}
# }
@dataclass(frozen=True, slots=True)
class MethodContributionReport:
    status: str
    fallback: bool
    unavailable_reason: str | None
    error_type: str | None
    groups: tuple[dict[str, Any], ...]
    provider_states: tuple[dict[str, Any], ...]
    ocr_fallback_used: bool
    policy_version: str
    table_version: str

    # {
    #   "責務": {"to_dict": "報告の全項目をJSON化できる辞書にする"},
    #   "処理": ["schemaを先頭に入れ、列は独立したリストと辞書へ複製し、統合結果もdeepcopyして元の報告と共有しない"],
    #   "引数": {"self": "報告"},
    #   "戻り値": {"dict": "全項目を含む辞書"}
    # }
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": REPORT_SCHEMA,
            "status": self.status,
            "fallback": self.fallback,
            "unavailable_reason": self.unavailable_reason,
            "error_type": self.error_type,
            "groups": [
                {"bbox": list(group["bbox"]), "result": copy.deepcopy(group["result"])}
                for group in self.groups
            ],
            "provider_states": [dict(state) for state in self.provider_states],
            "ocr_fallback_used": self.ocr_fallback_used,
            "policy_version": self.policy_version,
            "table_version": self.table_version,
        }


# {
#   "責務": {"_normalize_text": "読んだ文字列の空白を正規化する"},
#   "処理": ["空白の連なりを1つの半角空白にし、前後を除く"],
#   "引数": {"text": "文字列"},
#   "戻り値": {"str": "正規化した文字列（空もありうる）"}
# }
def _normalize_text(text: str) -> str:
    return " ".join(text.split())


# {
#   "責務": {"_raw_text": "ocr_resultsの1要素から読んだ文字列を取り出す（形式検査の前に空かを見るため）"},
#   "処理": ["OcrResultは属性、辞書はtextキー、それ以外は空文字を返す"],
#   "引数": {"item": "ocr_resultsの要素"},
#   "戻り値": {"str": "文字列。取り出せなければ空"}
# }
def _raw_text(item: object) -> str:
    if isinstance(item, OcrResult):
        return item.text
    if isinstance(item, dict):
        return str(item.get("text", ""))
    return "x"  # 形式不正は空として捨てず、_parse_resultで拒否させる


# {
#   "責務": {"_parse_result": "ocr_resultsの1要素をOcrResultにする"},
#   "処理": ["OcrResultはそのまま、辞書は項目を取り出して構築し検査を通す"],
#   "引数": {"item": "OcrResultまたはOcrResult.to_dictの辞書"},
#   "戻り値": {"OcrResult": "検査済みの結果"},
#   "エラー": {"ValueError": "形式・値が不正"}
# }
def _parse_result(item: object) -> OcrResult:
    if isinstance(item, OcrResult):
        return item
    if not isinstance(item, dict):
        raise ValueError("ocr result must be a dict")
    bbox = item.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError("ocr result bbox must have four items")
    try:
        return OcrResult(
            text=str(item["text"]),
            bbox=tuple(int(value) for value in bbox),
            confidence=float(item["confidence"]),
            source=str(item["source"]),
            model=str(item["model"]),
            preprocessing=str(item.get("preprocessing", "default")),
            frame_id=str(item.get("frame_id", "")),
            dangerous=bool(item.get("dangerous", False)),
        )
    except (KeyError, TypeError) as error:
        raise ValueError("ocr result is malformed") from error


# {
#   "責務": {"_intersects_enough": "2つの矩形のIoUが0.5以上かを整数だけで判定する"},
#   "処理": ["重なりの面積と和集合の面積を求め、重なり×2が和集合以上かを比べる"],
#   "引数": {"left": "矩形 (x, y, 幅, 高さ)", "right": "矩形"},
#   "戻り値": {"bool": "IoUが0.5以上なら真（ちょうど0.5も真）"}
# }
def _intersects_enough(
    left: tuple[int, int, int, int], right: tuple[int, int, int, int]
) -> bool:
    lx, ly, lw, lh = left
    rx, ry, rw, rh = right
    width = max(0, min(lx + lw, rx + rw) - max(lx, rx))
    height = max(0, min(ly + lh, ry + rh) - max(ly, ry))
    overlap = width * height
    union = lw * lh + rw * rh - overlap
    return overlap * IOU_DENOMINATOR >= union * IOU_NUMERATOR


# {
#   "責務": {"_cluster": "IoUが0.5以上でつながる結果を連結成分にまとめる"},
#   "処理": ["素集合で推移的に結合し、成分を最小の添字の順、成分内を添字の順で返す"],
#   "引数": {"results": "決定的な順に並べた結果"},
#   "戻り値": {"list": "添字のリストのリスト"}
# }
def _cluster(results: list[OcrResult]) -> list[list[int]]:
    parent = list(range(len(results)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i in range(len(results)):
        for j in range(i + 1, len(results)):
            if _intersects_enough(results[i].bbox, results[j].bbox):
                root_i, root_j = find(i), find(j)
                if root_i != root_j:
                    parent[max(root_i, root_j)] = min(root_i, root_j)
    members: dict[int, list[int]] = {}
    for index in range(len(results)):
        members.setdefault(find(index), []).append(index)
    return [members[root] for root in sorted(members)]


# {
#   "責務": {"_bounding_box": "矩形群の外接矩形を求める"},
#   "処理": ["左上の最小と右下の最大から幅と高さを求める"],
#   "引数": {"results": "結果の列"},
#   "戻り値": {"tuple": "(x, y, 幅, 高さ)"}
# }
def _bounding_box(results: list[OcrResult]) -> tuple[int, int, int, int]:
    left = min(item.bbox[0] for item in results)
    top = min(item.bbox[1] for item in results)
    right = max(item.bbox[0] + item.bbox[2] for item in results)
    bottom = max(item.bbox[1] + item.bbox[3] for item in results)
    return (left, top, right - left, bottom - top)


# {
#   "責務": {"_parse_statuses": "提供元の状態を写しと失敗の一覧にする"},
#   "処理": ["各状態から写し（エラー文面は除く）を作る", "失敗系は対応表で失敗にし、successで結果0件はno_result、disabled/skippedは失敗にしない", "未知のstateは拒否する"],
#   "引数": {"raw": "features['ocr_provider_status']の値（無ければNone）"},
#   "戻り値": {"tuple": "(写しの列, 失敗の列)"},
#   "エラー": {"ValueError": "形式が不正、または未知のstate"}
# }
def _parse_statuses(
    raw: object,
) -> tuple[tuple[dict[str, Any], ...], tuple[FusionFailure, ...]]:
    if raw is None:
        return (), ()
    if not isinstance(raw, (list, tuple)) or len(raw) > MAX_FAILURES:
        raise ValueError("ocr_provider_status must be a bounded list")
    states: list[dict[str, Any]] = []
    failures: list[FusionFailure] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("ocr provider status must be a dict")
        state = item.get("state")
        provider = item.get("provider")
        model = item.get("model")
        count = item.get("result_count", 0)
        if type(state) is not str or type(count) is not int:
            raise ValueError("ocr provider status is malformed")
        if provider == FUSION_STATUS_PROVIDER:
            # 融合Adapterの監査項目（上限・期限）は提供元の結果ではないため、手法の数にも失敗にも数えない。
            continue
        states.append(
            {
                "provider": provider,
                "model": model,
                "state": state,
                "fallback": bool(item.get("fallback", False)),
                "result_count": count,
            }
        )
        reason = _FAILURE_STATES.get(state)
        if reason is None and state == "success" and count == 0:
            reason = FailureReason.NO_RESULT
        if reason is None:
            if state != "success" and state not in _NOT_RUN_STATES:
                raise ValueError("unknown ocr provider state")
            continue
        failures.append(FusionFailure(ocr_method_key(provider, model), reason))
    return tuple(states), tuple(failures)


# {
#   "責務": {"_safe_fallback_used": "観測からOCR側のフォールバック使用の事実を、失敗しても例外なく読む"},
#   "処理": ["featuresのocr_fallback_usedをboolで返し、取得に失敗したらFalseにする"],
#   "引数": {"observation": "画面観測"},
#   "戻り値": {"bool": "使用していれば真。読めなければ偽"}
# }
def _safe_fallback_used(observation: object) -> bool:
    try:
        return bool(observation.features.get("ocr_fallback_used", False))  # type: ignore[attr-defined]
    except Exception:
        return False


# {
#   "責務": {"ContributionAdapter": "OCR結果を手法ごとの証拠として統合し、寄与の報告を判断材料へ載せる"},
#   "フィールド": {"table": "信頼度表", "policy": "採用条件", "scope_provider": "引数なしでFusionScopeを返す関数（画面ごとに呼ぶ）"}
# }
class ContributionAdapter:
    # {
    #   "責務": {"__init__": "信頼度表・方針・範囲の供給元を受け取る"},
    #   "処理": ["型を確かめて保持する"],
    #   "引数": {"table": "MethodReliabilityTable", "policy": "FusionPolicy", "scope_provider": "FusionScopeを返す関数"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "型が不正"}
    # }
    def __init__(
        self,
        table: MethodReliabilityTable,
        policy: FusionPolicy,
        scope_provider: Callable[[], FusionScope],
    ) -> None:
        if not isinstance(table, MethodReliabilityTable):
            raise ValueError("table must be a MethodReliabilityTable")
        if not isinstance(policy, FusionPolicy):
            raise ValueError("policy must be a FusionPolicy")
        if not callable(scope_provider):
            raise ValueError("scope_provider must be callable")
        self.table = table
        self.policy = policy
        self.scope_provider = scope_provider

    # {
    #   "責務": {"apply": "判断材料へ手法寄与の報告を載せた新しい判断材料を返す"},
    #   "処理": ["観測から報告を作る", "元の判断材料と観測は書き換えず、replaceで新しい判断材料を作る"],
    #   "引数": {"context": "判断材料", "observation": "画面観測"},
    #   "戻り値": {"DecisionContext": "method_contributionを載せた判断材料"}
    # }
    def apply(
        self, context: DecisionContext, observation: ScreenObservation
    ) -> DecisionContext:
        return replace(context, method_contribution=self.report(observation))

    # {
    #   "責務": {"report": "画面観測のOCR結果から寄与の報告を作る。例外は外へ出さず報告にする"},
    #   "処理": ["範囲を取得し、結果を決定的な順に並べて問いに分ける", "問いごとにfuse_evidenceを呼び、失敗は全問いへ渡す", "例外時は途中結果を捨てfusion_unavailableを返し、OCR側のフォールバック使用の事実は安全に読んで保つ"],
    #   "引数": {"observation": "画面観測（書き換えない）"},
    #   "戻り値": {"MethodContributionReport": "ok / not_applicable / fusion_unavailable のいずれか"}
    # }
    def report(self, observation: ScreenObservation) -> MethodContributionReport:
        try:
            return self._build(observation)
        except Exception as error:  # 判断の続行を妨げない。型名だけ残し、文面は画面の文字を含みうるため残さない
            return MethodContributionReport(
                status=STATUS_UNAVAILABLE,
                fallback=True,
                unavailable_reason=(
                    REASON_INVALID_INPUT
                    if isinstance(error, ValueError)
                    else REASON_INTERNAL_ERROR
                ),
                error_type=type(error).__name__,
                groups=(),
                provider_states=(),
                ocr_fallback_used=_safe_fallback_used(observation),
                policy_version=self.policy.version,
                table_version=self.table.version,
            )

    # {
    #   "責務": {"_build": "報告を組み立てる（例外はreportが受ける）"},
    #   "処理": ["featuresからOCR結果と状態を読み、正規化後に空の結果を除く", "上限を検査し、総順序で並べて連番のevidence_idを付ける", "IoU 0.5の連結成分ごとにfuse_evidenceを呼ぶ"],
    #   "引数": {"observation": "画面観測"},
    #   "戻り値": {"MethodContributionReport": "ok / not_applicable"},
    #   "エラー": {"Exception": "入力不正・統合の失敗"}
    # }
    def _build(self, observation: ScreenObservation) -> MethodContributionReport:
        scope = self.scope_provider()
        if not isinstance(scope, FusionScope):
            raise ValueError("scope_provider must return a FusionScope")
        features = observation.features
        raw_results = features.get("ocr_results")
        if raw_results is None:
            raw_results = []
        if not isinstance(raw_results, (list, tuple)):
            raise ValueError("ocr_results must be a list")
        if len(raw_results) > MAX_INPUTS:
            raise ValueError(f"ocr_results must not exceed {MAX_INPUTS} entries")
        states, failures = _parse_statuses(features.get("ocr_provider_status"))
        fallback_used = bool(features.get("ocr_fallback_used", False))

        # 正規化後に空の結果は除く。並びは入力順に左右されない総順序にする
        usable = [
            _parse_result(item)
            for item in raw_results
            if _normalize_text(_raw_text(item))
        ]
        usable.sort(
            key=lambda item: (
                item.bbox,
                _normalize_text(item.text),
                item.source,
                item.model,
                item.preprocessing,
                item.confidence,
                item.dangerous,
            )
        )
        if not usable:
            return self._report(STATUS_NOT_APPLICABLE, (), states, fallback_used)

        inputs: list[FusionInput] = []
        for number, item in enumerate(usable):
            evidence = MethodEvidence(
                evidence_id=f"ocr-{number}",
                method=ocr_method_key(item.source, item.model, item.preprocessing),
                task=TaskCategory.TEXT,
                game_id=scope.game_id,
                scene_id=scope.scene_id,
                frame_generation=scope.frame_generation,
                turn=scope.turn,
                captured_at_ns=scope.captured_at_ns,
                score=item.confidence,
                roi=item.bbox if item.bbox[0] >= 0 and item.bbox[1] >= 0 else None,
            )
            inputs.append(
                FusionInput(
                    evidence, _normalize_text(item.text), dangerous=item.dangerous
                )
            )

        groups: list[dict[str, Any]] = []
        for members in _cluster(usable):
            result = fuse_evidence(
                tuple(inputs[index] for index in members),
                table=self.table,
                policy=self.policy,
                current_frame_generation=scope.frame_generation,
                failures=failures,
            )
            groups.append(
                {
                    "bbox": _bounding_box([usable[index] for index in members]),
                    "result": result.to_dict(),
                }
            )
        groups.sort(
            key=lambda group: (
                group["bbox"],
                group["result"]["contributions"][0]["evidence_id"],
            )
        )
        return self._report(STATUS_OK, tuple(groups), states, fallback_used)

    # {
    #   "責務": {"_report": "状態と中身から失敗でない報告を作る"},
    #   "処理": ["方針と表の版を付ける"],
    #   "引数": {"status": "状態", "groups": "問いごとの結果", "states": "提供元の状態", "fallback_used": "OCR側のフォールバック使用"},
    #   "戻り値": {"MethodContributionReport": "報告"}
    # }
    def _report(
        self,
        status: str,
        groups: tuple[dict[str, Any], ...],
        states: tuple[dict[str, Any], ...],
        fallback_used: bool,
    ) -> MethodContributionReport:
        return MethodContributionReport(
            status=status,
            fallback=False,
            unavailable_reason=None,
            error_type=None,
            groups=groups,
            provider_states=states,
            ocr_fallback_used=fallback_used,
            policy_version=self.policy.version,
            table_version=self.table.version,
        )
