"""Separate an accepted model decision from the text the server eventually shows."""
import argparse
import json
from pathlib import Path

from .run import PUBLISHED, digest, schedule, strict_json, summarize
from .trial import grade, require


def decision_match(case, row):
    """Allow answer/reason rewriting only. Both pre- and post-rewrite must pass."""
    if row["arm"] == "demo" or not grade(case, row)["systemMatch"]:
        return False
    calls = [c for c in row["calls"] if c["source"] == "model" and c["name"] == "submit_proposal"]
    if len(calls) != 1 or calls[0]["status"] != "completed":
        return False
    original = calls[0]["arguments"]
    if (not isinstance(original, dict) or set(original) != {"answer", "proposal"}
            or not isinstance(original["proposal"], dict)):
        return False
    if any(original["proposal"].get(k) != row["proposal"][k]
           for k in ("action", "amountCents", "citations")):
        return False
    return grade(case, {**row, **original})["modelMatch"]


def audit(folder):
    path = folder / "test.jsonl"
    rows = [strict_json(line) for line in path.read_text(encoding="utf-8").splitlines()]
    summarize("test", rows)  # Also enforce the paired order and initial context checks.
    report = {"testSha256": digest(path), "auditSha256": digest(Path(__file__))}
    for arm in ("direct", "tools"):
        matches, preserved, rewritten, fallback = [], [], [], []
        for (case, role), row in zip(schedule("test"), rows, strict=True):
            if role != arm:
                continue
            score = grade(case, row)
            require(score == row["score"], "Invalid score in recorded row")
            matched = decision_match(case, row)
            require(matched or not score["modelMatch"], "Decision lost on an unchanged proposal")
            if matched:
                matches.append(case["id"])
                (preserved if score["modelMatch"] else rewritten).append(case["id"])
            elif score["systemMatch"]:
                fallback.append(case["id"])
        report[arm] = {
            "decisionMatch": matches, "modelMatch": preserved,
            "textChangedOnly": rewritten, "systemMatchWithoutDecision": fallback,
        }
    left, right = [set(report[arm]["decisionMatch"]) for arm in ("direct", "tools")]
    report["toolsVsDirect"] = {"gained": sorted(right - left), "lost": sorted(left - right)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=PUBLISHED)
    args = parser.parse_args()
    print(json.dumps(audit(args.folder), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
