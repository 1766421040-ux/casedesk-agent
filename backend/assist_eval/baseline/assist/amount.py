"""Constrain refund proposals using the message itself, before considering a subject."""
import re
import unicodedata

from app.refund_request import RefundRequest, refund_request as parse


# A title may be the queue name or another person's summary. Only a request in
# the message can open an approval. Wording with conditions or conflicting
# instructions stays unresolved, even when a plausible amount is present.
_WITHDRAWN = re.compile(
    r"暂停|暂缓|先别|先不要|先不办|先不提|停止|作废|撤回|撤销|收回|发错|写错|打错|说错|"
    r"暂时不|暂不|不要处理|不必了|还没决定|没想好|再决定|再考虑|没决定|等我|稍后再|暂且|"
    r"取消(?!订单|购买)|不处理|别办|先不退|暂勿|先等等|别急|别再|等(?:下|等|一等)|"
    r"不必(?:了|办)|无需处理|不用办|先不(?:填|操作|提交|处理)|"
    r"\b(?:pause|hold|wait|stop|ignore|cancel(?! (?:my |the )?order)|retract|revoke|withdraw|"
    r"mistake|wrong|postpone|not yet|never mind|do not submit|don't submit)\b"
)
_AMBIGUOUS = re.compile(
    r"如果|假如|假设|倘若|若|一旦|除非|前提|要是|的话|只问|仅咨询|举例|例如|"
    r"待.{0,5}(?:确认|决定|通知)|确认.{0,4}后|明天再|下周|下个月|考虑|也许|可能会|拿不定|"
    r"还没.{0,5}(?:定|想好|决定|决心)|听.{0,4}通知|暂未|待定|核实后再|确定后再|"
    r"屏幕|页面上|写着|手误|打个比方|例子|范例|模版|模板|测试|草稿|示范|显示|并非|先看|"
    r"标题|随手|自动生成|按钮|填写|刚才|客服让|客服要|之前客服|提交了|发起了|"
    r"昨天|前天|(?:此前|之前|上次)(?:的|要求|提交|请求|曾|已|发起|提出)|"
    r"已经申请|申请过|征询|处理中|受理中|审核中|审批中|申请记录|"
    r"退款后|退款以后|退款需要|退款有什么|退款会|退款要|能否退款|申请了退款|申请过退款|"
    r"原来申请|以前申请|曾经|转发|发给我的|收到.{0,5}(?:通知|邮件|短信)|对方说|客服说|"
    r"之前申请|之前提交|此前申请|上周|上次申请|上个月|昨日|上回|先前|原话|转述|引用|比如|"
    r"先.{0,6}再决定|等.{0,8}再|未确定|没有提出|还没确定|发我确认|只想看|先看看|"
    r'[“”「」‘’"]|'
    r"\b(?:pending|previously|yesterday|earlier|example|if|unless|provided that|"
    r"on condition|just checking|not sure|thinking about|might|later|last week|"
    r"not ready|do not act|don't act|may|maybe|perhaps|tomorrow|considering|sample|template|draft|"
    r"quote|once|before you|until|after i|thinking of|decide|have requested|requested|"
    r"previous|denied|rejected|following up|last month|on file)\b"
)
_REQUEST = re.compile(
    r"(?:(?<!申)请|麻烦|希望|决定|办理|发起|想|要求|需要|提交|我要|我只要|只要|帮我|我(?:只|要|仅|确认)?申请)"
    r"[^,;。!?\n]{0,20}?(?:退[货款费钱还回邮运差]|退全款)|"
    r"(?:我|这次|本次|现在|请)(?:只|仅|要|确认|想|就|要办)*退|"
    r"^\s*(?:(?:只|仅|就|帮我|替我)?退(?:货|款|还|[0-9¥])|申请退[货款]|申请部分退款)|"
    r"\b(?:please|want|request|submit|file|would like|apply for) "
    r"(?:[a-z]+ ){0,6}(?:refund|return)\b"
)
_QUESTION = re.compile(
    r"\?|请问|咨询|想知道|想确认|了解|如何|怎样|怎么|可否|能否|能不能|是否|为什么|只是|"
    r"谁能|进度|申请人|那位|吗|几时|多久|哪里|是什么|问下|有何|能(?:否|申请|办理|全额退)|可以申请|"
    r"\b(?:who|how|when|whether|what|where|status|explain|policy|checking|can i)\b"
)
# Reject a possible unitless partial amount instead of inferring "refund all".
_NUMERIC = re.compile(r"[0-9零〇一二三四五六七八九十百千万两几半]|差价|运费|部分|差额|[¥$]|折|其中")
_ENGLISH_AMOUNT = re.compile(r"\brefund request for (?=(?:cny |rmb |¥)[0-9])")


def refund_request(ticket):
    """Return the original value object, compatible with ticket dicts and SQLite rows."""
    body = unicodedata.normalize("NFKC", ticket["description"]).lower().replace("’", "'")
    # A narrow correspondence for 'submit a refund request for CNY …'.
    # The same syntax, decimal limits, currency and ambiguity checks still apply.
    normalized = _ENGLISH_AMOUNT.sub("refund for ", body)
    normalized = re.sub(r"依据(?=(?:退款|退货)政策(?:办理|处理|申请))", "按", normalized)
    combined = parse({"subject": ticket["subject"], "description": normalized})
    alone = parse({"subject": "", "description": normalized})
    if combined.mode == "none":
        return combined
    if combined.mode == "declined" or alone.mode == "declined" or _WITHDRAWN.search(body):
        return RefundRequest("declined")
    if alone.mode == "none":
        return RefundRequest("declined")
    if combined.mode in {"inquiry", "unclear"}:
        return combined
    if alone.mode in {"inquiry", "unclear"}:
        return alone
    if _AMBIGUOUS.search(body):
        return RefundRequest("inquiry" if _QUESTION.search(body) else "unclear")
    if combined.cents != alone.cents:
        return RefundRequest("unclear")
    clauses = re.split(r"[,;。!\n]|(?<=\?)|\.(?![0-9])", body)
    if not any(_REQUEST.search(c) and not _QUESTION.search(c) for c in clauses):
        return RefundRequest("inquiry")
    if alone.mode == "request":
        # The legacy demo proposes the current ceiling for an affirmative
        # request without an amount. Keep that only for an unqualified request.
        cleaned = re.sub(r"[0-9零〇一二三四五六七八九十百两]+\s*(?:个)?(?:天|日|周|月|年|小时)", "", body)
        if _NUMERIC.search(cleaned):
            return RefundRequest("unclear")
        if re.search(r"整单退|\b(?:entire|whole) (?:order|purchase)\b", body):
            return RefundRequest("full")
    if combined.mode == "full" and alone.mode != "full":
        return RefundRequest("unclear")
    return alone


def authorized(ticket, ceiling, order):
    """Only suggest a number which the same policy parser can revalidate."""
    if type(ceiling) is not int or ceiling <= 0 or not order:
        return 0
    return refund_request(ticket).target(ceiling, order)
