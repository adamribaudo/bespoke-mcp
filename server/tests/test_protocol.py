"""BridgeClient over real UDP sockets, against the bridge running in a fake Bespoke."""

import asyncio
import base64
import json

import pytest

from bridge_client import BridgeClient, BridgeError, BridgeTimeout
from conftest import free_udp_port


async def test_round_trip(fake_bespoke):
    bridge, bridge_port, reply_port = fake_bespoke
    client = BridgeClient(bridge_port=bridge_port, reply_port=reply_port)
    try:
        assert (await client.call("ping"))["bridge"]
        created = await client.call("create_module", {"type": "oscillator", "x": 0, "y": 0})
        assert created == {"path": "oscillator", "type": "oscillator"}
        assert "oscillator" in await client.call("get_modules")
    finally:
        client.close()


async def test_bridge_error_raises(fake_bespoke):
    bridge, bridge_port, reply_port = fake_bespoke
    client = BridgeClient(bridge_port=bridge_port, reply_port=reply_port)
    try:
        with pytest.raises(BridgeError, match="no module at path"):
            await client.call("delete_module", {"path": "ghost"})
        assert await client.call("ping")  # still alive after an error
    finally:
        client.close()


async def test_chunked_reply_reassembled(fake_bespoke):
    bridge, bridge_port, reply_port = fake_bespoke
    for _ in range(300):
        bridge.patch.add("oscillator", controls={f"p{j}": 0.5 for j in range(12)})
    client = BridgeClient(bridge_port=bridge_port, reply_port=reply_port)
    try:
        dump = await client.call("dump_patch")
        assert len(dump["modules"]) == 303
    finally:
        client.close()


async def test_concurrent_calls(fake_bespoke):
    bridge, bridge_port, reply_port = fake_bespoke
    client = BridgeClient(bridge_port=bridge_port, reply_port=reply_port)
    try:
        results = await asyncio.gather(*(client.call("get_control", {"path": "transport~tempo"}) for _ in range(20)))
        assert all(r["value"] == 120.0 for r in results)
    finally:
        client.close()


async def test_two_clients_each_get_their_own_replies(fake_bespoke):
    # one MCP server per Claude session, all driving the same Bespoke
    bridge, bridge_port, _ = fake_bespoke
    first, second = BridgeClient(bridge_port=bridge_port), BridgeClient(bridge_port=bridge_port)
    try:
        await first.call("create_module", {"type": "oscillator", "x": 0, "y": 0})
        both = await asyncio.gather(*(c.call("get_modules") for c in (first, second) for _ in range(5)))
        assert all("oscillator" in modules for modules in both)
        assert first.reply_port != second.reply_port
    finally:
        first.close()
        second.close()


async def test_fixed_reply_port_in_use_says_so(fake_bespoke):
    bridge, bridge_port, reply_port = fake_bespoke
    first = BridgeClient(bridge_port=bridge_port, reply_port=reply_port)
    second = BridgeClient(bridge_port=bridge_port, reply_port=reply_port)
    try:
        await first.call("ping")
        with pytest.raises(BridgeError, match=f"reply port {reply_port} is in use"):
            await second.call("ping")
    finally:
        first.close()
        second.close()


async def test_timeout_explains_likely_causes():
    client = BridgeClient(bridge_port=free_udp_port(), reply_port=free_udp_port(), timeout=0.2)
    try:
        with pytest.raises(BridgeTimeout, match="allow list"):
            await client.call("ping")
    finally:
        client.close()


async def test_out_of_order_and_stray_chunks():
    client = BridgeClient(reply_port=free_udp_port())
    future = asyncio.get_running_loop().create_future()
    from bridge_client import _Pending

    client._pending[5] = _Pending(future)
    body = json.dumps({"id": 5, "ok": True, "result": "x" * 100}).encode()
    halves = [body[:50], body[50:]]

    def chunk(seq, req_id=5):
        return json.dumps({"id": req_id, "seq": seq, "total": 2, "data": base64.b64encode(halves[seq]).decode()}).encode()

    client._on_datagram(b"not json")
    client._on_datagram(chunk(0, req_id=99))  # nobody waiting for 99
    client._on_datagram(chunk(1))
    assert not future.done()
    client._on_datagram(chunk(0))
    assert future.result()["result"] == "x" * 100
