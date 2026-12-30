"""Freeze, generate and replay the ticket-routing experiment."""
import argparse
from importlib.metadata import version
from pathlib import Path
import re
import sys
import unicodedata

from app.agent_tools import strict_json
from app.db import dumps
from decision_eval.run import (
    DATA, EVIDENCE as OLD, check_prompts, load_cases, source_identity, ticket, utc,
)
from decision_review.packet import lines
from local_eval.run import describe_model, digest, save, worker
from local_eval.trial import fingerprint, require
from .score import schedule, score, summarize
from .session import run

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LOCK = HERE / "lock.json"
EVIDENCE = HERE / "evidence"
FRESH = HERE / "cases" / "holdout.json"
SETS = {"development": DATA, "fresh": FRESH}


def code():
    files = [*sorted((ROOT / "assist").glob("*.py")), ROOT / "workbench" / "refund_request.py"]
    files.extend(HERE / name for name in ("__init__.py", "plan.json", "session.py", "score.py", "run.py", "review.py", "rubric.md"))
    files.extend(ROOT / "decision_review" / name for name in ("packet.py", "verify.py", "rubric.md"))
    return {**source_identity(), **{p.relative_to(ROOT).as_posix(): digest(p) for p in files}}


def live_files():
    # These supply extra tables and UI routes, not the choice function or
    # grader. Maintain their run-time identity separately for later inspection.
    files = [*sorted((ROOT / "workbench").glob("*.py")), ROOT / "relay" / "core.py"]
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in files}


def frozen(lock):
    require(strict_json(lock.read_bytes())["code"] == code(), "Code or grader differs from freeze")
    return digest(lock)


def identity():
    return {
        "development": digest(DATA), "fresh": digest(FRESH),
        "developmentResponses": digest(OLD / "records.jsonl"),
        "developmentFacts": digest(ROOT / "decision_review" / "keyfacts.json"),
        "freshFacts": digest(FRESH.with_name("keyfacts.json")),
    }


def check_disjoint():
    def messages(path):
        return {re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", r["description"]).casefold())
                for r in load_cases(path)[0]}
    require(not messages(DATA).intersection(messages(FRESH)), "Duplicated development question")


def collect(folder, split):
    cases, pairs = load_cases(SETS[split])
    path = folder / f"{split}.jsonl"
    rows = lines(path)
    report = {"recordsSha256": digest(path), "reusedB": split == "development", **summarize(cases, pairs, rows)}
    return cases, pairs, rows, report


def exercise(folder, split, infer=None, samples=None):
    historical = {row["id"]: row for row in lines(OLD / "records.jsonl") if row["arm"] == "B"}
    path = folder / f"{split}.jsonl"
    replay = infer is None
    cases, _ = load_cases(SETS[split])
    rows = lines(path) if replay else []
    by_case = {}
    if replay:
        require(len(rows) == len(list(schedule(cases))), "Incomplete schedule")
    for i, (case, arm) in enumerate(schedule(cases)):
        cid = case["id"]
        saved = rows[i] if replay else None
        reused = split == "development" and arm == "B"
        recorded = historical[cid] if reused else saved

        def capture(inputs, response):
            samples.append({"where": f"{cid}/{arm}", "request": inputs,
                            "sha256": response["promptSha256"], "inputTokens": response["inputTokens"]})

        result = run(ticket(case), arm, infer=None if reused else infer,
                     recorded=recorded, source=by_case.get(cid),
                     observe=capture if samples is not None else None)
        if reused:
            original = {k: v for k, v in recorded.items() if k != "score"}
            require(fingerprint(original) == fingerprint(result), f"Historical B drift: {cid}")
        result["score"] = score(case, result)
        if arm == "select":
            by_case[cid] = {k: result[k] for k in ("id", "arm", "topic", "validChoice")}
        if replay:
            require(fingerprint(result) == fingerprint(saved), f"Replay drift: {cid}/{arm}")
        else:
            with path.open("x" if i == 0 else "a", encoding="utf-8") as stream:
                print(dumps(result), file=stream)
        if (i + 1) % 6 == 0:
            print(split, cid, "complete", flush=True)
    return collect(folder, split)[-1]


def generate(args):
    check_disjoint()
    manifest = {
        "started": utc(), "frozenSha256": frozen(args.lock), "inputs": identity(),
        "weightsAndTokenizer": describe_model(args.model), "service": live_files(),
        "python": sys.version.split()[0],
        "backend": {name: version(name) for name in ("fastapi", "langgraph", "rank-bm25", "httpx", "pydantic")},
    }
    require(manifest["weightsAndTokenizer"] == strict_json((OLD / "manifest.json").read_bytes())["weightsAndTokenizer"],
            "Use the same model and tokenizer as the earlier B trial")
    args.output.mkdir(parents=True, exist_ok=False)
    with worker(args.python, args.model.resolve(strict=True)) as (packages, infer):
        manifest["inference"] = packages
        save(args.output / "manifest.json", manifest)
        reports = {split: exercise(args.output, split, infer) for split in SETS}
    require(manifest["frozenSha256"] == frozen(args.lock) and manifest["inputs"] == identity(),
            "Sources changed during generation")
    save(args.output / "systems.json", {"manifestSha256": digest(args.output / "manifest.json"), **reports})


def check(folder, lock):
    check_disjoint()
    manifest = strict_json((folder / "manifest.json").read_bytes())
    require(manifest["inputs"] == identity() and manifest["frozenSha256"] == frozen(lock), "Study inputs changed")
    require(manifest["weightsAndTokenizer"] == strict_json((OLD / "manifest.json").read_bytes())["weightsAndTokenizer"],
            "Model identity changed")
    if manifest["service"] != live_files():
        print("Auxiliary service files changed. Run verify to replay every application call.")
    report = {"manifestSha256": digest(folder / "manifest.json"),
              **{split: collect(folder, split)[-1] for split in SETS}}
    require(fingerprint(report) == fingerprint(strict_json((folder / "systems.json").read_bytes())),
            "System scores differ from archive")
    return manifest


def verify(args):
    manifest = check(args.folder, args.lock)
    samples = []
    for split in SETS:
        exercise(args.folder, split, samples=samples)
    if args.model:
        require(manifest["weightsAndTokenizer"] == describe_model(args.model), "Weights differ")
    if args.python:
        require(args.model is not None, "Tokenizer verification requires --model")
        check_prompts(args.python, args.model, samples)
    print(f"Verified the paired grids in fresh SQLite databases; {len(samples)} saved model calls. No inference.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("--output", type=Path, required=True)
    gen, replay = commands.add_parser("generate"), commands.add_parser("verify")
    for cmd in (gen, replay):
        cmd.add_argument("--lock", type=Path, default=LOCK)
        cmd.add_argument("--model", type=Path, required=cmd is gen)
        cmd.add_argument("--python", type=Path, required=cmd is gen)
    gen.add_argument("--output", type=Path, required=True)
    replay.add_argument("--folder", type=Path, default=EVIDENCE)
    args = parser.parse_args()
    if args.command == "freeze":
        save(args.output, {"created": utc(), "code": code()})
        print(digest(args.output))
    elif args.command == "generate":
        generate(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
