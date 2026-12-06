"""Bespoke MCP bridge: runs inside Bespoke, driven by server/server.py over OSC/UDP on localhost.

Loaded by the short stub in bridge_stub.py (installed as scripts/mcp_bridge.py), which re-imports
this module on every run, so edits here take effect when the patch is reopened or run is pressed.
This is a plain module: Bespoke's script instrumentation and identifier rewriting apply only to
the stub, so none of their editing rules apply here.

Protocol: each request is one OSC message, address /mcp, with one string argument holding
base64(JSON {id, op, args}). Bespoke pastes OSC arguments into Python source text, and base64 keeps
that text free of quotes and backslashes. Replies go to 127.0.0.1:9002 as one or more UDP datagrams,
each JSON {id, seq, total, data}, where data is base64 of a slice of the reply JSON
{id, ok, result | error}.

Needs a Bespoke build with the extended scripting API (the scripting-api branch of
adamribaudo/BespokeSynth); the stock release lacks the calls used here, and the bridge refuses to start.
"""

import __main__
import base64
import importlib
import json
import math
import re
import socket
import sys

import bespoke
import module

VERSION = "7"
IN_PORT = 9001
REPLY_ADDR = ("127.0.0.1", 9002)
CHUNK_BYTES = 30000
ADDRESS = "/mcp"
NEEDS_BUILD = (
    "the mcp bridge needs Bespoke built from the scripting-api branch of adamribaudo/BespokeSynth "
    "(see the bespoke-mcp README); this Bespoke lacks bespoke.{missing}"
)
# Bespoke's own panels and helpers, which every patch has: left out of dump_patch unless asked for
INTERNAL_TYPES = {"", "userprefseditor"}  # "": the quick-spawn menu and save panel, which have no type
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


def sparse_grid(grid):
    cells = [
        [col, row, compact(value)]
        for row, values in enumerate(grid["values"])
        for col, value in enumerate(values)
        if value
    ]
    return {"cols": grid["cols"], "rows": grid["rows"], "cells": cells}


def reload_bridge(namespace):
    """Re-import this module and swap a new Bridge into the stub's globals (run via schedule_call).

    Called from Bespoke's main loop, so it must never raise: an error would stop OSC delivery.
    If the new code fails to import, the old bridge keeps running.
    """
    old = namespace.get("_mcp_bridge")
    try:
        fresh = importlib.reload(sys.modules[__name__])
        new = fresh.Bridge(old.script, old.in_port, old.reply_addr, namespace=namespace)
    except Exception as e:
        old.script.output(f"mcp bridge reload failed, still running {VERSION}: {type(e).__name__}: {e}")
        return
    old.close()
    namespace["_mcp_bridge"] = new
    new.start()


class Bridge:
    def __init__(self, script, in_port=IN_PORT, reply_addr=REPLY_ADDR, namespace=None):
        if not hasattr(bespoke, "save_patch"):
            raise RuntimeError(NEEDS_BUILD.format(missing="save_patch"))
        self.script = script  # the ScriptModule running the stub
        self.in_port = in_port
        self.reply_addr = reply_addr
        # the stub's globals: Bespoke runs every script in __main__
        self.namespace = vars(__main__) if namespace is None else namespace
        self._script_index = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.ops = {name[3:]: getattr(self, name) for name in dir(self) if name.startswith("op_")}

    # ---- lifecycle --------------------------------------------------------------------------

    def start(self):
        self.script.connect_osc_input(self.in_port)
        self.script.output(f"mcp bridge {VERSION} listening on OSC port {self.in_port}")

    def close(self):
        self.sock.close()

    def on_osc(self, msg):
        """Never raises: after one uncaught error Bespoke silently stops delivering OSC to the script."""
        try:
            for datagram in self.handle(msg):
                self.sock.sendto(datagram, self.reply_addr)
        except Exception as e:
            try:
                self.script.output(f"mcp bridge send failed: {e}")
            except Exception:
                pass

    def handle(self, text):
        """Reply datagrams for one request text ("/mcp <base64 json>"). Never raises."""
        req_id = None
        try:
            address, _, payload = text.partition(" ")
            if address != ADDRESS:
                return []
            request = json.loads(base64.b64decode(payload.strip()).decode("utf-8"))
            req_id = request.get("id")
            self.leave_script_line()
            op = self.ops.get(request.get("op"))
            if op is None:
                reply = {"id": req_id, "ok": False, "error": f"unknown op '{request.get('op')}'"}
            else:
                reply = {"id": req_id, "ok": True, "result": op(request.get("args") or {})}
        except Exception as e:
            reply = {"id": req_id, "ok": False, "error": f"{type(e).__name__}: {e}"}
        return self.chunks(req_id, reply)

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
        return info

    def grids(self, path):
        return {g["name"]: sparse_grid(g) for g in self.find_module(path).get_grids()}

    # ---- ops (name after "op_" is the request's op) -----------------------------------------

    def op_ping(self, args):
        return {"bridge": VERSION, "tempo": compact(bespoke.get_tempo())}

    def op_reload(self, args):
        # Can't swap the bridge out from inside its own on_osc; schedule it for Bespoke's next poll
        # (schedule_call's delay is in measures).
        namespace = self.namespace
        namespace["_mcp_reload_bridge"] = lambda: reload_bridge(namespace)
        self.script.schedule_call(0, "_mcp_reload_bridge()")
        return {"scheduled": True, "running": VERSION}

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
        created = module.spawn(args["type"], float(args.get("x", 0)), float(args.get("y", 0)), args.get("name") or "")
        return {"path": created.get_path(), "type": created.get_type()}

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
