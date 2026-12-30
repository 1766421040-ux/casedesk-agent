"""Process one explicitly selected, already approved local refund."""
from pathlib import Path
import sqlite3
import time

from app.db import Database, audit
from relay.core import Event, InvalidEntry, Merchant, Outbox, Receipt
from .main import APIError
from .reviews import receipt_view


class Reconciliation:
    def __init__(self, source, clock=time.time):
        self.source = source
        self.clock = clock
        self.merchant = Merchant(Database(str(source.path) + ".merchant.sqlite3"))

    def _read(self, tenant_id, approval_id, refund_id):
        with self.source.connect() as con:
            row = con.execute("""
                SELECT q.*, q.reason AS delivery_reason, f.id AS source_refund,
                       a.status AS approval_status,
                       f.order_id=q.order_id AND a.order_id=q.order_id
                         AND q.ticket_order_id=q.order_id AND f.amount_cents=q.amount_cents
                         AND a.amount_cents=q.amount_cents AS source_matches
                FROM approvals a
                LEFT JOIN refunds f ON f.approval_id=a.id AND f.tenant_id=a.tenant_id
                LEFT JOIN relay_outbox q ON q.refund_id=f.id AND q.tenant_id=f.tenant_id
                WHERE a.tenant_id=? AND a.id=?""", (tenant_id, approval_id)).fetchone()
        if not row:
            raise APIError(404, "APPROVAL_NOT_FOUND", "找不到该审批记录")
        if (row["approval_status"] != "approved" or row["source_refund"] != refund_id
                or row["approval_id"] != approval_id):
            raise APIError(409, "NO_MATCHING_REFUND", "没有匹配的待核对记录，请刷新审批列表")
        return row

    def _ensure_merchant(self):
        # A missing file is normal only before the first dispatch. Recreating
        # it later would erase the receiver's deduplication history for retries.
        with self.source.connect() as con:
            started = con.execute(
                "SELECT 1 FROM relay_outbox WHERE generation>0 LIMIT 1"
            ).fetchone()
        if not started:
            self.merchant.install()
        elif not Path(self.merchant.db.path).is_file():
            raise APIError(409, "MIRROR_MISSING", "找不到商家记录库，请人工核实，暂不重发")

    def _recheck(self, row):
        # A historical receipt does not prove the merchant data still exists.
        # A read-only check must never silently create a new database or repost.
        if not row["source_matches"] or not Path(self.merchant.db.path).is_file():
            return "mismatch"
        try:
            event = Event.from_row(row)
            expected = Receipt(row["receipt_id"], event)
            actual = self.merchant.lookup_by_id(event.tenant_id, row["receipt_id"])
        except (InvalidEntry, ValueError):
            return "mismatch"
        except (TimeoutError, ConnectionError, sqlite3.DatabaseError):
            return "unknown"
        return "verified" if actual == expected else "mismatch"

    def run(self, user, approval_id, refund_id):
        if user["role"] != "reviewer":
            raise APIError(403, "REVIEWER_REQUIRED", "商家对账需要主管权限")
        tenant_id = user["tenantId"]

        def read():
            return self._read(tenant_id, approval_id, refund_id)

        def record(con, job):
            audit(con, user, "reconciliation." + job["state"], "refund", job["refund_id"], {
                "approvalId": approval_id, "generation": job["generation"],
                "reason": job["reason"], "receiptId": job["receipt_id"],
            })

        row = read()
        if row["state"] == "delivered":
            outcome = self._recheck(row)
        elif row["state"] == "conflict":
            outcome = "conflict"
        else:
            self._ensure_merchant()
            box = Outbox(self.source, clock=self.clock, on_transition=record)
            claim = box.claim(key=(tenant_id, refund_id))
            outcome = box.deliver(claim, self.merchant) if claim else "busy"
            row = read()
            if outcome in {"busy", "stale"} and row["state"] == "delivered":
                outcome = self._recheck(row)
            elif row["state"] == "conflict":
                outcome = "conflict"
        return {"outcome": outcome, "receipt": receipt_view(row, self.clock())}

