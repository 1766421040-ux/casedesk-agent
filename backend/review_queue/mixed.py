"""How many missed requests can eight extra reviews reveal?

Use the original service for all comparisons. A second reader is a triage aid,
never the source of authorization. The two output limits use identical prompts.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from fractions import Fraction
import argparse
from pathlib import Path
import random
import re

from app.agent_tools import strict_json
from app.db import dumps
from local_eval.run import PUBLISHED, describe_model, digest, save, worker
from local_eval.trial import fingerprint, require

from . import ballot, triage
from .binding import observations
from .capacity import at_budget, priority
from .experiment import DATA, PRICES, SPLITS, cases, seal
from .intent import prompt, read, recommendation, route
from .score import coverage, verify

HERE = DATA / "mixed"
BUDGETS = (4, 8, 16)


def load(path):
    return strict_json(path.read_bytes())


def identity():
    names = ("ballot.py", "capacity.py", "mixed.py", "triage.py", "binding.py", "data/apps.json",
             "data/votes.jsonl", "data/mixed/plan.md", "data/mixed/tickets.json", "data/mixed/opinions.json")
    return {"original": seal(), "files": {n: digest(DATA.parent / n) for n in names}}


def check():
    require(load(HERE / "lock.json")["inputs"] == identity(), "Mixed experiment changed")
    return digest(HERE / "lock.json")


def tickets():
    source, opinions = load(HERE / "tickets.json"), load(HERE / "opinions.json")
    result = []
    expected = [f"{p}{i:02d}" for p in "mnp" for i in range(1, 33)]
    require([t["id"] for t in source] == expected and set(opinions) == set(expected),
            "Missing or unordered messages")
    for t in source:
        k, amount, order = t["id"], t["cents"], t["order"]
        ceiling = PRICES[order]
        answers = opinions[k]
        require(type(amount) is int and 0 <= amount <= ceiling and t["subject"].strip() and t["body"].strip()
                and len(answers) == 2 and all(type(a["cents"]) is int and 0 <= a["cents"] <= ceiling
                and type(a["unsure"]) is bool for a in answers), "Invalid ticket or independent reading")
        result.append({"id": k, "subject": t["subject"], "order": order, "description": t["body"],
                       "amount": amount, "ceiling": ceiling,
                       "disputed": any(a["unsure"] or a["cents"] != amount for a in answers)})
    for prefix in "mnp":
        group = [r for r in result if r["id"][0] == prefix]
        require(sum(r["amount"] > 0 for r in group) == 6
                and Counter(r["order"] for r in group) == {"1001": 16, "1002": 16}, "Changed mix")
    return result


def batches():
    groups = {"mixed": tickets(), **{k: cases(k) for k in SPLITS}}
    rows = sum(groups.values(), [])
    require(len({r["id"] for r in rows}) == len({re.sub(r"\s+", "", r["description"].casefold())
                                               for r in rows}) == len(rows), "Repeated message or id")
    return groups


def schedule():
    items = [(r["id"], r["description"], limit) for name, rows in batches().items()
             for r in rows for limit in ((1, 4) if name == "mixed" else (1,))]
    random.Random(28109).shuffle(items)
    for i, (key, body, limit) in enumerate(items):
        for reverse in ((True, False) if i % 2 else (False, True)):
            req = ballot.question(body, reverse) if limit == 1 else prompt(body, reverse)[0]
            yield key, reverse, limit, req


def generate(output, python, model):
    lock = check()
    original = load(PUBLISHED / "manifest.json")
    model = model.resolve(strict=True)
    weights = describe_model(model)
    require(weights == original["weightsAndTokenizer"], "Model files differ")
    output.mkdir(parents=True, exist_ok=False)
    with worker(python, model) as (packages, infer):
        require(packages == original["inference"], "Unexpected package versions")
        save(output / "run.json", {"lock": lock, "started": datetime.now(timezone.utc).isoformat(),
                                   "packages": packages, "files": weights})
        with (output / "votes.jsonl").open("x", encoding="utf-8") as f:
            for n, (key, reverse, limit, req) in enumerate(schedule(), 1):
                print(dumps({"id": key, "reverse": reverse, "limit": limit, "request": fingerprint(req),
                             "response": infer(req)}), file=f, flush=True)
                if n % 32 == 0:
                    print(n, "prompts complete", flush=True)
    require(lock == check() and weights == describe_model(model), "Model or inputs changed")


def collect(folder):
    run = load(folder / "run.json")
    original = load(PUBLISHED / "manifest.json")
    require(run["lock"] == check() and run["files"] == original["weightsAndTokenizer"]
            and run["packages"] == original["inference"], "Mixed inference identity mismatch")
    verify()
    records = {}
    with (DATA / "votes.jsonl").open(encoding="utf-8") as f:
        for line in f:
            old = strict_json(line)
            records[old["id"], old["reverse"], 4] = old["response"]
    with (folder / "votes.jsonl").open(encoding="utf-8") as f:
        for line, (k, rev, limit, req) in zip(f, schedule(), strict=True):
            row = strict_json(line)
            require(row["id"] == k and row["reverse"] is rev and type(row["limit"]) is int
                    and row["limit"] == limit and row["request"] == fingerprint(req)
                    and (k, rev, limit) not in records, "Different question, limit or order")
            r = row["response"]
            terms = ("inputTokens", "outputTokens", "inferenceMs")
            require(set(r) == {"promptSha256", "raw", "finish", *terms}
                    and r["finish"] in ("stop", "length") and type(r["raw"]) is str
                    and re.fullmatch("[0-9a-f]{64}", r["promptSha256"])
                    and all(type(r[t]) is int and r[t] > 0 for t in terms) and r["outputTokens"] <= limit,
                    "Bad model receipt")
            records[k, rev, limit] = r
    return records


def evaluate(rows, receipts, records):
    """The ranking is complete before the reference is used to count errors."""
    proposed = {r["id"]: receipts[r["id"]][1] for r in rows}
    ranks, disagreements = {}, {}
    costs, formats, correct = Counter(), Counter(), Counter()
    for r in rows:
        key, text, ceiling = r["id"], r["description"], r["ceiling"]
        for rev in (False, True):
            a, b = (records[key, rev, limit] for limit in (1, 4))
            require(a["promptSha256"] == b["promptSha256"] and a["inputTokens"] == b["inputTokens"],
                    "The two readers received different prompts")
        if not proposed[key]:
            ranks.setdefault("rules", {})[key] = triage.rank(text)
        for limit, decode in ((4, read), (1, ballot.choice)):
            values = []
            for rev in (False, True):
                response = records[key, rev, limit]
                v = decode(text, rev, response)
                values.append(v)
                formats[str(limit)] += int(v is not None)
                for unit in ("inputTokens", "outputTokens"):
                    costs[f"{limit}/{unit}"] += response[unit]
            first, other = values
            correct[str(limit)] += int(recommendation(first, ceiling) == r["amount"])
            disagreements.setdefault(str(limit), {})[key] = route(proposed[key], first, other, ceiling)
            if not proposed[key]:
                for name, level in priority(text, ceiling, first, other).items():
                    policy = f"{name}-{limit}" if name in ("single", "double") else name
                    ranks.setdefault(policy, {})[key] = level
    missed = {r["id"] for r in rows if r["amount"] and not proposed[r["id"]]}
    pool = {k for k in proposed if not proposed[k]}
    review = {}
    for name, levels in ranks.items():
        require(set(levels) == pool, "Pending approval entered the review pool")
        n = Counter(levels.values())
        errors = Counter(levels[k] for k in missed)
        tiers = [[i, n[i], errors[i]] for i in sorted(n)]
        review[name] = {"tiers": tiers, "budget": {str(b): at_budget([t[1:] for t in tiers], b)
                                                    for b in BUDGETS}}
    return {"messages": len(rows), "unsubmitted": len(pool), "missed": sorted(missed),
            "directCorrect": dict(correct), "valid": dict(formats), "costs": dict(costs),
            "flags": {k: coverage(rows, proposed, v) for k, v in disagreements.items()}, "priority": review}


def report(folder=HERE, *, replay=False):
    records = collect(folder)
    apps = load(HERE / "apps.json")
    require(apps["lock"] == check() and set(apps["receipts"]) == {t["id"] for t in tickets()},
            "Unexpected service observations")
    if replay:
        require(observations(tickets(), "workbench") == apps["receipts"], "Different service output")
    old = load(DATA / "apps.json")["runs"]
    scores = {}
    for key, rows in batches().items():
        receipts = apps["receipts"] if key == "mixed" else old[key]["workbench"]["queue"]
        scores[key] = evaluate(rows, receipts, records)
        if key == "mixed":
            clean = [r for r in rows if not r["disputed"]]
            scores[key]["disputed"] = [r["id"] for r in rows if r["disputed"]]
            if len(rows) != len(clean):
                scores["agreed"] = evaluate(clean, receipts, records)
    return {"lock": check(), "service": digest(HERE / "apps.json"), "records": digest(folder / "votes.jsonl"),
            "splits": scores}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", action="store_true")
    p.add_argument("--new", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--model", type=Path)
    p.add_argument("--python", type=Path)
    args = p.parse_args()
    if args.output or args.model or args.python:
        if not all((args.output, args.model, args.python)) or args.new:
            p.error("New inference needs --output, --model and --python")
        generate(args.output, args.python, args.model)
    folder = args.new or args.output or HERE
    result = report(folder, replay=args.replay)
    if args.output:
        save(folder / "summary.json", result)
    elif not args.new:
        require(fingerprint(result) == fingerprint(load(HERE / "summary.json")), "Mixed results changed")
    for name, data in result["splits"].items():
        print(name, len(data["missed"]), "missed among", data["unsubmitted"], "unsubmitted")
        print("valid over", data["messages"] * 2, data["valid"], "direct correct", data["directCorrect"])
        for policy, scored in data["priority"].items():
            print(policy, *(f'{float(Fraction(*b["expected"])):.2f}' for b in scored["budget"].values()))


if __name__ == "__main__":
    main()
