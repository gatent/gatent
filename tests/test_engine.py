"""Watching, input handling, and the bugs that kept v0.1.0 from running."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from gatent.core import ErrorClass, PermanentError, RunStatus
from gatent.protocols.mcp.server import GatentMcpServer

ENTRY_POINTS = [
    "gatent.core", "gatent.adapters", "gatent.adapters.all", "gatent.protocols.cli.main",
    "gatent.protocols.rest.server", "gatent.protocols.mcp.server",
]


@pytest.mark.parametrize("name", ENTRY_POINTS)
def test_imports_first_in_a_fresh_process(name, tmp_path):
    out = subprocess.run([sys.executable, "-c", f"import {name}"], capture_output=True, text=True,
                         env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    assert out.returncode == 0, out.stderr


async def test_reports_new_and_changed_records_once(engine, site, add_module, delivered):
    await add_module()
    assert (await engine.run_module("m")).events_emitted == 1
    assert (await engine.run_module("m")).events_emitted == 0
    site.json = {"items": [{"id": 1, "name": "renamed"}]}
    assert (await engine.run_module("m")).events_emitted == 1
    assert [e["type"] for e in delivered()] == ["new_record", "field_changed"]


async def test_datetime_cast_is_stable_across_runs(engine, site, add_module):
    site.json = {"items": [{"id": 1, "name": "2026-12-22T10:00:00"}]}
    await add_module(transform=[{"operation": "cast", "casts": {"name": "datetime"}}])
    first = await engine.run_module("m")
    assert first.status is RunStatus.SUCCEEDED, first.error
    assert (await engine.run_module("m")).events_emitted == 0


async def test_placeholders_come_from_env_and_declared_input(engine, site, add_module, monkeypatch):
    monkeypatch.setenv("PARK", "100")
    await add_module(
        steps=[{"type": "api_call", "url": f"{site.url}/p/{{{{ park }}}}/{{{{ day | default(1) }}}}"}],
        variables={"park": "$PARK", "day": "$NOT_SET"},
        mcp={"input_schema": {"properties": {"park": {}}}},
    )
    await engine.run_module("m")
    await engine.run_module("m", {"park": "../admin?x=1", "day": "9"})
    assert [p for _, p, _ in site.requests] == ["/p/100/1", "/p/..%2Fadmin%3Fx%3D1/1"]


async def test_missing_placeholder_stops_before_any_request(engine, site, add_module):
    await add_module(steps=[{"type": "api_call", "url": f"{site.url}/{{{{ trigger_payload.id }}}}"}])
    record = await engine.run_module("m")
    assert record.status is RunStatus.FAILED
    assert record.error_class is ErrorClass.USER_ACTION_REQUIRED
    assert site.requests == []


@pytest.mark.parametrize("bad", ["../evil", "a/b", "a\\b", "", ".hidden", "x\n", "C:evil"])
async def test_module_ids_cannot_leave_the_modules_folder(engine, add_module, bad):
    with pytest.raises(PermanentError):
        await add_module(bad)
    with pytest.raises(PermanentError):
        await engine.config_store.load(bad)


def test_rest_reports_bad_and_missing_modules_clearly(engine):
    from gatent.protocols.rest.dependencies import set_engine
    from gatent.protocols.rest.server import create_app

    client = TestClient(create_app(), base_url="http://127.0.0.1")
    set_engine(engine)
    assert client.post("/v1/modules", json={"module_id": "../evil"}).status_code == 400
    assert client.post("/v1/modules/nope/run").status_code == 404
    paths = client.get("/v1/openapi.json").json()["paths"]
    assert not [p for p in paths if "approv" in p]  # approval is for people, at the CLI


async def test_agents_cannot_call_hidden_modules_or_approve(engine, site, add_module):
    await add_module("hidden", mcp_exposed=False)
    await add_module("open", approval=True, steps=[
        {"type": "api_call", "method": "POST", "url": f"{site.url}/buy"}])
    server = GatentMcpServer(engine)
    async with create_connected_server_and_client_session(server.server) as client:
        assert [t.name for t in (await client.list_tools()).tools] == ["open"]
        hidden = json.loads((await client.call_tool("hidden", {})).content[0].text)
        assert hidden["error"]["code"] == "UnknownTool"
        opened = json.loads((await client.call_tool("open", {"approved": True})).content[0].text)
        assert opened["status"] == "awaiting_approval"
    assert site.requests == []
