"""Read-only second opinion using the current ticket, order and signed-off policies."""
from .cards import render
from .catalog import read
from .topics import route


def preview(con, tenant_id, ticket_id):
    context = read(con, tenant_id, ticket_id)
    if context is None:
        return None
    return render(context, route(context.ticket)).public(context)
