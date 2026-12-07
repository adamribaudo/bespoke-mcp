# Valhalla DSP — ValhallaSupermassive

- Format: VST3. Measured on version 6.0.1 (2026-12-06), at 150 BPM.
- Text follows the setting: every parameter except Bypass reports only the text of its current
  setting, a moment after it changes. Ranges, option lists and setting by text aren't available
  through the tools; use the values below and check the text that `set_plugin_parameter` returns.
- Parameter names here are the ones `get_plugin_parameters` lists, not the labels on the
  plugin's own UI.

## Choices

**Mode** (`paramid_1570`), default Gemini. The 23 modes, in order, with a value that shows each:

| Mode | Value | Mode | Value | Mode | Value |
|---|---|---|---|---|---|
| Gemini | 0.0417 | Large Magellanic Cloud | 0.4375 | Scorpio | 0.7391 |
| Hydra | 0.0909 | Cirrus Major | 0.4792 | Libra | 0.7826 |
| Centaurus | 0.125 | Cirrus Minor | 0.5217 | Leo | 0.8261 |
| Sagittarius | 0.1818 | Cassiopeia | 0.5652 | Virgo | 0.8696 |
| Great Annihilator | 0.2292 | Orion | 0.6087 | Pleiades | 0.913 |
| Andromeda | 0.2727 | Aquarius | 0.6522 | Sirius | 0.9565 |
| Lyra | 0.3125 | Pisces | 0.6957 | Sol | 0.9783 |
| Capricorn | 0.3542 | | | | |
| Triangulum | 0.3958 | | | | |

Roughly, the k-th mode (Gemini = 1) sits at k/23. A value of exactly 1.0 shows Gemini, not Sol.

**DelaySync** (`paramid_49`), default Msec: Msec 0.25 (anything below 0.5), Note 0.625
(0.5–0.75), Dotted 0.875 (0.75 to just under 1), Triplet only at exactly 1.0.

**DelayNote** (`paramid_50`), default 1/16, used when DelaySync isn't Msec: 1/64 0.0714,
1/32 0.2143, 1/16 0.3571, 1/8 0.5, 1/4 0.6429, 2/4 0.7857, 4/4 0.9286. Its text gets a "." in
Dotted mode and a "T" in Triplet mode ("2/4.", "4/4T").

## Continuous parameters

| Parameter | Text at value v | Default |
|---|---|---|
| Mix, Feedback, Density, ModDepth, DelayWarp | v × 100 % | Mix, Feedback, ModDepth 50 %; Density, DelayWarp 0 % |
| Width | (2v − 1) × 100 %, i.e. −100 % to +100 % | 100 % |
| LowCut | 10 + 1990·v Hz (shown to 10 Hz), 10 Hz to 2 kHz | 10 Hz |
| HighCut | 200 + 19800·v Hz (shown to 100 Hz), 200 Hz to 20 kHz | 20 kHz |

**Delay_Ms** (`paramid_51`), default 300 ms. Linear up to 0.5, then increasingly steep:

| v | 0 | 0.1 | 0.2 | 0.3 | 0.4 | 0.5 | 0.55 | 0.6 | 0.65 | 0.7 | 0.75 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ms | 0 | 60 | 120 | 180 | 240 | 300 | 357.7 | 415.4 | 473.1 | 530.8 | 588.5 |

| v | 0.8 | 0.85 | 0.9 | 0.95 | 0.975 | 1 |
|---|---|---|---|---|---|---|
| ms | 800 | 1050 | 1300 | 1583.3 | 1791.7 | 2000 |

Below 0.5 the text is v × 600 ms. In the Note, Dotted and Triplet modes the delay comes from
DelayNote and the tempo, and Delay_Ms's text may show that synced time (a 1/4 note at 150 BPM
shows 400 ms) instead of its own setting, so don't read it back as the Msec value there.

**ModRate** (`paramid_1568`), default 0.50 Hz:

| v | 0 | 0.0909 | 0.1818 | 0.2738 | 0.3636 | 0.4545 | 0.5455 | 0.6364 | 0.7273 | 0.8182 | 0.9091 | 1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Hz | 0.01 | 0.05 | 0.20 | 0.50 | 0.96 | 1.60 | 2.45 | 3.50 | 4.77 | 6.27 | 8.01 | 10.00 |

## Others

- **Clear** (`paramid_53`) shows "Cleared" at 1 (its default). It clears the delay buffers;
  leave it alone unless asked.
- **Reserved1–4** do nothing.
- **Bypass** (`paramid_18`) reports its text normally: Off / On.
