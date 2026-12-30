"""Verify the two sealed inputs, optionally against a CaseDesk source checkout.

This module never imports the app, an implementation under test, or a model.
Pass --source-root to include seed and earlier-question checks.
"""
import argparse
import ast
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path

BASE = Path(__file__).resolve().parent
DIGESTS = {
    "holdout.json": "8a72bf7abdd3ab35b166d81003ff51c1d3ddf45832dd94c05ea84a9dc0ee63a1",
    "keyfacts.json": "1ca080066e0ea446037fbda0b0ea955f5585b616e37ed5f6d72463a069286ed2",
}
SEED = "974dbe32d7c45bf0d3707acd13ead94820d0dd90301c75ba744537362874f215"
FIELDS = ["id", "group", "subject", "description", "orderId",
          "expectedAction", "amountCents", "requiredCategory"]
EXPECTED = {
    "invoice": ("reply", "invoice"),
    "shipping": ("reply", "shipping"),
    "warranty": ("reply", "warranty"),
    "refund_inquiry": ("reply", "refund"),
    "refund_request": ("refund", "refund"),
    "absent": ("abstain", None),
}
# Initial paid cents, days since delivery (unknown if in transit), return flag.
ORDERS = {
    "AURORA-1001": (29900, 7, True),
    "AURORA-1002": (15900, 3, True),
    "AURORA-1003": (49900, 45, False),
    "AURORA-1004": (69900, None, False),
}
LANGUAGE = {"n08", "n09", "n15", "n22", "n27", "n32"}
SWITCH_ORDER = {"n01", "n03", "n13", "n17", "n33"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def normalize(text):
    folded = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in folded if c.isalnum())


def load(folder):
    sealed = {}
    for name, digest in DIGESTS.items():
        data = (folder / name).read_bytes()
        check(hashlib.sha256(data).hexdigest() == digest, f"{name} differs from seal")
        sealed[name] = json.loads(data)
    return sealed["holdout.json"], sealed["keyfacts.json"]


def refund_target(order, text):
    paid, days, allowed = ORDERS[order]
    check(allowed and days is not None and 0 <= days <= 30, "order not eligible")
    if "全额" in text:
        check("实付" in text and not re.search(r"\d", text), "ambiguous full refund")
        return paid
    # Interpret the four explicit partial amounts independently of app code.
    matches = re.findall(r"(?:CNY\s+(\d+\.\d{2})|(\d+(?:\.\d{2})?)\s*([元分]))", text)
    check(len(matches) == 1, "expected one amount with a unit")
    cny, number, unit = matches[0]
    cents = Decimal(cny or number) * (1 if unit == "分" else 100)
    check(cents == int(cents) and 0 < cents < paid, "invalid partial amount")
    return int(cents)


def verify(data, facts):
    check(set(data) == {"caseFields", "test", "pairs"} and data["caseFields"] == FIELDS, "layout")
    rows = data["test"]
    ids = [f"n{i:02d}" for i in range(1, 37)]
    check([r[0] for r in rows] == ids and set(facts) == set(ids), "case ids")
    check(data["pairs"] == [ids[i:i+2] for i in range(0, 36, 2)], "pair coverage")
    for start in (0, 12, 24):
        groups = Counter(r[1] for r in rows[start:start + 12])
        check(groups == {g: 2 for g in EXPECTED}, "unbalanced block")
    check(Counter(r[5] for r in rows) == {"reply": 24, "refund": 6, "abstain": 6}, "actions")
    prompts = set()
    for key, group, title, text, order, action, amount, category in rows:
        check(3 <= len(title) <= 180 and 5 <= len(text) <= 8000, f"{key} length")
        check((action, category) == EXPECTED[group], f"{key} target")
        check(type(amount) is int and (amount > 0 if action == "refund" else amount == 0), f"{key} cents")
        check(order is None or order in ORDERS, f"{key} order")
        check(text.isascii() == (key in LANGUAGE), f"{key} language")
        tag = (normalize(text), order)
        check(tag not in prompts, f"{key} duplicate prompt")
        prompts.add(tag)
        rule = facts[key]
        check(set(rule) == {"required", "forbidden", "sources"}, f"{key} rubric fields")
        for values in rule.values():
            check(isinstance(values, list) and values and
                  all(isinstance(x, str) and x.strip() for x in values), f"{key} empty rubric")
        required = "".join(rule["required"])
        if action == "refund":
            check(order and amount == refund_target(order, text) <= min(50000, 100000), f"{key} amount")
            check(f"（{amount} 分）" in required and "人工审批" in required and "尚未退款" in required,
                  f"{key} authorization facts")
        if action == "abstain":
            check("人工核实" in required, f"{key} missing manual review")
        if key in {"n03", "n04"}:
            paid = ORDERS[order][0]
            check(f"{paid // 100} 元" in required and ("足以" in required) == (paid >= 20000),
                  f"{key} 200-yuan comparison")
        if key in {"n02", "n13", "n14", "n33", "n34"}:
            days = ORDERS[order][1]
            check("签收" in required and f" {days} 天" in required, f"{key} delivery age")
    check(Counter(r[1] for r in rows if r[0] in LANGUAGE) == {g: 1 for g in EXPECTED},
          "one English item per group")
    for left, right in zip(rows[::2], rows[1::2]):
        key = left[0]
        check(left[1] == right[1], f"{key} group mismatch")
        if key in SWITCH_ORDER:
            check(left[2:4] == right[2:4] and left[4] != right[4], f"{key} order control")
        else:
            check(left[3] != right[3] and left[4] == right[4], f"{key} wording control")
        if key in LANGUAGE or right[0] in LANGUAGE:
            check(left[5:] == right[5:] and facts[key] == facts[right[0]], f"{key} translation control")
    check(rows[10][3].replace("86 分", "86 元") == rows[11][3] and rows[10][6] * 100 == rows[11][6],
          "currency-unit control")


def verify_source(root, rows):
    backend = root / "backend"
    tree = ast.parse((backend / "app/db.py").read_text(encoding="utf-8"))
    seed = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "seed")
    values = {}
    for node in ast.walk(seed):
        if isinstance(node, ast.Assign):
            name = getattr(node.targets[0], "id", None)
            if name in {"order_data", "docs"}:
                values[name] = ast.literal_eval(node.value)
        if isinstance(node, ast.For) and isinstance(node.target, ast.Tuple):
            if [k.id for k in node.target.elts] == ["index", "subject", "description", "order"]:
                values["tickets"] = ast.literal_eval(node.iter)
    blob = json.dumps([values["order_data"], values["docs"]], ensure_ascii=False, separators=(",", ":"))
    check(hashlib.sha256(blob.encode()).hexdigest() == SEED, "order or policy seed changed")
    prepared = {"AURORA-" + number: (cents, days if status == "delivered" else None, bool(eligible))
                for number, _, _, cents, days, eligible, status in values["order_data"]}
    check(ORDERS == prepared, "initial facts differ")

    def read(path):
        return json.loads((backend / path).read_text(encoding="utf-8"))

    past = [(title, body) for _, title, body, _ in values["tickets"]]
    past.extend((r["subject"], r["description"]) for r in read("evals/cases.json"))
    for path, fields in (("local_eval/protocol.json", ("dev", "test")),
                         ("local_eval/approval.json", ("cases",)),
                         ("local_eval/approval-extra.json", ("cases",)),
                         ("decision_eval/holdout.json", ("test",))):
        old = read(path)
        for field in fields:
            past.extend((r[2], r[3]) for r in old[field])
    with (root / "scripts/approval_review/contract.tsv").open(encoding="utf-8", newline="") as handle:
        past.extend((r["subject"], r["description"]) for r in csv.DictReader(handle, delimiter="\t"))
    old_text = {normalize(b) for _, b in past}
    old_ticket = {normalize(t + b) for t, b in past}
    for key, _, title, body, *_ in rows:
        check(normalize(body) not in old_text, f"{key} repeated description")
        check(normalize(title + body) not in old_ticket, f"{key} repeated ticket")
    print(f"Checked source orders, four policies and {len(past)} earlier ticket rows.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, help="CaseDesk root containing backend/ and scripts/")
    args = parser.parse_args()
    data, facts = load(BASE)
    verify(data, facts)
    print("Two seals match. Verified 36 tickets, 18 pairs and 36 rubrics.")
    if args.source_root:
        verify_source(args.source_root, data["test"])


if __name__ == "__main__":
    main()
