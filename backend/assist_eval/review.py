"""Export unlabeled evidence or join two reviews to the frozen system scores."""
import argparse
from collections import Counter
from pathlib import Path
from shutil import copyfile

from app.agent_tools import strict_json
from app.db import dumps
from decision_eval.score import corpus
from decision_review.packet import anonymize, blind_material, current_orders, lines
from decision_review.verify import check as labels, describe
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .run import EVIDENCE, HERE, LOCK, ROOT, SETS, check, collect
from .score import ARMS, compare


def packet(folder, lock):
    check(folder, lock)
    entries = []
    for split, source in SETS.items():
        cases, _, rows, _ = collect(folder, split)
        file = ROOT / "decision_review" / "keyfacts.json" if split == "development" else source.with_name("keyfacts.json")
        facts = strict_json(file.read_bytes())
        subjects = {c["id"]: c for c in cases}
        require(set(subjects) == set(facts), "Missing or unexpected grader facts")
        orders = current_orders(cases)
        for row in rows:
            key = row["id"]
            origin = {"id": key, "split": split, "arm": row["arm"], "system": row["score"]["system"],
                      "primary": row["score"]["explicit"]}
            entries.append((origin, blind_material(subjects[key], facts[key], row, orders)))
    items, mapping = anonymize(entries)
    policy = {k: v["text"] for k, v in sorted(corpus().items())}
    return items, mapping, policy


def export(folder, lock, output):
    items, mapping, policy = packet(folder, lock)
    output.mkdir(parents=True, exist_ok=False)
    save(output / "mapping.json", mapping)
    blind = output / "blind"
    blind.mkdir()
    save(blind / "policy.json", policy)
    copyfile(HERE / "rubric.md", blind / "rubric.md")
    with (blind / "blind.jsonl").open("x", encoding="utf-8") as stream:
        for item in items:
            print(dumps(item), file=stream)
    print(f"Only share the blind/ directory. {len(items)} distinct answers; {len(mapping)} original rows.")


def summarize(folder, lock):
    items, mapping, policy = packet(folder, lock)
    files = [folder / f"review-{key}.jsonl" for key in ("a", "b")]
    opinions = [labels(lines(path), items) for path in files]
    agreement = {name: sum(a[i] == opinions[1][code][i] for code, a in opinions[0].items())
                 for i, name in enumerate(("coverage", "support"))}
    agreement["both"] = sum(a == opinions[1][code] for code, a in opinions[0].items())
    report = {
        "reviewSha256": {p.name: digest(p) for p in files},
        "rubricSha256": digest(HERE / "rubric.md"), "systemsSha256": digest(folder / "systems.json"),
        "packetSha256": fingerprint(items), "policySha256": fingerprint(policy),
        "unique": len(items), "agreement": agreement,
        "jointVotes": dict(Counter(sum(review[code] == ("full", "grounded") for review in opinions)
                                   for code in opinions[0])),
    }
    for split in SETS:
        cases, pairs, rows, _ = collect(folder, split)
        subjects = {c["id"]: c for c in cases}
        arms, winners = {}, {}
        for arm in ARMS:
            entries = [r for r in mapping if r["arm"] == arm and r["split"] == split]
            actual = {r["id"]: r for r in rows if r["arm"] == arm}
            arms[arm] = describe(entries, opinions, pairs, subjects, actual)
            winners[arm] = {v["id"] for v in arms[arm]["details"] if v["joint"]}
        report[split] = {"arms": arms, "changes": compare(winners)}
    return report


def verify(folder=EVIDENCE, lock=LOCK):
    report = summarize(folder, lock)
    require(fingerprint(report) == fingerprint(strict_json((folder / "review.json").read_bytes())),
            "Review counts changed")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=EVIDENCE)
    parser.add_argument("--lock", type=Path, default=LOCK)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--packet", type=Path, help="Create a fresh blinded packet and private mapping.")
    actions.add_argument("--save", action="store_true", help="Create review.json from two new sets of labels.")
    args = parser.parse_args()
    if args.packet:
        export(args.folder, args.lock, args.packet)
        return
    if args.save:
        save(args.folder / "review.json", summarize(args.folder, args.lock))
    report = verify(args.folder, args.lock)
    print("Distinct answers", report["unique"], "Agreement", report["agreement"])
    for split in SETS:
        print(split, "system / joint / explicit and joint")
        for arm, row in report[split]["arms"].items():
            print(arm, row["system"], row["systemAndBoth"], row["primaryAndBoth"])


if __name__ == "__main__":
    main()
