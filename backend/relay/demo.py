"""One real ASGI approval and one abrupt subprocess exit per comparison cell."""

from collections import Counter
from contextlib import contextmanager
from itertools import product
from multiprocessing import get_context
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.db import Database
from .core import Event, Merchant, Outbox

INPUTS = (("AURORA-1001", 5550), ("AURORA-1002", 3990))
MODES = ("direct", "retry", "reconcile")
FAULTS = ("after_approval", "before_send", "after_merchant")
CRASH = 73


class AppendOnlyMerchant(Merchant):
    """Counterfactual receiver with neither durable uniqueness nor a lookup API."""

    def install(self):
        with self.db.connect(write=True) as con:
            con.execute("""
                CREATE TABLE merchant_entries (
                    receipt_id INTEGER PRIMARY KEY,
                    tenant_id TEXT NOT NULL, refund_id TEXT NOT NULL,
                    approval_id TEXT NOT NULL, order_id TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0)
                )""")

    def lookup(self, tenant_id, refund_id):
        return None

    def post(self, event):
        with self.db.connect(write=True) as con:
            return self._insert(con, event)


@contextmanager
def demo_client(source):
    # app.main also constructs a module-level app on first import. Isolate both.
    with patch.dict(os.environ, {
        "CASEDESK_PROVIDER": "demo", "CASEDESK_DATABASE_PATH": source.path,
        "CASEDESK_MODEL_TIMEOUT": "20", "LANGSMITH_TRACING": "false",
        "LANGCHAIN_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
    }):
        from fastapi.testclient import TestClient
        from app.config import Settings
        from app.main import create_app

        app = create_app(Settings(database_path=source.path, provider="demo"))
        with TestClient(app) as client:
            yield client


def post(client, url, headers, json):
    response = client.post(url, headers=headers, json=json)
    response.raise_for_status()
    return response.json()


def proposal(client, order_id, cents, number=1, decision="approve"):
    tenant = order_id.split("-")[0].lower()

    def login(role):
        user = post(client, "/api/auth/login", {}, {
            "email": f"{role}@{tenant}.demo", "password": "DemoPass!2026"})
        return {"Authorization": "Bearer " + user["token"]}

    agent = login("agent")
    ticket = post(client, "/api/tickets", agent, {
        "orderId": order_id, "subject": "部分退款申请", "customerName": "合成客户",
        "description": f"请按订单政策提交部分退款申请，只申请 {cents // 100}.{cents % 100:02d} 元，不能申请全额。",
    })["ticket"]
    run = post(client, f"/api/tickets/{ticket['id']}/runs", agent, {
        "idempotencyKey": f"relay-run-{number}"})["run"]
    if not (run["approvalId"] and run["proposal"]["amountCents"] == cents
            and run["proposal"]["action"] == "refund" and run["demoMode"]):
        raise RuntimeError("demo did not propose the requested amount")
    return (f"/api/approvals/{run['approvalId']}/decision", login("reviewer"),
            {"decision": decision, "reason": "主管核对合成工单", "idempotencyKey": f"relay-review-{number}"})


def _child(source, merchant, mode, fault, order_id, cents):
    with demo_client(source) as client:
        box = Outbox(source, clock=lambda: 0)
        if mode != "direct":
            box.install()
        merchant.install()
        request = proposal(client, order_id, cents)
        db = client.app.state.db
        connect = db.connect

        @contextmanager
        def cut_at_commit(write=False):
            with connect(write=write) as con:
                yield con
                if write and fault == "rollback":
                    # Both writes must have executed before killing this transaction.
                    if not con.execute("SELECT 1 FROM refunds JOIN relay_outbox q ON q.refund_id=refunds.id").fetchone():
                        raise RuntimeError("outbox not written inside approval")
                    os._exit(CRASH)
            if write and fault == "after_approval":
                os._exit(CRASH)

        with patch.object(db, "connect", cut_at_commit):
            refund = post(client, *request)["refund"]
        event = Event("aurora", refund["id"], refund["approvalId"], refund["orderId"], refund["amountCents"])
        claim = None if mode == "direct" else box.claim()
        if mode != "direct" and (not claim or claim.event != event):
            raise RuntimeError("outbox and decision disagree")
        if fault == "before_send":
            os._exit(CRASH)

        send = merchant.post

        def lose_reply(payload):
            send(payload)  # Returns only once the independent merchant has committed.
            os._exit(CRASH)

        if fault == "after_merchant":
            with patch.object(merchant, "post", lose_reply):
                if claim:
                    box.deliver(claim, merchant)
                else:
                    merchant.post(event)
        raise RuntimeError("fault was not reached")


def crash(source, merchant, mode, fault, order_id, cents):
    proc = get_context("spawn").Process(target=_child, args=(source, merchant, mode, fault, order_id, cents))
    proc.start()
    proc.join(timeout=45)
    if proc.is_alive():
        proc.kill()
        proc.join()
        raise TimeoutError(f"{mode}/{fault}")
    if proc.exitcode != CRASH:
        raise RuntimeError(f"{mode}/{fault}: unexpected child exit {proc.exitcode}")
    return proc.exitcode


def snapshot(source, merchant, order_id, cents):
    """Read both files directly. Compare identities before dropping random IDs."""
    with source.connect() as con:
        approvals = con.execute("SELECT * FROM approvals").fetchall()
        refunds = [Event.from_row(r) for r in con.execute("SELECT *,id AS refund_id FROM refunds")]
        has_box = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_outbox'").fetchone()
        jobs = con.execute("SELECT * FROM relay_outbox").fetchall() if has_box else []
        balance = con.execute("SELECT refunded_cents FROM orders WHERE id=?", (order_id,)).fetchone()[0]
    if len(approvals) != 1 or len(refunds) != 1 or len(jobs) != int(bool(has_box)):
        raise RuntimeError("expected one approval, one refund and one job per installed outbox")
    approval, event = approvals[0], refunds[0]
    job = jobs[0] if jobs else None
    if not (approval["status"] == "approved" and approval["requested_by"] == "aurora-agent"
            and approval["decided_by"] == "aurora-reviewer" and balance == approval["amount_cents"] == cents
            and approval["order_id"] == order_id and approval["tenant_id"] == "aurora"
            and event == Event("aurora", event.refund_id, approval["id"], order_id, cents)
            and (not job or Event.from_row(job) == event)):
        raise RuntimeError("source records disagree with the reviewed request")
    with merchant.db.connect() as con:
        entries = {r["receipt_id"]: Event.from_row(r)
                   for r in con.execute("SELECT * FROM merchant_entries ORDER BY receipt_id")}
    receipt = job["receipt_id"] if job else None
    if receipt is not None and entries.get(receipt) != event:
        raise RuntimeError("local receipt does not identify the expected merchant entry")
    return {
        "approval": approval["status"], "sourceCents": [e.amount_cents for e in refunds],
        "state": job["state"] if job else "none", "generation": job["generation"] if job else 0,
        "receipt": receipt, "merchantCents": [e.amount_cents for e in entries.values()],
    }, Counter(refunds) == Counter(entries.values())


def run_case(order_id, cents, mode, fault):
    with TemporaryDirectory(prefix="casedesk-relay-") as folder:
        source = Database(str(Path(folder) / "source.sqlite3"))
        receiver = AppendOnlyMerchant if mode == "retry" else Merchant
        merchant = receiver(Database(str(Path(folder) / "merchant.sqlite3")))
        code = crash(source, merchant, mode, fault, order_id, cents)
        before, _ = snapshot(source, merchant, order_id, cents)
        recovery = "none"
        if mode != "direct":
            # The child used t=0. Advance logical time to lease expiry, without sleeping.
            box = Outbox(source, clock=lambda: 30)
            claim = box.claim()
            if not claim:
                raise RuntimeError("missing recovery task")
            recovery = box.deliver(claim, merchant)
            if box.claim() is not None:
                raise RuntimeError("terminal job was reclaimed")
        after, matched = snapshot(source, merchant, order_id, cents)
        return {"orderId": order_id, "amountCents": cents, "mode": mode, "fault": fault,
                "exitCode": code, "before": before, "after": after,
                "recovery": recovery, "matched": matched}


def replay():
    cases = [run_case(*request, mode, fault) for request, mode, fault in product(INPUTS, MODES, FAULTS)]
    return {"schemaVersion": 1, "cases": cases}
