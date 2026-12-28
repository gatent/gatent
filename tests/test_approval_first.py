"""A module that asks for approval must not act first, nor send placeholders."""
import asyncio
import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

from gatent.core.types import Severity

MODULES = pathlib.Path(__file__).parent.parent / "modules"


@pytest.fixture
def site():
    seen = []

    class H(BaseHTTPRequestHandler):
        def _go(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            seen.append((self.command, self.path, body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"confirmation_number": "C1"}).encode())

        do_GET = do_POST = _go

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen
    srv.shutdown()


def _run(tmp_path, steps, approval):
    from gatent.adapters.config_stores.yaml_files import YamlFilesConfigStore
    from gatent.adapters.state_stores.sqlite_store import SqliteStateStore
    from gatent.protocols.shared.engine_factory import build_engine

    (tmp_path / "m.yaml").write_text(yaml.safe_dump({
        "schema_version": 0, "module_version": "0.1.0", "title": "M", "runner": "local_python",
        "navigate": {"steps": steps},
        "extract": {"type": "json_path", "rows_path": "$",
                    "fields": {"c": {"path": "$.confirmation_number"}}},
        "diff": {"identity_fields": ["c"], "emit_on": ["new_record"]},
        "route": [{"match": {"type": "new_record"}, "severity": "critical",
                   "sinks": [], "requires_approval": approval}],
        "sinks": {}, "notifiers": {},
    }))
    engine = build_engine("solo_local")
    engine.config_store = YamlFilesConfigStore(str(tmp_path))
    engine.state_store = SqliteStateStore(str(tmp_path / "g.db"))
    return asyncio.run(engine.run_module("m", {"type": "manual"}))


@pytest.mark.parametrize("step", [
    {"type": "api_call", "method": "POST", "body": {"a": 1}},
    {"type": "api_call", "method": "delete"},
    {"type": "submit_form", "form_data": {"a": "1"}},
])
def test_nothing_is_sent_before_approval(tmp_path, site, step):
    url, seen = site
    r = _run(tmp_path, [{"type": "goto", "url": url}, {**step, "url": url + "/checkout"}], True)
    assert seen == []
    assert r.status.value == "failed" and "approval" in r.error


def test_a_reading_module_may_still_pause_for_approval(tmp_path, site):
    url, seen = site
    r = _run(tmp_path, [{"type": "api_call", "url": url}], True)
    assert [s[0] for s in seen] == ["GET"]
    assert r.error is None


def test_an_action_without_approval_still_works(tmp_path, site):
    url, seen = site
    r = _run(tmp_path, [{"type": "api_call", "method": "POST", "url": url, "body": {"a": 1}}], False)
    assert r.error is None and [s[0] for s in seen] == ["POST"]


def test_unfilled_placeholders_are_not_sent(tmp_path, site):
    url, seen = site
    r = _run(tmp_path, [{"type": "api_call", "method": "POST", "url": url,
                         "body": {"password": "{{ auth.secrets.password }}"}}], False)
    assert seen == []
    assert r.status.value == "failed" and "placeholder" in r.error


def test_bundled_modules_do_not_publish_to_a_shared_topic():
    # An ntfy topic name is its only protection: a name in a public repo is public.
    for f in MODULES.glob("*.yaml"):
        for n in (yaml.safe_load(f.read_text()).get("notifiers") or {}).values():
            if n["type"] == "ntfy":
                assert n["topic"].startswith("$"), f.name


def test_ntfy_topic_comes_from_the_environment(monkeypatch):
    from gatent.adapters.notifiers import ntfy

    sent = []

    class C:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, **k): sent.append(url)

    monkeypatch.setattr(ntfy.httpx, "AsyncClient", C)
    send = lambda: asyncio.run(ntfy.NtfyNotifier().send("x", Severity.INFO, {"topic": "$GATENT_NTFY_TOPIC"}))
    monkeypatch.delenv("GATENT_NTFY_TOPIC", raising=False)
    with pytest.raises(Exception, match="GATENT_NTFY_TOPIC"):
        send()
    monkeypatch.setenv("GATENT_NTFY_TOPIC", "mine")
    send()
    assert sent == ["https://ntfy.sh/mine"]
