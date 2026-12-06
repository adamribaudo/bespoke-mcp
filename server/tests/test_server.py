"""The MCP surface: tools are registered and route through the bridge client."""

import pytest

import server


async def test_tools_registered():
    names = {t.name for t in await server.mcp.list_tools()}
    assert {
        "ping", "dump_patch", "list_modules", "get_module", "list_controls", "get_control",
        "set_control", "create_module", "delete_module", "rename_module", "move_module",
        "connect", "disconnect", "transport", "set_tempo", "list_module_types", "get_settings", "reload_bridge",
        "get_grid", "set_grid", "save_patch",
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
