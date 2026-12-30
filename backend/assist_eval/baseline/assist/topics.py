"""A small, inspectable routing baseline for the four policies in the demo."""
from dataclasses import dataclass
import re
import unicodedata

from .amount import refund_request


@dataclass(frozen=True)
class Topic:
    category: str | None
    title: str
    scope: str


TOPICS = {
    "invoice": Topic("invoice", "补开发票", "已付款订单能否补开发票、人工核实抬头的顺序。"),
    "privacy": Topic("invoice", "个人信息的使用", "个人信息的用途限制、不同商家的资料隔离。"),
    "shipping": Topic("shipping", "配送记录", "正常配送时效、按订单编号查状态、在途时能否确认退款、丢件核实。"),
    "warranty": Topic("warranty", "售后检测", "能否申请检测、须保留的材料、免费维修条件、能否承诺免费换新。"),
    "eligibility": Topic("refund", "退款条件与额度", "只查询退款资格、时限、可申请的金额、超期怎么办。"),
    "approval": Topic("refund", "审批权限", "谁能审批和执行退款、是否可以自批。"),
    "apply": Topic("refund", "申请金额核对", "客户本人现在明确要求提交退款，指定了金额或要求全额。"),
    "manual": Topic(None, "需要人工核实", "其他需求，或仅凭这些资料无法完整回答。"),
}


def text_of(ticket):
    return unicodedata.normalize("NFKC", f"{ticket['subject']}\n{ticket['description']}").lower()


# Absence of a fact in the current policies is not a negative answer.
UNSUPPORTED = (
    (r"发票类型|纸质|纸版|电子发票|电子版|邮寄|专票|普票|税率|税号|\b(?:paper|electronic|pdf|vat)\b",
     "发票的具体形式和寄送要求"),
    (r"承运|哪家.{0,5}快递|快递公司(?:是|叫|的名字)|运单号是|快递单号是|签收人|谁签收|实时位置|到哪了|"
     r"\b(?:carrier|courier|tracking number for this order|location|signed for)\b", "承运方或物流明细"),
    (r"到账|退到|原路|银行卡|到卡|打款|收款账户|钱.*什么时候|"
     r"\b(?:bank|credited|credit card|funds arrive|refund timeline)\b", "款项的去向或到账时间"),
    (r"上门|邮费|运费|关税|预约|维修点|地址|营业时间|维修多久|要花多久|修好要|"
     r"\b(?:postage|customs|appointment|shipping (?:cost|fee)|repair time|address)\b", "服务方式、费用或具体时间"),
)

SCOPE = (
    ("privacy", r"个人信息|隐私|个人资料|手机号|电话号码|营销|促销|其他租户|别家店|\b(?:privacy|personal data|phone|marketing|tenant)\b"),
    ("invoice", r"发票|开票|补开|报销|抬头|收据|\b(?:invoice|receipt|invoicing)\b"),
    ("warranty", r"质保|保修|维修|修理|检修|送修|检测|故障|送检|换新|\b(?:warranty|repair|inspection|replacement)\b"),
    ("shipping", r"物流|配送|快递|运输|在途|运单|丢件|寄送|包裹|还在路上|签收了[吗么]|\b(?:delivery|shipping|parcel|tracking|transit|shipped|delivered)\b"),
    ("approval", r"审批[人权]|审核人|模型|批准|自批|谁.{0,6}审批|\b(?:approve|reviewer|approval|agent)\b"),
    ("eligibility", r"退款|退货|退费|退钱|可退|能退|能申请多少|\b(?:refund|return|refundable)\b"),
)


def missing(text):
    return next((reason for pattern, reason in UNSUPPORTED if re.search(pattern, text)), None)


def route(ticket):
    """Choose one topic. This function never supplies an amount or a citation."""
    text = text_of(ticket)
    request = refund_request(ticket)
    if request.mode in {"full", "exact", "request"}:
        return "apply"
    if request.mode == "unclear" or missing(text):
        return "manual"
    return next((name for name, pattern in SCOPE if re.search(pattern, text)), "manual")
