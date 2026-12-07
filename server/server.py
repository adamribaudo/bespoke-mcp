"""MCP server for Bespoke Synth.

Talks to bridge/bespoke_mcp_bridge.py running inside a Bespoke script module over OSC/UDP on localhost.
Needs Bespoke built from the scripting-api branch of adamribaudo/BespokeSynth (see the README).
Run with:  uv --directory server run server.py
"""

from __future__ import annotations

import asyncio
import math
import os
import time
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from audio import Snapshot, analyze, output_signals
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
In "chromatic" notemode a row is a semitone: pitch = row + 12 * octave. A notecanvas or
notelooper records what it's fed (notelooper: while "write" is on); dump_patch shows its "notes"
as [start, length, pitch, velocity], start and length in measures, plus the loop's "measures".
To turn recorded notes into a notesequencer pattern, pick a step interval that fits the starts,
use chromatic mode and set one cell per step (a step holds one note, so chords keep only one).

Plugins: VST/VST3/AU plugins that Bespoke has scanned are hosted in plugin modules.
list_plugins finds them; create_module accepts a plugin's name and makes a module named after
it, which takes audio in and sends audio out like an effect (or plays notes, for instruments).
A plugin loads a moment after the module appears. Its parameters are not ordinary controls:
read them with get_plugin_parameters (each has a 0-1 value, the plugin's display text such as
"250 ms", and either its "options" or its "range" as display text) and set them with
set_plugin_parameter, by name. Prefer text to raw values: the 0-1 scale is rarely linear, and
text such as "250 ms", "1.5 s", "-6 dB" or an option label lands exactly where the plugin shows
it. Many plugins don't flag choice parameters (modes, note values) as stepped; their "options"
list what they show. Some plugins only report the text of a parameter's current setting
(marked text_follows_setting): those have no range or options and are set by 0-1 value,
checking the text each set returns; notes on that plugin, if you have them, may list values. A plugin's names for things can differ from its own UI, so set what
get_plugin_parameters lists. To modulate a parameter, cable to "<module>~<control>" using its
"control" name. dump_patch shows a plugin's name and the parameters changed from defaults.

Hearing: you can't listen, but you can measure. dump_patch gives every audio output's "signal"
(peak dBFS over ~0.2 s, "silent" or "not running"), so following the path shows where sound
stops; a sequence can read "silent" between notes, so confirm with a 1-2 s probe_audio.
probe_audio measures one output: levels, clipping, dominant frequency and octave bands. After a
change, probe the output it should affect and say what you measured.

MIDI: each MIDI device has a midicontroller module (create_module("midicontroller"), then
set_midi_device; setting its "controller" dropdown doesn't connect). Map its knobs, faders, buttons and keys to
controls with map_midi, never connect(): a cable from a midicontroller output only becomes a
mapping when a person drags it. midi_status lists each device's mappings and what was just
moved, so the user can map by touch: they move the control, you call map_midi without naming
it. After mapping, have them move it and check the target control's value with get_control.

Workflow: ping (checks Bespoke is reachable), dump_patch to see what exists, list_module_types to
find a type, then create, connect and set controls. list_controls gives each control's type,
range, current display value and, for dropdowns, the option labels; set_control accepts a number
or an option label. Values are in the control's own units (Hz, seconds, 0-1 levels). Changes are
live but not saved: save_patch writes the patch file when the user wants to keep them.
"""

TEXT_SETTLE = 0.15  # seconds for a plugin whose text follows its setting to show a new value
AUDIO_HISTORY_SECONDS = 0.1  # how much audio each output keeps (Bespoke's VIZ_BUFFER_SECONDS)
AUDIO_READ_GAP = AUDIO_HISTORY_SECONDS  # wait between reads, so they follow on from each other
MAX_PROBE_READS = 50
MIDI_POLL = 0.25  # seconds between looks at a controller's input while waiting for a move
PLUGIN_LOAD_WAIT = float(os.environ.get("BESPOKE_MCP_PLUGIN_WAIT", "10"))  # seconds to wait for a plugin to load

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
    """Check that Bespoke and the bridge script are reachable; reports the bridge version and tempo."""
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

    Each audio output has a "signal": its peak level in dBFS over the last ~0.2 s, "silent", or
    "not running" (the module isn't being processed; its cable shows leftover audio). Follow the
    signal path to see where sound stops. ~0.2 s can fall between a sequence's notes, so before
    calling a sequenced or drum output silent, probe_audio it for 1-2 s.
    """
    dump = await _call("dump_patch", controls=controls, include_hidden=include_hidden, include_internal=include_internal)
    first = await _call("audio_levels")
    await asyncio.sleep(AUDIO_READ_GAP)
    signals = output_signals(first, await _call("audio_levels"))
    for module in dump["modules"]:
        for output in module.get("outputs", []):
            if output["type"] == "audio" and (module["path"], output["index"]) in signals:
                output["signal"] = signals[(module["path"], output["index"])]
    return dump


@mcp.tool()
async def probe_audio(module: str, output: int = 0, duration: float = 0.5) -> dict:
    """Measure what one audio output (cable source) is sending, over the last `duration` seconds.

    signal: "sound", "silent" or "not running" (leftover audio from a module that isn't being
    processed). Most modules produce nothing while their output isn't cabled anywhere, so an
    unconnected output reads "silent". For sound, per channel: peak_db and rms_db in dBFS (0 = full scale), plus
    clipping (peak at full scale) and dc_offset when present. For the mono mix: dominant_hz
    (loudest frequency, within a few Hz), centroid_hz (brightness) and bands_db (level per octave
    band, labelled by centre: "31" ... "16k"; together they add up to the mix's RMS; null below
    -100 dBFS).

    The output is read every 0.1 s (its history holds ~0.1 s), so a duration of 1-2 s catches
    notes and drum hits that a short one misses. To check a cable, probe its source module.
    """
    reads = max(2, min(MAX_PROBE_READS, math.ceil(duration / AUDIO_HISTORY_SECONDS)))
    snapshots = []
    for i in range(reads):
        if i:
            await asyncio.sleep(AUDIO_READ_GAP)
        snapshots.append(Snapshot.decode(await _call("audio_buffer", path=module, output=output)))
    return {"module": module, "output": output, **analyze(snapshots)}


MidiType = Literal["cc", "note", "program", "pitchbend"]


@mcp.tool()
async def midi_status(controller: str | None = None, seconds: float = 5) -> list:
    """Each midicontroller module (one per MIDI device): its device, layout, every mapping, and
    the messages it received in the last `seconds` (newest first, with seconds_ago).

    A mapping ties a message (type "cc", "note", "program" or "pitchbend", its control number,
    channel "any" or 1-16, page) to the control path it drives; one message can drive several.
    """
    return await _call("midi_status", path=controller, seconds=seconds)


async def _only_controller(controller: str | None) -> str:
    if controller:
        return controller
    paths = [c["path"] for c in await _call("midi_status", seconds=0)]
    if len(paths) == 1:
        return paths[0]
    if not paths:
        raise ToolError("the patch has no midicontroller: create_module('midicontroller'), then set_midi_device")
    raise ToolError(f"several midicontrollers ({', '.join(paths)}): say which with controller=")


@mcp.tool()
async def set_midi_device(device: str, controller: str | None = None) -> dict:
    """Connect a midicontroller module to a MIDI input device, by the name its "controller"
    dropdown shows (e.g. "nanoKONTROL2"); an unknown name lists the devices. Use this rather than
    set_control on the dropdown, which doesn't connect. Mappings work only once a device is set."""
    controller = await _only_controller(controller)
    return await _call("set_midi_device", path=controller, device=device)


@mcp.tool()
async def map_midi(
    target: str,
    controller: str | None = None,
    type: MidiType | None = None,
    control: int | None = None,
    channel: int = -1,
    page: int = 0,
    control_type: Literal["default", "slider", "setvalue", "toggle", "direct", "setvalueonrelease"] = "default",
    value: float | None = None,
    learn_seconds: float = 30,
    wait: float = 15,
) -> dict:
    """Map a MIDI control (knob, fader, button, key, pitch bend) to a control path such as
    "oscillator~vol". Use this, not connect(): a cable from a midicontroller output only becomes a
    mapping when a person drags it.

    Say which control either way:
    - By message: type and control number (cc 17; note 60), plus controller when the patch has
      several midicontrollers. Notes on a device, if you have them, give each label's message.
    - By touch (no type/control): the control the user most recently moved on any controller in
      the last learn_seconds; if none moved, waits up to `wait` seconds for one. Ask the user to
      move the control before calling. The reply names what was learned and anything else that
      moved, so you can check it was the right one.

    channel -1 matches any. control_type "default" takes the device layout's behaviour (usually
    slider: the control follows the knob); "setvalue" sets `value` on press, "toggle" flips a
    checkbox. One message can drive several targets: the reply lists the others.
    """
    learned = None
    also_moved: list = []
    if type is None and control is None:
        learned, also_moved = await _learn_midi(controller, learn_seconds, wait)
        controller, type, control = learned["controller"], learned["type"], learned.get("control")
    elif type is None or (control is None and type != "pitchbend"):
        raise ToolError("give both type and control (e.g. type='cc', control=17), or neither to map the control the user moves")
    else:
        controller = await _only_controller(controller)
    result = await _call("map_midi", path=controller, target=target, type=type, control=control, channel=channel,
                         page=page, control_type=control_type, value=value)
    if learned:
        result["learned"] = learned
        if also_moved:
            result["also_moved"] = also_moved
    return result


async def _learn_midi(controller: str | None, learn_seconds: float, wait: float) -> tuple[dict, list]:
    """The most recently moved control, looking back learn_seconds, then waiting up to `wait`."""
    start = time.monotonic()
    while True:
        waited = time.monotonic() - start
        status = await _call("midi_status", path=controller, seconds=learn_seconds + waited)
        moved = sorted(
            ({"controller": c["path"], "device": c["device"], **entry} for c in status for entry in c["recent_input"]),
            key=lambda m: m["seconds_ago"],
        )
        if moved:
            first = moved[0]
            same = lambda m: (m["controller"], m["type"], m.get("control")) == (first["controller"], first["type"], first.get("control"))
            others = [{k: v for k, v in m.items() if k != "value"} for m in moved[1:] if not same(m)]
            return first, others[:5]
        if waited >= wait:
            where = controller or ", ".join(c["path"] for c in status) or "no midicontroller"
            raise ToolError(f"nothing moved on {where} in the last {learn_seconds:g} s or the {wait:g} s I waited; "
                            "check midi_status shows the device (set_midi_device), then have the user move the control and try again")
        await asyncio.sleep(MIDI_POLL)


@mcp.tool()
async def unmap_midi(type: MidiType, control: int | None = None, controller: str | None = None, channel: int = -1, page: int = 0) -> dict:
    """Remove the mapping for one MIDI message (as midi_status lists it) on a midicontroller."""
    controller = await _only_controller(controller)
    return await _call("unmap_midi", path=controller, type=type, control=control, channel=channel, page=page)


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
    """Create a module at canvas x, y: a module type, an effect (made inside an effectchain) or a plugin name from list_plugins. Returns its path."""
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
async def list_plugins(query: str | None = None) -> list:
    """Plugins Bespoke has scanned (name, format, manufacturer, category, instrument). query filters by name, maker or category."""
    return await _call("list_plugins", query=query)


@mcp.tool()
async def get_plugin_parameters(module: str, query: str | None = None) -> dict:
    """A plugin module's parameters: name, display text, 0-1 value, control name, and what it can be set to: "options" (labels) or "range" (display text at 0 and 1).

    Waits for the plugin to finish loading. query filters parameters by a name substring; with more
    than 64 parameters, only declared options are listed, so filter to see the rest.
    """
    deadline = time.monotonic() + PLUGIN_LOAD_WAIT
    while True:
        result = await _call("get_plugin_parameters", path=module, query=query)
        if result.get("state") != "loading" or time.monotonic() > deadline:
            return result
        await asyncio.sleep(0.25)


@mcp.tool()
async def set_plugin_parameter(module: str, parameter: str | int, value: float | None = None, text: str | None = None) -> dict:
    """Set a plugin parameter, found by name, control name or index.

    text is what the plugin should display: an option label ("Gemini") or a number with or without
    its unit ("250 ms", "1.5 s", "-6"); ms/s and Hz/kHz convert. value sets the raw 0-1 value
    (clamped). Returns the parameter as the plugin now displays it; an impossible text fails
    with the parameter's options or range. Parameters marked text_follows_setting can't be set by
    text: set a value and check the text it returns.
    """
    result = await _call("set_plugin_parameter", path=module, parameter=parameter, value=value, text=text)
    if isinstance(result, dict) and result.get("text_follows_setting"):
        # The plugin shows the new value's text a moment later: read it then
        await asyncio.sleep(TEXT_SETTLE)
        fresh = await _call("get_plugin_parameters", path=module, query=result["name"])
        for entry in fresh.get("parameters", []):
            if entry["index"] == result["index"]:
                result["text"] = entry["text"]
    return result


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
