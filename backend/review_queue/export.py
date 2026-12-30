"""Render a read-only comparison of service receipts and review advice."""
from __future__ import annotations

import argparse
from collections import Counter
from difflib import SequenceMatcher
import json
from pathlib import Path
import re

from .intent import prompt, recommendation, route

HERE = Path(__file__).resolve().parent
MARKER = "__QUEUE_EVIDENCE__"
POLICIES = ("pending", "direct", "both")
# English words and numbers stay intact. Chinese can differ by one character.
TOKEN = re.compile(r"[a-zA-Z]+(?:['’][a-zA-Z]+)?|\d+(?:\.\d+)?|\s+|.", re.S)


def difference(a, b):
    """Mark differences for display only. Preserve the exact input to the reader."""
    items = [TOKEN.findall(s) for s in (a, b)]
    match = SequenceMatcher(a=items[0], b=items[1], autojunk=False)
    common = [set(), set()]
    for i, j, length in match.get_matching_blocks():
        common[0].update(range(i, i + length))
        common[1].update(range(j, j + length))
    result = []
    for source, tokens, same in zip((a, b), items, common, strict=True):
        parts = []
        for index, token in enumerate(tokens):
            changed = index not in same and not token.isspace()
            if parts and parts[-1][1] == changed:
                parts[-1][0] += token
            else:
                parts.append([token, changed])
        if "".join(p[0] for p in parts) != source:
            raise ValueError("Description changed during export")
        result.append(parts)
    return result


def menu(body, reverse, vote, ceiling):
    request, mapping = prompt(body, reverse)
    lines = request["messages"][1]["content"].split("\n")[1:]
    if (len(lines) != len(mapping)
            or any(not line.startswith(letter + ". ") for line, letter in zip(lines, mapping, strict=True))):
        raise ValueError("Unexpected menu layout")
    if vote is not None and vote not in mapping.values():
        raise ValueError("Vote not present in the menu")
    selected = next((letter for letter, option in mapping.items() if option == vote), None)
    return {"labels": [line[3:] for line in lines], "letter": selected,
            "amount": recommendation(vote, ceiling)}


def ticket(row, decisions, apps, words):
    """The route always uses the workbench's original-title receipt."""
    key, ceiling = row["id"], row["ceiling"]
    item = {k: row[k] for k in ("id", "order", "subject", "mode", "amount", "ceiling")}
    item["neutral"] = "Order support" if row["subject"].isascii() else "订单售后"
    item["parts"] = words
    for service in ("original", "workbench"):
        item[service] = {title: apps[service][title][key][:2] for title in ("queue", "neutral")}
    current = item["workbench"]["queue"][1]
    votes = [tuple(decisions[k]) if decisions[k] is not None else None for k in ("first", "second")]
    a, b = votes
    item["votes"] = [menu(row["description"], bool(i), v, ceiling) for i, v in enumerate(votes)]
    if item["votes"][0]["labels"] != item["votes"][1]["labels"][::-1]:
        raise ValueError("The two menus must contain identical options in reverse order")
    item["route"] = {
        "pending": "check_approval" if current else "same_amount",
        "direct": route(current, a, a, ceiling),
        "both": route(current, a, b, ceiling),
    }
    if item["route"]["both"] != decisions["queue"]:
        raise ValueError("Review decision changed")
    return item


def coverage(rows, policy):
    """Check the four disjoint groups behind the displayed queue size."""
    flagged = [r for r in rows if r["route"][policy] != "same_amount"]
    errors = {r["id"] for r in rows if r["workbench"]["queue"][1] != r["amount"]}
    found = errors.intersection(r["id"] for r in flagged)
    missed = errors - found
    return {"check": len(flagged), "errors": len(errors), "caught": len(found),
            "unnecessary": len(flagged) - len(found), "missed": len(missed),
            "missedIds": sorted(missed), "reasons": dict(Counter(r["route"][policy] for r in rows))}


def evidence(rows, apps, scores):
    out = []
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        parts = difference(a["description"], b["description"])
        for r, words in zip((a, b), parts, strict=True):
            out.append(ticket(r, scores["decisions"][r["id"]], apps, words))
    if not out or len({r["id"] for r in out}) != len(out):
        raise ValueError("Missing or duplicate ticket")
    if {p: coverage(out, p) for p in POLICIES} != scores["review"]:
        raise ValueError("Displayed coverage does not match verified counts")
    return out


def page(data):
    template = (HERE / "template.html").read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise ValueError("Expected one data slot")
    serialized = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    safe = serialized.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return template.replace(MARKER, safe)


def render():
    from .experiment import DATA, cases
    from .score import digest, verify

    report = verify()
    path = DATA / "apps.json"
    apps = json.loads(path.read_bytes())["runs"]
    if digest(path) != report["apps"]:
        raise ValueError("Service receipts changed after verification")
    data = {s: evidence(cases(s), apps[s], report["splits"][s]) for s in ("challenge", "replay")}
    if any(len(rows) != 96 for rows in data.values()):
        raise ValueError("Expected 48 pairs per split")
    return page(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New, self-contained HTML file")
    args = parser.parse_args()
    content = render().encode("utf-8")
    with args.output.open("xb") as f:
        f.write(content)
    print(f"Wrote {len(content):,} bytes to {args.output}")
