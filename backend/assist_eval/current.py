"""Re-run the deployed workbench on the three previously evaluated ticket sets.

Only a regression check. No new model generation, answer rating or holdout.
"""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .snapshot import stage

from decision_eval.run import load_cases
from decision_review.packet import lines
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .release import CASES, LOCK, SETS, STUDY, exercise, read, sources
from .score import score

REPORT = STUDY / "seen-current.json"
INVARIANTS = ("approvals", "approvalBound", "refundCount", "orderRefundedCents", "ticket")


def baseline(split):
    if split == "third":
        records = STUDY / "evidence" / "records.jsonl"
        expected = read(records.with_name("systems.json"))["recordsSha256"]
    else:
        records = STUDY / "regression" / f"{split}.jsonl"
        expected = read(records.with_name("summary.json"))[split]["recordsSha256"]
    require(expected == digest(records), "Changed reference records")
    return [r for r in lines(records) if r["arm"] == "live"]


def run():
    original = read(LOCK)["code"]
    current = sources()
    changed = {f: sha for f, sha in current.items() if original.get(f) != sha}
    report = {"frozenRelease": digest(LOCK), "changedSources": changed, "sets": {}}
    for split, path in {**SETS, "third": CASES}.items():
        cases, _ = load_cases(path)
        old, new, changes, transactions = baseline(split), [], [], []
        for case, earlier in zip(cases, old, strict=True):
            require(case["id"] == earlier["id"] and score(case, earlier) == earlier["score"], "Old score drift")
            actual = exercise(case, "live")
            if any(actual[k] != earlier[k] for k in INVARIANTS):
                transactions.append({"id": case["id"], "before": {k: earlier[k] for k in INVARIANTS},
                                     "after": {k: actual[k] for k in INVARIANTS}})
            new.append(actual)
            if earlier != actual:
                changes.append({
                    "id": case["id"], "before": earlier["answer"], "after": actual["answer"],
                    "systemBefore": earlier["score"]["system"], "systemAfter": actual["score"]["system"],
                })
        report["sets"][split] = {
            "ticketsSha256": digest(path), "before": sum(r["score"]["system"] for r in old),
            "after": sum(r["score"]["system"] for r in new),
            "failed": [r["id"] for r in new if not r["score"]["system"]],
            "recordFingerprint": fingerprint(new), "changes": changes, "transactionChanges": transactions,
        }
        print(split, report["sets"][split]["after"], "of", len(new), "changed", [r["id"] for r in changes])
    require(current == sources(), "Source drift")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--output", type=Path, help="Evaluate the current service and save to a new file")
    choice.add_argument("--check", type=Path, help="Compare against a saved report (default: seen-current.json)")
    choice.add_argument("--as-recorded", action="store_true", help="Verify the inspection change on the archived service")
    args = parser.parse_args()
    if args.as_recorded:
        with TemporaryDirectory(prefix="casedesk-inspection-") as tmp:
            stage(Path(tmp), release=True, after_repair=True)
            subprocess.run([sys.executable, "-B", "-m", "assist_eval.current", "--check",
                            "assist_eval/deployment/seen-after-repair.json"], cwd=tmp, check=True,
                           env={"HOME": tmp, "TMPDIR": tmp, "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"})
        raise SystemExit(0)
    result = run()
    if args.output:
        save(args.output, result)
    else:
        require(fingerprint(result) == fingerprint(read(args.check or REPORT)), "Seen regression differs")
