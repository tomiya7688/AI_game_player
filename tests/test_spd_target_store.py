"""テンプレートの保存・読み込みと、起動口の試験。合成した画面だけを使い、復号は差し替える。"""

import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_game_player import spd_target_cli, spd_target_finder
from ai_game_player.spd_hud_failure import SpdHudFailure, SpdHudFailureKind
from ai_game_player.spd_target_finder import (
    SpdTargetFailure,
    SpdTargetFailureKind,
    SpdTargetFinder,
)
from tests.test_spd_target_finder import _button, _screen


# {
#   "責務": {"_document": "正しい形の保存内容を1件つきで作る"},
#   "処理": ["24×24の模様つきデータを持つ辞書を作る"],
#   "引数": {},
#   "戻り値": {"document": "保存内容の辞書"}
# }
def _document() -> dict:
    gray = base64.b64encode(bytes((i * 37) % 256 for i in range(24 * 24))).decode(
        "ascii"
    )
    return {
        "format": "spd_target_templates",
        "version": 1,
        "templates": {"start": {"width": 24, "height": 24, "gray_base64": gray}},
    }


# {
#   "責務": {"SpdTargetStoreTest": "保存と読み込み、起動口の動きを確かめる"},
#   "フィールド": {"dir": "一時フォルダ", "path": "保存ファイル", "screen": "合成した画面"}
# }
class SpdTargetStoreTest(unittest.TestCase):
    # {
    #   "責務": {"setUp": "一時フォルダと合成した画面を用意する"},
    #   "処理": ["一時フォルダを作り、終了時に消す"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.path = self.dir / "templates.json"
        self.screen = _screen((_button(), 60, 40, 1.0))

    # {
    #   "責務": {"_finder": "合成画面のボタンを覚えた照合部品を返す"},
    #   "処理": ["startとして覚える"],
    #   "引数": {},
    #   "戻り値": {"finder": "SpdTargetFinder"}
    # }
    def _finder(self) -> SpdTargetFinder:
        finder = SpdTargetFinder()
        finder.learn("start", self.screen, 60, 40, 48, 32)
        return finder

    # {
    #   "責務": {"_assert_rejected": "保存ファイルの読み込みが指定の種類で失敗することを確かめる"},
    #   "処理": ["内容を書いて読み込む"],
    #   "引数": {"payload": "ファイルのbytes"},
    #   "戻り値": []
    # }
    def _assert_rejected(self, payload: bytes) -> None:
        self.path.write_bytes(payload)
        with self.assertRaises(SpdTargetFailure) as caught:
            SpdTargetFinder.load(self.path)
        self.assertEqual(caught.exception.kind, SpdTargetFailureKind.INVALID_FILE)

    # {
    #   "責務": {"test_round_trip": "読み直した照合部品が同じ候補を返すことを確かめる"},
    #   "処理": ["保存して読み直し、同じ画面で比べる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_round_trip(self) -> None:
        finder = self._finder()
        finder.save(self.path)
        expected = finder.find(self.screen, "start")
        self.assertTrue(expected)
        self.assertEqual(
            SpdTargetFinder.load(self.path).find(self.screen, "start"), expected
        )
        self.assertEqual(list(self.dir.iterdir()), [self.path])

    # {
    #   "責務": {"test_rejects_broken_files": "壊れた内容を全体で拒否することを確かめる"},
    #   "処理": ["JSONでない・版違い・長さ違い・模様なし・大きさ違反などを読み込ませる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_broken_files(self) -> None:
        self.path.write_text(json.dumps(_document()), encoding="utf-8")
        SpdTargetFinder.load(self.path)
        good = _document()["templates"]["start"]
        flat = base64.b64encode(bytes(24 * 24)).decode("ascii")
        broken_entries = [
            {**good, "width": 25},
            {**good, "width": True},
            {**good, "width": 8},
            {**good, "height": spd_target_finder.MAX_SCREEN_SIDE + 1},
            {**good, "gray_base64": "!!!!"},
            {**good, "gray_base64": flat},
            {**good, "extra": 1},
            {"width": 24, "height": 24},
            None,
        ]
        documents: list[object] = [
            {**_document(), "version": 2},
            {**_document(), "version": True},
            {**_document(), "format": "other"},
            {**_document(), "templates": []},
            {**_document(), "templates": {" ": good}},
            {**_document(), "templates": {str(i): good for i in range(65)}},
            [],
        ]
        documents += [
            {**_document(), "templates": {"ok": good, "bad": entry}}
            for entry in broken_entries
        ]
        payloads = [json.dumps(document).encode() for document in documents]
        payloads += [b"not json", b"\xff", b"[" * 100_000]
        for payload in payloads:
            with self.subTest(payload=payload[:120]):
                self.path.write_bytes(payload)
                with self.assertRaises(SpdTargetFailure):
                    SpdTargetFinder.load(self.path)
        self._assert_rejected(b"not json")

    # {
    #   "責務": {"test_rejects_large_file": "上限を超えるファイルを拒否することを確かめる"},
    #   "処理": ["上限を小さく差し替えて読み込む"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_rejects_large_file(self) -> None:
        with mock.patch.object(spd_target_finder, "MAX_TEMPLATE_FILE_BYTES", 16):
            self._assert_rejected(json.dumps(_document()).encode())

    # {
    #   "責務": {"test_failed_save_keeps_file": "保存に失敗しても元のファイルと一時ファイルの状態が保たれることを確かめる"},
    #   "処理": ["置き換えの失敗・大きさの超過・件数の超過を起こす"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_failed_save_keeps_file(self) -> None:
        self.path.write_bytes(b"original")
        finder = self._finder()
        cases = [
            (
                mock.patch("os.replace", side_effect=OSError),
                SpdTargetFailureKind.FILE_ERROR,
            ),
            (
                mock.patch.object(spd_target_finder, "MAX_TEMPLATE_FILE_BYTES", 16),
                SpdTargetFailureKind.LIMIT_EXCEEDED,
            ),
            (
                mock.patch.object(spd_target_finder, "MAX_TEMPLATES", 0),
                SpdTargetFailureKind.LIMIT_EXCEEDED,
            ),
        ]
        for patch, kind in cases:
            with (
                self.subTest(kind=kind),
                patch,
                self.assertRaises(SpdTargetFailure) as caught,
            ):
                finder.save(self.path)
            self.assertEqual(caught.exception.kind, kind)
            self.assertEqual(self.path.read_bytes(), b"original")
            self.assertEqual(list(self.dir.iterdir()), [self.path])

    # {
    #   "責務": {"_run": "起動口を差し替えの復号で実行し、出力を受け取る"},
    #   "処理": ["標準出力と標準エラーを捕まえる"],
    #   "引数": {"command": "learnかfind", "extra": "追加の引数", "decode": "復号の関数（省略時は合成画面を返す）"},
    #   "戻り値": {"result": "(終了コード, 標準出力, 標準エラー)"}
    # }
    def _run(self, command: str, *extra: str, decode=None) -> tuple[int, str, str]:
        screen = self.dir / "screen.png"
        screen.write_bytes(b"png")
        argv = [
            command,
            "--templates",
            str(self.path),
            "--screen",
            str(screen),
            "--name",
            "start",
            *extra,
        ]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = spd_target_cli.main(argv, decode=decode or (lambda png: self.screen))
        return code, out.getvalue(), err.getvalue()

    # {
    #   "責務": {"test_cli_learn_then_find": "learnで覚えた対象をfindで見つけられることを確かめる"},
    #   "処理": ["learnしてfindし、候補の中心を確かめる"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_cli_learn_then_find(self) -> None:
        self.assertEqual(self._run("learn", "--rect", "60,40,48,32"), (0, "", ""))
        code, out, err = self._run("find")
        self.assertEqual((code, err), (0, ""))
        first = json.loads(out)[0]
        self.assertEqual((first["center_x"], first["center_y"]), (84, 56))

    # {
    #   "責務": {"test_cli_failures": "失敗が終了コード1と種類の名前になり、読めない保存ファイルを上書きしないことを確かめる"},
    #   "処理": ["壊れた保存ファイル・復号の失敗・引数の誤り・保存ファイルなしを起こす"],
    #   "引数": {},
    #   "戻り値": []
    # }
    def test_cli_failures(self) -> None:
        code, _, err = self._run("find")
        self.assertEqual((code, err.split(":")[0]), (1, "file_error"))
        code, _, err = self._run("learn", "--rect", "1,2,3")
        self.assertEqual((code, err.split(":")[0]), (1, "invalid_config"))

        # {
        #   "責務": {"fail": "復号の失敗を起こす"},
        #   "処理": ["型つきの失敗を送出する"],
        #   "引数": {"png": "PNGのbytes"},
        #   "戻り値": []
        # }
        def fail(png: bytes) -> None:
            raise SpdHudFailure(SpdHudFailureKind.IMAGE_UNREADABLE, "broken")

        code, _, err = self._run("learn", "--rect", "60,40,48,32", decode=fail)
        self.assertEqual((code, err.split(":")[0]), (1, "image_unreadable"))
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"broken")
        code, _, err = self._run("learn", "--rect", "60,40,48,32")
        self.assertEqual((code, err.split(":")[0]), (1, "invalid_file"))
        self.assertEqual(self.path.read_bytes(), b"broken")


if __name__ == "__main__":
    unittest.main()
