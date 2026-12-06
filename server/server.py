"""MCP server for Bespoke Synth.

Talks to bridge/bespoke_mcp_bridge.py running inside a Bespoke script module over OSC/UDP on localhost.
On a Bespoke build with the M1 scripting bindings every tool works fully; on the stock release
some tools are limited or unavailable (ping reports which: api "m1" or "m0").
Run with:  uv --directory server run server.py
"""

from __future__ import annotations

from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from bridge_client import BridgeClient, BridgeError

PRIMER = """\
Bespoke Synth is a modular synth. A patch is a canvas of modules joined by patch cables.

Paths: a module's path is its name (e.g. "oscillator", "filter2"); modules inside a prefab or
container are "prefab~oscillator". A control's path is "<module path>~<control name>", e.g.
"oscillator~pw", "transport~tempo". Paths are name-based, so renaming a module changes them.

Reading a patch: dump_patch gives every module with its type, position, connected outputs and
the controls that differ from their defaults (sliders still at their default are left out;
checkboxes and dropdowns are always shown). Numbered families are folded into one list:
"vel#": [...] stands for vel0, vel1, ... Values are readable: option labels for dropdowns,
true/false for checkboxes. Bespoke's own panels (settings, save panel) are left out. Use
get_module or list_controls for everything about one module, including defaults and ranges.

Cables: each module has outputs ("cable sources") numbered from 0, each with a type: audio,
note, pulse, modulator... Audio goes to audio modules, notes to instruments/synths; modulators
(lfo, envelope) and pulse sources target a *control* path such as "filter~biquad~F". One output
can feed several targets: connect() adds a cable (replace=True swaps out the existing ones).

Sound: synths such as "oscillator" make sound only while they receive notes, so feed them from a
note source (notesequencer, keyboarddisplay, a script). Signal chains end at "output" (often via
"gain"). Effects such as filters are not standalone modules: create_module("biquad") makes an
effectchain holding a biquad, whose controls are "<chain>~biquad~F" (cutoff), "~Q", "~type".
A new lfo's low/high start equal to the target's value, so set them to get any movement.

Grids: sequencers keep their pattern in grids, shown in dump_patch as sparse [col, row, value]
cells. In a notesequencer's "notegrid", col is the step, row is the pitch counted up from the
bottom (scale degrees when notemode is "scale", starting at the "octave" control), and value
is the note length as a fraction of the step; each step holds one note, so setting a cell
replaces the step's note. Its "velocitygrid" has one row: velocity 0-1 per step. The step
count is the "length" control; the hidden tone# controls name each step's pitch (list_controls
with include_hidden). Write patterns with set_grid (clear=True to start from empty).

Workflow: ping (tells you the api level), dump_patch to see what exists, list_module_types to
find a type, then create, connect and set controls. list_controls gives each control's type,
range, current display value and, for dropdowns, the option labels; set_control accepts a number
or an option label. Values are in the control's own units (Hz, seconds, 0-1 levels). Changes are
live but not saved: save_patch writes the patch file when the user wants to keep them.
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
    """Re-import bridge/bespoke_mcp_bridge.py inside Bespoke after editing it. Takes effect on Bespoke's next update."""
    return await _call("reload")


@mcp.tool()
async def dump_patch(
    controls: Literal["changed", "all", "none"] = "changed",
    include_hidden: bool = False,
    include_internal: bool = False,
) -> dict:
    """Every module: type, position, connected outputs, controls and grid cells.

    controls="changed" (default) leaves out sliders at their default value; "all" lists every
    control; "none" gives just the modules and cables. include_internal adds Bespoke's own panels.
    """
    return await _call("dump_patch", controls=controls, include_hidden=include_hidden, include_internal=include_internal)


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
async def get_grid(module: str, grid: str | None = None) -> dict:
    """A module's grids (step patterns) as {cols, rows, cells: [[col, row, value], ...]} for the set cells; one grid if named."""
    return await _call("get_grid", path=module, grid=grid)


@mcp.tool()
async def set_grid(module: str, grid: str, cells: list[list[float]], clear: bool = False) -> dict:
    """Set grid cells, each [col, row, value] (value 0 clears a cell). clear=True empties the grid first. Returns the grid."""
    return await _call("set_grid", path=module, grid=grid, cells=cells, clear=clear)


@mcp.tool()
async def save_patch(name: str | None = None) -> dict:
    """Save the patch: over its current file, or as `name` (a bare name goes in Bespoke's savestate folder). Returns the file path."""
    return await _call("save_patch", path=name)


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
