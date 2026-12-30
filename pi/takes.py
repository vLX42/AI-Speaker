"""Recordings to train the wake word on: one of us walking round the living room saying "Jarvis", or the TV and talk that he
must not wake up for. Started and stopped on the /record page of setup_page.py, but recorded here, by the assistant,
because only the assistant has the mics.

The recordings are 16 kHz wav files, ~/jarvis/training/<who>_<date>-<time>.wav, with seven channels: 1 to 6 are the mics as
they are, 7 is the cleaned-up sound the wake word models get. Who is "other" when nobody calls him in it.
They never leave the Pi on their own.

Every time he wakes up, the last seconds before it are kept too, in training/wakes: <date>-<time>_talk.wav when somebody then
talked with him, _empty.wav when nobody did. The empty ones show what fools him. Only the cleaned-up sound, nothing of the
conversation itself, and only the newest KEEP.
"""
import glob
import json
import os
import queue
import re
import shutil
import threading
import time
import wave

DIR = os.path.join(os.path.expanduser(os.environ.get("JARVIS_HOME", "~/jarvis")), "training")
SHM = os.environ.get("JARVIS_SHM", "/dev/shm")
ASK, STATE = os.path.join(SHM, "jarvis_take.json"), os.path.join(SHM, "jarvis_take.state")
RATE, CHANNELS = 16000, 7
LONGEST = 15 * 60                       # seconds, 200 MB: somebody forgot to press stop
ROOM = 500e6                            # bytes to leave free on the card
WAKES, KEEP = os.path.join(DIR, "wakes"), 300              # 130 kB each


def write(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def keep_wake(sound, at, talked):
    """Saves what woke him: sound is 16 kHz mono int16 bytes, at the time it happened. Returns the name of the file."""
    os.makedirs(WAKES, mode=0o700, exist_ok=True)
    if shutil.disk_usage(WAKES).free < ROOM:
        return None
    name = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(at))}_{'talk' if talked else 'empty'}.wav"
    with os.fdopen(os.open(os.path.join(WAKES, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f, wave.open(f, "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes(sound)
    for old in sorted(glob.glob(os.path.join(WAKES, "*_*.wav")))[:-KEEP]:
        os.unlink(old)
    return name


class Takes:
    """Lives in the assistant's audio loop. block() gets every 80 ms of sound while no conversation is running."""

    def __init__(self, ring=None):
        import numpy                        # here, because the web page also uses this file and runs without it
        self.np = numpy
        self.ring, self.who, self.sound, self.length, self.told = ring, None, None, 0.0, 0.0

    def block(self, pcm, mics):
        """True while recording: then he must not wake up from it."""
        if os.path.exists(ASK):
            try:
                text = open(ASK).read()
                os.unlink(ASK)
                ask = json.loads(text)
            except (OSError, ValueError):
                ask = {}
            if ask.get("who") and not self.who and time.time() - ask.get("at", 0) < 30:
                self.start(ask["who"])
            elif self.who and ask.get("stop"):
                self.stop("saved")
        if not self.who:
            return False
        np = self.np
        self.sound.put(np.column_stack([np.clip(mics * 32768, -32768, 32767).astype("<i2"), np.frombuffer(pcm, "<i2")]))
        self.length += len(mics) / RATE
        if not self.writer.is_alive():
            self.stop("failed")
        elif self.length >= LONGEST:
            self.stop("saved")
        elif self.length - self.told >= 0.5:
            self.tell("recording")
        return True

    def muted(self):
        """The mics are off: save what is running, and tell the page when somebody wants to start one."""
        if self.who:
            self.stop("saved")
        if os.path.exists(ASK):
            os.unlink(ASK)
            self.tell("muted")

    def tell(self, state):
        self.told = self.length
        write(STATE, {"state": state, "who": self.who, "length": self.length, "at": time.time()})

    def start(self, who):
        self.who, self.sound, self.length = who, queue.Queue(), 0.0
        try:
            os.makedirs(DIR, mode=0o700, exist_ok=True)
            problem = "full" if shutil.disk_usage(DIR).free < ROOM else None
        except OSError:
            problem = "failed"
        if problem:
            self.tell(problem)
            self.who = None
            return
        name = re.sub(r"[^a-z0-9]", "", who.lower()) or "x"
        path = os.path.join(DIR, f"{name}_{time.strftime('%Y%m%d-%H%M%S')}.wav")
        self.writer = threading.Thread(target=self.save, args=(path, self.sound), daemon=True)
        self.writer.start()
        self.tell("recording")
        if self.ring:
            self.ring.set("listening")

    def stop(self, state):
        self.sound.put(None)
        self.writer.join(5)
        self.tell(state)
        self.who = None
        if self.ring:
            self.ring.set("idle")

    @staticmethod
    def save(path, sound):
        """Writes along as it comes, so a long recording does not fill the memory."""
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f, wave.open(f, "wb") as w:
            w.setparams((CHANNELS, 2, RATE, 0, "NONE", ""))
            while (block := sound.get()) is not None:
                w.writeframes(block.tobytes())
