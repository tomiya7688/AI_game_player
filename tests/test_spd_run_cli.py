"""SPDの字形の保存と起動口の試験。ホスト・画面・入力・復号はすべて代役。"""

import contextlib
import gzip
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest

from ai_game_player.spd_adapter import PNG_END
from ai_game_player.spd_host import SpdHostSession
from ai_game_player.spd_hud_failure import SpdHudFailure
from ai_game_player.spd_hud_glyphs import REGIONS
from ai_game_player.spd_hud_recognizer import SpdHudRecognizer
from ai_game_player.spd_hud_store import load_hud_templates, save_hud_templates
from ai_game_player.spd_run_cli import main
from ai_game_player.spd_save_models import SpdGameState

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 1280, 720) + PNG_END
STATE = SpdGameState(1, 1, 0, False, "WARRIOR", 20, 20, 1, 0, 10, 0, 0)


# {
#   "責務": "架空の字形を描いたHUDの画素を作る",
#   "処理": ["文字ごとに違う形を、項目の領域へ緑で描く"],
#   "引数": [],
#   "戻り値": {"pixels": "1280×720の画素"}
# }
def _pixels():
    pixels = [[(0, 0, 0)] * 1280 for _ in range(720)]
    for name, text in (("hp", "20/20"), ("depth", "1"), ("exp", "0/10")):
        x, y = REGIONS[name][0], REGIONS[name][1]
        for index, char in enumerate(text):
            code = "0123456789/".index(char) + 1
            for bit in range(15):
                if bit % 3 == 0 or code >> (bit % 4) & 1:
                    pixels[y + 1 + bit // 3][x + index * 5 + bit % 3] = (200, 200, 0)
    return pixels


PIXELS = _pixels()


# {
#   "責務": "FakeHost: 起動と停止の回数を数える代役",
#   "フィールド": {"starts/stops": "回数", "config": "受け取った設定", "failure": "生存確認で送出する失敗"}
# }
class FakeHost:
    def __init__(self):
        self.starts = self.stops = 0
        self.config = self.failure = None

    # {"責務": "工場として設定を受け取る", "処理": ["保持して自分を返す"], "引数": {"config": "設定"}, "戻り値": {"host": "FakeHost"}}
    def __call__(self, config):
        self.config = config
        return self

    # {"責務": "起動を数える", "処理": ["固定のSessionを返す"], "引数": [], "戻り値": {"session": "SpdHostSession"}}
    def start(self):
        self.starts += 1
        return SpdHostSession(":91", Path("."), Path("game.log"), 1)

    # {"責務": "生存確認", "処理": ["指定があれば送出する"], "引数": [], "戻り値": []}
    def ensure_running(self):
        if self.failure is not None:
            raise self.failure

    # {"責務": "停止を数える", "処理": ["回数を増やす"], "引数": [], "戻り値": []}
    def stop(self):
        self.stops += 1


# {
#   "責務": "FakeDriver: 固定の画面を返し、押されたキーを記録する",
#   "フィールド": {"keys": "押されたキー"}
# }
class FakeDriver:
    def __init__(self):
        self.keys = []

    # {"責務": "固定の画面を返す", "処理": ["PNGを返す"], "引数": [], "戻り値": {"png": "bytes"}}
    def capture_png(self):
        return PNG

    # {"責務": "キーを記録する", "処理": ["一覧へ追加する"], "引数": {"key": "キー名"}, "戻り値": []}
    def press_key(self, key):
        self.keys.append(key)


# {
#   "責務": "SpdRunCliTest: 字形の保存と起動口の受入条件を確かめる",
#   "フィールド": {"directory": "一時領域", "host/driver": "代役"}
# }
class SpdRunCliTest(unittest.TestCase):
    # {"責務": "代役と入力ファイルを用意する", "処理": ["字形と座標表を書く"], "引数": [], "戻り値": []}
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.templates = self.directory / "hud.json"
        recognizer = SpdHudRecognizer()
        recognizer.learn(PIXELS, STATE)
        save_hud_templates(recognizer, self.templates)
        self.layout = self.directory / "layout.json"
        self.layout.write_text(
            json.dumps(
                {
                    "width": 1280,
                    "height": 720,
                    "keys": {"wait_turn": "space", "search": "s"},
                    "confirmed": ["wait_turn"],
                }
            ),
            encoding="utf-8",
        )
        self.host = FakeHost()
        self.driver = FakeDriver()

    # {"責務": "代役を渡して起動口を呼ぶ", "処理": ["出力を捨てて終了コードを返す"], "引数": {"argv": "引数"}, "戻り値": {"code": "終了コード"}}
    def _main(self, argv, **overrides):
        options = {
            "decode": lambda _png: PIXELS,
            "host_factory": self.host,
            "driver_factory": lambda _display: self.driver,
            "runner": lambda *_args: b"Shattered Pixel Dungeon\n",
        }
        options.update(overrides)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(value) for value in argv], **options)
        self.stderr = err.getvalue()
        return code

    # {"責務": "runの引数を作る", "処理": ["共通の引数へ追加分を足す"], "引数": {"extra": "追加の引数"}, "戻り値": {"argv": "一覧"}}
    def _run_argv(self, *extra):
        return [
            "run",
            "--spd-root", self.directory / "spd",
            "--work-dir", self.directory / "work",
            "--layout", self.layout,
            "--hud-templates", self.templates,
            "--allow", "wait_turn",
            *extra,
        ]

    def test_saved_templates_read_the_same_values(self):
        original = SpdHudRecognizer()
        original.learn(PIXELS, STATE)
        expected = original.recognize(PIXELS, 0.0)
        self.assertEqual(expected.values["hp"], 20)
        self.assertEqual(load_hud_templates(self.templates).recognize(PIXELS, 0.0), expected)

    def test_broken_template_files_are_rejected_before_the_host_starts(self):
        good = self.templates.read_text(encoding="utf-8")
        document = json.loads(good)
        glyph = document["glyphs"][0]
        cases = {
            "missing": None,
            "not_json": "{",
            "version": json.dumps({**document, "version": 2}),
            "empty": json.dumps({**document, "glyphs": []}),
            "duplicate": good.replace('"version": 1', '"version": 1, "version": 1'),
            "row": json.dumps({**document, "glyphs": [{**glyph, "rows": ["012"]}]}),
            "huge": " " * 1_048_577,
        }
        for name, content in cases.items():
            with self.subTest(name):
                self.templates.unlink(missing_ok=True)
                if content is not None:
                    self.templates.write_text(content, encoding="utf-8")
                with self.assertRaises(SpdHudFailure):
                    load_hud_templates(self.templates)
                self.assertEqual(self._main(self._run_argv("--execute")), 1)
                self.assertEqual(self.host.starts, 0)

    def test_dry_run_sends_nothing(self):
        self.assertEqual(self._main(self._run_argv("--steps", "2")), 0, self.stderr)
        self.assertEqual(self.driver.keys, [])
        self.assertEqual((self.host.starts, self.host.stops), (1, 1))

    def test_execute_sends_only_the_allowed_key(self):
        code = self._main(self._run_argv("--steps", "2", "--execute"))
        self.assertEqual(code, 0, self.stderr)
        self.assertEqual(self.driver.keys, ["space", "space"])
        self.assertEqual(self.host.stops, 1)

    def test_host_is_stopped_once_after_a_failure_or_interrupt(self):
        for failure in (RuntimeError("boom"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__):
                self.host.failure = failure
                self.host.stops = 0
                self.assertEqual(self._main(self._run_argv("--execute")), 1)
                self.assertEqual(self.host.stops, 1)
                self.assertEqual(self.driver.keys, [])

    def test_wrong_window_sends_nothing(self):
        code = self._main(self._run_argv("--execute"), runner=lambda *_a: b"other\n")
        self.assertEqual(code, 1)
        self.assertEqual(self.driver.keys, [])
        self.assertEqual(self.host.stops, 1)

    def test_invalid_arguments_do_not_start_the_host(self):
        for extra in (("--steps", "0"), ("--steps", "51"), ("--allow", "search")):
            with self.subTest(extra=extra):
                self.assertEqual(self._main(self._run_argv(*extra)), 1)
                self.assertEqual(self.host.starts, 0)

    # {"責務": "読めない字形を含む保存が、既存ファイルを置き換えないことを確かめる", "処理": ["「-」を覚えた認識部を保存する"], "引数": [], "戻り値": []}
    def test_unreadable_glyph_does_not_replace_the_template_file(self):
        before = self.templates.read_bytes()
        recognizer = load_hud_templates(self.templates)
        recognizer.templates.add("-", 1, ((1, 1, 1),))
        with self.assertRaises(SpdHudFailure):
            save_hud_templates(recognizer, self.templates)
        self.assertEqual(self.templates.read_bytes(), before)

    # {"責務": "解像度の違う座標表を起動前に拒否することを確かめる", "処理": ["幅と高さを変えて呼ぶ"], "引数": [], "戻り値": []}
    def test_layout_of_another_size_does_not_start_the_host(self):
        document = json.loads(self.layout.read_text(encoding="utf-8"))
        for name, value in (("width", 1920), ("height", 1080)):
            with self.subTest(name):
                self.layout.write_text(json.dumps({**document, name: value}), encoding="utf-8")
                self.assertEqual(self._main(self._run_argv("--execute")), 1)
                self.assertEqual(self.host.starts, 0)

    # {"責務": "相対パスを絶対パスにしてホストへ渡すことを確かめる", "処理": ["相対パスで実行する"], "引数": [], "戻り値": []}
    def test_relative_directories_are_passed_to_the_host_as_absolute(self):
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.directory)
        base = Path.cwd()
        argv = self._run_argv("--spd-root", "spd", "--work-dir", "work")
        self.assertEqual(self._main(argv), 0, self.stderr)
        self.assertEqual(self.host.config.spd_root, base / "spd")
        self.assertEqual(self.host.config.work_dir, base / "work")

    def test_learn_hud_writes_templates_from_screen_and_save(self):
        self.templates.unlink()
        screen = self.directory / "screen.png"
        screen.write_bytes(PNG)
        save = self.directory / "game.dat"
        hero = {
            "HP": 20, "HT": 20, "lvl": 1, "exp": 0, "STR": 10, "pos": 0,
            "class": "WARRIOR", "inventory": [],
        }
        game = {
            "version": 932, "seed": 1, "depth": 1, "score": 0,
            "amuletObtained": False, "hero": hero,
        }
        save.write_bytes(gzip.compress(json.dumps(game).encode()))
        argv = ["learn-hud", "--screen", screen, "--save", save, "--hud-templates", self.templates]
        self.assertEqual(self._main(argv), 0, self.stderr)
        values = load_hud_templates(self.templates).recognize(PIXELS, 0.0).values
        self.assertEqual((values["hp"], values["depth"]), (20, 1))
        self.templates.write_text("{", encoding="utf-8")
        self.assertEqual(self._main(argv), 1)
        self.assertEqual(self.templates.read_text(encoding="utf-8"), "{")


if __name__ == "__main__":
    unittest.main()
