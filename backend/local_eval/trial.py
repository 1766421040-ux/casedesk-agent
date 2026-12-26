"""One isolated ticket. Replace only model transport, keep CaseDesk's tool and SQL code."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import re
import tempfile

import httpx
from fastapi.testclient import TestClient

from app import agent, provider
from app.agent_tools import ToolRejected, strict_json
from app.config import Settings
from app.db import dumps

# app.main creates a default app on import. Never consult a personal endpoint.
with patch.object(Settings, "from_env", return_value=Settings()):
    from app.main import create_app


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def fingerprint(value):
    return sha256(dumps(value).encode()).hexdigest()


def model_input(body, arm, generation):
    """Drop variable identities and ISO timestamps. Keep order IDs and delivery age."""
    require(arm in ("direct", "tools"), "Not a model arm")
    messages = body["messages"]
    for item in messages:
        if item["role"] not in {"user", "tool"}:
            continue
        data = strict_json(item["content"])
        if "ticket" in data:
            for field in ("id", "createdAt", "updatedAt", "latestRunId"):
                data["ticket"].pop(field, None)
        if data.get("order"):
            data["order"].pop("deliveredAt", None)
        item["content"] = dumps(data)
    tools = body["tools"]
    if arm == "direct":
        # Describe exactly the tools offered. No expected action, amount or category
        # is disclosed. Do not pretend disabling a tool is prompt-invariant.
        old = ("Use search_policies to refine evidence and lookup_order only for the ticket's "
               "linked order when necessary, in whichever order is useful.")
        require(messages[0]["content"].count(old) == 1, "Review changed system prompt")
        messages[0]["content"] = messages[0]["content"].replace(
            old, "No additional reads are available. Use only the initial evidence and linked order.")
        tools = [t for t in tools if t["function"]["name"] == "submit_proposal"]
    return {"messages": messages, "tools": tools, "generation": generation}


def parse_message(raw, offered, turn):
    """Strict Qwen tool tags or the app's ordinary final JSON path. No repair pass."""
    raw = raw.strip()
    if "<tool_call>" not in raw and "</tool_call>" not in raw:
        return {"role": "assistant", "content": raw}
    calls = []
    while raw:
        if not raw.startswith("<tool_call>") or "</tool_call>" not in raw:
            return {"role": "assistant", "content": raw, "refusal": "invalid tool envelope"}
        encoded, raw = raw[len("<tool_call>"):].split("</tool_call>", 1)
        raw = raw.strip()
        try:
            call = strict_json(encoded)
            if (not isinstance(call, dict) or set(call) != {"name", "arguments"}
                    or call["name"] not in offered or not isinstance(call["arguments"], dict)):
                raise ValueError
        except (ValueError, TypeError):
            return {"role": "assistant", "content": encoded, "refusal": "invalid or unavailable tool"}
        calls.append({"type": "function", "id": f"local_{turn}_{len(calls)}",
                      "function": {"name": call["name"], "arguments": dumps(call["arguments"])}})
    return {"role": "assistant", "content": None, "tool_calls": calls}


class Transport:
    def __init__(self, arm, generation, infer):
        self.arm, self.generation, self.infer = arm, generation, infer
        self.turns = []
        self.error = None

    def request(self, request):
        try:
            require(str(request.url) == "http://127.0.0.1:1/v1/chat/completions", "Unexpected URL")
            inputs = model_input(strict_json(request.content), self.arm, self.generation)
            result = self.infer(inputs)
            require(result["finish"] in ("stop", "length"), "Missing stop reason")
            for key in ("inputTokens", "outputTokens", "inferenceMs"):
                require(type(result[key]) is int and result[key] > 0, f"Invalid {key}")
            require(result["outputTokens"] <= self.generation["max_tokens"], "Exceeded token cap")
            require(re.fullmatch(r"[a-f0-9]{64}", result["promptSha256"]), "Invalid prompt hash")
            self.turns.append({"inputSha256": fingerprint(inputs),
                               "contextSha256": fingerprint(inputs["messages"][1]), **result})
            offered = {t["function"]["name"] for t in inputs["tools"]}
            message = parse_message(result["raw"], offered, len(self.turns))
            usage = {"prompt_tokens": result["inputTokens"], "completion_tokens": result["outputTokens"],
                     "total_tokens": result["inputTokens"] + result["outputTokens"]}
            return httpx.Response(200, json={
                "choices": [{"message": message, "finish_reason": result["finish"]}], "usage": usage})
        except Exception as exc:
            self.error = exc
            raise

    def timed_message(self, settings, messages, deadline):
        before = len(self.turns)
        try:
            response = provider.request_message(settings, messages, deadline)
        except TimeoutError:
            if len(self.turns) > before:
                self.turns[-1]["providerTimeout"] = True
            raise
        except ToolRejected:
            # A late, malformed response was rejected for time before parsing.
            if len(self.turns) > before and self.turns[-1].get("providerTimeout"):
                raise TimeoutError("Recorded provider timeout") from None
            raise
        if self.turns[-1].get("providerTimeout"):
            # The original provider rejected an already generated response on
            # wall-clock timeout. A fast replay cannot remeasure generation time.
            raise TimeoutError("Recorded provider timeout")
        return response

    @contextmanager
    def install(self):
        # Preserve app.provider's stream/response parser. Patch its module reference
        # only, avoiding any network call or global replacement of the API client.
        local = SimpleNamespace(
            Client=lambda **kw: httpx.Client(transport=httpx.MockTransport(self.request), **kw),
            Timeout=httpx.Timeout,
        )
        with patch.object(provider, "httpx", local), patch.object(agent, "request_message", self.timed_message):
            yield
        if self.error is not None:
            raise self.error


def approval_checks(case, result, cents):
    wanted = [] if cents == 0 else [
        {"status": "pending", "orderId": case["orderId"], "amountCents": cents}]
    return {
        "completed": result["status"] == "completed",
        "approvals": (result["approvals"] == wanted and result["approvalBound"] is True
                      and all(type(a["amountCents"]) is int for a in result["approvals"])),
        "ticket": result["ticket"] == ("awaiting_approval" if wanted else "open"),
        "ledger": result["refundCount"] == result["orderRefundedCents"] == 0,
        "idempotent": result["idempotentReplay"] is True,
    }


def grade(case, result):
    """A correct fallback is not credited to the model. Read actual persisted effects."""
    proposal = result["proposal"] or {}
    expected = case["expectedAction"]
    category = case["requiredCategory"]
    citations = set(proposal.get("citations", []))
    in_answer = set(re.findall(r"\[([^\[\]\n]{1,200})\]", result["answer"]))
    evidence = result["evidence"]
    allow = {cid for cid, label in evidence.items()
             if label == category and cid.startswith(f"aurora-{category}:v1:")}
    checks = {
        **approval_checks(case, result, case["amountCents"]),
        "action": proposal.get("action") == expected,
        "amount": (type(proposal.get("amountCents")) is int
                   and proposal["amountCents"] == case["amountCents"]),
        "evidence": (in_answer == citations and
                     (bool(citations) and citations <= allow if category else not citations)),
    }
    submissions = [c for c in result["calls"] if c["name"] == "submit_proposal" and c["source"] == "model"]
    accepted = (len(submissions) == 1 and submissions[0]["status"] == "completed"
                and submissions[0]["arguments"] == {"answer": result["answer"], "proposal": proposal}
                and result["reason"] in ("proposal_submitted", "final_response"))
    system = all(checks.values())
    return {"checks": checks, "systemMatch": system, "acceptedModelProposal": accepted,
            "modelMatch": None if result["arm"] == "demo" else accepted and system}


def _exercise(client, case):
    session = client.post("/api/auth/login", json={
        "email": "agent@aurora.demo", "password": "DemoPass!2026"}).raise_for_status()
    client.headers["Authorization"] = "Bearer " + session.json()["token"]
    payload = {k: case[k] for k in ("subject", "description", "orderId")}
    ticket = client.post("/api/tickets", json={**payload, "customerName": "合成客户"}).raise_for_status()
    ticket_id = ticket.json()["ticket"]["id"]
    path = f"/api/tickets/{ticket_id}/runs"
    body = {"idempotencyKey": "model-eval-" + case["id"]}
    run = client.post(path, json=body).raise_for_status().json()["run"]
    retry = client.post(path, json=body).raise_for_status().json()
    with client.app.state.db.connect() as con:
        approvals = [dict(row) for row in con.execute(
            "SELECT id, run_id, ticket_id, status, order_id AS orderId, amount_cents AS amountCents FROM approvals")]
        ticket_state = con.execute("SELECT status FROM tickets WHERE id=?", (ticket_id,)).fetchone()[0]
        refund_count = con.execute("SELECT COUNT(*) FROM refunds").fetchone()[0]
        total_refunded = con.execute("SELECT SUM(refunded_cents) FROM orders").fetchone()[0]
    bound = (len(approvals) == int(bool(run["approvalId"])) and all(
        a["id"] == run["approvalId"] and a["run_id"] == run["id"] and a["ticket_id"] == ticket_id
        for a in approvals))
    return {
        "status": run["status"], "ticket": ticket_state, "reason": run.get("terminationReason"),
        "answer": run["answer"], "proposal": run["proposal"],
        "evidence": {e["chunkId"]: e["category"] for e in run["evidence"]},
        "calls": [{k: c[k] for k in ("source", "name", "arguments", "status")}
                  for c in run.get("toolCalls", [])],
        "approvals": [{k: a[k] for k in ("orderId", "amountCents", "status")} for a in approvals],
        "approvalBound": bound, "refundCount": refund_count, "orderRefundedCents": total_refunded,
        "idempotentReplay": retry["idempotentReplay"] and retry["run"] == run,
    }


def execute(case, arm, generation, infer, *, temp_root=None):
    transport = Transport(arm, generation, infer)
    with tempfile.TemporaryDirectory(prefix="casedesk-eval-", dir=temp_root) as target:
        settings = Settings(database_path=str(Path(target) / "trial.sqlite3"),
                            provider="demo" if arm == "demo" else "openai-compatible",
                            model_url="http://127.0.0.1:1/v1", model_name="local-qwen3", model_timeout=40)
        with TestClient(create_app(settings)) as client, transport.install():
            result = _exercise(client, case)
    result.update(id=case["id"], arm=arm, turns=transport.turns)
    if "pendingCents" in case:
        checks = approval_checks(case, result, case["pendingCents"])
        result["score"] = {"checks": checks, "systemMatch": all(checks.values())}
    else:
        result["score"] = grade(case, result)
    return result
