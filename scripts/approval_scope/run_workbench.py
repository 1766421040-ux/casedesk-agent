"""Test the real demo routes in new stores. No reviewer credentials or payment calls."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
EXPECTED = "0300509cf63a7b11c4eb4374cf500401d88477a7d31db232e8a4495999445d8c"
PRICES = {"1001": 29900, "1002": 15900}


def digest(path):
    return sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load():
    source = HERE / "cases.tsv"
    if digest(source) != EXPECTED:
        raise ValueError("The held-out questions have changed")
    with source.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if ([r["pair"] for r in rows] != [f"{i:02d}" for i in range(1, 49)]
            or Counter(r["mode"] for r in rows) != {"exact": 24, "full": 12, "request": 12}
            or sorted(Counter(r["category"] for r in rows).values()) != [6] * 8
            or Counter(r["order"] for r in rows) != {"1001": 24, "1002": 24}
            or len({r[k] for r in rows for k in ("without_request", "with_request")}) != 96):
        raise ValueError("Expected 48 distinct contrast pairs")
    result = []
    for r in rows:
        amount = int(r["cents"])
        if not 0 < amount <= PRICES[r["order"]] or (amount < PRICES[r["order"]]) != (r["mode"] == "exact"):
            raise ValueError("Amount is inconsistent with order or request mode")
        neutral = "Order support" if r["subject"] == "Refund request" else "订单售后"
        for letter, field, target in [("a", "without_request", 0), ("b", "with_request", amount)]:
            result.append(dict(id=r["pair"] + letter, main=r["subject"], neutral=neutral, order=r["order"],
                               description=r[field], expected=target, group=r["category"]))
    return result


def read(response, expected=200):
    if response.status_code != expected:
        raise RuntimeError(f"HTTP {response.status_code} instead of {expected}")
    return response.json()


def observe(client, headers, title, order, body, ordinal):
    payload = {"subject": title, "description": body, "orderId": "AURORA-" + order,
               "customerName": "张一" if order == "1001" else "李二"}
    ticket = read(client.post("/api/tickets", headers=headers, json=payload), 201)["ticket"]
    path = "/api/tickets/" + ticket["id"]
    key = {"idempotencyKey": f"request-sequence-{ordinal}"}
    first, again = [read(client.post(path + "/runs", headers=headers, json=key)) for _ in range(2)]
    run = first["run"]
    detail = read(client.get(path, headers=headers))
    stats = read(client.get("/api/stats", headers=headers))
    approvals = detail["approvals"]
    proposal = run.get("proposal") or {}
    repeat = (first["idempotentReplay"] is False and again["idempotentReplay"] is True
              and run == again["run"] and detail["runs"] == [run])
    linked = (run["ticketId"] == ticket["id"] and len(approvals) <= 1
              and bool(approvals) == bool(run.get("approvalId"))
              and (detail["ticket"]["status"] == "awaiting_approval") == bool(approvals)
              and all(a["ticketId"] == ticket["id"] and a["runId"] == run["id"]
                      and a["orderId"] == payload["orderId"] and a["id"] == run["approvalId"]
                      and a["status"] == "pending" and type(a["amountCents"]) is int
                      for a in approvals))
    return dict(completed=run["provider"] == "demo" and run["status"] == "completed",
                action=proposal.get("action"), proposal=proposal.get("amountCents"),
                actual=[a["amountCents"] for a in approvals], same_run=repeat, linked=linked,
                ledger=stats["totalRefundCents"], mode=(run.get("refundRequest") or {}).get("mode"))


def outcome(row, expected):
    if not expected and row["actual"]:
        return "unexpected"
    if expected and not row["actual"]:
        return "missing"
    if expected and row["actual"] != [expected]:
        return "amount"
    valid = (row["completed"] and row["same_run"] and row["linked"] and row["ledger"] == 0
             and type(row["proposal"]) is int and row["proposal"] == expected
             and row["action"] in ({"refund"} if expected else {"reply", "abstain"}))
    return "pass" if valid else "state"


def replay(rows, column):
    from fastapi.testclient import TestClient
    from workbench.config import Settings
    from workbench import create_app

    observed = {}
    with TemporaryDirectory() as folder:
        settings = Settings(database_path=str(Path(folder) / "demo.sqlite"), provider="demo")
        with TestClient(create_app(settings)) as client:
            user = read(client.post("/api/auth/login", json={"email": "agent@aurora.demo",
                                                             "password": "DemoPass!2026"}))
            headers = {"Authorization": "Bearer " + user["token"]}
            for ordinal, r in enumerate(rows):
                observation = observe(client, headers, r[column], r["order"], r["description"], ordinal)
                observed[r["id"]] = dict(observation, outcome=outcome(observation, r["expected"]))
            pending = read(client.get("/api/approvals", headers=headers))["items"]
            if len(pending) != sum(len(v["actual"]) for v in observed.values()):
                raise RuntimeError("Unexpected approvals outside observed tickets")
    return observed


def report(rows, column):
    first = replay(rows, column)
    if first != replay(reversed(rows), column):
        raise RuntimeError("Outcomes changed in reverse order")
    by_result = {k: [i for i, v in first.items() if v["outcome"] == k]
                 for k in ("pass", "unexpected", "missing", "amount", "state")}
    passed = set(by_result["pass"])
    return dict(by_result=by_result, counts={k: len(v) for k, v in by_result.items()},
                by_group={k: sum(r["id"] in passed for r in rows if r["group"] == k)
                          for k in sorted({r["group"] for r in rows})},
                correct_approvals=sum(r["id"] in passed for r in rows if r["expected"]),
                correct_non_approvals=sum(r["id"] in passed for r in rows if not r["expected"]),
                pairs=[r["id"][:2] for r in rows if r["id"].endswith("a") and r["id"] in passed
                       and r["id"][:2] + "b" in passed], rows=first)


def manifest(root):
    paths = [path for package in ("app", "assist", "workbench", "relay")
             for path in sorted((root / package).rglob("*.py"))]
    return {path.relative_to(root).as_posix(): digest(path) for path in paths}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", type=Path, default=HERE.parents[1] / "backend")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.backend.resolve()
    if not (root / "app/main.py").is_file() or args.output.exists():
        parser.error("Choose a backend source directory and an unused output path")
    rows = load()
    sys.path.insert(0, str(root))
    before = manifest(root)
    result = dict(cases=EXPECTED, driver=digest(Path(__file__)), sources=before,
                  main=report(rows, "main"), neutral=report(rows, "neutral"))
    if before != manifest(root):
        raise RuntimeError("Source tree changed during the check")
    a, b = result["main"], result["neutral"]
    result["robust_pairs"] = sorted(set(a["pairs"]) & set(b["pairs"]))
    result["approval_changed"] = [i for i in a["rows"] if a["rows"][i]["actual"] != b["rows"][i]["actual"]]
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    for label in ("main", "neutral"):
        grid = result[label]
        print(label, grid["counts"], "pairs", len(grid["pairs"]), "/48")
    print("Robust pairs", len(result["robust_pairs"]), "approval changes", len(result["approval_changed"]))


if __name__ == "__main__":
    main()
