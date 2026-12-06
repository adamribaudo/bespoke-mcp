"""MCP server for Bespoke Synth.

Talks to mcp/bridge.py running inside a Bespoke script module over OSC/UDP on localhost.
On a Bespoke build with the M1 scripting bindings every tool works fully; on the stock release
some tools are limited or unavailable (ping reports which: api "m1" or "m0").
Run with:  uv --directory mcp/server run server.py
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from bridge_client import BridgeClient, BridgeError

PRIMER = """\
Bespoke Synth is a modular synth. A patch is a canvas of modules joined by patch cables.

Paths: a module's path is its name (e.g. "oscillator", "filter2"); modules inside a prefab or
container are "prefab~oscillator". A control's path is "<module path>~<control name>", e.g.
"oscillator~pw", "transport~tempo". Paths are name-based, so renaming a module changes them.

Cables: each module has outputs ("cable sources") numbered from 0, each with a type: audio,
note, pulse, modulator... Audio goes to audio modules, notes to instruments/synths; modulators
(lfo, envelope) and pulse sources target a *control* path such as "filter~biquad~F". One output
can feed several targets: connect() adds a cable (replace=True swaps out the existing ones).

Sound: synths such as "oscillator" make sound only while they receive notes, so feed them from a
note source (notesequencer, keyboarddisplay, a script). Signal chains end at "output" (often via
"gain"). Effects such as filters are not standalone modules: create_module("biquad") makes an
effectchain holding a biquad, whose controls are "<chain>~biquad~F" (cutoff), "~Q", "~type".
A new lfo's low/high start equal to the target's value, so set them to get any movement.

Workflow: ping (tells you the api level), dump_patch to see what exists, list_module_types to
find a type, then create, connect and set controls. list_controls gives each control's type,
range, current display value and, for dropdowns, the option labels; set_control accepts a number
or an option label. Values are in the control's own units (Hz, seconds, 0-1 levels).
"""

mcp = MCPServer("bespoke", instructions=PRIMER)
bridge = BridgeClient()


async def _call(op: str, **args: Any) -> Any:
    try:
        return await bridge.call(op, {k: v for k, v in args.items() if v is not None})
    except BridgeError as e:
        # Anticipated failures: ToolError passes the message through to the model.
        raise ToolError(str(e)) from e


@mcp.tool()
async def ping() -> dict:
    """Check that Bespoke and the bridge script are reachable; reports the api level (m1 = full, m0 = stock release)."""
    return await _call("ping")


@mcp.tool()
async def reload_bridge() -> dict:
    """Re-import mcp/bespoke_mcp_bridge.py inside Bespoke after editing it. Takes effect on Bespoke's next update."""
    return await _call("reload")


@mcp.tool()
async def dump_patch(include_controls: bool = True, include_hidden: bool = False) -> dict:
    """Every module with its type, position, outputs (typed cables) and control values."""
    return await _call("dump_patch", include_controls=include_controls, include_hidden=include_hidden)


@mcp.tool()
async def list_modules() -> list:
    """Paths of all modules in the patch."""
    return await _call("get_modules")


@mcp.tool()
async def list_module_types(category: str | None = None) -> list:
    """Module types that create_module accepts. Categories: note, synth, audio, instrument, processor, modulator, pulse, other."""
    return await _call("list_module_types", category=category)


@mcp.tool()
async def get_module(path: str, include_hidden: bool = False) -> dict:
    """One module's type, position, outputs and controls."""
    return await _call("get_module", path=path, include_hidden=include_hidden)


@mcp.tool()
async def list_controls(module: str, include_hidden: bool = False) -> list:
    """A module's controls with type, value, range, display text and dropdown options."""
    return await _call("list_controls", path=module, include_hidden=include_hidden)


@mcp.tool()
async def get_control(path: str) -> dict:
    """One control's type, value, range, display text and options, e.g. "filter~biquad~F"."""
    return await _call("get_control", path=path)


@mcp.tool()
async def set_control(path: str, value: float | str) -> dict:
    """Set a control: a number, or a dropdown/radio option label, or text for a text field. Returns the resulting state."""
    return await _call("set_control", path=path, value=value)


@mcp.tool()
async def create_module(type: str, x: float, y: float, name: str | None = None) -> dict:
    """Create a module (or an effect, inside an effectchain) at canvas x, y. Returns its path."""
    return await _call("create_module", type=type, x=x, y=y, name=name)


@mcp.tool()
async def delete_module(path: str) -> dict:
    """Delete a module."""
    return await _call("delete_module", path=path)


@mcp.tool()
async def rename_module(path: str, name: str) -> dict:
    """Rename a module. Returns the new path; old paths to it and its controls stop working."""
    return await _call("rename_module", path=path, name=name)


@mcp.tool()
async def move_module(path: str, x: float, y: float) -> dict:
    """Move a module on the canvas."""
    return await _call("move_module", path=path, x=x, y=y)


@mcp.tool()
async def connect(source: str, target: str, source_index: int = 0, replace: bool = False) -> dict:
    """Cable output `source_index` of `source` to a module or control path. Adds to existing cables unless replace=True."""
    return await _call("connect", source=source, target=target, source_index=source_index, replace=replace)


@mcp.tool()
async def disconnect(source: str, source_index: int = 0, target: str | None = None) -> dict:
    """Remove the cable from output `source_index` of `source` to `target`, or all its cables if no target is given."""
    return await _call("disconnect", source=source, source_index=source_index, target=target)


@mcp.tool()
async def get_settings(module: str) -> dict:
    """A module's settings (its settings menu, e.g. voice limits), read-only."""
    return await _call("get_settings", path=module)


@mcp.tool()
async def transport() -> dict:
    """Tempo, current measure and time signature."""
    return await _call("transport")


@mcp.tool()
async def set_tempo(bpm: float) -> dict:
    """Set the global tempo in BPM."""
    return await _call("set_tempo", bpm=bpm)


@mcp.prompt()
def bespoke_primer() -> str:
    """A short introduction to Bespoke patches, paths and cables."""
    return PRIMER


if __name__ == "__main__":
    mcp.run()
