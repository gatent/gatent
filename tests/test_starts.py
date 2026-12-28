"""Gatent must start: every module imports alone, and one full run works."""
import asyncio
import pkgutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import gatent

MODULES = ["gatent"] + [
    m.name
    for m in pkgutil.walk_packages(gatent.__path__, "gatent.")
    if m.name != "gatent.deploy"  # needs a Modal account context
]


@pytest.mark.parametrize("name", MODULES)
def test_module_imports_in_a_fresh_process(name):
    # Fresh process on purpose: import order hides circular imports.
    r = subprocess.run([sys.executable, "-c", f"import {name}"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]


def test_cli_starts():
    r = subprocess.run(
        [sys.executable, "-c", "from gatent.protocols.cli.main import cli; cli(['--help'])"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0 and "modules" in r.stdout, r.stderr[-800:]


def test_full_run_reports_a_change_once(tmp_path, monkeypatch):
    page = {"status": "In Review"}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = f'<div class="b"><i class="n">Book</i><i class="s">{page["status"]}</i></div>'.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mods = tmp_path / "modules"
    mods.mkdir()
    out = tmp_path / "out.jsonl"
    (mods / "books.yaml").write_text(f"""
schema_version: 0
module_version: "0.1.0"
title: Books
runner: local_python
navigate:
  steps:
    - type: goto
      url: "http://127.0.0.1:{srv.server_port}/"
extract:
  type: css
  row_selector: "div.b"
  fields:
    name: {{ selector: ".n", attr: text }}
    status: {{ selector: ".s", attr: text }}
diff:
  identity_fields: [name]
  content_fields: [status]
  emit_on: [field_changed]
route:
  - match: {{ type: field_changed }}
    severity: info
    sinks: [archive]
sinks:
  archive: {{ type: json_lines, path: "{out}" }}
""")
    monkeypatch.chdir(tmp_path)
    from gatent.adapters.config_stores.yaml_files import YamlFilesConfigStore
    from gatent.adapters.state_stores.sqlite_store import SqliteStateStore
    from gatent.protocols.shared.engine_factory import build_engine

    engine = build_engine("solo_local")
    engine.config_store = YamlFilesConfigStore(str(mods))
    engine.state_store = SqliteStateStore(str(tmp_path / "g.db"))

    async def go():
        n = []
        for status in ("In Review", "In Review", "Live", "Live"):
            page["status"] = status
            r = await engine.run_module("books", {"type": "manual"})
            assert r.error is None, r.error
            n.append(r.events_emitted)
        return n

    try:
        assert asyncio.run(go()) == [0, 0, 1, 0]
    finally:
        srv.shutdown()
    assert "Live" in out.read_text()
