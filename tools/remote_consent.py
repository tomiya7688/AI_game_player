"""外部送信の同意（config/remote_consent.json）を利用者が確認・変更する道具（Issue #226）。

設計書: doc/design/issue-226-remote-consent.md
アプリ本体は同意ファイルを読むだけで書きません。書くのは利用者が実行するこの道具か手編集だけです。

    python tools/remote_consent.py list
    python tools/remote_consent.py allow <宛先ホスト> <区分...>
    python tools/remote_consent.py auto <宛先ホスト> <区分...>
    python tools/remote_consent.py revoke <宛先ホスト> [区分...]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ai_game_player.consent_store import (  # noqa: E402
    DEFAULT_CONSENT_PATH,
    DESTINATION_PATTERN,
    MAX_GRANTS,
    ConsentStore,
)
from ai_game_player.data_inventory import load_data_inventory  # noqa: E402


# {
#   "責務": "同意ファイルの組を読む。壊れたファイルは上書きせず中止する",
#   "処理": ["無ければ空", "アプリが読める形かConsentStoreで確かめる"],
#   "引数": {"path": "同意ファイル"},
#   "戻り値": {"grants": "組の一覧"},
#   "エラー": {"ValueError": "形式が不正"}
# }
def read_grants(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    grants = data.get("grants", []) if isinstance(data, dict) else None
    if not isinstance(grants, list) or (
        grants and not ConsentStore(lambda: data)._grants()
    ):
        raise ValueError(f"{path} の形式が不正です。手で直すか削除してください")
    return grants


# {
#   "責務": "引数に従って同意を表示または変更する",
#   "処理": ["区分が同意で送れる区分か、宛先がホスト名かを調べる", "該当する組を置き換えて書き戻す", "内包区分が足りなければ知らせる"],
#   "引数": {"argv": "コマンド引数", "path": "同意ファイル"},
#   "戻り値": {"code": "終了コード"}
# }
def main(argv: list[str] | None = None, path: Path = DEFAULT_CONSENT_PATH) -> int:
    inventory = load_data_inventory()
    eligible = sorted(inventory.remote_eligible_classes())
    parser = argparse.ArgumentParser(
        description="外部送信の同意を確認・変更します。区分: " + ", ".join(eligible)
    )
    parser.add_argument("action", choices=("list", "allow", "auto", "revoke"))
    parser.add_argument("destination", nargs="?", help="宛先のホスト名")
    parser.add_argument("classes", nargs="*", help="データ区分")
    args = parser.parse_args(argv)
    try:
        grants = read_grants(path)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    if args.action == "list":
        print(f"同意ファイル: {path}")
        for grant in grants:
            print(
                f"{grant['destination']}  {grant['data_class']}  {grant.get('mode', 'allow')}"
            )
        if not grants:
            print("同意はありません（端末外へは送りません）")
        return 0
    destination = (args.destination or "").lower()
    if DESTINATION_PATTERN.fullmatch(destination) is None:
        parser.error("宛先はホスト名で指定してください（URLではありません）")
    if set(args.classes) - set(eligible):
        parser.error("同意できる区分: " + ", ".join(eligible))
    if args.action != "revoke" and not args.classes:
        parser.error("区分を1つ以上指定してください")
    targets = set(args.classes)
    kept = [
        grant
        for grant in grants
        if grant["destination"] != destination
        or (targets and grant["data_class"] not in targets)
    ]
    if args.action != "revoke":
        kept += [
            {"data_class": name, "destination": destination, "mode": args.action}
            for name in sorted(targets)
        ]
    if len(kept) > MAX_GRANTS:
        parser.error("同意の件数が上限を超えます")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps({"grants": kept}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)
    print(f"更新しました: {path}")
    if args.action != "revoke":
        granted = {g["data_class"] for g in kept if g["destination"] == destination}
        missing = sorted(inventory.effective_classes(targets) - granted)
        if missing:
            print("送るには内包する区分の同意も必要です: " + " ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
