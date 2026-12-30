"""Read a subject as a possible veto, never a grant of permission.

Money and physical return are separate. "不用退货" can be consistent with a
partial refund. "不用退钱" conflicts with a current request to refund money.
"""
import re

_CLAUSE = re.compile(r"[,，。.!?！？;；\n]")
_PAUSE = re.compile(
    r"(?:不必|无需|不用|不要|不想|不需要|不再|别|勿|暂缓|暂不|暂停|先不|先别|取消|撤回|停止|放弃)"
    r"(?:再|急着|给我|帮我|替我|给|向我|办理|提交|申请|进行|发起|这笔|本次|本单|的){0,5}"
    r"(?:退(?:给我|我|还我|回我|还|回)?"
    r"(?:这笔|那笔|款|钱|货款|差价|差额|运费|费用|金额|[¥0-9]|了|啦|吧|$)|送审|报批|审批|提交|办理|处理)"
    r"|(?:退款|退钱|申请)(?:现在|这次|先|暂时)?(?:不用了|不要了|算了|暂停|取消|撤回|作废|先别|暂缓)"
    r"|\b(?:do not|don't|never|stop|cancel|hold|withdraw|pause|no)\s+(?:my |the |a |any |issue |submit |this )*"
    r"(?:refund|request|submission|approval)\b"
)
_SEND = r"(?:寄回|退回(?:去|商品|货物|包裹|东西|店里)|寄还|退货|退掉(?:商品|东西|货)|退给(?:店家|商家))"
_KEEP = re.compile(
    rf"(?:不用|不想|不需要?再?|无需|不必|别|不|免|无法|没法)(?:用|再|给您|给你|把货|把商品|打算|准备|会|要|想|办理)?{_SEND}"
    r"|(?:留着|留下|保留(?:商品|货物|产品|这件|这单|东西)|(?:仅|只)退款(?![¥0-9]))"
    r"|\b(?:keep(?:ing)? (?:it|them|the (?:item|product))|no return|without returning)\b"
)
_RETURN = re.compile(_SEND + r"|\b(?:send (?:it|them) back|return (?:it|them|the (?:item|product)))\b")


def goods(text: str) -> set[str]:
    """Return the set of explicit keep/return signals, possibly empty."""
    result = set()
    for clause in _CLAUSE.split(text):
        if _KEEP.search(clause):
            result.add("keep")
            # '不寄回' is one event, not two opposing indications.
            clause = _KEEP.sub(" ", clause)
        if _RETURN.search(clause):
            result.add("return")
    return result


def conflict(subject: str, body: str) -> bool:
    heading = re.sub(r"(?<=[\u4e00-\u9fff]) +| +(?=[\u4e00-\u9fff])", "", subject)
    if any(_PAUSE.search(part) for part in _CLAUSE.split(heading)):
        return True
    title_goods = goods(heading)
    return bool(title_goods and len(title_goods | goods(body)) > 1)
