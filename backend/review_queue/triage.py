"""Read-only priority for a second look at tickets with no pending approval.

A low number suggests asking the customer. It does not authorize a refund,
determine an amount or select an order.
"""
import re
import unicodedata


_QUOTE = re.compile(r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|(?<!\w)\'[^\']*\'(?!\w)')
_BOUNDARY = re.compile(r"[,;。!\n]|(?<=\?)|\.(?!\d)|但是|不过|\bbut\b")
_REFUND = re.compile(r"退(?!出|订|休|房)|\brefund\w*\b")
_MONEY = re.compile(r"¥\s*\d|\d\s*(?:元|块|分(?!钟)|yuan\b)|\b(?:cny|rmb)\s*\d")
_ORDER = re.compile(
    r"(?<![a-z0-9])[a-z][a-z0-9]{0,31}\s*[-‐‑‒–—−]\s*\d+|单号|订单号|另一单|其他订单|\b(?:orders|order *#?\d+)\b"
)
_PAST = re.compile(
    r"刚[才说提让]|昨[天晚]|之前|原来|以前|上次|上周|前天|曾经|说过|申请过|说的是|"
    r"转述|引用|示例|模板|告诉我|写着|让我写|客服说|方案|报价|\b(?:previously|earlier|yesterday|"
    r"i (?:asked|requested|wanted)|said|told me|offered|example|template)\b"
)
_STOP = re.compile(
    r"撤[回销]|取消(?!订单)|作废|暂[停缓]|算了|先[不别]|等等|等我|别急|"
    r"不[动退]|不(?:想|要|用|必|需要)|暂时?不|请勿|拒绝|别(?:办|提|退)|"
    r"(?:没(?:有)?|未)(?:发|让|申请|要求|同意|授权)|只(?:是|想)?(?:问|咨询|了解)|"
    r"\b(?:cancel|withdraw|retract|hold|wait|stop|pause|never mind|do not|don't|not now|please not|no longer|only asking)\b"
)
_UNSETTLED = re.compile(
    r"如果|要是|除非|等到|再决定|明天|或者|或[¥\d]|\b(?:if|unless|until|once|tomorrow|later|or|whichever)\b"
)
_INFO = re.compile(
    r"想问|问问|咨询|请问|能退|可退|可以退|能否|是否|多少|怎么|哪里|哪儿|看看|查[询查]|想知道|了解|"
    r"进度|状态|政策|资格|估价|询价|\b(?:how|what|where|when|why|whether|explain|eligible|"
    r"status|policy|quote|estimate|let me know|tell me|want to know|check|clarify)\b"
)
_DO = re.compile(
    r"(?:(?<!申)请|麻烦|[帮给替]我|我要|我想|我决定|确认|现在|按|直接|恢复|重新).{0,36}(?:退|申请|提交|办理?|送审|恢复)|"
    r"^(?:只|就|仅)?(?:申请退款|办理退款|退我|退(?:给我|款|回|还)?\s*[¥\d])|"
    r"\b(?:please|go ahead|(?:can|could|would) you|i(?:'d| would) like|i (?:want|need))\b"
    r".{0,55}\b(?:refund|submit|issue|process|file|put|reopen|resume)\b|"
    r"^(?:refund me|go ahead|submit|issue|process|file|reopen|resume|resubmit)\b"
)
# A previous offer can be the object of a new instruction.
_IMPERATIVE = re.compile(
    r"^(?:现在|请|麻烦|帮我|我要|我想){0,3}(?:按|照|恢复|重新|继续)|"
    r"^(?:please )?(?:submit|process|refund|issue|go ahead|resume|reopen|resubmit)\b"
)
_NEW = re.compile(r"现在|重新|恢复|确认|还是|\b(?:now|go ahead|resume|instead)\b")
_OTHER = re.compile(r"开票|发票|维修|换货|\b(?:receipt|invoice|repair|exchange|replacement)\b")


def rank(text: str) -> int:
    """0 direct request, 1 scope needs checking, 2 undecided, 3 no current request."""
    body = _QUOTE.sub(" ", unicodedata.normalize("NFKC", text).lower()).replace("’", "'")
    if not _REFUND.search(body):
        return 3

    # A later instruction can replace an old pause. A question or an offer
    # by itself cannot. Keep an unresolved condition across a comma.
    priority = 3
    paused = conditional = False
    for part in _BOUNDARY.split(body):
        clause = part.strip()
        if not clause or (_OTHER.search(clause) and not _REFUND.search(clause)):
            continue
        if _STOP.search(clause):
            priority, paused = 3, not _PAST.search(clause)
        elif _INFO.search(clause) or (_PAST.search(clause) and not _IMPERATIVE.search(clause)):
            continue
        elif _UNSETTLED.search(clause):
            conditional = True
            if priority < 3 or _DO.search(clause):
                priority = 2
        elif _DO.search(clause) and (not paused or _NEW.search(clause)):
            paused = False
            priority = 2 if conditional else 0

    # The body alone cannot establish which order is linked to the ticket.
    if priority == 0 and (_ORDER.search(body) or not _MONEY.search(body)):
        return 1
    return priority
