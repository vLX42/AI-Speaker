"""Teaches the wake word the voices of this house, from the recordings made on the /record page (takes.py).

    ~/jarvis/venv/bin/python ~/jarvis/train_wake.py            trains, tests on calls it has not seen, writes nothing
    ~/jarvis/venv/bin/python ~/jarvis/train_wake.py --save     and writes ~/jarvis/wake/house.npz (restart Jarvis after it)

It does not train a new wake word model. It trains a small check that is added to what the general "Hey Jarvis" model says:
a weighted sum over the last 16 speech embeddings, which that model works from anyway.
Calls come from the recordings with a person's name, also turned down and with the TV mixed in. What to ignore is "other".
The slow part, about a third of the length of the recordings, is kept in training/features and only done once per recording.
house.npz is made from your voices, so it stays on the Pi, like the recordings.
"""
import argparse
import glob
import os
import wave

import numpy as np

HOME = os.path.expanduser(os.environ.get("JARVIS_HOME", "~/jarvis"))
SOUND, FEATURES, OUT = (os.path.join(HOME, *p) for p in (("training",), ("training", "features"), ("wake", "house.npz")))
RATE, BLOCK = 16000, 1280               # 80 ms
SEEN, DIMS = 16, 96                     # embeddings the check looks at (1.3 s), numbers in each
FOLDS = 5


# ---- sound to features

def sound(path):
    """The cleaned-up channel, read in pieces because a quarter of an hour of seven channels is a lot of memory."""
    out = []
    with wave.open(path) as w:
        while piece := w.readframes(10 * RATE):
            out.append(np.frombuffer(piece, "<i2").reshape(-1, w.getnchannels())[:, -1].copy())
    return np.concatenate(out) if out else np.zeros(0, "<i2")


def loud(x):
    return np.percentile(np.abs(x[:len(x) // 1600 * 1600].astype(np.float32)).reshape(-1, 1600).max(1), 90) + 1


def features(name, make):
    """scores (n, 1) of the general model, embeddings (n, 96) and level (n,), one row per 80 ms."""
    path = os.path.join(FEATURES, name + ".npz")
    if not os.path.exists(path):
        from pyopen_wakeword import Model, OpenWakeWord, OpenWakeWordFeatures
        x, model, seen = make(), OpenWakeWord.from_builtin(Model("hey_jarvis")), OpenWakeWordFeatures.from_builtin()
        rows = []
        for i in range(-RATE * 2 // BLOCK * BLOCK, len(x) - BLOCK + 1, BLOCK):     # two seconds of silence first
            block, score, emb = x[i:i + BLOCK] if i >= 0 else np.zeros(BLOCK, "<i2"), 0.0, np.zeros(DIMS)
            for e in seen.process_streaming(block.astype("<i2").tobytes()):
                emb = np.array(e).ravel()
                score = max([score, *map(float, model.process_streaming(e))])
            if i >= 0:
                rows.append(np.r_[score, emb, block.astype(np.float32).std() / 32768])
        rows = np.array(rows, np.float32)
        os.makedirs(FEATURES, mode=0o700, exist_ok=True)
        np.savez(path, P=rows[:, :1], E=rows[:, 1:-1], L=rows[:, -1])
        print("  listened to", name, flush=True)
    with np.load(path) as f:
        level = f["L"] if f["L"].ndim == 1 else f["L"][:, 1]
        return f["P"][:, 0], f["E"], level


def windows(emb):
    padded = np.concatenate([np.zeros((SEEN - 1, DIMS), np.float32), emb.astype(np.float32)])
    return np.lib.stride_tricks.sliding_window_view(padded, (SEEN, DIMS))[:, 0].reshape(len(emb), -1)


def calls(score, level):
    """Every piece of sound in somebody's recording as (first, last, moment to learn from, is it surely a call)."""
    db = 20 * np.log10(level + 1e-9)
    pieces = []
    for i in np.flatnonzero(db > max(np.percentile(db, 10) + 10, -40)):
        if pieces and i - pieces[-1][1] <= 2:
            pieces[-1][1] = i
        else:
            pieces.append([i, i])
    out = []
    for a, b in pieces:
        if b - a >= 4:                                         # shorter than 0.4 s is not a call
            top = a + int(score[a:b + 10].argmax())
            out.append((a, b, top, score[top] >= 0.15 and b - a < 21))
    return out


# ---- the check

def train(x, yes, weight, hold=1000.0, rounds=400):
    """Logistic regression by accelerated gradient descent. Returns weights and bias for the features as they are."""
    mean, scale = x.mean(0), x.std(0) + 1e-3
    z = np.c_[(x - mean) / scale, np.ones(len(x))].astype(np.float32)
    sign, w = np.where(yes, 1.0, -1.0).astype(np.float32), weight.astype(np.float32)
    v = np.random.default_rng(0).normal(size=z.shape[1]).astype(np.float32)
    for _ in range(20):                                        # how steep it can get decides the step
        v /= np.linalg.norm(v)
        v = z.T @ (w * (z @ v))
    step, ridge = 1.0 / (np.linalg.norm(v) / 4 * 1.05 + hold), np.r_[np.full(z.shape[1] - 1, hold), 0].astype(np.float32)
    now = before = np.zeros(z.shape[1], np.float32)
    for k in range(rounds):
        ahead = now + k / (k + 3) * (now - before)
        slope = z.T @ (-w * sign / (1 + np.exp(np.clip(sign * (z @ ahead), -50, 50)))) + ridge * ahead
        before, now = now, ahead - step * slope
    return now[:-1] / scale, float(now[-1] - (now[:-1] * mean / scale).sum())


def together(score, check):
    """The sum in WakeWord.checked(), over a whole recording."""
    last = lambda v: np.lib.stride_tricks.sliding_window_view(np.r_[np.full(3, v.min()), v], 4).max(1)
    p = np.clip(last(score), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p)) + last(check)


def wakes(total, sure):
    out = []
    for i in np.flatnonzero(total > sure):
        if not out or i - out[-1] >= 12:                       # one second
            out.append(i)
    return out


def heard(at, pieces):
    return sum(any(a <= i <= b + 10 for i in at) for a, b, _, _ in pieces)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--sure", type=float, help="what it takes to wake him: higher is less often. Without it: 0.5 above the "
                                              "highest thing in the TV and talk")
    p.add_argument("--save", action="store_true")
    a = p.parse_args()

    files = [f for f in sorted(glob.glob(os.path.join(SOUND, "*_*.wav"))) if os.path.getsize(f) > 5 * RATE * 14]
    name = lambda f: os.path.basename(f)[:-4]
    ours, others = [f for f in files if not name(f).startswith("other_")], [f for f in files if name(f).startswith("other_")]
    if not ours or not others:
        raise SystemExit("It takes at least one recording with a name and one of TV and talk.")
    tv_file = max(others, key=os.path.getsize)

    def with_tv(f, nr):
        x, tv = sound(f).astype(np.float32) * 0.5, sound(tv_file).astype(np.float32)
        tv = np.resize(np.roll(tv, -nr * 90 * RATE), len(x))
        return np.clip(x + tv * loud(x) / loud(tv) * 0.4, -32768, 32767)       # 8 dB under the voice

    data, copies = {}, {}
    for nr, f in enumerate(ours):
        data[f] = features(name(f), lambda: sound(f))
        copies[f] = [data[f][1], features(name(f) + "+tv", lambda: with_tv(f, nr))[1], features(name(f) + "+low", lambda: sound(f) * 0.2)[1]]
    for f in others:
        data[f] = features(name(f), lambda: sound(f))
    x = {f: [windows(e) for e in copies.get(f, [data[f][1]])] for f in files}
    found = {f: calls(data[f][0], data[f][2]) for f in ours}
    fold = lambda i, f: min(FOLDS - 1, i * FOLDS // len(data[f][0]))

    def learn(leave_out=None):
        rows, yes, weight = [], [], []
        for f in ours:
            for _, _, at, sure in found[f]:
                if sure and fold(at, f) != leave_out:
                    for copy in x[f]:
                        rows.append(copy[max(0, at - 1):at + 2])
        calling = sum(map(len, rows))
        for f in others:
            keep = np.array([i for i in range(len(data[f][0])) if fold(i, f) != leave_out])
            rows.append(x[f][0][keep])
            weight.append(np.where(data[f][0][keep] > 0.02, 10.0, 1.0))        # what fools the general model counts more
        weight = np.concatenate(weight)
        yes = np.r_[np.ones(calling, bool), np.zeros(len(weight), bool)]
        return train(np.concatenate(rows), yes, np.r_[np.full(calling, weight.sum() / calling * 0.3), weight])

    # Every fifth of every recording is judged by a check that never saw it
    checks = {f: np.zeros(len(data[f][0])) for f in files}
    for k in range(FOLDS):
        w, bias = learn(k)
        for f in files:
            part = np.array([fold(i, f) == k for i in range(len(checks[f]))])
            checks[f][part] = x[f][0][part] @ w + bias
    total = {f: together(data[f][0], checks[f]) for f in files}
    np.savez(os.path.join(FEATURES, "tested.npz"), **{name(f): t for f, t in total.items()})
    highest = max(total[f].max() for f in others)
    a.sure = highest + 0.5 if a.sure is None else a.sure

    minutes = sum(len(data[f][0]) for f in others) * BLOCK / RATE / 60
    print(f"\nTested on what it had not seen, with {minutes:.0f} minutes of TV and talk. Clear calls heard, and false wakes:")
    print(f"{'sure':>6} {'false':>6}  " + "  ".join(f"{name(f)[:26]:>26}" for f in ours))
    for sure in sorted({a.sure, *(highest + d for d in (-6, -4, -3, -2, -1, 0, 1, 2, 3))}):
        at = {f: wakes(total[f], sure) for f in files}
        clear = {f: [c for c in found[f] if c[3]] for f in ours}
        print(f"{sure:6.1f} {sum(len(at[f]) for f in others):6d}  " + "  ".join(
            f"{f'{heard(at[f], clear[f])} of {len(clear[f])}':>26}" for f in ours) + ("   <-" if sure == a.sure else ""))
    if a.save:
        w, bias = learn()
        np.savez(OUT, weights=w.astype(np.float32), bias=np.float32(bias), sure=np.float32(a.sure))
        os.chmod(OUT, 0o600)
        print("\nSaved", OUT, "\nRestart Jarvis to use it: systemctl --user restart jarvis")


if __name__ == "__main__":
    main()
