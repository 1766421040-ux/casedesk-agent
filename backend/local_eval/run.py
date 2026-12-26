"""Reproduce the CaseDesk local evaluation. See README.md for the three modes."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import file_digest
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import app
from app.agent_tools import strict_json
from app.db import dumps

from .trial import execute, fingerprint, require


HERE = Path(__file__).resolve().parent
PUBLISHED = HERE / "evidence"
PROTOCOL = strict_json((HERE / "protocol.json").read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def sources():
    root = Path(app.__file__).resolve().parent
    return {**{f"app/{p.name}": digest(p) for p in sorted(root.glob("*.py"))},
            **{f"local_eval/{k}": digest(HERE / k)
               for k in ("protocol.json", "trial.py", "worker.py", "run.py")}}


def cases(split):
    if split == "approval":
        holdout = strict_json((HERE / "approval.json").read_bytes())
        keys, rows = holdout["fields"], holdout["cases"]
    else:
        keys, rows = PROTOCOL["caseFields"], PROTOCOL[split]
    result = [dict(zip(keys, row, strict=True)) for row in rows]
    require(len({c["id"] for c in result}) == len(rows), "Duplicate case")
    return result


def schedule(split):
    require(PROTOCOL["arms"] == ["direct", "tools", "demo"], "Invalid study arms")
    for i, case in enumerate(cases(split)):
        for arm in (("tools", "direct", "demo") if i % 2 else ("direct", "tools", "demo")):
            yield case, arm


def summarize(split, rows):
    expected = [(c["id"], arm) for c, arm in schedule(split)]
    require([(r["id"], r["arm"]) for r in rows] == expected, "Incomplete or reordered grid")
    info = {c["id"]: c for c in cases(split)}
    for case_id in info:
        paired = [r["turns"] for r in rows if r["id"] == case_id and r["arm"] != "demo"]
        require(all(paired) or not any(paired), f"Model called for one arm only: {case_id}")
        if all(paired):
            require(paired[0][0]["contextSha256"] == paired[1][0]["contextSha256"],
                    f"Initial business context differs: {case_id}")
    report = {}
    wins = {}
    for arm in PROTOCOL["arms"]:
        records = [r for r in rows if r["arm"] == arm]
        turns = [t for r in records for t in r["turns"]]
        metric = "systemMatch" if arm == "demo" else "modelMatch"
        wins[arm] = {r["id"] for r in records if r["score"][metric]}
        groups = {}
        for record in records:
            group = info[record["id"]]["group"]
            item = groups.setdefault(group, {"success": 0, "total": 0})
            item["success"] += record["score"][metric]
            item["total"] += 1
        report[arm] = {
            "metric": metric, "passed": len(wins[arm]), "total": len(records),
            "failed": sorted(set(info) - wins[arm]), "groups": groups,
            "systemMatch": sum(r["score"]["systemMatch"] for r in records),
            "acceptedModelProposals": sum(r["score"]["acceptedModelProposal"] for r in records),
            "termination": dict(Counter(r["reason"] for r in records)),
            "modelCalledCases": sum(bool(r["turns"]) for r in records),
            "rejectedToolCases": sum(any(c["status"] == "rejected" for c in r["calls"])
                                     for r in records),
            "extraReadCases": sum(any(c["source"] == "model" and c["name"] in
                                      ("search_policies", "lookup_order") for c in r["calls"])
                                  for r in records),
            "pending": sum(len(r["approvals"]) for r in records),
            "refundCount": sum(r["refundCount"] for r in records),
            "calls": len(turns),
            **{k: sum(t[k] for t in turns) for k in ("inputTokens", "outputTokens", "inferenceMs")},
        }
    report["toolsVsDirect"] = {"gained": sorted(wins["tools"] - wins["direct"]),
                               "lost": sorted(wins["direct"] - wins["tools"])}
    return report


def describe_model(directory):
    cfg = strict_json((directory / "config.json").read_bytes())
    require(cfg["model_type"] == "qwen3" and cfg["num_hidden_layers"] == 40
            and cfg["hidden_size"] == 5120 and cfg["quantization"] ==
            {"bits": 4, "group_size": 64, "mode": "affine"}, "Expected Qwen3 14B MLX affine 4-bit")
    paths = [directory / name for name in ("config.json", "tokenizer_config.json", "tokenizer.json",
                                           "chat_template.jinja", "generation_config.json")]
    paths += sorted(directory.glob("*.safetensors"))
    require(len(paths) > 5, "No local weights")
    return {p.name: digest(p) for p in paths}


@contextmanager
def worker(python, model):
    with tempfile.TemporaryDirectory(prefix="casedesk-worker-") as home:
        env = {"PATH": "/usr/bin:/bin", "HOME": home, "HF_HOME": home, "TMPDIR": home,
               "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "TOKENIZERS_PARALLELISM": "false",
               "TRANSFORMERS_OFFLINE": "1", "LANG": "en_US.UTF-8", "PYTHONUTF8": "1"}
        with subprocess.Popen([str(python.absolute()), "-B", "-u", str(HERE / "worker.py"), str(model)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              encoding="utf-8", env=env) as child:
            def infer(request):
                child.stdin.write(dumps(request) + "\n")
                child.stdin.flush()
                return strict_json(child.stdout.readline())
            try:
                yield strict_json(child.stdout.readline())["packages"], infer
            finally:
                child.stdin.close()
                if child.wait(timeout=60) != 0:
                    raise RuntimeError("MLX worker failed")


def generate(output, python, model):
    output.mkdir(parents=True, exist_ok=False)
    model = model.resolve(strict=True)
    manifest = {"kind": "synthetic-cases-local-model", "started": datetime.now(timezone.utc).isoformat(),
                "sourceSha256": sources(), "weightsAndTokenizer": describe_model(model),
                "backend": {k: version(k) for k in ("fastapi", "langgraph", "rank-bm25", "httpx", "pydantic")}}
    with worker(python, model) as (packages, infer):
        manifest["inference"] = packages
        save(output / "manifest.json", manifest)
        for split in ("dev", "test"):
            rows = []
            with (output / f"{split}.jsonl").open("x", encoding="utf-8") as stream:
                for case, arm in schedule(split):
                    row = execute(case, arm, PROTOCOL["generation"], infer)
                    rows.append(row)
                    print(dumps(row), file=stream, flush=True)
                    print(split, row["id"], arm, row["reason"], len(row["turns"]),
                          row["score"]["systemMatch"], flush=True)
            if split == "dev":
                require(any(r["score"]["acceptedModelProposal"] for r in rows),
                        "No valid dev proposals; stop before the test split")
    require(manifest["sourceSha256"] == sources(), "Code changed during generation")
    summary = inspect(output, replay=False)
    save(output / "summary.json", summary)


def replay_row(case, arm, row):
    turns = iter(row["turns"])

    def infer(request):
        turn = next(turns, None)
        require(turn is not None and turn["inputSha256"] == fingerprint(request),
                f"Unexpected input at {case['id']} / {arm}")
        return {k: v for k, v in turn.items() if k not in {"inputSha256", "contextSha256"}}

    actual = execute(case, arm, PROTOCOL["generation"], infer)
    require(next(turns, None) is None and fingerprint(actual) == fingerprint(row),
            f"Replay differs for {case['id']} / {arm}")


def inspect(folder, *, replay):
    manifest = strict_json((folder / "manifest.json").read_bytes())
    require(manifest.get("kind") == "synthetic-cases-local-model", "Expected a local MLX experiment")
    require(manifest["sourceSha256"] == sources(), "Release sources or protocol have changed")
    weights = manifest["weightsAndTokenizer"]
    require({"config.json", "tokenizer.json", "chat_template.jinja"} <= set(weights)
            and any(p.endswith(".safetensors") for p in weights)
            and all(len(bytes.fromhex(v)) == 32 for v in weights.values())
            and {"mlx", "mlx-lm", "transformers"} <= set(manifest["inference"]),
            "Missing weight or inference identity")
    result = {"manifestSha256": digest(folder / "manifest.json")}
    for split in ("dev", "test"):
        path = folder / f"{split}.jsonl"
        rows = [strict_json(line) for line in path.read_text(encoding="utf-8").splitlines()]
        result[split] = {"sha256": digest(path), **summarize(split, rows)}
        if replay:
            for (case, arm), row in zip(schedule(split), rows, strict=True):
                replay_row(case, arm, row)
    return result


def verify(folder=PUBLISHED, model=None):
    if model is not None:
        saved = strict_json((folder / "manifest.json").read_bytes())
        require(describe_model(model) == saved["weightsAndTokenizer"], "Local weight files differ")
    expected = strict_json((folder / "summary.json").read_bytes())
    require(fingerprint(inspect(folder, replay=True)) == fingerprint(expected),
            "Published summary does not match raw replay")
    print("Replayed both splits through the tool loop and SQLite; no new model calls.")


def rules():
    result = {"sourceSha256": sources(), "approvalSha256": digest(HERE / "approval.json")}
    for split in ("test", "approval"):
        rows = [execute(c, "demo", PROTOCOL["generation"], None) for c in cases(split)]
        result[split] = {"passed": sum(r["score"]["systemMatch"] for r in rows),
                         "total": len(rows), "records": rows}
    require(sources() == result["sourceSha256"], "Code changed during demo evaluation")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    gen = sub.add_parser("generate", help="Requires a local 4-bit MLX model and a separate MLX environment")
    gen.add_argument("--model", required=True, type=Path)
    gen.add_argument("--python", required=True, type=Path)
    gen.add_argument("--output", required=True, type=Path)
    check = sub.add_parser("verify", help="Offline replay from raw generation records")
    check.add_argument("--folder", type=Path, default=PUBLISHED)
    check.add_argument("--model", type=Path, help="Also compare local model file hashes (no inference)")
    demo = sub.add_parser("rules", help="Independent deterministic approval and demo regression")
    demo.add_argument("--output", type=Path, help="Write new records instead of checking the release")
    demo.add_argument("--reference", type=Path, default=PUBLISHED / "rules-current.json")
    args = parser.parse_args()
    if args.mode == "generate":
        generate(args.output, args.python, args.model)
    elif args.mode == "verify":
        verify(args.folder, args.model)
    else:
        result = rules()
        if args.output:
            save(args.output, result)
        else:
            require(fingerprint(result) == fingerprint(strict_json(args.reference.read_bytes())),
                    "Demo reference differs from fresh execution")
        print({k: result[k]["passed"] for k in ("test", "approval")})


if __name__ == "__main__":
    main()
