#!/usr/bin/env python3
"""ReSpeaker 6-Mic Circular Array LED ring: 12 APA102 RGB LEDs on SPI0, power enable on GPIO5.

Runs as the normal user (groups spi + gpio), no sudo:
    python3 ~/src/leds.py demo               # cycles through the animations below
    python3 ~/src/leds.py comet              # a dot with a fading tail, colour drifts
    python3 ~/src/leds.py aurora             # slow waves of green, cyan and violet
    python3 ~/src/leds.py ember              # an orange glow that slowly turns, with one red light (the assistant's idle look)
    python3 ~/src/leds.py muted              # purple that fades to black and back (the mics are off)
    python3 ~/src/leds.py spinbow            # rotating rainbow
    python3 ~/src/leds.py breathe 0 80 255   # whole ring pulsing in one colour (R G B)
    python3 ~/src/leds.py rainbow            # still rainbow, stays on
    python3 ~/src/leds.py color 0 0 255      # all LEDs one colour (R G B, 0-255)
    python3 ~/src/leds.py one 3 255 0 0      # only LED 3 (0-11), to find where LED 0 sits
    python3 ~/src/leds.py off
Animations run until Ctrl-C, or until leds.py is started again (a new run replaces the old one).
Keep one going after logout:  setsid nohup python3 ~/src/leds.py demo >/dev/null 2>&1 &
Optional: --brightness 1..31 (default 6, the LEDs are very bright).
"""
import argparse
import colorsys
import math
import os
import signal
import subprocess
import sys
import threading
import time

import spidev

NUM_LEDS = 12
POWER_GPIO = 5
PIDFILE = "/tmp/leds.pid"
FPS = 50


def power(on):
    # pinctrl keeps the pin state after this script exits (gpiozero would reset it)
    subprocess.run(["pinctrl", "set", str(POWER_GPIO), "op", "dh" if on else "dl"], check=True)


def take_over(replace_listener=False):
    """Stop an animation started earlier, so two runs never fight over the ring.

    The assistant (assistant.py) also drives the ring. A plain leds.py run will not
    kill it: stop the assistant first (its process id is in /tmp/leds.pid).
    """
    try:
        old = int(open(PIDFILE).read())
        cmdline = open(f"/proc/{old}/cmdline", "rb").read()
        if old != os.getpid() and b"assistant.py" in cmdline and not replace_listener:
            sys.exit(f"The assistant is using the LED ring. Stop it first: kill {old}")
        if old != os.getpid() and (b"leds.py" in cmdline or b"assistant.py" in cmdline):
            os.kill(old, signal.SIGTERM)
            time.sleep(0.3)
    except (OSError, ValueError):
        pass
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))


def show(spi, pixels, brightness):
    frame = [0x00] * 4                                   # start frame
    for r, g, b in pixels:
        frame += [0xE0 | brightness, b, g, r]            # APA102 order is blue, green, red
    frame += [0xFF] * 4                                  # end frame clocks the data through
    spi.xfer2(frame)


def hsv(h, s=1.0, v=1.0):
    # v squared: the eye sees brightness roughly logarithmically, this makes fades look even
    return tuple(int(255 * c) for c in colorsys.hsv_to_rgb(h % 1.0, s, v * v))


def blend(c1, c2):
    """Add two colours, as two lights shining on the same spot."""
    return tuple(min(255, x + y) for x, y in zip(c1, c2))


def comet(t):
    head = (t * 1.4) % 1.0 * NUM_LEDS
    hue = t * 0.05
    px = []
    for i in range(NUM_LEDS):
        behind = (head - i) % NUM_LEDS                   # how far this LED is behind the head
        px.append(hsv(hue + behind * 0.012, 1.0 - 0.6 * math.exp(-behind * 2), math.exp(-behind * 0.55)))
    return px


def aurora(t):
    px = []
    for i in range(NUM_LEDS):
        a = 2 * math.pi * i / NUM_LEDS
        wave = 0.5 + 0.5 * math.sin(a * 2 + t * 0.9) * math.sin(a - t * 0.37)
        hue = 0.38 + 0.22 * math.sin(a + t * 0.23) + 0.08 * math.sin(t * 0.11)   # green .. cyan .. violet
        px.append(hsv(hue, 0.9, 0.15 + 0.85 * wave))
    return px


def ember(t):
    """A glowing orange ring that slowly turns, with one redder light wandering round it at its own pace."""
    red = t / 21.0 * NUM_LEDS                              # once round in 21 s
    px = []
    for i in range(NUM_LEDS):
        a = 2 * math.pi * (i / NUM_LEDS - t / 16.0)        # the glow itself goes round in 16 s
        wave = 0.5 + 0.5 * math.cos(a)
        # deep orange. No higher than hue 0.05: above that these LEDs' strong green makes it look yellow
        hue = 0.034 + 0.010 * wave
        d = abs((i - red + NUM_LEDS / 2) % NUM_LEDS - NUM_LEDS / 2)
        near = math.exp(-(d / 1.1) ** 2)
        px.append(hsv(hue * (1 - near), 1.0, max(0.42 + 0.50 * wave, near)))
    return px


def spinbow(t):
    return [hsv(i / NUM_LEDS - t * 0.35) for i in range(NUM_LEDS)]


def muted(t):
    """Purple that slowly fades to black and back: the mics are off."""
    k = (0.5 + 0.5 * math.cos(t * 2 * math.pi / 5.0)) ** 2
    return [(int(150 * k), 0, int(255 * k))] * NUM_LEDS


def breathe(t, rgb=(0, 80, 255)):
    k = (0.5 - 0.5 * math.cos(t * 2 * math.pi / 3.5)) ** 2 * 0.97 + 0.03
    return [tuple(int(c * k) for c in rgb)] * NUM_LEDS


ANIMATIONS = {"comet": comet, "aurora": aurora, "ember": ember, "muted": muted, "spinbow": spinbow, "breathe": breathe}


def demo(t, each=12.0, fade=1.5):
    names = ["comet", "aurora", "spinbow", "breathe"]
    slot, into = divmod(t, each)
    cur = ANIMATIONS[names[int(slot) % len(names)]](t)
    if into > each - fade:                               # crossfade into the next one
        nxt = ANIMATIONS[names[(int(slot) + 1) % len(names)]](t)
        k = (into - (each - fade)) / fade
        cur = [tuple(int(a * (1 - k) + b * k) for a, b in zip(p, q)) for p, q in zip(cur, nxt)]
    return cur


class Ring(threading.Thread):
    """The ring as the assistant's status light.

    idle: a dim orange glow that slowly turns, with one redder light going round at its own pace.
    muted: purple that slowly fades to black and back, in place of idle.
    listening: light runs in from the far side and gathers into an arc pointing at the person, white-hot
        in the middle with coloured flanks; it widens with their voice while waves in the opposite
        colours flow round the ring into it. All colours drift slowly through the spectrum.
    thinking: two comets in opposite colours chasing each other.
    speaking: a rainbow wave opens from the side facing the person and spreads round both ways with the
        assistant's voice, with a bright rim at its edge, over slowly turning dim colours.
    alarm: the whole ring flashes through the colours while a timer or alarm rings.
    error: red pulses.  A state set with hold=seconds falls back to idle afterwards.
    """

    def __init__(self, offset_deg=0.0, reverse=False):
        super().__init__(daemon=True)
        take_over(replace_listener=True)
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = 8_000_000
        power(True)
        self.angles = [(offset_deg + (-1 if reverse else 1) * i * 360 / NUM_LEDS) % 360 for i in range(NUM_LEDS)]
        self.state, self.azimuth, self.since, self.hold = "idle", 0.0, time.monotonic(), None
        self.muted = None                                  # when the mics were turned off, or None
        self.level = 0.0                                   # 0..1, set by the player while speaking
        self.mic = 0.0                                     # 0..1, the person's voice level while listening
        self.voice = self.ear = 0.0                        # the two levels, smoothed for the eye
        self.running = True

    def set(self, state, azimuth=None, hold=None):
        if azimuth is not None:
            self.azimuth = azimuth
        if state != self.state or hold:
            self.state, self.since, self.hold = state, time.monotonic(), hold

    def mute(self, on):
        self.muted = time.monotonic() if on else None

    def nearest_led(self, azimuth):
        return min(range(NUM_LEDS), key=lambda i: abs((self.angles[i] - azimuth + 180) % 360 - 180))

    def frame(self, now):
        age = now - self.since
        if self.hold and age > self.hold:
            self.state, self.hold, age = "idle", None, 0.0
        if self.state == "listening":
            self.ear += (self.mic - self.ear) * (0.5 if self.mic > self.ear else 0.08)
            gather = min(1.0, age / 0.35)                  # the first 0.35 s: light runs in from the far side
            front, width = 180.0 * (1.0 - gather), 22.0 + 34.0 * self.ear
            drift = now * 0.12                             # the colours wander slowly through the whole spectrum
            px = []
            for a in self.angles:
                d = abs((a - self.azimuth + 180) % 360 - 180)
                arc = math.exp(-(d / width) ** 2) * gather * (0.75 + 0.25 * self.ear)
                sweep = math.exp(-((d - front) / 24.0) ** 2) * (1.0 - gather)
                wave = (0.5 + 0.5 * math.sin(d / 26.0 + age * 5.5)) * 0.30 * math.sqrt(d / 180.0)   # flows towards the arc
                k = min(1.0, arc + sweep)
                core = hsv(drift + d / 300.0, 1.0 - 0.75 * math.exp(-(d / 14.0) ** 2), math.sqrt(k))   # white-hot middle
                px.append(blend(core, hsv(drift + 0.5 + d / 360.0, 1.0, math.sqrt(wave))))             # opposite colours
            return px, 10
        if self.state == "thinking":                       # two comets chasing each other, in opposite colours
            head, px = (now * 1.9) % 1.0 * NUM_LEDS, []
            for i in range(NUM_LEDS):
                one, two = (head - i) % NUM_LEDS, (head - i + NUM_LEDS / 2) % NUM_LEDS
                px.append(blend(hsv(now * 0.25 + one * 0.05, 1.0 - 0.5 * math.exp(-one * 2), math.exp(-one * 0.5)),
                                hsv(now * 0.25 + 0.5 + two * 0.05, 1.0 - 0.5 * math.exp(-two * 2), math.exp(-two * 0.5))))
            return px, 6
        if self.state == "speaking":
            level = min(1.0, self.level)
            self.voice += (level - self.voice) * (0.6 if level > self.voice else 0.12)
            v, spread = self.voice, 18.0 + 115.0 * self.voice      # never all the way round: the far side stays dim
            drift = now * 0.10
            px = []
            for a in self.angles:
                d = abs((a - self.azimuth + 180) % 360 - 180)
                body = 1.0 / (1.0 + math.exp((d - spread) / 10.0)) * (0.30 + 0.70 * v)
                rim = math.exp(-((d - spread) / 16.0) ** 2) * v
                swirl = 0.10 + 0.06 * math.sin(math.radians(a) * 2 + now * 2.2)
                c = blend(hsv(drift + d / 260.0, 1.0, math.sqrt(body)),            # a rainbow from the middle outwards
                          hsv(drift + d / 260.0 + 0.08, 0.25, math.sqrt(rim)))     # nearly white rim at the wave's edge
                px.append(blend(c, hsv(drift + 0.5 + a / 360.0, 1.0, math.sqrt(swirl))))   # slow turning colours behind
            return px, 8
        if self.state == "alarm":                          # a timer rings: the whole ring flashes through the colours
            beat = 0.5 + 0.5 * math.sin(age * 2 * math.pi * 2.0)
            return [hsv(age * 0.9 + a / 360.0, 1.0, 0.25 + 0.75 * beat) for a in self.angles], 12
        if self.state == "error":
            k = 0.5 + 0.5 * math.sin(age * 10)
            return [(int(255 * k), 0, 0)] * NUM_LEDS, 8
        since = self.muted
        return (ember(now), 2) if since is None else (muted(now - since), 4)

    def run(self):
        while self.running:
            px, brightness = self.frame(time.monotonic())
            show(self.spi, px, brightness)
            self.level *= 0.85                             # the voice level decays between updates
            self.mic *= 0.85
            time.sleep(1 / 40)
        show(self.spi, [(0, 0, 0)] * NUM_LEDS, 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=["demo", *ANIMATIONS, "rainbow", "color", "one", "off"])
    p.add_argument("args", nargs="*", type=int)
    p.add_argument("--brightness", type=int, default=6, choices=range(1, 32), metavar="1..31")
    a = p.parse_args()

    take_over()
    spi = spidev.SpiDev()
    spi.open(0, 0)
    spi.max_speed_hz = 8_000_000
    off = [(0, 0, 0)] * NUM_LEDS

    if a.mode == "off":
        show(spi, off, 0)
        power(False)
        return
    power(True)
    time.sleep(0.05)

    if a.mode == "rainbow":
        show(spi, [hsv(i / NUM_LEDS) for i in range(NUM_LEDS)], a.brightness)
    elif a.mode == "color":
        show(spi, [tuple(a.args[:3])] * NUM_LEDS, a.brightness)
    elif a.mode == "one":
        px = list(off)
        px[a.args[0] % NUM_LEDS] = tuple(a.args[1:4])
        show(spi, px, a.brightness)
    else:
        if a.mode == "demo":
            frame = demo
        elif a.mode == "breathe" and len(a.args) >= 3:
            frame = lambda t: breathe(t, tuple(a.args[:3]))
        else:
            frame = ANIMATIONS[a.mode]
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))   # replaced by a newer run: just leave
        t0 = time.monotonic()
        try:
            while True:
                t = time.monotonic() - t0
                show(spi, frame(t), a.brightness)
                time.sleep(max(0.0, 1 / FPS - (time.monotonic() - t0 - t)))
        except KeyboardInterrupt:
            show(spi, off, 0)


if __name__ == "__main__":
    main()
