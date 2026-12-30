"""The workbench preview uses one tenant and one current snapshot, with no writes."""
from datetime import datetime, timedelta, timezone

import pytest

from app.db import Database
from assist import preview
from assist.catalog import read


@pytest.fixture()
def con(tmp_path):
    db = Database(str(tmp_path / "demo.sqlite3"))
    db.initialize()
    with db.connect() as conn:
        yield conn


def make_card(con, message, order="AURORA-1002", tenant="aurora"):
    ticket_id = f"{tenant}-ticket-1"
    con.execute("UPDATE tickets SET subject=?, description=?, order_id=? WHERE id=?",
                ("需要核对", message, order, ticket_id))
    before = con.total_changes
    con.execute("PRAGMA query_only=ON")
    try:
        result = preview(con, tenant, ticket_id)
        assert con.total_changes == before
        return result
    finally:
        con.execute("PRAGMA query_only=OFF")


def test_missing_or_cross_tenant_ticket_and_order(con):
    assert preview(con, "harbor", "aurora-ticket-1") is None
    assert preview(con, "aurora", "missing") is None
    bad = make_card(con, "请查询配送状态。", "HARBOR-1004")
    assert bad["orderId"] is None and bad["kind"] == "manual" and bad["citations"] == []
    own = make_card(con, "请查询配送状态。", "HARBOR-1004", "harbor")
    assert "运输途中" in own["text"] and own["citations"] == ["harbor-shipping:v1:1"]


def test_changing_order_and_partial_refund(con):
    question = "只问额度。按我的实付和可退余额，这笔退款能申请多少？"
    assert "最多可申请 299.00 元" in make_card(con, question, "AURORA-1001")["text"]
    assert "最多可申请 159.00 元" in make_card(con, question)["text"]
    con.execute("UPDATE orders SET refunded_cents=3990 WHERE id='AURORA-1002'")
    assert "最多可申请 119.10 元" in make_card(con, question)["text"]
    con.execute("UPDATE tenants SET budget_cents=1800 WHERE id='aurora'")
    assert "最多可申请 18.00 元" in make_card(con, question)["text"]
    assert "未关联" in make_card(con, question, None)["text"]


@pytest.mark.parametrize("days,available", [(30, True), (31, False), (365, False), (366, False)])
def test_refund_and_warranty_use_different_dates(con, days, available):
    timestamp = (datetime.now(timezone.utc) - timedelta(days=days, minutes=2)).isoformat()
    con.execute("UPDATE orders SET delivered_at=? WHERE id='AURORA-1002'", (timestamp,))
    result = make_card(con, "我想咨询退款条件。")
    assert ("最多可申请" in result["text"]) == available
    warranty = make_card(con, "我想申请保修检测，签收多久可以？")
    assert ("可以申请售后检测" in warranty["text"]) == (days <= 365)


def test_edited_policy_disables_old_answers(con):
    question = "如何补开发票？"
    assert make_card(con, question)["kind"] == "reply"
    con.execute("UPDATE documents SET body='现在不提供补开服务。' WHERE id='aurora-invoice'")
    assert make_card(con, question)["kind"] == "manual"
    assert make_card(con, question, "HARBOR-1002", "harbor")["kind"] == "reply"


def test_missing_or_damaged_chunk_is_not_evidence(con):
    con.execute("UPDATE chunks SET text='伪造条款' WHERE id='aurora-refund:v1:2'")
    card = make_card(con, "想问退款单笔上限。")
    assert card["kind"] == "manual" and not card["citations"]
    assert "上限" not in card["text"]


def test_snapshot_respects_an_outer_transaction(con):
    con.execute("BEGIN")
    con.execute("UPDATE tickets SET description='请帮我申请退款 12.05 元。' WHERE id='aurora-ticket-1'")
    result = preview(con, "aurora", "aurora-ticket-1")
    assert result["kind"] == "refund" and "12.05 元" in result["text"]
    assert con.in_transaction
    assert not con.execute("SELECT 1 FROM approvals").fetchone()
    assert not con.execute("SELECT 1 FROM refunds").fetchone()
    con.rollback()
    assert "12.05" not in preview(con, "aurora", "aurora-ticket-1")["text"]


def test_policy_identity_is_local_to_each_category(con):
    con.execute("DELETE FROM chunks WHERE id='aurora-shipping:v1:1'")
    assert read(con, "aurora", "aurora-ticket-1").policies.keys() == {"invoice", "refund", "warranty"}
    assert make_card(con, "配送多久？")["kind"] == "manual"
    assert make_card(con, "能否选择纸质发票？")["kind"] == "manual"
    assert make_card(con, "质保期内可以免费修吗？")["kind"] == "reply"


@pytest.mark.parametrize("message", [
    "请问这笔退款申请到哪一步了？", "上次申请为什么驳回？我想查退款进度。",
    "我想把发票拆开两张，行吗？", "发票开好了，可以改抬头吗？",
    "请帮我查一下包裹实时位置。", "维修后几天寄回？", "包裹丢了会给多少赔偿？",
    "Could I get the refund as store credit?", "我想查物流和检测政策。",
])
def test_adjacent_topics_are_not_answers(con, message):
    result = make_card(con, message)
    assert result["kind"] == "manual" and not result["citations"]
    assert "人工核实" in result["text"]
    assert "单笔上限" not in result["text"]


@pytest.mark.parametrize(("message", "order", "keywords"), [
    ("物流记录上这单签收了吗？", "AURORA-1001", ("已签收 7 天",)),
    ("物流记录上这单签收了吗？", "AURORA-1004", ("运输途中", "还没有签收记录")),
    ("核对发票时可以联系我的私人邮箱吗？", None, ("邮箱", "核实发票抬头", "无关的工单")),
    ("两家店的发票需要核对，在一家店能查另一家店的订单吗？", None, ("无法查看其他商家",)),
    ("小额退款是否也需要人工审批？", "AURORA-1001", ("无论金额大小", "不能自批")),
])
def test_evidence_is_applied_to_the_question(con, message, order, keywords):
    result = make_card(con, message, order)
    assert result["kind"] == "reply" and result["citations"]
    assert all(word in result["text"] for word in keywords)


@pytest.mark.parametrize("days", [0, 365, 366, 401])
def test_unlinked_duration_stays_a_customer_statement(con, days):
    message = f"签收已经有 {days} 天了。还能申请售后检测吗？"
    answer = make_card(con, message, None)
    assert answer["kind"] == "reply" and answer["orderId"] is None
    assert "按您提供" in answer["text"] and "本单已签收" not in answer["text"]
    assert ("已超过" in answer["text"]) == (days > 365)
    assert "本单已签收 3 天" in make_card(con, message)["text"]


@pytest.mark.parametrize("statement", [
    "我不确定签收了 372 天。", "签收 332 天，或者 412 天。",
    "没有签收 180 天。", "还未签收。", "签收 3 65 天。",
    "签收 28.9 天。", "签收 300 天左右。", "签收 365 天以内。",
])
def test_unclear_elapsed_time_only_supports_the_general_policy(con, statement):
    answer = make_card(con, statement + "可以申请质保检测吗？", None)
    assert "按您提供" not in answer["text"] and "本单已签收" not in answer["text"]


@pytest.mark.parametrize("message", [
    "麻烦查一下维修进度。", "上次的检测报告出来了吗？", "Could I get the status of my repair?",
])
def test_order_is_not_a_repair_record(con, message):
    result = make_card(con, message)
    assert result["kind"] == "manual" and result["citations"] == []
    assert "维修" in result["text"] and "人工核实" in result["text"]
    assert "365" not in result["text"]
