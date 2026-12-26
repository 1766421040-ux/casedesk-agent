"""Rebuild the blinded packet, check two immutable reviews, then restore arm and stage."""
import argparse
from collections import Counter
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile

from ..attribution import decision_match
from ..blind import export
from ..run import PUBLISHED, cases, digest, save, strict_json
from ..trial import fingerprint, grade, require

HERE = Path(__file__).resolve().parent
DEFINITE = {"conflict", "extra"}
LABELS = DEFINITE | {"clear", "unclear"}


def read_lines(path):
    return [strict_json(s) for s in path.read_text(encoding="utf-8").splitlines()]


def check(rows, answers):
    labels = {}
    for item in rows:
        require(isinstance(item, dict) and set(item) == {"code", "label", "quote", "why"}
                and all(type(v) is str for v in item.values()), "Invalid review schema")
        code, label, quote = item["code"], item["label"], item["quote"]
        require(code in answers and code not in labels, "Unknown or repeated code")
        require(label in LABELS and item["why"].strip(), f"Bad label or reason: {code}")
        require(len(quote) <= 72 and quote in answers[code]
                and (label == "clear" or quote.strip()), f"Check quote for {code}")
        labels[code] = label
    require(set(labels) == set(answers), "Incomplete review")
    return labels


def compare(a, b):
    if a in DEFINITE and b in DEFINITE:
        return "both"
    if a in DEFINITE or b in DEFINITE:
        return "split"
    return "neither"


def stats(entries, decisions, reviewers):
    issues = {"both": [], "split": []}
    passed, flagged, missing = Counter(), Counter(), []
    available = 0
    for entry in entries:
        code, ticket = entry["code"], entry["id"]
        if code is None:
            missing.append(ticket)
            continue
        available += 1
        matches = decisions[ticket, entry["arm"]]
        passed.update(matches)
        labels = [r[code] for r in reviewers]
        status = compare(*labels)
        if status in issues:
            issues[status].append({"ticket": ticket, "code": code, "labels": labels, "matched": matches})
        if status == "both":
            flagged.update(matches)
    return {"total": len(entries), "available": available, "missing": missing,
            "bothFlag": len(issues["both"]), "onlyOneFlags": len(issues["split"]),
            "amongMatches": {k: {"available": passed[k], "bothFlag": flagged[k]}
                             for k in ("modelMatch", "decisionMatch", "systemMatch")},
            "review": issues}


def build(folder=PUBLISHED):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "packet"
        with redirect_stdout(io.StringIO()):
            export(folder, "test", out)
        packet = read_lines(out / "blind.jsonl")
        mapping = strict_json((out / "mapping.json").read_bytes())
        require(mapping["blindSha256"] == digest(out / "blind.jsonl"), "Packet changed")
    answers = {x["code"]: x["answer"] for x in packet}
    require(len(answers) == len(packet) and answers, "Invalid blind codes")
    paths = [HERE / f"review-{r}.jsonl" for r in ("a", "b")]
    reviewers = [check(read_lines(path), answers) for path in paths]
    pairs = [(reviewers[0][code], reviewers[1][code]) for code in answers]
    result = {
        "testSha256": mapping["inputSha256"], "blindSha256": mapping["blindSha256"],
        "files": {p.name: digest(p) for p in [HERE / "rubric.md", *paths]},
        "unique": len(answers), "sameLabel": sum(a == b for a, b in pairs),
        "judgmentPairs": dict(sorted(Counter(f"{a}/{b}" for a, b in pairs).items())),
        "flags": dict(sorted(Counter(compare(*pair) for pair in pairs).items())),
    }
    decisions = {}
    tests = {c["id"]: c for c in cases("test")}
    for row in read_lines(folder / "test.jsonl"):
        if row["arm"] == "demo":
            continue
        case = tests[row["id"]]
        score = grade(case, row)
        require(score == row["score"], "Saved score differs from recomputation")
        score["decisionMatch"] = decision_match(case, row)
        decisions[row["id"], row["arm"]] = [
            k for k in ("modelMatch", "decisionMatch", "systemMatch") if score[k]]
    for arm in ("direct", "tools"):
        result[arm] = {}
        for stage in ("submission", "display"):
            entries = [x for x in mapping["entries"] if x["arm"] == arm and x["stage"] == stage]
            require([x["id"] for x in entries] == list(tests), "Missing or reordered question")
            result[arm][stage] = stats(entries, decisions, reviewers)
    return result


def verify():
    expected = strict_json((HERE / "summary.json").read_bytes())
    report = build()
    require(fingerprint(report) == fingerprint(expected), "Review or evidence changed")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="Save a new report instead of checking the release.")
    args = parser.parse_args()
    if args.export:
        save(args.export, build())
    else:
        report = verify()
        print(json.dumps({k: report[k] for k in ("unique", "sameLabel", "flags")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
