"""Audio measurement: the analysis itself, and probe_audio / dump_patch through the fake bridge."""

import math

import pytest

import server
from audio import Snapshot, analyze, fft, output_signals
from bridge_client import BridgeError
from conftest import AUDIO_HISTORY, SAMPLE_RATE
from mcp.server.mcpserver.exceptions import ToolError
from test_bridge import reply, request_text


def sine(freq, amplitude=0.5, offset=0.0, channels=2):
    """A signal source: each read moves on by an uneven number of samples, as real reads do."""

    def make(reads):
        start = reads * 1237
        wave = [offset + amplitude * math.sin(2 * math.pi * freq * (start + i) / SAMPLE_RATE) for i in range(AUDIO_HISTORY)]
        return [wave] * channels

    return make


def snapshot(channels):
    return Snapshot(SAMPLE_RATE, channels, (str(hash(tuple(map(tuple, channels)))),))


@pytest.fixture
def via_bridge(bridge, monkeypatch):
    """Server tools talking to the bridge in the fake Bespoke, without waiting between reads."""

    async def call(op, args=None, timeout=None):
        answer = reply(bridge.handle(request_text(op, args)))
        if not answer["ok"]:
            raise BridgeError(answer["error"])
        return answer["result"]

    monkeypatch.setattr(server.bridge, "call", call)
    monkeypatch.setattr(server, "AUDIO_READ_GAP", 0)
    return bridge


# ---- analysis --------------------------------------------------------------------------------

def test_fft_finds_a_bin():
    n = 64
    spectrum = fft([math.cos(2 * math.pi * 5 * i / n) for i in range(n)])
    assert max(range(n // 2), key=lambda k: abs(spectrum[k])) == 5
    assert abs(spectrum[5]) == pytest.approx(n / 2)


def test_sine_levels_and_spectrum():
    make = sine(440, 0.5)
    result = analyze([snapshot(make(r)) for r in range(3)])
    assert result["signal"] == "sound"
    left = result["channels"][0]
    assert left["peak_db"] == pytest.approx(-6.0, abs=0.1)
    assert left["rms_db"] == pytest.approx(-9.0, abs=0.1)
    assert "clipping" not in left and "dc_offset" not in left
    assert result["dominant_hz"] == pytest.approx(440, abs=2)
    bands = result["bands_db"]
    assert max(bands, key=lambda b: bands[b] or -999) == "500"
    # the bands add up to the whole
    total = sum(10 ** (v / 10) for v in bands.values() if v is not None)
    assert 10 * math.log10(total) == pytest.approx(-9.0, abs=0.2)
    assert result["covers_seconds"] == pytest.approx(0.3)


def test_clipping_and_dc_offset_are_flagged():
    result = analyze([snapshot(sine(100, 1.0, offset=0.1)(r)) for r in range(2)])
    left = result["channels"][0]
    assert left["clipping"] is True and left["dc_offset"] == pytest.approx(0.1, abs=0.01)


def test_silence():
    zeros = [[0.0] * AUDIO_HISTORY] * 2
    assert analyze([snapshot(zeros), snapshot(zeros)])["signal"] == "silent"


def test_unchanging_buffer_is_not_running():
    frozen = sine(440)(0)
    assert analyze([snapshot(frozen), snapshot(frozen)])["signal"] == "not running"
    assert analyze([snapshot(frozen)])["signal"] == "sound"  # one read can't tell


def test_output_signals():
    first = [{"path": "osc", "output": 0, "peak": 0.5, "fingerprint": 1},
             {"path": "gate", "output": 0, "peak": 0.0, "fingerprint": 2},
             {"path": "old", "output": 0, "peak": 0.3, "fingerprint": 3}]
    second = [{"path": "osc", "output": 0, "peak": 0.25, "fingerprint": 4},
              {"path": "gate", "output": 0, "peak": 0.0, "fingerprint": 2},
              {"path": "old", "output": 0, "peak": 0.3, "fingerprint": 3}]
    assert output_signals(first, second) == {("osc", 0): -6.0, ("gate", 0): "silent", ("old", 0): "not running"}


# ---- through the bridge ----------------------------------------------------------------------

async def test_probe_audio(via_bridge):
    osc = via_bridge.patch.add("oscillator")
    osc.audio[0] = sine(1000, 0.25)
    result = await server.probe_audio("oscillator", duration=0.3)
    assert result["module"] == "oscillator" and result["signal"] == "sound"
    assert result["channels"][1]["peak_db"] == pytest.approx(-12.0, abs=0.1)
    assert result["dominant_hz"] == pytest.approx(1000, abs=3)
    assert osc.audio_reads == 3


async def test_probe_audio_silent_and_errors(via_bridge):
    via_bridge.patch.add("oscillator")
    via_bridge.patch.add("lfo")
    assert (await server.probe_audio("oscillator", duration=0))["signal"] == "silent"  # still two reads
    with pytest.raises(ToolError, match="not an audio output"):
        await server.probe_audio("lfo")
    with pytest.raises(ToolError, match="no cable source 3"):
        await server.probe_audio("oscillator", output=3)


async def test_dump_patch_marks_audio_outputs(via_bridge):
    patch = via_bridge.patch
    patch.add("oscillator").audio[0] = sine(220, 0.5)
    patch.add("gain")
    frozen = sine(220)(0)
    patch.add("biquad").audio[0] = lambda reads: frozen
    lfo = patch.add("lfo")
    for module in ("oscillator", "gain", "biquad", "lfo"):
        patch.modules[module].cables[0] = ["output"] if module != "lfo" else ["gain~volume"]
    dump = await server.dump_patch(controls="none")
    signals = {m["path"]: m["outputs"][0].get("signal") for m in dump["modules"] if m.get("outputs")}
    assert signals["oscillator"] == pytest.approx(-6.0, abs=0.1)
    assert signals["gain"] == "silent"
    assert signals["biquad"] == "not running"
    assert signals["lfo"] is None  # modulators have no audio
    assert lfo.audio_reads == 0
