"""Mount the handover API on a fresh app. No edits to the recorded workbench."""

from contextlib import asynccontextmanager
from pathlib import Path
import time

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import Field, StrictInt

from workbench import create_app as workbench_app
from workbench.models import StrictModel

from .store import Handover, Limits

ROOT = Path(__file__).resolve().parent


class Capture(StrictModel):
    q: str = Field(default="", max_length=180, pattern=r"^[^\x00]*$")
    requestId: str = Field(min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    recipientId: str | None = Field(default=None, min_length=1, max_length=100)
    previousId: str | None = Field(default=None, min_length=1, max_length=100)


class Ack(StrictModel):
    ticketId: str = Field(min_length=1, max_length=100)
    version: StrictInt = Field(ge=1)


def create_app(settings=None, *, clock=time.time, limits=Limits(), temporary_demo=False):
    app = workbench_app(settings)
    service = Handover(app.state.db, clock=clock, limits=limits)
    app.state.shiftboard = service
    lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def with_shiftboard(server):
        async with lifespan(server) as state:
            service.install()
            yield state

    app.router.lifespan_context = with_shiftboard
    # Reuse the workbench's current-user dependency, including its token expiry.
    me, = (r.endpoint for r in app.routes if getattr(r, "path", "") == "/api/me" and "GET" in r.methods)

    def account(session=Depends(me)):
        return session["user"]

    router = APIRouter(prefix="/api/shiftboard", tags=["有版本的交班清单"])

    @router.get("")
    def inbox(user=Depends(account)):
        return service.inbox(user)

    @router.post("")
    def capture(request: Capture, user=Depends(account)):
        return service.capture(user, request)

    @router.get("/{scan}")
    def page(scan: str, offset: int = Query(0, ge=0, le=2**31-1),
             limit: int = Query(8, ge=1, le=50), user=Depends(account)):
        return service.page(user, scan, offset, limit)

    @router.post("/{scan}/checks")
    def check(scan: str, request: Ack, user=Depends(account)):
        return service.acknowledge(user, scan, request.ticketId, request.version)

    @app.get("/", include_in_schema=False)
    def desk():
        markup = (ROOT / "desk.html").read_text(encoding="utf-8")
        if temporary_demo:
            markup = markup.replace('data-mode="standard"', 'data-mode="sandbox"', 1)
        return HTMLResponse(markup)

    @app.get("/replay", include_in_schema=False)
    def replay():
        return FileResponse(ROOT / "replay.html", media_type="text/html")

    app.include_router(router)
    return app
