"""Build an anonymous review packet. Give reviewers blind.jsonl only, never mapping.json."""
import argparse
from pathlib import Path
import random
from string import ascii_uppercase
import tempfile

from app.db import Database, dumps, order_snapshot
from .run import PUBLISHED, cases, digest, save, sources, strict_json, summarize
from .trial import require

SEED = 711041


def material(con, case, row):
    """No routing labels, test expectations, scores, tool sequence or candidate metadata."""
    order = None
    lookups = [c for c in row["calls"] if c["name"] == "lookup_order" and c["status"] == "completed"]
    if lookups:
        require(all(c["arguments"]["orderId"] == case["orderId"] for c in lookups), "Order changed")
        snapshot = order_snapshot(con, "aurora", case["orderId"])
        order = {k: v for k, v in snapshot["order"].items() if k not in {"deliveredAt", "id", "customerName"}}
        order.update(number=case["orderId"], maxRefundCents=snapshot["max_refund"])
    evidence = {}
    for chunk in sorted(row["evidence"]):
        entry = con.execute(
            """SELECT d.title, c.text FROM chunks c JOIN documents d ON c.document_id=d.id
               AND c.version=d.version WHERE c.id=? AND c.tenant_id='aurora' AND d.tenant_id='aurora'
               AND d.category=?""", (chunk, row["evidence"][chunk])).fetchone()
        require(entry is not None, "Unknown evidence")
        evidence[chunk] = dict(entry)
    return {"subject": case["subject"], "description": case["description"],
            "order": order, "evidence": evidence}


def candidates(rows, examples, con):
    """A rejected but schema-valid submission still exists. No inference from malformed generations."""
    for row in rows:
        if row["arm"] == "demo":
            continue
        context = material(con, examples[row["id"]], row)
        calls = [c for c in row["calls"] if c["source"] == "model" and c["name"] == "submit_proposal"]
        submission = calls[-1]["arguments"] if calls else None
        origin = {"id": row["id"], "arm": row["arm"], "termination": row["reason"],
                  "submissionStatus": calls[-1]["status"] if calls else None}
        for stage, answer in (("submission", (submission or {}).get("answer")), ("display", row["answer"])):
            item = {**context, "answer": answer} if isinstance(answer, str) and answer.strip() else None
            yield {**origin, "stage": stage}, item


def anonymize(entries):
    unique, links = {}, []
    for origin, item in entries:
        key = dumps(item) if item else None
        if item:
            unique.setdefault(key, item)
        links.append((origin, key))
    rng = random.Random(SEED)
    keys = list(unique)
    rng.shuffle(keys)
    codes = {k: "".join(rng.choices(ascii_uppercase, k=8)) for k in keys}
    require(len(set(codes.values())) == len(keys), "Anonymous code collision")
    packet = [{"code": codes[k], **unique[k]} for k in keys]
    mapping = [{**origin, "code": codes.get(k)} for origin, k in links]
    return packet, mapping


def export(folder, split, output):
    manifest = strict_json((folder / "manifest.json").read_bytes())
    require(manifest["sourceSha256"] == sources(), "Use the application revision recorded in the study")
    path = folder / f"{split}.jsonl"
    rows = [strict_json(line) for line in path.read_text(encoding="utf-8").splitlines()]
    summarize(split, rows)
    with tempfile.TemporaryDirectory(prefix="casedesk-blind-") as tmp:
        db = Database(str(Path(tmp) / "source.sqlite3"))
        db.initialize()
        with db.connect() as con:
            packet, links = anonymize(candidates(rows, {c["id"]: c for c in cases(split)}, con))
    output.mkdir(parents=True, exist_ok=False)
    blind = output / "blind.jsonl"
    with blind.open("x", encoding="utf-8") as file:
        for item in packet:
            print(dumps(item), file=file)
    save(output / "mapping.json", {"split": split, "seed": SEED, "inputSha256": digest(path),
                                   "blindSha256": digest(blind), "entries": links})
    print(f"{len(packet)} unique answers. Keep the mapping separate from the review.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=PUBLISHED)
    parser.add_argument("--split", choices=("dev", "test"), default="test")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    export(args.folder, args.split, args.output)


if __name__ == "__main__":
    main()
