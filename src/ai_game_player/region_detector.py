import json
from pathlib import Path

from ai_game_player.models import ActionCandidate, ScreenObservation


# {
#   "責務": "自動操作設定の名前付き矩形を、安全評価の前段となるActionCandidateへ変換する",
#   "フィールド": {
#     "config_path": "regionsを記したautomation.jsonのパス"
#   }
# }
class ConfiguredRegionDetector:
    """Turns named automation rectangles into candidates before safety evaluation."""

    # {
    #   "責務": "設定ファイルのパスを保持する",
    #   "処理": ["渡されたパスをconfig_pathに保存する", "ファイルは読まない"],
    #   "引数": {"config_path": "regionsを記したautomation.jsonのパス"},
    #   "戻り値": []
    # }
    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path

    # {
    #   "責務": "設定ファイルを読み直し、有効な矩形を中心座標つきの候補へ変換する",
    #   "処理": [
    #     "config_pathをUTF-8のJSONとして読む",
    #     "トップがdictでregionsが配列でなければValueErrorにする",
    #     "dictでない項目は無視し、x・y・width・heightを整数として読む",
    #     "width・heightのどちらかが0以下の項目は無視する",
    #     "中心座標を左上と幅・高さの整数除算で求め、action_id・kind（既定click）・label（既定はaction_id）・confidence（既定1.0）・dangerous（既定False）を設定する"
    #   ],
    #   "引数": {"observation": "観測中の画面情報（この処理では参照しない）"},
    #   "戻り値": {"list[ActionCandidate]": "有効な矩形から作った候補の一覧"},
    #   "エラー": {
    #     "OSError": "設定ファイルを読めない",
    #     "ValueError": "JSONが不正、またはregionsが配列でない",
    #     "KeyError": "必須キー（action_id・x・y・width・height）がない"
    #   }
    # }
    def detect(self, observation: ScreenObservation) -> list[ActionCandidate]:
        value = json.loads(self.config_path.read_text(encoding="utf-8"))
        regions = value.get("regions", []) if isinstance(value, dict) else None
        if not isinstance(regions, list):
            raise ValueError("automation.json regions must be an array")
        result = []
        for region in regions:
            if not isinstance(region, dict):
                continue
            x, y = int(region["x"]), int(region["y"])
            width, height = int(region["width"]), int(region["height"])
            if width <= 0 or height <= 0:
                continue
            result.append(
                ActionCandidate(
                    str(region["action_id"]),
                    str(region.get("kind", "click")),
                    str(region.get("label", region["action_id"])),
                    x + width // 2,
                    y + height // 2,
                    float(region.get("confidence", 1.0)),
                    bool(region.get("dangerous", False)),
                    (x, y, width, height),
                )
            )
        return result
