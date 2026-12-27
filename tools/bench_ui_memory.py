"""Synthetic benchmark for UiRecognitionMemory.detect_game.

Usage: PYTHONPATH=src python tools/bench_ui_memory.py [--profile]
"""

import argparse
import cProfile
import pstats
import random
import statistics
import tempfile
import time
from pathlib import Path

from ai_game_player.models import DetectedElement
from ai_game_player.screen_capture import ScreenFrame
from ai_game_player.ui_recognition import UiRecognitionMemory

WIDTH, HEIGHT = 1920, 1080
ELEMENT = (200, 60)


# {
#   "責務": "i番目の要素の位置を返す。120件ごとに少しずらし、200件でも全て別の位置にする。",
#   "処理": ["8列15段の格子に置き、層ごとに(9,4)画素ずらす"],
#   "引数": {"index": "要素の番号"},
#   "戻り値": {"tuple": "bbox（左、上、幅、高さ）"}
# }
def position(index):
    layer, rest = divmod(index, 120)
    row, column = divmod(rest, 8)
    return (column * 236 + 10 + layer * 9, row * 70 + 5 + layer * 4, *ELEMENT)


# {
#   "責務": "要素ごとに4x4の濃淡模様を描いた、seed固定の合成画面を作る。",
#   "処理": ["黒い背景に、各要素の16区画を乱数の輝度で塗る"],
#   "引数": {"count": "描く要素数"},
#   "戻り値": {"ScreenFrame": "合成画面"}
# }
def make_frame(count):
    generator = random.Random(501)
    pixels = bytearray(b"\x00\x00\x00\xff" * (WIDTH * HEIGHT))
    for index in range(count):
        left, top, width, height = position(index)
        for gy in range(4):
            for gx in range(4):
                value = generator.randrange(32, 256)
                row = bytes((value, value, value, 255)) * (width // 4)
                for y in range(top + gy * height // 4, top + (gy + 1) * height // 4):
                    offset = (y * WIDTH + left + gx * width // 4) * 4
                    pixels[offset : offset + len(row)] = row
    return ScreenFrame(WIDTH, HEIGHT, bytes(pixels))


# {
#   "責務": "サンプル数ごとにdetect_gameの時間を測って表示する。",
#   "処理": [
#     "要素がある画面（一致）と黒一色の画面（不一致）で5回ずつ測る",
#     "--profile指定時は200件の一致画面をcProfileにかける"
#   ],
#   "引数": {},
#   "戻り値": []
# }
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", action="store_true")
    args = parser.parse_args()
    blank = ScreenFrame(WIDTH, HEIGHT, bytes(b"\x00\x00\x00\xff" * (WIDTH * HEIGHT)))
    with tempfile.TemporaryDirectory() as directory:
        for count in (10, 50, 200):
            memory = UiRecognitionMemory(Path(directory) / f"{count}.json")
            frame = make_frame(count)
            for index in range(count):
                element = DetectedElement("e", "button", position(index), "bench", 0.9)
                memory.record("g", frame, element)
            for label, target in (("match", frame), ("blank", blank)):
                times = []
                for _ in range(5):
                    start = time.perf_counter()
                    found = memory.detect_game(target, "g")
                    times.append((time.perf_counter() - start) * 1000)
                print(
                    f"{count:>4} {label:5} found={len(found):>3} "
                    f"p50={statistics.median(times):8.1f}ms max={max(times):8.1f}ms"
                )
            if args.profile and count == 200:
                profile = cProfile.Profile()
                profile.runcall(memory.detect_game, frame, "g")
                pstats.Stats(profile).sort_stats("tottime").print_stats(8)


if __name__ == "__main__":
    main()
