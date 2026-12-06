"""The bridge script, run as Bespoke would run it, against a fake patch (M1 build and stock release)."""

import base64
import json

from bridge_client import encode_request
from conftest import STUB_PATH, osc_to_handler_call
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

def test_bridge_starts_listening(any_bridge):
    assert any_bridge.patch.osc_port == 9001
    assert any("listening" in line for line in any_bridge.patch.output)


def test_ping_reports_api(any_bridge):
    assert result(any_bridge, "ping")["api"] == ("m1" if any_bridge.patch.m1 else "m0")


def test_rerun_replaces_bridge(bridge):
    # pressing run again (or reopening the patch) re-imports the module and swaps the instance
    first = bridge.instance
    exec(compile(bridge.ns["__stub_code__"], "stub", "exec"), bridge.ns)
    assert bridge.instance is not first and first.sock.fileno() == -1
    assert result(bridge, "ping")["api"] == "m1"


def test_stub_follows_bespoke_rules():
    text = STUB_PATH.read_text(encoding="utf-8")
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
    datagrams = bridge.handle(request_text("dump_patch", {"controls": "all"}))
    assert len(datagrams) > 1
    assert all(len(d) < 60000 for d in datagrams)
    assert len(reply(datagrams)["result"]["modules"]) == 403


def test_osc_text_is_valid_python():
    # Bespoke pastes the OSC string argument into on_osc("...") source text.
    code = osc_to_handler_call(encode_request(7, "set_control", {"path": 'a"b\\c', "value": "x\ny"}))
    compile(code, "<osc>", "eval")


def test_tempo(any_bridge):
    result(any_bridge, "set_tempo", {"bpm": 96})
    assert result(any_bridge, "transport")["tempo"] == 96.0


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
    osc = bridge.patch.add("oscillator", 5, 6, controls={"pw": 0.5, "detune": 0.0, "secret": 1.0})
    bridge.patch.hidden.add("oscillator~secret")
    osc.add_cable(0, "output")
    bridge.patch.controls["oscillator~pw"] = 0.25
    dump = result(bridge, "dump_patch")
    entry = next(m for m in dump["modules"] if m["path"] == "oscillator")
    assert entry["type"] == "oscillator" and (entry["x"], entry["y"]) == (5, 6)
    assert entry["outputs"] == [{"index": 0, "type": "audio", "targets": ["output"]}]
    assert entry["controls"] == {"pw": 0.25}  # detune is at its default, secret is hidden
    everything = result(bridge, "dump_patch", {"controls": "all", "include_hidden": True})
    entry = next(m for m in everything["modules"] if m["path"] == "oscillator")
    assert entry["controls"] == {"pw": 0.25, "detune": 0, "secret": 1}
    hidden = result(bridge, "list_controls", {"path": "oscillator", "include_hidden": True})
    assert [c["path"] for c in hidden] == ["oscillator~pw", "oscillator~detune", "oscillator~secret"]
    assert hidden[2]["showing"] is False


def test_dump_leaves_out_unchanged_controls_and_empty_outputs(bridge):
    bridge.patch.add("lfo", controls={"rate": 1.0})  # untouched, unconnected
    entry = next(m for m in result(bridge, "dump_patch")["modules"] if m["path"] == "lfo")
    assert entry == {"path": "lfo", "type": "lfo", "x": 0, "y": 0}
    full = result(bridge, "get_module", {"path": "lfo"})
    assert full["controls"] == {"rate": 1} and full["outputs"][0]["targets"] == []
    assert full["category"] == "modulator"


def test_dump_shows_labels_and_folds_numbered_families(bridge):
    seq = bridge.patch.add("notesequencer", controls={f"vel{i}": 100.0 for i in range(8)})
    for i in range(8):
        path = f"notesequencer~mode{i}"
        bridge.patch.controls[path] = 1.0
        bridge.patch.kinds[path] = ("radio", 0.0, 5.0)
    bridge.patch.controls["notesequencer~vel3"] = 50.0
    seq.grids["notegrid"] = [[0.0] * 8 for _ in range(4)]
    seq.grids["notegrid"][2][5] = 0.75
    seq.grids["velocitygrid"] = [[0.0] * 8]
    entry = next(m for m in result(bridge, "dump_patch")["modules"] if m["path"] == "notesequencer")
    assert entry["controls"] == {"vel#": [100, 100, 100, 50, 100, 100, 100, 100], "mode#": ["lp"] * 8}
    assert entry["grids"] == {"notegrid": {"cols": 8, "rows": 4, "cells": [[5, 2, 0.75]]}}  # empty grids left out


def test_grids_read_and_write(bridge):
    seq = bridge.patch.add("notesequencer", controls={})
    seq.grids["notegrid"] = [[0.0] * 4 for _ in range(3)]
    seq.grids["notegrid"][0][0] = 1.0
    out = result(bridge, "set_grid", {"path": "notesequencer", "grid": "notegrid", "cells": [[1, 2, 1], [3, 1, 0.5]]})
    assert out["cells"] == [[0, 0, 1], [3, 1, 0.5], [1, 2, 1]]
    out = result(bridge, "set_grid", {"path": "notesequencer", "grid": "notegrid", "cells": [[2, 2, 1]], "clear": True})
    assert out["cells"] == [[2, 2, 1]]
    assert set(result(bridge, "get_grid", {"path": "notesequencer"})) == {"notegrid"}
    missing = call(bridge, "get_grid", {"path": "notesequencer", "grid": "nope"})
    assert missing["ok"] is False and "grids: notegrid" in missing["error"]


def test_save_patch(bridge):
    unsaved = call(bridge, "save_patch")
    assert unsaved["ok"] is False and "not been saved" in unsaved["error"]
    assert result(bridge, "save_patch", {"path": "jam"}) == {"saving_to": "jam"}
    bridge.patch.save_path = "C:/patches/jam.bsk"
    assert result(bridge, "save_patch") == {"saving_to": "C:/patches/jam.bsk"}


def test_compact_numbers():
    import bespoke_mcp_bridge as b

    assert [b.compact(v) for v in (0.0, 1.0, 0.123456, 1234.5678, -0.000123456, True)] == [0, 1, 0.1235, 1235, -0.0001235, True]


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


# ---- reload ----------------------------------------------------------------------------------

def test_reload_swaps_in_fresh_bridge(bridge):
    old = bridge.instance
    assert result(bridge, "reload") == {"scheduled": True, "running": "6"}
    assert bridge.instance is old  # nothing changes until Bespoke's next poll
    bridge.run_scheduled()
    assert bridge.instance is not old and old.sock.fileno() == -1
    assert bridge.instance.reply_addr == old.reply_addr
    assert result(bridge, "ping")["api"] == "m1"


def test_failed_reload_keeps_old_bridge(bridge, monkeypatch):
    import importlib

    def broken(mod):
        raise SyntaxError("bad edit")

    old = bridge.instance
    result(bridge, "reload")
    monkeypatch.setattr(importlib, "reload", broken)
    bridge.run_scheduled()
    assert bridge.instance is old and old.sock.fileno() != -1
    assert any("reload failed" in line for line in bridge.patch.output)
    assert result(bridge, "ping")["api"] == "m1"


def test_lookups_draw_no_bound_module_lines(bridge):
    # module.get() from a script line draws a line from the script to the module, for every module
    bridge.patch.add("oscillator")
    assert bridge.patch.current_line >= 0  # the stub's lines ran
    result(bridge, "dump_patch")
    result(bridge, "connect", {"source": "oscillator", "target": "output"})
    assert bridge.patch.bound == []
