"""Build a standalone, network-free comparison page from the checked studies."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from decision_review.packet import current_orders, lines
from local_eval.trial import fingerprint, require
from .release import CASES, FACTS, PREVIOUS, ROOT, SETS, STUDY, checked, read, review
from .run import HERE, collect

SLOT = "__CASEDESK_DATA__"
METHODS = {
    "B": "Qwen 三字段提案", "demo": "旧版演示", "live": "改版工作台", "rules": "规则选资料",
    "select": "模型选资料", "quoted": "同一选择，引用原文", "reverse": "模型选资料，选项倒序",
}


def compact(row, label):
    proposal = row["proposal"] or {}
    amounts = [r["amountCents"] for r in row["approvals"]]
    return {
        "system": label["system"], "explicit": label["primary"], "joint": label["joint"],
        "code": label["code"], "votes": label["text"], "reason": row["reason"],
        "failed": [k for k, ok in row["score"]["checks"].items() if not ok],
        "action": proposal.get("action"), "cents": proposal.get("amountCents"),
        "citations": proposal.get("citations", []), "pending": amounts,
        "payments": row["refundCount"], "calls": len(row["turns"]),
        "elapsed": sum(t["inferenceMs"] for t in row["turns"]),
        "tools": [[c["name"], c["status"], c["source"]] for c in row["calls"]],
    }


def study(title, note, controls, cases, pairs, rows, facts, report, folder, *, historical=False):
    names = {k: ("原工作台" if historical and k == "live" else METHODS[k]) for k in report["arms"]}
    grades = {(r["id"], arm): r for arm, total in report["arms"].items() for r in total["details"]}
    votes = [{r["code"]: r for r in lines(folder / f"review-{v}.jsonl")} for v in ("a", "b")]
    raw = {(r["id"], r["arm"]): r for r in rows}
    require(len(grades) == len(rows) and grades.keys() == raw.keys(), "Incomplete comparison")
    topics = {k: j for a, b in pairs for k, j in ((a, b), (b, a))}
    orders = current_orders(cases)
    messages, tickets = {}, []
    for case in cases:
        ident = case["id"]
        record = {
            "id": ident, "pair": topics[ident], "group": case["group"],
            "subject": case["subject"], "description": case["description"],
            "order": orders.get(case["orderId"]),
            "expected": case["expectedAction"], "target": case["amountCents"],
            "required": facts[ident]["required"], "forbidden": facts[ident]["forbidden"], "arms": {},
        }
        for arm in names:
            label, row = grades[ident, arm], raw[ident, arm]
            code = label["code"]
            if code:
                entry = {"text": row["answer"],
                         "reviews": [{field: v[code][field] for field in ("coverage", "support", "quote", "why")}
                                     for v in votes]}
                require(messages.setdefault(code, entry) == entry, "Alias for two different texts")
            else:
                require(not (row["answer"] or "").strip(), "Unreviewed answer")
            record["arms"][arm] = compact(row, label)
        tickets.append(record)
    return {"title": title, "note": note, "defaults": controls, "names": names,
            "messages": messages, "tickets": tickets}


def archive(split):
    cases, pairs, rows, _ = collect(PREVIOUS, split)
    facts = read(ROOT / "decision_review/keyfacts.json" if split == "development"
                 else SETS[split].with_name("keyfacts.json"))
    if split == "development":
        title, note, controls = ("旧题回看", "用过这批工单开发规则。这里展示同一批答复重新匿名复核的结果。", ["B", "select", "r18"])
    else:
        title, note, controls = ("首轮新题", "查看工单前已固定试验方案。规则和模型选资料时共用同一套证据与金额校验。", ["B", "rules", "n13"])
    return study(title, note, controls, cases, pairs, rows, facts,
                 read(PREVIOUS / "review.json")[split], PREVIOUS, historical=True)


def deployment(folder, title, note):
    results = review(folder)
    require(fingerprint(results) == fingerprint(read(folder / "review.json")), "Review totals changed")
    cases, pairs, rows = checked(folder)
    canonical = read(CASES.with_name("input.json"))
    expanded = read(CASES)
    require(expanded == {**canonical, "pairs": [[a[0], b[0]] for a, b in
                                               zip(canonical["test"][::2], canonical["test"][1::2], strict=True)]},
            "Third study differs from sealed tickets")
    return study(title, note, ["B", "live", "t29"], cases, pairs, rows, read(FACTS), results, folder)


def payload(historical_only=False):
    subprocess.run([sys.executable, "-B", "-m", "assist_eval.snapshot", "review"], cwd=ROOT, check=True)
    sets = {"first": archive("fresh")}
    if not historical_only:
        sets["product"] = deployment(STUDY / "evidence", "工作台独立题",
                                     "三个方案各处理同一批新工单。Qwen 使用本机 14B 模型，两版演示按规则运行。超时保留在分母中。")
        if (STUDY / "repeat" / "review.json").is_file():
            sets["repeat"] = deployment(STUDY / "repeat", "同题复测",
                                        "同一批工单重新运行。模型首轮 6 条超时，复测没有超时。两轮结果分开统计。")
    sets["development"] = archive("development")
    return sets


def render(data):
    source = (HERE / "viewer.html").read_text(encoding="utf-8")
    require(source.count(SLOT) == 1, "Broken viewer")
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return source.replace(SLOT, encoded.replace("<", "\\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    dest = parser.add_mutually_exclusive_group(required=True)
    dest.add_argument("--output", type=Path)
    dest.add_argument("--check", type=Path)
    parser.add_argument("--historical-only", action="store_true")
    args = parser.parse_args()
    html = render(payload(args.historical_only))
    if args.check:
        require(html == args.check.read_text(encoding="utf-8"), "Published comparison drifted")
    else:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(html)


if __name__ == "__main__":
    main()
