"""Score approvals independently from the read-only recommendations."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import re

from app.agent_tools import strict_json
from app.db import dumps
from local_eval.run import PUBLISHED, digest
from local_eval.trial import fingerprint, require
from .experiment import DATA, SPLITS, cases, schedule, seal
from .intent import read, recommendation, route


def votes(folder):
    run = strict_json((folder / "run.json").read_bytes())
    existing = strict_json((PUBLISHED / "manifest.json").read_bytes())
    require(run["lock"] == seal() and run["packages"] == existing["inference"]
            and run["files"] == existing["weightsAndTokenizer"], "Generation environment mismatch")
    answers, costs = {}, {}
    with (folder / "votes.jsonl").open(encoding="utf-8") as f:
        for line, (key, reverse, request) in zip(f, schedule(), strict=True):
            row = strict_json(line)
            require(set(row) == {"id", "reverse", "request", "response"}
                    and row["id"] == key and row["reverse"] is reverse and row["request"] == fingerprint(request),
                    "Unexpected model input or order")
            result = row["response"]
            fields = ("inputTokens", "outputTokens", "inferenceMs")
            require(set(result) == {"raw", "promptSha256", "finish", *fields}
                    and result["finish"] in {"stop", "length"} and type(result["raw"]) is str
                    and re.fullmatch("[0-9a-f]{64}", result["promptSha256"])
                    and all(type(result[k]) is int and result[k] > 0 for k in fields)
                    and result["outputTokens"] <= 4, "Invalid completion")
            body = strict_json(request["messages"][1]["content"].split("\n", 1)[0])["message"]
            answers[key, reverse] = read(body, reverse, result)
            costs[key, reverse] = Counter(calls=1, **{f: result[f] for f in fields})
    return answers, costs


def service_counts(rows, observations):
    ids = {r["id"] for r in rows}
    require(set(observations) == {"queue", "neutral"}, "Title conditions missing")
    for view in observations.values():
        require(set(view) == ids, "Incomplete app coverage")
        for r in rows:
            action, cents, mode = view[r["id"]]
            require(type(cents) is int and 0 <= cents <= r["ceiling"]
                    and action in ({"refund"} if cents else {"reply", "abstain"})
                    and (mode is None or isinstance(mode, str)), "Malformed app receipt")
    a, b = observations["queue"], observations["neutral"]
    return {"queue": counts(rows, {k: v[1] for k, v in a.items()}),
            "neutral": counts(rows, {k: v[1] for k, v in b.items()}),
            "titleChanges": sorted(k for k in ids if a[k][1] != b[k][1])}


def counts(rows, proposals):
    correct, errors = set(), Counter(unexpected=0, missed=0, wrongAmount=0, invalid=0)
    for row in rows:
        k, target = row["id"], row["amount"]
        value = proposals[k]
        if value == target:
            correct.add(k)
        elif value is None:
            errors["invalid"] += 1
        elif not target:
            errors["unexpected"] += 1
        elif value == 0:
            errors["missed"] += 1
        else:
            errors["wrongAmount"] += 1
    pairs = sum(a["id"] in correct and b["id"] in correct
                for a, b in zip(rows[::2], rows[1::2], strict=True))
    return {"correct": len(correct), "pairs": pairs, **errors}


def coverage(rows, proposed, reasons):
    """Count errors captured and missed. A flag is never credited as a correction."""
    needs = {x["id"] for x in rows if x["amount"] != proposed[x["id"]]}
    flagged = {k for k, reason in reasons.items() if reason != "same_amount"}
    return {"check": len(flagged), "errors": len(needs), "caught": len(flagged & needs),
            "unnecessary": len(flagged - needs), "missed": len(needs - flagged),
            "missedIds": sorted(needs - flagged), "reasons": dict(Counter(reasons.values()))}


def split_report(split, apps, answers, costs, reviews):
    rows = cases(split)
    ids = [r["id"] for r in rows]
    require(set(apps) == {"original", "workbench"}, "Expected both application versions")
    app = {k: service_counts(rows, v) for k, v in apps.items()}
    current = {k: apps["workbench"]["queue"][k][1] for k in ids}
    old = {k: apps["original"]["queue"][k][1] for k in ids}
    prompts, single, both, always = {}, {}, {}, {}
    a, b, same, fixed, lost = {}, {}, {}, [], []
    unstable, mode_correct, total = [], 0, Counter()
    for r in rows:
        k, ceiling = r["id"], r["ceiling"]
        label = r["amount"] if r["mode"] == "exact" else r["mode"]
        require(reviews[k] == [label, label], "Different blind readings in the fixed data")
        first, other = answers[k, False], answers[k, True]
        a[k], b[k] = recommendation(first, ceiling), recommendation(other, ceiling)
        same[k] = a[k] if first == other else None
        mode_correct += first == (r["mode"], r["amount"] if r["mode"] == "exact" else 0)
        if first != other:
            unstable.append(k)
        if old[k] != current[k]:
            if current[k] == r["amount"]:
                fixed.append(k)
            if old[k] == r["amount"]:
                lost.append(k)
        single[k] = route(current[k], first, first, ceiling)
        both[k] = route(current[k], first, other, ceiling)
        always[k] = "check_approval" if current[k] else "same_amount"
        prompts[k] = {"first": first, "second": other, "queue": both[k]}
        total.update(costs[k, False])
        total.update(costs[k, True])
    return {"app": app, "gained": fixed, "lost": lost,
            "recommendations": {"direct": counts(rows, a), "reverse": counts(rows, b),
                                "sameVote": counts(rows, same), "directModeCorrect": mode_correct,
                                "unstable": unstable},
            "review": {name: coverage(rows, current, reasons) for name, reasons in
                       (("pending", always), ("direct", single), ("both", both))},
            "cost": dict(total), "decisions": prompts}


def summary(folder=DATA):
    apps = strict_json((DATA / "apps.json").read_bytes())
    require(apps["lock"] == seal() and set(apps["runs"]) == set(SPLITS), "Wrong application run")
    readings = strict_json((DATA / "opinions.json").read_bytes())
    require(len(readings) == 192, "Expected two readings per ticket")
    answers, costs = votes(folder)
    return {"prompts": digest(folder / "votes.jsonl"), "apps": digest(DATA / "apps.json"),
            "splits": {s: split_report(s, apps["runs"][s], answers, costs, readings) for s in SPLITS}}


def verify():
    report = summary()
    require(fingerprint(report) == fingerprint(strict_json((DATA / "summary.json").read_bytes())),
            "Changed submissions, model votes or scores")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--new", type=Path, help="Score a fresh run in a separate folder")
    p.add_argument("--case", help="Inspect one synthetic message and both decisions")
    args = p.parse_args()
    scores = (summary(args.new) if args.new else verify())["splits"]
    if args.case:
        apps = strict_json((DATA / "apps.json").read_bytes())["runs"]
        for s in SPLITS:
            for row in cases(s):
                if row["id"] == args.case:
                    print(dumps({**row, "app": apps[s]["workbench"]["queue"][args.case],
                                 **scores[s]["decisions"][args.case]}))
                    return
        p.error("Unknown case")
    for name, item in scores.items():
        print(name)
        for entry, report in item["app"].items():
            print(entry, report["queue"], "title changes", len(report["titleChanges"]))
        print("first advice", item["recommendations"]["direct"])
        for policy, data in item["review"].items():
            print(f'{policy}: check {data["check"]}/96, locate {data["caught"]}/{data["errors"]} errors')


if __name__ == "__main__":
    main()
