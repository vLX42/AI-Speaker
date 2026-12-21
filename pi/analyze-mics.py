# /// script
# dependencies = ["numpy", "scipy"]
# ///
"""Health report for an 8-channel ReSpeaker 6-mic recording (channels 1-6 mics, 7-8 loopback).

Record on the Pi (raw device, no resampling), copy the file here, then:
    arecord -D hw:seeed8micvoicec -f S32_LE -r 48000 -c 8 -d 10 /tmp/base.wav
    uv run pi/analyze-mics.py base.wav
"""
import sys
import wave

import numpy as np
from scipy import signal


def load(path):
    w = wave.open(path)
    n, fr = w.getnchannels(), w.getframerate()
    assert w.getsampwidth() == 4, "expects S32_LE"
    x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i4").reshape(-1, n)
    return x, fr


def db(v):
    return 20 * np.log10(np.maximum(v, 1e-12))


def per_channel(x, fr):
    f = x / 2**31
    skip = int(0.3 * fr)  # codec settling
    print("ch    dc     rms    peak  clip  bits  stuck   <100Hz 100-1k  1k-8k  8k-24k   strongest tone")
    for c in range(x.shape[1]):
        raw, ch = x[skip:, c], f[skip:, c]
        ac = ch - ch.mean()
        used = np.bitwise_or.reduce(raw.astype(np.int64) & 0xFFFFFFFF)
        zero_low = (int(used) & -int(used)).bit_length() - 1 if used else 32
        runs = np.flatnonzero(np.diff(raw) != 0)
        stuck = int(np.diff(runs).max()) if len(runs) > 1 else len(raw)
        fq, p = signal.welch(ac, fr, nperseg=8192)
        band = lambda lo, hi: db(np.sqrt(p[(fq >= lo) & (fq < hi)].sum() * (fq[1] - fq[0])))
        k = np.argmax(p[3:]) + 3
        print(
            f"{c + 1:2d} {db(abs(ch.mean())):6.1f} {db(ac.std()):6.1f} {db(np.abs(ac).max()):6.1f} "
            f"{int((np.abs(ch) > 0.999).sum()):5d} {32 - zero_low:5d} {stuck:6d}   "
            f"{band(10, 100):6.1f} {band(100, 1000):6.1f} {band(1000, 8000):6.1f} {band(8000, 24000):6.1f}   "
            f"{fq[k]:7.0f} Hz"
        )


def pairs(x, fr, lo=100, hi=1000, maxlag=24):
    f = x[int(0.3 * fr):, :] / 2**31
    sos = signal.butter(4, [lo, hi], btype="band", fs=fr, output="sos")
    b = signal.sosfiltfilt(sos, f - f.mean(axis=0), axis=0)
    n = x.shape[1]
    print(f"\ncorrelation {lo}-{hi} Hz (upper triangle) and lag of best match in samples (lower triangle)")
    print("     " + " ".join(f"{c + 1:6d}" for c in range(n)))
    for i in range(n):
        row = []
        for j in range(n):
            if i == j:
                row.append("     -")
            elif i < j:
                row.append(f"{np.corrcoef(b[:, i], b[:, j])[0, 1]:6.2f}")
            else:
                seg = slice(maxlag, -maxlag)
                cc = [np.dot(b[seg, i], np.roll(b[:, j], k)[seg]) for k in range(-maxlag, maxlag + 1)]
                row.append(f"{int(np.argmax(cc)) - maxlag:6d}")
        print(f"{i + 1:3d}  " + " ".join(row))


if __name__ == "__main__":
    data, rate = load(sys.argv[1])
    print(f"{sys.argv[1]}: {data.shape[0] / rate:.1f} s, {data.shape[1]} ch, {rate} Hz   (levels in dBFS)")
    per_channel(data, rate)
    pairs(data, rate)
