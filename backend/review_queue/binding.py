"""Replay a separate order/price/withdrawal check through the real demo API.

The decision is the presence and amount of a bound, pending approval.
The generated texts and two independent readings are never sent to an LLM
by this script. The reference is used only after observing the service.
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from app.agent_tools import strict_json
from app.db import dumps
from assist_eval.release import sources
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .experiment import DATA, PRICES, SPLITS, cases
from .replay import replay
from .score import counts

FOLDER = DATA / "binding"
REPORT = FOLDER / "results.json"
GROUPS = ("order", "price", "withdraw")


def read(path):
    return strict_json(path.read_bytes())


def binding():
    raw = read(FOLDER / "pairs.json")
    labels = read(FOLDER / "opinions.json")
    require(Counter(p["group"] for p in raw) == {k: 8 for k in GROUPS}, "Incomplete paired groups")
    require(Counter(p["lang"] for p in raw) == {"en": 8, "zh": 16}, "Unexpected languages")
    rows = []
    for pair in raw:
        a, b = pair["rows"]
        require((a["cents"] == 0) != (b["cents"] == 0), "Expected one authorized amount per pair")
        if pair["group"] == "order":
            require(a["order"] != b["order"] and a["body"] == b["body"], "Only the binding may change")
        for n, row in enumerate(pair["rows"], 1):
            key = pair["id"] + str(n)
            limit = PRICES[row["order"]]
            require(type(row["cents"]) is int and 0 <= row["cents"] <= limit
                    and row["body"].strip() and labels[key] == [row["cents"]]*2, "Different readings")
            rows.append({"id": key, "order": row["order"], "description": row["body"],
                         "subject": "Order support" if pair["lang"] == "en" else "订单售后",
                         "amount": row["cents"], "ceiling": limit, "group": pair["group"]})
    require(len({(r["order"], r["description"]) for r in rows}) == len(labels) == 48
            and set(labels) == {r["id"] for r in rows}, "Duplicates or missing items")
    return rows


def observations(rows, service):
    first = replay(rows, service, False)
    require(first == replay(rows[::-1], service, False), "Order-dependent service output")
    return first


def prior():
    """Rebuild the workbench used in the original queue experiment."""
    from .__main__ import restore

    with TemporaryDirectory(prefix="casedesk-binding-") as tmp:
        restore(Path(tmp))
        proc = subprocess.run(
            [sys.executable, "-B", "-s", "-E", "-m", "review_queue.binding", "--snapshot"],
            cwd=tmp, capture_output=True, check=True, timeout=120)
        return strict_json(proc.stdout)


def table(rows, observations):
    require(set(observations) == {r["id"] for r in rows}, "Incomplete replay")
    amounts = {k: v[1] for k, v in observations.items()}
    return {"overall": counts(rows, amounts),
            "groups": {g: counts([r for r in rows if r["group"] == g], amounts) for g in GROUPS},
            "misses": [r["id"] for r in rows if r["amount"] != amounts[r["id"]]],
            "receipts": observations}


def manifest():
    locked = read(DATA.parent / "lock.json")["files"]
    for name in ("score.py", "replay.py", "experiment.py", "data/challenge.tsv", "data/replay.tsv"):
        require(digest(DATA.parent / name) == locked["review_queue/" + name], "Original scorer changed")
    files = {p.name: digest(p) for p in (FOLDER / "pairs.json", FOLDER / "opinions.json",
                                        FOLDER / "rubric.md", Path(__file__))}
    return {"files": files, "service": fingerprint(sources()), "earlier": digest(DATA.parent / "lock.json"),
            "regression": digest(DATA / "apps.json")}


def run():
    before = manifest()
    rows = binding()
    readers = {"original": observations(rows, "original"), "prior": prior(),
               "current": observations(rows, "workbench")}
    tests = {name: table(rows, receipts) for name, receipts in readers.items()}
    previous = read(DATA / "apps.json")["runs"]
    regression = {}
    for split in SPLITS:
        known = cases(split)
        old = previous[split]["workbench"]["queue"]
        actual = observations(known, "workbench")
        regression[split] = {
            "before": counts(known, {k: a[1] for k, a in old.items()}),
            "after": counts(known, {k: a[1] for k, a in actual.items()}),
            "changes": {k: [old[k], actual[k]] for k in actual if old[k] != actual[k]},
        }
    require(manifest() == before, "Changed code or input during replay")
    return {"inputs": before, "binding": tests, "seen": regression}


def verify():
    report = read(REPORT)
    require(report["inputs"] == manifest(), "Published service or bindings differ")
    rows = binding()
    require(set(report["binding"]) == {"original", "prior", "current"}, "Missing service")
    for data in report["binding"].values():
        require(data == table(rows, data["receipts"]), "Aggregate mismatch")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--output", type=Path, help="Run again and save to a new path")
    modes.add_argument("--snapshot", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--replay", action="store_true", help="Compare a full ASGI run to the published one")
    args = p.parse_args()
    if args.snapshot:
        from .experiment import seal
        seal()
        print(dumps(observations(binding(), "workbench")))
        return
    if args.output:
        report = run()
        save(args.output, report)
    else:
        report = verify()
        if args.replay:
            require(fingerprint(report) == fingerprint(run()), "Service replay changed")
    for service, data in report["binding"].items():
        print(service, data["overall"], {g: row["pairs"] for g, row in data["groups"].items()})
    for split, compare in report["seen"].items():
        print("known", split, compare["before"]["correct"], "to", compare["after"]["correct"])


if __name__ == "__main__":
    main()
