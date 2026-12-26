"""Finish a guarded run from durable data. No model, tools or payment calls here."""
import json
import re
import time

from .db import audit, dumps, now, order_snapshot, ticket_event, ticket_refunded, uid
from .models import ProviderResult
from .refund_request import refund_request


def checkpoint(run, state, step):
    """Called in the last step's write transaction. No intermediate state can authorize an approval."""
    metrics = {**state["metrics"], "durationMs": round((time.monotonic() - state["started"]) * 1000, 2)}
    run.update(evidence=state["evidence"], metrics=metrics, toolCalls=state["tool_calls"],
               refundRequest=state["refund_request"])
    run["checkpoint"] = {
        "version": 1, "guardId": step["id"], "actorId": state["user"]["id"],
        "ticketVersion": state["ticket"]["version"], "orderId": state["ticket"]["orderId"],
        "order": state["order"], "maxRefundCents": state["max_refund"], "intent": state["intent"],
    }


class StaleContext(Exception):
    """A previously valid proposal cannot be used against the current business state."""


def _check_submission(con, tid, run, result):
    # A live, accepted submit_proposal is required. Never invent a submission by
    # replaying the draft or by filling gaps in a partially written tool trace.
    proposal = result["proposal"]
    call = run["toolCalls"][-1]
    if (call["name"] != "submit_proposal" or call["status"] != "completed"
            or call["output"]["accepted"] is not True or ProviderResult.model_validate(call["output"]["proposal"]).model_dump() != result
            or ProviderResult.model_validate(call["arguments"]).model_dump() != result):
        raise ValueError("No matching submission")
    citations = set(proposal["citations"])
    if set(re.findall(r"\[([^\[\]\n]{1,200})\]", result["answer"])) != citations:
        raise ValueError("Inconsistent answer citations")
    if not citations or not citations.issubset(e["chunkId"] for e in run["evidence"]):
        raise ValueError("Missing cited chunk")
    if proposal["action"] == "refund" and not any(
        e["category"] == "refund" and e["chunkId"] in citations for e in run["evidence"]
    ):
        raise ValueError("No refund citation")
    for e in run["evidence"]:
        if type(e["version"]) is not int or not all(isinstance(e[k], str) for k in ("documentId", "chunkId", "category", "text")):
            raise ValueError("Incomplete evidence")
        current = con.execute(
            """SELECT 1 FROM chunks c JOIN documents d ON d.id=c.document_id AND d.version=c.version
               WHERE c.tenant_id=? AND d.tenant_id=? AND c.document_id=? AND c.id=?
               AND c.version=? AND d.category=? AND c.text=?""",
            (tid, tid, e["documentId"], e["chunkId"], e["version"], e["category"], e["text"]),
        ).fetchone()
        if not current:
            raise StaleContext("policy")


def check_approval_source(con, tenant_id, ticket, run):
    """Read raw evidence, not the displayed message. A legacy mismatch stays rejectable."""
    if type(run["ticketVersion"]) is not int or run["ticketVersion"] + 2 != ticket["version"]:
        raise ValueError("Ticket version")
    guard = run["steps"][-1]
    lookup = next((s for s in run["steps"] if s["name"] == "order_lookup"), None)
    if (guard["name"] != "policy_guard" or guard["status"] != "completed" or guard["output"]["guarded"] is not True
            or not lookup or lookup["output"]["order"]["id"] != ticket["order_id"]):
        raise ValueError("Source steps")
    raw = ProviderResult.model_validate(guard["output"]["result"]).model_dump()
    visible = ProviderResult.model_validate({"answer": run["answer"], "proposal": run["proposal"]}).model_dump()
    if any(raw["proposal"][k] != visible["proposal"][k] for k in ("action", "amountCents", "citations")):
        raise ValueError("Action or amount changed")
    _check_submission(con, tenant_id, run, raw)


def _validate(con, row, run):
    cp, guard = run["checkpoint"], run["steps"][-1]
    if (type(cp["version"]) is not int or cp["version"] != 1
            or not isinstance(run["toolCalls"], list) or not isinstance(run["steps"], list)
            or not isinstance(run["evidence"], list) or not isinstance(run["refundRequest"]["mode"], str)
            or not isinstance(cp["intent"], str)
            or type(cp["ticketVersion"]) is not int or type(run["ticketVersion"]) is not int
            or type(cp["maxRefundCents"]) is not int or not isinstance(cp["guardId"], str)
            or cp["guardId"] != guard["id"] or guard["name"] != "policy_guard"
            or guard["status"] != "completed" or guard["output"]["guarded"] is not True
            or run["status"] != "running" or run["id"] != row["id"] or run["ticketId"] != row["ticket_id"]
            or cp["actorId"] != row["created_by"] or cp["ticketVersion"] != run["ticketVersion"]):
        raise ValueError("Checkpoint binding")
    result = ProviderResult.model_validate(guard["output"]["result"]).model_dump()
    reason = guard["output"]["termination_reason"]
    if reason in {"proposal_submitted", "final_response"} and run["toolCalls"][-1]["source"] not in {"demo", "model"}:
        raise ValueError("Unknown proposal source")
    tid = row["tenant_id"]
    user = con.execute("SELECT id,name,tenant_id AS tenantId FROM users WHERE id=? AND tenant_id=?",
                       (row["created_by"], tid)).fetchone()
    ticket = con.execute("SELECT * FROM tickets WHERE id=? AND tenant_id=?", (row["ticket_id"], tid)).fetchone()
    # Starting a run advances the original ticket version by exactly one.
    if (not user or not ticket or ticket["status"] != "open" or ticket["latest_run_id"] != row["id"]
            or ticket["version"] != cp["ticketVersion"] + 1 or ticket["order_id"] != cp["orderId"]):
        raise StaleContext("ticket_or_actor")
    proposal = result["proposal"]
    if proposal["action"] != "refund" and proposal["amountCents"] != 0:
        raise ValueError("Non-refund amount")
    if proposal["action"] == "abstain":
        return user, result, reason

    _check_submission(con, tid, run, result)
    current = order_snapshot(con, tid, ticket["order_id"])
    if current["order"] != cp["order"]:
        raise StaleContext("order")
    if cp["intent"] == "refund" and current["max_refund"] != cp["maxRefundCents"]:
        raise StaleContext("refund_limit")
    if proposal["action"] == "refund":
        if ticket_refunded(con, tid, row["ticket_id"], ticket["order_id"]):
            raise StaleContext("ticket_already_refunded")
        if not refund_request(ticket).permits(proposal["amountCents"], current["max_refund"], current["order"]):
            raise StaleContext("refund_request")
        if cp["intent"] != "refund" or not 0 < proposal["amountCents"] <= current["max_refund"]:
            raise ValueError("Invalid refund")
    return user, result, reason


def _fail(con, row, run, actor, reason, error):
    run.pop("checkpoint", None)
    run.update(status="failed", completedAt=now(), terminationReason=reason, error=error)
    for key in ("steps", "toolCalls", "evidence"):
        if not isinstance(run.get(key), list):
            run[key] = []
        for record in run[key]:
            if isinstance(record, dict) and record.get("status") == "running":
                record.update(status="failed", completedAt=now(), output={"error": error["code"]})
    con.execute("UPDATE runs SET status='failed',payload=? WHERE id=?", (dumps(run), row["id"]))
    action = "agent.interrupted" if reason == "process_interrupted" else "agent.failed"
    detail = {"runId": row["id"], "reason": reason, "errorType": error.get("type", error["code"])}
    audit(con, actor, action, "run", row["id"], detail)
    ticket_event(con, actor, row["ticket_id"], action, detail)
    return run


def _display_result(run, result, reason):
    """Keep free-form model claims in the trace. Present a snapshot of this run only."""
    proposal = result["proposal"]
    action = proposal["action"]
    if action == "refund":
        cents = proposal["amountCents"]
        message = f"本次申请模拟退款 {cents // 100}.{cents % 100:02d} 元，生成方案时已提交独立审批，尚未退款。"
        why = "请核对客户原话、申请金额、签收日期和政策依据，再决定是否批准。"
    elif ((run["checkpoint"]["intent"] == "refund" or run["refundRequest"]["mode"] == "declined")
          and reason in {"proposal_submitted", "final_response"}
          and run["toolCalls"] and run["toolCalls"][-1]["source"] == "model"):
        message = "本次仅提供咨询参考，未创建退款审批，未执行退款。" if action == "reply" else "本次已转人工核实，未创建退款审批，未执行退款。"
        why = "请由客服核实客户需求、订单资格与当前政策。"
        if action == "reply":
            # Only the server-controlled refund policy can be used as display text here.
            passages = [e["text"] for e in run["evidence"]
                        if e["category"] == "refund" and e["chunkId"] in proposal["citations"]]
            if passages:
                message += "\n\n" + "\n\n".join(passages)
    else:
        return result
    citations = " ".join(f"[{cid}]" for cid in proposal["citations"])
    run["responseSource"] = "server_refund_summary"
    return {"answer": f"{message} {citations}".strip(), "proposal": {**proposal, "reason": why}}


def _complete(con, row, run, actor, result, reason):
    result = _display_result(run, result, reason)
    proposal = result["proposal"]
    order_id = run.pop("checkpoint")["orderId"]
    run.update(status="completed", completedAt=now(), answer=result["answer"], proposal=proposal, terminationReason=reason)
    if proposal["action"] == "refund":
        approval_id = uid("approval")
        run["approvalId"] = approval_id
        con.execute("""INSERT INTO approvals(id,tenant_id,ticket_id,run_id,order_id,status,amount_cents,reason,requested_by,created_at)
                       VALUES(?,?,?,?,?,'pending',?,?,?,?)""",
                    (approval_id, row["tenant_id"], row["ticket_id"], row["id"], order_id,
                     proposal["amountCents"], proposal["reason"], row["created_by"], now()))
        con.execute("UPDATE tickets SET status='awaiting_approval',updated_at=?,version=version+1 WHERE id=? AND tenant_id=?",
                    (now(), row["ticket_id"], row["tenant_id"]))
        detail = {"runId": row["id"], "approvalId": approval_id, "amountCents": proposal["amountCents"],
                  "requestedBy": row["created_by"]}
        ticket_event(con, actor, row["ticket_id"], "approval.requested", detail)
        audit(con, actor, "approval.requested", "approval", approval_id, detail)
    con.execute("UPDATE runs SET status='completed',payload=? WHERE id=?", (dumps(run), row["id"]))
    audit(con, actor, "agent.completed", "run", row["id"],
          {"action": proposal["action"], "provider": run["provider"], "evidenceCount": len(run["evidence"])})
    ticket_event(con, actor, row["ticket_id"], "agent.completed",
                 {"runId": row["id"], "action": proposal["action"], "terminationReason": reason})
    return run


def settle(db, run_id, *, trigger=None, failure=None, started=None):
    """Read before retrying: the previous commit may have succeeded without a reply."""
    with db.connect(write=True) as con:
        row = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        try:
            run = json.loads(row["payload"])
        except json.JSONDecodeError:
            run = None
        if not isinstance(run, dict):
            # Keep the source id for diagnostics even for a malformed imported payload.
            run = {"id": run_id, "ticketId": row["ticket_id"], "evidence": [], "approvalId": None,
                   "proposal": None, "answer": "", "checkpoint": {}}
        if row["status"] != "running":
            return run
        if started is not None and run.get("metrics"):
            run["metrics"]["durationMs"] = round((time.monotonic() - started) * 1000, 2)
        actor = {"tenantId": row["tenant_id"], "id": "system", "name": "CaseDesk recovery"}
        if failure and not (trigger == "write_retry" and "checkpoint" in run):
            user, reason, error = failure
            return _fail(con, row, run, user, reason, error)
        if "checkpoint" not in run:
            return _fail(con, row, run, actor, "process_interrupted", {
                "code": "PROCESS_INTERRUPTED", "message": "服务中断时尚无完整校验结果，请使用新的运行键重试。"})
        try:
            user, result, reason = _validate(con, row, run)
        except StaleContext as exc:
            return _fail(con, row, run, actor, "context_changed", {
                "code": "CONTEXT_CHANGED", "type": str(exc),
                "message": "工单、政策、订单或退款额度已变化，旧方案未提交。请刷新后重新运行。"})
        except (KeyError, IndexError, TypeError, ValueError):
            return _fail(con, row, run, actor, "checkpoint_invalid", {
                "code": "CHECKPOINT_INVALID", "message": "校验记录不完整或不兼容，未提交方案。请重新运行。"})
        if trigger:
            run["recovery"] = {"trigger": trigger, "guardId": run["checkpoint"]["guardId"], "recoveredAt": now()}
            detail = {"runId": run_id, "requestedBy": user["id"], **run["recovery"]}
            audit(con, actor, "agent.recovered", "run", run_id, detail)
            ticket_event(con, actor, row["ticket_id"], "agent.recovered", detail)
        return _complete(con, row, run, actor if trigger else user, result, reason)
