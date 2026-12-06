# Bespoke MCP

Lets Claude read and change a running Bespoke Synth patch. See `bespoke-mcp-PLAN.md` for the design.

```
Claude ──stdio──▶ server/server.py ──OSC/UDP :9001──▶ BespokeSynth.exe
                                   ◀──UDP :9002─────   └─ script module running bridge.py
```

Status: **M0**, which works with the stock Bespoke release and its existing scripting API.

## Build Bespoke from source (needed from M1 on)

```powershell
cmd /c mcp\build-bespoke.cmd
```

Needs VS 2022 with the C++ workload and python.org Python 3.12. Produces
`build\Source\BespokeSynth_artefacts\Release\BespokeSynth.exe`. Windows Smart App Control must be
off, since it blocks unsigned executables built locally, including JUCE's own build helper.

## Set up

1. Put the bridge where Bespoke's script browser finds it:

   ```powershell
   Copy-Item mcp\bridge.py "$HOME\Documents\BespokeSynth\scripts\mcp_bridge.py"
   ```

2. In Bespoke, add a `script` module, choose `mcp_bridge.py` in its *loadscript* dropdown, press
   **load**, then **run**. The output line should read `mcp bridge m0-1 listening on OSC port 9001`.
   Allow BespokeSynth.exe through the Windows firewall on **Private** networks only, if asked.
3. Optional: in the script module's settings (the ☰ menu), turn off
   *draw_bound_module_connections*. Otherwise every module the bridge touches gets a line drawn to it.
   Save the patch: `execute_on_init` (on by default) starts the bridge whenever the patch loads.
   The first time you load the patch, Bespoke pauses until you approve the script.
4. Register the server with Claude Code (run from the repo root):

   ```powershell
   claude mcp add bespoke -- uv --directory "$PWD\mcp\server" run server.py
   ```

   or with Claude Desktop, in `%APPDATA%\Claude\claude_desktop_config.json`:

   ```json
   {"mcpServers": {"bespoke": {"command": "uv",
     "args": ["--directory", "C:\\Users\\<you>\\github\\BespokeSynth\\mcp\\server", "run", "server.py"]}}}
   ```

Ports can be changed with `BESPOKE_MCP_BRIDGE_PORT`, `BESPOKE_MCP_REPLY_PORT` (server side) and the
`_MCP_IN_PORT` / `_MCP_REPLY_ADDR` constants at the top of `bridge.py`. `BESPOKE_MCP_TIMEOUT` sets
the per-call timeout in seconds (default 2).

## M0 tools

`ping`, `dump_patch`, `list_modules`, `get_module`, `list_controls`, `get_control`, `set_control`,
`create_module`, `delete_module`, `rename_module`, `move_module`, `connect`, `disconnect`,
`transport`, `set_tempo`, plus a `bespoke_primer` prompt.

M0 limits, all from the stock API: only *visible* controls are listed and they come with no
metadata (range, dropdown labels); `connect` replaces an output's target, so there is no fan-out;
there is no module-type catalog and no way to read a module's type. M1's bindings fix these.

## Editing `bridge.py`

Bespoke instruments every script line and rewrites some identifiers as plain text before running it.
The header of `bridge.py` lists the rules. `server/tests/conftest.py` reproduces that processing, so
the tests catch a bridge edit that would fail inside Bespoke.

## Tests

```powershell
cd mcp\server
uv run pytest
```
