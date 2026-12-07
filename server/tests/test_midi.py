"""MIDI mapping through midicontroller modules: midi_status, map_midi (by message and by touch), unmap_midi."""

import pytest

import server
from bridge_client import BridgeError
from mcp.server.mcpserver.exceptions import ToolError
from test_bridge import reply, request_text


@pytest.fixture
def via_bridge(bridge, monkeypatch):
    async def call(op, args=None, timeout=None):
        answer = reply(bridge.handle(request_text(op, {k: v for k, v in (args or {}).items() if v is not None})))
        if not answer["ok"]:
            raise BridgeError(answer["error"])
        return answer["result"]

    monkeypatch.setattr(server.bridge, "call", call)
    monkeypatch.setattr(server, "MIDI_POLL", 0)
    return bridge


def controller(patch, name="midicontroller", device="nanoKONTROL2"):
    mc = patch.add("midicontroller", name=name, controls={"controller": 0.0, "layout": 0.0})
    mc.device = device
    patch.kinds[f"{mc.name}~layout"] = ("text", 0, 0)
    return mc


@pytest.fixture
def synth(via_bridge):
    patch = via_bridge.patch
    patch.add("oscillator", controls={"vol": 0.25, "pw": 0.5})
    return patch


async def test_map_by_message_and_status(synth):
    mc = controller(synth)
    result = await server.map_midi("oscillator~vol", type="cc", control=17)
    assert result["mapped"] == {"type": "cc", "control": 17, "channel": "any", "target": "oscillator~vol",
                                "control_type": "slider"}
    assert mc.connections[0]["path"] == "oscillator~vol"
    status = await server.midi_status()
    assert status[0]["path"] == "midicontroller" and status[0]["mappings"] == [result["mapped"]]


async def test_same_message_driving_two_targets_is_reported(synth):
    controller(synth)
    await server.map_midi("oscillator~pw", type="cc", control=16)
    result = await server.map_midi("oscillator~vol", type="cc", control=16)
    assert result["same_message_also_drives"] == ["oscillator~pw"]


async def test_map_by_touch_takes_the_latest_move(synth):
    nano = controller(synth)
    keys = controller(synth, name="keystation", device="Keystation 49")
    nano.inputs = [{"type": "cc", "control": 17, "value": 0.6, "seconds_ago": 2.0},
                   {"type": "cc", "control": 0, "value": 0.1, "seconds_ago": 9.0}]
    keys.inputs = [{"type": "note", "control": 60, "value": 0.0, "seconds_ago": 4.0}]
    result = await server.map_midi("oscillator~vol")
    assert result["learned"]["controller"] == "midicontroller"
    assert (result["learned"]["type"], result["learned"]["control"]) == ("cc", 17)
    assert [(m["controller"], m["type"], m.get("note")) for m in result["also_moved"]] == [
        ("keystation", "note", "C3"), ("midicontroller", "cc", None)]
    assert nano.connections[0]["control"] == 17 and not keys.connections


async def test_map_by_touch_waits_then_explains(synth):
    controller(synth)
    with pytest.raises(ToolError, match="nothing moved on midicontroller"):
        await server.map_midi("oscillator~vol", wait=0)


async def test_map_errors(synth):
    controller(synth)
    controller(synth, name="keystation")
    with pytest.raises(ToolError, match="several midicontrollers"):
        await server.map_midi("oscillator~vol", type="cc", control=1)
    with pytest.raises(ToolError, match="give both type and control"):
        await server.map_midi("oscillator~vol", type="cc")
    with pytest.raises(ToolError, match="no control at path"):
        await server.map_midi("oscillator~nope", controller="keystation", type="cc", control=1)
    with pytest.raises(ToolError, match="not a midicontroller"):
        await server.map_midi("oscillator~vol", controller="oscillator", type="cc", control=1)


async def test_pitchbend_and_unmap(synth):
    mc = controller(synth)
    result = await server.map_midi("oscillator~pw", type="pitchbend")
    assert result["mapped"]["type"] == "pitchbend" and "control" not in result["mapped"]
    assert mc.connections[0]["control"] == 999
    assert (await server.unmap_midi("pitchbend"))["removed"] == {"type": "pitchbend"}
    with pytest.raises(ToolError, match="no mapping for cc 5"):
        await server.unmap_midi("cc", 5)


async def test_set_device(synth):
    mc = controller(synth, device="")
    assert (await server.midi_status())[0]["device"] is None
    result = await server.set_midi_device("nanoKONTROL2")
    assert result["device"] == "nanoKONTROL2" and mc.device == "nanoKONTROL2"
    with pytest.raises(ToolError, match="no MIDI input named 'nano'; devices: Keystation 49 MK3, nanoKONTROL2"):
        await server.set_midi_device("nano")


async def test_no_controller(synth):
    with pytest.raises(ToolError, match="no midicontroller"):
        await server.map_midi("oscillator~vol", type="cc", control=1)
