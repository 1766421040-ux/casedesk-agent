"""Recompute the outcome and paired changes directly from application records."""
from collections import Counter

from decision_eval.adapter import decision
from decision_eval.score import inline, score as original
from local_eval.trial import require

ARMS = ("B", "live", "rules", "select", "quoted", "reverse")
CONTRASTS = (("B", "select"), ("B", "rules"), ("live", "rules"),
             ("rules", "select"), ("quoted", "select"), ("select", "reverse"))


def schedule(cases):
    for index, case in enumerate(cases):
        menus = ("reverse", "select") if index % 2 else ("select", "reverse")
        sequence = (*menus, "B") if (index // 2) % 2 else ("B", *menus)
        for arm in (*sequence, "quoted", "live", "rules"):
            yield case, arm


def score(case, row):
    app = original(case, row if row["arm"] == "B" else {**row, "arm": "demo"})
    matches = app["system"]
    if row["arm"] == "B":
        active = app["primary"]
    else:
        last = row["calls"][-1] if row["calls"] else None
        active = bool(matches and row["reason"] == "proposal_submitted"
                      and last and last["name"] == "submit_proposal" and last["source"] == "demo"
                      and last["status"] == "completed" and row["validChoice"] is not False
                      and decision(last["arguments"]["proposal"]) == decision(row["proposal"])
                      and inline(last["arguments"]["answer"], last["arguments"]["proposal"]))
    return {"checks": app["checks"], "system": matches, "explicit": active}


def compare(sets):
    return {
        f"{a}_to_{b}": {"gained": sorted(sets[b] - sets[a]), "lost": sorted(sets[a] - sets[b])}
        for a, b in CONTRASTS
    }


def control(row):
    """The quote ablation may change the reply text and nothing else."""
    calls = []
    for call in row["calls"]:
        if call["name"] == "submit_proposal" and call["arguments"]:
            call = {**call, "arguments": call["arguments"]["proposal"]}
        calls.append(call)
    remain = {k: v for k, v in row.items() if k not in {"arm", "calls", "turns", "answer", "validChoice"}}
    return {**remain, "calls": calls}


def summarize(cases, pairs, rows):
    require([(r["id"], r["arm"]) for r in rows] == [(c["id"], arm) for c, arm in schedule(cases)],
            "Incomplete grid")
    index = {arm: {r["id"]: r for r in rows if r["arm"] == arm} for arm in ARMS}
    require(all(score(c, r) == r["score"] for r, (c, _) in zip(rows, schedule(cases), strict=True)),
            "Score drift")
    changed = []
    for c in cases:
        key = c["id"]
        select, quoted, reverse = (index[a][key] for a in ("select", "quoted", "reverse"))
        require(control(select) == control(quoted), f"Quote control changed the decision: {key}")
        require(len(select["turns"]) == len(reverse["turns"]) == 1, "Missing menu calls")
        if select["topic"] != reverse["topic"]:
            changed.append(key)
        for name in ("quoted", "rules", "live"):
            require(not index[name][key]["turns"], "Unexpected model charge")
    winners = {}
    details = {}
    for arm, part in index.items():
        turns = [t for r in part.values() for t in r["turns"]]
        ok = winners[arm] = {k for k, r in part.items() if r["score"]["system"]}
        absent = [c["id"] for c in cases if c["expectedAction"] != "refund"]
        details[arm] = {
            "count": len(part), "system": len(ok),
            "explicit": sum(r["score"]["explicit"] for r in part.values()),
            "pairs": sum(a in ok and b in ok for a, b in pairs),
            "unexpectedApprovals": [k for k in absent if part[k]["approvals"]],
            "missingOrWrongApprovals": [k for k, r in part.items()
                                        if k not in absent and not r["score"]["checks"]["approvals"]],
            "refundCount": sum(r["refundCount"] for r in part.values()),
            "unparsed": sum(r.get("validChoice") is False for r in part.values()),
            "outcomes": dict(Counter(r["reason"] for r in part.values())),
            "supplementalQueries": sum(c["name"] == "search_policies" and c["source"] != "bootstrap"
                                       for r in part.values() for c in r["calls"]),
            "modelCalls": len(turns),
            **{k: sum(t[k] for t in turns) for k in ("inputTokens", "outputTokens", "inferenceMs")},
        }
    return {"arms": details, "systemChanges": compare(winners), "menuChanges": changed}
