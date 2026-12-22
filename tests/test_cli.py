"""Follow the README from a clean home folder, as a new user would."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest
import yaml

HN = """<table>
<tr class="athing submission" id="11"><td class="title"><span class="titleline">
<a href="https://a.example/">First [story]</a></span></td></tr>
<tr class="athing submission" id="12"><td class="title"><span class="titleline">
<a href="https://b.example/">Second</a></span></td></tr></table>"""


@pytest.fixture
def cli(tmp_path):
    def run(*args, answer=""):
        env = {**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "COLUMNS": "200"}
        return subprocess.run([sys.executable, "-m", "gatent.protocols.cli.main", *args],
                              capture_output=True, text=True, input=answer, env=env, cwd=tmp_path)
    return run


def _edit(tmp_path, name, change):
    path = tmp_path / ".gatent" / "modules" / f"{name}.yaml"
    config = yaml.safe_load(path.read_text())
    change(config)
    path.write_text(yaml.safe_dump(config))


def test_quickstart(cli, site, tmp_path):
    site.html = HN
    assert cli("modules", "init", "news", "--template", "hn-watcher").returncode == 0
    _edit(tmp_path, "news", lambda c: c["navigate"]["steps"][0].update(url=f"{site.url}/page"))
    first = cli("run", "news")
    assert first.returncode == 0, first.stdout + first.stderr
    assert "Events emitted: 2" in first.stdout
    assert "Events emitted: 0" in cli("run", "news").stdout
    assert "First [story]" in cli("events", "tail").stdout
    assert len((tmp_path / "events.jsonl").read_text().splitlines()) == 2


def test_json_template(cli, site, tmp_path):
    cli("modules", "init", "api", "--template", "json-api-watcher")
    _edit(tmp_path, "api", lambda c: c["navigate"]["steps"][0].update(url=f"{site.url}/items"))
    out = cli("run", "api")
    assert "Events emitted: 1" in out.stdout, out.stdout + out.stderr


def test_failed_run_exits_nonzero(cli, tmp_path):
    cli("modules", "init", "down", "--template", "json-api-watcher")
    _edit(tmp_path, "down",
          lambda c: c["navigate"]["steps"][0].update(url="http://127.0.0.1:9/items"))
    assert cli("run", "down").returncode == 1


def test_approve_shows_the_action_and_asks_first(cli, site, tmp_path):
    cli("modules", "init", "buy", "--template", "json-api-watcher")

    def gate(c):
        c["navigate"]["steps"][0].update(method="POST", url=f"{site.url}/buy")
        c["route"][0]["requires_approval"] = True

    _edit(tmp_path, "buy", gate)
    paused = cli("run", "buy", "--payload", '{"item": "tent"}').stdout
    approval_id = paused.split("approvals approve ")[1].split()[0]
    assert approval_id in cli("approvals", "list").stdout

    refused = cli("approvals", "approve", approval_id, answer="n\n")
    assert refused.returncode == 1 and site.requests == []
    assert f"POST {site.url}/buy" in refused.stdout and "tent" in refused.stdout

    assert cli("approvals", "approve", approval_id, answer="y\n").returncode == 0
    assert len(site.sent("POST")) == 1
    assert "Nothing is waiting" in cli("approvals", "list").stdout
