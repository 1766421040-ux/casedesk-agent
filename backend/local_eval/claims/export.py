"""Render the frozen 24-ticket comparison. Offline SQL replay, no model calls."""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from ..attribution import audit, decision_match
from ..blind import export as blind_export
from ..run import PUBLISHED, cases, digest, replay_row, schedule, strict_json, summarize
from ..trial import agent, fingerprint, require
from .verify import HERE, compare, read_lines, verify

# Only these synthetic transcripts and blinded contexts were reviewed for publication.
TEST_HASH = "a989d6e80e38669685911cf67c05ad2e291946fac99114a83b31a55fb4740ac6"
BLIND_HASH = "3b73e92e7f2f7a28285146234a1029c080efd5c6dd37e7f495875c47d2b26294"
REVIEW_HASH = "c8cfa558fb90d43aaee419e2d13ef2bd2109306a202a485bca3e9f68dc0b9748"
MARKER = "__CASEDESK_COMPARISON__"
ARMS = ("direct", "tools", "demo")


def fields(obj, *names):
    return {k: obj[k] for k in names}


def load_reviews():
    """Recover map after both reviews and their quotes have passed validation."""
    quality = verify()
    require(fingerprint(quality) == REVIEW_HASH and quality["testSha256"] == TEST_HASH
            and quality["blindSha256"] == BLIND_HASH,
            "Use the published synthetic diagnostic set")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "packet"
        with redirect_stdout(io.StringIO()):
            blind_export(PUBLISHED, "test", folder)
        mapping = strict_json((folder / "mapping.json").read_bytes())
        answers = {r["code"]: r["answer"] for r in read_lines(folder / "blind.jsonl")}
    require(mapping["inputSha256"] == TEST_HASH and mapping["blindSha256"] == BLIND_HASH,
            "Blinded inputs changed during export")
    reviews = {}
    for letter in ("a", "b"):
        file = HERE / f"review-{letter}.jsonl"
        require(digest(file) == quality["files"][file.name], "Review changed during export")
        for review in read_lines(file):
            reviews.setdefault(review["code"], []).append(fields(review, "label", "quote", "why"))
    require(set(reviews) == set(answers) and all(len(v) == 2 for v in reviews.values()), "Incomplete reviews")
    links = {(v["id"], v["arm"], v["stage"]): v["code"] for v in mapping["entries"]}
    require(len(links) == 96, "Incomplete stage grid")
    return quality, links, reviews, answers


def receipt(record, documents):
    """Keep the business receipt only. Omit identities, times, request IDs and transport data."""
    name, args, result = record["name"], record["arguments"], record["output"]
    item = fields(record, "source", "name", "status")
    if name == "lookup_order":
        item["order"] = fields(result["order"], "product", "amountCents", "refundedCents",
                               "deliveryDays", "returnEligible", "status")
        item["order"]["maxRefundCents"] = result["maxRefundCents"]
    elif name == "search_policies":
        item.update(fields(args, "query", "category", "limit"))
        item["hits"] = []
        for hit in result["evidence"]:
            text = fields(hit, "title", "text", "category")
            key = hit["chunkId"]
            require(documents.setdefault(key, text) == text, "Inconsistent policy version")
            item["hits"].append(key)
    elif name == "submit_proposal":
        if record["status"] == "completed":
            require(result["accepted"] is True and result["execution"] == "proposal_only",
                    "Unexpected action in proposal response")
            item["result"] = "proposal_only"
        else:
            require(record["status"] == "rejected", "Unknown submission status")
            item["result"] = result["code"]
            item["message"] = result["message"]
    else:
        raise ValueError("Unknown tool")
    return item


def replay_receipts(case, arm, row, documents):
    """Collect actual outputs while the original verifier checks every request and SQL effect."""
    original = agent.AgentWorkflow.call_tool
    receipts = []

    def observe(self, state, *args, **kwargs):
        index = len(state["tool_calls"])
        try:
            return original(self, state, *args, **kwargs)
        finally:
            if index < len(state["tool_calls"]):
                receipts.append(receipt(state["tool_calls"][index], documents))

    with patch.object(agent.AgentWorkflow, "call_tool", observe):
        replay_row(case, arm, row)
    for saved, observed in zip(row["calls"], receipts, strict=True):
        require(fields(saved, "source", "name", "status") == fields(observed, "source", "name", "status"),
                "Receipt not bound to recorded call")
    return receipts


def arm_view(case, arm, row, number, documents, links, reviews, answers):
    def text_view(entry, stage):
        code = links[case["id"], arm, stage] if arm != "demo" else None
        if entry is None:
            require(code is None, "Unexpected review without a submission")
            return None
        text = entry["answer"]
        result = {"text": text, "proposal": fields(entry["proposal"], "action", "amountCents", "citations", "reason")}
        if arm != "demo":
            require(code in reviews and text == answers[code], "Text does not match the blinded record")
            result.update(code=code, flag=compare(*(v["label"] for v in reviews[code])))
        return result

    calls = replay_receipts(case, arm, row, documents)
    submissions = [c for c in row["calls"] if c["source"] == "model" and c["name"] == "submit_proposal"]
    require(len(submissions) <= 1, "Expected at most one model submission")
    reads = [c for c in calls if c["name"] != "submit_proposal" and c["source"] == "model"]
    turns = row["turns"]
    # An unavailable tool is rejected before execution. Do not invent a receipt for it.
    invalid = None
    if row["reason"] == "invalid_provider_response":
        raw = turns[-1]["raw"].strip()
        candidate = strict_json(raw.removeprefix("<tool_call>").removesuffix("</tool_call>"))
        require(not submissions and candidate["name"] == "abstain", "Unknown invalid action")
        invalid = fields(candidate["arguments"], "action", "amountCents", "reason", "citations")
    require(set(row["evidence"]) == {h for call in calls for h in call.get("hits", [])},
            "Visible policy material differs from receipts")
    require(row["refundCount"] == row["orderRefundedCents"] == 0, "Unexpected refund in saved rows")
    require(all(a["status"] == "pending" for a in row["approvals"]), "Unexpected approval status")
    return {
        "line": number, "reason": row["reason"], "system": row["score"]["systemMatch"],
        "model": row["score"]["modelMatch"], "decision": decision_match(case, row) if arm != "demo" else None,
        "checks": row["score"]["checks"], "reads": len(reads), "evidence": list(row["evidence"]),
        "submission": text_view(submissions[0]["arguments"] if submissions else None, "submission"),
        "display": text_view(row, "display"), "steps": calls, "ticket": row["ticket"], "invalid": invalid,
        "approvals": [fields(a, "status", "amountCents") for a in row["approvals"]],
        "refunds": row["refundCount"], "requests": len(turns),
        **{k: sum(t[k] for t in turns) for k in ("inputTokens", "outputTokens", "inferenceMs")},
    }


def build():
    """Use only the first frozen test split and its separate blinded text audit."""
    require(digest(PUBLISHED / "test.jsonl") == TEST_HASH, "Expected published test logs")
    quality, links, reviews, answers = load_reviews()
    rows = read_lines(PUBLISHED / "test.jsonl")
    expected = strict_json((PUBLISHED / "summary.json").read_bytes())
    summary = {"sha256": TEST_HASH, **summarize("test", rows)}
    require(expected["manifestSha256"] == digest(PUBLISHED / "manifest.json") and
            fingerprint(summary) == fingerprint(expected["test"]), "Model result or setup changed")
    attribution = audit(PUBLISHED)
    require(fingerprint(attribution) == fingerprint(strict_json((PUBLISHED / "attribution.json").read_bytes())),
            "Attribution report changed")
    documents = {}
    tickets = {c["id"]: fields(c, "id", "subject", "description", "group", "expectedAction",
                              "amountCents", "requiredCategory") for c in cases("test")}
    for number, ((case, arm), row) in enumerate(zip(schedule("test"), rows, strict=True), start=1):
        tickets[case["id"]][arm] = arm_view(case, arm, row, number, documents, links, reviews, answers)
    for ticket in tickets.values():
        beginnings = [[s for s in ticket[a]["steps"] if s["source"] == "bootstrap"] for a in ARMS]
        require(beginnings[0] == beginnings[1] == beginnings[2], "Initial evidence differs")
        ticket["initial"] = beginnings[0]
        for a in ARMS:
            ticket[a]["steps"] = [s for s in ticket[a]["steps"] if s["source"] != "bootstrap"]
    require(digest(PUBLISHED / "test.jsonl") == TEST_HASH, "Evidence changed during export")
    return {"tickets": list(tickets.values()), "documents": documents, "reviews": reviews,
            "totals": {a: fields(summary[a], "inputTokens", "outputTokens", "inferenceMs", "calls") for a in ARMS},
            "quality": fields(quality, "unique", "sameLabel", "flags", "testSha256", "blindSha256", "files")}


def render(payload):
    template = (HERE / "report.html").read_text(encoding="utf-8")
    require(template.count(MARKER) == 1, "Unexpected template marker")
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return template.replace(MARKER, encoded.replace("<", "\\u003c"))


def export(output):
    if output.exists() or output.is_symlink():
        raise FileExistsError("Use a new path. Refusing to overwrite an existing file.")
    page = render(build())
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as f:
        f.write(page)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New self-contained HTML file")
    args = parser.parse_args()
    try:
        export(args.output)
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.exit(1, f"Export failed ({exc}).\n")
    print("Replayed 72 saved trials and exported 24 paired diagnostic cases without model calls.")


if __name__ == "__main__":
    main()
