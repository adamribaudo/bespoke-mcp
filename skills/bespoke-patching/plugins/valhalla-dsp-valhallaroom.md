# Valhalla DSP — ValhallaRoom

- Format: VST3. Measured on version 2.0.5 (2026-12-06).
- Text follows the setting: every parameter except Bypass reports only the text of its current
  setting, a moment after it changes. Ranges, option lists and setting by text aren't available
  through the tools; use the values below and check the text that `set_plugin_parameter` returns.
- Everything except `type` is linear, so a value is (wanted − min) / (max − min).
- Parameter names here are the ones `get_plugin_parameters` lists, not the labels on the
  plugin's own UI.

## Room type

**type** (`paramid_1576`), default Large Room. The 12 algorithms, in order, each with a value
well inside the values that show it (the ranges aren't evenly spaced, so use these rather than
dividing 0-1 into twelfths):

| Type | Value | Measured range |
|---|---|---|
| Large Room | 0.0417 | 0 – 0.0909 |
| Medium Room | 0.175 | 0.1667 – 0.1818 |
| Bright Room | 0.29 | 0.25 – 0.3333 |
| Large Chamber | 0.37 | 0.34 – 0.40 |
| Dark Room | 0.435 | 0.4167 – 0.4545 |
| Dark Chamber | 0.54 | 0.50 – 0.5833 |
| Dark Space | 0.62 | 0.60 – 0.65 |
| Nostromo | 0.70 | 0.6667 – 0.7273 |
| Narcissus | 0.79 | 0.75 – 0.8333 |
| Sulaco | 0.88 | 0.86 – 0.9091 |
| LV-426 | 0.95 | 0.9167 – 0.99 |
| Dense Room | 1.0 | only at 1.0 |

## Linear parameters

| Parameter | Control | Text at value v | Default |
|---|---|---|---|
| mix | `paramid_48` | v × 100 % | 100 % |
| predelay | `paramid_49` | 500·v ms (0–500 ms) | 10 ms |
| decay | `paramid_50` | 0.1 + 99.9·v s (0.1–100 s) | 2.00 s (0.019) |
| HiCut | `paramid_51` | 100 + 14900·v Hz (100 Hz–15 kHz) | 8000 Hz (0.5302) |
| LoCut | `paramid_1599` | 1000·v Hz (0–1 kHz) | 0 Hz |
| earlyLateMix | `paramid_52` | v × 100 % (0 % = early only) | 50 % |
| lateSize | `paramid_53` | v (0–1) | 0.50 |
| lateCross | `paramid_54` | v (0–1) | 1.00 |
| lateModRate | `paramid_55` | 0.05 + 4.95·v Hz (0.05–5 Hz) | 0.50 Hz (0.0909) |
| lateModDepth | `paramid_56` | v (0–1) | 0.50 |
| RTBassMultiply | `paramid_57` | 0.5 + 1.5·v × (0.5–2.0×) | 1.00× (0.3333) |
| RTXover | `paramid_1567` | 100 + 9900·v Hz (100 Hz–10 kHz) | 1000 Hz (0.0909) |
| RTHighMultiply | `paramid_1568` | 0.1 + 0.9·v × (0.1–1.0×) | 0.50× (0.4444) |
| RTHighXover | `paramid_1569` | 100 + 14900·v Hz (100 Hz–15 kHz) | 8000 Hz (0.5302) |
| earlySize | `paramid_1570` | 1 + 999·v ms (1–1000 ms) | 30 ms (0.029) |
| earlyCross | `paramid_1571` | v (0–1) | 0.10 |
| earlyModRate | `paramid_1572` | 0.05 + 4.95·v Hz (0.05–5 Hz) | 0.50 Hz (0.0909) |
| earlyModDepth | `paramid_1573` | v (0–1) | 0 |
| earlySend | `paramid_1574` | v (0–1) | 0 |
| diffusion | `paramid_1575` | v (0–1) | 1.00 |
| space | `paramid_1598` | v × 100 % | 0 % |

Examples: decay 4 s → (4 − 0.1) / 99.9 = 0.039; predelay 25 ms → 0.05; HiCut 6 kHz →
(6000 − 100) / 14900 = 0.396.

- The plugin's text has a trailing space ("2.00 s "); ignore it when comparing.
- **mix** defaults to 100 % wet, which suits a send/return. Inserted directly in a chain, lower
  it (25–35 % is a usual starting point) or the dry signal disappears.
- **Bypass** (`paramid_22`) reports its text normally: Off / On.
