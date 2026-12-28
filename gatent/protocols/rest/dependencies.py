"""DI: provides the singleton Engine to routes."""
from __future__ import annotations

import hmac
import os
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.security import HTTPBearer

from gatent.core import Engine

_engine: Optional[Engine] = None
_bearer_scheme = HTTPBearer(auto_error=False)


def set_engine(engine: Engine) -> None:
    global _engine
    _engine = engine


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Engine not initialized; lifespan must run first.")
    return _engine


async def caller_identity(request: Request) -> dict:
    """Refuse by default.

    With GATENT_API_KEY set, every caller must send it as a bearer token.
    Without it, only solo_local answers, and only to this same machine.
    """
    expected = os.environ.get("GATENT_API_KEY", "")
    if expected:
        creds = await _bearer_scheme(request)
        given = creds.credentials if creds else ""
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(401, "Missing or wrong API key")
        return {"kind": "api_key", "user_id": "owner", "tier": "free", "scope": ["*"]}

    if get_engine().profile.name != "solo_local":
        raise HTTPException(503, "GATENT_API_KEY is not set; this server refuses all callers")
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "Set GATENT_API_KEY to accept calls from other machines")
    return {"kind": "user", "user_id": "local", "tier": "free", "scope": ["*"]}
