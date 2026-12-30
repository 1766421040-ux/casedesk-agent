"""Compose demo replies before tool submission, using this run's own evidence."""
from assist import read, render, route
from assist.catalog import REVIEWED
from assist.topics import TOPICS

from .agent import AgentWorkflow
from .guard import WorkbenchWorkflow


def _changed_policy(passages):
    # Quote the actual revised policy, never the example text for its previous
    # edition. Keep the excerpt within the provider's answer size limit.
    excerpts = [
        f"{p['text'][:900]}{'（节选）' if len(p['text']) > 900 else ''} [{p['chunkId']}]"
        for p in passages[:4]
    ]
    reason = "政策已更新，请先核对新条款再答复客户。"
    return {
        "answer": "\n\n".join([reason, *excerpts]),
        "proposal": {
            "action": "abstain", "amountCents": 0, "reason": reason,
            "citations": [p["chunkId"] for p in passages[:4]],
        },
    }


def _compose(db, candidate, state):
    # Never convert a reply into a refund, or rewrite an existing application.
    if candidate["proposal"]["action"] != "reply":
        return candidate
    ticket = state["ticket"]
    topic = route(ticket)
    if topic == "apply":
        return candidate

    with db.connect() as con:
        con.execute("PRAGMA query_only=ON")
        context = read(con, state["user"]["tenantId"], ticket["id"])
    if (context is None or context.order != state["order"] or context.ceiling != state["max_refund"]
            or any(context.ticket[k] != ticket[k] for k in ("subject", "description", "orderId"))):
        return AgentWorkflow.abstain("工单或订单已变动，请刷新并重新核实。")

    category = TOPICS[topic].category
    passages = [p for p in state["evidence"] if p["category"] == category]
    if category and category not in context.policies and passages:
        return _changed_policy(passages)
    card = render(context, topic)
    if card.kind == "manual":
        return AgentWorkflow.abstain(card.text)
    expected = dict(zip(context.policies[category], REVIEWED[category], strict=True))
    visible = {p["chunkId"]: p["text"] for p in passages}
    if (card.kind != "reply" or not card.citations
            or any(key not in expected or expected[key] != visible.get(key)
                   for key in card.citations)):
        return AgentWorkflow.abstain("本次检索没有找到完整的政策依据，请转人工核实。")
    citations = " ".join(f"[{key}]" for key in card.citations)
    return {
        "answer": f"{card.text} {citations}",
        "proposal": {
            "action": "reply", "amountCents": 0, "citations": list(card.citations),
            "reason": f"已核对{TOPICS[card.topic].title}，请客服确认草稿后再回复。",
        },
    }


class DemoWorkflow(WorkbenchWorkflow):
    def intake(self, state):
        result = super().intake(state)
        # Only select the policy to retrieve. Keep the declined request intact
        # for the amount, submission and recovery checks.
        if (not result["injection_flag"] and result["intent"] == "unknown"
                and result["refund_request"]["mode"] == "declined"
                and route(state["ticket"]) == "approval"):
            result["intent"] = "refund"
        return result

    def retrieve(self, state):
        result = super().retrieve(state)
        if state["injection_flag"]:
            return result
        # A customer may ask about a receipt or parcel without using the
        # vocabulary in the policy. Search at most one more category, through
        # the same scoped and logged tool. Never change the original intent.
        category = TOPICS[route(state["ticket"])].category
        if not category or any(p["category"] == category for p in state["evidence"]):
            return result
        query = {"shipping": "配送", "invoice": "发票", "warranty": "质保", "refund": "退款"}
        self.call_tool(state, "topic_search", "search_policies", {
            "category": category, "query": query[category],
        }, "demo")
        return self.context_update(state)

    def demo_result(self, state):
        return _compose(self.db, super().demo_result(state), state)


def configure_workflow(app):
    # The shared API closes over its workflow and calls execute on each request.
    # Delegate only on this instance, before the service accepts any requests.
    original = app.state.workflow
    if type(original) is AgentWorkflow:
        workflow = DemoWorkflow if original.settings.provider == "demo" else WorkbenchWorkflow
        current = workflow(original.db, original.settings)
        original.execute = current.execute
        app.state.workflow = current
