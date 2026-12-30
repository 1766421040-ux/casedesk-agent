"""The live graph, recovery transaction and decision endpoint share this check."""
import sqlite3

from app.refund_request import RefundRequest
from assist.amount import refund_request as ordinary_request

from .confirmation import checkpoint_source, fresh, reserved, transaction


class RunTicket(dict):
    """Keep the event outside customer fields and the serialized provider prompt."""

    def __init__(self, ticket, source):
        super().__init__(ticket)
        self.source = source


def refund_request(ticket):
    if not reserved(ticket):
        return ordinary_request(ticket)
    source = None
    if isinstance(ticket, RunTicket):
        source = ticket.source
        if source and (ticket["orderId"] != source["orderId"] or ticket["version"] < source["ticketVersion"]
                       or not ticket["description"].endswith("\n\n补充信息：" + source["note"])):
            source = None
    elif isinstance(ticket, sqlite3.Row):
        source = checkpoint_source(transaction.get(), ticket)
    if not fresh(source):
        return RefundRequest("unclear")
    return RefundRequest("exact", source["amountCents"])
