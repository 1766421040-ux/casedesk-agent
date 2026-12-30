from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field

from app.db import now
from assist import preview

from .main import APIError
from .models import StrictModel
from .reconcile import Reconciliation
from .replies import configure_demo
from .reviews import read_page


class ReconcileRequest(StrictModel):
    refundId: str = Field(min_length=1, max_length=100)


def register(app):
    db = app.state.db
    configure_demo(app)
    app.state.reconciliation = service = Reconciliation(db)
    # The frozen API's auth dependency is local to create_app. Using its actual
    # /me callable as a dependency reuses the same session lookup, with no HTTP.
    me, = (r.endpoint for r in app.routes if r.path == "/api/me" and "GET" in r.methods)

    def current_user(session=Depends(me)):
        return session["user"]

    router = APIRouter(prefix="/api")

    @router.get("/tickets/{ticket_id}/preview")
    def preview_ticket(ticket_id: str, user=Depends(current_user)):
        with db.connect() as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("BEGIN")
            card = preview(con, user["tenantId"], ticket_id)
            if card is None:
                raise APIError(404, "TICKET_NOT_FOUND", "找不到该工单")
            row = con.execute("SELECT version FROM tickets WHERE id=? AND tenant_id=?",
                              (ticket_id, user["tenantId"])).fetchone()
            return {"preview": card, "ticketVersion": row["version"], "checkedAt": now()}

    @router.get("/reviews")
    def reviews(
        q: str = Query(default="", max_length=180),
        status: Literal["pending", "approved", "rejected", "unmatched"] | None = None,
        limit: int = Query(default=8, ge=1, le=24),
        offset: int = Query(default=0, ge=0, le=2**63 - 1),
        user=Depends(current_user),
    ):
        return read_page(db, user["tenantId"], status, q.strip(), limit, offset, service.clock)

    @router.post("/approvals/{approval_id}/reconcile")
    def reconcile(approval_id: str, request: ReconcileRequest, user=Depends(current_user)):
        return service.run(user, approval_id, request.refundId)

    app.include_router(router)
    return app

