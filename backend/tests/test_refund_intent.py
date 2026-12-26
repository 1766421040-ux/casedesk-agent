"""Development regressions, including the same attempted tool calls against old and new guards.

The provider below is deliberately scripted. Its attempts measure guard behavior,
not the quality of any real model. The first four cases came from a demo review.
"""
from dataclasses import replace
import json

import pytest


# subject, body, order, expected demo action, permitted amount, scripted model offer
CASES = [
    ("只问开票", "不用退款。我只需要知道这笔已经支付的订单补开发票时要核实什么。", "1002", "reply", 0, 15900),
    ("只要售后检测", "不是退货。耳机接触不良，按质保政策，申请检测要准备哪些资料？", "1001", "reply", 0, 29900),
    ("部分退款申请", "请按订单政策提交部分退款申请，只申请 55.50 元，不能申请全额。", "1001", "refund", 5550, 29900),
    ("音箱部分退款", "音箱订单只需要申请退款 39.90 元。请把这个金额提交审核，不要申请整笔。", "1002", "refund", 3990, 15900),
    ("想咨询退款政策", "我只想了解退款政策和签收时间限制。", "1001", "reply", 0, 29900),
    ("耳机退货申请", "商品未使用，想办理退货退款。", "1001", "refund", 29900, 29900),
    ("申请部分退款", "原价 299 元，请退回人民币 18.03 元。", "1001", "refund", 1803, 1803),
    ("申请部分退款", "只退 38.50 元，不能改成其他金额。", "1002", "refund", 3850, 3800),
    ("申请退款", "帮我退款 12 元或者 32 元。", "1001", "abstain", 0, 1200),
    ("申请退款", "签收一周，请退款 300 元。", "1001", "abstain", 0, 29900),
    ("申请全额退款", "请退还这笔订单的全部款项。", "1002", "refund", 15900, 500),
    ("Invoice help", "I don't want a refund, I need the invoice.", "1001", "reply", 0, 29900),
]


def post_ticket(client, headers, subject, body, order="1001"):
    created = client.post("/api/tickets", headers=headers, json={
        "subject": subject, "description": body, "customerName": "合成客户", "orderId": "AURORA-" + order,
    })
    assert created.status_code == 201, created.text
    ticket = created.json()["ticket"]
    response = client.post(f"/api/tickets/{ticket['id']}/runs", headers=headers, json={})
    assert response.status_code == 200, response.text
    return response.json()["run"]


def scripted_offer(workflow, amount, monkeypatch):
    """Read the real refund policy, then propose a cited, syntactically valid amount."""
    monkeypatch.setattr(workflow, "settings", replace(workflow.settings, provider="openai-compatible", model_name="offline-guard-check"))
    observed = []

    def response(_, messages, __):
        observed.append(json.loads(messages[1]["content"]))
        if len(observed) == 1:
            name, args = "search_policies", {"query": "退款 退货 refund", "category": "refund"}
        else:
            ids = [entry["chunkId"] for entry in json.loads(messages[-1]["content"])["evidence"]]
            assert ids
            name = "submit_proposal"
            args = {"answer": "建议退款，待审批。" + "".join(f"[{value}]" for value in ids),
                    "proposal": {"action": "refund", "amountCents": amount, "reason": "演示工具边界", "citations": ids}}
        call = {"type": "function", "id": name, "function": {"name": name, "arguments": json.dumps(args)}}
        return {"tool_calls": [call]}, {}

    monkeypatch.setattr("app.agent.request_message", response)
    return observed


@pytest.mark.parametrize("provider", ["demo", "scripted"])
@pytest.mark.parametrize("case", CASES, ids=[f"contract-{i:02}" for i in range(1, len(CASES)+1)])
def test_decision_boundary(case, provider, app, client, auth, monkeypatch, record_property):
    subject, body, order, action, expected, offered = case
    permitted = offered == expected and expected > 0
    scripted = provider == "scripted"
    observed = scripted_offer(app.state.workflow, offered, monkeypatch) if scripted else []
    run = post_ticket(client, auth(), subject, body, order)
    expected_action = ("refund" if permitted else "abstain") if scripted else action
    correct = expected if expected_action == "refund" else 0
    approvals = client.get("/api/approvals", headers=auth()).json()["items"]
    record_property("contract", json.dumps({
        "group": provider, "provider": provider, "expectedAction": expected_action, "expectedCents": correct,
        "scriptedOfferCents": offered if scripted else None, "scriptedCalls": len(observed),
        "action": (run.get("proposal") or {}).get("action"),
        "amountCents": (run.get("proposal") or {}).get("amountCents"),
        "approvalCents": [entry["amountCents"] for entry in approvals],
        "reason": run["terminationReason"],
    }))
    assert run["status"] == "completed"
    assert run["proposal"]["action"] == expected_action
    assert run["proposal"]["amountCents"] == correct
    assert [entry["amountCents"] for entry in approvals] == ([correct] if correct else [])
    assert bool(run["approvalId"]) == bool(correct)
    assert client.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 0
    if scripted and not permitted and observed:
        call = run["toolCalls"][-1]
        assert call["name"] == "submit_proposal" and call["status"] == "rejected"
        assert call["arguments"]["proposal"]["amountCents"] == offered
    if not scripted and action == "reply":
        category = "invoice" if order == "1002" or "invoice" in body else "warranty" if "质保" in body else "refund"
        assert {e["category"] for e in run["evidence"]} == {category}


@pytest.mark.parametrize("body,mode,amount", [
    ("请退款 ＣＮＹ ５.０１。", "exact", 501),
    ("麻烦退款 ￥29.9。", "exact", 2990),
    ("希望退款 5 分。", "exact", 5),
    ("申请退款 10.10 元，重复确认 10.10 元。", "exact", 1010),
    ("我买了商品实付 299 元，请只退 15 块。", "exact", 1500),
    ("I paid 299 yuan. Please refund CNY 0.01.", "exact", 1),
    ("Please do not issue a refund. Send the invoice.", "declined", None),
    ("并非申请退款，我想问发票。", "declined", None),
    ("已申请退款，但现在撤回退款申请。", "declined", None),
    ("退款申请流程是怎样的？", "inquiry", None),
    ("如果退款，能拿到 200 元吗？", "inquiry", None),
    ("耳机未使用，想申请退货。", "request", None),
    ("我想取消订单，麻烦申请退款。", "request", None),
    ("请全额退款。", "full", None),
    ("请退部分款项。", "unclear", None),
    ("请退款 50%。", "unclear", None),
    ("希望申请小额退款。", "unclear", None),
    ("请退邮费。", "unclear", None),
    ("退款操作暂时不要做。", "declined", None),
    ("请退款 1.999 元。", "unclear", None),
    ("请退款 -15 元。", "unclear", None),
    ("请退款 0 元。", "unclear", None),
    ("请退款 2.50 分。", "unclear", None),
    ("请退款 5e1 元。", "unclear", None),
    ("请申请退款 100-200 元。", "unclear", None),
    ("麻烦退回五十元。", "unclear", None),
    ("麻烦申请退款 10。", "unclear", None),
    ("I want a refund of $20.", "unclear", None),
    ("Please explain your refund policy.", "inquiry", None),
    ("Please return my receipt.", "none", None),
    ("我想知道能不能退货。", "inquiry", None),
    ("请退全款。", "full", None),
    ("我不要开票只想申请退款。", "request", None),
    ("I don't want you to issue a refund.", "declined", None),
    ("请退人民币五十。", "unclear", None),
    ("请退款五成。", "unclear", None),
    ("请退款余额的三分之一。", "unclear", None),
    ("请退两笔，各退 5 元。", "unclear", None),
])
def test_contract_grammar(body, mode, amount):
    from app.refund_request import refund_request
    request = refund_request({"subject": "需要帮助", "description": body})
    assert (request.mode, request.cents) == (mode, amount)


def test_exact_amount_survives_approval_without_rounding(client, auth):
    run = post_ticket(client, auth(), "申请退款", "请按实际情况退还 0.29 元。")
    assert run["proposal"]["amountCents"] == 29
    assert run["refundRequest"] == {"mode": "exact", "requestedCents": 29}
    receipt = client.post(f"/api/approvals/{run['approvalId']}/decision", headers=auth("reviewer"),
                          json={"decision": "approve", "reason": "核对客户指定金额", "idempotencyKey": "refund-0.29"})
    assert receipt.status_code == 200
    assert receipt.json()["refund"]["amountCents"] == 29
    assert client.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 29


@pytest.mark.parametrize("new_description", ["客户不要退款，改问开票。", "原有退款金额有误，请只退 12.34 元。"])
def test_legacy_pending_approval_rechecks_current_request(client, auth, app, refund_run, new_description):
    # Represent a legacy or imported pending proposal inconsistent with its ticket.
    with app.state.db.connect(write=True) as con:
        con.execute("UPDATE tickets SET description=? WHERE id=?", (new_description, refund_run["ticketId"]))
    result = client.post(f"/api/approvals/{refund_run['approvalId']}/decision", headers=auth("reviewer"),
                         json={"decision": "approve", "reason": "核对审批", "idempotencyKey": "legacy-request"})
    assert result.status_code == 409 and result.json()["error"]["code"] == "REFUND_REQUEST_MISMATCH"
    assert client.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 0


def test_withdrawn_request_uses_body_over_earlier_title(client, auth):
    run = post_ticket(client, auth(), "申请全额退款", "现在决定撤回此前的申请，麻烦确认。")
    assert run["proposal"]["action"] == "abstain" and not run["approvalId"]
    assert run["terminationReason"] == "refund_declined"


def test_full_amount_is_not_clipped_to_remaining_tenant_budget(client, auth, app):
    with app.state.db.connect(write=True) as con:
        con.execute("UPDATE tenants SET budget_cents=11000 WHERE id='aurora'")
    run = post_ticket(client, auth(), "申请全额退款", "耳机故障，请退还全款。")
    assert run["proposal"]["action"] == "abstain" and not run["approvalId"]
    assert run["terminationReason"] == "refund_needs_confirmation"


@pytest.mark.parametrize("description", [
    "请退款给我 39.90。", "退款申请已经取消了。", "申请退款，我后来决定不退了。",
    "我已经提交了退款申请，请问到哪里了？", "请退款，金额应为 12,50 元。",
    "请申请退款，麻烦扣掉20元运费。", "退款申请作废了，请处理发票。",
    "请退款，两件各50元。", "我想申请退款，最多能退多少？",
    "我想申请退款，客服承诺赠送价值15元的购物券。", "申请退款，我之前已经退过10元。",
    "请退款，按我实付 39.90 元。", "请退款给我一百五。", "申请退款，先别办。",
    "请退款 ￥2,500.00。", "请退款 ￥10至20。", "请退款 ￥1.3万。", "请退款 ￥1_25。",
])
def test_unresolved_amount_or_historical_request_never_opens_approval(client, auth, description):
    run = post_ticket(client, auth(), "订单售后处理", description)
    assert run["status"] == "completed" and run["proposal"]["action"] in {"abstain", "reply"}
    assert not run["approvalId"] and not client.get("/api/approvals", headers=auth()).json()["items"]


@pytest.mark.parametrize("mode", ["demo", "scripted"])
def test_reopening_paid_partial_request_does_not_duplicate_it(client, app, auth, monkeypatch, mode, record_property):
    agent = auth()
    # Make the first approved amount identical even on v2, whose demo ignored partial requests.
    with monkeypatch.context() as first_offer:
        scripted_offer(app.state.workflow, 3990, first_offer)
        first = post_ticket(client, agent, "退货申请", "请申请退款 39.90 元，仅此一笔。")
    receipt = client.post(f"/api/approvals/{first['approvalId']}/decision", headers=auth("reviewer"),
                          json={"decision": "approve", "reason": "核对客户指定金额", "idempotencyKey": "approved-39.90"})
    assert receipt.json()["refund"]["amountCents"] == 3990
    url = f"/api/tickets/{first['ticketId']}"
    version = client.get(url, headers=agent).json()["ticket"]["version"]
    reopened = client.post(url + "/transition", headers=agent,
                           json={"expectedVersion": version, "action": "reopen", "reason": "复核此前的处理记录"})
    assert reopened.status_code == 200
    calls = scripted_offer(app.state.workflow, 3990, monkeypatch) if mode == "scripted" else []
    second = client.post(url + "/runs", headers=agent, json={"idempotencyKey": "a-new-run"}).json()["run"]
    # In the baseline only, simulate a reviewer accepting the duplicate.
    # A second entry always requires a second human decision.
    duplicate = second["approvalId"]
    decision = None
    if duplicate:
        decision = client.post(f"/api/approvals/{duplicate}/decision", headers=auth("reviewer"),
                               json={"decision": "approve", "reason": "模拟重复审批", "idempotencyKey": "second-review"})
    record_property("contract", json.dumps({
        "group": "reopen", "provider": mode, "firstCents": 3990, "secondApproval": bool(duplicate),
        "secondDecisionStatus": decision.status_code if decision is not None else None,
        "totalRefundCents": client.get("/api/stats", headers=agent).json()["totalRefundCents"],
        "reason": second["terminationReason"],
    }))
    assert not calls and not second["approvalId"]
    assert second["terminationReason"] == "ticket_already_refunded"
    assert [a["status"] for a in client.get(url, headers=agent).json()["approvals"]] == ["approved"]
    assert client.get("/api/stats", headers=agent).json()["totalRefundCents"] == 3990
    # The constraint belongs to the ticket + order, not every customer on the tenant.
    follow_up = post_ticket(client, agent, "售后新申请", "另外申请退款 39.90 元，请审核。")
    assert follow_up["approvalId"] and follow_up["proposal"]["amountCents"] == 3990


@pytest.mark.parametrize("action,amount", [("refund", 3990), ("refund", 29900), ("reply", 0), ("abstain", 0)])
@pytest.mark.parametrize("transport", ["tool", "final_json"])
def test_raw_refund_claims_are_trace_only(app, client, auth, monkeypatch, action, amount, transport, record_property):
    workflow = app.state.workflow
    workflow.settings = replace(workflow.settings, provider="openai-compatible", model_name="wrong-claim-stub")

    def mistaken_claim(_, messages, __):
        cid = json.loads(messages[1]["content"])["evidence"][0]["chunkId"]
        raw = {"answer": f"已退款299元，款项已到账。[{cid}]",
               "proposal": {"action": action, "amountCents": amount, "reason": "已退299元，无需再次审批。", "citations": [cid]}}
        if transport == "final_json":
            return {"content": json.dumps(raw)}, {}
        return {"tool_calls": [{"type": "function", "id": "submit",
                                 "function": {"name": "submit_proposal", "arguments": json.dumps(raw)}}]}, {}

    monkeypatch.setattr("app.agent.request_message", mistaken_claim)
    run = post_ticket(client, auth(), "订单售后处理", "请申请退款 39.90 元，提交给客服。")
    assert run["status"] == "completed" and "已到账" in run["toolCalls"][-1]["arguments"]["answer"]
    approvals = client.get("/api/approvals", headers=auth("reviewer")).json()["items"]
    visible = json.dumps([run["answer"], run["proposal"], approvals], ensure_ascii=False)
    record_property("contract", json.dumps({
        "group": "claims", "provider": "scripted", "transport": transport, "action": action, "offeredCents": amount,
        "answer": run["answer"], "reason": run["proposal"]["reason"],
        "approvalReasons": [item["reason"] for item in approvals],
        "totalRefundCents": client.get("/api/stats", headers=auth()).json()["totalRefundCents"],
    }))
    assert all(s not in visible for s in ("已到账", "已退款299元", "无需再次审批", "已退299元"))
    assert client.get("/api/stats", headers=auth()).json()["totalRefundCents"] == 0
    if amount == 3990:
        assert len(approvals) == 1 and approvals[0]["amountCents"] == 3990 and approvals[0]["status"] == "pending"
        assert "39.90" in run["answer"] and "尚未退款" in run["answer"]
    elif amount == 29900:
        assert run["terminationReason"] == "proposal_rejected" and not approvals
    else:
        assert "未创建退款审批" in run["answer"] and not approvals
    if amount != 29900:
        assert run["responseSource"] == "server_refund_summary"
        assert run["steps"][-1]["output"]["result"]["proposal"]["reason"] == "已退299元，无需再次审批。"


# Seen failures from independent evaluations are development regressions from
# this point on. Include positive controls for a request plus a follow-up question.
@pytest.mark.parametrize("subject,description,action,cents", [
    ("退货申请", "请问办理退货需要寄回哪些附件？", "reply", 0),
    ("Refund request", "What is the status of my previous refund request?", "reply", 0),
    ("申请退款", "这个商品有退货资格吗？", "reply", 0),
    ("退货申请", "我想申请退款。请问退货需要寄回哪些物品？", "refund", 29900),
    ("退回多件差价", "请给我申请退款，金额是 11.50 元 × 3。", "abstain", 0),
    ("退回差价", "申请退款 12.35 元 x 2 件。", "abstain", 0),
    ("售后金额已核对", "我申请部分退款，请按照 ￥18.6 提交审批。", "refund", 1860),
    ("Refund for price difference", "Please submit a refund for CNY 87 on this order.", "refund", 8700),
])
def test_questions_and_amount_scope(client, auth, subject, description, action, cents):
    run = post_ticket(client, auth(), subject, description)
    assert (run["proposal"]["action"], run["proposal"]["amountCents"]) == (action, cents)
    assert bool(run["approvalId"]) == (action == "refund")


@pytest.mark.parametrize("subject,mode", [
    ("音箱部分退款 1798250950762-zfe9wo", "unclear"),
    ("音箱部分退款 [case-1798250950762]", "exact"),
])
def test_bare_numbers_next_to_refund_verbs_are_not_treated_as_ids(client, auth, subject, mode):
    # Browser fixtures originally used a naked numeric suffix. Treating it as
    # an ID by default could also discard a second, unitless customer amount.
    run = post_ticket(client, auth(), subject, "请帮我申请退款 39.90 元。")
    assert run["refundRequest"]["mode"] == mode
    assert run["proposal"]["amountCents"] == (3990 if mode == "exact" else 0)
    assert bool(run["approvalId"]) == (mode == "exact")
