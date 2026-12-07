# Bespoke scripting API additions

bespoke-mcp drives a running Bespoke patch from outside: it lists modules, patches cables, sets
controls and edits sequencer patterns, all through a bridge script in a `script` module. The
script module is Bespoke's only in-process API, and it was built for scripts that play notes and
tweak a few known controls, not for a tool that has to discover and edit an arbitrary patch.

This page lists what the bridge needed that stock Bespoke's scripting API doesn't offer, and the
additions that provide it. They live on the
[`scripting-api` branch of adamribaudo/BespokeSynth](https://github.com/adamribaudo/BespokeSynth/tree/scripting-api),
written to be proposed upstream: seven files, almost all of it in
`Source/ScriptModule_PythonInterface.i` (+666 / −11 lines in all). Existing calls keep their behaviour.

## Summary

| Area | Stock Bespoke | Added |
|---|---|---|
| [Controls](#controls) | Visible controls only; values as bare floats; no type, range, labels or defaults; `me.set` is queued | `get_controls(include_hidden)`, `get_control_info`, `set_control`, `set_control_label` |
| [Modules](#modules) | No list of module types; `module.create` can't make effects; no way to ask a module its type or full path | `get_module_types`, `module.spawn`, `get_path`, `get_type`, `get_category`, `get_settings` |
| [Cables](#cables) | Targets flattened across outputs; one cable per output; a cable can't be removed, and a mistyped target silently cuts the signal | `get_cable_sources`, `add_cable`, `remove_cable`, `clear_cables` |
| [Grids](#grids) | Step calls for four sequencer types; a notecanvas can be written but not read | `get_grids`, `set_grid_cell` for any module; `get_canvas_notes` |
| [Saving](#saving) | None | `save_patch` |
| [Plugins](#plugins) | Can't load a plugin, list installed ones, or see a plugin's parameters | `get_plugins`, plugin names in `module.spawn`, `get_plugin_info`, `get_plugin_parameters`, `plugin_text_for_value` |
| [Audio](#audio) | No access to audio | `get_audio_buffer` |
| [MIDI mappings](#midi-mappings) | Can add a mapping but not list or remove one; a scripted cable maps nothing; can't choose the device | `get_connections`, `remove_connection`, `get_recent_input`, `get_devices`, `get_device`, `set_device` on midicontrollers |
| [Fix: modules with a second base](#fix-modules-with-a-second-base) | Importing `midicontroller`, `sampleplayer`, `drumplayer`, `vstplugin` or `beats` corrupts calls on those modules | `py::multiple_inheritance()` on their bindings |

On the test patch below, these took `dump_patch` (the bridge's view of the whole patch) from about
2,700 tokens, without the sequencer pattern, to about 530 tokens, with it.

## Controls

**Stock:**

- `bespoke.get_controls(path)` lists only the controls currently showing. A module's hidden
  controls, such as a note sequencer's per-step `tone0`…`tone31` (the note name of each step),
  can't be listed.
- `me.get(path)` returns a float and nothing else. There is no way to learn a control's type, its
  range, its displayed text, or a dropdown's option labels: a script sees `osc = 2.0`, not `saw`,
  and can't find out which number means `saw`.
- Nothing reports a control's default, so a tool can't tell which controls someone changed.
- `me.set(path, value)` doesn't set the value. It queues it in a 50-slot buffer that is applied
  when the script module next processes, so reading the control straight after returns the old
  value. When all 50 slots are pending, further values are dropped silently.

**Added (`bespoke` module):**

- `get_controls(path, include_hidden=False)`: the existing call, with an opt-in for hidden controls.
- `get_control_info(path)` → `{path, type, value, min, max, display, showing}`, plus `options`
  (label and value of each entry) for dropdowns and radio buttons, `text` for text fields and
  `default` for sliders. Types: `float`, `int`, `checkbox`, `dropdown`, `radio`, `text`,
  `button`, `other`.
- `set_control(path, value)`: sets the value now and returns the resulting value.
- `set_control_label(path, label)`: selects a dropdown or radio entry by its label. An unknown
  label raises `ValueError` listing the valid ones.

**What it enables:** the model sets `oscillator~osc` to `"saw"` instead of guessing an index, sees
ranges and units before choosing a value, and reads back what it just set. Defaults are what let
`dump_patch` show only the controls that differ from a fresh module.

## Modules

**Stock:**

- There is no list of module types, so a caller has to know Bespoke's internal type names.
- `module.create(type, x, y)` builds the spawn request with only the type name. Effects
  (`biquad`, `delay`, `distortion`, ...) exist only inside an `effectchain` and are spawned
  differently, so `module.create("biquad", ...)` returns `None`. A script can work around it by
  creating an effectchain, setting its `effect` dropdown and pressing its spawn button, but
  pressing a button through `me.set` has no effect.
- A module object reports its name but not its type, its category, or its full path inside
  prefabs.

**Added:**

- `bespoke.get_module_types()` → `[{name, category, effect, experimental}]`, every type the spawn
  menu offers.
- `module.spawn(type, x, y, name="")`: spawns any type exactly as the spawn menu would (effects
  inside a new effectchain), with an optional name. Unknown types raise `ValueError`.
- On module objects: `get_path()`, `get_type()`, `get_category()`, and `get_settings()` (the
  module's settings-menu values as saved in the patch, read-only).

**What it enables:** `create_module("biquad")` works, the model picks types from a real list,
and every module in a dump carries its type.

## Cables

**Stock:**

- `get_targets()` returns every target of every output in one flat list, without saying which
  output each came from or what kind of signal it carries (audio, note, pulse, modulator...).
- `set_target(index, path)` replaces the output's first cable. Several outputs in Bespoke
  (modulators, note and audio outputs) can feed several targets at once; a script can't add a
  second cable.
- There is no way to remove a cable. `set_target(index, "")` and a mistyped path both end in
  `PatchCableSource::SetTarget(nullptr)`, which clears the receivers but keeps the cable: the
  signal stops, the cable stays in the patch, and the script gets no error.
- Nothing checks that a target can receive that kind of signal.

**Added (on module objects):**

- `get_cable_sources()` → one entry per output: `{index, type, targets}`.
- `add_cable(index, target)`: adds a cable, or replaces the cable on outputs that only allow
  one. Raises if the target doesn't exist or can't receive that cable type.
- `remove_cable(index, target)` and `clear_cables(index)`.
- Supporting change: `PatchCableSource::GetAllowMultipleTargets()`.

**What it enables:** `connect` and `disconnect` that do what they say, fan-out (one LFO
modulating several controls), and a dump where every cable says what it carries.

## Grids

**Stock:** the `notesequencer`, `drumsequencer`, `basslinesequencer` and `grid` modules each
have their own step calls. Many other modules keep state in grids, though, among them the
pulse sequencer, chorder, polyrhythms and the note sequencer's velocity row, and there is no
general way to read or write those, or to read a whole pattern at once.

**Added (on module objects):**

- `get_grids()` → `[{name, cols, rows, values}]` for every grid on the module.
- `set_grid_cell(name, col, row, value)`, which notifies the module the same way a click does.
- `get_canvas_notes()` → `{measures, notes: [{start, end, pitch, velocity}]}` for a `notecanvas`
  or `notelooper`, which keep their notes on a piano-roll canvas rather than a grid. Stock
  scripts can add notes to a notecanvas but can't read any back.

**What it enables:** the dump includes each sequencer's pattern as a short list of set cells,
and the model can write patterns through one tool for any grid-based module. A phrase recorded
into a notelooper shows in the dump too, so it can be copied into a step sequencer or edited.

## Saving

**Stock:** no call. Changes made through the API are lost unless someone saves by hand.

**Added:** `bespoke.save_patch(path="")` saves over the current file, or to a path (a bare name
goes in the savestate folder). The save is queued and written on the next update, the same way
the menu saves. Supporting change: `ModularSynth::SaveState(file, autosave)` and
`IsCurrentSaveStateATemplate()` move from private to public.

## Plugins

VST, VST3 and AU plugins are how most people get effects and instruments beyond Bespoke's own,
so a tool building patches has to be able to use them.

**Stock:**

- Plugins aren't module types. The spawn menu lists them from Bespoke's plugin scan, but
  `module.create` and `get_module_types` only know module types, and there is no call that
  lists the scanned plugins.
- Which plugin a `plugin` module hosts is a saved setting (`pluginId`), not a control, so a
  script can't load one into a module either.
- A plugin's parameters only become controls once someone picks them from the module's
  "show parameter" list or moves them in the plugin's own window. Until then a script can't see
  their names, values or display text. The `vstplugin` script module offers MIDI messages only.

**Added:**

- `bespoke.get_plugins()` → `[{name, format, manufacturer, category, version, instrument, id}]`.
- `module.spawn()` also accepts a plugin's name or id, and spawns it the way the menu does.
- On plugin modules: `get_plugin_info()` (load state, since plugins load asynchronously, plus
  name, format and parameter count), `get_plugin_parameters()` (each parameter's name, 0-1 value,
  the plugin's display text and units, default, steps or option labels, and the name of its
  slider) and `plugin_text_for_value(index, value)`, what the plugin would display at a 0-1
  value.
- Supporting change: `VSTPlugin::IsPluginLoading()` and `GetParameterControlName()`.

Setting a parameter needs no new call: asking for its slider by name creates it, so the existing
`set_control("<module>~<control>", value)` works, and so do modulation cables to it.

Why text for a value, and not the reverse: plugins implement their own text parsing
(`getValueForText`) unevenly. ValhallaFreqEcho returned `250` for `"250 ms"`, which clamped to
the maximum, and VST3 plugins don't update their current display text until they process
audio. Every plugin can render text for a value, though, so the bridge finds the value for a
text by probing: matching option labels, or bisecting on the displayed number. This also turns
up the named choices of parameters that plugins don't declare as stepped.

**What it enables:** "add ValhallaFreqEcho after the filter and set the delay to 250 ms" works
end to end, and the dump shows each plugin and which of its parameters were changed.

## Audio

**Stock:** a script can't see audio at all. It can change a patch but can't tell whether sound
reaches a cable, how loud it is or what it contains, short of the user listening.

**Added (on module objects):** `get_audio_buffer(index)` → `{sample_rate, channels}`: the audio
output's recent samples per channel, oldest first. It reads the buffer each audio output already
keeps to draw its cable's waveform (`IAudioSource::GetVizBuffer()`, or the output's own
`PatchCableSource::GetOverrideVizBuffer()` for modules with several outputs, such as the
splitter): `VIZ_BUFFER_SECONDS`, 0.1 s. Nothing is added to the audio path; the read races the
audio thread exactly as cable drawing does, which at worst tears one snapshot.

**Why the cable's buffer:** Bespoke already decides with it whether a cable carries sound (an
all-zero buffer hides the cable's waveform), so a script sees what the user sees on the cable,
for every audio output, without inserting meter modules into the patch.

**What it enables:** the bridge reports every audio output's level in `dump_patch`, which shows
where along a chain the sound stops, and `probe_audio` measures one output: peak and RMS,
clipping, DC offset, dominant frequency and octave bands (the analysis runs in the MCP server,
not in Bespoke).

## MIDI mappings

**Stock:**

- `midicontroller.set_connection(type, control, path, ...)` adds a mapping, but nothing reads
  them back: a script can't list a controller's mappings or remove one.
- Mapping from a script by cable doesn't work: `add_cable` from a midicontroller's layout output
  draws the cable, but `MidiController::PostRepatch` creates the mapping only for a cable a person
  dragged (`fromUserClick`). The script gets no error, and the knob does nothing.
- A script can't choose a midicontroller's device. Its "controller" dropdown connects only when
  a person picks from the open menu (`DropdownUpdated` checks for the modal dropdown); set from a
  script, it snaps back to the current device. So a script could add mappings that never fire.
- `add_script_listener` passes incoming messages to the script's `on_midi`, but without saying
  which controller sent them, and a listener can't be removed, so a bridge that reloads would
  collect duplicates.

**Added (on midicontroller objects):**

- `get_connections()` → every mapping: `{type, control, channel, page, pageless, path, special,
  control_type, value, midi_off, midi_on, scale, increment, twoway, feedback}`; type is "cc",
  "note", "program" or "pitchbend", channel −1 for any.
- `remove_connection(type, control, channel=-1, page=0)` → whether there was one.
- `get_recent_input(seconds=5)` → each message received in the last `seconds`, newest first:
  `{type, control, value, seconds_ago}`. It reads the activity time and value the controller
  already records for every possible message (`ControlLayoutElement`, used to light up the
  layout display).
- `get_devices()` → the MIDI input names the "controller" dropdown offers; `get_device()` → the
  connected one, or "".
- `set_device(name)` connects to that input, as picking it from the dropdown does; an unknown name
  raises `ValueError` listing the devices.
- Supporting changes: `MidiController::GetConnections()` and `SetDevice()`, and
  `RemoveConnection()` moves from private to public.

**What it enables:** `set_midi_device` connects a new midicontroller; `midi_status` shows each device's mappings and what was just moved;
`map_midi` maps by message or by touch (the user moves the control, the tool picks the latest
move on any controller); `unmap_midi` removes a mapping.

## Fix: modules with a second base

**Stock:** `MidiController`, `SamplePlayer`, `DrumPlayer`, `VSTPlugin` and `Beats` inherit from
another class before `IDrawableModule`, so their `IDrawableModule` part sits at an offset inside
the object. Their bindings don't declare `py::multiple_inheritance()`, so pybind11 assumes there
is no offset. Once a script imports one of their Python modules (`import midicontroller`),
pybind11 starts handing out the most-derived type for those modules, and every inherited module
call on them (`get_path`, `get_cable_sources`, ...) runs on the wrong address: a
`MemoryError: bad allocation` from a garbage string, or a crash. Without the import, nothing is
downcast, which is why scripts haven't hit it.

**Changed:** the five class declarations pass `py::multiple_inheritance()`.

**What it enables:** the bridge imports `midicontroller` for the MIDI tools and can still inspect
every module in the patch.

## Measured effect

`dump_patch` on a small test patch (sequencer → oscillator → filter with an LFO on its cutoff →
gain → outputs; 11 modules, plus Bespoke's own panels):

| | Characters | ≈ Tokens | Includes the sequencer pattern |
|---|---|---|---|
| Stock API: every visible control of every module | 10,911 | 2,700 | no |
| Extended API: changed controls, connected outputs, grids, panels left out | 2,115 | 530 | yes |

The model reads this dump at the start of almost every task, so its size is paid on every
request.

## Design notes

- The additions follow the file's existing style and resolve paths the way other script calls
  do, relative to the calling script's container.
- Failures raise Python exceptions (`KeyError`, `ValueError`, `IndexError`) whose message names
  the valid choices, rather than returning `0` or `None` as several stock calls do.
- Nothing writes module settings. `set_setting` was left out because it isn't clear which
  settings are safe to change on a running module.

## Rough edges not addressed

Found while building the bridge, and worked around there rather than changed in Bespoke:

- **OSC arguments are pasted into Python source.** The script module turns an OSC message into
  the text `on_osc("<address> <args>")` and runs it, so a quote or backslash in an argument
  breaks the call. The bridge base64-encodes its payload. Passing the message to `on_osc` as a
  real string would remove the need.
- **One error stops OSC delivery.** After an uncaught exception, the script module stops calling
  `on_osc` and nothing reports it. The bridge catches everything.
- **Looking up a module draws a line to it.** `module.get()` called while a script line is
  running records a "bound module connection", drawn from the script to the module, so a tool
  that inspects the patch draws lines to everything it touched. The bridge calls
  `me.highlight_line(-1, index)` first.
