"""Array processing for the ReSpeaker 6-Mic Circular Array: direction of arrival (SRP-PHAT) and a beam.

Azimuth is in degrees in the array's own frame: 0 is the +x axis, counting
counter-clockwise seen from above. Mic 5 (channel 5) sits at 0, mic 6 at 60,
mic 1 at 120, mic 2 at 180, mic 3 at 240, mic 4 at 300.
"""
import numpy as np

SPEED_OF_SOUND = 343.0
RATE = 16000

# Mic positions in metres for channels 1..6, from Seeed's ODAS config for this HAT
# (odas/config/odaslive/respeaker_6_mic_array.cfg): a circle of radius 46.3 mm.
MICS = np.array([
    (-0.0232, +0.0401), (-0.0463, 0.0), (-0.0232, -0.0401),
    (+0.0232, -0.0401), (+0.0463, 0.0), (+0.0232, +0.0401),
])


class SrpPhat:
    """Steer the array to every azimuth and pick the one where the six mics agree best.

    Each frequency bin is phase-normalised per mic (PHAT), so loudness and the
    speaker's voice colour do not matter, only the arrival-time differences.
    """

    def __init__(self, rate=16000, nfft=1024, fmin=300, fmax=3500, step_deg=2, elevation_deg=20, without=()):
        self.nfft = nfft
        self.use = [m for m in range(6) if m + 1 not in without]      # a broken mic would only add noise
        freqs = np.fft.rfftfreq(nfft, 1 / rate)
        self.band = (freqs >= fmin) & (freqs <= fmax)      # below 300 Hz the delays are tiny and hum lives there
        self.azimuths = np.arange(0, 360, step_deg)
        a = np.radians(self.azimuths)
        towards = np.stack([np.cos(a), np.sin(a)], axis=1) * np.cos(np.radians(elevation_deg))
        lead = towards @ MICS[self.use].T / SPEED_OF_SOUND           # (angles, mics): how much earlier each mic hears it
        self.steer = np.exp(-2j * np.pi * lead[:, :, None] * freqs[self.band][None, None, :]).astype(np.complex64)
        self.window = np.hanning(nfft).astype(np.float32)

    def response(self, x):
        """Steered power per azimuth for x: (samples, 6) floats, loudness-weighted and normalised."""
        x = x[:, self.use]
        power = np.zeros(len(self.azimuths))
        weight = 0.0
        for start in range(0, len(x) - self.nfft + 1, self.nfft // 2):
            spec = np.fft.rfft(x[start:start + self.nfft] * self.window[:, None], axis=0)[self.band].T
            mag = np.abs(spec)
            aligned = np.einsum("amf,mf->af", self.steer, (spec / (mag + 1e-12)).astype(np.complex64))
            power += mag.sum() * (np.abs(aligned) ** 2).sum(axis=1)   # louder frames (speech) count more
            weight += mag.sum()
        return power / (weight + 1e-12)

    def estimate(self, x, background=None):
        """Returns (azimuth in degrees, confidence = peak / mean of the response).

        background: the audio from just before x. Its response is subtracted, so a TV or
        music that was already playing does not win over the voice that just spoke.
        """
        power = self.response(x)
        confidence = float(power.max() / (power.mean() + 1e-12))
        if background is not None and len(background) >= self.nfft:
            power = power - self.response(background)      # what got stronger when the voice came in
        return float(self.azimuths[int(np.argmax(power))]), confidence


class Beam:
    """Delay-and-sum beam over the six mics, or a single mic when the direction is unknown."""

    TAPS = 25

    def __init__(self, mic=1, without=()):
        self.use = [m for m in range(6) if m + 1 not in without]
        self.tail = np.zeros((self.TAPS - 1, 6), np.float32)
        self.mic = mic
        self.steer(None)

    def steer(self, azimuth, elevation=20.0):
        centre = (self.TAPS - 1) / 2
        taps = np.arange(self.TAPS)
        h = np.zeros((6, self.TAPS), np.float32)
        if azimuth is None:
            h[self.mic - 1, int(centre)] = 1.0
        else:
            a, e = np.radians(azimuth), np.radians(elevation)
            towards = np.array([np.cos(a), np.sin(a)]) * np.cos(e)
            lead = MICS @ towards / SPEED_OF_SOUND * RATE      # samples each mic hears the voice early
            for m in self.use:                                 # delay each mic by its lead: fractional-delay sinc
                f = np.sinc(taps - centre - lead[m]) * np.hamming(self.TAPS)
                h[m] = f / f.sum() / len(self.use)
        self.h = h

    def process(self, mics):
        buf = np.concatenate([self.tail, mics])
        self.tail = buf[-(self.TAPS - 1):]
        return sum(np.convolve(buf[:, m], self.h[m], "valid") for m in range(6) if self.h[m].any())
