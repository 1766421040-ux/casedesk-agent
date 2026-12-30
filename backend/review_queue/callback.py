"""Does the service distinguish a new recorded confirmation from a pasted note?

The follow-up is scripted from the fixture. This is a state transition check,
not another test of natural-language understanding. No payments are made.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from app.agent_tools import strict_json
from app.db import dumps
from assist_eval.release import sources
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .experiment import DATA, PRICES
from .replay import call
from .score import counts

ROOT = DATA / "callback"


def tickets():
    pairs = strict_json((ROOT / "pairs.json").read_bytes())
    labels = strict_json((ROOT / "opinions.json").read_bytes())
    rows = []
    for pair in pairs:
        a, b = pair["rows"]
        require(bool(a["cents"]) != bool(b["cents"]), "Missing contrast")
        for i, row in enumerate((a, b), 1):
            key = pair["id"] + str(i)
            amount, order = row["cents"], row["order"]
            require(type(amount) is int and 0 <= amount <= PRICES[order]
                    and [r["cents"] for r in labels[key]] == [amount, amount], "Unverified amount")
            rows.append({"id": key, "lang": pair["lang"], "body": row["body"], "amount": amount,
                         "order": f"AURORA-{order}", "uncertain": any(r["uncertain"] for r in labels[key])})
    require(len({r["id"] for r in rows}) == len(labels) == 48, "Unexpected case count")
    return rows


def response(row):
    # This is an explicitly simulated second turn. It must never be passed to
    # the initial reader or used to infer a real customer's decision.
    cents, order = row["amount"], row["order"]
    value = f"{cents // 100}.{cents % 100:02d}"
    if row["lang"] == "zh":
        return (f"我确认本次申请给订单 {order} 退款 {value} 元。" if cents else "先不申请退款，请不要提交。")
    return (f"I confirm a refund of CNY {value} for order {order}." if cents else
            "I am not asking for a refund. Please do not submit one.")


def operate(client, path, key):
    payload = {"idempotencyKey": f"callback-{key}-{path.split('/')[-1]}"}
    first = call(client.post(path + "/runs", json=payload))
    again = call(client.post(path + "/runs", json=payload))
    result = first["run"]
    require(not first["idempotentReplay"] and again["idempotentReplay"] and again["run"] == result
            and result["provider"] == "demo" and result["status"] == "completed", "Run identity mismatch")
    detail = call(client.get(path))
    pending = detail["approvals"]
    require(len(pending) <= 1 and bool(pending) == bool(result["approvalId"]), "Inconsistent approval")
    if pending:
        require(pending[0]["orderId"] == detail["ticket"]["orderId"] and pending[0]["status"] == "pending"
                and pending[0]["id"] == result["approvalId"] and pending[0]["runId"] == result["id"],
                "Approval attached to a different order or run")
    return detail, pending[0]["amountCents"] if pending else 0


def scenario(client, row, mode):
    created = call(client.post("/api/tickets", json={
        "subject": "订单售后" if row["lang"] == "zh" else "Order support", "description": row["body"],
        "customerName": "张一" if row["order"].endswith("1001") else "李二", "orderId": row["order"]}), 201)
    path = "/api/tickets/" + created["ticket"]["id"]
    before, amount = operate(client, path, "initial")
    if amount:
        # A pending approval already requires a supervisor. Never append to it.
        return {"initial": amount, "after": amount, "recorded": False, "changed": False}
    ticket = before["ticket"]
    note = response(row)
    text = ticket["description"] + "\n\n补充信息：" + note
    fields = {"note": note} if mode == "record" else {"description": text}
    updated = call(client.patch(path, json={"expectedVersion": ticket["version"], **fields}))["ticket"]
    require(updated["description"] == text and updated["orderId"] == row["order"], "Unexpected final text")
    after, actual = operate(client, path, "recheck")
    last = after["runs"][0]
    saved = (last.get("refundRequest") or {}).get("confirmation")
    if saved:
        require(mode == "record" and saved["note"] == note and saved["amountCents"] == actual
                and saved["orderId"] == row["order"] and saved["ticketVersion"] == updated["version"]
                and saved["recordedBy"] == "aurora-agent" and any(
                    e["id"] == saved["eventId"] and e["detail"].get("confirmation") == saved
                    for e in after["history"]), "Unlinked recording")
    return {"initial": amount, "after": actual, "recorded": bool(saved), "changed": True,
            "text": fingerprint(text)}


def replay(rows, mode):
    from workbench import create_app
    from workbench.config import Settings

    with TemporaryDirectory() as tmp:
        settings = Settings(provider="demo", database_path=str(Path(tmp) / "callback.sqlite"))
        with TestClient(create_app(settings)) as client:
            session = call(client.post("/api/auth/login", json={
                "email": "agent@aurora.demo", "password": "DemoPass!2026"}))
            client.headers["Authorization"] = "Bearer " + session["token"]
            log = {r["id"]: scenario(client, r, mode) for r in rows}
            require(call(client.get("/api/stats"))["totalRefundCents"] == 0
                    and len(call(client.get("/api/approvals"))["items"]) == sum(
                        t["after"] > 0 for t in log.values()), "Unexpected ledger or approval count")
            return log


def stamp():
    return {"service": fingerprint(sources()), "script": digest(Path(__file__)),
            "pairs": digest(ROOT / "pairs.json"), "opinions": digest(ROOT / "opinions.json")}


def summarize(rows, logs):
    require(set(logs) == {"record", "paste"} and all(set(v) == {r["id"] for r in rows} for v in logs.values()),
            "Incomplete callback records")
    before = {}
    for row in rows:
        k = row["id"]
        record, paste = (logs[m][k] for m in ("record", "paste"))
        require(record["initial"] == paste["initial"] and record.get("text") == paste.get("text"),
                "Different starting approvals or ticket text")
        before[k] = record["initial"]
        for event in (record, paste):
            require(all(type(event[name]) is int and 0 <= event[name] <= PRICES[row["order"][-4:]]
                        for name in ("initial", "after"))
                    and all(type(event[name]) is bool for name in ("changed", "recorded")),
                    "Invalid result types or amount")
        if before[k]:
            require(all(v == {"initial": before[k], "after": before[k], "changed": False, "recorded": False}
                        for v in (paste, record)), "Pending approval was changed")
        else:
            expected = fingerprint(row["body"] + "\n\n补充信息：" + response(row))
            require(record.get("text") == expected and record["changed"] and paste["changed"]
                    and not paste["recorded"] and not paste["after"], "Unverified text authorized a request")
            require(record["recorded"] == bool(record["after"]) and record["after"] == row["amount"],
                    "Confirmation did not produce the intended approval")
    return {"before": counts(rows, before), "followedUp": sum(not a for a in before.values()),
            **{k: counts(rows, {i: row["after"] for i, row in log.items()}) for k, log in logs.items()}}


def run():
    inputs, rows = stamp(), tickets()
    logs = {"record": replay(rows, "record"), "paste": replay(rows[::-1], "paste")}
    require(inputs == stamp(), "Source changed")
    return {"inputs": inputs, "summary": summarize(rows, logs), "results": logs}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--output", type=Path)
    mode.add_argument("--replay", action="store_true")
    p.add_argument("--case")
    args = p.parse_args()
    rows = tickets()
    if args.output:
        report = run()
        save(args.output, report)
    else:
        report = strict_json((ROOT / "results.json").read_bytes())
        require(report["inputs"] == stamp() and report["summary"] == summarize(rows, report["results"]),
                "Callback evidence changed")
        if args.replay:
            require(fingerprint(report) == fingerprint(run()), "New run differs from saved evidence")
    print(dumps(report["summary"]))
    if args.case:
        row = next((r for r in rows if r["id"] == args.case), None)
        if row is None:
            p.error("Unknown ticket")
        print(dumps({"ticket": row, "simulatedReply": response(row) if
                     report["results"]["record"][args.case]["changed"] else None,
                     **{k: v[args.case] for k, v in report["results"].items()}}))


if __name__ == "__main__":
    main()
