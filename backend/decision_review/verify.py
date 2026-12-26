"""Verify two text reviews and join them to decision evidence without changing its scores."""
import argparse
from collections import Counter
from pathlib import Path

from decision_eval.run import DATA, EVIDENCE
from decision_eval.session import ARMS
from local_eval.run import digest, save, strict_json
from local_eval.trial import fingerprint, require
from .packet import HERE, SEED, build, lines

COVERAGE = ("full", "partial", "none")
SUPPORT = ("grounded", "extra", "contradicted", "unclear")


def check(rows, packet):
    by_code = {item["code"]: item["answer"] for item in packet}
    require(len(by_code) == len(packet) > 0, "Empty or repeated packet")
    out = {}
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"code", "coverage", "support", "quote", "why"}
                and all(type(x) is str and x.strip() for x in row.values()), "Invalid review schema")
        code = row["code"]
        require(code in by_code and code not in out, "Unknown or duplicate anonymous code")
        require(row["coverage"] in COVERAGE and row["support"] in SUPPORT, "Invalid label")
        require(len(row["quote"]) <= 72 and row["quote"] in by_code[code], f"Quote not verbatim: {code}")
        out[code] = (row["coverage"], row["support"])
    require(set(out) == set(by_code), "Missing reviewed text")
    return out


def classify(item, reviews):
    code = item["code"]
    if code is None:
        return "missing"
    votes = sum(review[code] == ("full", "grounded") for review in reviews)
    return ("neither", "one", "both")[votes]


def describe(entries, reviews, pairs, subjects, actual):
    results = []
    for item in entries:
        ident = item["id"]
        state = classify(item, reviews)
        results.append({
            "id": ident, "code": item["code"], "text": state, "system": item["system"],
            "primary": item["primary"], "joint": item["system"] and state == "both",
        })
    require(len(results) == len(subjects) and {r["id"] for r in results} == set(subjects), "Incomplete arm")
    tally = Counter(r["text"] for r in results)
    need = [i for i in subjects if subjects[i]["expectedAction"] == "refund"]
    other = [i for i in subjects if i not in need]
    require(len(need) == 6 and len(other) == 30, "Approval denominator changed")
    joint = {r["id"] for r in results if r["joint"]}
    return {
        "total": len(results),
        "text": {label: tally[label] for label in ("both", "one", "neither", "missing")},
        "system": sum(r["system"] for r in results),
        "systemAndBoth": len(joint),
        "primaryAndBoth": sum(r["primary"] and r["text"] == "both" for r in results),
        "bothInPair": sum(a in joint and b in joint for a, b in pairs),
        "byGroup": {group: sum(subjects[i]["group"] == group for i in joint)
                    for group in sorted({c["group"] for c in subjects.values()})},
        "missedOrWrongApproval": [i for i in need if not actual[i]["score"]["checks"]["approvals"]],
        "unexpectedApproval": [i for i in other if actual[i]["approvals"]],
        "systemPassButNoConsensus": [r["id"] for r in results if r["system"] and not r["joint"]],
        "details": results,
    }


def calculate():
    packet, mapping, policy, rows, cases, pairs = build()
    subjects = {c["id"]: c for c in cases}
    paths = [HERE / f"review-{name}.jsonl" for name in ("a", "b")]
    reviews = [check(lines(path), packet) for path in paths]
    codes = [item["code"] for item in packet]
    agreement = {
        label: sum(reviews[0][k][index] == reviews[1][k][index] for k in codes)
        for index, label in enumerate(("coverage", "support"))}
    agreement["bothLabels"] = sum(reviews[0][k] == reviews[1][k] for k in codes)
    report = {
        "files": {path.name: digest(path) for path in
                  (DATA, HERE / "keyfacts.json", HERE / "rubric.md", EVIDENCE / "records.jsonl", *paths)},
        "seed": SEED, "packetFingerprint": fingerprint(packet), "policyFingerprint": fingerprint(policy),
        "unique": len(codes), "agreement": agreement,
        "uniqueVotes": dict(Counter(classify(item, reviews) for item in packet)),
        "pairs": len(pairs),
    }
    for arm in ARMS:
        entries = [item for item in mapping if item["arm"] == arm]
        actual = {r["id"]: r for r in rows if r["arm"] == arm}
        report[arm] = describe(entries, reviews, pairs, subjects, actual)
    passed = {arm: {d["id"] for d in report[arm]["details"] if d["joint"]} for arm in ARMS}
    for old, new in (("A", "A_prime"), ("A_prime", "B"), ("A", "B"), ("demo", "B")):
        report[f"{old}_to_{new}"] = {"gained": sorted(passed[new] - passed[old]),
                                    "lost": sorted(passed[old] - passed[new])}
    return report


def verify():
    report = calculate()
    require(fingerprint(report) == fingerprint(strict_json((HERE / "summary.json").read_bytes())),
            "Review records or counts changed")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="Write a separate summary to a new path.")
    args = parser.parse_args()
    if args.export:
        save(args.export, calculate())
    else:
        result = verify()
        print("Matched records and two saved reviews. Counts are of 36 tickets each.")
        for arm in ARMS:
            row = result[arm]
            print(arm, "system", row["system"], "text", row["text"], "joint", row["systemAndBoth"])


if __name__ == "__main__":
    main()
