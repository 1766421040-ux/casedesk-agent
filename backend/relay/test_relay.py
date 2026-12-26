"""End-to-end tests use temporary databases, real ASGI requests and demo accounts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.db import Database
from .core import Event, Merchant, Outbox, PayloadConflict, Receipt
from .demo import AppendOnlyMerchant, CRASH, INPUTS, crash, demo_client, post, proposal, replay


def rows(db, table):
    with db.connect() as con:
        return [dict(row) for row in con.execute(f"SELECT * FROM {table} ORDER BY rowid")]


@pytest.fixture
def stores(tmp_path):
    return Database(str(tmp_path / "case.sqlite3")), Merchant(Database(str(tmp_path / "shop.sqlite3")))


@pytest.fixture
def lab(stores):
    source, merchant = stores
    with demo_client(source) as client:
        box = Outbox(source, clock=lambda: 0)
        box.install()
        merchant.install()
        yield client, box, merchant


@pytest.fixture
def approved(lab):
    client, box, merchant = lab
    request = proposal(client, *INPUTS[0])
    result = post(client, *request)
    assert post(client, *request) == result
    assert len(rows(box.source, "relay_outbox")) == 1
    return box, merchant


def test_replay_matches_frozen_evidence_and_expected_failures():
    report = replay()
    assert report == json.loads(Path(__file__).with_name("evidence.json").read_text(encoding="utf-8"))
    assert len(report["cases"]) == 18
    for case in report["cases"]:
        mode, fault, cents = case["mode"], case["fault"], case["amountCents"]
        before, after = case["before"], case["after"]
        direct, committed = mode == "direct", fault == "after_merchant"
        assert case["exitCode"] == CRASH and before["receipt"] is None
        assert before["merchantCents"] == ([cents] if committed else [])
        assert before["sourceCents"] == after["sourceCents"] == [cents]
        assert before["state"] == ("none" if direct else "ready" if fault == "after_approval" else "leased")
        copies = int(committed) if direct else 1 + int(committed and mode == "retry")
        assert case["matched"] == (copies == 1)
        assert after["merchantCents"] == [cents] * copies
        assert after["state"] == ("none" if direct else "delivered")
        assert after["receipt"] == (None if direct else copies)
        assert after["generation"] == before["generation"] + int(not direct)
        assert (case["recovery"] == "recovered") == (committed and mode == "reconcile")


def test_kill_inside_approval_rolls_back_refund_and_task(stores):
    source, merchant = stores
    assert crash(source, merchant, "reconcile", "rollback", *INPUTS[0]) == CRASH
    assert [r["status"] for r in rows(source, "approvals")] == ["pending"]
    assert not any(r["refunded_cents"] for r in rows(source, "orders"))
    assert not any(rows(source, table) for table in ("decisions", "refunds", "relay_outbox"))
    assert Outbox(source).claim() is None
    assert not rows(merchant.db, "merchant_entries")


def test_pending_and_rejected_have_no_event(lab):
    client, box, merchant = lab
    request = proposal(client, *INPUTS[1], decision="reject")
    assert box.claim() is None
    result = post(client, *request)
    assert result["approval"]["status"] == "rejected" and result["refund"] is None
    assert box.claim() is None and not rows(box.source, "refunds")
    assert not rows(merchant.db, "merchant_entries")


def test_distinct_cases_same_order_same_cents_and_other_tenant(lab):
    client, box, merchant = lab
    for number, order in enumerate(("AURORA-1001", "AURORA-1001", "HARBOR-1001"), 1):
        post(client, *proposal(client, order, 5550, number))
    for _ in range(3):
        assert box.deliver(box.claim(), merchant) == "posted"
    assert box.claim() is None
    entries = rows(merchant.db, "merchant_entries")
    assert [e["tenant_id"] for e in entries] == ["aurora", "aurora", "harbor"]
    assert len({e["refund_id"] for e in entries}) == 3
    assert [e["amount_cents"] for e in entries] == [5550] * 3


def test_reassigning_reopened_ticket_does_not_redirect_refund(lab):
    client, box, merchant = lab
    approval = post(client, *proposal(client, *INPUTS[0]))["approval"]
    url = "/api/tickets/" + approval["ticketId"]
    agent = post(client, "/api/auth/login", {}, {"email": "agent@aurora.demo", "password": "DemoPass!2026"})
    headers = {"Authorization": "Bearer " + agent["token"]}
    version = client.get(url, headers=headers).json()["ticket"]["version"]
    ticket = post(client, url + "/transition", headers, {
        "action": "reopen", "reason": "补充订单信息", "expectedVersion": version})["ticket"]
    client.patch(url, headers=headers, json={"orderId": "AURORA-1002", "expectedVersion": ticket["version"]}).raise_for_status()
    assert box.deliver(box.claim(), merchant) == "posted"
    assert rows(merchant.db, "merchant_entries")[0]["order_id"] == "AURORA-1001"


@pytest.mark.parametrize("change", ["decided_by='harbor-reviewer'", "requested_by='harbor-agent'", "status='pending'"])
def test_inconsistent_source_is_held_before_send(approved, change):
    box, merchant = approved
    with box.source.connect(write=True) as con:
        con.execute("UPDATE approvals SET " + change)
    assert box.deliver(box.claim(), merchant) == "conflict"
    assert box.claim() is None and not rows(merchant.db, "merchant_entries")


def test_malformed_event_does_not_starve_next_job(lab):
    client, box, merchant = lab
    post(client, *proposal(client, *INPUTS[0]))
    with box.source.connect(write=True) as con:
        con.execute("UPDATE relay_outbox SET amount_cents=3.5")
    post(client, *proposal(client, *INPUTS[1], number=2))
    assert box.deliver(box.claim(), merchant) == "posted"
    assert [job["state"] for job in rows(box.source, "relay_outbox")] == ["conflict", "delivered"]
    assert rows(merchant.db, "merchant_entries")[0]["amount_cents"] == INPUTS[1][1]


def test_concurrent_claims_and_concurrent_merchant_replays(approved):
    box, merchant = approved
    with ThreadPoolExecutor(max_workers=8) as pool:
        claims = [c for c in pool.map(lambda _: box.claim(), range(8)) if c]
        assert len(claims) == 1
        event = claims[0].event
        receipts = list(pool.map(merchant.post, [event] * 8))
    assert len(set(receipts)) == 1 and len(rows(merchant.db, "merchant_entries")) == 1
    for changes in ({"order_id": "AURORA-1002"}, {"approval_id": "other"}, {"amount_cents": 5549}):
        with pytest.raises(PayloadConflict):
            merchant.post(replace(event, **changes))
    assert merchant.lookup("harbor", event.refund_id) is None
    assert merchant.lookup_by_id("harbor", receipts[0].receipt_id) is None
    other = merchant.post(replace(event, tenant_id="harbor", order_id="HARBOR-1001"))
    assert other.receipt_id != receipts[0].receipt_id


@pytest.mark.parametrize("retry", [False, True])
def test_existing_mismatch_stays_visible_without_retry_loop(approved, retry):
    box, merchant = approved
    claim = box.claim()
    existing = merchant.post(replace(claim.event, amount_cents=5551))
    if retry:
        box.clock = lambda: 30
        claim = box.claim()
    assert box.deliver(claim, merchant) == "conflict"
    job, = rows(box.source, "relay_outbox")
    assert job["state"] == "conflict" and job["receipt_id"] is None
    assert json.loads(job["observed"]) == asdict(existing)
    assert box.claim() is None and len(rows(merchant.db, "merchant_entries")) == 1


@pytest.mark.parametrize("wrong", ["order", "amount", "receipt_id", "lookup_type", "bad_row"])
def test_do_not_accept_a_wrong_receipt(approved, wrong):
    box, merchant = approved
    claim = box.claim()
    actual = merchant.post(claim.event)
    if wrong == "bad_row":
        with merchant.db.connect(write=True) as con:
            con.execute("UPDATE merchant_entries SET amount_cents=3.5")
        result = box.deliver(claim, merchant)
    else:
        fake = {
            "order": Receipt(1, replace(claim.event, order_id="AURORA-1002")),
            "amount": Receipt(1, replace(claim.event, amount_cents=5549)),
            "receipt_id": Receipt(actual.receipt_id + 1, claim.event),
            "lookup_type": Receipt(True, claim.event),
        }[wrong]
        with patch.object(merchant, "lookup_by_id" if wrong == "lookup_type" else "post", return_value=fake):
            result = box.deliver(claim, merchant)
    assert result == "conflict" and box.claim() is None
    assert rows(box.source, "relay_outbox")[0]["receipt_id"] is None


def test_unknown_then_query_timeout_does_not_send_blindly(approved):
    box, merchant = approved
    claim = box.claim()
    with patch.object(merchant, "lookup_by_id", side_effect=TimeoutError):
        assert box.deliver(claim, merchant) == "unknown"
    assert merchant.lookup("aurora", claim.event.refund_id)
    box.clock = lambda: 29
    assert box.claim() is None
    box.clock = lambda: 30
    with patch.object(merchant, "post", side_effect=AssertionError("blind resend")):
        with patch.object(merchant, "lookup", side_effect=TimeoutError):
            assert box.deliver(box.claim(), merchant) == "unknown"
        box.clock = lambda: 60
        assert box.deliver(box.claim(), merchant) == "recovered"
    assert len(rows(merchant.db, "merchant_entries")) == 1


def test_expired_worker_cannot_replace_a_newer_receipt(approved):
    box, merchant = approved
    first = box.claim()
    send = merchant.post

    def late_response(event):
        receipt = send(event)
        box.clock = lambda: 30
        assert box.deliver(box.claim(), merchant) == "recovered"
        return replace(receipt, event=replace(event, amount_cents=999))

    with patch.object(merchant, "post", late_response):
        assert box.deliver(first, merchant) == "stale"
    assert box.deliver(first, merchant) == "stale"
    job, = rows(box.source, "relay_outbox")
    assert (job["state"], job["generation"], job["receipt_id"]) == ("delivered", 2, 1)


@pytest.mark.parametrize("receiver, expected", [(AppendOnlyMerchant, [1, 1, 2]), (Merchant, [1, 1, 1])])
def test_request_cache_expiry_vs_durable_business_key(tmp_path, receiver, expected):
    merchant = receiver(Database(str(tmp_path / "shop.sqlite3")))
    merchant.install()
    event = Event("aurora", "refund-1", "approval-1", "AURORA-1001", 5550)
    cache = {}

    def send(request_id, now):
        if request_id not in cache or cache[request_id][0] <= now:
            cache[request_id] = now + 10, merchant.post(event)
        return cache[request_id][1].receipt_id

    assert [send("request-1", now) for now in (0, 9, 10)] == expected
    assert len(rows(merchant.db, "merchant_entries")) == len(set(expected))
