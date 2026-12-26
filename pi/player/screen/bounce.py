#!/usr/bin/env python3
"""A Jarvis logo that bounces round the HDMI screen like an old DVD player, on black. The music goes out over HDMI, so
the screen cannot be off, and on an OLED TV nothing should stand still. Draws straight into /dev/fb0 (group video).
New colour at every edge. When it hits a corner exactly, it celebrates.
"""
import colorsys
import os
import signal
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SYS = "/sys/class/graphics/fb0/"
FPS, STEP, BRIGHT = 25, 3, 0.7                             # STEP pixels per frame, both ways


def read(name):
    return open(SYS + name).read().strip()


def logo():
    with open(os.path.join(HERE, "logo.pgm"), "rb") as f:
        assert f.readline().strip() == b"P5"
        w, h = (int(v) for v in f.readline().split())
        f.readline()
        return np.frombuffer(f.read(), np.uint8).reshape(h, w)


def paint(mask, hue):
    """The logo in one colour, for each of the screen's pixels."""
    rgb = [int(255 * BRIGHT * c) for c in colorsys.hsv_to_rgb(hue % 1.0, 0.85, 1.0)]
    out = np.zeros(mask.shape + (4,), np.uint8)
    for i, c in enumerate(rgb):
        out[..., i] = mask.astype(np.uint16) * c // 255
    return out


def move(at, way, room):
    at += way * STEP
    if at <= 0 or at >= room:
        return min(max(at, 0), room), -way, True
    return at, way, False


def main():
    width, height = (int(v) for v in read("virtual_size").split(","))
    if read("bits_per_pixel") != "32":
        sys.exit("needs a screen with 32 bits per pixel")
    screen = np.memmap("/dev/fb0", np.uint8, "r+", shape=(height, int(read("stride")), 1))[:, :width * 4].reshape(height, width, 4)
    mask = logo()
    h, w = mask.shape
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    x, y, dx, dy, hue, party = width // 3, height // 4, 1, 1, 0.06, 0
    image = paint(mask, hue)
    screen[:] = 0
    try:
        while True:
            start = time.monotonic()
            ox, oy = x, y
            x, dx, side = move(x, dx, width - w)
            y, dy, top = move(y, dy, height - h)
            if side or top:
                hue += 0.13
                party = 4 * FPS if side and top else party
            if party:
                party -= 1
                hue += 0.03
            if side or top or party:
                image = paint(mask, hue)
            # draw first, then wipe what stuck out of it, so it does not flicker
            screen[y:y + h, x:x + w] = image
            if x > ox:
                screen[oy:oy + h, ox:x] = 0
            elif x < ox:
                screen[oy:oy + h, x + w:ox + w] = 0
            if y > oy:
                screen[oy:y, ox:ox + w] = 0
            elif y < oy:
                screen[y + h:oy + h, ox:ox + w] = 0
            time.sleep(max(0.0, 1 / FPS - (time.monotonic() - start)))
    finally:
        screen[:] = 0


if __name__ == "__main__":
    main()
