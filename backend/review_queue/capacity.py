"""Expected overlooked requests located with a fixed number of extra reviews.

Only previously unsubmitted requests enter this exercise. Supervisors still
see every pending approval. Rank functions do not receive reference labels.
"""
from __future__ import annotations

from collections import Counter
from fractions import Fraction
import argparse
from pathlib import Path

from app.agent_tools import strict_json
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .experiment import DATA, cases, SPLITS
from .intent import candidates, recommendation

BUDGETS = (8, 16, 24, 32)
POLICIES = ("random", "price", "single", "double")
HERE = Path(__file__).resolve().parent


def priority(message, ceiling, first, second):
    """Lower is earlier. No arbitrary tie-break by queue order, text or ID."""
    votes = [recommendation(tuple(x) if x else None, ceiling) for x in (first, second)]
    a = votes[0]
    positive = sum(bool(v) for v in votes)
    return {"random": 0,
            "price": 0 if candidates(message) else 1,
            "single": 0 if a else 1 if a is None else 2,
            "double": 2 - positive if positive else 2 if None in votes else 3}


def at_budget(groups, budget):
    """Exact expectation under uniform sampling without replacement within each tier."""
    if type(budget) is not int or budget < 0:
        raise ValueError("Expected a nonnegative count of reviews")
    expected, low, high, checked = Fraction(), 0, 0, 0
    for total, errors in groups:
        if not (type(total) is type(errors) is int and 0 <= errors <= total):
            raise ValueError("Expected [tier size, errors in tier]")
        if not total:
            continue
        take = min(total, budget - checked)
        checked += take
        expected += Fraction(take * errors, total)
        low += max(0, take + errors - total)
        high += min(take, errors)
    return {"checked": checked, "expected": [expected.numerator, expected.denominator],
            "min": low, "max": high}


def compare(rows, receipts, votes):
    groups = {k: Counter() for k in POLICIES}
    errors = {k: Counter() for k in POLICIES}
    for row in rows:
        key = row["id"]
        if receipts[key][1]:
            continue
        pair = votes[key]
        ranks = priority(row["description"], row["ceiling"], pair["first"], pair["second"])
        for method, rank in ranks.items():
            groups[method][rank] += 1
            errors[method][rank] += int(row["amount"] > 0)
    report = {}
    for name, totals in groups.items():
        tiers = [[n, totals[n], errors[name][n]] for n in sorted(totals)]
        available = [t[1:] for t in tiers]
        report[name] = {"tiers": tiers, "budget": {
            str(b): at_budget(available, b) for b in BUDGETS}}
    return report


def results():
    # The compact vote table is regenerated against every original request by
    # "python -m review_queue score". This extra analysis binds to its bytes.
    apps = strict_json((DATA / "apps.json").read_bytes())
    table = strict_json((DATA / "summary.json").read_bytes())
    require(table["prompts"] == digest(DATA / "votes.jsonl") and table["apps"] == digest(DATA / "apps.json"),
            "Unmatched model or service records")
    return {"table": digest(DATA / "summary.json"), "plan": digest(HERE / "capacity.md"),
            "policies": digest(Path(__file__)),
            "splits": {s: compare(cases(s), apps["runs"][s]["workbench"]["queue"],
                                  table["splits"][s]["decisions"]) for s in SPLITS}}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    report = results()
    if args.output:
        save(args.output, report)
    else:
        require(fingerprint(report) == fingerprint(strict_json((DATA / "capacity.json").read_bytes())),
                "Audit budget results changed")
    for name, policies in report["splits"].items():
        print(name, "extra checks", BUDGETS)
        for method, info in policies.items():
            values = [Fraction(*r["expected"]) for r in info["budget"].values()]
            print(method, " ".join(f"{float(v):.2f}" for v in values), "tiers", info["tiers"])
