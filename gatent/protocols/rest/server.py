"""FastAPI app factory."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from gatent import __version__
from gatent.core import GatentError
from gatent.protocols.rest.dependencies import set_engine
from gatent.protocols.rest.host_guard import LoopbackHostGuard
from gatent.protocols.rest.routes import account, auth, events, health, modules, runs
from gatent.protocols.shared.engine_factory import build_engine
from gatent.protocols.shared.error_mapping import map_error


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    set_engine(build_engine())
    yield


async def _gatent_error(request: Request, exc: Exception) -> JSONResponse:
    m = map_error(exc)
    return JSONResponse(status_code=m.http_status, content={"detail": {
        "code": type(exc).__name__,
        "message": m.user_message,
        "class": m.error_class,
        "remediation": m.remediation,
    }})


def create_app() -> FastAPI:
    app = FastAPI(
        title="Gatent API",
        version=__version__,
        description="The web action layer for agents.",
        lifespan=_lifespan,
        openapi_url="/v1/openapi.json",
        docs_url="/v1/docs",
    )
    # solo_local has no auth: refuse DNS-rebinding and cross-site browser
    # requests before any route runs. See host_guard.py.
    app.add_middleware(LoopbackHostGuard)
    app.add_exception_handler(GatentError, _gatent_error)
    app.include_router(health.router, prefix="/v1")
    app.include_router(modules.router, prefix="/v1")
    app.include_router(runs.router, prefix="/v1")
    app.include_router(events.router, prefix="/v1")
    app.include_router(auth.router, prefix="/v1")
    app.include_router(account.router, prefix="/v1")
    return app


app = create_app()
