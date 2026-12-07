---
name: bespoke-patching
description: How to build and change Bespoke Synth patches with the bespoke MCP server - reading the signal path, splicing modules into a chain, adding plugin effects, keeping levels safe, checking the result. Use when asked to build, extend, rewire or tweak a Bespoke patch.
---

# Building Bespoke patches

The bespoke MCP server's primer and tool descriptions say how each tool works. This skill is about
how to go about a patch: habits that hold whichever tools are involved. Add to it when a session
turns up a lesson of that kind (lessons about one tool go in that tool's description instead).

## Start from what's there

Call `dump_patch` first and trace the audio path from the note source to `output`, e.g.
notesequencer → oscillator → filter → gain → output. Name the modules on that path in your plan,
so every change is placed relative to it.

## "Add X to the chain" means splice it in

A module that is created but not cabled is silent: the user hears no change and wonders where it
went. When asked to add something "after", "before", "in the chain" or "alongside" an existing
module:

1. Create it on the canvas between its neighbours (move modules to make room if needed).
2. Re-cable the upstream module's output to it with `replace=True`, so the signal no longer
   bypasses it.
3. Cable it to the downstream module.
4. `dump_patch` again and check that the path now runs through it, and that its output's
   `signal` is a level, not "silent".

Only leave a module unconnected when the user asks for that, and say so.

## Change one thing at a time, at safe levels

- Effects with feedback (delays, frequency shifters, long reverbs) and high filter resonance can
  run away. Start with moderate feedback and mix, and raise them in steps.
- Keep a `gain` before `output`. Don't raise levels above their defaults unless asked.
- To leave an effect switched off for the user to try, say which switch: an effectchain's own
  `enabled` bypasses everything in it, while each effect inside still shows its own `enabled` as
  on. A user who turns up an effect in a bypassed chain hears no change and reports the effect as
  broken.
- A module whose output isn't cabled anywhere usually isn't processed at all, so a test chain or
  a meter must end in a real target before its readings mean anything.
- After each change, report it in signal-path terms ("FreqEcho now sits between the filter and
  the gain, 30% wet") so the user can listen for it.

## Measure, don't assume

You can't hear the patch, but you can measure it. Before saying a change worked:

- Probe the output the change should affect with `probe_audio`, before and after if the change
  is about tone or level, and report what moved ("the filter's output went from −12 to −18 dBFS
  RMS; the 4k band dropped 9 dB").
- Use a duration of 1-2 s when the source is a sequence or drums: a short probe can fall
  between notes and read as silent.
- When the user says something is silent, follow the path in `dump_patch` from the source
  towards `output` and find the first output whose `signal` is "silent" or "not running": the
  problem is at that module or its input.
- Treat clipping (peak at 0 dBFS) on any output as something to fix or mention, and keep
  headroom before `output` (peaks around −6 dBFS).
- Measurements describe the signal, not whether it sounds good: say what you measured and leave
  taste to the user.

## Plugins

- Read `get_plugin_parameters` before setting anything, and set by display text ("250 ms",
  an option label) rather than raw 0-1 values.
- Plugin windows can't be opened through the tools; if the user wants to see the plugin's own
  UI, tell them to open it from the module.

### Plugin notes

Some plugins don't say what their values mean: their parameters are marked
`text_follows_setting`, with no range or options, and can only be set by 0-1 value. Notes on
those plugins (and on any other plugin quirk worth knowing) live in `plugins/` next to this file,
one per plugin, named `<manufacturer>-<plugin name>.md` in lowercase with hyphens, e.g.
`plugins/valhalla-dsp-valhallasupermassive.md`.

- Before setting a plugin's parameters, look for its note. Use the values it lists, then check
  the text `set_plugin_parameter` returns. If the plugin's version (from `list_plugins`) differs
  from the one the note was measured on, the values are probably still right, but check the text.
- No note for a plugin marked `text_follows_setting`? Offer to measure it and write one (below)
  before guessing values on the user's instance.

### Writing a plugin note

Measure on scratch copies, never on the user's instance: nothing in their patch should move.

1. Create several copies of the plugin, unconnected and away from the patch (unconnected
   modules are silent), e.g. 12 named `scratch0`…`scratch11`.
2. Give each copy a different value for each parameter you're measuring, all in one batch (copy
   i gets i/11, say). The replies to these sets are unreliable: such plugins report the old
   text for a moment.
3. Read every copy at once with `dump_patch`: each plugin's `changed_parameters` shows the
   text for its values (parameters left at their default aren't listed).
4. Refine where needed: choices need a value inside every option (sample more finely until
   each name shows up), and curves need enough points to interpolate. Options aren't always
   evenly spaced, and the very top (1.0) may be an option of its own or wrap to the first one,
   so probe between neighbours and record a value well inside each option's measured range,
   not a value derived from a formula. To read a few copies, `get_plugin_parameters` with a
   query works too, as long as it's a separate step after the sets.
5. Watch for parameters whose text depends on another (a delay time shown in ms only in its
   "ms" sync mode); measure those with the other parameter fixed, and say so in the note.
6. Delete the copies.

A note gives the plugin, manufacturer, format, the version measured and the date, a line on how
it behaves, then per parameter (with its control name): the options and a value inside each,
or the text at enough values to interpolate, and the default. Keep prose for what a table can't
hold, such as dependencies between parameters or parameters better left alone.

## MIDI controllers

The user names a control on their hardware ("knob 2", "the mod wheel", "the S button on track
3"); you need its MIDI message. Two ways to get it:

- **A device note.** Notes on MIDI devices live in `controllers/` next to this file, one per
  device, named `<manufacturer>-<device>.md` in lowercase with hyphens, e.g.
  `controllers/korg-nanokontrol2.md`. Each maps the device's printed labels to messages. Look for
  the device's note (the midicontroller's "device" in `midi_status`) before mapping by label.
- **Touch.** With no note, or when the label is ambiguous, ask the user to move the control, then
  call `map_midi` without type/control. Check `learned` (and `also_moved`) in the reply before
  saying it's done.

Either way, then ask the user to move it and read the target with `get_control`: the value
should have changed. If it hasn't, the device may be on another channel or scene than the note
assumes; map by touch instead. Before mapping, check `midi_status` for an existing mapping of
that message, and say so if it already drives something.

### Writing a device note

When the user maps by touch on a device with no note, offer to write one. Ask them to move each
control in turn, in an order you both know (knobs 1 to 8, then faders 1 to 8, ...), reading
`midi_status` (recent_input, with seconds) after each group. Record per group: the printed
label, the message type, the control numbers (or the note numbers for keys and pads), the
channel if it isn't the default, and what a press sends for buttons (momentary or toggle: does
release send 0?). Give the device, the scene or mode it was in, and the date.

## Saving

Changes are live but unsaved. Call `save_patch` only when the user asks to keep the patch.
