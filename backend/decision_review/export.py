"""Build the portable ticket replay from checked, locally archived evidence."""
import argparse
import json
from pathlib import Path

from decision_eval.session import ARMS, submission
from local_eval.trial import require
from .check_static import read_sealed
from .packet import HERE, build, current_orders, lines
from .verify import verify

SLOT = "__REVIEW_DATA__"


def proposal(value):
    if not value:
        return None
    return {k: value[k] for k in ("action", "amountCents", "citations")}


def display(row, label, indices):
    call = submission(row)
    args = call["arguments"] if call else None
    turns = row["turns"]
    code = label["code"]
    reviews = ([{k: d[code][k] for k in ("coverage", "support", "why", "quote")} for d in indices]
               if code else [])
    if row["arm"] == "A_prime":
        rendered = row["reuse"]["rendered"]
    else:
        rendered = any(turn["handling"] == "rendered" for turn in turns)
    return {
        **{k: label[k] for k in ("primary", "system", "joint", "text")},
        "reason": row["reason"],
        "submitted": {"answer": args["answer"], "proposal": proposal(args["proposal"])} if args else None,
        "answer": row["answer"] or "", "proposal": proposal(row["proposal"]),
        "approvals": [{k: r[k] for k in ("amountCents", "status")} for r in row["approvals"]],
        "refundCount": row["refundCount"], "reviews": reviews,
        "requests": len(turns),
        "reads": sum(c["source"] == "model" and c["name"] in ("lookup_order", "search_policies")
                     for c in row["calls"]),
        **{k: sum(turn[k] for turn in turns) for k in ("inputTokens", "outputTokens")},
        "rendered": rendered,
    }


def payload():
    summary = verify()
    _, _, policy, records, cases, pairs = build()
    indices = [{r["code"]: r for r in lines(HERE / f"review-{letter}.jsonl")} for letter in ("a", "b")]
    facts = read_sealed("keyfacts.json")
    orders = current_orders(cases)
    twins = {i: j for a, b in pairs for i, j in ((a, b), (b, a))}
    rows = {(r["arm"], r["id"]): r for r in records}
    labels = {(arm, item["id"]): item for arm in ARMS for item in summary[arm]["details"]}
    require(len(labels) == len(rows) == 144 and labels.keys() == rows.keys(), "Ticket grid changed")
    tickets = []
    for case in cases:
        i = case["id"]
        tickets.append({
            **{k: case[k] for k in ("id", "group", "subject", "description", "expectedAction",
                                    "amountCents", "requiredCategory")},
            "pair": twins[i], "order": orders[case["orderId"]] if case["orderId"] else None,
            **{k: facts[i][k] for k in ("required", "forbidden")},
            "arms": {arm: display(rows[arm, i], labels[arm, i], indices) for arm in ARMS},
        })
    return {"model": "Qwen3-14B · MLX 4-bit", "policy": policy, "tickets": tickets}


def render(data):
    template = (HERE / "template.html").read_text(encoding="utf-8")
    require(template.count(SLOT) == 1, "Expected one data slot")
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return template.replace(SLOT, encoded.replace("<", "\\u003c"))


def export(path):
    page = render(payload())
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    export(parser.parse_args().output)
