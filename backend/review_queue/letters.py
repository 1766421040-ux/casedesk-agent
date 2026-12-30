"""Post-run diagnostic. Compare observed outputs without rescoring truncated text."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import ballot
from .experiment import PRICES
from .intent import read, route

DATA = Path(__file__).parent / "data"


def checked(folder, key):
    summary = json.loads((folder / "summary.json").read_bytes())
    raw = (folder / "votes.jsonl").read_bytes()
    if sha256(raw).hexdigest() != summary[key]:
        raise ValueError("Archived votes do not match the report")
    for line in raw.splitlines():
        yield json.loads(line)


def compare():
    records = {}
    for batch in (checked(DATA, "prompts"), checked(DATA / "mixed", "records")):
        for row in batch:
            key = (row["id"], row["reverse"], row.get("limit", 4))
            if key in records:
                raise ValueError("Duplicate ticket, order and output limit")
            records[key] = row["response"]
    pairs = {(key, rev) for key, rev, _ in records}
    if len(pairs) != 576 or len(records) != 2*len(pairs):
        raise ValueError("Incomplete pair set")
    counts = Counter()
    for key, reverse in pairs:
        short, long = (records[key, reverse, k] for k in (1, 4))
        if any(short[field] != long[field] for field in ("promptSha256", "inputTokens")):
            raise ValueError("Prompt changed")
        counts["sameFirstLetter"] += short["raw"] == long["raw"][:1]
        counts["stoppedAtLimit"] += long["finish"] == "length"
    result = {"pairs": len(pairs), **counts}
    sample = json.loads((DATA / "mixed/tickets.json").read_bytes())
    pending = json.loads((DATA / "mixed/apps.json").read_bytes())["receipts"]
    for limit, decode in ((4, read), (1, ballot.choice)):
        tally = Counter()
        for row in sample:
            key, text, order = row["id"], row["body"], row["order"]
            votes = [decode(text, rev, records[key, rev, limit]) for rev in (False, True)]
            amount = pending[key][1]
            reason = route(amount, *votes, PRICES[order])
            if reason != "same_amount":
                tally["alreadyPending" if amount else "additional"] += 1
        result[str(limit)] = dict(tally)
    return result


if __name__ == "__main__":
    print(json.dumps(compare(), sort_keys=True))
