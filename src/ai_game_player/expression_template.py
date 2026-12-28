"""固定Templateから、ExpressionEventの文言を作る（Issue #587）。

Modelは使わない。文言には検証済みの識別子と不確かさの段階だけを入れ、
画面の生テキスト・内部の推論・自由文は入れない。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ai_game_player.expression_event import (
    ExpressionEvent,
    ExpressionKind,
    ExpressionMode,
)

# {
#   "責務": "Template profileのversion",
#   "用途": "文言の版が変わったら値を上げ、保存された文言と照合できるようにする"
# }
TEMPLATE_PROFILE_VERSION = "expression-template-profile/v1"

# {
#   "責務": "不確かさの段階の境界（この値未満は低い・中・高）",
#   "用途": "数値を文言に入れず、段階だけを示す"
# }
_LOW_BOUND = 0.34
_HIGH_BOUND = 0.67


# {
#   "責務": "Template profileを表す読み取り専用の値",
#   "フィールド": {
#     "version": "profileの版",
#     "templates": "ExpressionKindごとの固定文言（{action}・{goal}・{expected_outcome}・{uncertainty_level}を埋める）"
#   }
# }
@dataclass(frozen=True)
class ExpressionTemplateProfile:
    version: str
    templates: Mapping[ExpressionKind, str]

    # {
    #   "責務": "profileが全種類の文言を持つことを検証する",
    #   "処理": [
    #     "1: 4種すべての文言があるか確認する",
    #     "2: 文言が空でないか確認する"
    #   ],
    #   "引数": {"self": "検証対象のprofile"},
    #   "戻り値": [],
    #   "エラー": "文言が不足・空なら ValueError"
    # }
    def __post_init__(self) -> None:
        missing = [kind for kind in ExpressionKind if kind not in self.templates]
        if missing:
            raise ValueError("template profile lacks a kind")
        if any(not text.strip() for text in self.templates.values()):
            raise ValueError("template text must not be empty")


# {
#   "責務": "既定の固定Template profileを提供する",
#   "用途": "Model無しで4種の文言を作る既定値"
# }
DEFAULT_PROFILE = ExpressionTemplateProfile(
    version=TEMPLATE_PROFILE_VERSION,
    templates={
        ExpressionKind.INTENT: "次は「{action}」を選びます。目標は「{goal}」です。",
        ExpressionKind.HESITATION: "判断に迷っています（不確かさは{uncertainty_level}）。",
        ExpressionKind.EXPECTATION: "「{action}」の後は「{expected_outcome}」を期待しています。",
        ExpressionKind.REACTION: "「{action}」の結果を確認しました。",
    },
)


# {
#   "責務": "不確かさの数値を段階名へ変換する",
#   "処理": [
#     "1: 境界と比べて低・中・高のいずれかを選ぶ"
#   ],
#   "引数": {"uncertainty": "0以上1以下の不確かさ"},
#   "戻り値": {"result": "low・mid・highのいずれか"}
# }
def _uncertainty_level(uncertainty: float) -> str:
    if uncertainty < _LOW_BOUND:
        return "low"
    if uncertainty < _HIGH_BOUND:
        return "mid"
    return "high"


# {
#   "責務": "ExpressionEventから固定Templateで文言を作る（Modelは使わない）",
#   "処理": [
#     "1: modeがOFFなら文言を作らずNoneを返す",
#     "2: kindに対応する固定文言を選ぶ",
#     "3: 検証済みの識別子と不確かさの段階だけを埋める"
#   ],
#   "引数": {
#     "event": "検証済みのExpressionEvent",
#     "mode": "OFFまたはTEMPLATE",
#     "profile": "使う固定Template profile"
#   },
#   "戻り値": {"result": "文言。OFFの時はNone"},
#   "副作用": "なし（入力とGame Decision/Actionを変更しない）"
# }
def render_template_message(
    event: ExpressionEvent,
    mode: ExpressionMode = ExpressionMode.TEMPLATE,
    profile: ExpressionTemplateProfile = DEFAULT_PROFILE,
) -> str | None:
    if mode is ExpressionMode.OFF:
        return None
    if not isinstance(event, ExpressionEvent):
        raise ValueError("event must be an ExpressionEvent")
    template = profile.templates[event.kind]
    return template.format(
        action=event.action,
        goal=event.goal,
        expected_outcome=event.expected_outcome,
        uncertainty_level=_uncertainty_level(event.uncertainty),
    )
