"""Present a cross-order conflict without claiming the new order was refunded."""
from assist.reuse import MESSAGES

from .agent import AgentWorkflow
from .confirmation import SAME_AMOUNT, SAME_AMOUNT_MESSAGE
from .handoff import StaleContext
from .refund_request import RunTicket


class RequestConflict(StaleContext):
    """Recovery already stops stale proposals; the API can also explain this failure."""

    @property
    def message(self):
        if str(self) == SAME_AMOUNT:
            return SAME_AMOUNT_MESSAGE
        return MESSAGES[str(self)]


class WorkbenchWorkflow(AgentWorkflow):
    def replace_step(self, run_id, step, guarded_state=None):
        # Add provenance only to the durable checkpoint, after any model calls.
        if guarded_state:
            ticket = guarded_state["ticket"]
            if isinstance(ticket, RunTicket) and ticket.source:
                request = {**guarded_state["refund_request"], "confirmation": ticket.source}
                guarded_state = {**guarded_state, "refund_request": request}
        return super().replace_step(run_id, step, guarded_state)

    def draft(self, state):
        try:
            return super().draft(state)
        except RequestConflict as conflict:
            return {
                "result": self.abstain(conflict.message),
                "termination_reason": str(conflict),
            }
