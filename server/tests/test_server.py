"""The MCP surface: tools are registered and route through the bridge client."""

import pytest

import server


async def test_tools_registered():
    names = {t.name for t in await server.mcp.list_tools()}
    assert {
        "ping", "dump_patch", "list_modules", "get_module", "list_controls", "get_control",
        "set_control", "create_module", "delete_module", "rename_module", "move_module",
        "connect", "disconnect", "transport", "set_tempo", "list_module_types", "get_settings", "reload_bridge",
        "get_grid", "set_grid", "save_patch", "list_plugins", "get_plugin_parameters", "set_plugin_parameter",
        "probe_audio", "midi_status", "set_midi_device", "map_midi", "unmap_midi",
    } <= names


async def test_tool_drops_unset_optionals(monkeypatch):
    seen = {}

    async def fake_call(op, args=None, timeout=None):
        seen[op] = args
        return {"path": "oscillator"}

    monkeypatch.setattr(server.bridge, "call", fake_call)
    await server.create_module("oscillator", 1, 2)
    assert seen["create_module"] == {"type": "oscillator", "x": 1, "y": 2}


async def test_bridge_errors_reach_the_model(monkeypatch):
    from bridge_client import BridgeTimeout

    async def timing_out(op, args=None, timeout=None):
        raise BridgeTimeout("No reply from Bespoke within 2.0s")

    from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

    monkeypatch.setattr(server.bridge, "call", timing_out)
    # A ToolError (not a crash) keeps its message, which the SDK returns to the model as is_error.
    with pytest.raises(ToolError, match="No reply from Bespoke") as info:
        await server.mcp.call_tool("ping", {})
    assert not isinstance(info.value, UnexpectedToolError)


async def test_set_plugin_parameter_rereads_text_that_follows_the_setting(monkeypatch):
    calls = []

    async def fake_call(op, args=None, timeout=None):
        calls.append(op)
        if op == "set_plugin_parameter":
            return {"index": 2, "name": "delay", "text": "0.01 ms", "value": 0.3, "text_follows_setting": True}
        return {"parameters": [{"index": 9, "name": "predelay", "text": "5 ms"},
                               {"index": 2, "name": "delay", "text": "18.33 ms"}]}

    monkeypatch.setattr(server.bridge, "call", fake_call)
    monkeypatch.setattr(server, "TEXT_SETTLE", 0)
    out = await server.set_plugin_parameter("echo", "delay", value=0.3)
    assert out["text"] == "18.33 ms" and calls == ["set_plugin_parameter", "get_plugin_parameters"]
