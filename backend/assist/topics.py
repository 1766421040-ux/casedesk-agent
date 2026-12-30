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


# Resolve questions only to facts that exist in a reviewed policy or in the
# ticket's read-only order snapshot. A nearby topic is not evidence about fees,
# dates, split invoices, approval history, or the customer's payment instrument.
_CONTACT = re.compile(
    r"个人信息|客户资料|隐私|个人资料|手机号|电话号码|邮箱|电子邮件|营销|促销|联系方式|"
    r"\b(?:privacy|personal (?:data|details)|phone|e-?mail|marketing|contact details)\b"
)
_OTHER_STORE = re.compile(
    r"其他租户|跨店|跨商家|跨租户|(?:别家|其他|另一家|两家|不同的?)(?:店|商家)|"
    r"\b(?:tenants?|(?:other|another|two|both|different) (?:stores?|shops?|merchants?))\b"
)
_INVOICE = re.compile(r"发票|开票|补开|报销|抬头|收据|\b(?:invoices?|receipts?|invoicing)\b")
_SHIPPING = re.compile(
    r"物流|配送|快递|运输|在途|运单|丢件|寄送|包裹|还在路上|签收(?:了[吗么]|记录)|送达|到货|"
    r"\b(?:delivery|shipping|parcel|tracking|transit|shipped|delivered|shipment|package)\b"
)
_SERVICE = re.compile(r"质保|保修|维修|修理|检修|送修|检测|故障|送检|换新|\b(?:warranty|repair|inspection|replacement)\b")
_REFUND = re.compile(r"退款|退货|退费|退钱|可退|能退|退到|能申请多少|\b(?:refunds?|returns?|refundable)\b")
_APPROVAL = re.compile(r"审批|审核人|模型|批准|自批|谁.{0,6}审核|自己批|\b(?:approve|reviewer|approval|agent|sign off|chatbot)\b")

# A role and an approval verb alone may be a refusal, a quoted instruction,
# or a question about a past decision. Look for an actual policy question.
_ASK = re.compile(
    r"谁|能否|可否|能不能|可不可以|是否|[吗么]\s*$|"
    r"(?:^|,)\s*(?:who|can|could|may|must|do|does|is|are)\b(?!\s+not\b)"
)
_ROLE = re.compile(
    r"谁|自己|自批|本人|同一|(?:经办|申请|提交)的?人|客服|"
    r"\b(?:who|same|own|self|themselves|person|applicant|submitter|requester|reviewers?|agents?)\b"
)
_APPROVE = re.compile(
    r"自批|(?:审批|审核|批准)(?!人|员|了|过|通过|记录)|批(?=了?[吗么]|这笔|退款|$)|"
    r"\b(?:approves?|signs? off)\b"
)


def _asks_approval_rule(body):
    for sentence in re.split(r"[。.!?\n]", body):
        if re.search(r"""["“‘「]|(?:^|\s)'""", sentence):
            continue
        if _ASK.search(sentence) and _ROLE.search(sentence) and _APPROVE.search(sentence):
            return True
    return False


# The order matters only when multiple topics occur. A request to check an
# invoice after the return period, for example, is about the invoice.
SCOPE = (
    ("privacy", _OTHER_STORE), ("invoice", _INVOICE), ("warranty", _SERVICE),
    ("shipping", _SHIPPING), ("approval", _APPROVAL), ("eligibility", _REFUND),
)
UNSUPPORTED = (
    (_INVOICE, r"分[成开别]|拆[成分开票]|合[成并开在]|[两多几]张|(?:多个|不同)抬头|重开|作废|红冲|"
               r"\b(?:combine|merge|separate|split|multiple|cancel)\b", "发票拆分、合并或重开规则"),
    (_INVOICE, r"改.{0,4}抬头|抬头.{0,8}改|开出来没|开好没|开了[吗么]|开票进度|发票状态|开错|开具时间|"
               r"\b(?:invoice status|amend|correct (?:the|my) invoice|without (?:the|a) receipt)\b",
     "发票办理状态或更正方式"),
    (_INVOICE, r"发票类型|纸质|纸版|电子发票|电子版|邮寄|专票|普票|税率|税号|\b(?:paper|electronic|pdf|vat)\b",
     "发票的具体形式和寄送要求"),
    (_SHIPPING, r"承运|哪家.{0,5}快递|快递公司(?:是|叫|的名字)|运单号是|快递单号是|签收人|谁签收|"
                r"实时位置|到[了]?哪[里儿了]|配送地址|收件地址|收货地址|改地址|具体哪天|(?:配送|到货|送达)日期|赔偿|赔付|"
                r"\b(?:carrier|courier|tracking number for this order|location|signed for|compensation)\b",
     "承运方、物流明细或赔付安排"),
    (_REFUND, r"进度|进展|审批结果|审核结果|哪一步|批了没|批准了[吗么]|审批中|审核中|催[促办]|"
              r"退款状态|驳回|拒绝原因|(?:撤销|撤回|取消).{0,8}申请|\b(?:status|progress|pending|cancel|withdraw)\b",
     "已有退款申请的处理情况"),
    (_REFUND, r"到账|退到|原路|银行卡|退回.{0,5}卡|打款|收款账户|钱.*什么时候|"
              r"\b(?:bank|credited|card|store credit|funds arrive|refund timeline|payment method)\b",
     "款项的去向或到账时间"),
    (_SERVICE, r"上门|预约|维修点|网点|地址|营业时间|维修多久|要花多久|修好要|多少钱|"
               r"(?:最迟|几天|多久|何时|什么时候).{0,10}(?:报告|出结果|修好|修完|寄回|发货)|"
               r"(?:维修|修理|检测|送检)(?:一般|通常|需要|要|得|大概){0,3}(?:几天|多久|多长时间)|"
               r"\b(?:appointment|repair time|turnaround|repair cost|address)\b",
     "检测或维修的具体安排和时限"),
    (None, r"邮费|运费|关税|维修费[多几]|费用多少|\b(?:postage|customs|shipping (?:cost|fee))\b",
     "相关费用"),
)


def _independent_questions(text):
    """Avoid answering just the first part of an explicit multi-topic request."""
    body = text.partition("\n")[2] or text
    goals = re.split(r"同时|另外|以及|顺便|还想|和(?=检测|质保|发票|物流|退款)|\b(?:also|as well as)\b", body)
    if len(goals) < 2:
        return False
    categories = [{TOPICS[k].category for k, pattern in SCOPE if pattern.search(goal)}
                  for goal in goals]
    nonempty = [c for c in categories if c]
    return len(nonempty) > 1 and not set.intersection(*nonempty)


def missing(text):
    if _independent_questions(text):
        return "您同时提出的几项需求"
    for scope, pattern, reason in UNSUPPORTED:
        if (scope is None or scope.search(text)) and re.search(pattern, text):
            return reason
    return None


def route(ticket):
    """Choose a policy category. This function never supplies a sum or a citation."""
    text = text_of(ticket)
    request = refund_request(ticket)
    if request.mode in {"full", "exact", "request"}:
        return "apply"
    if request.mode == "unclear" or missing(text):
        return "manual"
    if _CONTACT.search(text) and re.search(
            r"工单|联系|用途|营销|促销|资料|信息|隐私|发信|发短信|打电话|"
            r"\b(?:use|contact|marketing|privacy|data)\b", text):
        return "privacy"
    body = text.partition("\n")[2]
    for source in (body, text):
        for name, pattern in SCOPE:
            if name == "approval":
                if _REFUND.search(text) and _asks_approval_rule(body):
                    return name
                if request.mode == "declined":
                    continue
            if pattern.search(source):
                if name == "invoice" and _OTHER_STORE.search(text):
                    return "privacy"
                if name == "eligibility" and request.mode == "declined":
                    return "manual"
                return name
    return "manual"
