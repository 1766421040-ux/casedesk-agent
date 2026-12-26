"""Post-study descriptions only. These counts do not change the locked score or thresholds."""
from collections import Counter
import json

from app.agent_tools import strict_json
from local_eval.trial import require
from .run import DATA, EVIDENCE, load_cases, summary
from .session import ARMS


def audit():
    cases, pairs = load_cases(DATA)
    rows = [strict_json(line) for line in (EVIDENCE / "records.jsonl").read_bytes().splitlines()]
    expected = strict_json((EVIDENCE / "summary.json").read_bytes())
    require(expected == summary(EVIDENCE, cases, pairs, rows), "Check the published study first")
    report, passed = {}, {}
    for arm in ARMS:
        records = [r for r in rows if r["arm"] == arm]
        passed[arm] = {r["id"] for r in records if r["score"]["system"]}
        if arm == "demo":
            continue
        report[arm] = {
            "acceptedButIncorrect": [r["id"] for r in records if r["score"]["accepted"] and not r["score"]["primary"]],
            "correctSelectionRejected": [r["id"] for r in records if r["score"]["selected"] and not r["score"]["accepted"]],
            "fallbackOnly": [r["id"] for r in records if r["score"]["system"] and not r["score"]["primary"]],
        }
        if arm == "A_prime":
            continue
        options = Counter()
        for row in records:
            if not row["score"]["primary"] or row["proposal"]["action"] == "abstain":
                continue
            available = row["turns"][-1]["visible"]
            require(set(available) == set(row["evidence"]), "Evidence changed after submission")
            categories = set(row["evidence"].values())
            if len(available) == 1:
                options["onePassage"] += 1
            elif len(categories) == 1:
                options["multipleSameCategory"] += 1
            else:
                options["multipleCategories"] += 1
        report[arm]["visibleChoicesOnSuccessfulNonAbstentions"] = dict(options)
    report["systemChanges"] = {}
    for before, after in (("A", "A_prime"), ("A_prime", "B"), ("A", "B"), ("demo", "B")):
        report["systemChanges"][before + "_to_" + after] = {
            "gained": sorted(passed[after] - passed[before]), "lost": sorted(passed[before] - passed[after])}
    return report


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
