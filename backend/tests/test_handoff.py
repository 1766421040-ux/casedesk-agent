"""Real API races and negative controls for the final SQLite handoff."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading

from fastapi.testclient import TestClient
import pytest

from app.db import dumps
from app.handoff import settle
from app.main import create_app
from evaluate_recovery import SCENARIOS, run_case


URL = "/api/tickets/aurora-ticket-1/runs"
REQUEST = {"idempotencyKey": "guarded-proposal"}


@pytest.mark.parametrize("case", SCENARIOS, ids=lambda c: c.name)
def test_process_and_commit_boundaries(tmp_path, case):
    result = run_case(tmp_path, case)
    assert result["passed"], result
    if case.change:
        assert result["terminationReason"] == "context_changed"
    if case.name in {"guard_saved", "shipping_reply", "approval_uncommitted"}:
        assert result["recovery"] == "restart"
    if case.name == "handoff_timeout_before":
        assert result["recovery"] == "write_retry"
    if case.name in {"handoff_timeout_after", "approval_committed"}:
        assert result["recovery"] is None  # read the original result, do not rewrite it


def test_real_publication_between_guard_and_commit_blocks_pending_approval(client, auth, app, monkeypatch):
    started, release = threading.Event(), threading.Event()
    original = app.state.workflow.replace_step

    def pause(run_id, step, guarded_state=None):
        original(run_id, step, guarded_state)
        if guarded_state is not None:
            started.set()
            assert release.wait(10)

    headers, reviewer = auth(), auth("reviewer")
    doc = next(d for d in client.get("/api/knowledge", headers=headers).json()["items"] if d["category"] == "refund")
    monkeypatch.setattr(app.state.workflow, "replace_step", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.post, URL, headers=headers, json=REQUEST)
        try:
            assert started.wait(10)
            response = client.post(f"/api/knowledge/{doc['id']}/publish", headers=reviewer, json={
                "expectedVersion": doc["version"], "title": doc["title"] + "（已复核）",
                "body": doc["body"], "reason": "复核政策版本",
            })
            assert response.status_code == 201
        finally:
            release.set()
        run = future.result().json()["run"]
    assert run["status"] == "failed" and run["terminationReason"] == "context_changed"
    assert run["error"]["type"] == "policy" and run["approvalId"] is None
    assert client.get("/api/approvals", headers=reviewer).json()["items"] == []
    assert client.post(URL, headers=headers, json=REQUEST).json()["run"] == run
    retry = client.post(URL, headers=headers, json={"idempotencyKey": "fresh-policy"}).json()["run"]
    assert retry["approvalId"] and all(e["version"] == 2 for e in retry["evidence"])


def stage(client, headers, monkeypatch):
    # Complete the real graph but pause before its second transaction.
    def pause(db, run_id, **kwargs):
        with db.connect() as con:
            return json.loads(con.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()[0])

    with monkeypatch.context() as patch:
        patch.setattr("app.agent.settle", pause)
        staged = client.post(URL, headers=headers, json=REQUEST).json()["run"]
    assert staged["status"] == "running" and staged["checkpoint"]["guardId"] == staged["steps"][-1]["id"]
    assert not staged["approvalId"] and client.get("/api/approvals", headers=headers).json()["items"] == []
    return staged


@pytest.mark.parametrize("mutation", [
    "guard", "actor", "version", "legacy", "missing_call", "changed_amount", "ticket", "order",
    "bool_version", "float_argument", "steps_type", "calls_type", "evidence_type",
])
def test_partial_or_mismatched_checkpoint_never_creates_approval(client, app, auth, monkeypatch, mutation):
    run = stage(client, auth(), monkeypatch)
    if mutation == "guard":
        run["checkpoint"]["guardId"] = "another-guard"
    elif mutation == "actor":
        run["checkpoint"]["actorId"] = "harbor-agent"
    elif mutation == "version":
        run["checkpoint"]["version"] = 99
    elif mutation == "legacy":
        run.pop("checkpoint")  # completed v2 trace, no supported checkpoint
    elif mutation == "missing_call":
        run["toolCalls"].pop()
    elif mutation == "changed_amount":
        run["steps"][-1]["output"]["result"]["proposal"]["amountCents"] = 100
    elif mutation == "bool_version":
        run["checkpoint"]["ticketVersion"] = True  # True == 1 in Python
    elif mutation == "float_argument":
        run["toolCalls"][-1]["arguments"]["proposal"]["amountCents"] = 29900.0
    elif mutation in {"steps_type", "calls_type", "evidence_type"}:
        run[{"steps_type": "steps", "calls_type": "toolCalls", "evidence_type": "evidence"}[mutation]] = 2
    with app.state.db.connect(write=True) as con:
        if mutation == "ticket":
            con.execute("UPDATE tickets SET version=version+1 WHERE id=?", (run["ticketId"],))
        if mutation == "order":
            con.execute("UPDATE tickets SET order_id='AURORA-1002' WHERE id=?", (run["ticketId"],))
        con.execute("UPDATE runs SET payload=? WHERE id=?", (dumps(run), run["id"]))
    with TestClient(create_app(app.state.settings)) as restarted:
        failed = restarted.get(f"/api/runs/{run['id']}", headers=auth()).json()["run"]
        assert failed["status"] == "failed" and "checkpoint" not in failed
        assert not failed["approvalId"] and failed["proposal"] is None
        expected = {"ticket": "context_changed", "order": "context_changed", "legacy": "process_interrupted"}
        assert failed["terminationReason"] == expected.get(mutation, "checkpoint_invalid")
        assert restarted.get("/api/approvals", headers=auth()).json()["items"] == []
        assert restarted.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 0


def test_recovery_is_idempotent_and_keeps_original_reviewer_identity(client, auth, app, monkeypatch):
    reviewer = auth("reviewer")
    staged = stage(client, reviewer, monkeypatch)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: settle(app.state.db, staged["id"], trigger="restart"), range(4)))
    run = results[0]
    assert all(result == run for result in results) and run["status"] == "completed"
    assert run["recovery"]["guardId"] == staged["checkpoint"]["guardId"]
    assert run["metrics"] == staged["metrics"] and run["toolCalls"] == staged["toolCalls"]
    assert "checkpoint" not in run and run["approvalId"]
    result = client.post(f"/api/approvals/{run['approvalId']}/decision", headers=reviewer,
                         json={"decision": "approve", "reason": "不允许本人审批", "idempotencyKey": "test-self-approval"})
    assert result.status_code == 403 and result.json()["error"]["code"] == "SELF_APPROVAL_FORBIDDEN"
    history = client.get("/api/tickets/aurora-ticket-1", headers=auth()).json()["history"]
    assert sum(item["action"] == "agent.recovered" for item in history) == 1
    with app.state.db.connect() as con:
        assert con.execute("SELECT requested_by FROM approvals").fetchone()[0] == "aurora-reviewer"
        assert con.execute("SELECT COUNT(*) FROM audit WHERE action='agent.recovered' AND actor_id='system'").fetchone()[0] == 1
        assert con.execute("SELECT COUNT(*) FROM refunds").fetchone()[0] == 0


def test_legacy_failed_run_with_pending_approval_can_only_be_rejected(client, app, auth, refund_run):
    # The previous implementation could persist this state on a lost commit acknowledgement.
    refund_run["status"] = "failed"
    with app.state.db.connect(write=True) as con:
        con.execute("UPDATE runs SET status='failed',payload=? WHERE id=?", (dumps(refund_run), refund_run["id"]))
    path = f"/api/approvals/{refund_run['approvalId']}/decision"
    data = {"decision": "approve", "reason": "原运行与审批记录冲突", "idempotencyKey": "legacy-check"}
    denied = client.post(path, headers=auth("reviewer"), json=data)
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "APPROVAL_SOURCE_MISMATCH"
    reject = client.post(path, headers=auth("reviewer"), json={**data, "decision": "reject", "idempotencyKey": "legacy-reject"})
    assert reject.status_code == 200 and reject.json()["approval"]["status"] == "rejected"
    assert client.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 0


def test_pending_approval_cannot_move_to_another_eligible_order(client, auth, app):
    created = client.post("/api/tickets", headers=auth(), json={
        "subject": "音箱退货申请", "description": "申请退货退款，请核对订单。", "customerName": "测试",
        "orderId": "AURORA-1002",
    }).json()["ticket"]
    run = client.post(f"/api/tickets/{created['id']}/runs", headers=auth(), json=REQUEST).json()["run"]
    assert run["proposal"]["amountCents"] == 15900
    with app.state.db.connect(write=True) as con:
        # Wrong order is also eligible and has more available balance.
        con.execute("UPDATE approvals SET order_id='AURORA-1001' WHERE id=?", (run["approvalId"],))
    result = client.post(f"/api/approvals/{run['approvalId']}/decision", headers=auth("reviewer"),
                         json={"decision": "approve", "reason": "订单不一致", "idempotencyKey": "wrong-linked-order"})
    assert result.status_code == 409 and result.json()["error"]["code"] == "APPROVAL_SOURCE_MISMATCH"
    assert client.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 0


def test_resuming_old_full_amount_draft_checks_customer_request_again(client, app, auth, monkeypatch):
    run = stage(client, auth(), monkeypatch)
    with app.state.db.connect(write=True) as con:
        con.execute("UPDATE tickets SET description=? WHERE id=?", ("我只需要申请退款 80 元。", run["ticketId"]))
    with TestClient(create_app(app.state.settings)) as restarted:
        result = restarted.get(f"/api/runs/{run['id']}", headers=auth()).json()["run"]
        assert result["status"] == "failed" and result["error"]["type"] == "refund_request"
        assert not result["approvalId"] and restarted.get("/api/approvals", headers=auth()).json()["items"] == []


@pytest.mark.parametrize("field", ["amount", "version", "citations", "chunk", "order", "guard"])
def test_inconsistent_legacy_source_is_rejectable_only(client, app, auth, refund_run, field):
    run = refund_run
    if field == "amount":
        run["proposal"]["amountCents"] = 29900.0
    elif field == "version":
        run["ticketVersion"] += 1
    elif field == "citations":
        run["proposal"]["citations"] = []
    elif field == "chunk":
        run["evidence"][0].pop("documentId")
    elif field == "order":
        run["steps"][2]["output"]["order"]["id"] = "AURORA-1002"
    elif field == "guard":
        run["steps"][-1]["output"]["result"]["proposal"]["amountCents"] = 1100
    with app.state.db.connect(write=True) as con:
        con.execute("UPDATE runs SET payload=? WHERE id=?", (dumps(run), run["id"]))
    url = f"/api/approvals/{run['approvalId']}/decision"
    reviewer = auth("reviewer")
    request = {"decision": "approve", "reason": "复核历史数据", "idempotencyKey": "approve-import"}
    blocked = client.post(url, headers=reviewer, json=request)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "APPROVAL_SOURCE_MISMATCH"
    request.update(decision="reject", idempotencyKey="reject-import")
    assert client.post(url, headers=reviewer, json=request).json()["approval"]["status"] == "rejected"
    assert client.get("/api/stats", headers=reviewer).json()["totalRefundCents"] == 0
