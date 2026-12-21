"""固定版2048の終了表示を指定時刻で停止して描画し、fade途中と完了の回帰資料を保存する。"""

from __future__ import annotations

import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import zlib

from tools.reference_game_2048_launcher import (
    LoopbackStaticServer,
    find_browser_executable,
)
from tools.reference_game_2048_source import PinnedGameSource


BOARD = [[2, 4, 8, 16], [4, 8, 16, 32], [8, 16, 32, 64], [16, 32, 64, 2]]
SCORE = 752
# CIの所有window captureと同じ904x648になる描画条件。
VIEWPORT = {"width": 1205, "height": 864}
DEVICE_SCALE_FACTOR = 0.75
ANIMATION_TIMES_MS = {"mid-fade": 1400, "settled": 2000}


# {
#   責務: [main: 終了表示のfade資料とmanifestを再生成する]
#   処理: [保存状態で終局画面を開き、CSS animationを指定時刻で停止してBGRAとhashを保存する。
#     保存状態は描画だけに使い、認識器へは渡さない]
#   引数: [コマンドライン: --output-directory]
#   戻り値: [int: 成功なら0]
# }
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-directory",
        type=Path,
        default=Path("tests/fixtures/2048/terminal-fade"),
    )
    arguments = parser.parse_args()
    try:
        from PIL import Image
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        parser.error(f"資料の生成にはPillowとplaywrightが必要です: {error}")
    source = PinnedGameSource(Path("build/reference_games/2048"))
    server = LoopbackStaticServer()
    url = server.start(source.materialize())
    output = arguments.output_directory
    output.mkdir(parents=True, exist_ok=True)
    state = {
        "grid": {
            "size": 4,
            "cells": [
                [{"position": {"x": x, "y": y}, "value": BOARD[y][x]} for y in range(4)]
                for x in range(4)
            ],
        },
        "score": SCORE,
        "over": True,
        "won": False,
        "keepPlaying": False,
    }
    frames = {}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=str(find_browser_executable()), headless=True
            )
            try:
                page = browser.new_page(
                    viewport=VIEWPORT, device_scale_factor=DEVICE_SCALE_FACTOR
                )
                page.add_init_script(
                    'localStorage.setItem("gameState", JSON.stringify('
                    + json.dumps(state)
                    + "));"
                )
                page.goto(url)
                page.locator(".game-message.game-over").wait_for()
                page.evaluate("document.fonts.ready")
                for name, time_ms in ANIMATION_TIMES_MS.items():
                    page.evaluate(
                        "t => document.getAnimations().forEach("
                        "a => { a.pause(); a.currentTime = t; })",
                        time_ms,
                    )
                    opacity = page.evaluate(
                        "getComputedStyle("
                        "document.querySelector('.game-message')).opacity"
                    )
                    image = Image.open(io.BytesIO(page.screenshot())).convert("RGBA")
                    pixels = image.tobytes("raw", "BGRA")
                    (output / f"{name}.bgra.zlib").write_bytes(zlib.compress(pixels, 9))
                    frames[name] = {
                        "animation_time_ms": time_ms,
                        "overlay_opacity": float(opacity),
                        "width": image.width,
                        "height": image.height,
                        "bgra_sha256": sha256(pixels).hexdigest(),
                    }
            finally:
                browser.close()
    finally:
        server.close()
    manifest = {
        "source_commit": source.lock["commit"],
        "capture_method": "playwright-headless-page-screenshot; "
        "document.getAnimations() paused at animation_time_ms",
        "viewport_css_pixels": VIEWPORT,
        "device_scale_factor": DEVICE_SCALE_FACTOR,
        "score": SCORE,
        "frames": frames,
    }
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
