"""A same-amount workload. Never reconcile by amount or order alone."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

from app.db import Database
from relay.core import Event, Merchant, Outbox
from relay.demo import demo_client, post, proposal

FAULTS = ("normal", "before_post", "after_commit", "verify_timeout",
          "wrong_amount", "lease_lost", "wrong_order", "preexisting")


class InterruptedMerchant(Merchant):
    def __init__(self, db, fault):
        super().__init__(db)
        self.fault = fault

    def post(self, event):
        if self.fault == "before_post":
            raise TimeoutError("interrupted before send")
        receipt = super().post(event)
        if self.fault == "after_commit":
            raise TimeoutError("interrupted before receipt")
        return receipt

    def lookup_by_id(self, tenant_id, receipt_id):
        if self.fault == "verify_timeout":
            raise TimeoutError("interrupted before verification")
        return super().lookup_by_id(tenant_id, receipt_id)


def drain(source, mirror, modes, now):
    gate = Barrier(12, timeout=30)

    def worker():
        box = Outbox(source, clock=lambda: now)
        outcomes = []
        gate.wait()
        while (claim := box.claim()) is not None:
            mode = modes[claim.event] if now == 0 else "normal"
            if mode == "lease_lost":
                outcomes.append("abandoned")
            else:
                outcomes.append(box.deliver(claim, InterruptedMerchant(mirror, mode)))
        return outcomes

    with ThreadPoolExecutor(max_workers=12) as pool:
        jobs = [pool.submit(worker) for _ in range(12)]
        return Counter(step for job in jobs for step in job.result(timeout=90))


def test_reconcile_two_tenants(tmp_path):
    source = Database(str(tmp_path / "source.sqlite3"))
    merchant = Merchant(Database(str(tmp_path / "mirror.sqlite3")))
    merchant.install()
    modes, expected = {}, {}
    # Use actual API approvals and distinct tickets, not fabricated source rows.
    with demo_client(source) as client:
        Outbox(source).install()
        for i in range(48):
            tenant = ("aurora", "harbor")[i % 2]
            name = tenant.upper() + "-1001"
            mode = FAULTS[(i // 2) % len(FAULTS)]
            result = post(client, *proposal(client, name, 500, number=i+1))["refund"]
            event = Event(tenant, result["id"], result["approvalId"], name, 500)
            modes[event] = mode
            other = event
            if mode == "wrong_amount":
                other = replace(event, amount_cents=501)
            elif mode == "wrong_order":
                other = replace(event, order_id=tenant.upper() + "-1002")
            if mode == "preexisting" or other != event:
                merchant.post(other)
            expected[event] = other

    assert len(modes) == 48
    assert drain(source, merchant.db, modes, 0) == {
        "posted": 12, "conflict": 12, "abandoned": 6, "unknown": 18,
    }
    assert drain(source, merchant.db, modes, 30) == {"posted": 12, "recovered": 12}
    assert not Outbox(source, clock=lambda: 60).claim()
    with source.connect() as con:
        final = {Event.from_row(r): (r["state"], r["receipt_id"])
                 for r in con.execute("SELECT * FROM relay_outbox")}
    with merchant.db.connect() as con:
        entries = {r["receipt_id"]: Event.from_row(r) for r in con.execute("SELECT * FROM merchant_entries")}
    assert len(entries) == 48 and set(entries.values()) == set(expected.values())
    assert set(final) == set(expected)
    for event, (state, number) in final.items():
        if expected[event] != event:
            assert (state, number) == ("conflict", None)
        else:
            assert state == "delivered" and entries[number] == event
