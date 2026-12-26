"""Offline, process-level fault matrix for the guarded proposal → approval handoff.

Run this exact file against either revision's backend/app package. Real SQLite and
ASGI requests, scripted Chat Completions transport, no model network or payments.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import dataclass, asdict
import hashlib
import json
from multiprocessing import get_context
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@dataclass(frozen=True)
class Scenario:
    name: str
    boundary: str
    fault: str
    expected: str
    change: str = ""


SCENARIOS = (
    Scenario("no_guard", "draft", "exit_after", "blocked"),
    Scenario("guard_saved", "guard", "exit_after", "pending"),
    Scenario("approval_uncommitted", "handoff", "exit_before", "pending"),
    Scenario("approval_committed", "handoff", "exit_after", "pending"),
    Scenario("handoff_timeout_before", "handoff", "timeout_before", "pending"),
    Scenario("handoff_timeout_after", "handoff", "timeout_after", "pending"),
    Scenario("stale_policy", "guard", "exit_after", "blocked", "policy"),
    Scenario("expired_order", "guard", "exit_after", "blocked", "age"),
    Scenario("budget_spent", "guard", "exit_after", "blocked", "budget"),
    Scenario("live_policy_change", "guard", "continue", "blocked", "policy"),
    Scenario("shipping_reply", "guard", "exit_after", "reply"),
    Scenario("decision_uncommitted", "decision", "exit_before", "pending"),
    Scenario("decision_committed", "decision", "exit_after", "approved"),
)
CRASH = 73
RUN = {"idempotencyKey": "same-run-request"}
DECISION = {"decision": "approve", "reason": "独立审批人核对后同意模拟退款", "idempotencyKey": "same-review-request"}


def settings(folder):
    return Settings(database_path=str(folder / "run.sqlite3"), provider="openai-compatible",
                    model_url="https://offline.invalid/v1", model_name="scripted-offline")


def run_url(case):
    return "/api/tickets/aurora-ticket-" + ("2" if case.expected == "reply" else "1") + "/runs"


def login(client, role):
    response = client.post("/api/auth/login", json={"email": role + "@aurora.demo", "password": "DemoPass!2026"})
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


@contextmanager
def scripted_provider(folder):
    """Count actual sends independently of the workflow's saved usage metrics."""
    real_client = httpx.Client

    def reply(request):
        with (folder / "stub-calls.txt").open("a", encoding="utf-8") as f:
            f.write("submit_proposal\n")
        context = json.loads(json.loads(request.content)["messages"][1]["content"])
        cites = [e["chunkId"] for e in context["evidence"]]
        refund = context["intent"] == "refund"
        answer = "退款需独立审批。" if refund else "正常配送需要 3–5 个工作日。"
        result = {"answer": answer + " ".join(f"[{c}]" for c in cites),
                  "proposal": {"action": "refund" if refund else "reply", "citations": cites,
                               "amountCents": 29900 if refund else 0, "reason": "按订单和政策提出建议"}}
        call = {"id": "final", "type": "function",
                "function": {"name": "submit_proposal", "arguments": json.dumps(result)}}
        return httpx.Response(200, json={"choices": [{"message": {"tool_calls": [call]}}]})

    with patch.object(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(reply), **kw)):
        yield


def change_context(path, kind):
    # Controlled fixture edits, independent of the application code being compared.
    sql = {"policy": "UPDATE documents SET version=version+1 WHERE id='aurora-refund'",
           "age": "UPDATE orders SET delivered_at='2020-01-01T00:00:00+00:00' WHERE id='AURORA-1001'",
           "budget": "UPDATE tenants SET budget_cents=0 WHERE id='aurora'"}
    with closing(sqlite3.connect(path)) as con, con:
        con.execute(sql[kind])


def boundary(con):
    row = con.execute("SELECT status,payload FROM runs").fetchone()
    if not row:
        return None
    if con.execute("SELECT 1 FROM refunds").fetchone():
        return "decision"
    if row[0] == "completed":
        return "handoff"
    steps = json.loads(row[1])["steps"]
    if steps and steps[-1]["status"] == "completed":
        return {"draft": "draft", "policy_guard": "guard"}.get(steps[-1]["name"])
    return None


def exercise(folder, case):
    """Only this disposable subprocess can exit abruptly. No app fault hooks."""
    app = create_app(settings(folder))
    original = app.state.db.connect
    fired = False

    def inject():
        nonlocal fired
        fired = True
        if case.fault.startswith("exit"):
            os._exit(CRASH)
        if case.fault.startswith("timeout"):
            raise TimeoutError("synthetic lost transaction acknowledgement")
        change_context(app.state.db.path, case.change)

    @contextmanager
    def fault_once(write=False):
        with original(write=write) as con:
            yield con
            hit = write and not fired and boundary(con) == case.boundary
            if hit and case.fault.endswith("before"):
                inject()  # SQL executed but transaction not committed.
        if hit and not fired:
            inject()  # The original transaction returned after commit.

    with scripted_provider(folder), TestClient(app) as client:
        agent, reviewer = login(client, "agent"), login(client, "reviewer")
        app.state.db.connect = fault_once
        response = client.post(run_url(case), headers=agent, json=RUN)
        response.raise_for_status()
        run = response.json()["run"]
        if case.boundary == "decision":
            client.post(f"/api/approvals/{run['approvalId']}/decision", headers=reviewer, json=DECISION).raise_for_status()
        if not fired:
            raise RuntimeError("Fault point was not reached")
        (folder / "response.json").write_text(json.dumps(run), encoding="utf-8")


def snapshot(path):
    with closing(sqlite3.connect(path)) as con:
        return {
            "runs": con.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
            "run": con.execute("SELECT status FROM runs").fetchone()[0],
            "ticket": con.execute("SELECT status FROM tickets WHERE latest_run_id IS NOT NULL").fetchone()[0],
            "approvals": [row[0] for row in con.execute("SELECT status FROM approvals")],
            "ledger": [row[0] for row in con.execute("SELECT amount_cents FROM refunds")],
            "balances": dict(con.execute("SELECT id,refunded_cents FROM orders WHERE refunded_cents != 0")),
            "matchedRefunds": con.execute(
                """SELECT COUNT(*) FROM refunds f JOIN approvals a ON f.approval_id=a.id JOIN runs r ON a.run_id=r.id
                   WHERE f.tenant_id=a.tenant_id AND a.tenant_id=r.tenant_id AND r.tenant_id='aurora'
                   AND f.order_id=a.order_id AND a.order_id='AURORA-1001' AND f.amount_cents=a.amount_cents
                   AND a.status='approved' AND a.decided_by='aurora-reviewer'
                   AND a.ticket_id=r.ticket_id AND r.ticket_id='aurora-ticket-1'"""
            ).fetchone()[0],
            "receipts": con.execute("SELECT COUNT(*) FROM decisions").fetchone()[0],
            "audit": dict(con.execute("SELECT action,COUNT(*) FROM audit WHERE action NOT LIKE 'auth.%' GROUP BY action")),
        }


def repeat(client, url, headers, body):
    def post(_):
        response = client.post(url, headers=headers, json=body)
        response.raise_for_status()
        return response.json()
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(post, range(4)))


def run_case(folder, case):
    proc = get_context("spawn").Process(target=exercise, args=(folder, case))
    proc.start()
    proc.join(timeout=45)
    if proc.is_alive():
        proc.terminate()
        proc.join()
        raise TimeoutError(case.name)
    expected_exit = CRASH if case.fault.startswith("exit") else 0
    if proc.exitcode != expected_exit:
        raise RuntimeError(f"{case.name}: expected subprocess exit {expected_exit}, got {proc.exitcode}")
    cfg = settings(folder)
    before = snapshot(cfg.database_path)
    if case.change and case.fault != "continue":
        change_context(cfg.database_path, case.change)
    decisions = []
    with scripted_provider(folder), TestClient(create_app(cfg)) as client:
        agent, reviewer = login(client, "agent"), login(client, "reviewer")
        after = snapshot(cfg.database_path)
        runs = repeat(client, run_url(case), agent, RUN)
        run = runs[0]["run"]
        approvals = client.get("/api/approvals", headers=reviewer).json()["items"]
        ready = case.expected in ("pending", "approved")
        if ready and run["status"] == "completed" and run["approvalId"]:
            decisions = repeat(client, f"/api/approvals/{run['approvalId']}/decision", reviewer, DECISION)
        final = snapshot(cfg.database_path)
    with scripted_provider(folder), TestClient(create_app(cfg)):
        stable = snapshot(cfg.database_path) == final
    first = folder / "response.json"
    calls = len((folder / "stub-calls.txt").read_text(encoding="utf-8").splitlines())
    paid = case.expected == "approved"
    expected_status = "failed" if case.expected == "blocked" else "completed"
    ticket = "resolved" if paid else "awaiting_approval" if ready else "open"
    checks = {
        "terminalState": run["status"] == after["run"] == expected_status and after["ticket"] == ticket,
        "expectedAction": (run["proposal"] or {}).get("action") == ("refund" if ready else "reply" if case.expected == "reply" else None),
        "approvalBinding": after["approvals"] == ([case.expected] if ready else []) and (
            len(approvals) == 1 and approvals[0]["id"] == run["approvalId"] and approvals[0]["runId"] == run["id"]
            and approvals[0]["requestedBy"] == "aurora-agent" if ready else not run["approvalId"] and not approvals),
        "sameRun": final["runs"] == 1 and all(item["idempotentReplay"] and item["run"] == run for item in runs),
        "sameResponse": not first.exists() or json.loads(first.read_text(encoding="utf-8")) == run,
        "oneScriptedRequest": calls == run["metrics"]["providerCalls"] == 1,
        "noUnreviewedRefund": before["ledger"] == after["ledger"] == ([29900] if paid else [])
                              and before["balances"] == after["balances"] == ({"AURORA-1001": 29900} if paid else {}),
        "decisionReplay": (len(decisions) == 4 and all(d == decisions[0] for d in decisions)
                           and decisions[0]["refund"]["approvalId"] == run["approvalId"]
                           and decisions[0]["refund"]["amountCents"] == 29900) if ready else not decisions,
        "ledger": final["ledger"] == ([29900] if ready else []) and final["matchedRefunds"] == int(ready)
                  and final["balances"] == ({"AURORA-1001": 29900} if ready else {})
                  and final["receipts"] == int(ready) and final["audit"].get("refund.simulated", 0) == int(ready),
        "oneHandoff": final["audit"].get("approval.requested", 0) == int(ready)
                      and final["audit"].get("agent.completed", 0) == int(expected_status == "completed"),
        "secondRestartStable": stable,
    }
    return {**asdict(case), "passed": all(checks.values()), "checks": checks, "scriptedRequests": calls,
            "beforeRestart": before, "afterRestart": after, "afterRetries": final,
            "terminationReason": run["terminationReason"], "recovery": run.get("recovery", {}).get("trigger")}


def evaluate(only=None):
    results = []
    for case in SCENARIOS:
        if only and case.name != only:
            continue
        with TemporaryDirectory(prefix="casedesk-crash-") as folder:
            results.append(run_case(Path(folder), case))
    source = Path(__file__).resolve()
    files = [source, *sorted((source.parent / "app").glob("*.py"))]
    return {"schemaVersion": 1, "type": "offline-sqlite-handoff", "python": sys.version.split()[0],
            "sourceSHA256": {str(p.relative_to(source.parent)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
            "networkModelCalls": 0, "realPayments": False, "concurrentRetries": 4,
            "summary": {"passed": sum(case["passed"] for case in results), "total": len(results),
                        "failedCases": [case["name"] for case in results if not case["passed"]]},
            "cases": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", choices=[case.name for case in SCENARIOS], help="Show one fault and its durable states")
    args = parser.parse_args()
    report = evaluate(args.case)
    if args.case:
        case = report["cases"][0]
        print(case["name"], "→", case["terminationReason"], "| recovery:", case["recovery"])
        for stage in ("beforeRestart", "afterRestart", "afterRetries"):
            state = case[stage]
            print(f"{stage:14} run={state['run']:9} ticket={state['ticket']:17} "
                  f"approvals={state['approvals']} ledger={state['ledger']}")
        print("Scripted requests:", case["scriptedRequests"], "| real model calls: 0")
        print("Failed checks:", [key for key, ok in case["checks"].items() if not ok])
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"]))
    raise SystemExit(int(bool(report["summary"]["failedCases"])))
