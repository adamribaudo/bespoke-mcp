"""UDP/OSC client for the Bespoke MCP bridge (bridge/bespoke_mcp_bridge.py, running inside Bespoke).

Requests go out as one OSC message, address ``/mcp``, with a single string argument holding
base64(JSON ``{id, op, args, reply_port}``). Bespoke pastes OSC arguments into Python source text,
so base64 keeps the payload free of quotes and backslashes.

Each client listens on its own reply port (one the OS picks, unless BESPOKE_MCP_REPLY_PORT fixes
it) and names it in every request, so several MCP servers (one per Claude session) can drive one
Bespoke. Replies come back as one or more UDP datagrams, each JSON ``{id, seq, total, data}`` where
``data`` is base64 of a slice of the reply JSON ``{id, ok, result | error}``.
"""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import os
import socket
from dataclasses import dataclass, field
from typing import Any

from pythonosc.osc_message_builder import OscMessageBuilder

DEFAULT_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = int(os.environ.get("BESPOKE_MCP_BRIDGE_PORT", "9001"))
DEFAULT_REPLY_PORT = int(os.environ.get("BESPOKE_MCP_REPLY_PORT", "0"))  # 0: any free port
DEFAULT_TIMEOUT = float(os.environ.get("BESPOKE_MCP_TIMEOUT", "2.0"))
OSC_ADDRESS = "/mcp"
RECEIVE_BUFFER_BYTES = 8 * 1024 * 1024

TIMEOUT_HELP = (
    "No reply from Bespoke within {timeout:.1f}s. Check that: (1) BespokeSynth is running; "
    "(2) a script module is running mcp_bridge.py and its output says it is listening on port "
    "{port} - if the script shows an error, fix it and press run again, because Bespoke stops "
    "delivering OSC to a script after any error; (3) the patch is not paused waiting for you to "
    "add its scripts to the allow list."
)


class BridgeError(Exception):
    """The bridge received the request but the operation failed."""


class BridgeTimeout(BridgeError):
    """The bridge did not answer in time."""


PORT_IN_USE = (
    "reply port {port} is in use, probably by another Claude session's bespoke MCP server; "
    "unset BESPOKE_MCP_REPLY_PORT so each server gets its own port, or close that session's server"
)


def encode_request(req_id: int, op: str, args: dict[str, Any] | None, reply_port: int) -> bytes:
    payload = json.dumps({"id": req_id, "op": op, "args": args or {}, "reply_port": reply_port}).encode("utf-8")
    builder = OscMessageBuilder(address=OSC_ADDRESS)
    builder.add_arg(base64.b64encode(payload).decode("ascii"), OscMessageBuilder.ARG_TYPE_STRING)
    return builder.build().dgram


@dataclass
class _Pending:
    future: asyncio.Future
    total: int | None = None
    parts: dict[int, bytes] = field(default_factory=dict)


class _ReplyProtocol(asyncio.DatagramProtocol):
    def __init__(self, client: "BridgeClient"):
        self._client = client

    def datagram_received(self, data: bytes, addr) -> None:
        self._client._on_datagram(data)


class BridgeClient:
    def __init__(
        self,
        host: str = DEFAULT_HOST,
        bridge_port: int = DEFAULT_BRIDGE_PORT,
        reply_port: int = DEFAULT_REPLY_PORT,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.host = host
        self.bridge_port = bridge_port
        self.reply_port = reply_port
        self.timeout = timeout
        self._ids = itertools.count(1)
        self._pending: dict[int, _Pending] = {}
        self._transport: asyncio.DatagramTransport | None = None
        self._start_lock = asyncio.Lock()

    async def start(self) -> None:
        async with self._start_lock:
            if self._transport is not None:
                return
            # The bridge sends every chunk of a reply in one burst; Windows' default 64 KB receive
            # buffer would drop most of a large dump_patch before we read it.
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RECEIVE_BUFFER_BYTES)
            try:
                sock.bind((self.host, self.reply_port))
            except OSError:
                sock.close()
                raise BridgeError(PORT_IN_USE.format(port=self.reply_port)) from None
            self.reply_port = sock.getsockname()[1]
            loop = asyncio.get_running_loop()
            self._transport, _ = await loop.create_datagram_endpoint(lambda: _ReplyProtocol(self), sock=sock)

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        for pending in self._pending.values():
            if not pending.future.done():
                pending.future.cancel()
        self._pending.clear()

    async def call(self, op: str, args: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        await self.start()
        assert self._transport is not None
        req_id = next(self._ids)
        future = asyncio.get_running_loop().create_future()
        self._pending[req_id] = _Pending(future)
        self._transport.sendto(encode_request(req_id, op, args, self.reply_port), (self.host, self.bridge_port))
        timeout = self.timeout if timeout is None else timeout
        try:
            reply = await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            raise BridgeTimeout(TIMEOUT_HELP.format(timeout=timeout, port=self.bridge_port)) from None
        finally:
            self._pending.pop(req_id, None)
        if not reply.get("ok"):
            raise BridgeError(reply.get("error", "unknown bridge error"))
        return reply.get("result")

    def _on_datagram(self, data: bytes) -> None:
        try:
            chunk = json.loads(data.decode("utf-8"))
            req_id = chunk["id"]
            seq = int(chunk["seq"])
            total = int(chunk["total"])
            body = base64.b64decode(chunk["data"])
        except (ValueError, KeyError, TypeError):
            return  # not ours, or corrupt; the caller will time out
        pending = self._pending.get(req_id)
        if pending is None or pending.future.done():
            return  # late reply to a call that already timed out
        pending.total = total
        pending.parts[seq] = body
        if len(pending.parts) < total:
            return
        whole = b"".join(pending.parts[i] for i in range(total))
        try:
            pending.future.set_result(json.loads(whole.decode("utf-8")))
        except ValueError as e:
            pending.future.set_exception(BridgeError(f"corrupt reply from bridge: {e}"))
