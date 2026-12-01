"""SPDのHUD認識の結果（#921で決めた入力の形）。"""

from dataclasses import dataclass, field


# {
#   責務: [SpdRecognition: 画面から読めた値。読めなかった項目は入れない（Noneや0で補わない）。compare_stateへ values をそのまま渡せる]
#   フィールド: [values: 項目名（depth・hp・ht・experience）→整数, confidences: 項目名→0〜1の確信度（その項目を構成する全文字の最小の一致度）,
#     captured_at: 画面を取った時刻（monotonic）, source: 認識の方法]
# }
@dataclass(frozen=True)
class SpdRecognition:
    values: dict[str, int] = field(default_factory=dict)
    confidences: dict[str, float] = field(default_factory=dict)
    captured_at: float = 0.0
    source: str = "glyph-template"
