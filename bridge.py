# Bespoke MCP bridge. Uses the M1 scripting bindings when Bespoke has them, else the stock (M0) API.
#
# Paste or load this file into a Bespoke "script" module and press run. It listens for OSC on
# 127.0.0.1:9001 and replies over UDP to 127.0.0.1:9002, where mcp/server/server.py waits.
#
# Rules for editing, imposed by ScriptModule's line instrumentation and code rewriting:
#  - one statement per line; a statement may continue onto the next line only after a trailing comma
#  - no try/finally, no docstrings or other multi-line strings, indent with spaces only
#  - never write the receiver-prefix words (m-e-dot, t-h-i-s-dot) or the handler names outside the
#    handler definition itself, not even in strings or comments: Bespoke rewrites them textually
#  - every global name starts with _mcp_ (all script modules share one Python namespace)
#  - on_osc must never raise: after one uncaught error Bespoke silently stops delivering OSC

import base64
import json
import socket
import bespoke
import module

_MCP_VERSION = "2"
_MCP_IN_PORT = 9001
_MCP_REPLY_ADDR = ("127.0.0.1", 9002)
_MCP_CHUNK_BYTES = 30000
_MCP_ADDRESS = "/mcp"

_mcp_me = me.me()
# M1 bindings (ScriptModule_PythonInterface.i in the mcp fork) are used when present; the stock release gets M0
_MCP_M1 = hasattr(bespoke, "get_control_info")
_MCP_NEEDS_M1 = "this needs a Bespoke build with the M1 scripting bindings (see mcp/README.md)"

if "_mcp_sock" in globals() and _mcp_sock is not None:
   _mcp_sock.close()
_mcp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def _mcp_require_m1():
   if not _MCP_M1:
      raise RuntimeError(_MCP_NEEDS_M1)


def _mcp_module(path):
   found = module.get(path)
   if found is None:
      raise KeyError("no module at path '%s'" % path)
   return found


def _mcp_control_paths(path, include_hidden):
   if _MCP_M1:
      return list(bespoke.get_controls(path, include_hidden))
   return list(bespoke.get_controls(path))


def _mcp_control_value(path):
   entry = {"path": path, "value": _mcp_me.get(path)}
   text = _mcp_me.get_text(path)
   if text:
      entry["text"] = text
   return entry


def _mcp_control_detail(path):
   if not _MCP_M1:
      return _mcp_control_value(path)
   info = dict(bespoke.get_control_info(path))
   if "options" in info:
      # dropdowns and radio buttons report a meaningless 0-1 range; their options are the range
      info.pop("min", None)
      info.pop("max", None)
   return info


def _mcp_module_info(path, with_controls, include_hidden):
   found = _mcp_module(path)
   info = {"path": path, "name": found.get_name(), "x": found.get_position_x(), "y": found.get_position_y(), "targets": list(found.get_targets())}
   if _MCP_M1:
      info["type"] = found.get_type()
      info["category"] = found.get_category()
      info["outputs"] = [dict(s) for s in found.get_cable_sources()]
   if with_controls:
      info["controls"] = [_mcp_control_value(c) for c in _mcp_control_paths(path, include_hidden)]
   return info


def _mcp_outputs(source, index):
   if _MCP_M1:
      return [dict(s) for s in source.get_cable_sources() if s["index"] == index]
   return list(source.get_targets())


def _mcp_op_ping(args):
   return {"bridge": _MCP_VERSION, "api": "m1" if _MCP_M1 else "m0", "tempo": bespoke.get_tempo()}


def _mcp_op_get_modules(args):
   return list(bespoke.get_modules())


def _mcp_op_list_module_types(args):
   _mcp_require_m1()
   types = [dict(t) for t in bespoke.get_module_types()]
   if args.get("category"):
      types = [t for t in types if t["category"] == args["category"]]
   return types


def _mcp_op_dump_patch(args):
   with_controls = args.get("include_controls", True)
   include_hidden = args.get("include_hidden", False)
   modules = [_mcp_module_info(p, with_controls, include_hidden) for p in bespoke.get_modules()]
   return {"tempo": bespoke.get_tempo(), "api": "m1" if _MCP_M1 else "m0", "modules": modules}


def _mcp_op_get_module(args):
   return _mcp_module_info(args["path"], True, args.get("include_hidden", False))


def _mcp_op_list_controls(args):
   _mcp_module(args["path"])
   return [_mcp_control_detail(c) for c in _mcp_control_paths(args["path"], args.get("include_hidden", False))]


def _mcp_op_get_control(args):
   return _mcp_control_detail(args["path"])


def _mcp_op_set_control(args):
   path = args["path"]
   value = args["value"]
   if not _MCP_M1:
      if isinstance(value, str):
         _mcp_me.set_text(path, value)
      else:
         _mcp_me.set(path, float(value))
      return {"path": path, "requested": value}
   kind = bespoke.get_control_info(path)["type"]
   if isinstance(value, str) and kind in ("dropdown", "radio"):
      bespoke.set_control_label(path, value)
   elif isinstance(value, str) and kind == "text":
      _mcp_me.set_text(path, value)
   elif isinstance(value, str):
      raise ValueError("%s is a %s control; give it a number" % (path, kind))
   else:
      bespoke.set_control(path, float(value))
   return _mcp_control_detail(path)


def _mcp_op_create_module(args):
   x = float(args.get("x", 0))
   y = float(args.get("y", 0))
   if _MCP_M1:
      created = module.spawn(args["type"], x, y, args.get("name") or "")
      return {"path": created.get_path(), "type": created.get_type()}
   created = module.create(args["type"], x, y)
   if created is None:
      raise ValueError("could not create module of type '%s'" % args["type"])
   if args.get("name"):
      created.set_name(args["name"])
   return {"path": created.get_name()}


def _mcp_op_delete_module(args):
   _mcp_module(args["path"]).delete()
   return {"deleted": args["path"]}


def _mcp_op_rename_module(args):
   found = _mcp_module(args["path"])
   found.set_name(args["name"])
   return {"path": found.get_path() if _MCP_M1 else found.get_name()}


def _mcp_op_move_module(args):
   _mcp_module(args["path"]).set_position(float(args["x"]), float(args["y"]))
   return {"path": args["path"], "x": float(args["x"]), "y": float(args["y"])}


def _mcp_op_connect(args):
   source = _mcp_module(args["source"])
   index = int(args.get("source_index", 0))
   if _MCP_M1:
      if args.get("replace"):
         source.clear_cables(index)
      source.add_cable(index, args["target"])
   else:
      source.set_target(index, args["target"])
   return {"source": args["source"], "outputs": _mcp_outputs(source, index)}


def _mcp_op_disconnect(args):
   source = _mcp_module(args["source"])
   index = int(args.get("source_index", 0))
   if _MCP_M1 and args.get("target"):
      source.remove_cable(index, args["target"])
   elif _MCP_M1:
      source.clear_cables(index)
   else:
      source.set_target(index, "")
      return {"source": args["source"], "outputs": _mcp_outputs(source, index), "note": "the stock scripting API cannot remove cables: the signal stops but the cable stays in the patch"}
   return {"source": args["source"], "outputs": _mcp_outputs(source, index)}


def _mcp_op_get_settings(args):
   _mcp_require_m1()
   return dict(_mcp_module(args["path"]).get_settings())


def _mcp_op_transport(args):
   return {"tempo": bespoke.get_tempo(), "measure": bespoke.get_measure(), "measure_time": bespoke.get_measure_time(), "time_sig_ratio": bespoke.get_time_sig_ratio()}


def _mcp_op_set_tempo(args):
   if _MCP_M1:
      bespoke.set_control("transport~tempo", float(args["bpm"]))
   else:
      _mcp_me.set("transport~tempo", float(args["bpm"]))
   return {"requested": float(args["bpm"])}


_MCP_OPS = {"ping": _mcp_op_ping,
   "get_modules": _mcp_op_get_modules,
   "list_module_types": _mcp_op_list_module_types,
   "get_settings": _mcp_op_get_settings,
   "dump_patch": _mcp_op_dump_patch,
   "get_module": _mcp_op_get_module,
   "list_controls": _mcp_op_list_controls,
   "get_control": _mcp_op_get_control,
   "set_control": _mcp_op_set_control,
   "create_module": _mcp_op_create_module,
   "delete_module": _mcp_op_delete_module,
   "rename_module": _mcp_op_rename_module,
   "move_module": _mcp_op_move_module,
   "connect": _mcp_op_connect,
   "disconnect": _mcp_op_disconnect,
   "transport": _mcp_op_transport,
   "set_tempo": _mcp_op_set_tempo,
}


# Returns the reply datagrams for one request text ("/mcp <base64 json>"). Never raises.
def _mcp_handle(text):
   req_id = None
   try:
      address, _, payload = text.partition(" ")
      if address != _MCP_ADDRESS:
         return []
      request = json.loads(base64.b64decode(payload.strip()).decode("utf-8"))
      req_id = request.get("id")
      op = _MCP_OPS.get(request.get("op"))
      if op is None:
         reply = {"id": req_id, "ok": False, "error": "unknown op '%s'" % request.get("op")}
      else:
         reply = {"id": req_id, "ok": True, "result": op(request.get("args") or {})}
   except Exception as e:
      reply = {"id": req_id, "ok": False, "error": "%s: %s" % (type(e).__name__, e)}
   return _mcp_chunks(req_id, reply)


def _mcp_chunks(req_id, reply):
   try:
      body = json.dumps(reply, default=str).encode("utf-8")
   except Exception as e:
      body = json.dumps({"id": req_id, "ok": False, "error": "unserializable result: %s" % e}).encode("utf-8")
   pieces = [body[i:i + _MCP_CHUNK_BYTES] for i in range(0, len(body), _MCP_CHUNK_BYTES)] or [b""]
   total = len(pieces)
   return [json.dumps({"id": req_id, "seq": n, "total": total, "data": base64.b64encode(p).decode("ascii")}).encode("utf-8") for n, p in enumerate(pieces)]


def on_osc(msg):
   try:
      for datagram in _mcp_handle(msg):
         _mcp_sock.sendto(datagram, _MCP_REPLY_ADDR)
   except Exception as e:
      _mcp_me.output("mcp bridge send failed: %s" % e)


_mcp_me.connect_osc_input(_MCP_IN_PORT)
_mcp_me.output("mcp bridge %s listening on OSC port %d" % (_MCP_VERSION, _MCP_IN_PORT))
