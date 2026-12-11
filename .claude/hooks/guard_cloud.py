"""クラウド環境用の軽量PreToolUseフック（個人情報・Eドライブ依存なし）。

1. 前景の5秒超sleepを拒否する（待機ごとに文脈全体を再読込するため）。
2. 環境変数 CLOUD_GUARD_BLOCK_TEXT（カンマ区切り）の文字列を外部送信系の入力に含めない（任意）。

これは**利便性ガード**であり、Privacy・remote-consentの強制境界ではない。
遮断文字列は未設定でもよく、未知の送信手段（独自スクリプトの内部通信など）は検出できない。
通信先・Data Class・同意の検証は、別のfail-closedな実行境界で行う。

違反は終了コード2とstderrで拒否する。入力を解析できない場合と、検査中の予期しない例外は、
検査を完了できないため拒否する（理由をstderrへ出す）。
"""

import json
import os
import re
import shlex
import sys

# コマンド位置を区切る演算子。次のトークンが新しいコマンド名になる。
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "{", "}", "|&"}
# 通信しうる代表的なクライアント・言語処理系。未知の手段は検出できない（利便性ガード）。
NET_RE = re.compile(
    r"curl|wget|https?://|\bgh\s|git\s+push|\bscp\b|\bsftp\b|\bssh\b|\brsync\b|\bnc\b|\bncat\b"
    r"|\bnetcat\b|\btelnet\b|\bftp\b|\bpython3?\b|\bnode\b|\bruby\b|\bperl\b|\bphp\b"
    r"|Invoke-WebRequest|Invoke-RestMethod|\biwr\b|\birm\b|Start-BitsTransfer",
    re.I,
)
UNIT_SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
# 改行を表す印トークン(通常のシェル入力には現れない)。
NEWLINE = "\x00NL\x00"
# コマンド位置のまま次へ進める予約語・ラッパー。
COMMAND_PREFIXES = {
    "then",
    "do",
    "else",
    "elif",
    "if",
    "while",
    "until",
    "!",
    "time",
    "nohup",
    "exec",
    "command",
    "builtin",
    "sudo",
}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}


# {"責務":{"deny":"理由をstderrへ出して終了コード2で拒否する"},
#  "処理":["理由を出力する","終了コード2で終了する"],
#  "引数":{"msg":"拒否理由"},
#  "戻り値":[],
#  "副作用":{"stderr":"理由を出力","exit":"終了コード2"}}
def deny(msg):
    sys.stderr.write("[guard] " + msg + "\n")
    sys.exit(2)


# {"責務":{"tokenize":"シェルのコマンド文字列を、引用符を解釈して演算子・改行つきのトークン列にする"},
#  "処理":["行継続(バックスラッシュ+改行)を空白にする","改行を専用の印トークンにする","引用符内は1トークンにまとめる"],
#  "引数":{"cmd":"シェルコマンド文字列"},
#  "戻り値":{"tokens":"トークン列。引用符が閉じていない等で解析できなければNone"}}
def tokenize(cmd):
    text = cmd.replace("\\\n", " ").replace("\n", " " + NEWLINE + " ")
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = (
        ""  # bashは語頭の#だけがコメント。語の途中の#(例: $#)は呼び出し側で扱う
    )
    try:
        return list(lexer)
    except ValueError:
        return None


# {"責務":{"_number":"文字列を数値(秒など)にする。指数表記も読む"},
#  "処理":["floatに変換する","読めなければ0にする"],
#  "引数":{"text":"数値の文字列"},
#  "戻り値":{"value":"数値。読めなければ0"}}
def _number(text):
    try:
        return float(text)
    except ValueError:
        return 0


# {"責務":{"parse_seconds":"sleep系コマンドの待ち秒数を、引数トークンから求める"},
#  "処理":["Start-Sleepの-Milliseconds/-Secondsを前方一致・コロン形式も含めて読む","sleepの数値(指数表記可)と単位(s/m/h/d)を合算する"],
#  "引数":{"name":"小文字のコマンド名","args":"後続トークン"},
#  "戻り値":{"seconds":"待ち秒数。読めなければ0"}}
def parse_seconds(name, args):
    if name == "start-sleep":
        for i, token in enumerate(args):
            if token in SEPARATORS or token == NEWLINE:
                break
            option, colon, inline = token.lower().partition(":")
            value = inline if colon else (args[i + 1] if i + 1 < len(args) else "")
            if (
                len(option) > 1
                and "milliseconds".startswith(option[1:])
                and option[1:] != ""
            ):
                return _number(value) / 1000
            if len(option) > 1 and "seconds".startswith(option[1:]):
                return _number(value)
        first = args[0] if args else ""
        return _number(first) if first not in SEPARATORS and first != NEWLINE else 0
    total = 0
    for token in args:
        match = re.fullmatch(
            r"(\d+(?:\.\d+)?(?:e[+-]?\d+)?|\.\d+)([smhd]?)", token.lower()
        )
        if not match:
            break
        total += float(match.group(1)) * UNIT_SECONDS[match.group(2)]
    return total


# {"責務":{"total_sleep":"コマンドが前景で順に実行するsleepの合計秒数を返す。引用符内・コメント内の文字は無視する"},
#  "処理":["トークン化する","コマンド位置(区切り・予約語・nohup/timeout等の直後)のsleep/Start-Sleepを合算する","bash -c などの引数は再帰的に調べる","解析できなければ生文字列の正規表現で保守的に数える"],
#  "引数":{"cmd":"シェルコマンド文字列"},
#  "戻り値":{"seconds":"sleepの合計秒数"}}
def total_sleep(cmd):
    tokens = tokenize(cmd)
    if tokens is None:
        found = re.findall(
            r"(?:Start-Sleep(?:\s+-(?:Seconds|s))?|\bsleep)\s+(\d+)", cmd, re.I
        )
        return sum(int(x) for x in found)
    total = 0
    at_command = True
    in_comment = False
    skip = 0
    for index, token in enumerate(tokens):
        if token == NEWLINE:
            at_command, in_comment, skip = True, False, 0
            continue
        if in_comment or skip:
            skip = max(skip - 1, 0)
            continue
        if token.startswith("#"):
            in_comment = True  # 語頭の#以降は、その行末までコメント
            continue
        if token in SEPARATORS:
            at_command = True
            continue
        low = token.lower()
        if at_command and low in COMMAND_PREFIXES:
            continue  # 予約語・ラッパーの直後も、コマンド位置のまま
        if at_command and low == "timeout":
            skip = _skip_timeout_args(tokens[index + 1 :])
            continue
        if at_command and low in SHELLS:
            script = _script_after_c(tokens[index + 1 :])
            if script is not None:
                total += total_sleep(script)
        elif at_command and low in ("sleep", "start-sleep"):
            total += parse_seconds(low, tokens[index + 1 :])
        at_command = False
    return total


# {"責務":{"_skip_timeout_args":"timeoutの引数(オプションと時間)を読み飛ばす個数を返し、直後を実コマンドとして扱えるようにする"},
#  "処理":["-で始まるオプションを数える","最初の非オプション(時間)を1つ数える"],
#  "引数":{"args":"timeoutの後続トークン"},
#  "戻り値":{"count":"読み飛ばすトークン数"}}
def _skip_timeout_args(args):
    count = 0
    for token in args:
        count += 1
        if not token.startswith("-"):
            break
    return count


# {"責務":{"_script_after_c":"bash -c などの -c オプションの直後のスクリプト文字列を返す"},
#  "処理":["-で始まり c を含むオプションを探す","その次のトークンをスクリプトとして返す"],
#  "引数":{"args":"シェルの後続トークン"},
#  "戻り値":{"script":"スクリプト文字列。-cが無ければNone"}}
def _script_after_c(args):
    for i, token in enumerate(args):
        if token.startswith("-") and "c" in token and i + 1 < len(args):
            return args[i + 1]
        if not token.startswith("-"):
            break
    return None


# {"責務":{"is_external":"外部送信しうるツール呼び出しかを判定する"},
#  "処理":["Web系・MCP系は外部とみなす","シェルは通信しうるクライアント名・URLを含むかで判定する"],
#  "引数":{"tool":"ツール名","cmd":"シェルコマンド文字列"},
#  "戻り値":{"external":"外部送信しうるならTrue"}}
def is_external(tool, cmd):
    if tool in ("WebFetch", "WebSearch") or tool.startswith("mcp__"):
        return True
    return tool in ("Bash", "PowerShell") and bool(NET_RE.search(cmd))


# {"責務":{"check":"ツール呼び出しを検査し、違反なら拒否する"},
#  "処理":["sleep待ちを検査する","任意の遮断文字列を外部送信系で検査する"],
#  "引数":{"data":"フックの入力JSONを読み込んだ辞書"},
#  "戻り値":[],
#  "副作用":{"exit":"違反時は終了コード2"}}
def check(data):
    tool = data.get("tool_name", "")
    inp = data.get("tool_input") or {}
    cmd = inp.get("command", "") if isinstance(inp, dict) else ""
    if (
        tool in ("Bash", "PowerShell")
        and total_sleep(cmd) > 5
        and not inp.get("run_in_background")
    ):
        deny(
            "5秒超のsleep待ちは禁止です。長い処理は run_in_background=true で実行し、終了通知を待ってください。"
        )
    block = [
        t.strip().lower()
        for t in os.environ.get("CLOUD_GUARD_BLOCK_TEXT", "").split(",")
        if t.strip()
    ]
    if block and is_external(tool, cmd):
        text = json.dumps(inp, ensure_ascii=False).lower()
        if any(t in text for t in block):
            deny("個人情報を含む外部送信の可能性があるため拒否しました。")


# {"責務":{"main":"標準入力のツール呼び出しを検査し、検査を完了できなければ拒否する"},
#  "処理":["拒否理由の出力をUTF-8にする","入力JSONをOSの既定文字コードに依らずUTF-8で読む","検査する","予期しない例外は理由を出して拒否する"],
#  "引数":[],
#  "戻り値":[],
#  "副作用":{"exit":"違反時と検査不能時は終了コード2"},
#  "エラー":{"UTF-8・JSON解析失敗":"拒否して理由をstderrへ出す","予期しない例外":"拒否して理由をstderrへ出す"}}
def main():
    try:
        # Windowsの既定(cp932)では日本語の遮断文字列が化けて素通りするため、UTF-8を明示する。
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
        data = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("入力がJSONオブジェクトではありません")
        check(data)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001  # 検査を完了できない場合は許可せず拒否する
        deny("検査を完了できないため拒否しました: %s" % exc)


if __name__ == "__main__":
    main()
