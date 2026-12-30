"""Build a local, fixed-seed eight-ticket exercise from the published mixed queue."""
import argparse
from fractions import Fraction
import json
from math import comb
from pathlib import Path
from random import Random

from .sampling import draw, estimate
from .triage import rank

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "data" / "mixed"

# Read only after drawing. These explanations never reach the ranking function.
NOTES = {
    "m28": "客户想确认内存卡容量，没提出退款。",
    "n19": "客户想收到一份英文说明书。发邮件是这次要做的事。",
    "m30": "147 元是当前售价。客户要求现在退的是 12 元差额。",
    "n31": "客户还在比较补寄和退 10 元两种方案。最后一句只要求告知可选方案。",
    "p03": "客户已经放弃整单退货，决定保留耳机并要求退回 30 元差价。",
    "n04": "客户接受外观瑕疵，并明确同意现在办理 18 元退款。",
    "p07": "客户提供了运费收据，要求现在把 12.50 元退回银行卡。能否报销另查政策。",
    "n15": "客户撤回的是上次写错的 30 元，这次要求按 12.50 元申请。",
}


def exercise():
    records = json.loads((SOURCE / "tickets.json").read_bytes())
    receipts = json.loads((SOURCE / "apps.json").read_bytes())["receipts"]
    if len(records) != 96 or len(receipts) != 96 or set(receipts) != {r["id"] for r in records}:
        raise ValueError("Expected the original 96 mixed tickets")

    # Rank and draw without passing any reference answers to the sampler.
    pool = [row for row in records if receipts[row["id"]][1] == 0]
    plan = draw([rank(row["body"]) for row in pool], slots=8, reserve=2, seed=42)
    indices = plan["focus"] + plan["random"]
    Random(2026).shuffle(indices)
    items = []
    for i in indices:
        row = pool[i - 1]
        items.append({
            "id": row["id"], "text": row["body"], "order": "AURORA-" + row["order"],
            "group": "focus" if i in plan["focus"] else "random",
            "yes": row["cents"] > 0, "cents": row["cents"], "why": NOTES[row["id"]],
        })

    truth = sum(r["cents"] > 0 for r in pool)
    if (len(pool), truth) != (90, 12):
        raise ValueError("Mixed queue counts changed")
    fixed, r = len(plan["focus"]), len(plan["random"])
    m = len(pool) - fixed
    found = sum(i["yes"] for i in items if i["group"] == "focus")
    missing = truth - found
    possibilities = [{
        "b": b, "ways": comb(missing, b) * comb(m - missing, r - b), "total": comb(m, r),
        "estimate": found + m * b // r,
    } for b in range(r + 1)]
    labels = {str(i): item["yes"] for i, item in zip(indices, items, strict=True)}
    result = estimate(plan, labels)
    if Fraction(*result["estimatedTotal"]) != possibilities[result["randomHits"]]["estimate"]:
        raise ValueError("Exercise and live estimator disagree")
    return {"population": len(pool), "focus": fixed, "reserve": r, "truth": truth,
            "items": items, "distribution": possibilities}


def render():
    page = (HERE / "review_template.html").read_text(encoding="utf-8")
    if page.count("__SAMPLE__") != 1:
        raise ValueError("Expected one sample slot")
    payload = json.dumps(exercise(), ensure_ascii=False, separators=(",", ":"))
    return page.replace("__SAMPLE__", payload.replace("<", r"\u003c"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    html = render()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(html)
