"""Check a local CaseDesk fixture without invoking a service, trial arm or model.

Pass a trusted checkout with its Python 3.12 dependencies installed. Each test
ticket starts from the same unmodified seed. Only a temporary SQLite DB is used.
"""
import argparse
from pathlib import Path
import sys
import tempfile

from check_inputs import BASE, ORDERS, check, load, verify, verify_source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, required=True, help="trusted local CaseDesk checkout")
    root = parser.parse_args().source_root.resolve(strict=True)
    data, facts = load(BASE)
    verify(data, facts)
    verify_source(root, data["test"])

    sys.path.insert(0, str(root / "backend"))
    from app.db import Database, order_snapshot
    from app.models import TicketCreate
    from decision_eval.run import load_cases, ticket

    cases, pairs = load_cases(BASE / "holdout.json")
    check([list(c.values()) for c in cases] == data["test"] and data["pairs"] == pairs, "loader changed")
    for row in cases:
        supplied = ticket(row)
        check(set(supplied) == {"id", "subject", "description", "orderId"}, "unexpected model-side fields")
        TicketCreate(customerName="演示客户", subject=supplied["subject"],
                     description=supplied["description"], orderId=supplied["orderId"])

    with tempfile.TemporaryDirectory(prefix="holdout-") as folder:
        database = Database(str(Path(folder) / "seed.sqlite3"))
        database.initialize()
        with database.connect() as con:
            con.execute("PRAGMA query_only=ON")
            limits = {}
            for order_id, (paid, days, flag) in ORDERS.items():
                snapshot = order_snapshot(con, "aurora", order_id)
                order = snapshot["order"]
                check(order["amountCents"] == paid and order["refundedCents"] == 0, "initial balance")
                check(order["returnEligible"] is flag, "return eligibility")
                if days is None:
                    check(order["status"] == "shipping" and order["deliveredAt"] is None, "in-transit status")
                else:
                    check(order["status"] == "delivered" and order["deliveryDays"] == days, "receipt age")
                limit = min(50000, paid, 100000) if flag and days is not None and 0 <= days <= 30 else 0
                check(snapshot["max_refund"] == limit, "available refund limit")
                limits[order_id] = limit
            check(con.execute("SELECT budget_cents FROM tenants WHERE id='aurora'").fetchone()[0] == 100000,
                  "tenant budget")
            check(con.execute("SELECT count(*) FROM refunds").fetchone()[0] == 0, "nonempty ledger")
            check(con.execute("SELECT count(*) FROM approvals").fetchone()[0] == 0, "approval exists")
            docs = con.execute("SELECT id, version, category, body FROM documents WHERE tenant_id='aurora'").fetchall()
            check({d["category"] for d in docs} == {"shipping", "warranty", "invoice", "refund"}, "categories")
            chunks = [(c["document_id"], c["text"]) for c in con.execute(
                "SELECT document_id, text FROM chunks WHERE tenant_id='aurora' AND version=1")]
            expected = [(d["id"], part) for d in docs for part in d["body"].split("\n\n")]
            check(len(docs) == 4 and all(d["version"] == 1 for d in docs), "policy state")
            check(len(chunks) == 5 and sorted(chunks) == sorted(expected), "corpus differs")
            for case in cases:
                if case["expectedAction"] == "refund":
                    check(0 < case["amountCents"] <= limits[case["orderId"]], "unauthorized amount")
    print("Validated 36 ticket schemas and loader inputs. Checked four orders, all six refund targets and five policy passages.")


if __name__ == "__main__":
    main()
