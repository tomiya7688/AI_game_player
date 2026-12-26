from typing import Any

from ai_game_player.models import DetectedElement, ScreenObservation


# {
#   "責務": "OCRの文字項目を、クリック候補として扱えるDetectedElementへ変換する",
#   "フィールド": {}
# }
class OcrTextCandidateDetector:
    # {
    #   "責務": "OCR文字項目の辞書一覧から、文字・矩形・確信度を持つ要素一覧を作る",
    #   "処理": [
    #     "各項目のtextを前後の空白を除いて取り、空ならスキップする",
    #     "x・y・width・heightを整数にし、幅または高さが0以下ならスキップする",
    #     "action_id（無ければocr-連番）・source（既定ocr）・confidence（既定0.6）・kind（既定click）・dangerous（既定False）を読み、text種別の要素を作る"
    #   ],
    #   "引数": {
    #     "observation": "観測中の画面情報（この処理では参照しない）",
    #     "texts": "OCR項目の辞書一覧"
    #   },
    #   "戻り値": {"list[DetectedElement]": "有効な項目から作った要素の一覧"}
    # }
    def detect(
        self, observation: ScreenObservation, texts: list[dict[str, Any]]
    ) -> list[DetectedElement]:
        result = []
        for index, item in enumerate(texts):
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            x = int(item.get("x", 0))
            y = int(item.get("y", 0))
            width = int(item.get("width", 0))
            height = int(item.get("height", 0))
            if width <= 0 or height <= 0:
                continue
            result.append(
                DetectedElement(
                    str(item.get("action_id", f"ocr-{index}")),
                    "text",
                    (x, y, width, height),
                    str(item.get("source", "ocr")),
                    float(item.get("confidence", 0.6)),
                    text,
                    str(item.get("kind", "click")),
                    bool(item.get("dangerous", False)),
                )
            )
        return result
