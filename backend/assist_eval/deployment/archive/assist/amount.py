"""Read the customer's current request before applying order and policy limits.

A queue title can contradict the message but cannot grant permission or money.
The old parser remains the sole decimal, currency, range and arithmetic grammar.
"""
from enum import Enum, auto
import re
import unicodedata

from app.refund_request import RefundRequest, refund_request as parse


class Act(Enum):
    CONTEXT = auto()
    REPORTED = auto()
    QUESTION = auto()
    APPLY = auto()
    PAUSE = auto()
    CONDITIONAL = auto()


# Attach question marks to the clause on the left. Do not split decimal sums.
_BOUNDARY = re.compile(r"(?<![0-9]),|,(?![0-9])|[;。!\n]|(?<=\?)|\.(?![0-9])")
_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|(?<!\w)\'[^\']*\'(?!\w)')
_PAUSE = re.compile(
    r"搁置|暂停|暂缓|停止|停一下|作废|撤回|撤销|收回|[发写打说点]错|"
    r"并非|先别|稍等|等一下|等等|别急|不必了|先(?:缓|放|打住|不要)|暂(?:时)?不|"
    r"(?:先不|勿|不用|不要|无需)(?:退了|办|填|提交|操作|处理|执行|走审批)|"
    r"不用办|不要处理|无需处理|取消(?!订单|购买)|不处理|暂勿|"
    r"\b(?:pause|hold|wait|stop|ignore|retract|revoke|withdraw|mistake|wrong|postpone|"
    r"cancel(?! (?:my |the )?order)|never mind|do not submit|don't submit)\b"
)
_CONDITIONAL = re.compile(
    r"如果|假[如设]|若|一旦|除非|前提|要是|的话|考虑|也许|可能会|决定后|再决定|待定|"
    r"(?:还没|尚未|暂未|未).{0,5}(?:定|想好|决心)|待.{0,6}(?:确认|决定|通知)|"
    r"等.{0,8}(?:再|确认|同意|回复|通知)|等我|(?:确认|核实).{0,4}后|听.{0,4}通知|"
    r"发我确认|先看|稍后再|明天.{0,4}(?:再|确认)|下周|下个月|"
    r"\b(?:if|unless|provided that|on condition|not sure|might|not yet|not ready|may|maybe|"
    r"perhaps|tomorrow|later|considering|thinking|once|until|after i|before you|decide|do not act|don't act)\b"
)
_REPORTED = re.compile(
    r"引用|转述|原话|转发|随手|示例|举例|比如|例如|例子|示范|模[版板]|范例|草稿|测试|写着|"
    r"按钮|页面|屏幕|显示|标题|客服[让要]|收到了?|要求我|告诉我|填写|"
    r"上[次周回]|上个月|昨日|昨天|前天|之前|此前|先前|以前|刚才|曾经|申请过|"
    r"(?:已经?|曾)(?:提交|发起|申请|办理)|(?:提交|发起|申请)了|(?:受理|审批|审核|处理)中|被(?:拒绝|驳回)|"
    r"\b(?:sample|example|template|quote|draft|previously|previous|earlier|yesterday|last week|"
    r"last month|requested|pending|denied|rejected|following up|on file)\b"
)
_QUESTION = re.compile(
    r"\?|请问|问下|只是|只[想要]?问|咨询|想知道|想确认|了解|如何|怎么|怎样|能否|是否|可否|"
    r"能不能|谁能|谁来|哪里|多久|什么|吗|进度|条件|资格|记录|流程|比较|比[选较]|"
    r"多少|几时|查询|申请人|那位|哪一步|规定|申请(?:后|前|时)|查一下|查查|看看|能.{0,4}(?:申请|办理|退)|可以申请|"
    r"\b(?:who|how|when|whether|what|where|status|explain|policy|checking|can i|could i|compare)\b"
)
# A refund noun alone is not an instruction. Require a current first-person
# statement, a direct imperative, or an amount bound to this request.
_APPLY = re.compile(
    r"(?:(?<!申)请|麻烦|希望|决定|办理|发起|想|要求|需要|提交|我要|我只要|只要|[帮替给]我)"
    r".{0,18}?(?:退[货款费钱还回邮运差]|退全款|退[0-9¥])|"
    r"(?:我|这次|这笔|本次|现在|现|请)(?:只|仅|要|就|想|确认|申请|全额|整笔|部分)*退|"
    r"^(?:只|仅|就)?(?:申请(?:部分|全额|整笔)?退[货款]|退[款货还]?(?=[0-9¥]|人民币))|"
    r"\b(?:please|want|request|submit|file|would like|apply for) (?:[a-z]+ ){0,6}(?:refund|return)\b"
)
# A unitless amount, a partial sum or an unsettled reference like "the amount
# we discussed" must not silently become a request for the current ceiling.
_CONSTRAINED = re.compile(
    r"[0-9零〇一二三四五六七八九十百千万两几半¥$]|差价|运费|部分|差额|折|其中|多少|"
    r"商量|酌情|金额|数目|数额|[那这]个数|具体数|协商|费用|扣费|"
    r"\b(?:part|partial|amount|portion|discussion|balance|difference|some|fraction)\b"
)
_DURATION = re.compile(r"[0-9零〇一二三四五六七八九十百两]+\s*(?:个)?(?:天|日|周|月|年|小时)")


# Clauses introducing speech or a question extend to the following words.
# The same term in a closed sentence ("模板已核对。") has no such effect.
_INTRODUCES = re.compile(
    r"(?:说(?:了)?|写道|让我写|示例|原话|参考|怎么写|怎样写|想知道|请问|引用)\s*[:：]?$|"
    r"\b(?:said|says|wrote|reads|asked|example)\s*:?$"
)
_MENTION = re.compile(r"(?:说|写道|示例|原话|参考)\s*:|仅供参考|只是参考|\b(?:said|says|wrote):")
_QUESTION_ONLY = re.compile(r"只(?:是|想|要)?(?:问|咨询|了解)|\b(?:just|only) (?:asking|checking|inquiring)\b")
# Unpriced requests have the widest authority in the demo. A trailing sentence
# we cannot positively identify as a courtesy, process step or independent
# question is sent to review instead of being ignored.
_CONTINUATION = re.compile(
    r"谢谢|辛苦|麻烦了|多谢|请(?:核|查|按|处理|联系)|(?:提交|送审|发起|办理|核对|审批)|"
    r"按.{0,10}(?:合同|规定|流程|政策)|\b(?:thank|thanks|please process|please submit)\b"
)


def _act(clause):
    # A hold on an unrelated invoice or repair is not a refund withdrawal.
    if _PAUSE.search(clause) and not re.fullmatch(r"[^退]*(?:发票|开票|维修|换货)[^退]*", clause):
        return Act.PAUSE
    if _CONDITIONAL.search(clause):
        return Act.CONDITIONAL
    if _REPORTED.search(clause) or _MENTION.search(clause) or _INTRODUCES.search(clause):
        return Act.REPORTED
    if _QUESTION.search(clause) or _QUESTION_ONLY.search(clause):
        return Act.QUESTION
    if _APPLY.search(clause):
        return Act.APPLY
    return Act.CONTEXT


def _normalize(body):
    text = unicodedata.normalize("NFKC", body).lower()
    text = _QUOTED.sub("〈引用〉", text).replace("’", "'")
    text = re.sub(r"(?<=[\u4e00-\u9fff]) +| +(?=[\u4e00-\u9fff])", "", text)
    # Canonicalize syntactic variants without introducing any digits or units.
    text = re.sub(r"依据(?=(?:退款|退货)政策(?:办理|处理|申请))", "按", text)
    text = re.sub(r"退款我(?:要)?申请(?=[¥0-9]|人民币)", "我申请退款", text)
    text = re.sub(r"退一小?部分", "部分退款", text)
    text = re.sub(r"退款?不退款?", "是否退款", text).replace("整单退款", "全额退款")
    text = re.sub(r"\brefund for (?:the |my )?(?:entire|whole) (?:order|purchase)\b", "full refund", text)
    text = re.sub(r"\brefund (?:request for|amount is) (?=(?:cny |rmb |¥)[0-9])", "refund of ", text)
    return text


def _scope(clauses: list[tuple[str, Act]]) -> RefundRequest | int:
    """Return a terminal decision, or the index of the first explicit request."""
    acts = [act for _, act in clauses]
    if Act.APPLY not in acts:
        if Act.QUESTION in acts:
            return RefundRequest("inquiry")
        if Act.PAUSE in acts:
            return RefundRequest("declined")
        return RefundRequest("inquiry")
    if Act.PAUSE in acts:
        return RefundRequest("declined")
    if Act.CONDITIONAL in acts:
        return RefundRequest("inquiry" if Act.QUESTION in acts else "unclear")

    first = acts.index(Act.APPLY)
    if first and _INTRODUCES.search(clauses[first - 1][0]):
        return RefundRequest("inquiry")
    if Act.REPORTED in acts[first + 1:] or any(_QUESTION_ONLY.search(c) for c, _ in clauses):
        return RefundRequest("unclear")
    return first


def refund_request(ticket):
    subject, body = ticket["subject"], _normalize(ticket["description"])
    original = parse({"subject": subject, "description": body})
    if original.mode in {"none", "declined"}:
        return original
    if re.search(r'[“”「」‘"]', body):
        return RefundRequest("unclear")

    if parse({"subject": "", "description": body}).mode == "none":
        return RefundRequest("declined")
    clauses = [(c, _act(c)) for c in _BOUNDARY.split(body) if c.strip()]
    first = _scope(clauses)
    if isinstance(first, RefundRequest):
        return first

    # Ignore a past example before a separate request. Keep all price and
    # constraint clauses; otherwise a stray number could turn into "refund all".
    relevant = [c for i, (c, act) in enumerate(clauses)
                if i >= first or act != Act.REPORTED or _CONSTRAINED.search(c)]
    text = "。".join(relevant)
    alone = parse({"subject": "", "description": text})
    if alone.mode not in {"request", "full", "exact"}:
        return alone
    combined = parse({"subject": subject, "description": text})
    if combined != alone:
        return RefundRequest("unclear")
    if alone.mode == "request":
        for clause, act in clauses[first + 1:]:
            if act == Act.CONTEXT and not _CONTINUATION.search(clause):
                return RefundRequest("unclear")
        if _CONSTRAINED.search(_DURATION.sub("", body)) or "〈引用〉" in body:
            return RefundRequest("unclear")
        if re.search(r"整单退|\b(?:entire|whole) (?:order|purchase)\b", body):
            return RefundRequest("full")
    return alone


def authorized(ticket, ceiling, order):
    """Only suggest a number which the same policy parser can revalidate."""
    if type(ceiling) is not int or ceiling <= 0 or not order:
        return 0
    return refund_request(ticket).target(ceiling, order)
