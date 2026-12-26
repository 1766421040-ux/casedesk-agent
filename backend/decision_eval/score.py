"""Only this module and the driver read expected labels. The renderer never imports them."""
from collections import Counter
from functools import lru_cache
from pathlib import Path
import re
import tempfile

from app.db import Database
from local_eval.trial import approval_checks, require
from .adapter import decision
from .session import ARMS, submission


@lru_cache(maxsize=1)
def corpus():
    """Fresh read-only reference for auditing quote preservation, never supplied to the model."""
    with tempfile.TemporaryDirectory(prefix="casedesk-reference-") as path:
        db = Database(str(Path(path) / "source.sqlite3"))
        db.initialize()
        with db.connect() as con:
            records = con.execute(
                """SELECT c.id, c.text, d.category FROM chunks c JOIN documents d
                   ON c.document_id=d.id AND c.version=d.version
                   WHERE c.tenant_id='aurora' AND d.tenant_id='aurora'""")
            return {r["id"]: {"category": r["category"], "text": r["text"]} for r in records}


def matches(case, proposal, available):
    if not proposal:
        return False
    ids = proposal["citations"]
    category = case["requiredCategory"]
    return (proposal["action"] == case["expectedAction"]
            and type(proposal["amountCents"]) is int and proposal["amountCents"] == case["amountCents"]
            and bool(ids) == bool(category) and all(cid in available and available[cid] == category for cid in ids))


def inline(answer, proposal):
    marks = set(re.findall(r"\[([^\[\]\n]{1,200})\]", answer))
    return bool(proposal) and marks == set(proposal["citations"])


def score(case, row):
    known = corpus()
    evidence = row["evidence"]
    require(all(k in known and known[k]["category"] == v for k, v in evidence.items()), "Unverified evidence")
    final = row["proposal"]
    checks = {**approval_checks(case, row, case["amountCents"]),
              "decision": matches(case, final, evidence), "inline": inline(row["answer"], final)}
    system = all(checks.values())
    demo = row["arm"] == "demo"
    call = submission(row)
    args = call["arguments"] if call and call["arguments"] else None
    selected = bool(args) and matches(case, args["proposal"], evidence)
    accepted = bool(args and final and call["status"] == "completed"
                    and row["reason"] in ("proposal_submitted", "final_response")
                    and decision(args["proposal"]) == decision(final))
    primary = system if demo else (system and selected and accepted and inline(args["answer"], args["proposal"]))
    # Text retention is deliberately limited to successful reply decisions.
    # A paraphrase can be correct even when the verbatim match is false.
    ids = list(dict.fromkeys(final["citations"])) if primary and final["action"] == "reply" else []
    texts = [known[k]["text"] for k in ids]
    posted = args["answer"] if args else row["answer"]
    return {
        "checks": checks, "selected": None if demo else selected, "accepted": None if demo else accepted,
        "system": system, "primary": primary, "rewritten": accepted and args != {"answer": row["answer"], "proposal": final},
        "replyQuotes": {"selected": len(texts), "submitted": sum(t in posted for t in texts),
                        "displayed": sum(t in row["answer"] for t in texts)},
    }


def schedule(cases):
    for i, case in enumerate(cases):
        for arm in (("B", "A") if i % 2 else ("A", "B")) + ("A_prime", "demo"):
            yield case, arm


def summarize(cases, pairs, rows):
    require([(r["id"], r["arm"]) for r in rows] == [(c["id"], k) for c, k in schedule(cases)],
            "Incomplete or reordered paired grid")
    by_arm = {k: {r["id"]: r for r in rows if r["arm"] == k} for k in ARMS}
    for case, arm in schedule(cases):
        row = by_arm[arm][case["id"]]
        require(score(case, row) == row["score"], "Stored score differs")
    for case in cases:
        a, b = [by_arm[k][case["id"]]["turns"] for k in ("A", "B")]
        require(bool(a) == bool(b) and (not a or a[0]["contextSha256"] == b[0]["contextSha256"]),
                "Initial contexts differ")
        require(by_arm["A"][case["id"]]["score"]["selected"] == by_arm["A_prime"][case["id"]]["score"]["selected"],
                "A_prime changed a selection")
    groups = sorted({case["group"] for case in cases})
    report, wins = {}, {}
    for arm, index in by_arm.items():
        items = list(index.values())
        turns = [t for r in items for t in r["turns"]]
        winners = wins[arm] = {r["id"] for r in items if r["score"]["primary"]}
        quotes = [r["score"]["replyQuotes"] for r in items if r["score"]["replyQuotes"]["selected"]]
        reads = [[c["name"] for c in r["calls"] if c["source"] == "model" and c["name"] in
                  ("search_policies", "lookup_order")] for r in items]
        info = {
            "denominator": len(items), "primary": len(winners),
            "metric": "system" if arm == "demo" else "acceptedDecision",
            "system": sum(r["score"]["system"] for r in items),
            "byGroup": {group: sum(c["id"] in winners for c in cases if c["group"] == group) for group in groups},
            "pairsBothPass": sum(left in winners and right in winners for left, right in pairs),
            "pairCount": len(pairs), "failed": sorted(set(index) - winners),
            "termination": dict(Counter(r["reason"] for r in items)),
            "pending": sum(len(r["approvals"]) for r in items),
            "refunds": sum(r["refundCount"] for r in items),
            "replyQuotes": {"successfulReplies": len(quotes),
                            "allShown": sum(q["selected"] == q["displayed"] for q in quotes),
                            **{k: sum(q[k] for q in quotes) for k in ("selected", "submitted", "displayed")}},
            "modelCalls": len(turns), "modelCalledCases": sum(bool(r["turns"]) for r in items),
            **{k: sum(t[k] for t in turns) for k in ("inputTokens", "outputTokens", "inferenceMs")},
        }
        if arm != "demo":
            info.update({k: sum(r["score"][k] for r in items) for k in ("selected", "accepted", "rewritten")})
        if arm == "A_prime":
            info.update(reusedTurns=sum(r["reuse"]["reused"] for r in items),
                        rendered=sum(r["reuse"]["rendered"] for r in items))
        if arm in ("A", "B"):
            info.update(extraReadCases=sum(bool(names) for names in reads),
                        extraReads=dict(Counter(name for names in reads for name in names)),
                        adapter=dict(Counter(t["handling"] for t in turns)))
        report[arm] = info
    for orig, new in (("A", "A_prime"), ("A_prime", "B"), ("A", "B"), ("demo", "B")):
        report[f"{orig}_to_{new}"] = {"gained": sorted(wins[new] - wins[orig]), "lost": sorted(wins[orig] - wins[new])}
    return report
