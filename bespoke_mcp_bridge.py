"""Bespoke MCP bridge: runs inside Bespoke, driven by mcp/server over OSC/UDP on localhost.

Loaded by the short stub in bridge_stub.py (installed as scripts/mcp_bridge.py), which re-imports
this module on every run, so edits here take effect when the patch is reopened or run is pressed.
This is a plain module: Bespoke's script instrumentation and identifier rewriting apply only to
the stub, so none of their editing rules apply here.

Protocol: each request is one OSC message, address /mcp, with one string argument holding
base64(JSON {id, op, args}). Bespoke pastes OSC arguments into Python source text, and base64 keeps
that text free of quotes and backslashes. Replies go to 127.0.0.1:9002 as one or more UDP datagrams,
each JSON {id, seq, total, data}, where data is base64 of a slice of the reply JSON
{id, ok, result | error}.

Uses the M1 scripting bindings (Source/ScriptModule_PythonInterface.i in the mcp fork) when present;
the stock release gets the M0 subset.
"""

import __main__
import base64
import importlib
import json
import socket
import sys

import bespoke
import module

VERSION = "5"
IN_PORT = 9001
REPLY_ADDR = ("127.0.0.1", 9002)
CHUNK_BYTES = 30000
ADDRESS = "/mcp"
NEEDS_M1 = "this needs a Bespoke build with the M1 scripting bindings (see mcp/README.md)"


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
        self.script = script  # the ScriptModule running the stub
        self.in_port = in_port
        self.reply_addr = reply_addr
        # the stub's globals: Bespoke runs every script in __main__
        self.namespace = vars(__main__) if namespace is None else namespace
        self._script_index = None
        self.m1 = hasattr(bespoke, "get_control_info")
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.ops = {name[3:]: getattr(self, name) for name in dir(self) if name.startswith("op_")}

    # ---- lifecycle --------------------------------------------------------------------------

    def start(self):
        self.script.connect_osc_input(self.in_port)
        api = "m1" if self.m1 else "m0"
        self.script.output(f"mcp bridge {VERSION} ({api}) listening on OSC port {self.in_port}")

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

    def require_m1(self):
        if not self.m1:
            raise RuntimeError(NEEDS_M1)

    @staticmethod
    def find_module(path):
        found = module.get(path)
        if found is None:
            raise KeyError(f"no module at path '{path}'")
        return found

    def control_paths(self, path, include_hidden):
        if self.m1:
            return list(bespoke.get_controls(path, include_hidden))
        return list(bespoke.get_controls(path))

    def control_value(self, path):
        entry = {"path": path, "value": self.script.get(path)}
        text = self.script.get_text(path)
        if text:
            entry["text"] = text
        return entry

    def control_detail(self, path):
        if not self.m1:
            return self.control_value(path)
        info = dict(bespoke.get_control_info(path))
        if "options" in info:
            # dropdowns and radio buttons report a meaningless 0-1 range; their options are the range
            info.pop("min", None)
            info.pop("max", None)
        return info

    def module_info(self, path, with_controls, include_hidden):
        found = self.find_module(path)
        info = {
            "path": path,
            "name": found.get_name(),
            "x": found.get_position_x(),
            "y": found.get_position_y(),
            "targets": list(found.get_targets()),
        }
        if self.m1:
            info["type"] = found.get_type()
            info["category"] = found.get_category()
            info["outputs"] = [dict(s) for s in found.get_cable_sources()]
        if with_controls:
            info["controls"] = [self.control_value(c) for c in self.control_paths(path, include_hidden)]
        return info

    def outputs(self, source, index):
        if self.m1:
            return [dict(s) for s in source.get_cable_sources() if s["index"] == index]
        return list(source.get_targets())

    # ---- ops (name after "op_" is the request's op) -----------------------------------------

    def op_ping(self, args):
        return {"bridge": VERSION, "api": "m1" if self.m1 else "m0", "tempo": bespoke.get_tempo()}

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
        self.require_m1()
        types = [dict(t) for t in bespoke.get_module_types()]
        if args.get("category"):
            types = [t for t in types if t["category"] == args["category"]]
        return types

    def op_dump_patch(self, args):
        with_controls = args.get("include_controls", True)
        include_hidden = args.get("include_hidden", False)
        modules = [self.module_info(p, with_controls, include_hidden) for p in bespoke.get_modules()]
        return {"tempo": bespoke.get_tempo(), "api": "m1" if self.m1 else "m0", "modules": modules}

    def op_get_module(self, args):
        return self.module_info(args["path"], True, args.get("include_hidden", False))

    def op_list_controls(self, args):
        self.find_module(args["path"])
        return [self.control_detail(c) for c in self.control_paths(args["path"], args.get("include_hidden", False))]

    def op_get_control(self, args):
        return self.control_detail(args["path"])

    def op_set_control(self, args):
        path, value = args["path"], args["value"]
        if not self.m1:
            if isinstance(value, str):
                self.script.set_text(path, value)
            else:
                self.script.set(path, float(value))
            return {"path": path, "requested": value}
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
        x, y = float(args.get("x", 0)), float(args.get("y", 0))
        if self.m1:
            created = module.spawn(args["type"], x, y, args.get("name") or "")
            return {"path": created.get_path(), "type": created.get_type()}
        created = module.create(args["type"], x, y)
        if created is None:
            raise ValueError(f"could not create module of type '{args['type']}'")
        if args.get("name"):
            created.set_name(args["name"])
        return {"path": created.get_name()}

    def op_delete_module(self, args):
        self.find_module(args["path"]).delete()
        return {"deleted": args["path"]}

    def op_rename_module(self, args):
        found = self.find_module(args["path"])
        found.set_name(args["name"])
        return {"path": found.get_path() if self.m1 else found.get_name()}

    def op_move_module(self, args):
        x, y = float(args["x"]), float(args["y"])
        self.find_module(args["path"]).set_position(x, y)
        return {"path": args["path"], "x": x, "y": y}

    def op_connect(self, args):
        source = self.find_module(args["source"])
        index = int(args.get("source_index", 0))
        if self.m1:
            if args.get("replace"):
                source.clear_cables(index)
            source.add_cable(index, args["target"])
        else:
            source.set_target(index, args["target"])
        return {"source": args["source"], "outputs": self.outputs(source, index)}

    def op_disconnect(self, args):
        source = self.find_module(args["source"])
        index = int(args.get("source_index", 0))
        if not self.m1:
            source.set_target(index, "")
            return {
                "source": args["source"],
                "outputs": self.outputs(source, index),
                "note": "the stock scripting API cannot remove cables: the signal stops but the cable stays in the patch",
            }
        if args.get("target"):
            source.remove_cable(index, args["target"])
        else:
            source.clear_cables(index)
        return {"source": args["source"], "outputs": self.outputs(source, index)}

    def op_get_settings(self, args):
        self.require_m1()
        return dict(self.find_module(args["path"]).get_settings())

    def op_transport(self, args):
        return {
            "tempo": bespoke.get_tempo(),
            "measure": bespoke.get_measure(),
            "measure_time": bespoke.get_measure_time(),
            "time_sig_ratio": bespoke.get_time_sig_ratio(),
        }

    def op_set_tempo(self, args):
        bpm = float(args["bpm"])
        if self.m1:
            bespoke.set_control("transport~tempo", bpm)
        else:
            self.script.set("transport~tempo", bpm)
        return {"requested": bpm}
