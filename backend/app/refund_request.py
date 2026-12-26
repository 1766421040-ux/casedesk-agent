"""A deliberately narrow proposal contract, not proof of customer authorization.

Keep the customer's request separate from the policy ceiling. Denials veto the
refund path, inquiries are read-only and uncertain amounts never mean "all".
"""
from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True)
class RefundRequest:
    mode: str
    cents: int | None = None

    def public(self):
        return {"mode": self.mode, "requestedCents": self.cents}

    def target(self, ceiling, order):
        if self.mode == "request":
            return ceiling
        if self.mode == "full" and order:
            balance = order["amountCents"] - order["refundedCents"]
            return balance if 0 < balance <= ceiling and self.cents in (None, balance) else 0
        if self.mode == "exact" and 0 < self.cents <= ceiling:
            return self.cents
        return 0

    def permits(self, amount, ceiling, order):
        if type(amount) is not int or not 0 < amount <= ceiling:
            return False
        return self.mode == "request" or amount == self.target(ceiling, order)


# Each field is normalized independently. A "not" in a title must not latch
# onto a different action in the description. Limit matches to one clause.
_ACTION = r"(?:退款|退货|退钱|退费|退还|退回|退给我|退差价|退运费|退邮费|退全款|退(?=[0-9¥一二三四五六七八九十半]|人民币|rmb|cny|部分)|\b(?:refund|return)s?\b)"
_NEGATIVE = r"(?:不(?:用|要|需|想|是|希望|考虑|准备|同意|打算|再|必|能|愿|申请|要求|接受|办理|会|允许|进行|发起|走)|不(?=退)|无需|无意|并非|拒绝|放弃|取消(?!订单|购买)|撤销|撤回|暂缓|别|勿|从未|没(?:有)?(?:申请|要求|请求|授权|要|说|想))"
_FULL = r"(?:全额|全款|全数|整笔|全部(?:金额|款项|退款|退货|退回)|\bfull(?: amount)?\b)"
_NEGATED_FULL = re.compile(rf"{_NEGATIVE}(?:(?!退款|退货|退钱).){{0,7}}?{_FULL}(?:退款|退货)?|\b(?:not|no) (?:the |a )?full(?: amount| refund)?\b")
_DECLINE = re.compile(
    rf"{_NEGATIVE}(?:(?!发票|开票|维修|质保|保修|物流|配送|快递|收据|售后检测|而是).){{0,16}}?{_ACTION}"
    rf"|{_ACTION}(?:申请|操作|请求|流程)?(?:请|暂时|先|已经|已|现已|被|我|目前){{0,3}}(?:取消|撤销|撤回|作废|终止|不需要|不用了|不要了|不要做|不办理|先别)"
    r"|(?:不|别|无需|不用|不要|先别)(?:再|办理|提交|进行|帮我)?退(?:了|啦|吧|这|$)"
    r"|(?:暂缓|暂不|先别|先不|请勿|暂时不要|不要再|不要重复)(?:再)?(?:办理?|提交|处理|操作|申请|发起|执行)"
    r"|(?:改变|改了|更改)主意|(?:算了|作罢|撤回|撤销|取消|作废|放弃)(?:了|吧)?$"
    r"|\b(?:changed (?:my|our) mind|never mind|no longer (?:want|need)|do not proceed)\b"
    r"|\b(?:do not|don't|not|never|no|without|cancel|withdraw) "
    r"(?:(?:want|request|requesting|asking|ask|for|issue|a|any|need|seeking|you|me|us|start|give|offer|approve|process|to|the|initiate|my|new) ){0,7}"
    r"(?:refund|return)s?\b|\b(?:refund|return) (?:is )?not (?:needed|requested|wanted)\b"
)
_HISTORY = re.compile(
    rf"(?:已|已经|此前|之前|先前|刚才|昨天)(?:经|提交|发起|申请|办理|过|了|一笔|的|一个|过一次|这笔|我的){{0,6}}{_ACTION}"
    rf"|{_ACTION}(?:申请|请求)?(?:已经|已|正在|还在)(?:提交|申请|发起|办理|审批|审核|处理|受理|完成|通过|到账)"
    r"|退款进度|退款状态|到哪[了里]|(?:能|可|会|可以)退(?:款)?多少|能退多少钱"
    r"|\b(?:already|previously) (?:submitted|requested|filed|applied for|received) (?:a |my )?(?:refund|return)"
    r"|\b(?:refund|return) (?:request )?(?:has been |was |is )?(?:withdrawn|cancelled|canceled|pending|status)\b"
)
_INQUIRY = re.compile(
    r"请问|咨询|只问|想知道|想问|询问|了解|问一下|如何|怎么|能否|是否|能不能|可不可以|可以.{0,12}吗|多久|什么时候|"
    r"查询|查一下|查进度|到账|已申请|已经申请|如果|假设|假如|(?:退款|退货).{0,8}(?:流程|条件|规则|资格|政策|进度|状态|时效|吗|\?)"
    r"|\b(?:how|when|whether|what|status|timeline|eligibility|policy|terms|explain|already requested|if i|can i)\b"
)
# A subject may be a queue label. An explicit question in the customer's
# message needs a separate affirmative clause before we open an approval.
_QUESTION = re.compile(
    r"\?|请问|想问|询问|咨询|想知道|了解|如何|怎么|能否|是否|多久|何时|什么时候|哪些|多少|什么材料|"
    r"进度|状态|查一下|查询|到账|假设|如果|假如|吗(?:$|[,;。!])|"
    r"\b(?:who|how|when|where|which|whether|what|why|status|timeline|eligibility|explain|can i|could i)\b"
)
_REQUEST = re.compile(
    rf"(?:申请|提交|办理|发起|希望|想要?|要求|需要|帮我|我要|麻烦|请|仅|只|同意|安排|给我|要).{{0,14}}?{_ACTION}"
    rf"|{_ACTION}(?:申请|请求|处理|办理|手续|金额|[0-9¥])|退货退款|{_FULL}{_ACTION}"
    r"|\b(?:refund|return) (?:request|application|me)\b"
    r"|\b(?:please|want|request|need|would like|apply for) (?:[a-z]+ ){0,5}(?:refund|return)\b"
)
_PARTIAL = re.compile(r"部分|只退|仅退|差价|差额|运费|邮费|少量|小额|一点|一小笔|少退|\bpartial(?:ly)?\b")
_UNCERTAIN = re.compile(
    r"扣除|减去|扣掉|扣减|扣去|扣完|减掉|减免|加上|去掉|除去|抵扣|差额计算|按件|每[件个单笔份次]|各[退按¥0-9]|退过|已退[了还回¥0-9]"
    r"|[0-9] *(?:元|块钱?|分|人民币|rmb|cny|yuan)? *(?:[+*/×÷]|乘以?|除以?|x *(?=[0-9一二三四五六七八九十]))"
    r"|[0-9] *, *[0-9]|[0-9] +[0-9]|[0-9] *(?:元|块)? *[-~至到] *[¥0-9]"
    r"|\b(?:minus|less|subtract|deduct|excluding|each|per item)\b|"
    r"[%$€£]|一半|半价|半数|退半|比例|分之|[0-9一二三四五六七八九十](?:折|成)|美元|美金|日元|欧元|港币|港元|英镑"
    r"|[零〇一二三四五六七八九十百千万两](?:元|块|角|毛|分钱)|[0-9](?:角|毛)|[元块][0-9]"
    r"|(?:退[款还回]?|金额|人民币|¥)(?:为|是|:)?[零〇一二三四五六七八九十百千万两](?![天日件次])"
    r"|(?:人民币|¥|rmb|cny) *\.[0-9]|(?:分次|分批|再退|另退|每次|分别退|各退)"
    r"|[0-9] *(?:[百千万亿]|[kw]\b|[e][+-]?[0-9]|[、_][0-9]|\.[。元块])"
    r"|[0-9](?:元|块)?(?:左右|上下|以内|以上|以下)"
    r"|(?:不超过|最多|不少于|至少|大约|约|大概|超过|低于|少于|高于)[¥0-9]|\b(?:usd|eur|gbp|dollars?|half|percent)\b"
    r"|\b(?:around|about|up to) (?:cny |rmb |¥)?[0-9]"
)
_NUMBER = re.compile(
    r"(?P<prefix>人民币|rmb|cny|¥)? *(?P<number>[+-]?[0-9]+(?:\.[0-9]+)*) *"
    r"(?P<unit>元|块钱?|分(?!钟|期|批|之)|人民币|rmb|cny|yuan)?"
)
_PRICE = re.compile(r"(?:原价|总价|实付|已付|支付了?|已支付|订单(?:金额|总额|总价|价格)|商品价格|付款|paid|cost|order total)[:为是 ]*$")
_AMOUNT_LINK = re.compile(
    r"(?:退[款还回费钱]?|申请|金额|款项|退差价|退邮费|退运费|要求|只要|仅需|只需|仅限|退部分|退款部分|"
    r"refund(?: me)?(?: of| for)?|amount(?: of)?|request(?:ing)?)"
    r"(?:给我|我|给|为|是|应为|应该是|指定|部分|仅|只|:| ){0,5}$"
)


def _normalize(text):
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"(?<=[\u4e00-\u9fff]) | (?=[\u4e00-\u9fff])", "", text)


def _amounts(text):
    """Only unambiguous decimal CNY strings. Ignore an explicitly labelled original price."""
    amounts = set()
    saw_price = False
    last = 0
    for m in _NUMBER.finditer(text):
        if re.search(r"¥|人民币|\b(?:cny|rmb)\b", text[last:m.start()]):
            return None
        last = m.end()
        before = text[max(0, m.start() - 30):m.start()]
        after = text[m.end():m.end() + 18]
        if not (m["prefix"] or m["unit"]):
            if ("." in m["number"] or (_AMOUNT_LINK.search(before) and not re.match(r"天|日|小时|个月|件|次|年", after))
                    or (re.search(r"[,;。\n] *$", before) and re.match(r"[,;。!?]|即可|就好|$", after))):
                return None
            continue
        if _PRICE.search(before):
            saw_price = True
            continue
        # A voucher, freight charge or historical payment elsewhere in the
        # ticket is not necessarily the requested sum. Require a local link.
        if not (amounts or _AMOUNT_LINK.search(before)
                or re.match(r"的?(?:部分)?(?:退款|差价|退货|退给我|退回|提交审批|提交审核|办理退款)| *(?:partial )?refund\b", after)):
            return None
        raw = m["number"]
        if (not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", raw)
                or (m.start() and text[m.start()-1] == ".")
                or (m["unit"] == "分" and ("." in raw or m["prefix"]))):
            return None
        whole, _, fraction = raw.partition(".")
        cents = int(whole) if m["unit"] == "分" else 100 * int(whole) + int(fraction.ljust(2, "0"))
        if cents <= 0:
            return None
        amounts.add(cents)
    if re.search(r"¥|人民币|\b(?:cny|rmb)\b", text[last:]):
        return None
    return None if saw_price and not amounts and not re.search(_FULL, text) else amounts


def refund_request(ticket):
    # A review outcome in a subject is history, not the customer's position.
    subject = re.sub(r"(?:人工|客服|商家|平台|主管|系统)(?:已|曾|已经)?(?:拒绝|驳回)(?:了)?(?:退款|退货)",
                     "", _normalize(ticket["subject"]))
    text = subject + "\n" + _normalize(ticket["description"])
    text = re.sub(r"能不能|可不可以|要不要", "是否", text)
    text = re.sub(r"\breturn (?:my |the )?(?:receipt|invoice|call|email)\b", "document", text)
    if not re.search(_ACTION, text):
        return RefundRequest("none")
    # Keep question marks attached to their own clause.
    split = r"[,;。!\n]|(?<=\?)|\.(?![0-9])"
    clauses = re.split(split, text)
    # "不要全额退款" constrains the amount, unlike "不要退款".
    clean = [_NEGATED_FULL.sub("", c) for c in clauses]
    withdrawn = re.search(r"(?:撤回|撤销|取消|收回)(?:原来|本次|这笔|这次|此前|之前|刚才|我的|该)?的?(?:退款|退货)?申请", text)
    if withdrawn or any(_DECLINE.search(c) for c in clean):
        return RefundRequest("declined")
    if _HISTORY.search(text) or re.search(r"只(?:是|想|要)?(?:咨询|问问|询问|了解|确认)|仅(?:限)?咨询|only (?:asking|checking|inquiring)", text):
        return RefundRequest("inquiry")
    body = text.partition("\n")[2]
    candidates = ([_NEGATED_FULL.sub("", c) for c in re.split(split, body)]
                  if _QUESTION.search(body) else clean)
    if not any(_REQUEST.search(c) and not _QUESTION.search(c)
               and (not _INQUIRY.search(c) or re.search(r"按.{0,12}政策(?:办理|处理|申请|退款)", c))
               for c in candidates):
        return RefundRequest("inquiry")
    if _UNCERTAIN.search(text) or re.search(r"(?:退款|退回|退还)(?:给我|给|我|金额|为|是|:){1,4}[零〇一二三四五六七八九十百千万两]", text):
        return RefundRequest("unclear")
    amounts = _amounts(text)
    partial = clean != clauses or _PARTIAL.search(text)
    full = any(re.search(_FULL, c) for c in clean)
    if amounts is None or len(amounts) > 1 or (partial and full):
        return RefundRequest("unclear")
    if amounts:
        return RefundRequest("full" if full else "exact", next(iter(amounts)))
    if partial:
        return RefundRequest("unclear")
    return RefundRequest("full" if full else "request")
