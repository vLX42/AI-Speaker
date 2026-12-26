"""What the HDMI output is playing, lined up with what the mics hear of it, so it can be taken out of their sound.

player/tap/jarvis_tap.c leaves a copy of the music in shared memory. It gets there about half a second before the
receiver's speakers play it. How long exactly changes with every pause, so the last seconds of both are compared to
find it: every second until it is found, every few seconds after that (the two clocks drift by about 0.01 ms per
second). The filter does the fine work, as long as the copy comes a little before the sound.

The music is only subtracted, about 9 dB of it. The usual echo canceller (AEC3) takes out 25 dB, but it turns the voice
down with it: with the music louder than the voice "Jarvis" was heard less often than without any cleaning.
"""
import queue
import threading

import numpy as np
import soxr

RATE = 16000
PATH = "/dev/shm/jarvis_music"
HEARD, BACK = 4.0, 6.5                                     # seconds of mic sound, and of music to look for it in
EARLY = 0.010                                              # how much the music is kept ahead of the sound
SURE = 12.0                                                # peak over median; unrelated sounds give about 7


class Subtract:
    """Learns how the music sounds at the mic and subtracts that, following it as people move and the volume changes.
    A frequency domain Kalman filter in partitions, for stereo."""

    BLOCK, PARTS, KEEP = 640, 10, 0.998                    # 10 blocks of 40 ms: the room's echo is part of it

    def __init__(self):
        bins = self.BLOCK + 1
        self.w = np.zeros((2, self.PARTS, bins), np.complex64)
        self.x = np.zeros((2, self.PARTS, bins), np.complex64)
        self.p = np.full((2, self.PARTS, bins), 0.1, np.float32)       # how unsure each part still is
        self.noise = np.full(bins, 1e-3, np.float32)
        self.last = np.zeros((2, self.BLOCK), np.float32)

    def process(self, mic, music):
        """mic: float32, a whole number of blocks. music: the same length in stereo."""
        out, n = np.empty_like(mic), self.BLOCK
        for i in range(0, len(mic), n):
            new = music[i:i + n].T
            self.x = np.roll(self.x, 1, axis=1)
            self.x[:, 0] = np.fft.rfft(np.concatenate([self.last, new], axis=1), axis=1)
            self.last = new
            e = mic[i:i + n] - np.fft.irfft((self.w * self.x).sum(axis=(0, 1)))[n:]
            err = np.fft.rfft(np.concatenate([np.zeros(n, np.float32), e])).astype(np.complex64)
            self.noise = 0.8 * self.noise + 0.2 * np.abs(err) ** 2
            power = (self.p * np.abs(self.x) ** 2).sum(axis=(0, 1)) * 0.5 + self.noise + 1e-8
            gain = self.p * np.conj(self.x) / power
            step = np.fft.irfft(gain * err, axis=2)
            step[:, :, n:] = 0
            self.w = (self.KEEP * (self.w + np.fft.rfft(step, axis=2))).astype(np.complex64)
            self.p = (self.KEEP ** 2 * (1 - 0.5 * np.real(gain * self.x)) * self.p
                      + (1 - self.KEEP ** 2) * np.abs(self.w) ** 2 + 1e-9).astype(np.float32)
            out[i:i + n] = e
        return out


class Music:
    def __init__(self, block, path=PATH, log=lambda text: None):
        self.block, self.path, self.log = block, path, log
        self.map = None
        self.heard = np.zeros(int(HEARD * RATE), np.float32)
        self.blocks = 0                                    # mic blocks so far: the clock everything is counted in
        self.pos = None                                    # the frame of the music this mic block ends at
        self.other = None                                  # a place that differs from pos, seen once
        self.written = self.still = 0
        self.next_look = 0
        self.busy, self.found = False, queue.Queue()

    def _open(self):
        try:
            m = np.memmap(self.path, np.uint8, "r")
            self.rate, self.frames = (int(v) for v in m[8:16].view("<u4"))
            ring = m[16:].view("<i2").reshape(-1, 2)
            if len(ring) == self.frames and 8000 <= self.rate <= 192000:
                self.map, self.ring, self.count = m, ring, m[:8].view("<u8")
                self.written = int(self.count[0])
        except (OSError, ValueError):
            pass

    def _take(self, start, frames):
        return self.ring[np.arange(start, start + frames) % self.frames].astype(np.float32) / 32768

    def _compare(self, heard, music, start, rate, block):
        """Where in this stretch of music the mics were at the end of `block`. In its own thread: the mics never wait."""
        try:
            m = soxr.resample(music.mean(axis=1), rate, RATE, quality="LQ")
            n = 1 << 18
            x = np.fft.rfft(heard, n) * np.conj(np.fft.rfft(m, n))
            x /= np.abs(x) + 1e-9
            f = np.fft.rfftfreq(n, 1 / RATE)
            x[(f < 150) | (f > 5000)] = 0
            c = np.abs(np.fft.irfft(np.conj(x), n))[:len(m) - len(heard)]
            k = int(np.argmax(c))
            sure = c[k] / (np.median(c) + 1e-12)
            first = np.flatnonzero(c[k:k + RATE // 20] > 0.4 * c[k])        # of two speakers the nearer one
            self.found.put((start + int((k + int(first[-1]) + len(heard)) * rate / RATE), sure, block))
        finally:
            self.busy = False

    def _settle(self, step):
        """Take in what the last comparison found."""
        while not self.found.empty():
            place, sure, block = self.found.get()
            place += (self.blocks - block) * step + int(EARLY * self.rate)
            if sure < SURE:
                continue
            slack = 0.003 * self.rate
            if self.pos is not None and abs(place - self.pos) <= slack:
                self.other = None
            elif self.pos is None or (self.other is not None and abs(place - self.other) <= slack):
                self.log(f"music found, the mics hear it {(self.written - place) / self.rate * 1000:.0f} ms after the player"
                         if self.pos is None else f"music moved {(place - self.pos) / self.rate * 1000:+.0f} ms")
                self.pos, self.other = place, None
            else:                                          # wait for a second opinion, and get it soon
                self.other, self.next_look = place, self.blocks

    def next(self, mic):
        """The music that belongs to this mic block (float32, RATE): stereo float32, or None when there is none."""
        self.blocks += 1
        n = len(mic)
        self.heard = np.concatenate([self.heard[n:], mic])
        if self.map is None:
            if self.blocks % 25 == 1:
                self._open()
            return None
        step = self.rate * n // RATE
        if self.pos is not None:
            self.pos += step
        if self.other is not None:
            self.other += step
        now = int(self.count[0])
        self.still = 0 if now != self.written else self.still + 1
        self.written = now
        self.rate = int(self.map[8:12].view("<u4")[0])
        if self.still * n > 1.0 * RATE:                    # nothing new for a second: paused or stopped
            self.pos = self.other = None
            self.next_look = self.blocks + int(1.5 * RATE / n)
            while not self.found.empty():
                self.found.get()
            return None
        self._settle(step)
        if self.blocks >= self.next_look and not self.busy and now > BACK * self.rate:
            self.busy = True
            self.next_look = self.blocks + int((1.0 if self.pos is None or self.other is not None else 5.0) * RATE / n)
            start = now - int(BACK * self.rate)
            threading.Thread(target=self._compare, daemon=True, args=(
                self.heard.copy(), self._take(start, now - start), start, self.rate, self.blocks)).start()
        if self.pos is None:
            return None
        edge = self.rate // 100                            # a little extra on both sides, so the pieces join cleanly
        first = self.pos - step - edge
        if first < now - self.frames or first + step + 2 * edge > now:
            return None
        y = soxr.resample(self._take(first, step + 2 * edge), self.rate, RATE, quality="MQ")
        return y[RATE // 100:RATE // 100 + n]
