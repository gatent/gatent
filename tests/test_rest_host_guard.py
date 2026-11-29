"""Regression: the unauthenticated local REST API refuses DNS-rebinding and
cross-site browser requests, and still serves loopback clients."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from gatent.protocols.rest.host_guard import LOOPBACK_HOSTS, allowed_hosts_from_env, parse_host
from gatent.protocols.rest.server import create_app


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.delenv("GATENT_ALLOWED_HOSTS", raising=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8200") as c:
        yield c


@pytest.mark.parametrize("host", ["127.0.0.1:8200", "localhost:8200", "[::1]:8200", "LOCALHOST"])
def test_loopback_host_served(client, host):
    assert client.get("/v1/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["attacker.example", "attacker.example:8200",
                                  "127.0.0.1.attacker.example", "localhost.evil:8200",
                                  "", "::1", "[::1]x", "127.0.0.1:abc"])
def test_rebinding_host_refused(client, host):
    r = client.get("/v1/modules", headers={"host": host})
    assert r.status_code == 403


@pytest.mark.parametrize("origin", ["https://attacker.example", "null", "file://",
                                    "http://localhost.attacker.example"])
def test_cross_site_origin_refused_before_vault_write(client, origin):
    r = client.post("/v1/auth/profiles", headers={"origin": origin},
                    json={"profile_id": "p", "kind": "api_key", "secrets": {"k": "v"}})
    assert r.status_code == 403


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8200", "http://localhost:3000", "http://[::1]:8200"])
def test_loopback_origin_served(client, origin):
    assert client.get("/v1/health", headers={"origin": origin}).status_code == 200


def test_env_override_and_wildcard(monkeypatch):
    assert allowed_hosts_from_env({}) == LOOPBACK_HOSTS
    assert allowed_hosts_from_env({"GATENT_ALLOWED_HOSTS": " Api.Example , [::1] "}) == ("api.example", "::1")
    monkeypatch.setenv("GATENT_ALLOWED_HOSTS", "api.example")
    with TestClient(create_app(), base_url="http://api.example") as c:
        assert c.get("/v1/health").status_code == 200
        assert c.get("/v1/health", headers={"host": "127.0.0.1"}).status_code == 403
    monkeypatch.setenv("GATENT_ALLOWED_HOSTS", "*")
    with TestClient(create_app(), base_url="http://anything.example") as c:
        assert c.get("/v1/health").status_code == 200


def test_parse_host():
    assert parse_host("Example.COM:80") == "example.com"
    assert parse_host("[::1]") == "::1"
    assert parse_host("a:b:c") is None
