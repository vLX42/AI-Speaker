"""Who is speaking, judged by the pitch of the voice. Runs on the Pi, on the audio of the wake word.

A man's speaking voice usually sits around 85 to 155 Hz and a woman's around 165 to 255 Hz,
so with one of each in the house the pitch of "Hey Jarvis" is enough to tell them apart.
It is a guess, not an identification: a guest gets one of the two names, and a voice close
to the dividing line, or too little clear speech, gives no name at all. People call "Hey
Jarvis" with a raised voice, so the guess is made again as the request itself is heard:
Listener collects the pitch over the wake word and everything said until Jarvis answers.

Settings (optional) in ~/jarvis/voices.json:
    {"low": "bo", "high": "anna", "split_hz": 165, "margin_hz": 12}
"low" and "high" name the person with the lower and the higher voice (the same names as the
Spotify accounts in spotify.json); without them the pitch is only logged. A pitch within
margin_hz of split_hz is left undecided. The log line of every wake word shows the
measured pitch, so the split can be set from real use.
"""
import json
import os

import numpy as np

SETTINGS = "~/jarvis/voices.json"
DEFAULTS = {"low": None, "high": None, "split_hz": 165.0, "margin_hz": 12.0}
LOW_HZ, HIGH_HZ = 70.0, 400.0       # where a speaking voice can be
FRAME, HOP = 0.048, 0.012           # seconds
MIN_VOICED = 10                     # frames of clear voice needed for an answer (0.12 s)


def frame_pitches(x, rate, floor=0.0, level_out=None):
    """The pitch in Hz of every clearly voiced frame of x (mono float or int samples).

    Frame by frame: the strongest repeat period of the waveform between 70 and 400 Hz, kept only where
    the frame is loud enough and repeats clearly. floor is a level a frame must also exceed (so quiet
    background between sentences is not taken for the voice); level_out, a list, gets this piece's loud level.
    """
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean()
    n, hop = int(FRAME * rate), int(HOP * rate)
    if len(x) < n or not x.any():
        return []
    lo, hi = int(rate / HIGH_HZ), int(rate / LOW_HZ)
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    level = np.sqrt((frames ** 2).mean(axis=1))
    top_level = float(np.percentile(level, 95))
    if level_out is not None:
        level_out.append(top_level)
    loud = level > max(0.25 * top_level, floor)
    spec = np.fft.rfft(frames * np.hanning(n), 2 * n, axis=1)
    freq = np.fft.rfftfreq(2 * n, 1 / rate)
    spec[:, freq > 1000] = 0                             # the pitch lives in the low end; drop hiss and sibilants
    ac = np.fft.irfft(np.abs(spec) ** 2, axis=1)[:, :hi + 2]
    ac = ac / (ac[:, :1] + 1e-12)
    found = []
    for r, ok in zip(ac, loud):
        if not ok:
            continue
        seg = r[lo:hi + 1]
        top = seg.max()
        if top < 0.5:                                    # does not repeat clearly: not a voiced sound
            continue
        k = lo + int(np.argmax(seg >= 0.9 * top))        # the shortest period that is nearly as good: no octave drops
        while k < hi and r[k + 1] > r[k]:
            k += 1
        a, b, c = r[k - 1], r[k], r[k + 1]
        shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        found.append(rate / (k + shift))
    return found


def pitch(x, rate):
    """(median Hz, voiced frames) for the speech in x; (None, n) when too little clear voice was found."""
    found = frame_pitches(x, rate)
    return (float(np.median(found)), len(found)) if len(found) >= MIN_VOICED else (None, len(found))


class Voices:
    def __init__(self, settings=SETTINGS):
        self.cfg = dict(DEFAULTS)
        try:
            self.cfg.update(json.load(open(os.path.expanduser(settings))))
        except (OSError, ValueError):
            pass

    def name_for(self, found):
        """(name or None, text for the log) from the pitches of the voiced frames heard so far."""
        if len(found) < MIN_VOICED:
            return None, f"voice unclear ({len(found)} voiced frames)"
        hz = float(np.median(found))
        note = f"pitch {hz:.0f} Hz over {len(found) * HOP:.1f} s of voice"
        split, margin = self.cfg["split_hz"], self.cfg["margin_hz"]
        if abs(hz - split) < margin:
            return None, note + ", too close to the dividing line"
        name = self.cfg["low"] if hz < split else self.cfg["high"]
        return name, note + (f" -> {name}" if name else ", no name set for that voice")

    def who(self, x, rate):
        return self.name_for(frame_pitches(x, rate))

    def listener(self):
        return Listener(self)


class Listener:
    """Collects the voice of one conversation, piece by piece, and says who it sounds like so far."""

    def __init__(self, voices, block=0.5, most=12.0):
        self.voices, self.block, self.most = voices, block, most
        self.found, self.pending, self.heard, self.loudest = [], [], 0.0, 0.0

    def add(self, pcm, rate):
        """More audio: 16-bit mono samples as bytes or an array. Cheap; pitch is worked out per half second."""
        if self.heard >= self.most:                        # enough to judge by
            return
        x = np.frombuffer(pcm, dtype="<i2") if isinstance(pcm, (bytes, bytearray)) else np.asarray(pcm)
        self.pending.append(x)
        if sum(len(p) for p in self.pending) >= self.block * rate:
            self.flush(rate)

    def flush(self, rate):
        if not self.pending:
            return
        x, self.pending = np.concatenate(self.pending), []
        self.heard += len(x) / rate
        level = []
        self.found += frame_pitches(x, rate, floor=0.2 * self.loudest, level_out=level)   # as loud as the voice so far
        self.loudest = max(self.loudest, *level)

    def who(self):
        return self.voices.name_for(self.found)
