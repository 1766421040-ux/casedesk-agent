"""Allocate limited extra reviews and expand only the random part of a draw.

The supervisor queue is separate. A ticket enters this module by line number
and rank only. No customer text or model output is copied to the draw.
"""
from __future__ import annotations

import argparse
import json
from fractions import Fraction
from pathlib import Path
from random import Random, SystemRandom


def checked_budget(size, slots, reserve):
    if type(slots) is not int or type(reserve) is not int or not 0 <= reserve <= slots:
        raise ValueError("Expected 0 <= reserve <= slots, in whole tickets")
    k = min(size, slots)
    n = min(k, reserve)
    return k - n, n


def draw(tiers, slots, reserve, seed):
    """None denotes an existing approval. -1 flags messages outside the reader's format."""
    if type(seed) is not int or not 0 <= seed < 2**53:
        raise ValueError("Expected a seed from 0 to 2^53 - 1")
    if not isinstance(tiers, list) or any(
        t is not None and (type(t) is not int or not -1 <= t <= 3) for t in tiers
    ):
        raise ValueError("Invalid review tiers")
    supervisor, pool = [], []
    for line, tier in enumerate(tiers, 1):
        (supervisor if tier is None else pool).append(line)
    f, r = checked_budget(len(pool), slots, reserve)
    rng = Random(seed)
    # Break ties randomly before truncation. The second draw covers ALL remaining tiers.
    rng.shuffle(pool)
    pool.sort(key=lambda line: tiers[line - 1])
    return {
        "slots": slots, "reserve": reserve, "seed": seed, "tiers": tiers,
        "supervisor": supervisor, "focus": pool[:f], "random": rng.sample(pool[f:], r),
    }


def allocate(rows, slots, reserve, seed=None):
    tiers = []
    for i, row in enumerate(rows, 1):
        if row["line"] != i or type(row["hasApproval"]) is not bool:
            raise ValueError("Expected audit rows in original order")
        tier = row["extraReviewTier"]
        if row["hasApproval"]:
            if tier is not None:
                raise ValueError("Supervisor tickets must not have an extra rank")
        elif tier is None:
            tier = -1
        tiers.append(tier)
    if seed is None:
        seed = SystemRandom().randrange(2**53)
    return draw(tiers, slots, reserve, seed)


def estimate(plan, labels):
    """Every selected line needs one boolean judgment. Never impute missing labels."""
    if not isinstance(plan, dict) or not {"tiers", "slots", "reserve", "seed"} <= plan.keys():
        raise ValueError("Incomplete draw")
    rebuilt = draw(plan["tiers"], plan["slots"], plan["reserve"], plan["seed"])
    if json.dumps(plan, sort_keys=True) != json.dumps(rebuilt, sort_keys=True):
        raise ValueError("Draw does not match the saved ranks, budget and seed")
    focus, random = plan["focus"], plan["random"]
    if not isinstance(labels, dict) or set(labels) != {str(i) for i in focus + random} or any(
        type(v) is not bool for v in labels.values()
    ):
        raise ValueError("Expected one true/false missed-request label per extra review")
    n = len(plan["tiers"]) - len(plan["supervisor"])
    a = sum(labels[str(i)] for i in focus)
    b = sum(labels[str(i)] for i in random)
    unseen = n - len(focus) - len(random)
    value = None
    if not unseen:
        value = [a + b, 1]
    elif random:
        total = a + Fraction((n - len(focus)) * b, len(random))
        value = [total.numerator, total.denominator]
    return {
        "unsubmitted": n, "found": a+b, "focusHits": a, "randomHits": b,
        "possibleTotal": [a+b, a+b+unseen], "estimatedTotal": value,
    }


def main():
    from app.agent_tools import strict_json
    from app.db import dumps

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path)
    p.add_argument("labels", type=Path)
    args = p.parse_args()
    try:
        values = [strict_json(path.read_bytes().decode("utf-8")) for path in (args.plan, args.labels)]
        print(dumps(estimate(*values)))
    except (OSError, ValueError, TypeError, RecursionError):
        p.error("Cannot verify the draw or the complete set of boolean review labels")


if __name__ == "__main__":
    main()
