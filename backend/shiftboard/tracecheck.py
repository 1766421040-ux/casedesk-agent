"""Reconstruct all finite histories without importing the service or SQLite."""

from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
METHODS = ("offset", "cursor", "copy", "refetch", "manifest")
BEFORE = ["04", "03", "02", "01"]
CUT = "03"


def _expected(number):
    changes = []
    live = set(BEFORE)
    versions = {key: 1 for key in ["05", *BEFORE, "00", "0-"]}
    for bit, event, key in (
        (1, "close_seen", "04"), (2, "close_unseen", "02"), (4, "edit_out", "01"),
        (8, "reopen", "00"), (16, "edit_in", "0-"), (32, "insert", "05"),
    ):
        if not number & bit:
            continue
        changes.append(event)
        if key != "05":
            versions[key] += 1
        if key in BEFORE:
            live.remove(key)
        else:
            live.add(key)
    live = sorted(live, reverse=True)
    versions_now = lambda keys: [[k, versions[k]] for k in keys]
    seen = set(BEFORE[:2]).intersection(live)
    initial = [[k, 1] for k in BEFORE]
    return {
        "mask": number, "events": changes, "initial": initial, "first": initial[:2],
        "live": versions_now(live),
        "remaining": {
            "offset": versions_now(live[2:]),
            "cursor": versions_now([k for k in live if k < CUT]),
            "copy": initial[2:], "refetch": versions_now(BEFORE[2:]),
            "manifest": versions_now(BEFORE[2:]),
        },
        "recipient": [[k, versions[k], "same" if k in live else "left",
                       "unchecked", k in seen] for k in BEFORE],
        "newMatches": len(set(live).difference(BEFORE)),
        "stale": 2 - len(seen), "ownerChecked": len(seen),
        "next": [[k, versions[k], k in seen] for k in live],
    }


def _measure(history, method):
    followup = history["remaining"][method]
    displayed = [key for key, _ in history["first"] + followup]
    current = {key for key, _ in history["live"]}
    versions = {row[0]: row[1] for row in history["recipient"]}
    versions.update(dict(history["live"]))
    missing = set(BEFORE).difference(displayed)
    old = [key for key, version in followup if versions[key] != version]
    return {
        "exact": displayed == BEFORE,
        "noLostActive": not missing.intersection(current),
        "missing": len(missing),
        "duplicate": len(displayed) - len(set(displayed)),
        "extra": len(set(displayed).difference(BEFORE)),
        "oldOnLaterPages": len(old),
        "exactAndFresh": displayed == BEFORE and not old,
    }


def verify(data, *, single=None):
    masks = list(range(64)) if single is None else [single]
    if [r["mask"] for r in data["histories"]] != masks:
        raise ValueError("Unexpected coverage of histories")
    if data["businessRows"] != {"runs": 0, "approvals": 0, "refunds": 0}:
        raise ValueError("Unexpected action outside of the list contract")
    summaries = {method: Counter() for method in METHODS}
    for r in data["histories"]:
        expected = _expected(r["mask"])
        if r != expected:
            fields = sorted(k for k in set(r) | set(expected) if r.get(k) != expected.get(k))
            raise ValueError(f"Case {r['mask']} differs in {fields}")
        for method in METHODS:
            summaries[method].update(_measure(r, method))
    return {"total": len(masks), "byMethod": {k: dict(v) for k, v in summaries.items()}}


def webpage(data, summary):
    payload = json.dumps({"data": data, "report": summary}, ensure_ascii=False,
                         separators=(",", ":")).replace("<", "\\u003c")
    template = (HERE / "replay.template.html").read_text(encoding="utf-8")
    if template.count("%%TRACE%%") != 1:
        raise ValueError("Missing or ambiguous data slot")
    return template.replace("%%TRACE%%", payload)


if __name__ == "__main__":
    data = json.loads((HERE / "receipts.json").read_text(encoding="utf-8"))
    report = verify(data)
    if webpage(data, report) != (HERE / "replay.html").read_text(encoding="utf-8"):
        raise ValueError("Stored replay does not match the records")
    print(json.dumps(report, ensure_ascii=False, indent=2))
