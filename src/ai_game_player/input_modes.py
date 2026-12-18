from __future__ import annotations

# 実入力の送信方式として許可する値の唯一の定義（ActionExecutorとWindowsInputExecutorが共有する）
SUPPORTED_INPUT_MODES: frozenset[str] = frozenset({"mouse", "window_message"})


# {
#   責務: [
#     validate_input_mode: 入力方式が許可値か確認し、不正なら例外にする
#   ]
#   処理: [
#     1: SUPPORTED_INPUT_MODESに含まれない値をValueErrorで拒否する
#   ]
#   引数: [
#     input_mode: 検査する入力方式
#   ]
#   戻り値: [
#     input_mode: 検査を通った入力方式
#   ]
#   エラー: [
#     ValueError: 許可値以外のとき。メッセージは "unsupported Windows input mode: <値>"
#   ]
# }
def validate_input_mode(input_mode: str) -> str:
    if input_mode not in SUPPORTED_INPUT_MODES:
        raise ValueError(f"unsupported Windows input mode: {input_mode}")
    return input_mode
