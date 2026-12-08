"""The bridge script, run as Bespoke would run it, against a fake patch."""

import base64
import importlib
import json
import socket
import sys

import pytest
from bridge_client import encode_request
from conftest import STUB_PATH, FakePatch, free_udp_port, load_bridge, osc_to_handler_call
from pythonosc.osc_message import OscMessage


def request_text(op, args=None, req_id=1, reply_port=9002):
    msg = OscMessage(encode_request(req_id, op, args, reply_port))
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

def test_bridge_starts_listening(bridge):
    assert bridge.patch.osc_port == bridge.instance.in_port
    assert any(f"listening on OSC port {bridge.instance.in_port}" in line for line in bridge.patch.output)


def test_bridge_port_comes_from_the_environment(patch, monkeypatch):
    port = free_udp_port()
    loaded = load_bridge(patch, monkeypatch, port)
    assert patch.osc_port == port
    loaded.instance.close()


def test_bridge_port_defaults_to_9001(bridge, monkeypatch):
    import bespoke_mcp_bridge

    monkeypatch.delenv("BESPOKE_MCP_BRIDGE_PORT")
    assert importlib.reload(bespoke_mcp_bridge).IN_PORT == 9001


def held(port):
    """A socket on port, as another Bespoke's bridge would hold it."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", port))
    return s


def test_bridge_refuses_a_port_in_use(patch, monkeypatch):
    port = free_udp_port()
    with held(port), pytest.raises(RuntimeError, match=f"OSC port {port} is in use.*BESPOKE_MCP_BRIDGE_PORT"):
        load_bridge(patch, monkeypatch, port)
    assert patch.osc_port is None


def test_rerunning_the_script_keeps_its_port(bridge):
    port = bridge.instance.in_port
    with held(port):  # what Bespoke's own socket does while the script module listens
        exec(bridge.ns["__stub_code__"], bridge.ns)
    assert bridge.patch.osc_port == port


def test_ping_reports_version(bridge):
    import bespoke_mcp_bridge

    assert result(bridge, "ping")["bridge"] == bespoke_mcp_bridge.VERSION


def test_stock_bespoke_is_refused(monkeypatch):
    # without the scripting-api branch the stub's run fails, and Bespoke shows the error on the script
    try:
        load_bridge(FakePatch(stock=True), monkeypatch)
    except RuntimeError as e:
        assert "scripting-api branch" in str(e)
    else:
        raise AssertionError("the bridge started on stock Bespoke")


def test_rerun_replaces_bridge(bridge):
    # pressing run again (or reopening the patch) re-imports the module and swaps the instance
    first = bridge.instance
    exec(compile(bridge.ns["__stub_code__"], "stub", "exec"), bridge.ns)
    assert bridge.instance is not first and first.sock.fileno() == -1
    assert result(bridge, "ping")["bridge"]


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


def test_reply_goes_to_the_requests_port(bridge):
    assert bridge.reply_port(request_text("ping", reply_port=50123)) == 50123
    assert bridge.reply_port("/mcp !!!not-base64!!!") == 9002  # unreadable request: the default port


def test_large_reply_is_chunked(bridge):
    for _ in range(400):
        bridge.patch.add("oscillator", controls={f"param{j}": float(j) for j in range(10)})
    datagrams = bridge.handle(request_text("dump_patch", {"controls": "all"}))
    assert len(datagrams) > 1
    assert all(len(d) < 60000 for d in datagrams)
    assert len(reply(datagrams)["result"]["modules"]) == 403


def test_osc_text_is_valid_python():
    # Bespoke pastes the OSC string argument into on_osc("...") source text.
    code = osc_to_handler_call(encode_request(7, "set_control", {"path": 'a"b\\c', "value": "x\ny"}, 9002))
    compile(code, "<osc>", "eval")


def test_tempo(bridge):
    result(bridge, "set_tempo", {"bpm": 96})
    assert result(bridge, "transport")["tempo"] == 96.0


def test_rename_and_move(bridge):
    bridge.patch.add("lfo")
    assert result(bridge, "rename_module", {"path": "lfo", "name": "wobble"}) == {"path": "wobble"}
    result(bridge, "move_module", {"path": "wobble", "x": 1, "y": 2})
    assert (bridge.patch.modules["wobble"].x, bridge.patch.modules["wobble"].y) == (1.0, 2.0)
    result(bridge, "delete_module", {"path": "wobble"})
    assert "wobble" not in bridge.patch.modules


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


def test_note_canvas_notes_are_shown(bridge):
    looper = bridge.patch.add("notelooper", controls={})
    looper.canvas_measures = 2.0
    looper.canvas_notes = [
        {"start": 0.5, "end": 0.625, "pitch": 64, "velocity": 0.787},
        {"start": 0.0, "end": 0.12345, "pitch": 60, "velocity": 0.5},
    ]
    module = result(bridge, "get_module", {"path": "notelooper"})
    assert module["notes"] == {"measures": 2, "notes": [[0, 0.1235, 60, 0.5], [0.5, 0.125, 64, 0.787]]}
    empty = bridge.patch.add("notecanvas", controls={})
    dump = result(bridge, "dump_patch", {"controls": "none"})
    shown = {m["path"]: m.get("notes") for m in dump["modules"]}
    assert shown["notelooper"]["notes"] and shown[empty.name] is None  # empty canvases left out
    assert result(bridge, "get_module", {"path": empty.name})["notes"] == {"measures": 1, "notes": []}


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


# ---- reload ----------------------------------------------------------------------------------

def test_reload_swaps_in_fresh_bridge(bridge):
    old = bridge.instance
    assert result(bridge, "reload") == {"scheduled": True, "running": result(bridge, "ping")["bridge"]}
    assert bridge.instance is old  # nothing changes until Bespoke's next poll
    with held(old.in_port):  # the script module keeps listening while the new bridge starts
        bridge.run_scheduled()
    assert not any("reload failed" in line for line in bridge.patch.output)
    assert bridge.instance is not old and old.sock.fileno() == -1
    assert bridge.instance.in_port == old.in_port
    assert result(bridge, "ping")["bridge"]


def test_failed_reload_keeps_old_bridge(bridge, monkeypatch):
    import importlib

    def broken(mod):
        raise SyntaxError("bad edit")

    import bespoke_mcp_bridge

    old = bridge.instance
    result(bridge, "reload")
    monkeypatch.setattr(importlib, "reload", broken)
    # a reload can fail after the module is re-imported: ping must name the bridge still running
    monkeypatch.setattr(bespoke_mcp_bridge, "VERSION", "next")
    bridge.run_scheduled()
    assert bridge.instance is old and old.sock.fileno() != -1
    assert any(f"reload failed, still running {old.version}" in line for line in bridge.patch.output)
    assert result(bridge, "ping")["bridge"] == old.version != "next"


def test_lookups_draw_no_bound_module_lines(bridge):
    # module.get() from a script line draws a line from the script to the module, for every module
    bridge.patch.add("oscillator")
    assert bridge.patch.current_line >= 0  # the stub's lines ran
    result(bridge, "dump_patch")
    result(bridge, "connect", {"source": "oscillator", "target": "output"})
    assert bridge.patch.bound == []


# ---- plugins ---------------------------------------------------------------------------------

def load_plugin(bridge, name="ValhallaFreqEcho"):
    created = result(bridge, "create_module", {"type": name, "x": 0, "y": 0})
    bridge.patch.modules[created["path"]].finish_loading()
    return created


def test_list_plugins(bridge):
    assert [p["name"] for p in result(bridge, "list_plugins")] == ["ValhallaFreqEcho", "Surge XT"]
    assert [p["name"] for p in result(bridge, "list_plugins", {"query": "delay"})] == ["ValhallaFreqEcho"]


def test_create_plugin_is_named_after_it_and_loads_later(bridge):
    created = result(bridge, "create_module", {"type": "ValhallaFreqEcho", "x": 1, "y": 2})
    assert created == {"path": "ValhallaFreqEcho", "type": "plugin", "plugin_state": "loading"}
    loading = result(bridge, "get_plugin_parameters", {"path": "ValhallaFreqEcho"})
    assert loading["state"] == "loading" and "parameters" not in loading
    bridge.patch.modules["ValhallaFreqEcho"].finish_loading()
    loaded = result(bridge, "get_plugin_parameters", {"path": "ValhallaFreqEcho"})
    assert loaded["state"] == "loaded" and loaded["plugin"] == "ValhallaFreqEcho"
    assert loaded["parameters"][0] == {"index": 0, "name": "Mix", "text": "50 %", "value": 0.5,
                                       "control": "paramid_mix", "range": ["0 %", "100 %"]}
    assert loaded["parameters"][2]["options"] == ["Single", "Dual"]
    assert loaded["parameters"][3]["options"] == ["Sine", "Triangle", "Saw"]  # not flagged stepped, found by probing
    size = loaded["parameters"][4]
    assert size["text_follows_setting"] is True and "range" not in size and "options" not in size
    assert "text_follows_setting" in loaded["notes"][0]
    named = result(bridge, "create_module", {"type": "ValhallaFreqEcho", "x": 0, "y": 0, "name": "echo"})
    assert named["path"] == "echo"


def test_set_plugin_parameter_by_name_value_and_text(bridge):
    load_plugin(bridge)
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "delay", "text": "350 ms"})
    assert out["text"] == "350 ms" and out["value"] == 0.35 and out["default"] == 0.25
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "delay", "text": "125"})
    assert out["text"] == "125 ms"
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "paramid_mix", "value": 0.2})
    assert out["text"] == "20 %"
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": 2, "value": 1})
    assert out["text"] == "Dual"
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": 0, "value": 3})
    assert out["value"] == 1 and out["text"] == "100 %"  # clamped to 0-1
    bad = call(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "feedback", "value": 1})
    assert bad["ok"] is False and "parameters: Mix, Delay, Mode, Shape, Size" in bad["error"]


def test_set_plugin_parameter_by_option_text(bridge):
    load_plugin(bridge)
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Shape", "text": "saw"})
    assert out["text"] == "Saw" and 2 / 3 < out["value"] < 1  # inside the values that show it, not at an edge
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Mode", "text": "Dual"})
    assert out["text"] == "Dual" and out["value"] == 1
    bad = call(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Shape", "text": "Square"})
    assert bad["ok"] is False and "options: Sine, Triangle, Saw" in bad["error"]
    bad = call(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Delay", "text": "5 s"})
    assert bad["ok"] is False and "goes from 0 ms to 1000 ms" in bad["error"]




def test_parameter_whose_text_follows_its_setting(bridge):
    load_plugin(bridge)
    bad = call(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Size", "text": "30 m"})
    assert bad["ok"] is False and "only shows the text of its current setting" in bad["error"]
    out = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Size", "value": 0.75})
    assert out["text_follows_setting"] is True and out["value"] == 0.75
    mix = result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Mix", "value": 0.2})
    assert "text_follows_setting" not in mix

def test_plugin_text_search_follows_unit_changes(bridge):
    search = sys.modules[type(bridge.instance).__module__].plugin_value_for_text

    class Decay:  # shown in ms below a second, then in s, as many reverbs and delays do
        @staticmethod
        def plugin_text_for_value(index, value):
            seconds = 0.01 + value * 9.99
            return f"{seconds * 1000:.0f} ms" if seconds < 1 else f"{seconds:.2f} s"

    parameter = {"index": 0, "name": "Decay", "label": "", "discrete": False, "steps": 0x7FFFFFFF, "values": []}
    for wanted, shown in [("250 ms", "250 ms"), ("2.5 s", "2.50 s"), ("1500 ms", "1.50 s"), ("0.5s", "500 ms"), ("250", "250 ms")]:
        assert Decay.plugin_text_for_value(0, search(Decay, parameter, wanted)) == shown, wanted
    class Cutoff:  # thousands written with a k on the number, as in "20.0k hz"
        @staticmethod
        def plugin_text_for_value(index, value):
            hz = 20 * 1000 ** value
            return f"{hz:.0f} hz" if hz < 1000 else f"{hz / 1000:.1f}k hz"

    for wanted, shown in [("1 kHz", "1.0k hz"), ("1k", "1.0k hz"), ("440 Hz", "440 hz"), ("2.5k hz", "2.5k hz")]:
        assert Cutoff.plugin_text_for_value(0, search(Cutoff, parameter, wanted)) == shown, wanted
    for wanted, error in [("5 Hz", "shown in ms"), ("20 s", "goes from 10 ms to 10.00 s")]:
        try:
            search(Decay, parameter, wanted)
        except ValueError as e:
            assert error in str(e)
        else:
            raise AssertionError(f"{wanted} should fail")

def test_dump_shows_plugin_and_changed_parameters(bridge):
    load_plugin(bridge)
    result(bridge, "set_plugin_parameter", {"path": "ValhallaFreqEcho", "parameter": "Delay", "text": "500 ms"})
    entry = next(m for m in result(bridge, "dump_patch")["modules"] if m["path"] == "ValhallaFreqEcho")
    assert entry["plugin"] == {"plugin": "ValhallaFreqEcho", "state": "loaded", "changed_parameters": {"Delay": "500 ms"}}
    assert "controls" not in entry  # parameter sliders are hidden; vol is at its default


def test_plugin_ops_refuse_other_modules(bridge):
    bridge.patch.add("oscillator")
    answer = call(bridge, "get_plugin_parameters", {"path": "oscillator"})
    assert answer["ok"] is False and "not a plugin" in answer["error"]
