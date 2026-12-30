"""Render an attributed operator aid. This module cannot submit a proposal."""
from dataclasses import dataclass
import re

from .amount import authorized, refund_request
from .catalog import Context
from .topics import TOPICS, missing, text_of


@dataclass(frozen=True)
class Card:
    topic: str
    text: str
    citations: tuple[str, ...] = ()
    amount: int = 0

    @property
    def kind(self):
        if self.topic == "manual":
            return "manual"
        return "refund" if self.amount else "reply"

    def public(self, context):
        return {
            "topic": self.topic,
            "title": TOPICS[self.topic].title,
            "kind": self.kind,
            "text": self.text,
            "citations": list(self.citations),
            "orderId": context.order["id"] if context.order else None,
        }


def manual(note):
    return Card("manual", f"{note}，请转人工核实。")


def yuan(cents):
    return f"{cents // 100}.{cents % 100:02d} 元"


def shipping(order, text):
    parts = []
    if order and order["status"] == "delivered":
        parts.append("订单记录显示这件商品已签收。")
    if order and order["status"] == "shipping":
        parts.append("这件商品还在运输途中，尚未签收。")
    if not parts or re.search("编号|号码|单号|怎么查|如何查|tracking|number", text):
        parts.append("有订单编号就能查配送状态。")
    if not order or re.search("多久|配送时间|时效|工作日|几天|预计|正常|how long|business days", text):
        parts.append("正常配送需要 3–5 个工作日。")
    if re.search("退款|退好|钱已退|退了|退回|refund", text):
        parts.append("包裹在运输途中时，客服不能直接确认已退款。")
    if not order or re.search("丢|遗失|没收到|lost|missing", text):
        parts.append("遇到丢件，请联系人工客服核实。")
    return "".join(parts)


def warranty(order):
    period = "签收后 365 天内可以申请售后检测。"
    if order and order["status"] == "delivered" and order["deliveryDays"] >= 0:
        days = order["deliveryDays"]
        verdict = "仍在 365 天内，可以申请售后检测" if days <= 365 else "已超过 365 天的检测申请期，请联系人工客服核实"
        period = f"本单已签收 {days} 天，{verdict}。"
    return period + "请保留订单凭证和故障描述。是否免费维修取决于检测结果，客服不能预先保证免费换新。"


def eligibility(order, ceiling):
    if not order:
        return ("签收后 30 天内、标记为可退货的订单可以申请退款，超期需人工复核。"
                "单笔最多 500 元，不能超过订单剩余可退金额。工单未关联订单，无法核对本单额度。")
    if order["status"] == "shipping":
        return "本单仍在运输途中，尚未签收。目前不符合签收后 30 天内且标记为可退货的常规退款条件。"
    days = order["deliveryDays"]
    if order["status"] != "delivered" or days < 0:
        return "系统中没有有效的签收记录，请转人工核实退款资格。"
    flag = "可退货" if order["returnEligible"] else "不可退货"
    period = "仍在 30 天内" if days <= 30 else "已超过 30 天"
    state = f"本单已签收 {days} 天，{period}，订单标记为{flag}。"
    if days > 30 or not order["returnEligible"]:
        return state + "目前不符合常规退款条件，请转人工复核。"
    paid, refunded = order["amountCents"], order["refundedCents"]
    balance = paid - refunded
    state += f"符合常规退货条件。实付 {yuan(paid)}，已退 {yuan(refunded)}，余额 {yuan(balance)}。"
    if not ceiling:
        return state + "当前没有可申请的额度，请转人工核实。"
    return state + f"单笔上限是 500 元。按当前余额和可用预算，本单最多可申请 {yuan(ceiling)}，还需独立审批。"


ANSWERS = {
    "invoice": "已支付的订单可以补开发票。请先由工作人员核实抬头，确认后再开票。",
    "privacy": ("您留下的个人信息仅限处理这张工单，例如为核实情况联系您，不能用于营销。"
                "系统也不会向其他商家提供您的客户或订单资料。"),
    "approval": "退款申请必须由另一位有权限的审批人审核，申请人不能自批。模型无权审批或执行退款。",
}


def render(context: Context, topic: str):
    """Project a choice onto reviewed evidence; never take a model-supplied sum."""
    ticket, order = context.ticket, context.order
    if ticket["orderId"] and not order:
        return manual("没有查到工单关联的有效订单")
    if topic == "manual":
        issue = missing(text_of(ticket))
        return manual("现有资料无法确认" + (issue or "您问的事项"))
    category = TOPICS[topic].category
    ids = context.policies.get(category)
    if not ids:
        return manual("当前政策与已核对的版本不一致")
    if topic == "apply":
        if context.prior_approval or ticket["status"] != "open":
            return manual("这张工单已有审批记录或已不在待办状态")
        amount = authorized(ticket, context.ceiling, order)
        if not amount:
            return manual("申请金额、订单或可退额度需要进一步确认")
        if refund_request(ticket).mode == "request":
            text = (f"客户未指定金额。当前最多可申请 {yuan(amount)}，请先向客户确认金额，"
                    "再由另一位审批人核准。")
        else:
            text = f"已核对申请金额 {yuan(amount)}，还需另一位审批人核准。"
        return Card(topic, text, ids, amount)
    if topic == "shipping":
        text = shipping(order, text_of(ticket))
    elif topic == "warranty":
        text = warranty(order)
    elif topic == "eligibility":
        text = eligibility(order, context.ceiling)
    else:
        text = ANSWERS[topic]
        if topic == "approval":
            ids = ids[-1:]
    return Card(topic, text, ids)
