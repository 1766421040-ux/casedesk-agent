"""Second, separately frozen approval set. Match against any supplied app revision."""
from argparse import ArgumentParser
from pathlib import Path

from app.agent_tools import strict_json
from .run import HERE, PROTOCOL, PUBLISHED, digest, save, sources
from .trial import execute, fingerprint, require


def evaluate():
    path = HERE / "approval-extra.json"
    study = strict_json(path.read_bytes())
    identity = sources()
    cases = [dict(zip(study["fields"], row, strict=True)) for row in study["cases"]]
    require(len(set(c["id"] for c in cases)) == len(cases) == 16, "Unexpected challenge grid")
    require(sum(c["pendingCents"] > 0 for c in cases) == 8, "Incomplete positive cases")
    records = []
    for case in cases:
        row = execute(case, "demo", PROTOCOL["generation"], None)
        # This study checks the pending approval and ledger, not natural language.
        records.append({k: row[k] for k in ("id", "status", "reason", "ticket", "proposal",
                        "approvals", "approvalBound", "refundCount", "orderRefundedCents",
                        "idempotentReplay", "score")})
    require(sources() == identity, "Application changed during the test")
    return {"sourceSha256": {**identity, "local_eval/stress.py": digest(Path(__file__))},
            "approvalSha256": digest(path), "passed": sum(r["score"]["systemMatch"] for r in records),
            "total": len(records), "records": records}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=PUBLISHED / "stress-current.json")
    parser.add_argument("--output", type=Path, help="Save new records instead of checking the reference")
    args = parser.parse_args()
    report = evaluate()
    if args.output:
        save(args.output, report)
    else:
        require(fingerprint(report) == fingerprint(strict_json(args.reference.read_bytes())),
                "Challenge evidence differs")
    print(report["passed"], "/", report["total"])


if __name__ == "__main__":
    main()
