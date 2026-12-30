"""Export the review budget comparison from stored, labelled queues."""
import argparse
from fractions import Fraction
import json
import math
from pathlib import Path

from .sampling_metrics import metrics

HERE = Path(__file__).parent
POLICIES = ("double-1", "single-1", "double-4", "single-4", "rules", "price", "random")


def display(groups, slots, reserve):
    v = metrics(groups, slots, reserve)
    variance = v["variance"]
    return [
        f"{float(v['found']):.2f}",
        f"{float(v['naiveBias']):+.2f}" if v["naiveBias"] else "0.00",
        f"{math.sqrt(variance):.2f}" if variance is not None else "—",
    ]


def panel(row):
    n, total = row["unsubmitted"], len(row["missed"])
    policies = {}
    for name in POLICIES:
        score = row["priority"][name]
        tiers = score["tiers"]
        groups = [(size, missed) for _, size, missed in tiers]
        if (n < 16 or sum(a for a, _ in groups) != n or sum(b for _, b in groups) != total
                or [t[0] for t in tiers] != sorted({t[0] for t in tiers})):
            raise ValueError("Inconsistent queue tiers")
        for k, archived in score["budget"].items():
            if metrics(groups, int(k), 0)["found"] != Fraction(*archived["expected"]):
                raise ValueError("Inconsistent priority results")
        policies[name] = {
            "tiers": tiers,
            "results": {k: [display(groups, k, r) for r in range(k+1)] for k in range(1, 17)},
        }
    return {"messages": row["messages"], "pool": n, "missed": total,
            "valid": row["valid"], "flags": row["flags"], "policies": policies}


def render():
    study = json.loads((HERE / "data/mixed/summary.json").read_bytes())["splits"]
    data = {key: panel(study[key]) for key in ("mixed", "replay", "challenge")}
    template = (HERE / "selection_template.html").read_text(encoding="utf-8")
    if template.count("__QUEUES__") != 1:
        raise ValueError("Missing or duplicate data slot")
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return template.replace("__QUEUES__", payload.replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    page = render()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as out:
        out.write(page)


if __name__ == "__main__":
    main()
