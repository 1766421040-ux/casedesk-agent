"""Run the recommendation reader on an existing local model. Mutations are never enabled."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import random
import re
import unicodedata

from app.agent_tools import strict_json
from app.db import dumps
from local_eval.run import PUBLISHED, describe_model, digest, save, worker
from local_eval.trial import fingerprint, require
from .intent import prompt

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SPLITS = ("replay", "challenge")
PRICES = {"1001": 29900, "1002": 15900}


def source_digests():
    backend = ROOT.parent
    historical = ("local_eval/run.py", "local_eval/trial.py", "local_eval/worker.py",
                  "local_eval/evidence/manifest.json", "app/refund_request.py", "assist/amount.py",
                  "workbench/refund_request.py", "assist_eval/deployment/lock.json")
    files = [backend / name for name in historical]
    # Keep a reference to the independently sealed full service, plus the
    # concrete approval and handoff sources used by the live replay.
    files.extend(backend / name for name in ("app/db.py", "app/agent.py", "app/agent_tools.py",
        "app/main.py", "app/handoff.py", "workbench/__init__.py", "workbench/routes.py"))
    files += [ROOT / name for name in ("intent.py", "experiment.py", "score.py", "replay.py",
                                       "plan.md", "rubric.md", "data/opinions.json")]
    files.extend(DATA / (name + ".tsv") for name in SPLITS)
    return {p.relative_to(backend).as_posix(): digest(p) for p in files}


def seal():
    lock = ROOT / "lock.json"
    saved = strict_json(lock.read_bytes())
    require(saved["files"] == source_digests(), "Question set, method or protocol changed")
    return digest(lock)


def cases(split):
    require(split in SPLITS, "Unsupported split")
    rows = []
    with (DATA / (split + ".tsv")).open(encoding="utf-8", newline="") as f:
        source = csv.DictReader(f, delimiter="\t", strict=True)
        require(source.fieldnames == "pair category order subject without_request with_request mode cents".split(),
                "Unexpected paired data header")
        for pair in source:
            title, key, order = pair["subject"], pair["pair"], pair["order"]
            mode, amount = pair["mode"], int(pair["cents"])
            require(re.fullmatch("[a-z][0-9]{2}", key) and order in PRICES
                    and mode in ("request", "full", "exact") and 0 < amount <= PRICES[order]
                    and (amount < PRICES[order]) == (mode == "exact"), "Bad pair or amount")
            for suffix, col in (("a", "without_request"), ("b", "with_request")):
                active = suffix == "b"
                rows.append({"id": key+suffix, "subject": title, "description": pair[col],
                             "order": order, "ceiling": PRICES[order], "category": pair["category"],
                             "mode": mode if active else "none", "amount": amount if active else 0})
    require(len(rows) == len({r["id"] for r in rows}) == 96, "Unexpected case count")
    return rows


def inventory():
    combined = sum([cases(split) for split in SPLITS], [])
    normalized = {re.sub(r"\s+", "", unicodedata.normalize("NFKC", r["description"]).casefold())
                  for r in combined}
    require(len(normalized) == len({r["id"] for r in combined}) == len(combined), "Duplicate body")
    return combined


def schedule():
    """No sequence state, labels, titles or amounts from the order enter a model request."""
    rows = inventory()
    random.Random(20261230).shuffle(rows)
    for i, row in enumerate(rows):
        for reverse in ((False, True) if i % 2 == 0 else (True, False)):
            request, _ = prompt(row["description"], reverse)
            yield row["id"], reverse, request


def generate(output, python, model):
    manifest = strict_json((PUBLISHED / "manifest.json").read_bytes())
    lock = seal()
    weights = describe_model(model)
    require(weights == manifest["weightsAndTokenizer"], "Expected the published local model identity")
    output.mkdir(parents=True, exist_ok=False)
    with worker(python, model.resolve(strict=True)) as (packages, infer):
        require(packages == manifest["inference"], "Runtime versions differ")
        save(output / "run.json", {"started": datetime.now(timezone.utc).isoformat(),
                                  "lock": lock, "packages": packages, "files": weights})
        with (output / "votes.jsonl").open("x", encoding="utf-8") as f:
            for n, (key, reverse, req) in enumerate(schedule(), 1):
                record = {"id": key, "reverse": reverse, "request": fingerprint(req), "response": infer(req)}
                print(dumps(record), file=f, flush=True)
                if n % 24 == 0:
                    print(f"{n} prompts complete", flush=True)
    require(lock == seal() and weights == describe_model(model), "Inputs changed during generation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("output", "python", "model"):
        parser.add_argument("--" + key, type=Path, required=True)
    generate(**vars(parser.parse_args()))
