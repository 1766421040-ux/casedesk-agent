"""Prepare a blinded text review after all decision trials have completed."""
import argparse
from pathlib import Path
import random
import string
import tempfile

from app.db import Database, dumps, order_snapshot
from decision_eval.run import DATA, EVIDENCE, load_cases
from decision_eval.score import corpus, summarize
from local_eval.run import digest, save, strict_json
from local_eval.trial import fingerprint, require
from .check_static import read_sealed

HERE = Path(__file__).resolve().parent
SEED = 741306


def lines(path):
    return [strict_json(line) for line in path.read_text(encoding="utf-8").splitlines()]


def current_orders(cases):
    orders = {}
    with tempfile.TemporaryDirectory(prefix="review-order-") as home:
        db = Database(str(Path(home) / "seed.sqlite3"))
        db.initialize()
        with db.connect() as con:
            for order_id in sorted({c["orderId"] for c in cases if c["orderId"]}):
                snapshot = order_snapshot(con, "aurora", order_id)
                order = snapshot["order"]
                require(order is not None and order["refundedCents"] == 0, "Unexpected initial order")
                orders[order_id] = {k: order[k] for k in ("id", "product", "status", "deliveryDays",
                                                        "returnEligible", "amountCents", "refundedCents")}
                orders[order_id]["maxRefundCents"] = snapshot["max_refund"]
    return orders


def blind_material(case, facts, row, orders):
    answer = row["answer"]
    if not isinstance(answer, str) or not answer.strip():
        return None
    return {
        "subject": case["subject"], "description": case["description"],
        "order": orders[case["orderId"]] if case["orderId"] is not None else None,
        "approvals": row["approvals"], "refundCount": row["refundCount"],
        "orderRefundedCents": row["orderRefundedCents"],
        "required": facts["required"], "forbidden": facts["forbidden"], "answer": answer,
    }


def anonymize(entries):
    unique, positions = {}, []
    for origin, item in entries:
        key = dumps(item) if item is not None else None
        if key is not None:
            unique.setdefault(key, item)
        positions.append((origin, key))
    rng = random.Random(SEED)
    keys = list(unique)
    rng.shuffle(keys)
    codes = {k: "".join(rng.choices(string.ascii_uppercase, k=9)) for k in keys}
    require(len(set(codes.values())) == len(keys), "Anonymous code collision")
    return ([{"code": codes[k], **unique[k]} for k in keys],
            [{**origin, "code": codes.get(k)} for origin, k in positions])


def build():
    require(digest(HERE / "rubric.md") == "08138c2f52483457aad2c246e6e5180b250f0249388c0662f6e7b6f7282ec775",
            "Review rubric changed")
    read_sealed("holdout.json", DATA)
    facts = read_sealed("keyfacts.json")
    cases, pairs = load_cases(DATA)
    rows = lines(EVIDENCE / "records.jsonl")
    expected = strict_json((EVIDENCE / "summary.json").read_bytes())
    require(expected["recordsSha256"] == digest(EVIDENCE / "records.jsonl"), "Record file changed")
    fresh = summarize(cases, pairs, rows)
    require(all(fingerprint(expected[k]) == fingerprint(v) for k, v in fresh.items()), "Published score changed")
    subjects, orders = {case["id"]: case for case in cases}, current_orders(cases)
    packet, mapping = anonymize((
        {"id": r["id"], "arm": r["arm"], "system": r["score"]["system"], "primary": r["score"]["primary"]},
        blind_material(subjects[r["id"]], facts[r["id"]], r, orders)) for r in rows)
    policy = {k: v["text"] for k, v in sorted(corpus().items())}
    require(len(policy) == 5 and len(mapping) == 144, "Policy or arm count changed")
    return packet, mapping, policy, rows, cases, pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    packet, mapping, policy, *_ = build()
    output.mkdir(parents=True, exist_ok=False)
    save(output / "policy.json", policy)
    save(output / "mapping.json", mapping)
    with (output / "blind.jsonl").open("x", encoding="utf-8") as stream:
        for item in packet:
            print(dumps(item), file=stream)
    print(f"{len(packet)} different entries. Send only rubric.md, policy.json and blind.jsonl to reviewers.")


if __name__ == "__main__":
    main()
