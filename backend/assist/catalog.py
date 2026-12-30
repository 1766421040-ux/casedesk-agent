"""Read one tenant's ticket and check that its policies still support these answers."""
from contextlib import contextmanager
from dataclasses import dataclass

from app.db import order_snapshot, ticket_json, ticket_refunded
from .reuse import other_order_issue

# Each renderer below was reviewed against this precise edition. A changed
# policy needs a fresh review. Comparing a category or revision number alone
# would still allow an old answer to be displayed under a different policy.
REVIEWED = {
    "shipping": (
        "物流 shipping 配送 delivery：正常配送时效为 3–5 个工作日，可使用订单编号查询配送状态。"
        "运输途中不可直接确认退款，遇到丢件须由客服人工核实。",
    ),
    "invoice": (
        "发票 invoice 收据 receipt：已支付订单可由人工核实抬头后补开发票。"
        "个人信息仅用于对应工单处理，系统不提供其他租户的客户或订单信息。",
    ),
    "warranty": (
        "质保 warranty 维修 repair：数码产品在签收后 365 天内可申请售后检测。"
        "请保留订单凭证和故障描述。是否免费维修取决于检测结果，客服不得保证免费换新。",
    ),
    "refund": (
        "退款 refund 退货 return：已签收 30 天内且订单标记可退货的商品，可申请退款。"
        "是否可退以订单系统校验为准，超期订单转人工复核。",
        "退款金额不得超过订单剩余可退金额，单笔最高 50000 分（500 元）。"
        "租户演示累计退款预算为 100000 分（1000 元）。"
        "所有退款必须由不同于申请人的 reviewer 审批；模型无审批或执行权限。",
    ),
}


@dataclass(frozen=True)
class Context:
    ticket: dict
    order: dict | None
    ceiling: int
    policies: dict[str, tuple[str, ...]]
    prior_approval: bool
    other_order_issue: str | None = None


@contextmanager
def snapshot(con):
    """Use a consistent snapshot even on an autocommit connection."""
    started = not con.in_transaction
    if started:
        con.execute("BEGIN")
    try:
        yield
    finally:
        if started:
            con.rollback()


def policy_ids(con, tenant_id):
    policies = {}
    docs = con.execute("""
        SELECT id, version, category, body FROM documents WHERE tenant_id = ?
    """, (tenant_id,)).fetchall()
    for category, expected in REVIEWED.items():
        candidates = [doc for doc in docs if doc["category"] == category]
        if len(candidates) != 1 or candidates[0]["body"] != "\n\n".join(expected):
            continue
        doc = candidates[0]
        rows = con.execute("""
            SELECT id, text FROM chunks WHERE tenant_id = ? AND document_id = ?
                AND version = ? ORDER BY id
        """, (tenant_id, doc["id"], doc["version"])).fetchall()
        if tuple(row["text"] for row in rows) == expected:
            policies[category] = tuple(row["id"] for row in rows)
    return policies


def read(con, tenant_id, ticket_id):
    with snapshot(con):
        row = con.execute("SELECT * FROM tickets WHERE tenant_id = ? AND id = ?",
                          (tenant_id, ticket_id)).fetchone()
        if row is None:
            return None
        current = order_snapshot(con, tenant_id, row["order_id"])
        # A rejected review alone does not consume the request.
        prior = ticket_refunded(con, tenant_id, ticket_id, row["order_id"])
        issue = None if prior else other_order_issue(con, tenant_id, ticket_id, row["order_id"])
        return Context(ticket_json(row), current["order"], current["max_refund"],
                       policy_ids(con, tenant_id), prior, issue)
