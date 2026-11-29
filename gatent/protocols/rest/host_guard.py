"""Loopback Host/Origin guard for the local REST API.

`solo_local` has no authentication (see dependencies.caller_identity), so the
only thing keeping other web pages away from the vault and module routes is
that the server listens on 127.0.0.1. That is not enough on its own:

* DNS rebinding: a page on attacker.example re-resolves its own name to
  127.0.0.1 and then makes same-origin requests to this server. The browser
  sends ``Host: attacker.example``.
* Cross-site requests: any page can POST to http://127.0.0.1:8200 and the
  browser sends ``Origin: https://attacker.example``.

This middleware rejects both: the Host header must name a loopback host, and
an Origin header, when present, must be a loopback origin. Non-browser
clients (curl, SDKs, agents) send a loopback Host and no Origin, so they are
unaffected.

Set ``GATENT_ALLOWED_HOSTS`` (comma-separated host names, no ports) to serve
under other names, e.g. behind a reverse proxy. ``*`` disables the guard and
is only appropriate when real authentication is in front of the API.
"""
from __future__ import annotations

import json
import os
from collections.abc import Iterable
from urllib.parse import urlsplit

LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
ENV_VAR = "GATENT_ALLOWED_HOSTS"


def allowed_hosts_from_env(environ: dict | None = None) -> tuple[str, ...]:
    raw = (environ if environ is not None else os.environ).get(ENV_VAR, "")
    hosts = tuple(h.strip().lower().strip("[]") for h in raw.split(",") if h.strip())
    return hosts or LOOPBACK_HOSTS


def parse_host(value: str) -> str | None:
    """Return the host part of a Host header, lowercased, without port/brackets."""
    value = value.strip().lower()
    if not value:
        return None
    if value.startswith("["):  # [v6]:port
        end = value.find("]")
        if end == -1:
            return None
        rest = value[end + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return None
        return value[1:end]
    if value.count(":") > 1:  # bare IPv6 is not a valid Host header
        return None
    host, sep, port = value.partition(":")
    if sep and not port.isdigit():
        return None
    return host or None


class LoopbackHostGuard:
    """Pure ASGI middleware; independent of the installed Starlette version."""

    def __init__(self, app, allowed_hosts: Iterable[str] | None = None) -> None:
        self.app = app
        hosts = tuple(allowed_hosts) if allowed_hosts is not None else allowed_hosts_from_env()
        self.allow_any = "*" in hosts
        self.allowed = frozenset(h.lower().strip("[]") for h in hosts)

    def _ok_host(self, value: str | None) -> bool:
        return value is not None and value in self.allowed

    async def __call__(self, scope, receive, send) -> None:
        if self.allow_any or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        if not self._ok_host(parse_host(headers.get("host", ""))):
            await _reject(scope, send, "invalid host header")
            return
        origin = headers.get("origin")
        if origin is not None:
            parts = urlsplit(origin)
            if parts.scheme not in ("http", "https") or not self._ok_host(
                    (parts.hostname or "").lower() or None):
                await _reject(scope, send, "cross-origin request refused")
                return
        await self.app(scope, receive, send)


async def _reject(scope, send, detail: str) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": 403,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
