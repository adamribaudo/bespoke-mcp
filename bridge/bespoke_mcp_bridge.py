"""Bespoke MCP bridge: runs inside Bespoke, driven by server/server.py over OSC/UDP on localhost.

Loaded by the short stub in bridge_stub.py (installed as scripts/mcp_bridge.py), which re-imports
this module on every run, so edits here take effect when the patch is reopened or run is pressed.
This is a plain module: Bespoke's script instrumentation and identifier rewriting apply only to
the stub, so none of their editing rules apply here.

Protocol: each request is one OSC message, address /mcp, with one string argument holding
base64(JSON {id, op, args}). Bespoke pastes OSC arguments into Python source text, and base64 keeps
that text free of quotes and backslashes. Each request names its reply_port, so several MCP servers
(one per Claude session) can drive one Bespoke; replies go to 127.0.0.1:<reply_port> (9002 when the
request doesn't say) as one or more UDP datagrams, each JSON {id, seq, total, data}, where data is
base64 of a slice of the reply JSON {id, ok, result | error}.

Needs a Bespoke build with the extended scripting API (the scripting-api branch of
adamribaudo/BespokeSynth); the stock release lacks the calls used here, and the bridge refuses to start.
"""

import __main__
import array
import base64
import importlib
import json
import math
import os
import re
import socket
import sys

import bespoke
import midicontroller
import module

VERSION = "18"
# the port this Bespoke listens on; a second Bespoke needs its own, set in its environment before it
# starts. The server reaches it through the same variable.
IN_PORT = int(os.environ.get("BESPOKE_MCP_BRIDGE_PORT", "9001"))
REPLY_HOST = "127.0.0.1"
REPLY_PORT = 9002  # for requests that don't name their reply_port
CHUNK_BYTES = 30000
ADDRESS = "/mcp"
NEEDS_BUILD = (
    "the mcp bridge needs Bespoke built from the scripting-api branch of adamribaudo/BespokeSynth "
    "(see the bespoke-mcp README); this Bespoke lacks bespoke.{missing}"
)
# Bespoke's own panels and helpers, which every patch has: left out of dump_patch unless asked for
INTERNAL_TYPES = {"", "userprefseditor"}  # "": the quick-spawn menu and save panel, which have no type
PLUGIN_TYPES = {"plugin", "vstplugin"}  # module type of a hosted VST/VST3/AU plugin
NOTE_CANVAS_TYPES = {"notecanvas", "notelooper"}  # modules that record and play notes on a piano roll
PITCH_BEND_CONTROL = 999  # MIDI_PITCH_BEND_CONTROL_NUM: the control number Bespoke gives pitch bend
# a control family such as tone0..tone31 is shown as one list once it has this many members
FAMILY_MIN = 4
FAMILY_NAME = re.compile(r"^(.*?\D)(\d+)$")


def compact(value):
    """A float rounded to 4 significant digits, as an int when whole."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    if not math.isfinite(value):
        return str(value)
    if value == 0:
        return 0
    rounded = round(value, 3 - int(math.floor(math.log10(abs(value)))))
    return int(rounded) if rounded == int(rounded) else rounded


def at_default(info):
    """True for a slider still at its default; False for anything else, including controls with no known default."""
    if "default" not in info:
        return False
    default, value = info["default"], info["value"]
    return abs(value - default) <= 1e-6 * max(1.0, abs(default))


def control_display(info):
    """The value of a control as a person would read it: option label, bool, text or number."""
    kind = info.get("type")
    if kind in ("dropdown", "radio"):
        for option in info.get("options", []):
            if option["value"] == info["value"]:
                return option["label"]
        return info.get("display", compact(info["value"]))
    if kind == "checkbox":
        return bool(info["value"])
    if kind == "text":
        return info.get("text", "")
    return compact(info["value"])


def fold_controls(controls, skip=()):
    """Shorten {name: value}: drop names in skip, and show a numbered family as one list.

    {"tone0": "C", "tone1": "E", ...} becomes {"tone#": ["C", "E", ...]}. A family is kept whole
    unless every member is in skip.
    """
    families = {}
    for name in controls:
        match = FAMILY_NAME.match(name)
        if match:
            families.setdefault(match.group(1), []).append((int(match.group(2)), name))
    folded = {name: value for name, value in controls.items() if name not in skip}
    for prefix, members in families.items():
        members.sort()
        indexes = [i for i, _ in members]
        if len(members) < FAMILY_MIN or indexes != list(range(indexes[0], indexes[0] + len(indexes))):
            continue
        for _, name in members:
            folded.pop(name, None)
        if all(name in skip for _, name in members):
            continue
        key = prefix + "#" if indexes[0] == 0 else f"{prefix}#{indexes[0]}+"
        folded[key] = [controls[name] for _, name in members]
    return folded


NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
TEXT_SAMPLES = 201  # values probed to find the one that shows a given text
OPTION_SAMPLES = 65  # values probed to detect a parameter's named choices
OPTIONS_PROBE_LIMIT = 64  # get_plugin_parameters looks for named choices only when listing at most this many
MAX_OPTIONS = 32


def with_label(text, label):
    """A plugin's display text with its units, e.g. "250 ms"."""
    return f"{text} {label}" if label and not text.endswith(label) else text


# units plugins commonly display, as (base unit, factor): "1.2 s" and "1200 ms" are the same amount
UNITS = {"ms": ("s", 0.001), "s": ("s", 1), "sec": ("s", 1), "us": ("s", 1e-6),
         "hz": ("hz", 1), "khz": ("hz", 1000), "db": ("db", 1), "%": ("%", 1)}


def unit_words(text):
    """(factor, unit) after the first number in display text, lowercased: "250 ms" gives (1, "ms"),
    "20.0k hz" and "1k" give a factor of 1000 for the "k"."""
    match = NUMBER.search(text)
    words = text[match.end():].strip().lower().split() if match else []
    factor = 1.0
    if words and words[0] == "k":
        factor, words = 1000.0, words[1:]
    return factor, words[0] if words else ""


def unit_of(text):
    """The unit after the first number in display text: "hz" in "250 hz" and in "20.0k hz"."""
    return unit_words(text)[1]


def quantity(text, default_unit=""):
    """(amount in base units, base unit) for display text such as "1.20 s", or None without a number.
    A unitless number takes default_unit."""
    match = NUMBER.search(text)
    if not match:
        return None
    factor, unit = unit_words(text)
    base, unit_factor = UNITS.get(unit or default_unit, (unit or default_unit, 1))
    return float(match.group()) * factor * unit_factor, base


def normalized(text):
    return " ".join(text.lower().split())


def plugin_text(found, parameter, value):
    """What the plugin displays for a 0-1 value, with units. Asked fresh: a VST3's own current
    text only updates once it processes audio."""
    return with_label(found.plugin_text_for_value(parameter["index"], value), parameter["label"])


def text_follows_setting(found, parameter):
    """True when the plugin shows the same text at 0 and at 1. Some plugins (several VST3s) ignore
    the value they're asked about and describe the current setting instead, which also lags a
    moment behind a change; their ranges, options and text-to-value can't be worked out."""
    index = parameter["index"]
    return found.plugin_text_for_value(index, 0.0) == found.plugin_text_for_value(index, 1.0)


def plugin_samples(found, parameter, count):
    """[(value, raw display text)] across 0-1: every step of a stepped parameter, else count points."""
    steps = parameter["steps"]
    if parameter["discrete"] and 1 < steps <= 1000:
        count = steps
    values = [i / (count - 1) for i in range(count)]
    return [(v, found.plugin_text_for_value(parameter["index"], v)) for v in values]


def plugin_options(parameter, samples):
    """The labels of a parameter that shows a few named choices (a mode, a note value), else None.
    Plugins often don't flag such parameters as stepped, so this reads what they display."""
    if parameter.get("values"):
        return list(parameter["values"])
    labels = list(dict.fromkeys(with_label(raw, parameter["label"]) for _, raw in samples))
    if not 2 <= len(labels) <= MAX_OPTIONS:
        return None
    if all(NUMBER.fullmatch(raw.strip()) for _, raw in samples):
        return None  # a coarse number, e.g. 0-10: its range says it better
    return labels


def plugin_parameter_entry(found, parameter, describe=None):
    """A parameter as the model sees it. describe adds what it can be set to, its options or range:
    "probe" also looks for named choices the plugin doesn't declare, "declared" uses only its own."""
    value = parameter["value"]
    entry = {
        "index": parameter["index"],
        "name": parameter["name"],
        "text": plugin_text(found, parameter, value),
        "value": compact(value),
        "control": parameter["control"],
    }
    if abs(value - parameter["default"]) > 1e-4:
        entry["default"] = compact(parameter["default"])
    if describe and text_follows_setting(found, parameter):
        entry["text_follows_setting"] = True
    elif describe:
        if describe == "probe":
            options = plugin_options(parameter, plugin_samples(found, parameter, OPTION_SAMPLES))
        else:
            options = list(parameter["values"]) if parameter.get("values") else None
        if options:
            entry["options"] = options
        else:
            entry["range"] = [plugin_text(found, parameter, 0.0), plugin_text(found, parameter, 1.0)]
            if parameter["discrete"]:
                entry["steps"] = parameter["steps"]
    return entry


def plugin_value_for_text(found, parameter, wanted):
    """The 0-1 value at which the plugin displays wanted. Plugins' own text parsing is unreliable
    (some ignore units or return raw numbers), so this probes the plugin's display instead: a
    named choice matches by its text, a number by bisection."""
    index, label = parameter["index"], parameter["label"]
    if text_follows_setting(found, parameter):
        raise ValueError(f"{parameter['name']} only shows the text of its current setting, so it can't be "
                         f"set by text: set a 0-1 value and check the text it shows")
    samples = plugin_samples(found, parameter, TEXT_SAMPLES)
    target = normalized(wanted)

    hits = [i for i, (_, raw) in enumerate(samples) if target in (normalized(raw), normalized(with_label(raw, label)))]
    if hits:
        first = last = hits[0]
        while last + 1 < len(samples) and last + 1 in hits:
            last += 1
        if parameter["discrete"] and parameter["steps"] == len(samples):
            return samples[first][0]
        return (samples[first][0] + samples[last][0]) / 2  # the middle of the values that show it

    shown = [(v, quantity(with_label(raw, label))) for v, raw in samples]
    display_unit = next((unit_of(with_label(raw, label)) for _, raw in samples if NUMBER.search(raw)), "")
    wanted_quantity = quantity(wanted, display_unit)  # a bare number is in the unit the plugin shows
    if wanted_quantity and wanted_quantity[1] not in {q[1] for _, q in shown if q}:
        raise ValueError(f"{parameter['name']} is shown in {display_unit or 'plain numbers'}, not as {wanted!r}")
    if wanted_quantity:
        number = wanted_quantity[0]

        def amount(v):  # what the plugin shows at v, in base units
            q = quantity(with_label(found.plugin_text_for_value(index, v), label))
            return q[0] if q else None

        numbers = [(v, q[0] if q else None) for v, q in shown]
        for i, ((a, fa), (b, fb)) in enumerate(zip(numbers, numbers[1:])):
            if fa is None or fb is None or not min(fa, fb) <= number <= max(fa, fb):
                continue
            sign = 1 if fb >= fa else -1

            def above(v, strict):  # past the target, in the direction the display runs
                at = amount(v)
                if at is None:
                    return True
                return sign * (at - number) > 0 if strict else sign * (at - number) >= 0

            def edge(lo, hi, strict):  # where above() turns true, between lo (false) and hi (true)
                if above(lo, strict):
                    return lo
                if not above(hi, strict):
                    return hi
                for _ in range(32):
                    mid = (lo + hi) / 2
                    lo, hi = (lo, mid) if above(mid, strict) else (mid, hi)
                return hi

            start = edge(a, b, strict=False)  # first value that shows the target (or just past it)
            end_bound = next((v for v, f in numbers[i + 1:] if f is not None and sign * (f - number) > 0), 1.0)
            end = edge(start, end_bound, strict=True)  # first value past it
            return start if end <= start else (start + end) / 2

    options = plugin_options(parameter, samples[:: max(1, len(samples) // OPTION_SAMPLES)])
    if options:
        raise ValueError(f"{parameter['name']} has no option {wanted!r} (options: {', '.join(options)})")
    low, high = plugin_text(found, parameter, 0.0), plugin_text(found, parameter, 1.0)
    raise ValueError(f"{parameter['name']} can't show {wanted!r}: it goes from {low} to {high}")


def sparse_grid(grid):
    cells = [
        [col, row, compact(value)]
        for row, values in enumerate(grid["values"])
        for col, value in enumerate(values)
        if value
    ]
    return {"cols": grid["cols"], "rows": grid["rows"], "cells": cells}


def canvas_notes(found):
    """A notecanvas's or notelooper's notes: loop length in measures, and [start, length, pitch,
    velocity] per note, start and length in measures, sorted by start."""
    canvas = found.get_canvas_notes()
    notes = sorted(
        [compact(n["start"]), compact(n["end"] - n["start"]), n["pitch"], compact(n["velocity"])]
        for n in canvas["notes"]
    )
    return {"measures": compact(canvas["measures"]), "notes": notes}


def reload_bridge(namespace):
    """Re-import this module and swap a new Bridge into the stub's globals (run via schedule_call).

    Called from Bespoke's main loop, so it must never raise: an error would stop OSC delivery.
    If the new code fails to import, the old bridge keeps running.
    """
    old = namespace.get("_mcp_bridge")
    try:
        fresh = importlib.reload(sys.modules[__name__])
        new = fresh.successor(old, namespace)
    except Exception as e:
        # the module may already be the new one, so name the running bridge's own version
        old.script.output(f"mcp bridge reload failed, still running {old.version}: {type(e).__name__}: {e}")
        return
    old.close()
    namespace["_mcp_bridge"] = new
    new.start()


def check_port_free(port):
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("", port))
    except OSError:
        raise RuntimeError(
            f"OSC port {port} is in use, likely by another Bespoke running the mcp bridge. Start this "
            f"Bespoke with BESPOKE_MCP_BRIDGE_PORT set to a free port, and give its MCP server the same."
        ) from None
    finally:
        probe.close()


def successor(old, namespace):
    """This version's bridge, to replace the running one (old) on reload.

    The running version's reload_bridge calls this after re-importing, so the new code builds its
    own Bridge however its constructor looks now. Keep this function's name and arguments.
    """
    new = Bridge(old.script, old.in_port, namespace=namespace)
    new.holds_port = True  # the old bridge listened there from this same script module
    return new


class Bridge:
    def __init__(self, script, in_port=IN_PORT, namespace=None):
        if not hasattr(bespoke, "get_plugins"):
            raise RuntimeError(NEEDS_BUILD.format(missing="get_plugins"))
        self.script = script  # the ScriptModule running the stub
        self.in_port = in_port
        # after a failed reload the module holds the new VERSION while this bridge keeps running
        self.version = VERSION
        # the stub's globals: Bespoke runs every script in __main__
        self.namespace = vars(__main__) if namespace is None else namespace
        self._script_index = None
        self.holds_port = False  # whether this script module already listens on in_port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.ops = {name[3:]: getattr(self, name) for name in dir(self) if name.startswith("op_")}

    # ---- lifecycle --------------------------------------------------------------------------

    def start(self):
        # Bespoke's OSC sockets allow address reuse, so a second Bespoke binding a port the first is
        # listening on succeeds and quietly takes over its requests: refuse a port held by anyone
        # but this script module (which keeps its port across reruns and reloads).
        owners = self.namespace.setdefault("_mcp_bridge_ports", {})
        mine = self.script_index()
        if not self.holds_port and (mine is None or owners.get(self.in_port) != mine):
            check_port_free(self.in_port)
        self.script.connect_osc_input(self.in_port)
        owners[self.in_port] = mine
        self.script.output(f"mcp bridge {VERSION} listening on OSC port {self.in_port}")

    def close(self):
        self.sock.close()

    def on_osc(self, msg):
        """Never raises: after one uncaught error Bespoke silently stops delivering OSC to the script."""
        try:
            port, datagrams = self.handle(msg)
            for datagram in datagrams:
                self.sock.sendto(datagram, (REPLY_HOST, port))
        except Exception as e:
            try:
                self.script.output(f"mcp bridge send failed: {e}")
            except Exception:
                pass

    def handle(self, text):
        """(reply port, reply datagrams) for one request text ("/mcp <base64 json>"). Never raises."""
        req_id, port = None, REPLY_PORT
        try:
            address, _, payload = text.partition(" ")
            if address != ADDRESS:
                return port, []
            request = json.loads(base64.b64decode(payload.strip()).decode("utf-8"))
            req_id = request.get("id")
            port = int(request.get("reply_port") or REPLY_PORT)
            self.leave_script_line()
            op = self.ops.get(request.get("op"))
            if op is None:
                reply = {"id": req_id, "ok": False, "error": f"unknown op '{request.get('op')}'"}
            else:
                reply = {"id": req_id, "ok": True, "result": op(request.get("args") or {})}
        except Exception as e:
            reply = {"id": req_id, "ok": False, "error": f"{type(e).__name__}: {e}"}
        return port, self.chunks(req_id, reply)

    @staticmethod
    def chunks(req_id, reply):
        try:
            body = json.dumps(reply, default=str).encode("utf-8")
        except Exception as e:
            body = json.dumps({"id": req_id, "ok": False, "error": f"unserializable result: {e}"}).encode("utf-8")
        pieces = [body[i:i + CHUNK_BYTES] for i in range(0, len(body), CHUNK_BYTES)] or [b""]
        return [
            json.dumps({"id": req_id, "seq": n, "total": len(pieces), "data": base64.b64encode(p).decode("ascii")}).encode("utf-8")
            for n, p in enumerate(pieces)
        ]

    # ---- helpers ----------------------------------------------------------------------------

    def script_index(self):
        """Index of the script module running the stub: Bespoke names its global me__<index>."""
        if self._script_index is None:
            for key, value in list(self.namespace.items()):
                if key.startswith("me__") and value is self.script:
                    self._script_index = int(key[4:])
                    break
        return self._script_index

    def leave_script_line(self):
        """Mark no script line as executing, so module lookups don't draw lines from the script.

        module.get() records a "bound module connection" (drawn as a line from the script module to
        the module) whenever it is called while a script line is executing. Requests arrive inside
        the stub's on_osc line, so without this every module the bridge touches gets a line.
        """
        index = self.script_index()
        if index is not None:
            self.script.highlight_line(-1, index)

    @staticmethod
    def find_module(path):
        found = module.get(path)
        if found is None:
            raise KeyError(f"no module at path '{path}'")
        return found

    @staticmethod
    def control_detail(path):
        info = dict(bespoke.get_control_info(path))
        if "options" in info:
            # dropdowns and radio buttons report a meaningless 0-1 range; their options are the range
            info.pop("min", None)
            info.pop("max", None)
        return info

    @staticmethod
    def module_controls(path, changed_only, include_hidden):
        """{control name: readable value}; with changed_only, sliders at their default are left out."""
        values, skip = {}, set()
        for control in bespoke.get_controls(path, include_hidden):
            info = bespoke.get_control_info(control)
            if info["type"] == "button":
                continue
            name = control[len(path) + 1:]
            values[name] = control_display(info)
            if changed_only and at_default(info):
                skip.add(name)
        return fold_controls(values, skip)

    def module_info(self, path, controls, include_hidden, compact_form=False):
        """One module. controls: "changed", "all" or "none". compact_form leaves out empty outputs and grids."""
        found = self.find_module(path)
        info = {"path": path, "type": found.get_type()}
        if not compact_form:
            info["category"] = found.get_category()
        info["x"] = compact(found.get_position_x())
        info["y"] = compact(found.get_position_y())
        outputs = [dict(s) for s in found.get_cable_sources()]
        if compact_form:
            outputs = [o for o in outputs if o["targets"]]
        if outputs:
            info["outputs"] = outputs
        if controls != "none":
            values = self.module_controls(path, controls == "changed", include_hidden)
            if values or not compact_form:
                info["controls"] = values
        grids = {g["name"]: sparse_grid(g) for g in found.get_grids()}
        if compact_form:
            grids = {name: g for name, g in grids.items() if g["cells"]}
        if grids:
            info["grids"] = grids
        if info["type"] in PLUGIN_TYPES:
            info["plugin"] = self.plugin_summary(found)
        if info["type"] in NOTE_CANVAS_TYPES:
            notes = canvas_notes(found)
            if notes["notes"] or not compact_form:
                info["notes"] = notes
        return info

    def grids(self, path):
        return {g["name"]: sparse_grid(g) for g in self.find_module(path).get_grids()}

    def plugin_module(self, path):
        found = self.find_module(path)
        if found.get_type() not in PLUGIN_TYPES:
            raise TypeError(f"{path} is a {found.get_type()} module, not a plugin")
        return found

    @staticmethod
    def find_parameter(parameters, wanted, path):
        """A parameter by index, control name or (case-insensitive) parameter name."""
        if isinstance(wanted, (int, float)) and not isinstance(wanted, bool):
            index = int(wanted)
            if 0 <= index < len(parameters):
                return parameters[index]
        else:
            text = str(wanted)
            for p in parameters:
                if p["control"] == text:
                    return p
            for p in parameters:
                if p["name"].lower() == text.lower():
                    return p
        names = ", ".join(p["name"] for p in parameters[:60])
        raise KeyError(f"{path} has no parameter {wanted!r} (parameters: {names})")

    def plugin_summary(self, found):
        """Plugin name and state, plus the parameters that differ from their defaults, as display text."""
        info = dict(found.get_plugin_info())
        summary = {"plugin": info.get("name", info["title"]), "state": info["state"]}
        changed = {
            p["name"]: plugin_text(found, p, p["value"])
            for p in found.get_plugin_parameters()
            if abs(p["value"] - p["default"]) > 1e-4
        }
        if changed:
            summary["changed_parameters"] = changed
        return summary

    # ---- ops (name after "op_" is the request's op) -----------------------------------------

    def op_ping(self, args):
        return {"bridge": self.version, "tempo": compact(bespoke.get_tempo())}

    def op_reload(self, args):
        # Can't swap the bridge out from inside its own on_osc; schedule it for Bespoke's next poll
        # (schedule_call's delay is in measures).
        namespace = self.namespace
        namespace["_mcp_reload_bridge"] = lambda: reload_bridge(namespace)
        self.script.schedule_call(0, "_mcp_reload_bridge()")
        return {"scheduled": True, "running": self.version}

    def op_get_modules(self, args):
        return list(bespoke.get_modules())

    def op_list_module_types(self, args):
        types = [dict(t) for t in bespoke.get_module_types()]
        if args.get("category"):
            types = [t for t in types if t["category"] == args["category"]]
        return types

    def op_dump_patch(self, args):
        controls = args.get("controls", "changed")
        if controls not in ("changed", "all", "none"):
            raise ValueError("controls must be 'changed', 'all' or 'none'")
        include_hidden = args.get("include_hidden", False)
        include_internal = args.get("include_internal", False)
        modules, internal = [], []
        for path in bespoke.get_modules():
            if not include_internal and self.find_module(path).get_type() in INTERNAL_TYPES:
                internal.append(path)
                continue
            modules.append(self.module_info(path, controls, include_hidden, compact_form=True))
        dump = {"tempo": compact(bespoke.get_tempo()), "controls": controls, "modules": modules}
        if internal:
            dump["internal_modules_left_out"] = internal
        return dump

    # Audio: every audio output keeps its last ~0.1 s, the history its cable draws. The server does
    # the analysis, so Bespoke's main thread only copies samples.

    def op_audio_buffer(self, args):
        """One audio output's recent samples: per channel, base64 of native float32, oldest first."""
        buffer = self.find_module(args["path"]).get_audio_buffer(int(args.get("output", 0)))
        return {
            "sample_rate": buffer["sample_rate"],
            "channels": [base64.b64encode(array.array("f", ch).tobytes()).decode("ascii") for ch in buffer["channels"]],
        }

    def op_audio_levels(self, args):
        """Every audio output's peak over its recent samples, and a fingerprint of them.

        Two calls a moment apart tell a running output (fingerprint changes) from one whose buffer
        is left over from before it stopped being processed (fingerprint stays).
        """
        levels = []
        for path in bespoke.get_modules():
            found = self.find_module(path)
            if found.get_type() in INTERNAL_TYPES:
                continue
            for source in found.get_cable_sources():
                if source["type"] != "audio":
                    continue
                try:
                    channels = found.get_audio_buffer(source["index"])["channels"]
                except ValueError:  # an audio output whose module keeps no history
                    continue
                peak = max((max(map(abs, ch)) for ch in channels if ch), default=0.0)
                fingerprint = hash(tuple(tuple(ch) for ch in channels))
                levels.append({"path": path, "output": source["index"], "peak": peak, "fingerprint": fingerprint})
        return levels

    # MIDI mappings live in midicontroller modules, one per device. A cable from a midicontroller's
    # layout output looks like a mapping but only becomes one when a person drags it, so mappings
    # are made with set_connection instead.

    def midi_controller(self, path):
        found = self.find_module(path)
        if found.get_type() != "midicontroller":
            raise TypeError(f"{path} is a {found.get_type()} module, not a midicontroller")
        return midicontroller.get(path)

    def midi_controller_paths(self):
        return [p for p in bespoke.get_modules() if self.find_module(p).get_type() == "midicontroller"]

    @staticmethod
    def midi_message(kind, control):
        """{type, control} for a message, with a note's name; pitch bend has no number."""
        message = {"type": kind}
        if kind != "pitchbend":
            message["control"] = control
        if kind == "note":
            message["note"] = bespoke.pitch_to_name(control)
        return message

    def midi_mapping(self, connection):
        c = dict(connection)
        entry = self.midi_message(c["type"], c["control"])
        entry["channel"] = "any" if c["channel"] < 0 else c["channel"]
        entry["target"] = c["path"] or ("(hover/hotbind)" if c["special"] else "")
        entry["control_type"] = c["control_type"]
        defaults = {"page": 0, "pageless": False, "value": 0, "midi_off": 0, "midi_on": 127, "scale": False,
                    "increment": 0, "twoway": True, "feedback": -1}
        for key, default in defaults.items():
            if c[key] != default:
                entry[key] = compact(c[key])
        return entry

    def midi_type_value(self, controller, kind):
        kinds = {"cc": controller.Control, "note": controller.Note, "program": controller.Program,
                 "pitchbend": controller.PitchBend}
        if kind not in kinds:
            raise ValueError(f"MIDI message type must be one of {', '.join(kinds)}, not {kind!r}")
        return kinds[kind]

    def op_midi_status(self, args):
        """Each midicontroller: its device, layout, mappings and the messages received lately."""
        seconds = float(args.get("seconds", 5))
        paths = [args["path"]] if args.get("path") else self.midi_controller_paths()
        status = []
        for path in paths:
            controller = self.midi_controller(path)
            recent = []
            for received in controller.get_recent_input(seconds):
                r = dict(received)
                entry = self.midi_message(r["type"], r["control"])
                entry["value"] = compact(r["value"])
                entry["seconds_ago"] = round(r["seconds_ago"], 2)
                recent.append(entry)
            status.append({
                "path": path,
                "device": controller.get_device() or None,
                "layout": control_display(bespoke.get_control_info(f"{path}~layout")),
                "mappings": [self.midi_mapping(c) for c in controller.get_connections()],
                "recent_input": recent,
            })
        return status

    def op_set_midi_device(self, args):
        path = args["path"]
        controller = self.midi_controller(path)
        controller.set_device(args["device"])  # ValueError listing the devices for an unknown name
        return {"path": path, "device": controller.get_device() or None,
                "layout": control_display(bespoke.get_control_info(f"{path}~layout"))}

    def op_map_midi(self, args):
        path, target, kind = args["path"], args["target"], args.get("type", "cc")
        controller = self.midi_controller(path)
        bespoke.get_control_info(target)  # set_connection quietly does nothing for a missing control
        control = PITCH_BEND_CONTROL if kind == "pitchbend" else int(args["control"])
        control_types = {"slider": controller.Slider, "setvalue": controller.SetValue, "toggle": controller.Toggle,
                         "direct": controller.Direct, "setvalueonrelease": controller.SetValueOnRelease,
                         "default": controller.Default}
        control_type = args.get("control_type", "default")
        if control_type not in control_types:
            raise ValueError(f"control_type must be one of {', '.join(control_types)}, not {control_type!r}")
        channel, page = int(args.get("channel", -1)), int(args.get("page", 0))
        controller.set_connection(self.midi_type_value(controller, kind), control, target,
                                  controlType=control_types[control_type], value=args.get("value", 0),
                                  channel=channel, page=page)
        mappings = [self.midi_mapping(c) for c in controller.get_connections()]
        same = [m for m in mappings if m["type"] == kind and m.get("control") == (None if kind == "pitchbend" else control)]
        return {"path": path, "mapped": next(m for m in reversed(same) if m["target"] == target),
                "same_message_also_drives": [m["target"] for m in same if m["target"] != target]}

    def op_unmap_midi(self, args):
        path, kind = args["path"], args.get("type", "cc")
        controller = self.midi_controller(path)
        control = PITCH_BEND_CONTROL if kind == "pitchbend" else int(args["control"])
        channel, page = int(args.get("channel", -1)), int(args.get("page", 0))
        if not controller.remove_connection(self.midi_type_value(controller, kind), control, channel, page):
            mapped = [self.midi_mapping(c) for c in controller.get_connections()]
            raise KeyError(f"{path} has no mapping for {kind} {control} on channel {channel} page {page}; "
                           f"its mappings: {mapped}")
        return {"path": path, "removed": self.midi_message(kind, control)}

    def op_get_module(self, args):
        return self.module_info(args["path"], "all", args.get("include_hidden", False))

    def op_list_controls(self, args):
        self.find_module(args["path"])
        return [self.control_detail(c) for c in bespoke.get_controls(args["path"], args.get("include_hidden", False))]

    def op_get_control(self, args):
        return self.control_detail(args["path"])

    def op_set_control(self, args):
        path, value = args["path"], args["value"]
        kind = bespoke.get_control_info(path)["type"]
        if isinstance(value, str) and kind in ("dropdown", "radio"):
            bespoke.set_control_label(path, value)
        elif isinstance(value, str) and kind == "text":
            self.script.set_text(path, value)
        elif isinstance(value, str):
            raise ValueError(f"{path} is a {kind} control; give it a number")
        else:
            bespoke.set_control(path, float(value))
        return self.control_detail(path)

    def op_create_module(self, args):
        kind, name = args["type"], args.get("name") or ""
        is_plugin = any(kind in (p["name"], p["id"]) for p in bespoke.get_plugins())
        if is_plugin and not name:
            name = kind  # Bespoke would call every plugin module "vstplugin"
        created = module.spawn(kind, float(args.get("x", 0)), float(args.get("y", 0)), name)
        result = {"path": created.get_path(), "type": created.get_type()}
        if is_plugin:
            result["plugin_state"] = created.get_plugin_info()["state"]
        return result

    def op_list_plugins(self, args):
        plugins = [dict(p) for p in bespoke.get_plugins()]
        query = (args.get("query") or "").lower()
        if query:
            plugins = [p for p in plugins if any(query in str(p[k]).lower() for k in ("name", "manufacturer", "category"))]
        return plugins

    def op_get_plugin_parameters(self, args):
        """State, and parameters (filtered by a name substring) once the plugin has loaded."""
        found = self.plugin_module(args["path"])
        info = dict(found.get_plugin_info())
        result = {"path": args["path"], "state": info["state"], "plugin": info.get("name", info["title"])}
        if info["state"] != "loaded":
            return result
        query = (args.get("query") or "").lower()
        parameters = [p for p in found.get_plugin_parameters() if query in p["name"].lower()]
        describe = "probe" if len(parameters) <= OPTIONS_PROBE_LIMIT else "declared"
        result["parameters"] = [plugin_parameter_entry(found, p, describe) for p in parameters]
        notes = []
        if describe != "probe":
            notes.append(f"{len(parameters)} parameters: named choices are only listed for "
                         f"{OPTIONS_PROBE_LIMIT} or fewer, so filter with query to see them")
        if any(p.get("text_follows_setting") for p in result["parameters"]):
            notes.append("parameters marked text_follows_setting show only their current setting's text, a "
                         "moment after it changes: there is no range or option list, and they're set by 0-1 value")
        if notes:
            result["notes"] = notes
        return result

    def op_set_plugin_parameter(self, args):
        """Set by value (0-1) or by the text the plugin should display, e.g. "250 ms" or "Gemini"."""
        path = args["path"]
        found = self.plugin_module(path)
        if found.get_plugin_info()["state"] != "loaded":
            raise RuntimeError(f"{path}'s plugin hasn't loaded yet")
        parameter = self.find_parameter(list(found.get_plugin_parameters()), args["parameter"], path)
        if args.get("text") is not None:
            value = plugin_value_for_text(found, parameter, str(args["text"]))
        elif args.get("value") is not None:
            value = min(max(float(args["value"]), 0.0), 1.0)
        else:
            raise ValueError("give a value (0-1) or a text")
        if not parameter["control"]:
            raise RuntimeError(f"{path} has no control for parameter {parameter['name']!r}")
        bespoke.set_control(f"{path}~{parameter['control']}", value)
        updated = found.get_plugin_parameters()[parameter["index"]]
        entry = plugin_parameter_entry(found, updated)
        if text_follows_setting(found, updated):
            entry["text_follows_setting"] = True  # its text is the old one until the plugin catches up
        return entry

    def op_delete_module(self, args):
        self.find_module(args["path"]).delete()
        return {"deleted": args["path"]}

    def op_rename_module(self, args):
        found = self.find_module(args["path"])
        found.set_name(args["name"])
        return {"path": found.get_path()}

    def op_move_module(self, args):
        x, y = float(args["x"]), float(args["y"])
        self.find_module(args["path"]).set_position(x, y)
        return {"path": args["path"], "x": x, "y": y}

    def op_connect(self, args):
        source = self.find_module(args["source"])
        index = int(args.get("source_index", 0))
        if args.get("replace"):
            source.clear_cables(index)
        source.add_cable(index, args["target"])
        return {"source": args["source"], "outputs": [dict(s) for s in source.get_cable_sources() if s["index"] == index]}

    def op_disconnect(self, args):
        source = self.find_module(args["source"])
        index = int(args.get("source_index", 0))
        if args.get("target"):
            source.remove_cable(index, args["target"])
        else:
            source.clear_cables(index)
        return {"source": args["source"], "outputs": [dict(s) for s in source.get_cable_sources() if s["index"] == index]}

    def op_get_settings(self, args):
        return dict(self.find_module(args["path"]).get_settings())

    def op_get_grid(self, args):
        grids = self.grids(args["path"])
        if not args.get("grid"):
            return grids
        if args["grid"] not in grids:
            raise KeyError(f"{args['path']} has no grid '{args['grid']}' (grids: {', '.join(grids) or 'none'})")
        return grids[args["grid"]]

    def op_set_grid(self, args):
        """Set cells [[col, row, value], ...]; clear=True zeroes the rest of the grid first."""
        found, name = self.find_module(args["path"]), args["grid"]
        if args.get("clear"):
            current = next((g for g in found.get_grids() if g["name"] == name), None)
            if current is None:
                raise KeyError(f"{args['path']} has no grid '{name}'")
            for row, values in enumerate(current["values"]):
                for col, value in enumerate(values):
                    if value:
                        found.set_grid_cell(name, col, row, 0.0)
        for col, row, value in args.get("cells", []):
            found.set_grid_cell(name, int(col), int(row), float(value))
        return self.op_get_grid({"path": args["path"], "grid": name})

    def op_save_patch(self, args):
        return {"saving_to": bespoke.save_patch(args.get("path") or "")}

    def op_transport(self, args):
        return {
            "tempo": bespoke.get_tempo(),
            "measure": bespoke.get_measure(),
            "measure_time": bespoke.get_measure_time(),
            "time_sig_ratio": bespoke.get_time_sig_ratio(),
        }

    def op_set_tempo(self, args):
        bpm = float(args["bpm"])
        bespoke.set_control("transport~tempo", bpm)
        return {"requested": bpm}
