# Bespoke MCP

Lets Claude read and change a running Bespoke Synth patch. See `bespoke-mcp-PLAN.md` for the design.

```
Claude ──stdio──▶ server/server.py ──OSC/UDP :9001──▶ BespokeSynth.exe
                                   ◀──UDP :9002─────   └─ script module: mcp_bridge.py (stub)
                                                          └─ imports mcp/bespoke_mcp_bridge.py
```

Status: **M1**. On a Bespoke build from this fork every tool works fully; on the stock release the
bridge falls back to the stock scripting API (M0), and `ping` reports which (`api: m1 | m0`).

## Build Bespoke from source

```powershell
cmd /c mcp\build-bespoke.cmd
```

Needs VS 2022 with the C++ workload and python.org Python 3.12. Produces
`build\Source\BespokeSynth_artefacts\Release\BespokeSynth.exe`. Windows Smart App Control must be
off, since it blocks unsigned executables built locally, including JUCE's own build helper. Close
Bespoke before rebuilding: the linker can't replace a running exe.

`mcp\run-bespoke-dev.cmd [patch.bsk]` starts the dev build with its own prefs file
(`Documents\BespokeSynth\userprefs-dev.json`), so the stock install's audio settings stay untouched.
The dev build has no ASIO (that needs Steinberg's SDK); it uses Windows Audio, whose sample rate must
match the device's rate in Windows sound settings.

## Set up

1. Install the bridge loader where Bespoke's script browser finds it:

   ```powershell
   powershell -File mcp\install-bridge.ps1
   ```

   This writes `Documents\BespokeSynth\scripts\mcp_bridge.py`, a short stub holding this folder's
   path. Run it again only if the repo moves.
2. In Bespoke, add a `script` module, choose `mcp_bridge.py` in its *loadscript* dropdown, press
   **load**, then **run**. The output line should read `mcp bridge <version> (m1) listening on OSC port 9001`.
   Allow BespokeSynth.exe through the Windows firewall on **Private** networks only, if asked.
3. Save the patch. `execute_on_init` (on by default) starts the bridge whenever the patch opens. The
   first time a patch is opened, Bespoke pauses until you approve its script.
4. Register the server with Claude Code:

   ```powershell
   claude mcp add --scope user bespoke -- uv --directory "$PWD\mcp\server" run server.py
   ```

   or with Claude Desktop, in `%APPDATA%\Claude\claude_desktop_config.json`:

   ```json
   {"mcpServers": {"bespoke": {"command": "uv",
     "args": ["--directory", "C:\\Users\\<you>\\github\\BespokeSynth\\mcp\\server", "run", "server.py"]}}}
   ```

Ports can be changed with `BESPOKE_MCP_BRIDGE_PORT`, `BESPOKE_MCP_REPLY_PORT` (server side) and
`IN_PORT` / `REPLY_ADDR` in `bespoke_mcp_bridge.py`. `BESPOKE_MCP_TIMEOUT` sets the per-call timeout
in seconds (default 2).

## Tools

`ping`, `dump_patch`, `list_modules`, `list_module_types`, `get_module`, `list_controls`,
`get_control`, `set_control`, `create_module`, `delete_module`, `rename_module`, `move_module`,
`connect`, `disconnect`, `get_settings`, `get_grid`, `set_grid`, `save_patch`, `transport`,
`set_tempo`, `reload_bridge`, plus a `bespoke_primer` prompt.

`dump_patch` is kept small for Claude's context: by default it shows only connected outputs,
sliders that differ from their default, grids as their set cells, numbered control families
(`vel0`, `vel1`, ...) as one list, and leaves out Bespoke's own panels. `controls="all"` and
`include_internal=True` show the rest.

On the stock release (M0): only visible controls, without metadata or defaults; `connect`
replaces an output's target and `disconnect` stops the signal but leaves the cable; effects such
as `biquad` can't be created directly; `list_module_types`, `get_settings`, grids and
`save_patch` are unavailable.

## Updating the bridge

Edit `bespoke_mcp_bridge.py`, then call the `reload_bridge` tool (or reopen the patch, or press **run**
on the script module). Reload swaps in the new code on Bespoke's next update; if it fails to import,
the old bridge keeps running and the script module's output says why. Saved patches keep only the
stub, so they pick up changes too.

The stub (`bridge_stub.py`) is the only code Bespoke instruments and rewrites as text, so it must
keep to one statement per line and leave the handler definition alone (see its header).
`server/tests/conftest.py` reproduces that processing, so the tests catch a stub edit that would
fail inside Bespoke.

## Tests

```powershell
cd mcp\server
uv run pytest
```
