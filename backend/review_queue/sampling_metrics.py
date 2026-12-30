"""Exact design averages for a fixed queue with known binary review labels.

The random sample is drawn AFTER fixing the prioritized subset. Average the
conditional variance over tie breaks at the last partially selected tier.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path

from .sampling import checked_budget


def metrics(groups, slots, reserve):
    """groups contains (population, missed requests) in priority order."""
    groups = list(groups)
    if not all(type(n) is type(t) is int and 0 <= t <= n for n, t in groups):
        raise ValueError("Expected [size, missed] for every tier")
    size = sum(n for n, _ in groups)
    truth = sum(t for _, t in groups)
    f, r = checked_budget(size, slots, reserve)
    need, expected_a, var_a = f, Fraction(0), Fraction(0)
    for n, t in groups:
        if not n or not need:
            continue
        take = min(n, need)
        p = Fraction(t, n)
        expected_a += take * p
        if take < n:
            var_a += take * p * (1 - p) * Fraction(n - take, n - 1)
        need -= take
    m = size - f
    residual = truth - expected_a
    found = expected_a + (r * residual / m if m else 0)
    bias = size * found / (f + r) - truth if f + r else None
    if r == m:
        variance = Fraction(0)
    elif r:
        # E[(T-A)(M-T+A)] = E[T-A] * (M-E[T-A]) - Var(A).
        variance = Fraction(m-r, r*(m-1)) * (residual*(m-residual) - var_a)
    else:
        variance = None
    return {"found": found, "naiveBias": bias, "variance": variance}


def main():
    folder = Path(__file__).parent / "data" / "mixed"
    study = json.loads((folder / "summary.json").read_bytes())["splits"]
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--split", default="mixed", choices=sorted(study))
    p.add_argument("--policy", default="rules", choices=sorted(study["mixed"]["priority"]))
    p.add_argument("--slots", type=int, default=8)
    args = p.parse_args()
    row = study[args.split]
    if not 1 <= args.slots <= row["unsubmitted"]:
        p.error("choose a positive budget up to the unsubmitted population")
    groups = [pair[1:] for pair in row["priority"][args.policy]["tiers"]]
    if sum(n for n, _ in groups) != row["unsubmitted"] or sum(t for _, t in groups) != len(row["missed"]):
        raise ValueError("Inconsistent archived queue")
    print(args.split, args.policy, "unsubmitted", row["unsubmitted"], "missed", len(row["missed"]))
    print("reserve   expected found   naive bias   weighted RMSE")
    for reserve in range(args.slots + 1):
        scores = metrics(groups, args.slots, reserve)
        var = scores["variance"]
        rmse = "n/a" if var is None else f"{math.sqrt(var):.2f}"
        print(f"{reserve:>7}   {float(scores['found']):14.2f}   {float(scores['naiveBias']):+10.2f}   {rmse:>13}")


if __name__ == "__main__":
    main()
