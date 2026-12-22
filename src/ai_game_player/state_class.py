from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from ai_game_player.perceptual_hasher import PerceptualHasher


# 同じ場面とみなす perceptual_hash の違うbit数の上限。仮値で、確定は #881。
HASH_DISTANCE_THRESHOLD = 6
# 保持する場面の代表の上限。仮値で、確定は #881。
MAX_STATE_CLASSES = 256
# dHash の全bit数。類似度を違うbit数へ戻すために使う。
_HASH_BITS = 64


# {
#   "責務": {"StateClassifier": "DecisionContext.state から、揺れを吸収した場面の種類（state class）を決定的に算出する。"},
#   "フィールド": {
#     "_max_distance": "同じ場面とみなす違うbit数の上限",
#     "_max_classes": "保持する代表の上限",
#     "_hasher": "ハッシュの類似度を計算する PerceptualHasher",
#     "_representatives": "(screen_id, 判定方式, 代表の値) から class 番号への対応（使用順）",
#     "_issued": "これまでに発行した class の数"
#   },
#   "補足": ["番号は実行中だけ有効で、恒久IDではない。", "代表は最初に見た値のまま更新しない。"]
# }
class StateClassifier:
    # {
    #   "責務": "しきい値と上限を検査して、空の分類器を作る。",
    #   "処理": ["範囲を検査する", "代表の表を初期化する"],
    #   "引数": {"max_distance": "同じ場面とみなす違うbit数の上限（0〜64）", "max_classes": "保持する代表の上限（1以上）"},
    #   "戻り値": [],
    #   "エラー": {"ValueError": "範囲外の値"}
    # }
    def __init__(
        self,
        max_distance: int = HASH_DISTANCE_THRESHOLD,
        max_classes: int = MAX_STATE_CLASSES,
    ) -> None:
        if not 0 <= max_distance <= _HASH_BITS or max_classes < 1:
            raise ValueError("max_distance must be 0..64 and max_classes must be >= 1")
        self._max_distance = max_distance
        self._max_classes = max_classes
        self._hasher = PerceptualHasher()
        self._representatives: OrderedDict[tuple[str, str, str], int] = OrderedDict()
        self._issued = 0

    # {
    #   "責務": "状態1件を state class の文字列にする。",
    #   "処理": ["perceptual_hash が正しければ同じ screen_id の近い代表を探す", "無ければ signature の完全一致で探す", "該当が無ければ新しい番号を発行し、上限を超えた古い代表を捨てる"],
    #   "引数": {"state": "DecisionContext.state（screen_id、perceptual_hash、signature を使う）"},
    #   "戻り値": {"str": "state-000001 の形の class 名"},
    #   "副作用": {"_representatives": "代表を追加し、使用順を更新する"}
    # }
    def classify(self, state: Mapping[str, Any]) -> str:
        screen_id = str(state.get("screen_id", ""))
        perceptual_hash = str(state.get("perceptual_hash", "")).lower()
        if self._is_hash(perceptual_hash):
            key = self._nearest(screen_id, perceptual_hash)
            if key is None:
                key = (screen_id, "hash", perceptual_hash)
        else:
            # ハッシュが使えない場合は、画素の完全一致だけを同じ場面とする。
            key = (screen_id, "signature", str(state.get("signature", "")))
        number = self._representatives.get(key)
        if number is None:
            self._issued += 1
            number = self._issued
            self._representatives[key] = number
            if len(self._representatives) > self._max_classes:
                self._representatives.popitem(last=False)
        else:
            self._representatives.move_to_end(key)
        return f"state-{number:06d}"

    # {
    #   "責務": "値が16桁の16進のハッシュかを判定する。",
    #   "処理": ["長さと文字の種類を確認する"],
    #   "引数": {"value": "小文字にした候補の文字列"},
    #   "戻り値": {"bool": "ハッシュとして使えるなら真"}
    # }
    @staticmethod
    def _is_hash(value: str) -> bool:
        return len(value) == _HASH_BITS // 4 and all(
            character in "0123456789abcdef" for character in value
        )

    # {
    #   "責務": "同じ screen_id の代表のうち、しきい値以内で最も近いものを探す。",
    #   "処理": ["各代表との違うbit数を計算する", "距離、次に発行順が小さい代表を選ぶ"],
    #   "引数": {"screen_id": "画面の識別名", "perceptual_hash": "今回のハッシュ"},
    #   "戻り値": {"tuple|None": "代表の鍵。該当が無ければ None"}
    # }
    def _nearest(
        self, screen_id: str, perceptual_hash: str
    ) -> tuple[str, str, str] | None:
        best: tuple[int, int, tuple[str, str, str]] | None = None
        for key, number in self._representatives.items():
            if key[0] != screen_id or key[1] != "hash":
                continue
            similarity = self._hasher.similarity(key[2], perceptual_hash)
            distance = round((1.0 - similarity) * _HASH_BITS)
            if distance <= self._max_distance and (
                best is None or (distance, number) < best[:2]
            ):
                best = (distance, number, key)
        return None if best is None else best[2]
