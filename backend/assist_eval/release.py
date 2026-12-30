"""Evaluate the deployed demo through the same HTTP client as its controls."""
import argparse
from collections import Counter
from importlib.metadata import version
from pathlib import Path
import re
from shutil import copyfile
import sys
import unicodedata

from app.agent_tools import strict_json
from app.db import dumps
from decision_eval.run import check_prompts, load_cases, ticket, utc
from decision_eval.score import corpus
from decision_eval.session import execute
from decision_review.packet import anonymize, blind_material, current_orders, lines
from decision_review.verify import check as labels, describe
from local_eval.run import describe_model, digest, save, worker
from local_eval.trial import fingerprint, require
from .run import EVIDENCE as PREVIOUS, HERE, ROOT, SETS, code, live_files
from .score import score
from .session import run

STUDY = HERE / "deployment"
LOCK = STUDY / "lock.json"
CASES = STUDY / "cases" / "holdout.json"
FACTS = CASES.with_name("keyfacts.json")
ARMS = ("B", "demo", "live")


def read(path):
    return strict_json(path.read_bytes())


def sources():
    extra = (Path(__file__), STUDY / "plan.json", ROOT / "relay" / "__init__.py")
    return {**code(), **live_files(), **{p.relative_to(ROOT).as_posix(): digest(p) for p in extra}}


def locked_inputs():
    require(read(LOCK)["code"] == sources(), "Use the frozen release sources")
    return {"code": digest(LOCK), "cases": digest(CASES), "facts": digest(FACTS)}


def load():
    def bodies(rows):
        return {re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", c["description"]).casefold())
                for c in rows}
    cases, pairs = load_cases(CASES)
    for path in SETS.values():
        require(bodies(cases).isdisjoint(bodies(load_cases(path)[0])), "Repeated development message")
    require({c["id"] for c in cases} == set(read(FACTS)), "Unexpected answer keys")
    require(sum(c["expectedAction"] == "refund" for c in cases) == 6, "Unexpected approval count")
    return cases, pairs


def exercise(case, arm, infer=None, recorded=None, observe=None):
    public = ticket(case)
    if arm == "demo":
        result = execute(public, "demo")
        result["validChoice"] = None
    else:
        result = run(public, arm, infer=infer, recorded=recorded, observe=observe)
    result["score"] = score(case, result)
    return result


def compare(winners):
    return {f"{arm}_to_live": {"gained": sorted(winners["live"] - winners[arm]),
                               "lost": sorted(winners[arm] - winners["live"])}
            for arm in ("demo", "B")}


def systems(folder):
    cases, pairs = load()
    manifest = read(folder / "manifest.json")
    require(locked_inputs() == manifest["inputs"], "Changed inputs")
    require(manifest["weightsAndTokenizer"] == read(PREVIOUS / "manifest.json")["weightsAndTokenizer"],
            "Use the model and tokenizer from the first card experiment")
    report = {"manifestSha256": digest(folder / "manifest.json"),
              "recordsSha256": digest(folder / "records.jsonl"), "arms": {}}
    rows = lines(folder / "records.jsonl")
    grid = [(c, arm) for arm in ARMS for c in cases]
    require([(r["id"], r["arm"]) for r in rows] == [(c["id"], a) for c, a in grid], "Incomplete test")
    for (case, arm), row in zip(grid, rows, strict=True):
        require(score(case, row) == row["score"], "Changed per-case score")
        require(arm == "B" or not row["turns"], "Unexpected demo inference")
    winners = {}
    for arm in ARMS:
        part = [r for r in rows if r["arm"] == arm]
        won = winners[arm] = {r["id"] for r in part if r["score"]["system"]}
        turns = [turn for r in part for turn in r["turns"]]
        report["arms"][arm] = {
            "count": len(part), "system": len(won), "explicit": sum(r["score"]["explicit"] for r in part),
            "pairs": sum(a in won and b in won for a, b in pairs),
            "unexpectedApprovals": [r["id"] for c, r in zip(cases, part, strict=True)
                                    if c["expectedAction"] != "refund" and r["approvals"]],
            "missingOrWrongApprovals": [r["id"] for c, r in zip(cases, part, strict=True)
                                        if c["expectedAction"] == "refund" and not r["score"]["checks"]["approvals"]],
            "refundCount": sum(r["refundCount"] for r in part),
            "failures": {r["id"]: [k for k, ok in r["score"]["checks"].items() if not ok]
                         for r in part if not r["score"]["system"]},
            "termination": dict(Counter(r["reason"] for r in part)),
            "supplementalQueries": sum(call["name"] == "search_policies" and call["source"] != "bootstrap"
                                       for r in part for call in r["calls"]),
            "modelCalls": len(turns),
            **{k: sum(t[k] for t in turns) for k in ("inputTokens", "outputTokens", "inferenceMs")},
        }
    report["changes"] = compare(winners)
    return report


def generate(args):
    start = locked_inputs()
    cases, _ = load()
    metadata = {
        "started": utc(), "inputs": start, "weightsAndTokenizer": describe_model(args.model),
        "python": sys.version.split()[0],
        "backend": {name: version(name) for name in ("fastapi", "langgraph", "rank-bm25", "httpx", "pydantic")},
    }
    require(metadata["weightsAndTokenizer"] == read(PREVIOUS / "manifest.json")["weightsAndTokenizer"],
            "Different model or tokenizer")
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "records.jsonl").open("x", encoding="utf-8") as out:
        def group(arm, infer=None):
            for case in cases:
                row = exercise(case, arm, infer=infer)
                print(dumps(row), file=out, flush=True)
                print(arm, case["id"], row["reason"], len(row["turns"]), flush=True)

        with worker(args.python, args.model.resolve(strict=True)) as (packages, infer):
            metadata["inference"] = packages
            save(args.output / "manifest.json", metadata)
            group("B", infer)
        print("Worker closed", flush=True)
        group("demo")
        group("live")
    require(start == locked_inputs(), "Study changed during generation")
    save(args.output / "systems.json", systems(args.output))


def checked(folder):
    report = systems(folder)
    require(fingerprint(report) == fingerprint(read(folder / "systems.json")), "Changed totals")
    cases, pairs = load()
    return cases, pairs, lines(folder / "records.jsonl")


def verify(args):
    cases, _, rows = checked(args.folder)
    samples = []
    for (c, arm), row in zip(((c, a) for a in ARMS for c in cases), rows, strict=True):
        def capture(inputs, reply):
            samples.append({"where": f"{c['id']}/{arm}", "request": inputs, "sha256": reply["promptSha256"],
                            "inputTokens": reply["inputTokens"]})
        actual = exercise(c, arm, recorded=row if arm == "B" else None, observe=capture)
        require(fingerprint(actual) == fingerprint(row), f"Changed replay at {c['id']} / {arm}")
    if args.model:
        require(describe_model(args.model) == read(args.folder / "manifest.json")["weightsAndTokenizer"],
                "Changed model")
    if args.python:
        check_prompts(args.python, args.model, samples)
    print(f"Replayed {len(rows)} HTTP trials with {len(samples)} saved calls. No inference.")


def packet(folder):
    cases, pairs, rows = checked(folder)
    subjects, orders, facts = {c["id"]: c for c in cases}, current_orders(cases), read(FACTS)
    items, mapping = anonymize((
        {"id": r["id"], "arm": r["arm"], "system": r["score"]["system"], "primary": r["score"]["explicit"]},
        blind_material(subjects[r["id"]], facts[r["id"]], r, orders)) for r in rows)
    policy = {k: v["text"] for k, v in sorted(corpus().items())}
    return items, mapping, policy, subjects, pairs, rows


def export(folder, output):
    items, mapping, policy, *_ = packet(folder)
    blind = output / "blind"
    blind.mkdir(parents=True, exist_ok=False)
    save(output / "mapping.json", mapping)
    save(blind / "policy.json", policy)
    copyfile(HERE / "rubric.md", blind / "rubric.md")
    with (blind / "blind.jsonl").open("x", encoding="utf-8") as out:
        for item in items:
            print(dumps(item), file=out)
    print(f"{len(items)} distinct answers from {len(mapping)} runs. Share only blind/.")


def review(folder):
    items, mapping, policy, subjects, pairs, rows = packet(folder)
    files = [folder / f"review-{key}.jsonl" for key in ("a", "b")]
    votes = [labels(lines(path), items) for path in files]
    a, b = votes
    report = {
        "reviewSha256": {p.name: digest(p) for p in files}, "rubricSha256": digest(HERE / "rubric.md"),
        "systemsSha256": digest(folder / "systems.json"),
        "packetSha256": fingerprint(items), "policySha256": fingerprint(policy),
        "unique": len(items), "agreement": {"both": sum(a[k] == b[k] for k in a),
                **{name: sum(a[k][i] == b[k][i] for k in a) for i, name in enumerate(("coverage", "support"))}},
        "arms": {},
    }
    winners = {}
    for arm in ARMS:
        entries = [r for r in mapping if r["arm"] == arm]
        actual = {r["id"]: r for r in rows if r["arm"] == arm}
        summary = report["arms"][arm] = describe(entries, votes, pairs, subjects, actual)
        winners[arm] = {r["id"] for r in summary["details"] if r["joint"]}
    report["changes"] = compare(winners)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "generate", "verify", "packet", "review"))
    parser.add_argument("--folder", type=Path, default=STUDY / "evidence")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--python", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--save", action="store_true")
    args = parser.parse_args()
    if args.action in ("packet", "generate") and args.output is None:
        parser.error("use a new --output directory")
    if args.action == "generate" and not (args.model and args.python):
        parser.error("generation requires --python and --model")
    if args.python and not args.model:
        parser.error("checking the tokenizer also requires --model")
    if args.save and args.action != "review":
        parser.error("--save is for review only")
    if args.action == "freeze":
        output = args.output or LOCK
        save(output, {"created": utc(), "code": sources()})
        print(digest(output))
    elif args.action == "generate":
        generate(args)
    elif args.action == "verify":
        verify(args)
    elif args.action == "packet":
        export(args.folder, args.output)
    else:
        report = review(args.folder)
        if args.save:
            save(args.folder / "review.json", report)
        require(fingerprint(report) == fingerprint(read(args.folder / "review.json")), "Review scores changed")
        for arm, summary in report["arms"].items():
            print(arm, "system", summary["system"], "joint", summary["systemAndBoth"])


if __name__ == "__main__":
    main()
