from typing import Any
from ai_game_player.screen_capture import ScreenFrame


# {
#   "責務": "pytesseractとPillowを包み、画面フレームから候補形式の文字認識結果を得る任意のOCRアダプタ",
#   "フィールド": {
#     "_tesseract": "(pytesseract, PIL.Image) の組。読み込めない環境ではNone"
#   }
# }
class TesseractOcrRecognizer:
    """Optional OCR adapter; returns candidate-compatible text boxes."""

    # {
    #   "責務": "用意済みのpytesseractとImageの組でOCRアダプタを初期化する",
    #   "処理": ["渡された値をそのまま_tesseractに保持する", "値の妥当性は検査しない"],
    #   "引数": {"tesseract": "(pytesseract, PIL.Image) の組。省略時はNone（OCR不可）"},
    #   "戻り値": []
    # }
    def __init__(self, tesseract=None) -> None:
        self._tesseract = tesseract

    # {
    #   "責務": "pytesseractとPillowを読み込み、使える場合だけアダプタを作る",
    #   "処理": [
    #     "pytesseractとPIL.Imageのimportを試す",
    #     "両方成功したら組を渡してインスタンスを作る",
    #     "ImportErrorなら何も作らずNoneを返す"
    #   ],
    #   "引数": {"cls": "生成するクラス（classmethodの第1引数）"},
    #   "戻り値": {"TesseractOcrRecognizer | None": "読み込めた場合はインスタンス。未導入ならNone"}
    # }
    @classmethod
    def optional(cls) -> "TesseractOcrRecognizer | None":
        try:
            import pytesseract
            from PIL import Image

            return cls((pytesseract, Image))
        except ImportError:
            return None

    # {
    #   "責務": "同じ画素からOCR文字・矩形・確信度を取り出し、元frame座標の候補一覧を返す",
    #   "処理": [
    #     "modeが定義済みか検査し、未定義ならValueErrorにする",
    #     "_tesseractがNoneならRuntimeErrorにする",
    #     "BGRA画素をPIL画像にし、modeに応じた設定でpytesseractに認識させる",
    #     "既定はdocument（PSMの指定なし）。text_blockはPSM6、single_numeric_lineはPSM7で数字と区切りに制限する",
    #     "unrestricted_numeric_lineはPSM7で語彙を制限しない（評価専用）",
    #     "空文字と確信度0以下の項目を除き、確信度を0から1の範囲へ直す"
    #   ],
    #   "引数": {
    #     "frame": "解析する画素を持つScreenFrame",
    #     "mode": "document・text_block・single_numeric_line・unrestricted_numeric_lineのいずれか"
    #   },
    #   "戻り値": {"list[dict]": "text・x・y・width・height・confidenceを持つOCR候補の一覧"},
    #   "エラー": {
    #     "ValueError": "modeが未定義",
    #     "RuntimeError": "pytesseractまたはPillowが使えない（_tesseractがNone）"
    #   }
    # }
    def recognize(
        self, frame: ScreenFrame, *, mode: str = "document"
    ) -> list[dict[str, Any]]:
        if mode not in {
            "document",
            "text_block",
            "single_numeric_line",
            "unrestricted_numeric_line",
        }:
            raise ValueError("unsupported OCR segmentation mode")
        if self._tesseract is None:
            raise RuntimeError("OCR requires pytesseract and Pillow")
        pytesseract, image_module = self._tesseract
        image = image_module.frombytes(
            "RGB", (frame.width, frame.height), frame.bgra, "raw", "BGRX"
        )
        options = (
            {"config": "--psm 7 -c tessedit_char_whitelist=0123456789,"}
            if mode == "single_numeric_line"
            else {"config": "--psm 7"}
            if mode == "unrestricted_numeric_line"
            else {"config": "--psm 6"}
            if mode == "text_block"
            else {}
        )
        data = pytesseract.image_to_data(
            image, output_type=pytesseract.Output.DICT, **options
        )
        result = []
        for index, text in enumerate(data.get("text", [])):
            text = str(text).strip()
            confidence = (
                float(data["conf"][index]) / 100
                if str(data["conf"][index]).strip() not in {"", "-1"}
                else 0.0
            )
            if text and confidence > 0:
                result.append(
                    {
                        "text": text,
                        "x": int(data["left"][index]),
                        "y": int(data["top"][index]),
                        "width": int(data["width"][index]),
                        "height": int(data["height"][index]),
                        "confidence": confidence,
                    }
                )
        return result
