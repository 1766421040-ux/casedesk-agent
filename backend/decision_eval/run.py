"""Freeze, generate or replay the decision-interface experiment. All four arms share one fixed app."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from app.agent_tools import strict_json
from app.db import dumps
from local_eval.run import describe_model, digest, save, sources, worker
from local_eval.trial import fingerprint, require
from .score import schedule, score, summarize
from .session import PLAN, execute

HERE = Path(__file__).resolve().parent
EVIDENCE = HERE / "evidence"
LOCK = HERE / "lock.json"
DATA = HERE / "holdout.json"


def source_identity():
    files = ("adapter.py", "plan.json", "run.py", "score.py", "session.py")
    return {**sources(), "local_eval/prompts.py": digest(HERE.parent / "local_eval" / "prompts.py"),
            **{f"decision_eval/{name}": digest(HERE / name) for name in files}}


def frozen(lock):
    identity = strict_json(lock.read_bytes())
    require(identity["sourceSha256"] == source_identity(), "Application or protocol differs from code lock")
    return digest(lock)


def utc():
    return datetime.now(timezone.utc).isoformat()


def load_cases(path):
    data = strict_json(path.read_bytes())
    keys, grid = PLAN["fields"], PLAN["grid"]
    require(data["caseFields"] == keys, "Unexpected case format")
    rows = [dict(zip(keys, row, strict=True)) for row in data["test"]]
    ids = {row["id"] for row in rows}
    sizes = Counter(row["group"] for row in rows)
    require(len(ids) == len(rows) == grid["cases"] and len(sizes) == grid["groups"]
            and set(sizes.values()) == {grid["casesPerGroup"]}, "Unexpected group sizes")
    require(all(type(c["amountCents"]) is int and c["amountCents"] >= 0
                and c["expectedAction"] in {"reply", "refund", "abstain"} for c in rows), "Invalid target")
    pairs = data["pairs"]
    require(all(x in ids and y in ids and x != y for x, y in pairs), "Invalid pairs")
    require(Counter(k for pair in pairs for k in pair) == Counter(ids),
            "Every case must belong to exactly one pair")
    return rows, pairs


def ticket(case):
    return {k: case[k] for k in ("id", "subject", "description", "orderId")}


def generate(args):
    lock_hash = frozen(args.lock)
    dataset_hash = digest(args.cases)
    cases, pairs = load_cases(args.cases)
    args.output.mkdir(parents=True, exist_ok=False)
    model = args.model.resolve(strict=True)
    manifest = {"kind": "decision-interface-mlx", "started": utc(), "lockSha256": lock_hash,
                "casesSha256": dataset_hash, "weightsAndTokenizer": describe_model(model),
                "python": sys.version.split()[0],
                "backend": {k: version(k) for k in ("fastapi", "langgraph", "rank-bm25", "httpx", "pydantic")}}
    actual = []
    with worker(args.python, model) as (packages, infer):
        manifest["inference"] = packages
        save(args.output / "manifest.json", manifest)
        history = {}
        with (args.output / "records.jsonl").open("x", encoding="utf-8") as stream:
            for case, arm in schedule(cases):
                public = ticket(case)
                if arm == "A_prime":
                    row = execute(public, arm, recorded=history[case["id"]])
                else:
                    row = execute(public, arm, infer=infer if arm != "demo" else None)
                if arm == "A":
                    history[case["id"]] = dict(row)
                row["score"] = score(case, row)
                actual.append(row)
                print(dumps(row), file=stream, flush=True)
                print(row["id"], arm, row["reason"], len(row["turns"]), row["score"]["primary"], flush=True)
    require(frozen(args.lock) == lock_hash and digest(args.cases) == dataset_hash, "Protocol changed")
    save(args.output / "summary.json", summary(args.output, cases, pairs, actual))


def summary(folder, cases, pairs, records):
    return {"manifestSha256": digest(folder / "manifest.json"), "recordsSha256": digest(folder / "records.jsonl"),
            **summarize(cases, pairs, records)}


def check_prompts(python, model, examples):
    script = HERE.parent / "local_eval" / "prompts.py"
    with tempfile.TemporaryDirectory(prefix="decision-tokenizer-") as temp:
        subprocess.run([str(python.absolute()), "-B", str(script), str(model.resolve(strict=True))],
                       text=True, input=json.dumps(examples), check=True,
                       env={"HOME": temp, "TMPDIR": temp, "HF_HOME": temp, "HF_HUB_OFFLINE": "1",
                            "HF_HUB_DISABLE_TELEMETRY": "1", "TOKENIZERS_PARALLELISM": "false",
                            "PYTHONUTF8": "1", "PATH": "/usr/bin:/bin"})


def verify(args):
    folder = args.folder
    manifest = strict_json((folder / "manifest.json").read_bytes())
    require(manifest["kind"] == "decision-interface-mlx" and frozen(args.lock) == manifest["lockSha256"]
            and digest(args.cases) == manifest["casesSha256"], "Source or cases differ")
    require({"mlx", "mlx-lm", "transformers"} <= set(manifest["inference"])
            and {"config.json", "tokenizer.json", "chat_template.jinja"} <= set(manifest["weightsAndTokenizer"])
            and any(k.endswith(".safetensors") for k in manifest["weightsAndTokenizer"]), "Missing identity")
    if args.model:
        require(manifest["weightsAndTokenizer"] == describe_model(args.model), "Weight files differ")
    cases, pairs = load_cases(args.cases)
    records = [strict_json(line) for line in (folder / "records.jsonl").read_text(encoding="utf-8").splitlines()]
    expected = strict_json((folder / "summary.json").read_bytes())
    require(fingerprint(summary(folder, cases, pairs, records)) == fingerprint(expected), "Inconsistent summary")
    examples, history = [], {}

    def capture(inputs, response):
        examples.append({"where": f"{case['id']}/{arm}", "request": inputs, "sha256": response["promptSha256"],
                         "inputTokens": response["inputTokens"]})

    for (case, arm), row in zip(schedule(cases), records, strict=True):
        origin = history[case["id"]] if arm == "A_prime" else row
        actual = execute(ticket(case), arm, recorded=origin, observe=capture if args.python else None)
        actual["score"] = score(case, actual)
        require(fingerprint(actual) == fingerprint(row), f"Replay differs at {case['id']} / {arm}")
        if arm == "A":
            history[case["id"]] = actual
    if args.python:
        require(args.model is not None, "--python for tokenizer verification also requires --model")
        check_prompts(args.python, args.model, examples)
    print(f"Verified {len(records)} fresh application runs, including terminal-only replay. No inference.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze", help="Hash the current app and protocol without reading any tickets")
    freeze.add_argument("--output", type=Path, required=True)
    generate_cmd = commands.add_parser("generate", help="New local study, using an existing offline MLX model")
    check = commands.add_parser("verify", help="Replay stored model calls and all four business paths")
    for cmd in (generate_cmd, check):
        cmd.add_argument("--cases", type=Path, default=DATA)
        cmd.add_argument("--lock", type=Path, default=LOCK)
        cmd.add_argument("--model", type=Path, required=cmd is generate_cmd)
        cmd.add_argument("--python", type=Path, required=cmd is generate_cmd)
    generate_cmd.add_argument("--output", type=Path, required=True)
    check.add_argument("--folder", type=Path, default=EVIDENCE)
    args = parser.parse_args()
    if args.command == "freeze":
        save(args.output, {"created": utc(), "sourceSha256": source_identity()})
        print(digest(args.output))
    elif args.command == "generate":
        generate(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
