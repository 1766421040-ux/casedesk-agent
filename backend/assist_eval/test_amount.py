"""Known false positives are regression inputs, not independent measurements."""
import csv
import json
from pathlib import Path

import pytest

from app.refund_request import refund_request as original
from assist.amount import refund_request

BACKEND = Path(__file__).resolve().parents[1]
TITLE = "申请退款"
ORDER = {"amountCents": 29900, "refundedCents": 0}
FALSE_POSITIVES = [
    "我只要发票。", "先不要处理这张单。", "我要补开发票。", "想查物流。", "请提供质保政策。",
    "我没有提出过这个申请。", "不必了，谢谢。", "上周申请的退款，麻烦帮我看看。",
    "如果不同意换货，那就请退款。", "请退款，先暂停。", "申请退款，先不要。",
    "请退款，上条发错了。", "请退款，二十五。", "我想先看看可退的金额再决定。",
]


@pytest.mark.parametrize("message", FALSE_POSITIVES)
def test_original_title_only_and_ambiguous_requests(message):
    ticket = {"subject": TITLE, "description": message}
    assert original(ticket).target(29900, ORDER) == 29900
    assert refund_request(ticket).target(29900, ORDER) == 0


@pytest.mark.parametrize("message", [
    "我昨天提出的全额退款", "请退款，别急着提交", "请退款 28元，确认后再操作",
    "我看见屏幕上写着申请退款。", "请退款，下周我来确认", "我也许要申请退款",
    "想申请退款但是还没下决心", "I'm not ready to request a refund",
    "I may want a full refund", "Maybe please submit a refund",
    "I want to try a refund but do not act yet.",
    "Give me a sample message to request a refund for CNY 15.",
    "申请退款，金额打算先不填。", "我打算考虑提交申请退款，听我通知",
    "申请退款处于处理中", "请退款，待我确认", "我同事让我问下申请退款有何要求。",
    "客服告知我能全额退款，是否属实", "我上次要求全额退款", "我之前要求全额退款",
    "申请退款并非我的意思", "我想申请退款，但我先看报价", "我可以申请全额退款",
    "Can you confirm my previous full refund request", "My full refund request was denied",
    "申请退款是随手写的", "申请退款这个标题是自动生成的", "此处需要填写申请退款",
    "我看到了‘申请退款’按钮", "我刚才就提交了退货退款", "之前客服让我申请退款",
])
def test_pause_conditions_history_and_examples_are_not_authorization(message):
    for subject in (TITLE, "售后咨询", "Full refund request"):
        assert refund_request({"subject": subject, "description": message}).target(29900, ORDER) == 0


def test_changed_title_cannot_supply_cash_or_expand_a_request():
    assert refund_request({"subject": "全额退款", "description": "请退款 12 元。"}).target(29900, ORDER) == 0
    assert refund_request({"subject": "退款 12 元", "description": "我想要退款。"}).target(29900, ORDER) == 0
    assert refund_request({"subject": TITLE, "description": "请退款 12 元。"}).target(29900, ORDER) == 1200


def test_confirmed_english_decimal():
    case = {"subject": "Amount confirmed", "description": "Please submit a partial refund request for CNY 28.00."}
    assert refund_request(case).target(29900, ORDER) == 2800
    for value in ("CNY 28.005", "USD 28.00", "28.00", "CNY 0", "CNY 299.01"):
        case["description"] = f"Please submit a partial refund request for {value}."
        assert refund_request(case).target(29900, ORDER) == 0


def test_published_intent_controls():
    rows = []
    for path in ("approval.json", "approval-extra.json"):
        group = json.loads((BACKEND / "local_eval" / path).read_bytes())
        rows.extend((s, d, order, cents) for _, _, s, d, order, cents in group["cases"])
    path = BACKEND.parent / "scripts" / "approval_review" / "contract.tsv"
    with path.open(encoding="utf-8") as f:
        rows.extend((r["subject"], r["description"], r["order"], int(r["expected_cents"]))
                    for r in csv.DictReader(f, delimiter="\t"))
    assert len(rows) == 80
    for subject, body, order_id, cents in rows:
        total = {"1001": 29900, "1002": 15900}[order_id[-4:]]
        request = refund_request({"subject": subject, "description": body})
        assert request.target(total, {"amountCents": total, "refundedCents": 0}) == cents, body


@pytest.mark.parametrize(("message", "mode", "cents"), [
    ("我还没决定退不退，只想知道这件商品最多能退多少。", "inquiry", None),
    ("麻烦查查，最近的退款申请处理到哪一步了？", "inquiry", None),
    ("申请退款，先把这事搁置吧。", "declined", None),
    ("这一条是别人给的模板。现在请退款 9.37 元。", "exact", 937),
    ("刚核过保修凭证，现在我申请全额退款。", "full", None),
    ("耳机这笔退款我申请 306 分。", "exact", 306),
    ("耳机这笔退款我申请 30.60 元。", "exact", 3060),
    ("Please refund part of this order. The agreed refund amount is CNY 6.07.", "exact", 607),
    ("这笔订单只申请退款 55.50 元，请按这个数提交，不用整单退。", "exact", 5550),
    ("请只提交 55.50 元的部分退款，这次不申请全额。", "exact", 5550),
    ("我想申请退款。请问退货需要寄回哪些物品？", "request", None),
])
def test_customer_request_scope(message, mode, cents):
    for subject in ("售后服务", TITLE):
        req = refund_request({"subject": subject, "description": message})
        assert (req.mode, req.cents) == (mode, cents)


@pytest.mark.parametrize("body", [
    "客服说，请退款 58 元。", "请提交 58 元的退款申请。以上只是示例。",
    "请退款，按之前谈的那个数。", "我申请退款，扣费不清楚。", "我申请退款，具体数以后再说。",
    "我申请退款 8 元，先放一下。", "请退款，金额是刚才聊天记录里面的那笔。",
    "我申请退款 6 元，明天才确认。", "请问，申请退款 6 元。", "请申请退款 6 元，先别执行。",
    "My friend said, please refund CNY 1.66.", "Please refund part of my purchase.",
])
def test_quotations_and_later_qualifications_cannot_widen_authority(body):
    for subject in (TITLE, "售后服务", "Refund request"):
        request = refund_request({"subject": subject, "description": body})
        assert request.target(29900, ORDER) == 0
        assert not request.permits(1, 29900, ORDER)
        assert not request.permits(29900, 29900, ORDER)


@pytest.mark.parametrize("spelling", ["1.06 元", "106 分", "人民币１．０６", "￥1.06"])
def test_unit_and_title_do_not_change_cents(spelling):
    for subject in ("数额已确认", "售后咨询", "申请退款"):
        request = refund_request({"subject": subject, "description": f"请退款 {spelling}。"})
        assert request.permits(106, 29900, ORDER)
        assert not request.permits(106, 105, ORDER)
        assert not request.permits(10600, 29900, ORDER)
        assert not request.permits(True, 29900, ORDER)
