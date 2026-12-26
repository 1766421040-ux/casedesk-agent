"""Build a local view of the 18 interruption and 8 interleaving cases. No DB access."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = Path(__file__).with_name("relay_report.html")
TARGET = ROOT / "docs/relay.html"
INPUTS = ("relay", "relay_races")
MARKER = "__RELAY_OBSERVATIONS__"


def evidence():
    return [json.loads((ROOT / f"backend/{s}/evidence.json").read_text(encoding="utf-8"))
            for s in INPUTS]


def verify(data):
    """The page describes these bounded fixtures. Require every cell and a consistent ledger."""
    primary, races = data
    if primary["schemaVersion"] != 1 or races["schemaVersion"] != 1:
        raise ValueError("Unsupported version")
    modes, faults = ("direct", "retry", "reconcile"), ("after_approval", "before_send", "after_merchant")
    orders = {"AURORA-1001": 5550, "AURORA-1002": 3990}
    cells = {(r["orderId"], r["mode"], r["fault"]) for r in primary["cases"]}
    if len(primary["cases"]) != 18 or cells != {(o, m, f) for o in orders for m in modes for f in faults}:
        raise ValueError("Expected all interrupted runs")
    for r in primary["cases"]:
        value = orders[r["orderId"]]
        before, after = r["before"], r["after"]
        if (r["exitCode"] != 73 or r["amountCents"] != value
                or before["receipt"] is not None or before["sourceCents"] != [value]
                or after["sourceCents"] != [value] or r["matched"] is not (after["merchantCents"] == [value])):
            raise ValueError("Inconsistent interruption record")
    cells = {(r["pause"], r["lookup"], r["unique"]) for r in races["cases"]}
    if len(races["cases"]) != 8 or cells != {(p, x, y) for p in ("before_commit", "after_commit")
                                              for x in (False, True) for y in (False, True)}:
        raise ValueError("Expected all controlled overlaps")
    for r in races["cases"]:
        end = r["final"]
        if (r["late"] != "stale" or end["generation"] != 2 or end["receipt"] != r["middle"]["receipt"]
                or end["sourceCents"] != [races["amountCents"]]
                or r["matched"] is not (end["merchantCents"] == end["sourceCents"])):
            raise ValueError("Inconsistent overlap record")


def render():
    data = evidence()
    verify(data)
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise ValueError("Expected one template slot")
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    body = body.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return template.replace(MARKER, body).encode("utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path, help="New local file")
    group.add_argument("--verify", action="store_true", help="Rebuild and compare docs/relay.html")
    args = parser.parse_args()
    html = render()
    if args.verify:
        if html != TARGET.read_bytes():
            raise SystemExit("Offline view differs from the recorded trials.")
    else:
        with args.output.open("xb") as stream:
            stream.write(html)
    print("18 interruptions + 8 overlaps | SHA-256", sha256(html).hexdigest())
