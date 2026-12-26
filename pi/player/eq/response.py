"""Print how evenly the speaker plays, from a recording made by sweep.py:  response.py out.npz [other.npz]

Relative to its own middle (300 Hz to 3 kHz), averaged over the mics that work. The mics sit behind or above the
speaker, so the treble looks weaker here than it is in front of it: trust it below 2 kHz.
"""
import sys

import numpy as np

RATE, N = 48000, 2**21


def response(path):
    z = np.load(path)
    d, sweep, level = z["d"], z["s"], float(z["lv"][1])
    S = np.fft.rfft(sweep * level, N)
    found = np.abs(np.fft.irfft(np.fft.rfft(d[:, 7], N) * np.conj(S), N))
    start = max(0, int(np.argmax(found[:len(d) - len(sweep)])) - 200)          # the louder sweep, in the loopback
    mics = d[start:start + len(sweep) + int(0.4 * RATE), :6]
    loud = mics.std(axis=0)
    mics = mics[:, loud > np.median(loud) / 10]                                # leave a dead mic out
    power = np.abs(S) ** 2
    h = np.fft.irfft(np.fft.rfft(mics, N, axis=0) * (np.conj(S) / (power + 1e-3 * np.median(power)))[:, None], N, axis=0)
    first = int(np.argmax(np.abs(h[:9600]).max(axis=1)))
    h[first + int(0.18 * RATE):-200] = 0                                       # the late echoes of the room
    H, freqs = np.abs(np.fft.rfft(h, axis=0)) ** 2, np.fft.rfftfreq(N, 1 / RATE)
    out = np.array([10 * np.log10(H[(freqs > c / 2**(1 / 6)) & (freqs < c * 2**(1 / 6))].mean(axis=0)).mean() for c in CENTRES])
    return out - np.median(out[(CENTRES > 300) & (CENTRES < 3000)]), mics.shape[1]


CENTRES = 40 * 2 ** (np.arange(0, 51) / 6)
results = [response(p) for p in sys.argv[1:]]
print("mics used:", [n for _, n in results])
for i, c in enumerate(CENTRES):
    row = [r[i] for r, _ in results]
    print(f"{c:6.0f} Hz ", " ".join(f"{v:6.1f}" for v in row), " " + "#" * max(0, int(row[-1] + 30)))
