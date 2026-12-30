from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import Field

from app.db import now
from assist import preview, read, render
from assist.cards import Card, manual

from .confirmation import SAME_AMOUNT, SAME_AMOUNT_MESSAGE, active, rebind_issue, reserved
from .main import APIError
from .models import StrictModel
from .reconcile import Reconciliation
from .guard import RequestConflict
from .replies import configure_workflow
from .reviews import read_page
from . import spot_checks


class ReconcileRequest(StrictModel):
    refundId: str = Field(min_length=1, max_length=100)


def _preview(con, tenant_id, row):
    if not reserved(row):
        return preview(con, tenant_id, row["id"])
    context = read(con, tenant_id, row["id"])
    source = active(con, row)
    if not source:
        return manual("当前没有有效的客户确认记录").public(context)
    # The same policy and order checks apply. Present only the verified sum
    # to the renderer, never the old, potentially contradictory messages.
    ticket = {**context.ticket, "subject": "", "description": f"请退款{source['amountCents']}分"}
    issue = context.other_order_issue
    if not context.prior_approval:
        issue = rebind_issue(con, tenant_id, row["id"], row["order_id"], issue)
    if issue == SAME_AMOUNT:
        card = Card("manual", SAME_AMOUNT_MESSAGE).public(context)
    else:
        card = render(replace(context, ticket=ticket, other_order_issue=issue), "apply").public(context)
    return {**card, "confirmation": source}


def register(app):
    db = app.state.db
    configure_workflow(app)
    app.state.reconciliation = service = Reconciliation(db)
    # The frozen API's auth dependency is local to create_app. Using its actual
    # /me callable as a dependency reuses the same session lookup, with no HTTP.
    me, = (r.endpoint for r in app.routes if r.path == "/api/me" and "GET" in r.methods)

    def current_user(session=Depends(me)):
        return session["user"]

    router = APIRouter(prefix="/api")

    @app.exception_handler(RequestConflict)
    async def request_conflict(request, exc):
        return JSONResponse(status_code=409, content={
            "error": {"code": str(exc).upper(), "message": exc.message},
        })

    @router.get("/tickets/{ticket_id}/preview")
    def preview_ticket(ticket_id: str, user=Depends(current_user)):
        with db.connect() as con:
            row = con.execute("SELECT * FROM tickets WHERE id=? AND tenant_id=?",
                              (ticket_id, user["tenantId"])).fetchone()
            if row is None:
                raise APIError(404, "TICKET_NOT_FOUND", "找不到该工单")
            card = _preview(con, user["tenantId"], row)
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

    spot_checks.register(router, db, current_user)
    app.include_router(router)
    return app
