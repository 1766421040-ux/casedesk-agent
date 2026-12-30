"""Create or import one complete, anonymous human review as a UTF-8 CSV.

Only the public blind/ directory is needed. Do not include the arm mapping.
The resulting ratings belong to a new review run, never the published run.
"""
import argparse
import csv
from pathlib import Path

from app.db import dumps
from decision_review.packet import lines
from decision_review.verify import check
from local_eval.trial import require

CONTEXT = ("code", "标题", "正文", "订单", "待审记录", "本次退款笔数", "本单已退分", "应答事实", "避免的说法", "答复")
LABELS = ("coverage", "support", "quote", "why")


def plain(value):
    """Treat customer content as literal cells, including leading formulas."""
    if value is None:
        return ""
    text = value if isinstance(value, str) else dumps(value)
    if text.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def context(item):
    values = [item[k] for k in ("code", "subject", "description", "order", "approvals",
                                "refundCount", "orderRefundedCents")]
    values.extend(["\n".join(item["required"]), "\n".join(item["forbidden"]), item["answer"]])
    return dict(zip(CONTEXT, map(plain, values), strict=True))


def export(items, target):
    with target.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=(*CONTEXT, *LABELS), quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for item in items:
            writer.writerow(context(item))


def normalized(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def import_votes(items, sheet, target):
    reference = {v["code"]: context(v) for v in items}
    votes = []
    with sheet.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        require(reader.fieldnames == [*CONTEXT, *LABELS], "Unexpected columns")
        for i, row in enumerate(reader, start=2):
            key = row["code"]
            require(None not in row and all(type(v) is str for v in row.values()),
                    f"Incorrect cell count at row {i}")
            require(key in reference and all(normalized(row[k]) == normalized(reference[key][k]) for k in CONTEXT),
                    f"Review inputs changed at row {i}")
            votes.append({"code": key, **{k: normalized(row[k]) for k in LABELS}})
    check(votes, items)
    with target.open("x", encoding="utf-8") as out:
        for vote in votes:
            print(dumps(vote), file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blind", type=Path, required=True, help="Directory containing blind.jsonl and rubric.md")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--filled", type=Path, help="Import this completed CSV instead of exporting a blank sheet")
    args = parser.parse_args()
    items = lines(args.blind / "blind.jsonl")
    require(all((args.blind / k).is_file() for k in ("policy.json", "rubric.md")), "Incomplete blind packet")
    require(items and len(items) == len({item["code"] for item in items}), "Empty packet or duplicate codes")
    if args.filled:
        import_votes(items, args.filled, args.output)
    else:
        export(items, args.output)
    print(f"{len(items)} anonymous items. See {args.blind / 'rubric.md'}.")


if __name__ == "__main__":
    main()
