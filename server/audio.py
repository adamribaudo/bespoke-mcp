"""Measurements of what an audio output is sending, from the recent samples its cable keeps.

Bespoke keeps the last ~0.1 s of every audio output: the waveform drawn on its cable. The bridge
hands those samples over as they are; all the analysis runs here, so it never holds up Bespoke.
"""

from __future__ import annotations

import array
import base64
import cmath
import math
from dataclasses import dataclass
from functools import lru_cache

FFT_SIZE = 4096  # ~12 Hz per bin at 48 kHz
# octave bands: label, centre frequency (Hz); each spans centre/sqrt(2) to centre*sqrt(2)
BANDS = [("31", 31.25), ("63", 62.5), ("125", 125), ("250", 250), ("500", 500),
         ("1k", 1000), ("2k", 2000), ("4k", 4000), ("8k", 8000), ("16k", 16000)]
BAND_FLOOR_DB = -100  # quieter bands are window leakage, not content: reported as None
CLIP = 1.0  # full scale
DC_REPORT = 0.005  # mean level worth mentioning


@dataclass
class Snapshot:
    """One read of an output's history."""

    sample_rate: int
    channels: list[list[float]]
    fingerprint: tuple[str, ...]  # the packed samples: equal reads mean nothing new was written

    @classmethod
    def decode(cls, reply: dict) -> "Snapshot":
        channels = []
        for packed in reply["channels"]:
            samples = array.array("f")
            samples.frombytes(base64.b64decode(packed))
            channels.append(samples.tolist())
        return cls(int(reply["sample_rate"]), channels, tuple(reply["channels"]))

    @property
    def seconds(self) -> float:
        return max((len(ch) for ch in self.channels), default=0) / self.sample_rate


def db(amplitude: float) -> float | None:
    """dBFS, to 0.1 dB; None for silence."""
    return round(20 * math.log10(amplitude), 1) if amplitude > 0 else None


@lru_cache(maxsize=8)
def _hann(n: int) -> tuple[float, ...]:
    return tuple(0.5 - 0.5 * math.cos(2 * math.pi * i / n) for i in range(n))


@lru_cache(maxsize=32)
def _twiddles(size: int) -> tuple[complex, ...]:
    return tuple(cmath.exp(-2j * math.pi * k / size) for k in range(size // 2))


def fft(values: list[complex | float]) -> list[complex]:
    """Iterative radix-2 FFT; len(values) must be a power of two."""
    a = [complex(v) for v in values]
    n = len(a)
    j = 0
    for i in range(1, n):  # bit-reversal permutation
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    size = 2
    while size <= n:
        half = size // 2
        twiddles = _twiddles(size)
        for start in range(0, n, size):
            for k in range(half):
                t = twiddles[k] * a[start + k + half]
                u = a[start + k]
                a[start + k] = u + t
                a[start + k + half] = u - t
        size *= 2
    return a


def power_spectrum(samples: list[float]) -> list[float]:
    """Hann-windowed power per bin, DC to Nyquist, of the newest FFT_SIZE samples (fewer if short)."""
    n = FFT_SIZE
    while n > len(samples):
        n //= 2
    if n < 64:
        return []
    window = _hann(n)
    spectrum = fft([s * w for s, w in zip(samples[-n:], window)])
    return [abs(c) ** 2 for c in spectrum[: n // 2 + 1]]


def _mono(channels: list[list[float]]) -> list[float]:
    if len(channels) == 1:
        return channels[0]
    return [sum(frame) / len(frame) for frame in zip(*channels)]


def _peak_frequency(power: list[float], bin_hz: float) -> float:
    """The loudest bin, refined between its neighbours (parabola through their log power)."""
    k = max(range(1, len(power)), key=power.__getitem__)
    if 1 < k < len(power) - 1 and min(power[k - 1], power[k + 1]) > 0:
        a, b, c = (math.log(power[i]) for i in (k - 1, k, k + 1))
        denominator = a - 2 * b + c
        offset = 0.5 * (a - c) / denominator if denominator else 0.0
        return (k + offset) * bin_hz
    return k * bin_hz


def analyze(snapshots: list[Snapshot]) -> dict:
    """Levels and spectrum over a run of snapshots of one output.

    signal: "sound"; "silent" (every sample zero, which is when Bespoke hides the cable's
    waveform; also a module whose output goes nowhere, as most modules then produce nothing);
    or "not running" (several reads, all identical and not silent: the buffer is left
    over from before the module stopped being processed).
    """
    result: dict = {"covers_seconds": round(sum(s.seconds for s in snapshots), 2)}
    if all(not any(ch) for s in snapshots for ch in s.channels):
        return {"signal": "silent", **result}
    if len(snapshots) > 1 and all(s.fingerprint == snapshots[0].fingerprint for s in snapshots):
        return {"signal": "not running", **result}

    channels = []
    for c in range(max(len(s.channels) for s in snapshots)):
        samples = [x for s in snapshots if c < len(s.channels) for x in s.channels[c]]
        peak = max(map(abs, samples))
        mean = sum(samples) / len(samples)
        entry = {"peak_db": db(peak), "rms_db": db(math.sqrt(sum(x * x for x in samples) / len(samples)))}
        if peak >= CLIP:
            entry["clipping"] = True
        if abs(mean) >= DC_REPORT:
            entry["dc_offset"] = round(mean, 3)
        channels.append(entry)
    result = {"signal": "sound", **result, "channels": channels}

    monos = [_mono(s.channels) for s in snapshots]
    spectra = [p for p in (power_spectrum(m) for m in monos) if p]
    if not spectra:
        return result
    bins = min(len(p) for p in spectra)
    power = [sum(p[k] for p in spectra) / len(spectra) for k in range(bins)]
    bin_hz = snapshots[0].sample_rate / ((bins - 1) * 2)
    total = sum(power[1:])
    if total <= 0:
        return result
    all_mono = [x for m in monos for x in m]
    mono_rms = math.sqrt(sum(x * x for x in all_mono) / len(all_mono))
    result["dominant_hz"] = round(_peak_frequency(power, bin_hz), 1)
    result["centroid_hz"] = round(sum(k * bin_hz * power[k] for k in range(1, bins)) / total)
    nyquist = snapshots[0].sample_rate / 2
    bands = {}
    for label, centre in BANDS:
        low, high = centre / math.sqrt(2), centre * math.sqrt(2)
        if low >= nyquist:
            break
        band_power = sum(power[k] for k in range(1, bins) if low <= k * bin_hz < high)
        # share of the spectrum's power, scaled to the mono mix's RMS: bands add up to the whole
        level = db(mono_rms * math.sqrt(band_power / total))
        bands[label] = level if level is not None and level >= BAND_FLOOR_DB else None
    result["bands_db"] = bands
    return result


def output_signals(first: list[dict], second: list[dict]) -> dict[tuple[str, int], float | str]:
    """Per (module, output): peak dBFS, "silent" or "not running", from two audio_levels reads."""
    before = {(level["path"], level["output"]): level for level in first}
    signals: dict[tuple[str, int], float | str] = {}
    for level in second:
        key = (level["path"], level["output"])
        old = before.get(key)
        peak = max(level["peak"], old["peak"] if old else 0.0)
        if peak <= 0:
            signals[key] = "silent"
        elif old is not None and old["fingerprint"] == level["fingerprint"]:
            signals[key] = "not running"
        else:
            signals[key] = db(peak)
    return signals
