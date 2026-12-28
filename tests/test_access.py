"""The REST API refuses strangers, and an MCP client can connect."""
import asyncio
import os
import shutil
import sys

import httpx
import pytest

from gatent.protocols.rest import dependencies as deps
from gatent.protocols.rest import create_app
from gatent.protocols.shared.engine_factory import build_engine


def _all_calls(app):
    paths = app.openapi()["paths"]
    return [
        (method.upper(), path.replace("{", "").replace("}", ""))
        for path, ops in paths.items() for method in ops
        if path != "/v1/health"
    ]


def _status(app, method, path, host, headers=None):
    async def go():
        t = httpx.ASGITransport(app=app, client=(host, 1), raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=t, base_url="http://127.0.0.1") as c:
            return (await c.request(method, path, json={}, headers=headers or {})).status_code
    return asyncio.run(go())


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("GATENT_API_KEY", raising=False)
    monkeypatch.setattr(deps, "_engine", build_engine("solo_local"))
    return create_app()


def test_every_route_refuses_another_machine(app):
    calls = _all_calls(app)
    assert len(calls) >= 8
    assert {c: _status(app, *c, "203.0.113.9") for c in calls} == {c: 403 for c in calls}


def test_every_route_needs_the_key_when_one_is_set(app, monkeypatch):
    monkeypatch.setenv("GATENT_API_KEY", "right")
    calls = _all_calls(app)
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        assert {c: _status(app, *c, "127.0.0.1", headers) for c in calls} == {c: 401 for c in calls}
    assert _status(app, "GET", "/v1/me", "203.0.113.9", {"Authorization": "Bearer right"}) == 200


def test_cloud_without_a_key_refuses_everyone(app, monkeypatch):
    monkeypatch.setattr(deps._engine.profile, "name", "cloud")
    assert _status(app, "GET", "/v1/modules", "127.0.0.1") == 503


def test_local_caller_still_works(app):
    assert _status(app, "GET", "/v1/me", "127.0.0.1") == 200


def test_mcp_client_connects_and_sees_the_modules(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    shutil.copytree(os.path.join(root, "modules"), tmp_path / ".gatent" / "modules")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from gatent.protocols.cli.main import cli; cli(['serve','--mcp-stdio'])"],
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
    )

    async def go():
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            return {t.name for t in (await s.list_tools()).tools}

    assert "rec-gov-availability" in asyncio.run(asyncio.wait_for(go(), 40))
