"""Synthetic local ASGI checks. No provider calls or payment actions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
from threading import Event
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from shiftboard import create_app, Limits
from shiftboard.experiment import HERE, URL, login, run
from shiftboard.tracecheck import verify, webpage
from workbench.config import Settings


class Bench:
    def __init__(self, db, limits=Limits()):
        self.db = db
        self.tick = 1_800_000_000
        self.limits = limits

    def start(self):
        self.settings = Settings(database_path=str(self.db))
        self.app = create_app(self.settings, clock=lambda: self.tick, limits=self.limits)
        self.client = TestClient(self.app).__enter__()
        self.agent = login(self.client)

    def stop(self):
        self.client.__exit__(None, None, None)

    def call(self, method, path, headers=None, expected=200, **args):
        response = self.client.request(method, path, headers=headers or self.agent, **args)
        assert response.status_code == expected, response.text
        return response.json()

    def capture(self, request_id="capture-01", user=None, expected=200, **fields):
        return self.call("POST", URL, headers=user, expected=expected, json={
            "requestId": request_id, **fields,
        })

    def sheet(self, request_id="capture-01", user=None, **fields):
        return URL + "/" + self.capture(request_id, user, **fields)["scan"]["id"]

    def page(self, path, user=None, expected=200, **params):
        return self.call("GET", path, headers=user, expected=expected, params=params)

    def check(self, path, ticket, version=1, user=None, expected=200):
        return self.call("POST", path + "/checks", headers=user, expected=expected,
                         json={"ticketId": ticket, "version": version})

    def transition(self, ticket, action="resolve", version=1):
        return self.call("POST", "/api/tickets/" + ticket + "/transition",
                         json={"action": action, "expectedVersion": version, "reason": "两次读取之间变动"})

    def add(self, subject="新到工单", text="请代为查询保修结果。"):
        return self.call("POST", "/api/tickets", expected=201, json={
            "subject": subject, "description": text, "customerName": "示范客户",
        })["ticket"]["id"]


@pytest.fixture
def bench(tmp_path):
    obj = Bench(tmp_path / "desk.sqlite3")
    obj.start()
    try:
        yield obj
    finally:
        obj.stop()


def test_offset_skips_still_open_ticket_and_manifest_does_not(bench):
    sheet = bench.sheet()
    before = bench.page("/api/tickets", status="open")["items"]
    batch = [t["id"] for t in before]
    page = bench.page(sheet, limit=2)
    assert [r["ticketId"] for r in page["items"]] == batch[:2]
    bench.transition(batch[0])
    after = bench.page("/api/tickets", status="open", limit=2, offset=2)
    assert [t["id"] for t in after["items"]] == batch[3:]
    assert [r["ticketId"] for r in bench.page(sheet, offset=2, limit=2)["items"]] == batch[2:]
    now = bench.page(sheet)
    assert now["summary"]["departed"] == 1
    assert now["items"][0]["membership"] == "left"
    assert now["items"][0]["status"] == "resolved"
    assert bench.page(sheet, offset=99)["items"] == []
    assert bench.page(sheet, limit=51, expected=422)["error"]["code"] == "VALIDATION_ERROR"


def test_closed_then_reopened_same_appearance_invalidates_ack_and_next_round(bench):
    sheet = bench.sheet()
    old = bench.page(sheet)["items"]
    first, second = [r["ticketId"] for r in old[:2]]
    a = bench.check(sheet, first)
    bench.tick += 1
    assert bench.check(sheet, first) == a
    bench.check(sheet, second)
    bench.transition(first)
    bench.transition(first, "reopen", version=2)
    error = bench.check(sheet, first, expected=409)
    assert error["error"]["code"] == "VERSION_CHANGED"
    now = bench.page(sheet)
    assert now["summary"]["checked"] == 1 and now["summary"]["stale"] == 1
    assert now["summary"]["nextUnchecked"] == 0
    assert now["summary"]["departed"] == 0 and now["summary"]["changed"] == 1
    item = now["items"][0]
    assert (item["subject"], item["status"]) == (old[0]["subject"], old[0]["status"])
    assert (item["membership"], item["check"], item["version"]) == ("changed", "stale", 3)
    new = bench.add()
    next_id = bench.sheet("new-round", previousId=now["scan"]["id"])
    data = bench.page(next_id)
    assert data["summary"]["carried"] == 1
    fresh = {x["ticketId"]: x for x in data["items"]}
    assert fresh[second]["carried"] and fresh[first]["check"] == fresh[new]["check"] == "unchecked"
    assert bench.check(sheet, first, 3)["version"] == 3
    # A late acknowledgement on the old sheet never rewrites the newer sheet.
    assert bench.page(next_id)["summary"]["checked"] == 1


def test_only_explicit_recipient_has_access_and_check_progress_is_personal(bench):
    colleague = login(bench.client, "reviewer")
    other = login(bench.client, "reviewer", "harbor")
    private = bench.sheet()
    public = bench.sheet("assigned-1", recipientId="aurora-reviewer")
    for path, unseen in [(private, colleague), (private, other), (public, other)]:
        assert bench.page(path, unseen, expected=404)["error"]["code"] == "SCAN_NOT_FOUND"
        bench.check(path, "aurora-ticket-1", user=unseen, expected=404)
        bench.capture("clone-hidden", unseen, expected=404, previousId=path.split("/")[-1])
    assert [x["id"] for x in bench.page(URL, colleague)["scans"]] == [public.split("/")[-1]]
    assert not bench.page(URL, other)["scans"]
    assert bench.client.get(public).status_code == 401
    bench.capture("other-tenant", recipientId="harbor-reviewer", expected=422)
    bench.capture("same-person", recipientId="aurora-agent", expected=422)
    bench.check(public, "harbor-ticket-1", expected=404)
    bench.check(public, "aurora-ticket-1")
    assert bench.page(public, colleague)["summary"]["checked"] == 0
    assert bench.page(public, colleague)["summary"]["peerChecked"] == 1
    bench.check(public, "aurora-ticket-2", user=colleague)
    assert bench.page(public)["summary"]["peerChecked"] == 1
    follower = bench.sheet("own-next", user=colleague, previousId=public.split("/")[-1])
    carried = [r["ticketId"] for r in bench.page(follower, colleague)["items"] if r["carried"]]
    assert carried == ["aurora-ticket-2"]
    bench.page(follower, expected=404)


def test_literal_query_and_late_matches(bench):
    query = "q%_\\O'Ne"
    sheet = bench.sheet(q=query)
    assert not bench.page(sheet)["items"]
    bench.add("q00x\\O'Ne")
    ticket = bench.add(query.lower())
    delta = bench.page(sheet)
    assert delta["newMatches"] == 1 and not delta["items"]
    assert [i["id"] for i in delta["newest"]] == [ticket]
    assert bench.page("/api/tickets", status="open", q=query)["total"] == 1
    second = bench.sheet("second-query", q=query, previousId=delta["scan"]["id"])
    bench.call("PATCH", "/api/tickets/" + ticket, json={"expectedVersion": 1, "subject": "无关工单"})
    edited = bench.page(second)
    assert edited["summary"]["departed"] == 1
    assert edited["items"][0]["status"] == "open"
    assert edited["items"][0]["membership"] == "left"
    bench.capture("different-query", q="新输入", previousId=delta["scan"]["id"], expected=409)
    bench.capture("nul-in-q", q="hi\0bye", expected=422)


def test_retry_capacity_expiration_and_persistent_restart(bench):
    bench.app.state.shiftboard.limits = replace(bench.limits, per_owner=1, tickets=3, lifetime_seconds=30)
    assert bench.capture(expected=409)["error"]["code"] == "TOO_MANY_TICKETS"
    assert not bench.page(URL)["scans"]
    scan = bench.capture(q="耳机")["scan"]
    sheet = URL + "/" + scan["id"]
    booked = bench.check(sheet, "aurora-ticket-1")
    bench.add("另一副耳机")
    bench.tick += 1
    assert bench.capture(q="耳机") == {"scan": scan, "replayed": True}
    assert bench.capture(q="发票", expected=409)["error"]["code"] == "SCAN_KEY_CONFLICT"
    assert bench.capture("new-capture", q="耳机", expected=409)["error"]["code"] == "TOO_MANY_SCANS"
    bench.stop()
    bench.start()
    assert bench.check(sheet, "aurora-ticket-1") == booked
    assert bench.page(sheet)["newMatches"] == 1
    bench.tick += 29
    bench.page(sheet, expected=410)
    bench.check(sheet, "aurora-ticket-1", expected=410)
    assert bench.page(URL)["scans"] == []
    bench.sheet("purge-expired")
    bench.page(sheet, expected=404)
    with bench.app.state.db.connect() as con:
        for table in ("shift_members", "shift_checks"):
            assert con.execute("SELECT count(*) FROM " + table + " WHERE scan=?", (scan["id"],)).fetchone()[0] == 0


def test_board_idempotency_under_contention(bench):
    with ThreadPoolExecutor(5) as pool:
        sheets = list(pool.map(lambda _: bench.capture(), range(5)))
    assert sum(not x["replayed"] for x in sheets) == 1
    assert len({x["scan"]["id"] for x in sheets}) == 1
    assert len(bench.page(URL)["scans"]) == 1


def test_writer_can_commit_during_a_page_but_cannot_tear_it(bench):
    seat, resume, timeout = Event(), Event(), Event()
    sheet = bench.sheet()
    before = bench.page(sheet)
    db = bench.app.state.db
    connect = db.connect

    def observe(sql):
        if "m.position, m.ticket" in sql:
            seat.set()
            if not resume.wait(30):
                timeout.set()

    @contextmanager
    def traced(write=False):
        with connect(write=write) as con:
            if not write:
                con.set_trace_callback(observe)
            yield con

    with patch.object(db, "connect", traced), ThreadPoolExecutor(1) as pool:
        request = pool.submit(bench.page, sheet)
        try:
            assert seat.wait(20)
            bench.transition(before["items"][0]["ticketId"])
        finally:
            resume.set()
        assert request.result(timeout=30) == before
    assert not timeout.is_set()
    after = bench.page(sheet)
    assert after["summary"]["departed"] == 1 and after["items"][0]["membership"] == "left"


def test_invalid_rows_and_retry_of_stale_marks(bench):
    ticket = bench.add()
    sheet = bench.sheet()
    bench.check(sheet, ticket, True, expected=422)
    bench.check(sheet, ticket, "1", expected=422)
    late = bench.add()
    bench.check(sheet, late, expected=404)
    # Simulate an unavailable imported record, without changing the API's
    # normal no-delete contract or touching ledger rows.
    with bench.app.state.db.connect(write=True) as con:
        con.execute("UPDATE tickets SET tenant_id='harbor' WHERE id=?", (ticket,))
    p = bench.page(sheet)
    unavailable = next(x for x in p["items"] if x["ticketId"] == ticket)
    assert p["summary"]["missing"] == 1
    assert unavailable["membership"] == "missing" and unavailable["subject"] is None
    assert unavailable["check"] == "unavailable" and not unavailable["peerChecked"]
    bench.check(sheet, ticket, expected=404)


def test_partial_capture_rolls_back_and_retry_can_succeed(bench):
    db = bench.app.state.db
    with db.connect(write=True) as con:
        con.execute("""CREATE TRIGGER reject_third BEFORE INSERT ON shift_members
                       WHEN NEW.position=2 BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
    bench.capture(expected=503)
    assert not bench.page(URL)["scans"]
    with db.connect(write=True) as con:
        assert not con.execute("SELECT 1 FROM shift_members").fetchone()
        con.execute("DROP TRIGGER reject_third")
    assert bench.capture()["scan"]["total"] == 4


def test_stored_evidence_and_live_examples():
    record = json.loads((HERE / "receipts.json").read_text(encoding="utf8"))
    summary = verify(record)
    assert webpage(record, summary) == (HERE / "replay.html").read_text(encoding="utf8")
    assert summary["byMethod"]["manifest"]["exactAndFresh"] == 64
    for mask in (1, 63):
        actual = run([mask])
        assert actual["histories"] == [record["histories"][mask]]
    record["histories"][0]["remaining"]["manifest"] = []
    with pytest.raises(ValueError, match="Case 0"):
        verify(record)


def test_pages_and_docs_are_available(bench):
    for url in ("/", "/replay"):
        page = bench.client.get(url)
        assert page.status_code == 200 and "交班" in page.text
        assert page.headers["cache-control"] == "no-store"
    assert "/api/shiftboard" in bench.client.get("/openapi.json").json()["paths"]


def test_existing_workbench_database_round_trip(tmp_path):
    """Upgrade a populated workbench, run its unmodified app, then resume the handover."""
    from workbench import create_app as legacy

    path = str(tmp_path / "existing.sqlite3")
    settings = Settings(database_path=path, demo_seed=False)
    params = {"status": "open", "q": "  班组交接  "}
    with TestClient(legacy(replace(settings, demo_seed=True))) as client:
        auth = login(client)
        row = client.post("/api/tickets", headers=auth, json={
            "subject": "班组交接用例", "description": "尚需补充配送日期。", "customerName": "合成客户",
        }).json()["ticket"]
        original = client.get("/api/tickets", headers=auth, params=params).json()
        assert original["items"] == [row]
        assert URL not in client.get("/openapi.json").json()["paths"]
    with TestClient(create_app(settings)) as client:
        auth = login(client)
        assert client.get("/api/tickets", headers=auth, params=params).json() == original
        scan = client.post(URL, headers=auth, json={
            "q": params["q"], "requestId": "existing-db",
        }).json()["scan"]
        assert scan["total"] == 1 and scan["q"] == params["q"].strip()
        sheet = URL + "/" + scan["id"]
        assert client.post(sheet + "/checks", headers=auth, json={
            "ticketId": row["id"], "version": row["version"],
        }).status_code == 200
    with TestClient(legacy(settings)) as client:
        auth = login(client)
        assert client.get("/api/tickets", headers=auth, params=params).json() == original
        assert client.patch("/api/tickets/" + row["id"], headers=auth, json={
            "expectedVersion": row["version"], "description": "已确认改到周五送达。",
        }).status_code == 200
    with TestClient(create_app(settings)) as client:
        data = client.get(sheet, headers=login(client)).json()
        assert data["scan"] == scan
        assert data["newMatches"] == 0 and data["summary"]["stale"] == 1
        assert data["items"][0]["description"] == "已确认改到周五送达。"
        assert data["items"][0]["membership"] == "changed"
