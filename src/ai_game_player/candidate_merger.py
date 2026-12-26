from collections.abc import Sequence
from math import isfinite

from ai_game_player.candidate_identity import (
    MAX_CANDIDATES,
    REASON_AMBIGUOUS,
    REASON_CAPACITY,
    REASON_COLLISION,
    REASON_INVALID,
    REASON_OK,
    CandidateIdentity,
    CandidateMergeReport,
    Grounding,
    MergeContext,
    ground_pair,
    valid_bbox,
)

from ai_game_player.models import ActionCandidate, DetectedElement


CandidateInput = ActionCandidate | DetectedElement
CandidateView = tuple[ActionCandidate, str, str | None]


# {
#   "責務": "自動操作・OCR・画像由来の候補を、証拠に基づいて重複排除し統合する",
#   "フィールド": {
#     "proximity": "同一と見なす中心座標の近さ（画素数）",
#     "iou_threshold": "同一と見なす矩形の重なり率（IoU）の下限（0から1）"
#   }
# }
class CandidateMerger:
    # {
    #   "責務": "近接・重なりの閾値を検査して保持する",
    #   "処理": ["iou_thresholdが0から1の範囲か検査する", "proximityとiou_thresholdを属性に保存する"],
    #   "引数": {
    #     "proximity": "同一と見なす中心座標の近さ（既定20画素）",
    #     "iou_threshold": "同一と見なすIoUの下限（既定0.5）"
    #   },
    #   "戻り値": [],
    #   "エラー": {"ValueError": "iou_thresholdが0から1の範囲外"}
    # }
    def __init__(self, proximity: int = 20, iou_threshold: float = 0.5) -> None:
        if not 0 <= iou_threshold <= 1:
            raise ValueError("IoU threshold must be between 0 and 1")
        self.proximity = proximity
        self.iou_threshold = iou_threshold

    # {
    #   "責務": {
    #     "merge": "自動操作・認識文字・画像由来の候補を重複排除して判断一覧へ統合する"
    #   },
    #   "処理": [
    #     "merge_with_sourcesへ文脈ごと委譲する",
    #     "入力元を除いた代表候補だけを返す"
    #   ],
    #   "引数": {
    #     "automation": "利用者設定または自動操作から得た候補",
    #     "ocr": "文字認識結果",
    #     "image": "画像解析結果（省略時は空）",
    #     "context": "入力元ごとの座標系・Frame・世代（省略時は単一Frame内とみなす）"
    #   },
    #   "戻り値": {
    #     "list[ActionCandidate]": "同じ画面要素を重複させず代表候補だけを含む一覧"
    #   }
    # }
    def merge(
        self,
        automation: list[ActionCandidate],
        ocr: Sequence[CandidateInput],
        image: Sequence[CandidateInput] | None = None,
        context: MergeContext | None = None,
    ) -> list[ActionCandidate]:
        return [
            candidate
            for candidate, _sources in self.merge_with_sources(
                automation, ocr, image, context
            )
        ]

    # {
    #   "責務": {
    #     "merge_with_sources": "候補を統合し、代表候補に寄与した入力元も呼び出し元へ返す"
    #   },
    #   "処理": [
    #     "merge_detailedへ文脈ごと委譲する",
    #     "衝突・拒否を除いた代表候補と入力元の組へ変換する"
    #   ],
    #   "引数": {
    #     "automation": "利用者設定または自動操作から得た候補",
    #     "ocr": "文字認識結果",
    #     "image": "画像解析結果（省略時は空）",
    #     "context": "入力元ごとの座標系・Frame・世代（省略時は単一Frame内とみなす）"
    #   },
    #   "戻り値": {
    #     "list[tuple[ActionCandidate, tuple[str, ...]]]": "代表候補とその候補を検出した入力元の組"
    #   }
    # }
    def merge_with_sources(
        self,
        automation: list[ActionCandidate],
        ocr: Sequence[CandidateInput],
        image: Sequence[CandidateInput] | None = None,
        context: MergeContext | None = None,
    ) -> list[tuple[ActionCandidate, tuple[str, ...]]]:
        report = self.merge_detailed(automation, ocr, image, context)
        return list(zip(report.candidates, report.sources))

    # {
    #   "責務": {
    #     "merge_detailed": "同一IDの無条件統合を行わず、対象の一致を証拠で確認して候補を統合する"
    #   },
    #   "処理": [
    #     "候補数が上限を超えたら全候補を保留して返す",
    #     "不正な矩形の候補を理由付きで拒否する",
    #     "統合済みグループの全メンバーとground_pairで照合し、全員SAMEのときだけ統合する",
    #     "SAMEとDIFFERENT/AMBIGUOUSが混在する場合は曖昧として保留する",
    #     "同じIDが複数の異なる対象に残る場合は衝突として許可候補から外す",
    #     "許可候補・入力元・衝突・拒否・比較回数をレポートにまとめる"
    #   ],
    #   "引数": {
    #     "automation": "利用者設定または自動操作から得た候補",
    #     "ocr": "文字認識結果",
    #     "image": "画像解析結果（省略時は空）",
    #     "context": "入力元ごとの座標系・Frame・世代（省略時は単一Frame内とみなす）"
    #   },
    #   "戻り値": {
    #     "CandidateMergeReport": "許可候補・入力元・元ID・衝突・拒否・固定理由・比較回数"
    #   },
    #   "補足": [
    #     "比較回数は候補数nに対してn(n-1)/2以下で、MAX_PAIR_COMPARISONSを超えない"
    #   ]
    # }
    def merge_detailed(
        self,
        automation: list[ActionCandidate],
        ocr: Sequence[CandidateInput],
        image: Sequence[CandidateInput] | None = None,
        context: MergeContext | None = None,
    ) -> CandidateMergeReport:
        context = context or MergeContext()
        image = image or []
        if len(automation) + len(ocr) + len(image) > MAX_CANDIDATES:
            # 上限超過は無制限のO(n^2)比較を避け、全候補を保留する
            return CandidateMergeReport(reason=REASON_CAPACITY)
        result: list[tuple[CandidateView, set[str], list[str]]] = []
        # 統合済みグループの全メンバーの証拠（代表だけでなく全員と照合するため）
        members: list[list[CandidateIdentity]] = []
        rejected: list[tuple[ActionCandidate, str]] = []
        comparisons = 0
        groups = (("automation", automation), ("ocr", ocr), ("image", image))
        for group, candidates in groups:
            for value in candidates:
                incoming = self._view(value, group)
                if not self._geometry_is_valid(incoming[0]):
                    rejected.append((incoming[0], REASON_INVALID))
                    continue
                incoming_identity = self._identity(incoming, context)
                duplicate = None
                ambiguous = False
                for index in range(len(result)):
                    pairs = set()
                    for member in members[index]:
                        comparisons += 1
                        pairs.add(
                            ground_pair(
                                member,
                                incoming_identity,
                                self.proximity,
                                self.iou_threshold,
                            )
                        )
                    # 全メンバーを確認し、1つでもSAME以外があれば統合せず曖昧として保留する
                    if pairs == {Grounding.SAME}:
                        grounding = Grounding.SAME
                    elif Grounding.SAME in pairs or Grounding.AMBIGUOUS in pairs:
                        grounding = Grounding.AMBIGUOUS
                    else:
                        grounding = Grounding.DIFFERENT
                    if grounding is Grounding.SAME:
                        duplicate = index
                        break
                    ambiguous = ambiguous or grounding is Grounding.AMBIGUOUS
                if duplicate is None:
                    if ambiguous:
                        rejected.append((incoming[0], REASON_AMBIGUOUS))
                        continue
                    result.append((incoming, {group}, [incoming[0].action_id]))
                    members.append([incoming_identity])
                    continue
                existing, existing_sources, existing_ids = result[duplicate]
                ids = (
                    existing_ids
                    if incoming[0].action_id in existing_ids
                    else [*existing_ids, incoming[0].action_id]
                )
                representative = (
                    incoming if self._prefer(incoming, existing) else existing
                )
                result[duplicate] = (representative, existing_sources | {group}, ids)
                members[duplicate].append(incoming_identity)
        # 代表IDだけでなく統合された全元IDで衝突を判定する
        counts: dict[str, int] = {}
        for _view, _sources, ids in result:
            for action_id in set(ids) | {_view[0].action_id}:
                counts[action_id] = counts.get(action_id, 0) + 1
        colliding = [
            entry
            for entry in result
            if any(
                counts[action_id] > 1
                for action_id in set(entry[2]) | {entry[0][0].action_id}
            )
        ]
        collisions = tuple(view[0] for view, _s, _i in colliding)
        kept = [entry for entry in result if entry not in colliding]
        source_order = ("automation", "ocr", "image")
        return CandidateMergeReport(
            candidates=tuple(view[0] for view, _s, _i in kept),
            sources=tuple(
                tuple(name for name in source_order if name in sources)
                for _v, sources, _i in kept
            ),
            origin_ids=tuple(tuple(ids) for _v, _s, ids in kept),
            collisions=collisions,
            collision_origin_ids=tuple(tuple(ids) for _v, _s, ids in colliding),
            collision_sources=tuple(
                tuple(name for name in source_order if name in sources)
                for _v, sources, _i in colliding
            ),
            rejected=tuple(rejected),
            reason=self._report_reason(collisions, rejected),
            comparisons=comparisons,
        )

    # {"責務": "報告全体のreasonを衝突>幾何不正>曖昧>okの優先順で決める", "処理": "衝突があれば衝突、棄却に不正幾何があれば不正幾何、棄却のみなら曖昧、なければok", "引数": ["collisions: 衝突候補", "rejected: (候補, 理由)の棄却一覧"], "戻り値": ["reason文字列"]}
    @staticmethod
    def _report_reason(
        collisions: tuple[ActionCandidate, ...],
        rejected: list[tuple[ActionCandidate, str]],
    ) -> str:
        if collisions:
            return REASON_COLLISION
        if any(reason == REASON_INVALID for _c, reason in rejected):
            return REASON_INVALID
        return REASON_AMBIGUOUS if rejected else REASON_OK

    # {
    #   "責務": {
    #     "_geometry_is_valid": "候補の矩形と中心座標が利用できる幾何か検査する"
    #   },
    #   "処理": [
    #     "矩形をvalid_bboxで検査する",
    #     "中心座標x・yが有限の数か確認する",
    #     "float変換できない巨大整数と数値でない値（TypeError）は不正として扱う"
    #   ],
    #   "引数": {
    #     "candidate": "検査する候補"
    #   },
    #   "戻り値": {
    #     "bool": "利用できる幾何ならTrue。不正ならFalse（呼び出し側がrejected/invalid_geometryにする）"
    #   }
    # }
    def _geometry_is_valid(self, candidate: ActionCandidate) -> bool:
        if candidate.bbox is not None and not valid_bbox(candidate.bbox):
            return False
        try:
            return all(
                value is None or isfinite(value) for value in (candidate.x, candidate.y)
            )
        except (OverflowError, TypeError):
            # 巨大な整数座標はfloat変換できず、数値でない値は検査できないため不正な幾何として扱う
            return False

    # {
    #   "責務": "候補を、同一性の照合に使う証拠（ID・種別・矩形・中心・入力元・座標系・Frame・世代・正規化文字）へまとめる",
    #   "処理": [
    #     "中心座標はxかyが無ければNoneにする",
    #     "文字は_normalize_textで正規化する",
    #     "入力元ごとの座標系・Frame参照・世代をcontextから引く"
    #   ],
    #   "引数": {
    #     "view": "(候補, 入力元名, 文字)の組",
    #     "context": "入力元ごとの座標系・Frame・世代"
    #   },
    #   "戻り値": {"CandidateIdentity": "照合用の証拠一式"}
    # }
    def _identity(
        self, view: CandidateView, context: MergeContext
    ) -> CandidateIdentity:
        candidate, group, text = view
        center = (
            None
            if candidate.x is None or candidate.y is None
            else (candidate.x, candidate.y)
        )
        return CandidateIdentity(
            candidate.action_id,
            candidate.kind,
            candidate.bbox,
            center,
            group,
            context.coordinate_spaces.get(group),
            context.frame_refs.get(group),
            context.generations.get(group),
            self._normalize_text(text),
        )

    # {
    #   "責務": "入力値を、統合で扱う(候補, 入力元名, 文字)の組へ揃える",
    #   "処理": [
    #     "DetectedElementなら矩形から中心を求めてActionCandidateに変換する",
    #     "文字はDetectedElementならtext、ActionCandidateならlabelを使う。画像由来は文字を持たないためNoneにする"
    #   ],
    #   "引数": {
    #     "value": "利用者設定・自動操作の候補、またはDetectedElement",
    #     "group": "入力元名（automation・ocr・image）"
    #   },
    #   "戻り値": {"CandidateView": "(ActionCandidate, 入力元名, 文字またはNone)の組"}
    # }
    def _view(self, value: CandidateInput, group: str) -> CandidateView:
        if isinstance(value, DetectedElement):
            left, top, width, height = value.bbox
            candidate = ActionCandidate(
                value.element_id,
                value.kind,
                value.text or value.element_type,
                left + width // 2,
                top + height // 2,
                value.confidence,
                value.dangerous,
                value.bbox,
            )
            return candidate, group, value.text
        text = None if group == "image" else value.label
        return value, group, text

    # {
    #   "責務": "統合時に代表として残す候補を、入力元の優先度と確信度で決める",
    #   "処理": [
    #     "両者の入力元優先度（_priority）を比べ、高い方を代表にする",
    #     "優先度が同じなら確信度が高い方を代表にする"
    #   ],
    #   "引数": {
    #     "incoming": "今回追加する候補の組",
    #     "existing": "既に統合済みの代表候補の組"
    #   },
    #   "戻り値": {"bool": "追加する候補を代表にするならTrue"}
    # }
    def _prefer(self, incoming: CandidateView, existing: CandidateView) -> bool:
        incoming_candidate, incoming_group, _ = incoming
        existing_candidate, existing_group, _ = existing
        incoming_priority = self._priority(incoming_group)
        existing_priority = self._priority(existing_group)
        if incoming_priority != existing_priority:
            return incoming_priority > existing_priority
        return incoming_candidate.confidence > existing_candidate.confidence

    # {
    #   "責務": "入力元名を統合時の優先度（数値が大きいほど優先）へ変換する",
    #   "処理": ["automationは3、ocrは2、imageは1とする", "それ以外の名前は0とする"],
    #   "引数": {"group": "入力元名"},
    #   "戻り値": {"int": "優先度"}
    # }
    def _priority(self, group: str) -> int:
        return {"automation": 3, "ocr": 2, "image": 1}.get(group, 0)

    # {
    #   "責務": "文字を、大文字小文字と空白の差を無視して比べられる形へ正規化する",
    #   "処理": ["Noneまたは空ならば空文字を返す", "casefoldで大文字小文字を揃え、連続する空白を1つにまとめる"],
    #   "引数": {"text": "正規化する文字、またはNone"},
    #   "戻り値": {"str": "正規化後の文字（無ければ空文字）"}
    # }
    def _normalize_text(self, text: str | None) -> str:
        return " ".join(text.casefold().split()) if text else ""
