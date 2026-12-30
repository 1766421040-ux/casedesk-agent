"""Replay the eight-card read pattern from docs/审批原文与商家对账.md.

The approval-specific requests use the two ASGI applications directly. Login,
the shared ticket list and fixture creation are deliberately excluded. No ports,
external models or existing databases are used.
"""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

CASES = (
    ("耳机外壳有划痕，申请退差价", 900), ("会员优惠未生效", 500),
    ("延误补偿", 2900), ("配件有磨损", 900),
    ("运输时挤压，请退差价", 3900), ("价保申请", 100),
    ("耳机少了一对耳塞", 750), ("申请退耳机差价", 5550),
)


def seed(client):
    from relay.demo import post

    def login(role):
        data = post(client, "/api/auth/login", {}, {
            "email": f"{role}@aurora.demo", "password": "DemoPass!2026",
        })
        return {"Authorization": "Bearer " + data["token"]}

    reviewer, agent = login("reviewer"), login("agent")
    for i, (subject, cents) in enumerate(CASES):
        text = f"这笔订单只申请退款 {cents // 100}.{cents % 100:02d} 元，请按这个数提交，不用整单退。"
        ticket = post(client, "/api/tickets", agent, {
            "orderId": "AURORA-1001", "subject": subject,
            "customerName": "张禾", "description": text,
        })["ticket"]
        path = "/api/tickets/" + ticket["id"]
        run = post(client, path + "/runs", agent, {"idempotencyKey": f"case-repro-{i}"})["run"]
        assert run["demoMode"] and run["approvalId"] and run["proposal"]["amountCents"] == cents
        post(client, f"/api/approvals/{run['approvalId']}/decision", reviewer, {
            "reason": "已确认客户申请金额与剩余可退额度。",
            "decision": "approve", "idempotencyKey": f"case-approve-{i}",
        })

    original = client.get(path, headers=agent).json()["ticket"]
    reopened = post(client, path + "/transition", agent, {
        "action": "reopen", "reason": "同一客户要求核对另一笔订单。",
        "expectedVersion": original["version"],
    })["ticket"]
    response = client.patch(path, headers=agent, json={
        "subject": "音箱还有保修期吗", "description": "顺便帮我看看音箱在不在保修期。",
        "orderId": "AURORA-1002", "expectedVersion": reopened["version"],
    })
    response.raise_for_status()
    return reviewer, ticket["id"]


def read_board(client, historical):
    reviewer, rebound_id = seed(client)
    tickets = client.get("/api/tickets?limit=20", headers=reviewer).json()["items"]
    visible = {t["id"]: t for t in tickets}
    sizes = []

    def fetch(path):
        response = client.get(path, headers=reviewer)
        response.raise_for_status()
        sizes.append(len(response.content))
        return response.json()

    if historical:
        items = fetch("/api/approvals")["items"]
        # ec2cc80 ApprovalCard requests a run for every row and labels it with
        # the current ticket from App.tsx if that ticket is already on screen.
        for item in items:
            assert item["ticketId"] in visible
            run = fetch("/api/runs/" + item["runId"])["run"]
            assert run["approvalId"] == item["id"]
        display = visible[rebound_id]
    else:
        items = fetch("/api/reviews?limit=8&offset=0")["items"]
        assert all(item["source"]["evidence"] for item in items)
        display, = (item for item in items if item["ticketId"] == rebound_id)
        assert display["subject"] == CASES[-1][0] and display["currentOrderId"] == "AURORA-1002"

    assert len(items) == len(CASES)
    entry, = (item for item in items if item["ticketId"] == rebound_id)
    assert entry["amountCents"] == 5550 and entry["orderId"] == "AURORA-1001"
    assert display["orderId"] == ("AURORA-1002" if historical else entry["orderId"])
    return {
        "cards": len(items), "approvalReads": len(sizes),
        "decodedBytes": sum(sizes), "bytesByRead": sizes,
        "orderShown": display["orderId"], "orderApproved": entry["orderId"],
    }


def main():
    with TemporaryDirectory(prefix="casedesk-reviews-") as directory, patch.dict(os.environ, {
        "CASEDESK_PROVIDER": "demo", "CASEDESK_DEMO_SEED": "true",
        "CASEDESK_DATABASE_PATH": str(Path(directory) / "unused.sqlite3"),
        "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
    }):
        from app.config import Settings
        from app.main import create_app as historical
        from workbench import create_app as current

        report = {}
        for name, factory in (("historical", historical), ("current", current)):
            settings = Settings(database_path=str(Path(directory) / f"{name}.sqlite3"))
            with TestClient(factory(settings)) as client:
                report[name] = read_board(client, name == "historical")
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
