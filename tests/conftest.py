"""A real local website and a real engine, so tests cover the whole path."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import gatent.adapters.all  # noqa: F401
from gatent.adapters.config_stores.yaml_files import YamlFilesConfigStore
from gatent.adapters.registry import registry
from gatent.adapters.state_stores.sqlite_store import SqliteStateStore
from gatent.core import Engine, Module, Profile


class Site:
    def __init__(self):
        self.html = ""
        self.json: object = {"items": [{"id": 1, "name": "one"}]}
        self.requests: list[tuple[str, str, str]] = []  # (method, path, body)

    def sent(self, method: str) -> list[tuple[str, str, str]]:
        return [r for r in self.requests if r[0] == method]


@pytest.fixture
def site():
    state = Site()

    class Handler(BaseHTTPRequestHandler):
        def _reply(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
            state.requests.append((self.command, self.path, body))
            is_page = self.path.startswith("/page")
            data = (state.html if is_page else json.dumps(state.json)).encode()
            self.send_response(200)
            self.send_header("content-type", "text/html" if is_page else "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = _reply

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}"
    yield state
    server.shutdown()


@pytest.fixture
def engine(tmp_path):
    return Engine(
        registry=registry,
        profile=Profile("solo_local", "local_python", "sqlite", "yaml_files", "keychain"),
        config_store=YamlFilesConfigStore(str(tmp_path / "modules")),
        state_store=SqliteStateStore(str(tmp_path / "state" / "gatent.db")),
        vault=None,
    )


@pytest.fixture
def add_module(engine, site, tmp_path):
    async def add(module_id="m", steps=None, approval=False, **extra):
        config = {
            "schema_version": 0,
            "module_version": "0.1.0",
            "title": "Test module",
            "navigate": {"steps": steps or [{"type": "api_call", "url": f"{site.url}/items"}]},
            "extract": {
                "type": "json_path",
                "rows_path": "$.items[*]",
                "fields": {"id": {"path": "$.id"}, "name": {"path": "$.name"}},
            },
            "diff": {"identity_fields": ["id"]},
            "route": [{"sinks": ["out"], "requires_approval": approval}],
            "sinks": {"out": {"type": "json_lines", "path": str(tmp_path / "out.jsonl")}},
            "notifiers": {},
            **extra,
        }
        await engine.config_store.save(
            Module(module_id, 0, "0.1.0", config["title"], "", [], config)
        )

    return add


@pytest.fixture
def delivered(tmp_path):
    def read():
        path = tmp_path / "out.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    return read
