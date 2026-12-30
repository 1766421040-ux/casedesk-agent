"""A paid request cannot be moved to a different order by relabelling a ticket."""
import re

from .amount import _BOUNDARY, _CONFIRMATION, _normalize, refund_request


REUSED = "refund_request_reused"
UNAVAILABLE = "refund_source_unavailable"
MESSAGES = {
    REUSED: "另一笔订单已按这份申请退款。请转人工核实，补充客户对当前订单的新申请后再提交。",
    UNAVAILABLE: "本工单已为其他订单办理过退款，缺少当时的申请原文。请转人工核实，再为新申请另建工单。",
}
_COURTESY = r"(?:[您你]好|(?:谢谢|感谢|多谢|麻烦|辛苦)(?:[您你]们?)?了?|已确认)"
_POLITE_EDGES = re.compile(rf"^(?:{_COURTESY}|请您?)+|(?:{_COURTESY})+$")


def _key(text):
    # 55.5 and 55.50 are one amount, but 0.15 and 15 are different.
    text = re.sub(r"(?<=[0-9])\.[0-9]+", lambda m: m[0].rstrip("0").rstrip("."), text)
    compact = re.sub(r"[^\w.]|_|(?<![0-9])\.|\.(?![0-9])", "", text)
    return _POLITE_EDGES.sub("", compact)


def _has_new_request(description, order_id, sources):
    """A new title, punctuation or a courtesy note does not create another claim."""
    body = _normalize(description)
    previous = {_normalize(text) for text in sources}
    if _key(body) in {_key(text) for text in previous}:
        return False
    used = {_key(c) for text in previous for c in _BOUNDARY.split(text)}
    for clause in _BOUNDARY.split(body):
        if not clause.strip() or _key(clause) in used or _CONFIRMATION.fullmatch(clause):
            continue
        # Check the new clause on its own. A detached "confirmed" or a new
        # order number in a note cannot borrow the old instruction to pay.
        request = refund_request({"subject": "", "description": clause, "orderId": order_id})
        if request.mode in {"exact", "full", "request"}:
            return True
    return False


def other_order_issue(con, tenant_id, ticket_id, order_id):
    """Inspect every paid order on this ticket, in the caller's existing snapshot."""
    if not order_id:
        return None
    previous = con.execute("""
        SELECT a.id, t.description
        FROM tickets t
        JOIN approvals a ON a.tenant_id=t.tenant_id AND a.ticket_id=t.id
        JOIN refunds r ON r.tenant_id=a.tenant_id AND r.approval_id=a.id AND r.order_id=a.order_id
        WHERE t.tenant_id=? AND t.id=? AND t.order_id=? AND r.order_id<>t.order_id
    """, (tenant_id, ticket_id, order_id)).fetchall()
    if not previous:
        return None
    # The standalone historical database has no input archive. Never rebuild a
    # customer's old words from the current, editable description.
    if not con.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='approval_inputs'").fetchone():
        return UNAVAILABLE
    saved = dict(con.execute("""
        SELECT s.approval_id, s.description
        FROM approval_inputs s JOIN refunds r ON r.approval_id=s.approval_id
            AND r.tenant_id=s.tenant_id AND r.order_id=s.order_id
        WHERE s.tenant_id=? AND s.ticket_id=? AND s.order_id<>?
    """, (tenant_id, ticket_id, order_id)))
    if any(key not in saved for key, _ in previous):
        return UNAVAILABLE
    sources = [saved[key] for key, _ in previous]
    return None if _has_new_request(previous[0][1], order_id, sources) else REUSED
