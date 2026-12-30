"""Replay a bounded set of queue histories via CaseDesk and project stable IDs."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from workbench.config import Settings

from .api import create_app
from .store import Limits
from .tracecheck import verify, webpage

HERE = Path(__file__).resolve().parent
TITLES = {
    "04": "补开发票", "03": "查询运单", "02": "更新收货备注", "01": "保修登记",
    "00": "包裹重新投递", "0-": "核对地址", "05": "加急发货",
}
ORDER = ("04", "03", "02", "01", "00", "0-")
OPS = ("close_seen", "close_unseen", "edit_out", "reopen", "edit_in", "insert")
URL = "/api/shiftboard"


def login(client, role="agent", tenant="aurora"):
    response = client.post("/api/auth/login", json={
        "email": f"{role}@{tenant}.demo", "password": "DemoPass!2026",
    })
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["token"]}


def _ok(response):
    response.raise_for_status()
    return response.json()


def _seed(db, number, tag):
    # One tied creation time makes omission of the secondary sort key observable.
    mapping = {name: f"fixture-{number:02}-{name}" for name in ORDER}
    with db.connect(write=True) as con:
        for name in reversed(ORDER):
            subject = (tag if name != "0-" else "其他班次") + TITLES[name]
            created = "2000-01-01T00:00:00+00:00"
            con.execute("""
                INSERT INTO tickets(id,tenant_id,created_by,subject,description,customer_name,
                                    order_id,status,created_at,updated_at,latest_run_id,version)
                VALUES(?,'aurora','aurora-agent',?,'请帮忙处理这条售后咨询。','演示客户',
                       NULL,?,?,?,NULL,1)
            """, (mapping[name], subject, "resolved" if name == "00" else "open", created, created))
    return mapping


def _mutate(client, headers, ids, tag, operations):
    for op in operations:
        if op == "insert":
            new = _ok(client.post("/api/tickets", headers=headers, json={
                "subject": tag + TITLES["05"], "description": "请帮忙处理这条售后咨询。", "customerName": "演示客户",
            }))["ticket"]
            ids["05"] = new["id"]
        elif op in ("edit_out", "edit_in"):
            name = "01" if op == "edit_out" else "0-"
            _ok(client.patch("/api/tickets/" + ids[name], headers=headers, json={
                "expectedVersion": 1,
                "subject": (tag if op == "edit_in" else "其他班次") + TITLES[name],
            }))
        else:
            name = {"close_seen": "04", "close_unseen": "02", "reopen": "00"}[op]
            _ok(client.post("/api/tickets/" + ids[name] + "/transition", headers=headers, json={
                "action": "reopen" if op == "reopen" else "resolve", "expectedVersion": 1,
                "reason": "交班模拟，使用虚构工单",
            }))


def _history(client, db, agent, reviewer, mask):
    tag = f"班次{mask:02}·"
    ids = _seed(db, mask, tag)

    def open_page(offset=0, limit=2):
        return _ok(client.get("/api/tickets", headers=agent, params={
            "status": "open", "q": tag, "offset": offset, "limit": limit,
        }))["items"]

    def keyset(cursor):
        # SQL baseline. The fixed tag is generated above, with no LIKE metacharacters.
        with db.connect() as con:
            rows = con.execute("""
                SELECT id,version,created_at FROM tickets WHERE tenant_id='aurora' AND status='open'
                AND (subject LIKE :q OR description LIKE :q OR customer_name LIKE :q
                     OR COALESCE(order_id,'') LIKE :q OR id LIKE :q)
                AND (created_at,id) < (:stamp,:last)
                ORDER BY created_at DESC,id DESC LIMIT 2
            """, {"q": "%" + tag + "%", "stamp": cursor["createdAt"], "last": cursor["id"]}).fetchall()
        return [dict(id=r["id"], version=r["version"], createdAt=r["created_at"]) for r in rows]

    spec = {"q": tag, "recipientId": "aurora-reviewer", "requestId": f"capture-{mask:02}"}
    before = open_page(limit=20)
    first = open_page()
    scan = _ok(client.post(URL, headers=agent, json=spec))["scan"]
    current = URL + "/" + scan["id"]
    viewed = _ok(client.get(current, headers=agent, params={"limit": 2}))["items"]
    if [r["ticketId"] for r in viewed] != [r["id"] for r in first]:
        raise ValueError("Different starting page")
    for entry in viewed:
        _ok(client.post(current + "/checks", headers=agent, json={
            "ticketId": entry["ticketId"], "version": entry["version"],
        }))

    operations = [name for bit, name in enumerate(OPS) if mask & (1 << bit)]
    _mutate(client, agent, ids, tag, operations)
    reverse = {value: key for key, value in ids.items()}

    def show(rows, field="id"):
        return [[reverse[r[field]], r["version"]] for r in rows]

    duplicate = _ok(client.post(URL, headers=agent, json=spec))
    if duplicate["scan"] != scan or not duplicate["replayed"]:
        raise ValueError("Retry moved the cut")
    live = open_page(limit=20)
    saved = before[2:]
    offset, cursor, refetched, fixed = [], [], [], []
    for i in range(2, 10, 2):
        chunk = open_page(i)
        offset.extend(chunk)
        if len(chunk) < 2:
            break
    point = first[-1]
    while True:
        chunk = keyset(point)
        cursor.extend(chunk)
        if len(chunk) < 2:
            break
        point = chunk[-1]
    for item in saved:
        path = "/api/tickets/" + item["id"]
        refetched.append(_ok(client.get(path, headers=agent))["ticket"])
    for start in range(2, scan["total"], 2):
        fixed.extend(_ok(client.get(current, headers=agent, params={"offset": start, "limit": 2}))["items"])
    handover = _ok(client.get(current, headers=reviewer))
    owner = _ok(client.get(current, headers=agent))
    next_spec = {**spec, "requestId": f"refresh-{mask:02}", "previousId": scan["id"]}
    new_scan = _ok(client.post(URL, headers=agent, json=next_spec))["scan"]
    rerun = _ok(client.get(URL + "/" + new_scan["id"], headers=agent))
    return {
        "mask": mask, "events": operations, "initial": show(before), "first": show(first),
        "live": show(live),
        "remaining": {
            "offset": show(offset), "cursor": show(cursor), "copy": show(saved),
            "refetch": show(refetched), "manifest": show(fixed, "ticketId"),
        },
        "recipient": [[reverse[r["ticketId"]], r["version"], r["membership"], r["check"],
                       r["peerChecked"]] for r in handover["items"]],
        "newMatches": owner["newMatches"],
        "stale": owner["summary"]["stale"], "ownerChecked": owner["summary"]["checked"],
        "next": [[reverse[r["ticketId"]], r["version"], r["carried"]] for r in rerun["items"]],
    }


def run(masks=range(64)):
    with TemporaryDirectory(prefix="shift-history-") as tmp:
        app = create_app(Settings(database_path=str(Path(tmp) / "shift.sqlite3")),
                         limits=Limits(per_owner=128))
        with TestClient(app) as client:
            agent, reviewer = login(client), login(client, "reviewer")
            db = app.state.db
            histories = [_history(client, db, agent, reviewer, mask) for mask in masks]
            with db.connect() as con:
                counts = {t: con.execute("SELECT count(*) FROM " + t).fetchone()[0]
                          for t in ("runs", "approvals", "refunds")}
    return {"titles": TITLES, "histories": histories, "businessRows": counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--output", type=Path, help="Create a new directory for JSON and HTML")
    choice.add_argument("--verify", action="store_true", help="Re-run the API and compare both files")
    choice.add_argument("--case", type=int, choices=range(64), metavar="MASK")
    args = parser.parse_args()
    data = run([args.case] if args.case is not None else range(64))
    result = verify(data, single=args.case)
    listing = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
    if args.case is not None:
        print(json.dumps(data["histories"][0], ensure_ascii=False, indent=2))
        return
    demo = webpage(data, result)
    if args.verify:
        if listing != (HERE / "receipts.json").read_text(encoding="utf-8"):
            raise ValueError("Stored receipts differ from the current run")
        if demo != (HERE / "replay.html").read_text(encoding="utf-8"):
            raise ValueError("Stored page differs from the verified run")
    else:
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "receipts.json").write_text(listing, encoding="utf-8")
        (args.output / "replay.html").write_text(demo, encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
