"""Mic front end for the ReSpeaker 6-Mic array: capture, beam, echo cancellation, wake word.

The card runs at 48 kHz (so the speaker output keeps full quality) and everything
here works at 16 kHz mono blocks of 80 ms:

    8 ch 48 kHz  ->  16 kHz  ->  beam of the 6 mics  ->  echo cancel against ch 7-8  ->  gain  ->  uplink

Channels 7-8 are the HAT's own playback loopback, sampled by the same ADC clock as
the mics, which makes them an exact reference for the echo canceller.
"""
import collections
import os
import queue
import subprocess
import sys
import threading
import time
import wave

import numpy as np
import soxr
from livekit import rtc
from pyopen_wakeword import Model, OpenWakeWord, OpenWakeWordFeatures

from doa import Beam
from music import Music, Subtract

RATE = 16000
CARD_RATE = 48000
CHANNELS = 8            # 1-6 mics, 7-8 playback loopback
CHUNK = 1280            # 80 ms at 16 kHz, the wake word model's step
FRAME = 160             # 10 ms, the echo canceller's step


def log(msg):
    print(f"{time.strftime('%H:%M:%S')}  {msg}", flush=True)


def live_blocks(device):
    """Raw 48 kHz 8-channel S32 blocks of 80 ms from arecord, read in its own thread.

    A slow moment downstream must never back up the sound card: an overrun on this
    card cannot be recovered in place, so if arecord stops it is started again.
    """
    cmd = ["arecord", "-q", "-D", device, "-f", "S32_LE", "-r", str(CARD_RATE), "-c", str(CHANNELS), "-t", "raw"]
    size = CHUNK * (CARD_RATE // RATE) * CHANNELS * 4
    blocks = queue.Queue(maxsize=125)                      # 10 s of audio
    state = {"proc": None, "stop": False}

    def pump():
        while not state["stop"]:
            state["proc"] = proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
            while True:
                raw = proc.stdout.read(size)
                if len(raw) < size:
                    break
                try:
                    blocks.put_nowait(raw)
                except queue.Full:
                    pass                                   # far behind: drop, never block the card
            blocks.put(proc.wait())                        # an int marks a restart
            time.sleep(1.0)

    threading.Thread(target=pump, daemon=True).start()
    failures = 0
    try:
        while True:
            item = blocks.get()
            if isinstance(item, int):
                failures += 1
                if failures > 10:
                    raise SystemExit(f"arecord keeps stopping (exit {item}), giving up")
                if not state["stop"]:
                    log(f"arecord stopped (exit {item}), restarting")
                continue
            failures = 0
            yield item
    finally:
        state["stop"] = True
        if state["proc"]:
            state["proc"].terminate()


def wav_blocks(path):
    """Replay a recording: 8 channels, S32, at 48 kHz (as the card gives it) or 16 kHz."""
    w = wave.open(path)
    assert (w.getnchannels(), w.getsampwidth()) == (CHANNELS, 4) and w.getframerate() in (RATE, CARD_RATE)
    frames = CHUNK * w.getframerate() // RATE
    while True:
        raw = w.readframes(frames)
        if len(raw) < frames * CHANNELS * 4:
            return
        yield raw


class EchoCanceller:
    """WebRTC echo cancellation (AEC3) with the loopback channels as the reference."""

    def __init__(self):
        self.apm = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)

    def process(self, mic, ref):
        """mic, ref: int16 arrays, a whole number of 10 ms frames. Returns the cleaned mic."""
        out = np.empty_like(mic)
        for i in range(0, len(mic), FRAME):
            self.apm.process_reverse_stream(rtc.AudioFrame(ref[i:i + FRAME].tobytes(), RATE, 1, FRAME))
            frame = rtc.AudioFrame(mic[i:i + FRAME].tobytes(), RATE, 1, FRAME)
            self.apm.set_stream_delay_ms(0)                # the reference is sample-aligned with the mics
            self.apm.process_stream(frame)
            out[i:i + FRAME] = np.frombuffer(frame.data, np.int16)
        return out


def to_int16(x):
    return np.clip(x * 32768, -32768, 32767).astype(np.int16)


class FrontEnd:
    def __init__(self, gain_db=12.0, mic=1, echo_cancel=True, without=()):
        self.gain = 10 ** (gain_db / 20)
        self.beam = Beam(mic, without)
        self.aec = EchoCanceller() if echo_cancel else None
        self.music, self.subtract = Music(CHUNK, log=log) if echo_cancel else None, Subtract()
        self.levels = collections.deque(maxlen=25)         # 2 s of: how loud before and after the music was taken out
        self.down = soxr.ResampleStream(CARD_RATE, RATE, CHANNELS, dtype="float32", quality="HQ")
        self.pending = np.zeros((0, CHANNELS), np.float32)

    @property
    def over_music(self):
        """Was the loudest half second of the last two mostly music? Then taking the music out made it a lot quieter: by 5
        to 15 dB when a song sounded like the wake word, and by 0 to 1 dB when a person called over the music."""
        half = np.ones(6)
        before, after = (np.convolve(x, half, "valid") if len(x) > 5 else np.ones(1) for x in np.array(self.levels).reshape(-1, 2).T)
        i = int(np.argmax(after))
        return bool(before[i] > 2 * after[i])              # 3 dB

    def steer(self, azimuth):
        self.beam.steer(azimuth)

    def feed(self, raw, rate=CARD_RATE):
        """Raw S32 8-channel bytes in, a list of (mics float (1280, 6), uplink int16 (1280,), reference level) out."""
        x = np.frombuffer(raw, "<i4").reshape(-1, CHANNELS).astype(np.float32) / 2**31
        if rate != RATE:
            x = self.down.resample_chunk(x)
        self.pending = np.concatenate([self.pending, x])
        out = []
        while len(self.pending) >= CHUNK:
            block, self.pending = self.pending[:CHUNK], self.pending[CHUNK:]
            mics, ref = block[:, :6], block[:, 6:].mean(axis=1)
            y = self.beam.process(mics).astype(np.float32)
            if self.music:
                playing = self.music.next(y)
                before = float((y ** 2).mean())
                if playing is not None:
                    y = self.subtract.process(y, playing)
                self.levels.append((before, float((y ** 2).mean()) if playing is not None else before))
            y = to_int16(y)
            if self.aec:
                y = self.aec.process(y, to_int16(ref))
            up = np.clip(y.astype(np.float32) * self.gain, -32768, 32767).astype("<i2")
            out.append((mics, up, float(np.sqrt((ref ** 2).mean()))))
        return out


class WakeWord:
    """One or more wake word models on the same features. A model is a built-in name or the path to an openWakeWord
    .tflite, with its own threshold after a colon if it needs another one: "hey_jarvis", "~/jarvis/wake/jarvis_v1.tflite:0.7".

    With several models, one that is past its threshold but not SURE needs a hint of the word from another one within
    the last second. Singing scored 0.40 and 0.42 on hey_jarvis, and so do real calls with music on. In 14 minutes of
    radio the other two gave that hint 0.5 % of the time. With over_music, when the sound was mostly music, every model
    needs one, however sure it is: a song scored 0.99 on jarvis_v1.

    With a check trained on the voices of this house (train_wake.py makes it), that and the first model decide together
    instead: what one is unsure of, the other can settle. But the check only learned what the TV sounds like, so it likes
    all ordinary talk in Danish a bit. It cannot wake him when the first model hears next to nothing (ALONE).

    LiveKit's own "hey jarvis" model has the last word when it is there: talk that fools the first two rarely sounds like
    the name to that one too, so it only has to have heard a trace of it (AGREE). With the TV on it takes more
    (AGREE_TV): two films that got him to 0.95 and 0.92 on the first model had 0.11 there. Real calls that day had 0.19
    or more. On the 62 recorded calls it costs 5, so it is not for all day."""

    SURE, HINT = 0.5, 0.02
    ALONE = 0.3                                           # what the first model has to say by itself, whatever the check says
    CHECK = "~/jarvis/wake/house.npz"
    LIMIT = 0.55                                          # how sure the first model and the check have to be together
    AGREE = 0.1                                           # what LiveKit has to have heard within the last 0.8 s
    AGREE_TV = 0.2                                        # the same while the TV is on
    LIVEKIT = "~/jarvis/livekit"                          # hey_jarvis.onnx, and lib/ with livekit-wakeword and onnxruntime

    def __init__(self, models=("hey_jarvis",), threshold=0.5):
        self.models = []                                   # name, threshold, detector
        self.tv_on = False                                 # kept up to date by the assistant, see watch_tv()
        for spec in [models] if isinstance(models, str) else models:
            model, _, own = spec.partition(":")
            path = os.path.expanduser(model)
            try:
                oww = OpenWakeWord.from_builtin(Model(model))
            except ValueError:
                if not os.path.exists(path):
                    log(f"wake word model {path} is not there, going on without it")
                    continue
                oww = OpenWakeWord.from_model(path)
            self.models.append((os.path.basename(path).removesuffix(".tflite"), float(own or threshold), oww))
        if not self.models:
            raise SystemExit("no wake word model")
        self.features = OpenWakeWordFeatures.from_builtin()
        self.check = self.heard = None
        path = os.path.expanduser(self.CHECK)
        if os.path.exists(path):
            with np.load(path) as f:
                self.check = {k: f[k] for k in ("weights", "bias", "sure")}
            self.heard = np.zeros((self.check["weights"].size // 96, 96), np.float32)   # the last 1.3 s, as the models see it
            log("the wake word is checked against the voices of this house")
        self.livekit = self.load_livekit() if self.check else None
        self.recent = collections.deque(maxlen=round(RATE / CHUNK))   # the last second of scores
        self.score(bytes(CHUNK * 2))          # the feature model starts with 8 s of silence to chew through

    def load_livekit(self):
        folder = os.path.expanduser(self.LIVEKIT)
        if not os.path.exists(folder + "/hey_jarvis.onnx"):
            return None
        sys.path.append(folder + "/lib")
        try:
            import onnxruntime
            from livekit.wakeword import WakeWordModel
            o = onnxruntime.SessionOptions()               # one thread that sleeps when it waits, there is plenty of time
            o.intra_op_num_threads = o.inter_op_num_threads = 1
            o.add_session_config_entry("session.intra_op.allow_spinning", "0")
            model = WakeWordModel(models=[folder + "/hey_jarvis.onnx"], sess_options=o)
        except Exception as e:                             # he can do without it
            log(f"no second opinion on the wake word: {type(e).__name__}: {e}")
            return None
        log("LiveKit has to agree on the wake word")
        return model

    def score(self, pcm, over_music=False):
        """16 kHz mono int16 bytes in; out comes (score, name, threshold) of the model that is closest to triggering,
        or furthest past it."""
        best = {name: 0.0 for name, _, _ in self.models}
        for emb in self.features.process_streaming(pcm):
            if self.check:
                self.heard = np.concatenate([self.heard[1:], np.asarray(emb, np.float32).reshape(1, 96)])
            for name, _, oww in self.models:
                for prob in oww.process_streaming(emb):
                    best[name] = max(best[name], float(prob))
        self.recent.append(best)
        if self.livekit:
            best["livekit"] = self.livekit.predict(np.frombuffer(pcm, np.int16))["hey_jarvis"]
        if self.check:
            best["house"] = float(self.heard.ravel() @ self.check["weights"] + self.check["bias"])
            return self.checked(over_music)
        out = []
        for name, need, _ in self.models:
            score = best[name]
            if len(self.models) > 1 and (over_music or need < self.SURE):
                score = max(r[name] for r in self.recent)  # the hint may come a moment after the word itself
                if max(r[n] for r in self.recent for n in r if n != name) < self.HINT:
                    need = 1.0 if over_music else self.SURE
            out.append((score, name, need))
        top = max(out, key=lambda s: s[0] - s[2])
        if top[0] > top[2]:
            self.recent.clear()                            # or the same word would count again
        return top

    def checked(self, over_music):
        """The same answer as score(), when there is a trained check: how sure the first model is and what the check says,
        added up. The two may peak a moment apart, so both get 0.3 s. Comes out as 0 to 1, with LIMIT as the limit."""
        name = self.models[0][0]
        last = list(self.recent)[-4:]
        p = min(max(max(r[name] for r in last), 1e-4), 1 - 1e-4)
        total = np.log(p / (1 - p)) + max(r["house"] for r in last) - self.check["sure"]
        score, need = float(1 / (1 + np.exp(-total))), self.LIMIT
        if over_music and max(r[n] for r in self.recent for n in r if n not in (name, "house", "livekit")) < self.HINT:
            need = 1.0                                     # it was not trained on singing
        if p < self.ALONE:
            need = 1.0
        heard = f"{name}({p:.2f})+house"
        if self.livekit:
            agrees = max(r["livekit"] for r in list(self.recent)[-10:])
            heard += f"+livekit({agrees:.2f})"
            if agrees < (self.AGREE_TV if self.tv_on else self.AGREE):
                need = 1.0
        if score > need:
            self.recent.clear()                            # but never reset LiveKit: it then missed 6 more of 62 calls
        return score, heard, need
