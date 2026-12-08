# bespoke-mcp

An [MCP](https://modelcontextprotocol.io) server that lets Claude (or any MCP client) read and
change a running [Bespoke Synth](https://github.com/BespokeSynth/BespokeSynth) patch: list and
create modules, patch cables, set controls, write sequencer patterns.

```
Claude ──stdio──▶ server/server.py ──OSC/UDP :9001──▶ BespokeSynth
                                   ◀──UDP (own port)─  └─ script module running mcp_bridge.py
                                                          └─ imports bridge/bespoke_mcp_bridge.py
```

The server talks to a small bridge script that runs inside Bespoke's own `script` module, using
Bespoke's Python scripting API.

## Requires Bespoke built with the extended scripting API

The bridge needs additions to Bespoke's scripting API that the released Bespoke doesn't have yet:
control metadata and defaults, typed cable sources that can hold several cables, spawning any
module type (effects included), grid access, saving and hosting plugins. They live on the
[`scripting-api` branch of adamribaudo/BespokeSynth](https://github.com/adamribaudo/BespokeSynth/tree/scripting-api)
and are intended for upstream; [docs/scripting-api.md](docs/scripting-api.md) explains each one
and what stock Bespoke can't do without it. On a stock Bespoke the bridge refuses to start, and
the script module shows an error saying so.

This repo tracks that branch: the bridge uses whatever the branch's current scripting API
provides, with no fallbacks for older builds. When you update one, update both.

### Build it (Windows)

```
git clone -b scripting-api --recurse-submodules https://github.com/adamribaudo/BespokeSynth
scripts\build-bespoke.cmd [path to that checkout]
scripts\run-bespoke-dev.cmd [patch.bsk]
```

The checkout defaults to `%BESPOKE_SRC%`, else a `BespokeSynth` folder next to this repo. Needs VS
2022 with the C++ workload and python.org Python 3.12. Windows Smart App Control must be off: it
blocks unsigned executables built locally, including JUCE's build helper. You can rebuild while
Bespoke is open: `run-bespoke-dev.cmd` runs a copy of the build from `build\run`, refreshed on
each launch, so close and reopen Bespoke to pick up a new build.

`run-bespoke-dev.cmd` starts the build with its own prefs file
(`Documents\BespokeSynth\userprefs-dev.json`), so an installed Bespoke's settings stay untouched.
For ASIO (low-latency input from an audio interface), unzip Steinberg's
[ASIO SDK](https://www.steinberg.net/asiosdk) so its `common` folder is at `asiosdk\common` next to
this repo, or point `%BESPOKE_ASIO_SDK%` at it, and rebuild. The SDK is dual-licensed and its GPLv3
option fits Bespoke's GPLv3. Without it the build has no ASIO; use Windows Audio, at the sample
rate your device is set to in Windows sound settings.

`scripts\run-bespoke-headless.cmd <port> [patch.bsk]` starts an extra, silent Bespoke beside any
others: no audio device (nothing plays, MIDI input is ignored), its bridge on `<port>`, its own
prefs (`userprefs-headless.json`) and its own copy of the build. It is for building and editing
patches; a server reaches it with `BESPOKE_MCP_BRIDGE_PORT=<port>`. Without a patch it opens
`savestate\mcp headless.bsk`: save a patch whose script module runs `mcp_bridge.py` under that
name once, and each launch starts with the bridge listening. Running with no audio device needs
the fork's `no-audio-device` branch; on other builds Bespoke stops with an audio error.

On macOS and Linux, build the same branch by following Bespoke's own build instructions.

## Set up

You also need Python 3.10+ and [uv](https://docs.astral.sh/uv/).

1. Install the bridge loader where Bespoke's script browser finds it:

   ```
   python install_bridge.py
   ```

   This writes `Documents/BespokeSynth/scripts/mcp_bridge.py`, a short stub holding the path of
   this repo's `bridge/` folder (pass `--user-data` if your Bespoke data folder is elsewhere).
2. In Bespoke, add a `script` module, choose `mcp_bridge.py` in its *loadscript* dropdown, press
   **load**, then **run**. The script's output should read
   `mcp bridge <version> listening on OSC port 9001`. If your firewall asks, allow Bespoke
   on private networks only: the bridge only talks to localhost.
3. Save the patch. The script runs whenever the patch opens (Bespoke asks you to approve a patch's
   scripts the first time).
4. Register the server with your MCP client. Claude Code:

   ```
   claude mcp add --scope user bespoke -- uv --directory /path/to/bespoke-mcp/server run server.py
   ```

   Claude Desktop (`claude_desktop_config.json`):

   ```json
   {"mcpServers": {"bespoke": {"command": "uv",
     "args": ["--directory", "/path/to/bespoke-mcp/server", "run", "server.py"]}}}
   ```

5. Optional, for Claude Code: link the `bespoke-patching` skill (patch-building habits that aren't
   about any one tool) into your skills folder, so it updates with this repo:

   ```
   # Windows (PowerShell)
   New-Item -ItemType Junction -Path "$env:USERPROFILE\.claude\skills\bespoke-patching" -Target "$PWD\skills\bespoke-patching"
   # macOS / Linux
   ln -s "$PWD/skills/bespoke-patching" ~/.claude/skills/bespoke-patching
   ```

Ports: the bridge listens on port 9001, or on `BESPOKE_MCP_BRIDGE_PORT` when that is set in
Bespoke's environment; the server reaches it through the same variable in its own. To run a second
Bespoke, start it with `BESPOKE_MCP_BRIDGE_PORT` set to another port and give a second server the
same value. A bridge refuses a port another program already listens on, since Bespoke's sockets
would otherwise share it and requests would go to either one. Each server receives replies on a port the OS picks and
names it in every request, so several Claude sessions, each with its own server, can drive one
Bespoke at once. Set `BESPOKE_MCP_REPLY_PORT` only if you need a fixed reply port; two servers can't
share one. `BESPOKE_MCP_TIMEOUT` sets the per-call timeout in seconds (default 2).

## Tools

`ping`, `dump_patch`, `list_modules`, `list_module_types`, `get_module`, `list_controls`,
`get_control`, `set_control`, `create_module`, `delete_module`, `rename_module`, `move_module`,
`connect`, `disconnect`, `get_settings`, `get_grid`, `set_grid`, `list_plugins`,
`get_plugin_parameters`, `set_plugin_parameter`, `probe_audio`, `midi_status`, `set_midi_device`,
`map_midi`, `unmap_midi`, `save_patch`, `transport`,
`set_tempo`, `reload_bridge`, plus a `bespoke_primer` prompt. The server's instructions (the
primer in `server/server.py`) explain paths, cable types and sequencer grids to the model.

Where guidance goes: how a tool or a Bespoke concept works goes in the tool's description or the
primer in `server/server.py`, which every MCP client sees; habits for building patches that aren't
about one tool go in `skills/bespoke-patching/SKILL.md`.

`dump_patch` is kept small for the model's context: by default it shows only connected outputs,
sliders that differ from their default, grids as their set cells, numbered control families
(`vel0`, `vel1`, ...) as one list, and leaves out Bespoke's own panels. `controls="all"` and
`include_internal=True` show the rest.

Audio: every audio output in `dump_patch` carries a `signal` (peak dBFS, `"silent"` or
`"not running"`), read from the ~0.1 s each output keeps for its cable's waveform, so the model can
see where along a chain the sound stops. `probe_audio` measures one output in more detail: peak and
RMS per channel, clipping, DC offset, dominant frequency, spectral centroid and octave-band levels.
The analysis runs in the server, so Bespoke only copies samples.

## Working on the bridge

Edit `bridge/bespoke_mcp_bridge.py`, then call the `reload_bridge` tool (or reopen the patch, or
press **run** on the script module). Reload swaps in the new code on Bespoke's next update; if it
fails to import, the old bridge keeps running and the script module's output says why.

A saved patch stores the stub, including this repo's path. If you move the repo, run
`install_bridge.py` again and, in each saved patch, reload `mcp_bridge.py` in the script module
and save.

The stub (`bridge/bridge_stub.py`) is the only code Bespoke instruments and rewrites as text, so it
must keep to one statement per line and leave the handler definition alone (see its header).
`server/tests/conftest.py` reproduces that processing, so the tests catch a stub edit that would
fail inside Bespoke.

Tests run against a fake patch, with no Bespoke needed:

```
cd server
uv run pytest
```

## License

GPL-3.0, the same as Bespoke Synth.
