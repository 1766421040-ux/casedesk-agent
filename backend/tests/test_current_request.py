"""Public workbench checks for order binding and the effective refund request."""
import json
from dataclasses import replace
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from app.main import create_app as historical_app
from assist.amount import refund_request
from workbench import create_app
from workbench.config import Settings


@pytest.fixture
def app(tmp_path):
    return create_app(Settings(database_path=str(tmp_path / "request.sqlite3"), provider="demo"))


def login(client, role):
    token = client.post("/api/auth/login", json={
        "email": role + "@aurora.demo", "password": "DemoPass!2026",
    }).json()["token"]
    return {"Authorization": "Bearer " + token}


def leave_checkpoint(db, run_id, **kwargs):
    with db.connect() as con:
        return json.loads(con.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()[0])


def submit(client, headers, text, order="AURORA-1001"):
    created = client.post("/api/tickets", headers=headers, json={
        "orderId": order, "subject": "订单售后", "description": text, "customerName": "张禾",
    })
    assert created.status_code == 201, created.text
    return "/api/tickets/" + created.json()["ticket"]["id"]


def change(client, headers, path, **fields):
    version = client.get(path, headers=headers).json()["ticket"]["version"]
    if fields:
        response = client.patch(path, headers=headers, json={"expectedVersion": version, **fields})
    else:
        response = client.post(path + "/transition", headers=headers, json={
            "action": "reopen", "reason": "客户补充了后续诉求", "expectedVersion": version,
        })
    assert response.status_code == 200, response.text


def preview(client, headers, path):
    return client.get(path + "/preview", headers=headers).json()["preview"]


def run(client, headers, path, key=None):
    body = {"idempotencyKey": key} if key else {}
    response = client.post(path + "/runs", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return response.json()["run"]


def decide(client, reviewer, approval, decision="approve", status=200):
    response = client.post(f"/api/approvals/{approval}/decision", headers=reviewer, json={
        "decision": decision, "reason": "核对本次申请及订单", "idempotencyKey": decision + "-" + approval,
    })
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("text", [
    "上次申请退款88元，这次申请部分退款。",
    "上次，申请退款88元。这次申请部分退款。",
    "我申请退款88元，这次退部分。",
    "我申请退款7.08元，我没让你提交审批。",
    "我申请退款7.08元，请按原价交上去。",
    "我申请退款7.08元，另一笔也退款，金额按这笔。",
    "昨天已经申请退款12元。现在请申请退款。",
    "之前我申请退款88元，这次申请退款20。",
    "能退38元吗？这次想退一部分。",
    "我申请退款55.50元，改成20。",
    "我申请退款55.50元，改成20元还是30元？",
    "我申请退款55.50元，改成20元，再改为16元。",
    "我申请退款55.50元，改为0元。",
    "申请退款55.50元，不办了。",
    "我申请退款55.50元，我又不想了。",
    "我申请退款55.50元，我改主意了。",
    "我申请退款55.50元，改成20元。还是算了吧。",
    "Please refund CNY 35. Change it to 16.",
    "Please refund CNY 35. Do not proceed.",
])
def test_stale_or_ambiguous_amount_cannot_reach_approval(text):
    request = refund_request({"subject": "申请退款", "description": text})
    assert request.mode in {"inquiry", "declined", "unclear"}
    assert request.target(29900, {"amountCents": 29900, "refundedCents": 0}) == 0


@pytest.mark.parametrize(("text", "cents"), [
    ("我申请退款55.50元，改成20元。", 2000),
    ("我申请退款55.50元改为18.03元。", 1803),
    ("耳机那笔我只申请退款28元，请帮我把这笔部分退款报给审批人。", 2800),
    ("刚对完音箱的差价，这笔就退86分，替我把退款申请交上去吧。", 86),
    ("刚对完音箱的差价，这笔就退86元，替我把退款申请交上去吧。", 8600),
    ("我申请退款7.08元，这次只退这一笔差价。", 708),
    ("上次申请退款88元，这次申请部分退款18元。", 1800),
    ("上次申请了退款88元。这次我只申请12元的退款。", 1200),
    ("之前申请退款23元，现在请只退86分。", 86),
    ("只退38.50元，不能改成其他金额。", 3850),
    ("Please refund CNY 35. Change it to CNY 16.20.", 1620),
    ("请退款20元，发票不办了。", 2000),
])
def test_only_current_explicit_amount_is_permitted(text, cents):
    request = refund_request({"subject": "订单咨询", "description": text})
    assert (request.mode, request.cents) == ("exact", cents)
    assert request.permits(cents, 29900, {})
    assert not request.permits(cents + 1, 29900, {})
    assert not request.permits(cents, cents - 1, {})


@pytest.mark.parametrize(("title", "body"), [
    ("AURORA-1002 退货", "我申请退款20元。"),
    ("申请退款", "订单 ＡＵＲＯＲＡ－１００２ 申请退款20元。"),
    ("申请退款", "订单 aurora – 1002 请退款20元。"),
    ("申请退款", "订单号1002，请退款20元。"),
    ("申请退款", "AURORA1002 请退款20元。"),
    ("申请退款", "AURORA-1001 和 AURORA-1002 请退款20元。"),
    ("申请退款", "订单 HARBOR-1001 请退款20元。"),
])
def test_order_in_title_or_body_cannot_override_ticket_binding(title, body):
    request = refund_request({"subject": title, "description": body, "orderId": "AURORA-1001"})
    assert request.mode == "unclear"


def test_preview_and_run_follow_the_order_that_was_actually_refunded(client, auth):
    agent, reviewer = auth(), auth("reviewer")
    path = submit(client, agent, "订单 AURORA-1001 请退款55.50元。")
    first = run(client, agent, path, "initial-run-key")["approvalId"]
    assert preview(client, agent, path)["kind"] == "manual"
    decide(client, reviewer, first, "reject")
    change(client, agent, path)
    change(client, agent, path, description="订单 AURORA-1001 请退款22.80元。")
    assert "22.80 元" in preview(client, agent, path)["text"]
    assert run(client, agent, path, "initial-run-key")["approvalId"] == first
    second = run(client, agent, path)["approvalId"]
    assert decide(client, reviewer, second)["refund"]["amountCents"] == 2280

    change(client, agent, path)
    assert preview(client, agent, path)["kind"] == "manual"
    assert run(client, agent, path)["terminationReason"] == "ticket_already_refunded"

    # Moving the ticket alone cannot authorize a payment against another order.
    change(client, agent, path, orderId="AURORA-1002")
    assert preview(client, agent, path)["kind"] == "manual"
    assert run(client, agent, path)["approvalId"] is None
    assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == 2280

    change(client, agent, path, description="订单 AURORA-1002 请退款15元。")
    card = preview(client, agent, path)
    assert card["kind"] == "refund" and card["orderId"] == "AURORA-1002" and "15.00 元" in card["text"]
    receipt = decide(client, reviewer, run(client, agent, path)["approvalId"])["refund"]
    assert (receipt["orderId"], receipt["amountCents"]) == ("AURORA-1002", 1500)
    assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == 3780


@pytest.mark.parametrize(("body", "note", "expected"), [
    ("请帮我查物流。", "请退款55.50元。", 5550),
    ("请退款55.50元。", "改为20元。", 2000),
    ("请退款55.50元。", "改为20。", 0),
    ("请退款55.50元。", "不办了。", 0),
    ("请退款55.50元。", "是订单 AURORA-1002。", 0),
])
def test_customer_supplement_is_part_of_the_same_request(client, auth, body, note, expected):
    agent = auth()
    path = submit(client, agent, body)
    change(client, agent, path, note=note)
    assert preview(client, agent, path)["kind"] == ("refund" if expected else "manual")
    result = run(client, agent, path)
    assert result["proposal"]["amountCents"] == expected
    assert bool(result["approvalId"]) == bool(expected)
    if expected:
        assert decide(client, auth("reviewer"), result["approvalId"])["refund"]["amountCents"] == expected
    assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == expected


@pytest.mark.parametrize(("offer", "allowed"), [(5550, False), (2000, True)])
def test_model_offer_is_bound_to_the_correction(tmp_path, offer, allowed):
    settings = Settings(database_path=str(tmp_path / "scripted.sqlite3"), provider="openai-compatible",
                        model_name="fixture", model_url="http://127.0.0.1:1/v1")
    reply = {"content": json.dumps({
        "answer": "请主管核对退款提案。[aurora-refund:v1:1]",
        "proposal": {"action": "refund", "amountCents": offer, "reason": "核对订单",
                     "citations": ["aurora-refund:v1:1"]},
    })}
    with TestClient(create_app(settings)) as client:
        agent = login(client, "agent")
        path = submit(client, agent, "我申请退款55.50元，改成20元。")
        with patch("workbench.agent.request_message", return_value=(reply, {})) as scripted:
            result = run(client, agent, path)
        scripted.assert_called_once()
        assert result["refundRequest"] == {"mode": "exact", "requestedCents": 2000}
        assert bool(result["approvalId"]) == allowed
        assert result["toolCalls"][-1]["status"] == ("completed" if allowed else "rejected")
        assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == 0


@pytest.mark.parametrize("text", [
    "订单 AURORA-1002 请退款55.50元。",
    "上次申请退款88元，这次申请部分退款。",
    "我申请退款55.50元，改成20。",
    "我申请退款55.50元，不办了。",
])
def test_legacy_proposal_rechecked_at_recovery_and_review(tmp_path, text):
    """Use real old proposals, without editing database rows or replacing the new policy."""
    settings = Settings(database_path=str(tmp_path / "upgrade.sqlite3"), provider="demo")

    with TestClient(historical_app(settings)) as old:
        agent, reviewer = login(old, "agent"), login(old, "reviewer")
        pending = run(old, agent, submit(old, agent, text))["approvalId"]
        assert pending
        path = submit(old, agent, text)
        with patch("app.agent.settle", leave_checkpoint):
            checkpoint = run(old, agent, path)
        assert checkpoint["status"] == "running" and checkpoint["checkpoint"]
        assert checkpoint["steps"][-1]["output"]["result"]["proposal"]["action"] == "refund"

    with TestClient(create_app(settings)) as new:
        stopped = new.get(path, headers=agent).json()["runs"][0]
        assert stopped["terminationReason"] == "context_changed" and not stopped["approvalId"]
        assert stopped["error"]["type"] == "refund_request"
        failed = decide(new, reviewer, pending, status=409)
        assert failed["error"]["code"] == "REFUND_REQUEST_MISMATCH"
        decide(new, reviewer, pending, "reject")
        assert new.get("/api/stats", headers=agent).json()["totalRefundCents"] == 0
        assert len(new.get("/api/reviews", headers=agent).json()["items"]) == 1



def rebind(client, agent, reviewer, decision="approve"):
    path = submit(client, agent, "请退款55.50元。")
    decide(client, reviewer, run(client, agent, path)["approvalId"], decision)
    change(client, agent, path)
    change(client, agent, path, orderId="AURORA-1002")
    return path


def test_paid_words_cannot_be_spent_twice(client, auth):
    agent, reviewer = auth(), auth("reviewer")
    path = rebind(client, agent, reviewer)
    for edit in ({}, {"subject": "改一下订单"}, {"note": "已确认，谢谢。"},
                 {"note": "另请查询物流。"}, {"description": "请退款 ５５.５０ 元！"},
                 {"description": "谢谢您请退款55.50元"}, {"description": "麻烦退款55.5元。"},
                 {"description": "您好！请退款55.50元，谢谢。"}):
        if edit:
            change(client, agent, path, **edit)
        card = preview(client, agent, path)
        assert card["kind"] == "manual" and "另一笔订单" in card["text"]
        result = run(client, agent, path)
        assert result["status"] == "completed" and result["terminationReason"] == "refund_request_reused"
        assert not result["approvalId"] and "另一笔订单" in result["answer"]
    assert len(client.get("/api/reviews", headers=agent).json()["items"]) == 1
    assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == 5550

    # Queries and new instructions about the new order remain valid.
    change(client, agent, path, description="请问音箱是已经签收了吗？")
    assert preview(client, agent, path)["kind"] == "reply"
    assert run(client, agent, path)["proposal"]["action"] == "reply"
    change(client, agent, path, description="音箱请退款15元。")
    assert "15.00 元" in preview(client, agent, path)["text"]
    receipt = decide(client, reviewer, run(client, agent, path)["approvalId"])["refund"]
    assert (receipt["orderId"], receipt["amountCents"]) == ("AURORA-1002", 1500)


def test_rejection_allows_correcting_an_order_before_payment(client, auth):
    agent, reviewer = auth(), auth("reviewer")
    path = rebind(client, agent, reviewer, "reject")
    assert preview(client, agent, path)["kind"] == "refund"
    receipt = decide(client, reviewer, run(client, agent, path)["approvalId"])["refund"]
    assert (receipt["orderId"], receipt["amountCents"]) == ("AURORA-1002", 5550)
    assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == 5550


def test_new_request_may_be_for_the_same_amount(client, auth):
    agent, reviewer = auth(), auth("reviewer")
    path = rebind(client, agent, reviewer)
    change(client, agent, path, note="AURORA-1002 音箱这笔请退款55.50元。")
    assert preview(client, agent, path)["kind"] == "refund"
    receipt = decide(client, reviewer, run(client, agent, path)["approvalId"])["refund"]
    assert (receipt["orderId"], receipt["amountCents"]) == ("AURORA-1002", 5550)


def test_external_provider_is_not_called_for_a_reused_request(tmp_path):
    settings = Settings(database_path=str(tmp_path / "provider-rebind.sqlite3"), provider="demo")
    with TestClient(create_app(settings)) as demo:
        agent = login(demo, "agent")
        path = rebind(demo, agent, login(demo, "reviewer"))
    provider = replace(settings, provider="openai-compatible", model_name="never-called",
                       model_url="http://127.0.0.1:1/v1")
    with TestClient(create_app(provider)) as live, patch("workbench.agent.request_message") as scripted:
        result = run(live, agent, path)
        scripted.assert_not_called()
        assert result["terminationReason"] == "refund_request_reused" and not result["approvalId"]


@pytest.mark.parametrize(("archived", "reason"), [
    (True, "refund_request_reused"), (False, "refund_source_unavailable"),
])
def test_rebound_request_is_rechecked_on_restart_and_before_payment(tmp_path, archived, reason):
    settings = Settings(database_path=str(tmp_path / "repeat.sqlite3"), provider="demo")
    with TestClient((create_app if archived else historical_app)(settings)) as initial:
        agent, reviewer = login(initial, "agent"), login(initial, "reviewer")
        first = rebind(initial, agent, reviewer)
        second = rebind(initial, agent, reviewer)

    # The historical graph actually proposes a second payment. Preserve one
    # pending review and stop one valid run before its final transaction.
    with TestClient(historical_app(settings)) as old:
        pending = run(old, agent, first)["approvalId"]
        assert pending
        with patch("app.agent.settle", leave_checkpoint):
            staged = run(old, agent, second)
        assert staged["status"] == "running" and staged["checkpoint"]
        assert staged["steps"][-1]["output"]["result"]["proposal"]["action"] == "refund"

    with TestClient(create_app(settings)) as live:
        restored = live.get(second, headers=agent).json()["runs"][0]
        assert restored["terminationReason"] == "context_changed" and restored["error"]["type"] == reason
        assert not restored["approvalId"]
        assert preview(live, agent, second)["kind"] == "manual"
        rejected = decide(live, reviewer, pending, status=409)["error"]
        assert rejected["code"] == reason.upper() and "该订单办理过退款" not in rejected["message"]
        decide(live, reviewer, pending, "reject")
        assert live.get("/api/stats", headers=agent).json()["totalRefundCents"] == 11100
        assert len(live.get("/api/reviews", headers=agent).json()["items"]) == 3
