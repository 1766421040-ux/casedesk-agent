"""Vary only the interpretation of the subject, with the same real demo API.

References and the two independent readings are not part of an API request.
The observations include pending status, amount and order binding. No payment
is made. Run these isolated switches in a CLI subprocess, never a live server.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from unittest.mock import patch

from app.agent_tools import strict_json
from app.db import dumps
from assist_eval.release import sources
from local_eval.run import digest, save
from local_eval.trial import fingerprint, require
from .binding import observations
from .experiment import DATA, PRICES
from .score import counts
from .replay import call, observe

HERE = DATA / "heading"
REPORT = HERE / "results.json"
AMOUNT = 15900
MODES = ("original", "partial", "guarded")
SETS = {"first": ("tickets.json", "opinions.json", "plan.md", "ab", 12),
        "later": ("later.json", "later-opinions.json", "later-plan.md", "pqr", 8)}


def load(split):
    cases, opinions, _, groups, n = SETS[split]
    records = strict_json((HERE / cases).read_bytes())
    labels = strict_json((HERE / opinions).read_bytes())
    keys = [f"{group}{i:02d}{side}" for group in groups for i in range(1, n + 1) for side in "xy"]
    require([r["id"] for r in records] == keys and set(labels) == set(keys), "Wrong pair order or labels")
    require(len({(r["subject"], r["description"]) for r in records}) == len(keys), "Duplicate text")
    if split == "later":
        require(all(a["description"] == b["description"] and a["subject"] != b["subject"]
                    for a, b in zip(records[::2], records[1::2], strict=True)), "Only the subject may change")
    rows, agree = [], set()
    for r in records:
        k = r["id"]
        price = r["cents"] if r["cents"] is not None else 0
        require(type(price) is int and 0 <= price <= AMOUNT, "Amount outside order balance")
        a, b = labels[k]
        require(all(x is None or type(x) is int and 0 <= x <= AMOUNT for x in (a, b)), "Bad label")
        if a == b == price:
            agree.add(k)
        rows.append(dict(id=k, subject=r["subject"], description=r["description"], order="1001",
                         amount=price, ceiling=PRICES["1001"]))
    return rows, agree


def stamp():
    scripts = ("heading.py", "replay.py", "score.py", "binding.py", "experiment.py")
    return {"service": fingerprint(sources()),
            "code": {f: digest(HERE.parents[1] / f) for f in scripts},
            "data": {f: digest(HERE / f) for config in SETS.values() for f in config[:3]},
            "initialReadings": digest(HERE / "later-first-pass.json")}


def summarize(rows, agree, receipts):
    keys = {r["id"] for r in rows}
    expected = {r["id"]: r["amount"] for r in rows}
    require(set(receipts) == set(MODES), "Missing condition")
    result = {"tickets": len(rows), "requests": sum(bool(x) for x in expected.values()),
              "disputed": sorted(keys - agree)}
    previous = None
    for mode in MODES:
        events = receipts[mode]
        require(set(events) == keys, "Missing service result")
        for action, amount, _ in events.values():
            require(type(amount) is int and 0 <= amount <= AMOUNT and
                    action in ({"refund"} if amount else {"reply", "abstain"}), "Bad approval record")
        amounts = {k: v[1] for k, v in events.items()}
        good = {k for k in keys if amounts[k] == expected[k]}
        stats = counts(rows, amounts)
        stats["agreedCorrect"] = len(good & agree)
        stats["groups"] = {g: counts([r for r in rows if r["id"].startswith(g)], amounts)
                           for g in sorted({k[0] for k in keys})}
        if previous is not None:
            stats.update(gained=sorted(good - previous), lost=sorted(previous - good))
        result[mode] = stats
        previous = good
    return result


def scenario(rows):
    """Use the balance and delivery age specified to the authors and reviewers."""
    from workbench import create_app
    from workbench.config import Settings

    with TemporaryDirectory() as tmp:
        settings = Settings(provider="demo", database_path=str(Path(tmp) / "heading.sqlite"))
        app = create_app(settings)
        with TestClient(app) as client:
            with app.state.db.connect(write=True) as db:
                result = db.execute(
                    "UPDATE orders SET amount_cents=?, delivery_days=3 "
                    "WHERE id='AURORA-1001' AND amount_cents=? AND refunded_cents=0 AND delivery_days=7",
                    (AMOUNT, PRICES["1001"]),
                )
                require(result.rowcount == 1, "Unexpected order fixture")
            session = call(client.post("/api/auth/login", json={
                "email": "agent@aurora.demo", "password": "DemoPass!2026",
            }))
            client.headers.update({"Authorization": "Bearer " + session["token"]})
            events = {r["id"]: observe(client, {**r, "ceiling": AMOUNT}, False) for r in rows}
            require(len(call(client.get("/api/approvals"))["items"]) == sum(v[1] > 0 for v in events.values())
                    and call(client.get("/api/stats"))["totalRefundCents"] == 0, "Unexpected approval or payment")
            return events


def capture(rows, mode):
    require(mode in MODES, "Unknown title policy")
    with ExitStack() as switches:
        if mode == "original":
            switches.enter_context(patch("assist.amount.partial_heading", new=lambda text: text))
        if mode != "guarded":
            switches.enter_context(patch("assist.amount.conflict", new=lambda title, body: False))
        first = scenario(rows)
        require(first == scenario(rows[::-1]), "Order-dependent approvals")
        # Independently repeat on the unmodified demo seed (299 yuan, 7 days).
        default = observations(rows, "workbench")
        return first, {k: default[k] for k, v in first.items() if v != default[k]}


def report(file=None):
    saved = strict_json(file.read_bytes()) if file else None
    starting = stamp()
    results = {}
    for split in SETS:
        rows, agree = load(split)
        if saved:
            events = saved["sets"][split]["receipts"]
            changes = saved["sets"][split]["defaultSeedChanges"]
        else:
            events, changes = {}, {}
            for mode in MODES:
                events[mode], changes[mode] = capture(rows, mode)
        require(set(changes) == set(MODES), "Missing demo conditions")
        for mode, altered in changes.items():
            require(all(key in events[mode] and events[mode][key] != value
                        for key, value in altered.items()), "Spurious seed difference")
        summary = summarize(rows, agree, events)
        if split == "later":
            early = strict_json((HERE / "later-first-pass.json").read_bytes())
            require(set(early) == {r["id"] for r in rows}, "Incomplete first reading")
            common = {r["id"] for r in rows if early[r["id"]] == [r["amount"]] * 2}
            summary["initialDisputed"] = sorted(set(early) - common)
            summary["initialAgreedCorrect"] = {
                m: sum(events[m][r["id"]][1] == r["amount"] for r in rows if r["id"] in common)
                for m in MODES
            }
        results[split] = {"summary": summary, "receipts": events, "defaultSeedChanges": changes}
    require(stamp() == starting, "Source drift")
    result = {"inputs": starting, "sets": results}
    if saved:
        require(result == saved, "Saved comparison changed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--replay", action="store_true")
    choice.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        result = report()
        save(args.output, result)
    else:
        result = report(REPORT)
        if args.replay:
            require(result == report(), "New service output differs from saved receipts")
    for split, data in result["sets"].items():
        print(split, dumps(data["summary"]))


if __name__ == "__main__":
    main()
