"""Test doubles: a fake Bespoke patch, and a loader that runs the bridge the way Bespoke does.

``load_bridge`` runs bridge/bridge_stub.py through a reproduction of ScriptModule::RunScript's line
instrumentation and FixUpCode's textual rewriting (Source/ScriptModule.cpp), so a stub edit that
would break inside Bespoke breaks here. The stub then imports bridge/bespoke_mcp_bridge.py.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import types
from pathlib import Path

import pytest
from pythonosc.osc_message import OscMessage

MCP_DIR = Path(__file__).resolve().parents[2] / "bridge"
STUB_PATH = MCP_DIR / "bridge_stub.py"
SCRIPT_INDEX = 0
SCRIPT_PREFIX = "script"  # GetMethodPrefix(): module path with "~" removed
THIS_NAME = f"me__{SCRIPT_INDEX}"
SAMPLE_RATE = 48000
AUDIO_HISTORY = 4800  # samples each audio output keeps: 0.1 s, as in Bespoke


# ---- mirror of Source/ScriptModule.cpp -------------------------------------------------------

def _first_last(line: str) -> tuple[str, str]:
    stripped = line.replace(" ", "")
    return (stripped[:1], stripped[-1:]) if stripped else ("", "")


def _should_instrument(prior: str, line: str) -> bool:
    if not line.strip(" "):
        return False
    first, last = _first_last(prior)
    if first == "@" or last == ",":
        return False
    first, last = _first_last(line)
    if first in ("@", "#"):
        return False
    if last == ":" and ("else" in line or "elif" in line or "except" in line):
        return False
    return True


def _replace_identifier(code: str, old: str, new: str) -> str:
    out, pos = [], 0
    while True:
        found = code.find(old, pos)
        if found < 0:
            out.append(code[pos:])
            return "".join(out)
        prev = code[found - 1] if found > 0 else " "
        starts = not (prev.isalnum() or prev in ("_", "."))
        out.append(code[pos:found])
        out.append(new if starts else old)
        pos = found + len(old)


def fix_up_code(code: str) -> str:
    for handler in ("on_pulse", "on_note", "on_grid_button", "on_osc", "on_midi", "on_sysex",
                    "on_ableton_grid_control", "update_ableton_grid_leds"):
        code = _replace_identifier(code, handler + "(", f"{handler}__{SCRIPT_PREFIX}(")
    code = _replace_identifier(code, "this.", THIS_NAME + ".")
    return _replace_identifier(code, "me.", THIS_NAME + ".")


def instrument(code: str) -> str:
    lines = code.split("\n")
    out = []
    for i, line in enumerate(lines):
        if _should_instrument(lines[i - 1] if i > 0 else "", line):
            indent = line[: len(line) - len(line.lstrip(" "))]
            out.append(f"{indent}me.highlight_line({i},{SCRIPT_INDEX})               ###instrumentation###")
        out.append(line)
    return fix_up_code("\n".join(out) + "\n")


def osc_to_handler_call(dgram: bytes) -> str:
    """ScriptModule::oscMessageReceived: address + ' ' + each arg, pasted into source text."""
    msg = OscMessage(dgram)
    text = msg.address
    for arg in msg.params:
        text += " " + str(arg)
    return fix_up_code(f'on_osc("{text}")')


# ---- fake patch ------------------------------------------------------------------------------

EFFECTS = {"biquad": {"F": (4000.0, "float", 10.0, 4000.0), "type": (1.0, "radio", 0.0, 5.0)}}
MODULE_TYPES = [
    {"name": "oscillator", "category": "synth", "effect": False, "experimental": False},
    {"name": "lfo", "category": "modulator", "effect": False, "experimental": False},
    {"name": "effectchain", "category": "audio", "effect": False, "experimental": False},
    {"name": "biquad", "category": "audio", "effect": True, "experimental": False},
]
PLUGINS = [
    {"name": "ValhallaFreqEcho", "format": "VST3", "manufacturer": "Valhalla DSP, LLC", "category": "Fx|Delay",
     "version": "1.2.0", "instrument": False, "id": "VST3-ValhallaFreqEcho-1"},
    {"name": "Surge XT", "format": "VST3", "manufacturer": "Surge Synth Team", "category": "Instrument|Synth",
     "version": "1.3.0", "instrument": True, "id": "VST3-Surge XT-2"},
]
# name, default, label, text(value) for the fake plugin's parameters. "Mode" is stepped; "Shape"
# shows named choices without saying it's stepped, as many plugins do; "Size" ignores the value it's
# asked about and shows its current setting, as some VST3s do
PLUGIN_PARAMS = [
    ("Mix", 0.5, "%", lambda v: f"{v * 100:.0f}"),
    ("Delay", 0.25, "ms", lambda v: f"{v * 1000:.0f}"),
    ("Mode", 0.0, "", lambda v: ["Single", "Dual"][int(round(v))]),
    ("Shape", 0.0, "", lambda v: ["Sine", "Triangle", "Saw"][min(int(v * 3), 2)]),
    ("Size", 0.5, "m", lambda v: f"{v * 40:.1f}"),
]
FOLLOWS_SETTING = {"Size"}
RADIO_OPTIONS = [{"label": "lp", "value": 1}, {"label": "hp", "value": 2}, {"label": "bp", "value": 3}]


class FakeModule:
    def __init__(self, patch: "FakePatch", name: str, type_name: str, x: float = 0, y: float = 0, outputs: int = 1):
        self.patch, self.name, self.type, self.x, self.y = patch, name, type_name, x, y
        self.cables: list[list[str]] = [[] for _ in range(outputs)]
        self.settings = {"enabled": True}
        self.grids: dict[str, list[list[float]]] = {}  # name -> values[row][col]
        self.plugin: dict | None = None  # for plugin modules: {"desc", "state"}
        # audio output index -> function(read number) -> channels; outputs not listed are silent
        self.audio: dict = {}
        self.audio_reads = 0
        # notecanvas / notelooper: [{"start", "end" (measures), "pitch", "velocity"}]
        self.canvas_measures = 1.0
        self.canvas_notes: list[dict] = []

    # -- the scripting API (stock calls and the scripting-api branch's additions) --
    def get_name(self):
        return self.name

    def get_position_x(self):
        return self.x

    def get_position_y(self):
        return self.y

    def set_position(self, x, y):
        self.x, self.y = x, y

    def get_targets(self):
        return [t for cables in self.cables for t in cables]

    def set_target(self, index_or_target, target=None):
        # PatchCableSource::SetTarget: an unknown/empty target only clears receivers; the cable stays
        if target is None:
            index_or_target, target = 0, index_or_target
        if index_or_target < len(self.cables) and self.patch.exists(target):
            self.cables[index_or_target] = [target]

    def set_name(self, name):
        self.patch.rename(self, name)

    def delete(self):
        self.patch.delete(self)

    def get_path(self):
        return self.name

    def get_type(self):
        return self.type

    def get_category(self):
        return next((t["category"] for t in MODULE_TYPES if t["name"] == self.type), "other")

    def get_cable_sources(self):
        kind = "modulator" if self.type == "lfo" else "audio"
        return [{"index": i, "type": kind, "targets": list(c)} for i, c in enumerate(self.cables)]

    def get_canvas_notes(self):
        if self.type not in ("notecanvas", "notelooper"):
            raise ValueError(f"{self.name} has no note canvas")
        return {"measures": self.canvas_measures, "notes": list(self.canvas_notes)}

    def get_audio_buffer(self, index):
        self._source(index)
        if self.get_cable_sources()[index]["type"] != "audio":
            raise ValueError(f"{self.name} output {index} is not an audio output")
        make = self.audio.get(index)
        channels = make(self.audio_reads) if make else [[0.0] * AUDIO_HISTORY, [0.0] * AUDIO_HISTORY]
        self.audio_reads += 1
        return {"sample_rate": SAMPLE_RATE, "channels": channels}

    def _source(self, index):
        if not 0 <= index < len(self.cables):
            raise IndexError(f"{self.name} has no cable source {index}")
        return self.cables[index]

    def add_cable(self, index, target):
        cables = self._source(index)
        if not self.patch.exists(target):
            raise KeyError(f"no module or control at path '{target}'")
        if target not in cables:
            cables.append(target)

    def remove_cable(self, index, target):
        cables = self._source(index)
        if target not in cables:
            raise KeyError(f"{self.name} output {index} has no cable to '{target}'")
        cables.remove(target)

    def clear_cables(self, index):
        self._source(index).clear()

    def get_settings(self):
        return dict(self.settings)

    def _require_plugin(self):
        if self.plugin is None:
            raise TypeError(f"{self.name} is not a plugin module")

    def get_plugin_info(self):
        self._require_plugin()
        info = {"state": self.plugin["state"], "title": "VST3: " + self.plugin["desc"]["name"]}
        if self.plugin["state"] == "loaded":
            info.update(self.plugin["desc"], parameter_count=len(PLUGIN_PARAMS))
        return info

    def get_plugin_parameters(self):
        self._require_plugin()
        if self.plugin["state"] != "loaded":
            return []
        result = []
        for i, (name, default, label, text) in enumerate(PLUGIN_PARAMS):
            value = self.patch.controls[f"{self.name}~paramid_{name.lower()}"]
            entry = {"index": i, "control": f"paramid_{name.lower()}", "name": name, "value": value,
                     "text": text(value), "label": label, "default": default, "discrete": name == "Mode",
                     "steps": 2 if name == "Mode" else 0x7FFFFFFF, "automatable": True}
            if name == "Mode":
                entry["values"] = ["Single", "Dual"]
            result.append(entry)
        return result

    def plugin_text_for_value(self, index, value):
        self._require_plugin()
        name, _, _, text = PLUGIN_PARAMS[index]
        if name in FOLLOWS_SETTING:
            value = self.patch.controls[f"{self.name}~paramid_{name.lower()}"]
        return text(min(max(value, 0.0), 1.0))

    def finish_loading(self):
        """What VSTPlugin::OnPluginCreated does a moment after spawning."""
        self.plugin["state"] = "loaded"
        for name, default, _, _ in PLUGIN_PARAMS:
            path = f"{self.name}~paramid_{name.lower()}"
            self.patch.controls[path] = default
            self.patch.defaults[path] = default
            self.patch.hidden.add(path)  # parameter sliders aren't shown until asked for

    def get_grids(self):
        return [{"name": n, "cols": len(v[0]), "rows": len(v), "values": [list(r) for r in v]} for n, v in self.grids.items()]

    def set_grid_cell(self, name, col, row, value):
        if name not in self.grids:
            raise KeyError(f"{self.name} has no grid '{name}'")
        self.grids[name][row][col] = value


NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def pitch_to_name(pitch):
    return f"{NOTE_NAMES[pitch % 12]}{pitch // 12 - 2}"  # Bespoke's NoteName: middle C (60) is C3


class FakeMidiController(FakeModule):
    """A midicontroller: the stock set_connection plus the scripting-api branch's mapping calls."""

    # the pybind enums, as names
    Control, Note, Program, PitchBend = "cc", "note", "program", "pitchbend"
    Slider, SetValue, Toggle, Direct, SetValueOnRelease, Default = (
        "slider", "setvalue", "toggle", "direct", "setvalueonrelease", "default")

    devices = ["Keystation 49 MK3", "nanoKONTROL2", "all input", "keyboard", "monome", "osccontroller"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.device = ""
        self.connections: list[dict] = []
        self.inputs: list[dict] = []  # what get_recent_input reports, newest first

    def set_connection(self, messageType, control, controlPath, controlType="default", value=0, channel=-1, page=0,
                       midi_off=0, midi_on=127, scale=False, blink=False, increment=0, twoway=True,
                       feedbackControl=-1, isPageless=False):
        if controlPath not in self.patch.controls:
            return  # FindUIControl found nothing: no mapping, no error
        self.connections.append({
            "type": messageType, "control": control, "channel": channel, "page": page, "pageless": isPageless,
            "path": controlPath, "special": False,
            "control_type": "slider" if controlType == "default" else controlType, "value": value,
            "midi_off": midi_off, "midi_on": midi_on, "scale": scale, "increment": increment, "twoway": twoway,
            "feedback": feedbackControl})

    def get_connections(self):
        return [dict(c) for c in self.connections]

    def remove_connection(self, messageType, control, channel=-1, page=0):
        for c in self.connections:
            if (c["type"], c["control"], c["channel"]) == (messageType, control, channel) and (c["page"] == page or c["pageless"]):
                self.connections.remove(c)
                return True
        return False

    def get_recent_input(self, seconds=5.0):
        return [dict(i) for i in self.inputs if i["seconds_ago"] <= seconds]

    def get_devices(self):
        return list(self.devices)

    def get_device(self):
        return self.device

    def set_device(self, device):
        if device not in self.devices:
            raise ValueError(f"no MIDI input named '{device}'; devices: {', '.join(self.devices)}")
        self.device = device


class FakePatch:
    def __init__(self, stock: bool = False):
        self.stock = stock  # a stock Bespoke release, without the scripting-api branch's additions
        self.modules: dict[str, FakeModule] = {}
        self.controls: dict[str, float] = {}
        self.kinds: dict[str, tuple[str, float, float]] = {}
        self.defaults: dict[str, float] = {}  # slider defaults; set by add()
        self.saved: list[str] = []
        self.save_path = ""
        self.hidden: set[str] = set()
        self.texts: dict[str, str] = {}
        self.output: list[str] = []
        self.osc_port: int | None = None
        self.scheduled: list[tuple[float, str]] = []
        self.current_line = -1  # ScriptModule::mNextLineToExecute
        self.bound: list[str] = []  # ScriptModule::mBoundModuleConnections (drawn as lines)
        self.add("transport", controls={"tempo": 120.0})
        self.add("output", controls={"volume": 1.0})
        self.add("script", controls={})

    def exists(self, path: str) -> bool:
        return path in self.modules or path in self.controls

    def unique(self, base: str) -> str:
        if base not in self.modules:
            return base
        n = 2
        while f"{base}{n}" in self.modules:
            n += 1
        return f"{base}{n}"

    def add(self, type_name: str, x=0, y=0, controls=None, name=None) -> FakeModule:
        cls = FakeMidiController if type_name == "midicontroller" else FakeModule
        mod = cls(self, self.unique(name or type_name), type_name, x, y)
        self.modules[mod.name] = mod
        for key, value in (controls if controls is not None else {"volume": 0.5}).items():
            self.controls[f"{mod.name}~{key}"] = value
            self.defaults[f"{mod.name}~{key}"] = value
        return mod

    def rename(self, mod: FakeModule, name: str):
        new = self.unique(name)
        del self.modules[mod.name]
        for table in (self.controls, self.kinds, self.defaults):
            for path in [p for p in table if p.startswith(mod.name + "~")]:
                table[new + path[len(mod.name):]] = table.pop(path)
        mod.name = new
        self.modules[new] = mod

    def delete(self, mod: FakeModule):
        del self.modules[mod.name]
        for path in [p for p in self.controls if p.startswith(mod.name + "~")]:
            del self.controls[path]

    def control_info(self, path):
        if path not in self.controls:
            raise KeyError(f"no control at path '{path}'")
        kind, lo, hi = self.kinds.get(path, ("float", 0.0, 1.0))
        info = {"path": path, "type": kind, "value": self.controls[path], "min": lo, "max": hi,
                "display": str(self.controls[path]), "showing": path not in self.hidden}
        if kind == "radio":
            info["options"] = RADIO_OPTIONS
        if kind in ("float", "int") and path in self.defaults:
            info["default"] = self.defaults[path]
        return info

    def set_control(self, path, value):
        self.control_info(path)
        self.controls[path] = value
        return value

    def set_control_label(self, path, label):
        for option in self.control_info(path).get("options", []):
            if option["label"] == label:
                return self.set_control(path, float(option["value"]))
        raise ValueError(f"'{label}' is not an option of {path}")

    def spawn(self, type_name, x, y, name=""):
        known = {t["name"]: t for t in MODULE_TYPES}
        known.update({p["name"]: {"plugin": True} for p in PLUGINS})
        if type_name not in known:
            raise ValueError(f"unknown module type '{type_name}'")
        if known[type_name].get("plugin"):
            mod = self.add("plugin", x, y, controls={"vol": 1.0}, name=name or "vstplugin")
            mod.plugin = {"desc": next(p for p in PLUGINS if p["name"] == type_name), "state": "loading"}
            return mod
        if known[type_name]["effect"]:
            chain = self.add("effectchain", x, y, controls={"volume": 1.0}, name=name or None)
            for key, (value, kind, lo, hi) in EFFECTS[type_name].items():
                path = f"{chain.name}~{type_name}~{key}"
                self.controls[path] = value
                self.kinds[path] = (kind, lo, hi)
                self.defaults[path] = value
            return chain
        return self.add(type_name, x, y, name=name or None)

    def save_patch(self, path=""):
        if not path:
            if not self.save_path:
                raise ValueError("this patch has not been saved yet; give a file name")
            path = self.save_path
        self.saved.append(path)
        return path

    # -- the three Python modules Bespoke embeds --

    def bespoke_api(self):
        def get_controls(path, include_hidden=False):
            return [p for p in self.controls if p.startswith(path + "~") and (include_hidden or p not in self.hidden)]

        api = types.SimpleNamespace(
            get_modules=lambda: list(self.modules),
            get_controls=get_controls,
            get_tempo=lambda: self.controls["transport~tempo"],
            get_measure=lambda: 3,
            get_measure_time=lambda: 3.25,
            get_time_sig_ratio=lambda: 1.0,
            pitch_to_name=pitch_to_name,
        )
        if not self.stock:
            api.get_module_types = lambda: list(MODULE_TYPES)
            api.get_control_info = self.control_info
            api.set_control = self.set_control
            api.set_control_label = self.set_control_label
            api.save_patch = self.save_patch
            api.get_plugins = lambda: [dict(p) for p in PLUGINS]
        return api

    def module_api(self):
        def get(path):
            # OnModuleReferenceBound: records a drawn connection when a script line is executing
            found = self.modules.get(path)
            if found is not None and self.current_line >= 0 and path not in self.bound:
                self.bound.append(path)
            return found

        api = types.SimpleNamespace(
            get=get,
            create=lambda type_name, x, y: self.add(type_name, x, y),
        )
        if not self.stock:
            api.spawn = self.spawn
        return api

    def midicontroller_api(self):
        def get(path):
            found = self.modules.get(path)
            return found if isinstance(found, FakeMidiController) else None

        return types.SimpleNamespace(get=get)

    def me_api(self):
        patch = self

        class Me:
            def me(self):
                return self

            def highlight_line(self, line, index):
                patch.current_line = line

            def get(self, path):
                return patch.controls.get(path, 0.0)

            def set(self, path, value):
                if path in patch.controls:
                    patch.controls[path] = value

            def get_text(self, path):
                return patch.texts.get(path, "")

            def set_text(self, path, text):
                if path in patch.texts:
                    patch.texts[path] = text

            def output(self, obj):
                patch.output.append(str(obj))

            def connect_osc_input(self, port):
                patch.osc_port = port

            def schedule_call(self, delay, method):
                patch.scheduled.append((delay, method))

        return Me()


class LoadedBridge:
    def __init__(self, patch: FakePatch, namespace: dict):
        self.patch, self.ns = patch, namespace

    def deliver(self, dgram: bytes) -> None:
        """What Bespoke does with an incoming OSC datagram."""
        exec(osc_to_handler_call(dgram), self.ns)

    @property
    def instance(self):
        return self.ns["_mcp_bridge"]

    def handle(self, text: str) -> list[bytes]:
        """The reply datagrams for one request text."""
        return self.instance.handle(text)[1]

    def reply_port(self, text: str) -> int:
        """The port the bridge sends that request's reply to."""
        return self.instance.handle(text)[0]

    def run_scheduled(self) -> None:
        """What ScriptModule::Poll does with calls queued by schedule_call."""
        while self.patch.scheduled:
            _, method = self.patch.scheduled.pop(0)
            exec(fix_up_code(method), self.ns)


def load_bridge(patch: FakePatch, monkeypatch, port: int | None = None) -> LoadedBridge:
    """Run the stub as Bespoke does. The bridge listens on port, else a free one, so tests don't
    trip over a Bespoke running on this machine."""
    monkeypatch.setitem(sys.modules, "bespoke", patch.bespoke_api())
    monkeypatch.setitem(sys.modules, "module", patch.module_api())
    monkeypatch.setitem(sys.modules, "midicontroller", patch.midicontroller_api())
    monkeypatch.setenv("BESPOKE_MCP_BRIDGE_PORT", str(port or free_udp_port()))
    # Bespoke runs every script in __main__, which the bridge reads for the script module's me__ name
    main = types.ModuleType("__main__")
    monkeypatch.setitem(sys.modules, "__main__", main)
    namespace = vars(main)
    namespace[THIS_NAME] = patch.me_api()
    stub = STUB_PATH.read_text(encoding="utf-8").replace("__MCP_DIR__", str(MCP_DIR))
    code = instrument(stub)
    namespace["__stub_code__"] = code
    exec(compile(code, "bridge_stub.py (instrumented)", "exec"), namespace)
    namespace["_mcp_bridge"].namespace = namespace  # in Bespoke this is __main__'s dict
    return LoadedBridge(patch, namespace)


@pytest.fixture
def patch() -> FakePatch:
    return FakePatch()


@pytest.fixture
def bridge(patch, monkeypatch) -> LoadedBridge:
    """The bridge on a Bespoke build from the scripting-api branch."""
    loaded = load_bridge(patch, monkeypatch)
    yield loaded
    loaded.instance.close()


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _FakeBespokeProtocol(asyncio.DatagramProtocol):
    def __init__(self, bridge: LoadedBridge):
        self.bridge = bridge

    def datagram_received(self, data, addr):
        self.bridge.deliver(data)


@pytest.fixture
async def fake_bespoke(bridge):
    """The loaded bridge, listening for OSC on a free port; it replies to whichever port each request names."""
    bridge_port, reply_port = free_udp_port(), free_udp_port()
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
        lambda: _FakeBespokeProtocol(bridge), local_addr=("127.0.0.1", bridge_port)
    )
    yield bridge, bridge_port, reply_port
    transport.close()
