"""The bridge script, run as Bespoke would run it, against a fake patch (M1 build and stock release)."""

import base64
import json

from bridge_client import encode_request
from conftest import BRIDGE_PATH, osc_to_handler_call
from pythonosc.osc_message import OscMessage


def request_text(op, args=None, req_id=1):
    msg = OscMessage(encode_request(req_id, op, args))
    return f"{msg.address} {msg.params[0]}"


def reply(datagrams):
    chunks = [json.loads(d) for d in datagrams]
    body = b"".join(base64.b64decode(c["data"]) for c in sorted(chunks, key=lambda c: c["seq"]))
    return json.loads(body)


def call(bridge, op, args=None):
    return reply(bridge.handle(request_text(op, args)))


def result(bridge, op, args=None):
    answer = call(bridge, op, args)
    assert answer["ok"], answer
    return answer["result"]


# ---- both builds -----------------------------------------------------------------------------

def test_bridge_starts_listening(bridge, bridge_m0):
    for b in (bridge, bridge_m0):
        assert b.patch.osc_port == 9001
        assert any("listening" in line for line in b.patch.output)


def test_ping_reports_api(bridge, bridge_m0):
    assert result(bridge, "ping")["api"] == "m1"
    assert result(bridge_m0, "ping")["api"] == "m0"


def test_bridge_source_follows_bespoke_rules():
    text = BRIDGE_PATH.read_text(encoding="utf-8")
    assert "\t" not in text
    assert "finally" not in text.replace("try/finally", "")
    assert '"""' not in text and "'''" not in text


def test_errors_are_replies_not_exceptions(bridge):
    missing = call(bridge, "get_module", {"path": "nope"})
    assert missing["ok"] is False and "no module at path 'nope'" in missing["error"]
    unknown = call(bridge, "frobnicate")
    assert unknown["ok"] is False and "unknown op" in unknown["error"]
    assert call(bridge, "ping")["ok"] is True


def test_garbage_and_foreign_addresses(bridge):
    assert bridge.handle("/other abc") == []
    assert reply(bridge.handle("/mcp !!!not-base64!!!"))["ok"] is False


def test_large_reply_is_chunked(bridge):
    for _ in range(400):
        bridge.patch.add("oscillator", controls={f"param{j}": float(j) for j in range(10)})
    datagrams = bridge.handle(request_text("dump_patch"))
    assert len(datagrams) > 1
    assert all(len(d) < 60000 for d in datagrams)
    assert len(reply(datagrams)["result"]["modules"]) == 403


def test_osc_text_is_valid_python():
    # Bespoke pastes the OSC string argument into on_osc("...") source text.
    code = osc_to_handler_call(encode_request(7, "set_control", {"path": 'a"b\\c', "value": "x\ny"}))
    compile(code, "<osc>", "eval")


def test_tempo(bridge, bridge_m0):
    for b in (bridge, bridge_m0):
        result(b, "set_tempo", {"bpm": 96})
        assert result(b, "transport")["tempo"] == 96.0


def test_rename_and_move(bridge):
    bridge.patch.add("lfo")
    assert result(bridge, "rename_module", {"path": "lfo", "name": "wobble"}) == {"path": "wobble"}
    result(bridge, "move_module", {"path": "wobble", "x": 1, "y": 2})
    assert (bridge.patch.modules["wobble"].x, bridge.patch.modules["wobble"].y) == (1.0, 2.0)
    result(bridge, "delete_module", {"path": "wobble"})
    assert "wobble" not in bridge.patch.modules


# ---- M1 build --------------------------------------------------------------------------------

def test_module_types(bridge):
    names = {t["name"] for t in result(bridge, "list_module_types")}
    assert {"oscillator", "biquad"} <= names
    assert [t["name"] for t in result(bridge, "list_module_types", {"category": "modulator"})] == ["lfo"]


def test_spawn_effect_and_set_by_label(bridge):
    created = result(bridge, "create_module", {"type": "biquad", "x": 0, "y": 0, "name": "filter"})
    assert created == {"path": "filter", "type": "effectchain"}
    info = result(bridge, "set_control", {"path": "filter~biquad~F", "value": 800})
    assert info["value"] == 800.0 and info["type"] == "float" and info["max"] == 4000.0
    picked = result(bridge, "set_control", {"path": "filter~biquad~type", "value": "hp"})
    assert picked["value"] == 2.0 and {"label": "hp", "value": 2} in picked["options"]
    assert "min" not in picked and "max" not in picked
    bad = call(bridge, "set_control", {"path": "filter~biquad~type", "value": "nope"})
    assert bad["ok"] is False and "not an option" in bad["error"]


def test_fan_out_and_single_disconnect(bridge):
    bridge.patch.add("lfo", controls={})
    bridge.patch.add("oscillator", controls={"pw": 0.5, "detune": 0.0})
    result(bridge, "connect", {"source": "lfo", "target": "oscillator~pw"})
    out = result(bridge, "connect", {"source": "lfo", "target": "oscillator~detune"})
    assert out["outputs"] == [{"index": 0, "type": "modulator", "targets": ["oscillator~pw", "oscillator~detune"]}]
    out = result(bridge, "disconnect", {"source": "lfo", "target": "oscillator~pw"})
    assert out["outputs"][0]["targets"] == ["oscillator~detune"]
    out = result(bridge, "connect", {"source": "lfo", "target": "oscillator~pw", "replace": True})
    assert out["outputs"][0]["targets"] == ["oscillator~pw"]
    assert result(bridge, "disconnect", {"source": "lfo"})["outputs"][0]["targets"] == []


def test_dump_has_types_outputs_and_hidden_controls(bridge):
    osc = bridge.patch.add("oscillator", 5, 6, controls={"pw": 0.5, "secret": 1.0})
    bridge.patch.hidden.add("oscillator~secret")
    osc.add_cable(0, "output")
    dump = result(bridge, "dump_patch")
    entry = next(m for m in dump["modules"] if m["path"] == "oscillator")
    assert entry["type"] == "oscillator" and entry["category"] == "synth"
    assert entry["outputs"] == [{"index": 0, "type": "audio", "targets": ["output"]}]
    assert [c["path"] for c in entry["controls"]] == ["oscillator~pw"]
    hidden = result(bridge, "list_controls", {"path": "oscillator", "include_hidden": True})
    assert [c["path"] for c in hidden] == ["oscillator~pw", "oscillator~secret"]
    assert hidden[1]["showing"] is False


def test_settings(bridge):
    bridge.patch.add("oscillator")
    assert result(bridge, "get_settings", {"path": "oscillator"}) == {"enabled": True}


# ---- stock release (M0) ----------------------------------------------------------------------

def test_m0_create_connect_and_set(bridge_m0):
    assert result(bridge_m0, "create_module", {"type": "oscillator", "x": 10, "y": 20}) == {"path": "oscillator"}
    assert result(bridge_m0, "create_module", {"type": "effectchain", "x": 0, "y": 0, "name": "fx"}) == {"path": "fx"}
    assert result(bridge_m0, "connect", {"source": "oscillator", "target": "fx"})["outputs"] == ["fx"]
    result(bridge_m0, "set_control", {"path": "fx~volume", "value": 0.25})
    assert result(bridge_m0, "get_control", {"path": "fx~volume"}) == {"path": "fx~volume", "value": 0.25}


def test_m0_disconnect_leaves_cable_like_bespoke(bridge_m0):
    # PatchCableSource::SetTarget(nullptr) stops the signal but keeps the cable.
    bridge_m0.patch.add("oscillator").set_target("output")
    out = result(bridge_m0, "disconnect", {"source": "oscillator"})
    assert out["outputs"] == ["output"] and "cannot remove cables" in out["note"]


def test_m0_reports_missing_bindings(bridge_m0):
    answer = call(bridge_m0, "list_module_types")
    assert answer["ok"] is False and "M1" in answer["error"]
