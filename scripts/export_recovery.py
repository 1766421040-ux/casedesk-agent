"""Export two saved CaseDesk fault sweeps into one read-only, offline page.

The comparison pins the test driver's identity and its 13 expected scenarios.
It checks the shapes, recorded verdicts and visible ledger invariants, never
imports application code and never opens a user database. Re-run the driver to
validate effects that are not recoverable from the three recorded snapshots.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = Path(__file__).with_name("recovery_report.html")
MARKER = "__RECOVERY_PAYLOAD__"
REPORTS = ("recovery-v2.json", "recovery-v21.json")
# The narrative refers to these exact public snapshot projections. If a
# future sweep changes the outcomes, review the explanations before updating.
STORY_HASHES = (
    "92a6017e01a86c0d2edab0ac820aba033150c213cc3d28e55a4bcd58e6c568fc",
    "f76a06a5631289dae0893743d73c99974de9e68664532e99d1f1eed388e89750",
)
STAGES = ("beforeRestart", "afterRestart", "afterRetries")
CHECKS = ("terminalState", "expectedAction", "approvalBinding", "sameRun", "sameResponse",
          "oneScriptedRequest", "noUnreviewedRefund", "decisionReplay", "ledger",
          "oneHandoff", "secondRestartStable")
AUDIT = {"agent.started", "agent.completed", "agent.failed", "agent.interrupted", "agent.recovered",
         "approval.requested", "approval.approved", "refund.simulated"}
SCENARIOS = {
    "no_guard": ("draft", "exit_after", "blocked", ""),
    "guard_saved": ("guard", "exit_after", "pending", ""),
    "approval_uncommitted": ("handoff", "exit_before", "pending", ""),
    "approval_committed": ("handoff", "exit_after", "pending", ""),
    "handoff_timeout_before": ("handoff", "timeout_before", "pending", ""),
    "handoff_timeout_after": ("handoff", "timeout_after", "pending", ""),
    "stale_policy": ("guard", "exit_after", "blocked", "policy"),
    "expired_order": ("guard", "exit_after", "blocked", "age"),
    "budget_spent": ("guard", "exit_after", "blocked", "budget"),
    "live_policy_change": ("guard", "continue", "blocked", "policy"),
    "shipping_reply": ("guard", "exit_after", "reply", ""),
    "decision_uncommitted": ("decision", "exit_before", "pending", ""),
    "decision_committed": ("decision", "exit_after", "approved", ""),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(items):
    result = dict(items)
    require(len(result) == len(items), "Duplicate JSON key")
    return result


def count(value):
    return type(value) is int and 0 <= value < 2**53


def project_state(state):
    """Only allow known enum strings, counters and synthetic money fields."""
    require(isinstance(state, dict), "Missing snapshot")
    require(state["run"] in ("running", "failed", "completed") and
            state["ticket"] in ("open", "awaiting_approval", "resolved"), "Invalid run or ticket")
    require(all(count(state[k]) for k in ("runs", "receipts", "matchedRefunds")), "Invalid state count")
    require(isinstance(state["approvals"], list) and all(v in ("pending", "approved") for v in state["approvals"]),
            "Invalid approval states")
    ledger, balances, audit = state["ledger"], state["balances"], state["audit"]
    require(isinstance(ledger, list) and all(count(v) and v > 0 for v in ledger), "Invalid ledger")
    require(isinstance(balances, dict) and balances.keys() <= {"AURORA-1001"} and
            all(count(v) and v > 0 for v in balances.values()), "Unexpected order balance")
    require(isinstance(audit, dict) and audit.keys() <= AUDIT and
            all(count(v) for v in audit.values()), "Unknown audit event")
    return {key: state[key] for key in ("run", "ticket", "runs", "approvals", "receipts",
                                         "matchedRefunds", "ledger", "audit")} | {
        "refundedCents": balances.get("AURORA-1001", 0),
    }


def project_case(case):
    name = case["name"]
    require(name in SCENARIOS and SCENARIOS[name] == tuple(case[k] for k in ("boundary", "fault", "expected", "change")),
            "Unknown scenario or changed contract")
    checks = case["checks"]
    require(isinstance(checks, dict) and checks.keys() == set(CHECKS) and
            all(type(v) is bool for v in checks.values()), "Invalid check grid")
    require(case["passed"] is all(checks.values()), "Check grid and verdict disagree")
    require(count(case["scriptedRequests"]) and case["scriptedRequests"] == 1 and checks["oneScriptedRequest"],
            "This report requires one scripted request per case")
    require(case["terminationReason"] in ("process_interrupted", "proposal_submitted", "timeout", "context_changed")
            and case["recovery"] in (None, "restart", "write_retry"), "Unknown outcome")
    states = [project_state(case[k]) for k in STAGES]
    before, after, final = states
    ready = case["expected"] in ("pending", "approved")
    paid = case["expected"] == "approved"
    status = "failed" if case["expected"] == "blocked" else "completed"
    ticket = "resolved" if paid else "awaiting_approval" if ready else "open"
    # Some assertions additionally refer to API responses absent from the saved file.
    # Only cross-check the parts supported by snapshots.
    if checks["terminalState"]:
        require((after["run"], after["ticket"]) == (status, ticket), "Conflicting terminal state")
    if checks["approvalBinding"]:
        require(after["approvals"] == ([case["expected"]] if ready else []), "Conflicting approval")
    if checks["sameRun"]:
        require(final["runs"] == 1, "Conflicting run count")
    untouched = all(s["ledger"] == ([29900] if paid else []) and
                    s["refundedCents"] == (29900 if paid else 0) for s in (before, after))
    booked = (final["ledger"] == ([29900] if ready else []) and
              final["refundedCents"] == (29900 if ready else 0) and
              final["matchedRefunds"] == final["receipts"] == final["audit"].get("refund.simulated", 0) == int(ready))
    handed = (final["audit"].get("approval.requested", 0) == int(ready)
              and final["audit"].get("agent.completed", 0) == int(status == "completed"))
    require((untouched, booked, handed) == (checks["noUnreviewedRefund"], checks["ledger"], checks["oneHandoff"]),
            "Snapshot contradicts recorded audit checks")
    return {"states": states, "passed": case["passed"], "checks": checks,
            "reason": case["terminationReason"], "recovery": case["recovery"]}


def read_report(path, driver):
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(data["type"] == "offline-sqlite-handoff" and type(data["schemaVersion"]) is int and
            data["schemaVersion"] == 1 and data["realPayments"] is False and
            count(data["networkModelCalls"]) and data["networkModelCalls"] == 0 and
            count(data["concurrentRetries"]) and data["concurrentRetries"] == 4, "Different execution protocol")
    source = data["sourceSHA256"]
    require(source["evaluate_recovery.py"] == driver and
            all(re.fullmatch("[a-f0-9]{64}", v) for v in source.values()), "Source fingerprint mismatch")
    cases = data["cases"]
    require(isinstance(cases, list) and len(cases) == len(SCENARIOS), "Incomplete scenario grid")
    rows = unique([(c["name"], project_case(c)) for c in cases])
    failed = [k for k, row in rows.items() if not row["passed"]]
    expected = {"total": len(rows), "passed": len(rows) - len(failed), "failedCases": failed}
    require(data["summary"] == expected and count(data["summary"]["passed"]), "Conflicting summary")
    return {"sha256": sha256(raw).hexdigest(), "agent": source["app/agent.py"],
            "passed": expected["passed"], "rows": rows}


def render(backend):
    driver = sha256((backend / "evaluate_recovery.py").read_bytes()).hexdigest()
    reports = [read_report(backend / "evidence" / name, driver) for name in REPORTS]
    require(reports[0]["agent"] != reports[1]["agent"], "Expected two distinct application revisions")
    for report, expected in zip(reports, STORY_HASHES):
        rows = json.dumps(report["rows"], sort_keys=True, separators=(",", ":")).encode("utf-8")
        require(sha256(rows).hexdigest() == expected, "Outcomes changed. Review the case explanations.")
    payload = json.dumps({"driver": driver, "reports": reports}, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).replace("<", "\\u003c")
    template = TEMPLATE.read_text(encoding="utf-8")
    require(template.count(MARKER) == 1, "Missing or repeated data marker")
    return template.replace(MARKER, payload)


def export(output, backend=ROOT / "backend"):
    page = render(backend)
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New HTML path. Existing files are preserved.")
    args = parser.parse_args()
    try:
        export(args.output)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"Cannot export saved comparison ({exc}).\n")
    print(f"Saved {len(SCENARIOS)} paired scenarios to {args.output}")
