# Bespoke MCP bridge loader. install_bridge.py fills in _MCP_DIR (this folder) and installs it as
# scripts/mcp_bridge.py. Load it into a script module and press run; saved in a patch, it runs
# whenever the patch opens. The bridge itself is bespoke_mcp_bridge.py in _MCP_DIR, re-imported
# on every run, so updating it needs no change to this script or to saved patches.
#
# Bespoke instruments and rewrites this text before running it: keep one statement per line,
# indent with spaces, and leave the handler definition below as it is.

import sys
import importlib

_MCP_DIR = r"__MCP_DIR__"
if _MCP_DIR not in sys.path:
   sys.path.insert(0, _MCP_DIR)

import bespoke_mcp_bridge
importlib.reload(bespoke_mcp_bridge)

if "_mcp_bridge" in globals() and _mcp_bridge is not None:
   _mcp_bridge.close()
_mcp_bridge = bespoke_mcp_bridge.Bridge(me.me())
_mcp_bridge.start()


def on_osc(msg):
   _mcp_bridge.on_osc(msg)
