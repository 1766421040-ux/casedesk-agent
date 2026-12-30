"""Record an agent's transcription. This does not authenticate a customer."""
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import json
import re
import unicodedata

from app.db import event_json as raw_event, ticket_event as append_event
from assist.reuse import REUSED


SAME_AMOUNT = "confirmation_amount_reused"
SAME_AMOUNT_MESSAGE = "本工单曾为另一笔订单退过相同金额。请转人工核实，确认是两笔不同的申请后另建工单。"

# One exact line. Normalizing near misses would silently turn an ordinary note
# into a new request. The wider marker below only prevents a fallback approval.
_ORDER = r"(?P<order>[A-Z][A-Z0-9]{1,31}-[0-9]{4,})"
_AMOUNT = r"(?P<yuan>0|[1-9][0-9]{0,4})\.(?P<fen>[0-9]{2})"
_ZH = re.compile(rf"我确认本次申请给订单 {_ORDER} 退款 {_AMOUNT} 元。")
_EN = re.compile(rf"I confirm a refund of CNY {_AMOUNT} for order {_ORDER}\.")
_TTL = timedelta(hours=24)

# The shared graph accepts only a ticket, never a connection. Row checks during
# approval and restart must read the same SQLite snapshot as the write itself.
transaction = ContextVar("workbench_transaction", default=None)


def reserved(ticket):
    text = unicodedata.normalize("NFKC", ticket["subject"] + "\n" + ticket["description"])
    compact = re.sub(r"[\W_]+", "", text.lower())
    return "我确认本次申请给订单" in compact or "iconfirmarefundofcny" in compact


def _amount(note, order):
    match = _ZH.fullmatch(note) or _EN.fullmatch(note)
    if not match or match["order"] != order:
        return 0
    return 100 * int(match["yuan"]) + int(match["fen"])


def _appended(detail, note):
    changes = detail["changes"]
    if changes.keys() != {"description"}:
        return False
    values = changes["description"]
    return values["after"] == values["before"] + "\n\n补充信息：" + note


def ticket_event(con, user, ticket_id, action, detail):
    # Only this write path may mark the append as a confirmation. Creation,
    # replacement text, pasted separators and old unmarked events never qualify.
    if action == "ticket.updated" and user["role"] == "agent" and detail.get("note"):
        note = detail["note"]
        if _appended(detail, note):
            order = con.execute("SELECT order_id FROM tickets WHERE tenant_id=? AND id=?",
                                (user["tenantId"], ticket_id)).fetchone()[0]
            if _amount(note, order):
                detail = {**detail, "confirmedOrderId": order}
    append_event(con, user, ticket_id, action, detail)


def event_json(row):
    event = raw_event(row)
    detail = event["detail"]
    if event["action"] == "ticket.updated" and "confirmedOrderId" in detail:
        order, note = detail.pop("confirmedOrderId"), detail["note"]
        cents = _amount(note, order)
        if cents and _appended(detail, note):
            expires = datetime.fromisoformat(event["createdAt"]) + _TTL
            detail["confirmation"] = {
                "eventId": event["id"], "ticketVersion": event["ticketVersion"],
                "orderId": order, "amountCents": cents, "note": note,
                "recordedBy": event["actorId"], "recordedByName": event["actorName"],
                "recordedAt": event["createdAt"], "expiresAt": expires.isoformat(),
            }
    return event


def _now():
    return datetime.now(timezone.utc)


def fresh(source):
    if not source:
        return False
    now = _now()
    return datetime.fromisoformat(source["recordedAt"]) <= now < datetime.fromisoformat(source["expiresAt"])


def active(con, ticket):
    """The last business event must be the append. Failed runs can be retried."""
    if con is None or ticket["status"] not in {"open", "awaiting_approval"}:
        return None
    row = con.execute("""
        SELECT * FROM ticket_events
        WHERE tenant_id=? AND ticket_id=? AND action NOT IN
            ('agent.started','agent.failed','agent.interrupted','agent.recovered',
             'agent.completed','approval.requested')
        ORDER BY id DESC LIMIT 1
    """, (ticket["tenant_id"], ticket["id"])).fetchone()
    if not row or row["action"] != "ticket.updated":
        return None
    try:
        detail = event_json(row)["detail"]
        source = detail.get("confirmation")
        if (fresh(source) and source["ticketVersion"] <= ticket["version"]
                and source["orderId"] == ticket["order_id"]
                and detail["changes"]["description"]["after"] == ticket["description"]):
            return source
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return None


def checkpoint_source(con, ticket):
    """Approval and restart must use the same recording as the guarded proposal."""
    source = active(con, ticket)
    if not source:
        return None
    row = con.execute("""
        SELECT payload FROM runs WHERE id=? AND tenant_id=? AND ticket_id=?
    """, (ticket["latest_run_id"], ticket["tenant_id"], ticket["id"])).fetchone()
    try:
        run = json.loads(row[0])
        request = run["refundRequest"]
        if (request["mode"] == "exact" and request["requestedCents"] == source["amountCents"]
                and request["confirmation"] == source and run["ticketVersion"] >= source["ticketVersion"]):
            return source
    except (KeyError, TypeError, ValueError):
        return None
    return None


def rebind_issue(con, tenant_id, ticket_id, order_id, issue):
    """A recorded request can replace reused words, never an unknown old source."""
    if issue not in (None, REUSED):
        return issue
    paid = con.execute("""
        SELECT t.*, r.amount_cents AS paid_cents
        FROM tickets t
        JOIN approvals a ON a.tenant_id=t.tenant_id AND a.ticket_id=t.id
        JOIN refunds r ON r.tenant_id=a.tenant_id AND r.approval_id=a.id AND r.order_id=a.order_id
        WHERE t.tenant_id=? AND t.id=? AND t.order_id=? AND r.order_id<>t.order_id
    """, (tenant_id, ticket_id, order_id)).fetchall()
    if not paid:
        return issue
    source = active(con, paid[0])
    if not source:
        return issue
    # A different receipt state at the merchant does not undo the local refund.
    if any(row["paid_cents"] == source["amountCents"] for row in paid):
        return SAME_AMOUNT
    return None
