"""Compare the old and new workbench on both already-inspected sets of 36 tickets."""
import argparse
from pathlib import Path

from app.db import dumps
from decision_eval.run import load_cases
from decision_review.packet import lines
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .release import LOCK, PREVIOUS, SETS, STUDY, exercise, read, sources
from .score import score


def summarize(folder):
    report = {"releaseLockSha256": digest(LOCK)}
    trial = read(PREVIOUS / "systems.json")
    for name, path in SETS.items():
        cases, pairs = load_cases(path)
        source = PREVIOUS / f"{name}.jsonl"
        latest = folder / f"{name}.jsonl"
        require(trial[name]["recordsSha256"] == digest(source), "Changed historical record")
        original = [r for r in lines(source) if r["arm"] == "live"]
        current = lines(latest)
        for batch in (original, current):
            for c, row in zip(cases, batch, strict=True):
                require(c["id"] == row["id"] and row["arm"] == "live" and not row["turns"]
                        and row["score"] == score(c, row), "Changed per-case scores or order")
        before, after = [{r["id"] for r in part if r["score"]["system"]} for part in (original, current)]
        report[name] = {
            "inputsSha256": digest(path), "firstSha256": digest(source), "recordsSha256": digest(latest),
            "before": len(before), "after": len(after), "pairsAfter": sum(x in after and y in after for x, y in pairs),
            "explicitAfter": sum(r["score"]["explicit"] for r in current),
            "refundCount": sum(r["refundCount"] for r in current),
            "gained": sorted(after - before), "lost": sorted(before - after),
            "bothFailed": sorted({c["id"] for c in cases} - before - after),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=STUDY / "regression")
    parser.add_argument("--output", type=Path, help="Capture a fresh run in this unused directory")
    parser.add_argument("--counts-only", action="store_true", help="Regrade the archived records without HTTP")
    args = parser.parse_args()
    folder = args.output or args.folder
    if args.output and args.counts_only:
        parser.error("choose capture or regrading, not both")
    if not args.counts_only:
        require(read(LOCK)["code"] == sources(), "Use the frozen release sources")
        if args.output:
            folder.mkdir(parents=True, exist_ok=False)
        for name, path in SETS.items():
            cases, _ = load_cases(path)
            rows = [exercise(c, "live") for c in cases]
            file = folder / f"{name}.jsonl"
            if args.output:
                with file.open("x", encoding="utf-8") as out:
                    for row in rows:
                        print(dumps(row), file=out)
            else:
                require(fingerprint(rows) == fingerprint(lines(file)), f"HTTP replay changed at {name}")
        require(read(LOCK)["code"] == sources(), "Source drift during replay")
    result = summarize(folder)
    summary = folder / "summary.json"
    if args.output:
        save(summary, result)
    require(fingerprint(result) == fingerprint(read(summary)), "Regression totals changed")
    for name in SETS:
        row = result[name]
        print("Seen only:", name, row["before"], "->", row["after"], "of 36. Lost", row["lost"])


if __name__ == "__main__":
    main()
