"""Render an attributed operator aid. This module cannot submit a proposal."""
from dataclasses import dataclass
import re

from .amount import authorized, refund_request
from .reuse import MESSAGES
from .catalog import Context
from .topics import TOPICS, _OTHER_STORE, missing, text_of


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
        days = order["deliveryDays"]
        elapsed = f" {days} 天" if days >= 0 else ""
        parts.append(f"订单记录显示，商品已签收{elapsed}。")
    if order and order["status"] == "shipping":
        parts.append("订单显示商品仍在运输途中，还没有签收记录。")
    if not order:
        parts.append("工单未关联订单，我无法核实这件商品的配送状态。")
    if not order or re.search("编号|号码|单号|怎么查|如何查|tracking|number", text):
        parts.append("有订单编号就能查配送状态。")
    if not order or re.search("多久|配送时间|时效|工作日|几天|预计|正常|how long|business days|calendar days", text):
        parts.append("正常配送需要 3–5 个工作日。")
    if re.search("退款|退好|钱已退|退了|退回|refund", text):
        parts.append("包裹在运输途中时，客服不能直接确认已退款。")
    if not order or re.search("丢|遗失|没收到|lost|missing", text):
        parts.append("遇到丢件，请联系人工客服核实。")
    return "".join(parts)


# The order has a delivery date but no repair event feed.
_REPAIR_STATUS = re.compile(
    r"(?:售后|维修|检修|检测|送修|返修).{0,6}(?:进度|进展|状态|到哪一步)|"
    r"(?:已经|有没有|是否).{0,4}(?:修好|修完|寄回|出检测报告)|"
    r"(?:维修|检测)报告.{0,5}(?:出[了来]|好了没)|"
    r"\b(?:(?:repair|inspection) (?:progress|status|update)|status of .{0,12}(?:repair|inspection))\b"
)


def stated_days(body):
    """One explicit elapsed duration is a premise, never a verified order fact."""
    text = re.sub(r"\s+", "", body)
    if len(re.findall("[0-9]+", body)) != 1:
        return None
    if re.search(r"未签收|没(?:有)?签收|是否签收|不确定|大概|可能|约|记不清", text):
        return None
    m = re.search(r"签收(?:已经|有|已|了|过了|到今天|到现在){0,3}([0-9]{1,4})天了?(?:[。,.!]|$)", text)
    return int(m[1]) if m else None


def warranty(order, body=""):
    def verdict(days):
        return ("仍在 365 天内，可以申请售后检测" if days <= 365
                else "已超过 365 天的检测申请期，请联系人工客服核实")

    period = "签收后 365 天内可以申请售后检测。"
    if order and order["status"] == "delivered" and order["deliveryDays"] >= 0:
        days = order["deliveryDays"]
        period = f"检测申请期从签收日算起。本单已签收 {days} 天，{verdict(days)}。"
    elif not order and (days := stated_days(body)) is not None:
        period = f"工单未关联订单。按您提供的签收天数（{days} 天）计算，{verdict(days)}。"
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
    "invoice": "已付款的订单可以补开发票。开票前，工作人员需要先核实发票抬头，已填写的名称也要核对。",
    "approval": "无论金额大小，退款都要由另一位有权限的审批人审核。申请人不能自批，智能客服也不能审批或执行退款。",
}


def privacy(text):
    if _OTHER_STORE.search(text):
        return "本店的系统无法查看其他商家的订单或客户资料，即使您在两家店都下过单。"
    detail = "邮箱" if re.search(r"邮箱|电子邮件|e-?mail", text) else "联系方式"
    purpose = "核实发票抬头" if re.search(r"发票|开票|抬头|invoice", text) else "核实这张工单的情况"
    return (f"您留下的{detail}只限处理这张工单。工作人员可以用它联系您{purpose}，"
            "不能用于营销，也不能转到无关的工单上使用。")


def render(context: Context, topic: str):
    """Project a choice onto reviewed evidence; never take a model-supplied sum."""
    ticket, order = context.ticket, context.order
    if ticket["orderId"] and not order:
        return manual("没有查到工单关联的有效订单")
    if topic == "manual":
        issue = missing(text_of(ticket))
        if not issue and refund_request(ticket).mode == "unclear":
            issue = "本次退款意愿或确切金额"
        return manual("现有资料无法确认" + (issue or "您问的事项"))
    category = TOPICS[topic].category
    ids = context.policies.get(category)
    if not ids:
        return manual("当前政策与已核对的版本不一致")
    if topic == "apply":
        if context.prior_approval or ticket["status"] != "open":
            return manual("这张工单已有审批记录或已不在待办状态")
        if context.other_order_issue:
            return Card("manual", MESSAGES[context.other_order_issue])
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
    elif topic == "privacy":
        text = privacy(text_of(ticket))
    elif topic == "warranty":
        if _REPAIR_STATUS.search(text_of(ticket)):
            return manual("现有资料没有这次维修或检测的进度记录")
        text = warranty(order, text_of(ticket).partition("\n")[2])
    elif topic == "eligibility":
        text = eligibility(order, context.ceiling)
    else:
        text = ANSWERS[topic]
        if topic == "approval":
            ids = ids[-1:]
    return Card(topic, text, ids)
