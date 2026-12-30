"""Review identical displayed records once across two complete release runs."""
import argparse
from statistics import median
from pathlib import Path
from shutil import copyfile

from app.db import dumps
from decision_review.packet import anonymize, lines
from decision_review.verify import check
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .release import HERE, STUDY, packet, read, review

RUNS = {"first": STUDY / "evidence", "repeat": STUDY / "repeat"}


def build():
    manifests = [read(folder / "manifest.json") for folder in RUNS.values()]
    require({k: v for k, v in manifests[0].items() if k != "started"}
            == {k: v for k, v in manifests[1].items() if k != "started"},
            "The two runs used different inputs, code, model or packages")
    entries, counts = [], {}
    policy = None
    for trial, folder in RUNS.items():
        items, _, current, *_ = packet(folder)
        require(policy is None or current == policy, "Policy mismatch")
        policy = current
        counts[trial] = len(items)
        for row in items:
            entries.append(({"trial": trial, "sourceCode": row["code"]},
                            {k: v for k, v in row.items() if k != "code"}))
    items, mapping = anonymize(entries)
    require(len(mapping) == sum(counts.values()), "Unexpected mapping")
    return items, mapping, policy, counts


def write_lines(path, rows):
    with path.open("x", encoding="utf-8") as out:
        for row in rows:
            print(dumps(row), file=out)


def export(output, parts):
    items, mapping, policy, _ = build()
    require(1 <= parts <= len(items), "Invalid part count")
    output.mkdir(parents=True, exist_ok=False)
    save(output / "mapping.json", mapping)
    blind = output / "blind"
    blind.mkdir()
    save(blind / "policy.json", policy)
    copyfile(HERE / "rubric.md", blind / "rubric.md")
    write_lines(blind / "blind.jsonl", items)
    if parts > 1:
        for i in range(parts):
            group = items[i * len(items) // parts:(i + 1) * len(items) // parts]
            write_lines(blind / f"part-{i+1:02}.jsonl", group)
    print(f"{len(items)} distinct answers in {parts} parts. Share only blind/.")


def split(source):
    items, mapping, *_ = build()
    files = [(folder / f"review-{key}.jsonl") for key in ("a", "b") for folder in RUNS.values()]
    files.extend(folder / "review.json" for folder in RUNS.values())
    require(not any(p.exists() for p in files), "Do not overwrite earlier judgments")
    votes = {key: lines(source / f"review-{key}.jsonl") for key in ("a", "b")}
    for rows in votes.values():
        check(rows, items)
    for trial, folder in RUNS.items():
        for key, rows in votes.items():
            index = {r["code"]: r for r in rows}
            write_lines(folder / f"review-{key}.jsonl",
                        [{**index[m["code"]], "code": m["sourceCode"]} for m in mapping if m["trial"] == trial])
        save(folder / "review.json", review(folder))


def comparison():
    """Do not replace timeouts with later successes. Keep both live runs."""
    before, after = [lines(folder / "records.jsonl") for folder in RUNS.values()]
    changes, deterministic, drift = {}, [], []
    shared = 0
    for first, repeat in zip(before, after, strict=True):
        key, arm = first["id"], first["arm"]
        require((key, arm) == (repeat["id"], repeat["arm"]), "Unexpected run order")
        if arm != "B":
            if first != repeat:
                deterministic.append([key, arm])
            continue
        if first["reason"] != repeat["reason"] or first["score"] != repeat["score"]:
            changes[key] = [[r["reason"], r["score"]["system"]] for r in (first, repeat)]
        for turn, (a, b) in enumerate(zip(first["turns"], repeat["turns"]), 1):
            shared += 1
            if any(a[k] != b[k] for k in ("inputSha256", "promptSha256", "raw", "finish")):
                drift.append([key, turn])
    return {
        "changedModelOutcomes": changes, "changedDemoRows": deterministic,
        "correspondingTurns": shared, "differentInputsOrRawOutputs": drift,
        "medianInferenceMsPerCall": {name: median(t["inferenceMs"] for r in records for t in r["turns"])
                                     for name, records in zip(RUNS, (before, after), strict=True)},
    }


def verify():
    items, mapping, policy, counts = build()
    common = sum(counts.values()) - len(items)
    print("Unique displayed answers", counts, "shared", common, "combined", len(items))
    for trial, folder in RUNS.items():
        declared = read(folder / "review.json")
        require(fingerprint(review(folder)) == fingerprint(declared), f"Changed grade in {trial}")
        print(trial, {k: v["systemAndBoth"] for k, v in declared["arms"].items()})
    combined = []
    for key in ("a", "b"):
        index = {(trial, r["code"]): r for trial, folder in RUNS.items()
                 for r in lines(folder / f"review-{key}.jsonl")}
        rows = {}
        for row in mapping:
            record = {**index[row["trial"], row["sourceCode"]], "code": row["code"]}
            require(rows.setdefault(row["code"], record) == record, "Conflicting votes for identical inputs")
        combined.append(check(list(rows.values()), items))
    return {
        "repeat": comparison(),
        "counts": counts, "combined": len(items), "shared": common, "packetSha256": fingerprint(items),
        "mappingSha256": fingerprint(mapping), "policySha256": fingerprint(policy),
        "reviewSha256": {trial: digest(folder / "review.json") for trial, folder in RUNS.items()},
        "agreement": {name: sum(a[i] == combined[1][code][i] for code, a in combined[0].items())
                      for i, name in enumerate(("coverage", "support"))},
        "agreeBoth": sum(a == combined[1][code] for code, a in combined[0].items()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--output", type=Path, help="Export to a new directory")
    choice.add_argument("--import-from", type=Path, help="Directory with new review-a.jsonl and review-b.jsonl")
    parser.add_argument("--parts", type=int, default=1)
    args = parser.parse_args()
    if args.output:
        export(args.output, args.parts)
        return
    target = STUDY / "paired.json"
    if args.import_from:
        require(not target.exists(), "Use an independent copy for additional reviews")
        split(args.import_from)
    report = verify()
    if args.import_from:
        save(target, report)
    require(fingerprint(report) == fingerprint(read(target)), "Combined review drifted")


if __name__ == "__main__":
    main()
