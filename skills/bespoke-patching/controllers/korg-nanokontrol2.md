# Korg — nanoKONTROL2

- Factory scene in CC mode, all controls on the global MIDI channel (1 by default). These are
  the numbers in Bespoke's own `nanoKONTROL2.json` layout, which match Korg's factory settings
  (2026-12-06). Knobs 1 and 2 → cc 16 and 17 were confirmed on the user's unit; if the user has
  edited the scene in Korg's editor, map by touch instead.
- Buttons are expected to be momentary (127 on press, 0 on release) in the factory scene; not yet
  checked on the user's unit, so confirm with midi_status before relying on it.

## Channel strips (tracks 1-8, left to right)

| Control | Track 1 | Track 2 | Track 3 | Track 4 | Track 5 | Track 6 | Track 7 | Track 8 |
|---|---|---|---|---|---|---|---|---|
| Knob | cc 16 | cc 17 | cc 18 | cc 19 | cc 20 | cc 21 | cc 22 | cc 23 |
| Fader | cc 0 | cc 1 | cc 2 | cc 3 | cc 4 | cc 5 | cc 6 | cc 7 |
| S (solo) button | cc 32 | cc 33 | cc 34 | cc 35 | cc 36 | cc 37 | cc 38 | cc 39 |
| M (mute) button | cc 48 | cc 49 | cc 50 | cc 51 | cc 52 | cc 53 | cc 54 | cc 55 |
| R (record) button | cc 64 | cc 65 | cc 66 | cc 67 | cc 68 | cc 69 | cc 70 | cc 71 |

So "knob n" is cc 15+n and "fader n" is cc n−1.

## Left-hand buttons

| Button | Message |
|---|---|
| TRACK ◀ | cc 58 |
| TRACK ▶ | cc 59 |
| CYCLE | cc 46 |
| MARKER SET | cc 60 |
| MARKER ◀ | cc 61 |
| MARKER ▶ | cc 62 |
| ◀◀ (rewind) | cc 43 |
| ▶▶ (fast forward) | cc 44 |
| ■ (stop) | cc 42 |
| ▶ (play) | cc 41 |
| ● (record) | cc 45 |

## Mapping notes

- Knobs and faders: the default control type (slider) suits continuous controls.
- Buttons: map with control_type "toggle" for an on/off checkbox (e.g. a module's "enabled"),
  or "setvalue" with a value to pick a dropdown option on press.
- In Bespoke's layout the midicontroller's outputs follow this layout's order (outputs 1-24 the
  S/M/R buttons, 25 their grid, 26-33 faders, 34-41 knobs, ...), but cabling an output from a
  script doesn't create a mapping; use map_midi.
