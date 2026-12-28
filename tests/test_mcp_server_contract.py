"""Regression: the MCP server must start and serve tools on the pinned mcp SDK.

`mcp>=1.0` let a fresh install resolve mcp 2.x, where `Server.list_tools()` no
longer exists, so `gatent serve --mcp-stdio` crashed at construction. The pin
also keeps installs off 1.x releases before 1.30.0 (CVE-2026-115563 /
GHSA-qx49-fqc8-xw99, OAuth client token-endpoint steering).
"""
from __future__ import annotations

import json
from typing import ClassVar

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from gatent.protocols.mcp.server import GatentMcpServer


class _Module:
    module_id = "hn"
    description = "watch hn"
    raw_config: ClassVar[dict] = {}


class _Hidden(_Module):
    module_id = "hidden"
    raw_config: ClassVar[dict] = {"mcp_exposed": False}


class _Status:
    value = "ok"


class _Record:
    run_id = "r1"
    events_emitted = 0
    stage_durations_ms: ClassVar[dict] = {"navigate": 2, "extract": 3}
    status = _Status()


class _ConfigStore:
    async def list_modules(self):
        return [_Module(), _Hidden()]


class _StateStore:
    async def list_events(self, limit: int = 20):
        return []


class _Engine:
    config_store = _ConfigStore()
    state_store = _StateStore()

    def __init__(self):
        self.calls = []

    async def run_module(self, name, trigger):
        self.calls.append((name, trigger))
        return _Record()


@pytest.mark.asyncio
async def test_list_and_call_tools_over_mcp():
    engine = _Engine()
    server = GatentMcpServer(engine)
    async with create_connected_server_and_client_session(server.server) as client:
        tools = await client.list_tools()
        assert [t.name for t in tools.tools] == ["hn"]

        result = await client.call_tool("hn", {"limit": 5})
        body = json.loads(result.content[0].text)
        assert body == {
            "run_id": "r1",
            "status": "ok",
            "events_emitted": 0,
            "events": [],
            "duration_ms": 5,
        }
    assert engine.calls == [("hn", {"type": "manual", "source": "mcp", "limit": 5})]
