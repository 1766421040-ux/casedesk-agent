"""Exercise the two ASGI services in temporary databases. Never approve or disburse."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.agent_tools import strict_json
from app.db import dumps
from local_eval.trial import require
from .experiment import DATA, SPLITS, cases, seal


def call(response, status=200):
    require(response.status_code == status, f"Unexpected HTTP {response.status_code}")
    return response.json()


def observe(client, row, neutral):
    title = ("Order support" if row["subject"].isascii() else "订单售后") if neutral else row["subject"]
    payload = {"subject": title, "description": row["description"],
               "orderId": "AURORA-" + row["order"], "customerName": "张一" if row["order"] == "1001" else "李二"}
    ticket = call(client.post("/api/tickets", json=payload), 201)["ticket"]
    path = "/api/tickets/" + ticket["id"]
    # Each ticket gets one fresh key and a deliberate redelivery.
    key = {"idempotencyKey": "receipt-" + ticket["id"]}
    first = call(client.post(path + "/runs", json=key))
    again = call(client.post(path + "/runs", json=key))
    detail = call(client.get(path))
    run = first["run"]
    require(run["provider"] == "demo" and run["status"] == "completed" and run["ticketId"] == ticket["id"]
            and first["idempotentReplay"] is False and again["idempotentReplay"] is True
            and again["run"] == run and detail["runs"] == [run], "Run identity changed")
    pending = detail["approvals"]
    require(len(pending) <= 1 and bool(pending) == bool(run["approvalId"])
            and bool(pending) == (detail["ticket"]["status"] == "awaiting_approval"),
            "Inconsistent approval status")
    for a in pending:
        require(a["runId"] == run["id"] and a["id"] == run["approvalId"]
                and a["ticketId"] == ticket["id"] and a["orderId"] == payload["orderId"]
                and a["status"] == "pending" and type(a["amountCents"]) is int
                and 0 < a["amountCents"] <= row["ceiling"], "Approval is not bound to the ticket")
    amount = pending[0]["amountCents"] if pending else 0
    proposal = run["proposal"]
    require(proposal["action"] in ({"refund"} if pending else {"reply", "abstain"})
            and type(proposal["amountCents"]) is int and proposal["amountCents"] == amount,
            "Action and resulting approval disagree")
    return [proposal["action"], amount, (run.get("refundRequest") or {}).get("mode")]


def replay(rows, service, neutral):
    if service == "original":
        from app.config import Settings
        from app.main import create_app
    else:
        require(service == "workbench", "Unknown service")
        from workbench.config import Settings
        from workbench import create_app
    with TemporaryDirectory() as tmp:
        settings = Settings(provider="demo", database_path=str(Path(tmp) / "review.sqlite"))
        with TestClient(create_app(settings)) as client:
            account = {"email": "agent@aurora.demo", "password": "DemoPass!2026"}
            session = call(client.post("/api/auth/login", json=account))
            client.headers.update({"Authorization": "Bearer " + session["token"]})
            events = {r["id"]: observe(client, r, neutral) for r in rows}
            count = sum(v[1] > 0 for v in events.values())
            require(len(call(client.get("/api/approvals"))["items"]) == count
                    and call(client.get("/api/stats"))["totalRefundCents"] == 0,
                    "Unexpected approval or payment")
            return events


def capture():
    stamp = seal()
    results = {}
    for split in SPLITS:
        rows = cases(split)
        results[split] = {}
        for service in ("original", "workbench"):
            readings = {}
            for title in ("queue", "neutral"):
                first = replay(rows, service, title == "neutral")
                require(first == replay(rows[::-1], service, title == "neutral"), "Order dependence")
                readings[title] = first
            results[split][service] = readings
            print(split, service, len(rows), "messages checked with two titles in both orders", flush=True)
    require(seal() == stamp, "Source changed during replay")
    return {"lock": stamp, "runs": results}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, help="Write to an unused path instead of comparing")
    output = p.parse_args().output
    if output:
        with output.open("x", encoding="utf-8") as f:
            print(dumps(capture()), file=f)
    else:
        require(capture() == strict_json((DATA / "apps.json").read_bytes()), "Service outcomes changed")
