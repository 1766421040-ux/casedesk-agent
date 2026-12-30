"""Read a bounded page, excluding model drafts, raw tool calls and customer edits."""
import json
import math

from app.db import approval_json
from .confirmation import event_json


_JOINS = """
    FROM approvals a
    JOIN tickets t ON t.id=a.ticket_id AND t.tenant_id=a.tenant_id
    LEFT JOIN approval_inputs s ON s.approval_id=a.id AND s.tenant_id=a.tenant_id
                               AND s.ticket_id=a.ticket_id AND s.order_id=a.order_id
    LEFT JOIN refunds f ON f.approval_id=a.id AND f.tenant_id=a.tenant_id
    LEFT JOIN relay_outbox q ON q.tenant_id=f.tenant_id AND q.refund_id=f.id
"""
_COLUMNS = """
    a.*, t.order_id AS current_order, s.subject, s.customer_name, s.description,
    t.subject AS current_subject, t.description AS current_description,
    t.customer_name AS current_customer, f.id AS refund_id,
    q.state, q.generation, q.lease_until, q.receipt_id, q.reason AS delivery_reason
"""


def receipt_view(row, timestamp):
    if not row["refund_id"] or not row["state"]:
        return None  # No synthetic queue entries for pre-upgrade refunds.
    return {
        "refundId": row["refund_id"], "state": row["state"],
        "generation": row["generation"], "reason": row["delivery_reason"],
        "receiptId": str(row["receipt_id"]) if row["receipt_id"] else None,
        "retryAfter": max(0, math.ceil(row["lease_until"] - timestamp))
        if row["lease_until"] is not None else 0,
    }


def _read_source(row):
    try:
        run = json.loads(row["payload"])
        proposal = run["proposal"]
        if (row["run_status"] != "completed" or run["status"] != "completed"
                or run["id"] != row["run_id"] or run["approvalId"] != row["id"]
                or run["ticketId"] != row["ticket_id"] or proposal["action"] != "refund"
                or proposal["amountCents"] != row["amount_cents"]):
            return None
        evidence = [
            {key: item[key] for key in ("chunkId", "title", "version", "text")}
            for item in run["evidence"] if item["chunkId"] in proposal["citations"]
        ]
        if not evidence:
            return None
        source = {
            "evidence": evidence,
            "requestMode": (run.get("refundRequest") or {}).get("mode"),
            "requestedCents": (run.get("refundRequest") or {}).get("requestedCents"),
            "recoveredAt": (run.get("recovery") or {}).get("recoveredAt"),
        }
        recording = (run.get("refundRequest") or {}).get("confirmation")
        if recording is not None:
            if (recording["orderId"] != row["order_id"] or recording["amountCents"] != row["amount_cents"]
                    or type(recording["eventId"]) is not int or not 0 < recording["eventId"] < 2**63):
                return None
            source["confirmation"] = recording
        return source
    except (ValueError, KeyError, TypeError, AttributeError):
        # Legacy damage should leave the rest of the queue usable and the
        # affected item rejectable. The decision endpoint still validates it.
        return None


def _item(row, timestamp):
    snapshot = row["subject"] is not None
    # Historical decisions had no archive. Never label today's ticket as the
    # original request. A legacy pending item is still locked against API edits.
    current = not snapshot and row["status"] == "pending"
    return {
        **approval_json(row),
        "subject": row["current_subject"] if current else row["subject"],
        "description": row["current_description"] if current else row["description"],
        "customerName": row["current_customer"] if current else row["customer_name"],
        "archived": snapshot,
        "currentOrderId": row["current_order"],
        "source": _read_source(row),
        "receipt": receipt_view(row, timestamp),
    }


def _check_recordings(con, tenant_id, items):
    # A single lookup per page. Do not display actor details from a mutable run
    # unless they still match the original append, even after a ticket is edited.
    recorded = [item for item in items if "confirmation" in (item["source"] or {})]
    if not recorded:
        return
    ids = [item["source"]["confirmation"]["eventId"] for item in recorded]
    rows = con.execute(f"""
        SELECT * FROM ticket_events WHERE tenant_id=? AND action='ticket.updated'
            AND id IN ({','.join('?' for _ in ids)})
    """, (tenant_id, *ids))
    originals = {(r["ticket_id"], r["id"]): event_json(r)["detail"].get("confirmation") for r in rows}
    for item in recorded:
        source = item["source"]["confirmation"]
        if source != originals.get((item["ticketId"], source["eventId"])):
            item["source"] = None


def read_page(db, tenant_id, status, query, limit, offset, clock):
    conditions, params = ["a.tenant_id=?"], [tenant_id]
    if status == "unmatched":
        conditions.append("q.state IN ('ready', 'leased', 'conflict')")
    elif status:
        conditions.append("a.status=?")
        params.append(status)
    if query:
        conditions.append("""(instr(lower(a.order_id), ?) OR instr(lower(a.id), ?)
            OR instr(lower(f.id), ?) OR instr(lower(s.subject), ?)
            OR instr(lower(s.customer_name), ?) OR instr(lower(a.ticket_id), ?))""")
        params.extend([query.lower()] * 6)
    where = " WHERE " + " AND ".join(conditions)
    with db.connect() as con:
        total = con.execute("SELECT COUNT(*)" + _JOINS + where, params).fetchone()[0]
        rows = con.execute(
            "SELECT " + _COLUMNS + ", r.payload, r.status AS run_status " + _JOINS + """
            LEFT JOIN runs r ON r.id=a.run_id AND r.tenant_id=a.tenant_id
                AND r.ticket_id=a.ticket_id AND r.created_by=a.requested_by"""
            + where + " ORDER BY a.created_at DESC, a.id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        timestamp = clock()
        items = [_item(row, timestamp) for row in rows]
        _check_recordings(con, tenant_id, items)
    return {"items": items, "total": total, "limit": limit, "offset": offset}

