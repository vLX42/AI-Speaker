"""Turns the light passes from render_room.py into pictures: the room, plus each LED's light in the colour the
speaker's own LED code (pi/leds.py) gives it at that moment.
    python room_lights.py <folder with the passes> still <out.jpg> [seconds into the idle look]
    python room_lights.py <folder with the passes> film <out.webp> [width]
Needs numpy and Pillow. The film has no camera movement: idle, listening, thinking, speaking, idle again."""
import math
import os
import random
import sys
import types

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.modules.setdefault("spidev", types.ModuleType("spidev"))       # the LED code talks to the ring over SPI; not here
sys.path.insert(0, os.path.join(HERE, "..", "pi"))
import leds  # noqa: E402

SRC, MODE, OUTFILE = sys.argv[1], sys.argv[2], sys.argv[3]
EXPOSURE = float(os.environ.get("ROOM_EXPOSURE", 0.36))     # an evening: the lamp is on, the room is dim
LED_GAIN = float(os.environ.get("ROOM_LED", 2.6))
TOWARDS = 50.0            # where the person stands, as the ring sees it: at the camera
FPS = 20


def tone(lin):
    """Scene light to a picture: a film-like curve on the brightest channel, so a strong orange stays orange and
    does not turn yellow; only really bright light fades towards white. Then sRGB."""
    x = np.maximum(lin * EXPOSURE, 0)
    top = np.maximum(x.max(-1, keepdims=True), 1e-6)
    curve = top * (2.51 * top + 0.03) / (top * (2.43 * top + 0.59) + 0.14)
    x = x * np.clip(curve, 0, 1) / top
    white = np.clip((np.log2(top) - 1.5) / 4.0, 0, 1) ** 2 * 0.7
    x = np.clip(x + (x.max(-1, keepdims=True) - x) * white, 0, 1)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def blur(a, r):
    """A soft blur: a box blur three times over, with running sums."""
    for _ in range(3):
        for ax in (0, 1):
            pad = np.pad(a, [(r + 1, r) if i == ax else (0, 0) for i in range(a.ndim)], mode="edge")
            c = np.cumsum(pad, axis=ax, dtype=np.float64)
            n = a.shape[ax]
            a = ((np.take(c, range(2 * r + 1, 2 * r + 1 + n), axis=ax) - np.take(c, range(0, n), axis=ax)) / (2 * r + 1)).astype(np.float32)
    return a


def bloom(lin):
    """What a lens does with a light much brighter than the rest: a faint halo round it."""
    h, w = lin.shape[:2]
    k = 4
    hot = np.maximum(lin * EXPOSURE - 1.0, 0)[:h // k * k, :w // k * k].reshape(h // k, k, w // k, k, 3).mean((1, 3))
    halo = blur(hot, max(2, w // k // 40)) * 0.5 + blur(hot, max(2, w // k // 160)) * 0.5
    halo = np.repeat(np.repeat(halo, k, 0), k, 1)
    halo = blur(np.pad(halo, [(0, h - halo.shape[0]), (0, w - halo.shape[1]), (0, 0)], mode="edge"), 2)
    return lin + halo * 0.25 / EXPOSURE


def picture(lin):
    lin = bloom(lin)
    rng = np.random.default_rng(1)
    out = tone(lin) * 255 + rng.uniform(-0.5, 0.5, lin.shape)        # a little noise against banding in the dark wall
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def load(name, width=None):
    a = np.load(os.path.join(SRC, name + ".npy")).astype(np.float32)
    if width and width != a.shape[1]:
        k = a.shape[1] // width
        if a.shape[1] % width == 0:
            a = a.reshape(a.shape[0] // k, k, width, k, 3).mean((1, 3))
    return a


def ring():
    r = object.__new__(leds.Ring)
    r.angles = [i * 30.0 for i in range(leds.NUM_LEDS)]
    r.state, r.azimuth, r.since, r.hold = "idle", TOWARDS, 0.0, None
    r.level = r.mic = r.voice = r.ear = 0.0
    return r


def light_of(px, brightness):
    """LED values as light. The driver's brightness (1..31) is taken a bit flatter than it is, as a camera would."""
    return np.array(px, np.float32) / 255.0 * (brightness / 6.0) ** 0.6 * LED_GAIN


def talk(t, seed):
    """A voice level that goes up and down like speech: syllables, with a pause now and then."""
    random.seed(seed + int(t * 3.1))
    word = 0.0 if random.random() < 0.18 else random.uniform(0.55, 1.0)
    return word * (0.55 + 0.45 * math.sin(t * 2 * math.pi * 4.3) ** 2)


def film_colours(start=40.0):
    """One loop, 40 steps a second as on the speaker, every second step kept."""
    plan = [("idle", 3.0), ("listening", 2.6), ("thinking", 1.2), ("speaking", 3.4), ("idle", 2.2)]
    r, frames, t, tick = ring(), [], start, 0
    total = sum(d for _, d in plan)
    for state, dur in plan:
        r.state, r.since = state, t
        for _ in range(int(dur * 40)):
            if state == "listening":
                r.mic = max(r.mic, talk(t, 1))
            if state == "speaking":
                r.level = max(r.level, talk(t, 2))
            px, bright = r.frame(t)
            if state == "idle" and t - start > total - 1.2:                # the last second glides back to the first frame
                k = (t - start - (total - 1.2)) / 1.2
                first, b0 = leds.ember(start), 2
                col = light_of(px, bright) * (1 - k) + light_of(first, b0) * k
            else:
                col = light_of(px, bright)
            if tick % (40 // FPS) == 0:
                frames.append(col)
            r.level *= 0.85
            r.mic *= 0.85
            t += 1 / 40
            tick += 1
    return frames


def soften(frames, k=0.45):
    """The states change in one step on the real ring; a camera would smear that over a frame or two."""
    out, prev = [], frames[-1]
    for f in frames:
        prev = prev * k + f * (1 - k)
        out.append(prev)
    return out


if MODE == "preview":
    lin = load("static") + load("all") * np.array([1.0, 0.33, 0.0], np.float32) * 0.5 * LED_GAIN
    picture(lin).save(OUTFILE, quality=92)
elif MODE == "still":
    t = float(sys.argv[4]) if len(sys.argv) > 4 else 40.0
    lin = load("static")
    for i, c in enumerate(light_of(leds.ember(t), 2)):
        lin = lin + load(f"led{i:02d}") * c
    picture(lin).save(OUTFILE, quality=92)
else:
    width = int(sys.argv[4]) if len(sys.argv) > 4 else 800
    room = load("static", width)
    passes = np.stack([load(f"led{i:02d}", width) for i in range(leds.NUM_LEDS)])
    shots = [picture(room + np.einsum("lc,lhwc->hwc", col, passes)) for col in soften(film_colours())]
    shots[0].save(OUTFILE, save_all=True, append_images=shots[1:], duration=1000 // FPS, loop=0, quality=78, method=4)
    print(len(shots), "frames,", shots[0].size, round(os.path.getsize(OUTFILE) / 1e6, 2), "MB")
