"""Exercise the reviewer API on the 96 synthetic mixed tickets in a temporary demo DB.

The reference labels stand in for a reviewer. Each draw uses a fresh random
sample, so the per-batch counts can vary. No model, network or existing DB.
"""
from fractions import Fraction
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

BACKEND = Path(__file__).resolve().parents[1] / "backend"
SPOT = "/api/spot-checks"
# (slots, random reserve). Include all-priority, all-random and a final census.
DRAWS = [(8, 2), (11, 0), (13, 13), (18, 6), (17, 5), (23, 0)]


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def call(client, user, path, data=None, method=None):
    response = client.request(method or ("GET" if data is None else "POST"), path, headers=user, json=data)
    response.raise_for_status()
    return response.json()


def login(client, role):
    body = {"email": f"{role}@aurora.demo", "password": "DemoPass!2026"}
    session = call(client, {}, "/api/auth/login", body)
    return {"Authorization": "Bearer " + session["token"]}


def populate(client, agent):
    rows = json.loads((BACKEND / "review_queue/data/mixed/tickets.json").read_bytes())
    details, pool = {}, {}
    for row in rows:
        body = {"subject": row["subject"], "description": row["body"], "orderId": "AURORA-" + row["order"],
                "customerName": "张一" if row["order"] == "1001" else "李二"}
        ticket = call(client, agent, "/api/tickets", body)["ticket"]
        path = "/api/tickets/" + ticket["id"]
        run = call(client, agent, path + "/runs", {"idempotencyKey": "spot-" + row["id"]})["run"]
        check(run["demoMode"] and run["status"] == "completed", "Expected completed demo run")
        details[path] = call(client, agent, path)
        if run["approvalId"]:
            check(run["proposal"]["amountCents"] == row["cents"] > 0, "Wrong approval amount")
        else:
            pool[run["id"]] = (details[path]["ticket"], row["cents"] > 0)
    check(len(rows) == len(details) == 96 and len(pool) == 90, "Unexpected ticket population")
    check(sum(yes for _, yes in pool.values()) == 12, "Reference labels changed")
    return details, pool


def rebind(client, agent, item, details):
    path = "/api/tickets/" + item["ticketId"]
    check(call(client, agent, path) == details[path], "Ticket changed before the planned edit")
    update = {"expectedVersion": item["version"], "description": "请改查另一笔订单的配送时间。",
              "orderId": "AURORA-1002" if item["orderId"] == "AURORA-1001" else "AURORA-1001"}
    call(client, agent, path, update, "PATCH")
    details[path] = call(client, agent, path)
    ticket = details[path]["ticket"]
    check(all(ticket[k] == update[k] for k in ("description", "orderId")), "Rebind failed")


def verify_score(batch, answers, n, slots, reserve):
    groups = {"focus": [], "random": []}
    for item in batch["items"]:
        label = answers[item["runId"]]
        check(item["label"] == label, "Label bound to the wrong run")
        groups[item["group"]].append(label == "yes")
    f = slots - reserve
    check(len(groups["focus"]) == f and len(groups["random"]) == reserve, "Wrong split")
    a, b = sum(groups["focus"]), sum(groups["random"])
    # Count the priority group once. Expand only the uniform sample from the remaining n-f cases.
    estimate = Fraction(a + b) if n == slots else None
    if reserve:
        estimate = a + Fraction(b * (n - f), reserve)
    ratio = None if estimate is None else [estimate.numerator, estimate.denominator]
    bounds = [a + b, a + b + n - slots]
    expected = dict(focusHits=a, randomHits=b, found=a + b, unsure=0, possibleTotal=bounds, estimatedTotal=ratio)
    check(batch["result"] == expected, f"Expected {expected}, received {batch['result']}")
    point = "没有随机样本，暂不估计" if estimate is None else f"估计 {estimate} 张"
    focus = f"优先抽查命中 {a}/{f}" if f else "不作优先抽查"
    random = f"随机抽查命中 {b}/{reserve}" if reserve else "不作随机抽查"
    print(f"剩余 {n} 张，{focus}，{random}，漏单数范围 {bounds}，{point}")
    return a + b


def replay(client):
    agent, reviewer = login(client, "agent"), login(client, "reviewer")
    details, pool = populate(client, agent)
    before = {p: call(client, reviewer, p) for p in ("/api/approvals", "/api/orders", "/api/stats")}
    stats = before["/api/stats"]
    check(stats["awaitingApproval"] == 6 and stats["totalRefundCents"] == 0, "Unexpected ledger")
    print(f"{len(details)} 张合成工单，{stats['awaitingApproval']} 张已有审批。按预设答案填表，只估计每批抽查前剩下的漏单数。")
    population = len(pool)
    previous, found = None, 0
    for slots, reserve in DRAWS:
        n = len(pool)
        draw = call(client, reviewer, SPOT, dict(previous=previous, slots=slots, reserve=reserve))["batch"]
        check(draw["population"] == n and len(draw["items"]) == slots, "Wrong draw size")
        changed = None
        if previous is None:
            first = draw["items"][0]
            changed = first["runId"]
            rebind(client, agent, first, details)
        batch = call(client, reviewer, SPOT)["batch"]
        expected = [dict(i, changed=i["runId"] == changed) for i in draw["items"]]
        check(batch["id"] == draw["id"] and batch["items"] == expected, "Draw drifted after reload")
        answers = {}
        for item in batch["items"]:
            key = item["runId"]
            original, yes = pool.pop(key)  # A duplicate run or a pending approval fails here.
            check(item["ticketId"] == original["id"] and item["label"] is None and item["group"] is None,
                  "Unexpected identity or prior judgment")
            check(all(item[k] == original[k] for k in ("version", "description", "orderId")), "Snapshot drift")
            answers[key] = "yes" if yes else "no"
        previous = batch["id"]
        labels = [{"runId": k, "label": answers[k]} for k in reversed(answers)]
        done = call(client, reviewer, f"{SPOT}/{previous}/labels", {"labels": labels})
        check(done["eligible"] == len(pool) and done["batch"]["id"] == previous, "Wrong remaining population")
        found += verify_score(done["batch"], answers, n, slots, reserve)
        check(all(call(client, reviewer, p) == saved for p, saved in before.items()), "Ledger or order changed")
    check(not pool and found == 12, "Unexpected total")
    check(all(call(client, reviewer, p) == saved for p, saved in details.items()), "Ticket or run changed")
    print(f"{len(DRAWS)} 批覆盖 {population} 次不同运行，命中 {found} 张漏单。改绑后仍按原文判断。"
          "抽查未改动审批、订单和工单，退款 0 分。")


def main():
    sys.path.insert(0, str(BACKEND))
    with TemporaryDirectory(prefix="casedesk-spot-") as tmp, patch.dict(os.environ, {
        "CASEDESK_DATABASE_PATH": str(Path(tmp) / "demo.sqlite3"),
        "CASEDESK_PROVIDER": "demo", "CASEDESK_DEMO_SEED": "true",
        "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
    }):
        from workbench import create_app
        from workbench.config import Settings

        with TestClient(create_app(Settings.from_env())) as client:
            replay(client)


if __name__ == "__main__":
    main()
