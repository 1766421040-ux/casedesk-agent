"""Small release checks. Full FastAPI/SQLite replay is available via decision_eval.run verify."""
from app.agent_tools import strict_json
from local_eval.trial import fingerprint
from .adapter import decision
from .run import DATA, EVIDENCE, LOCK, digest, load_cases, summary
from .session import ARMS, submission


def records():
    return [strict_json(line) for line in (EVIDENCE / "records.jsonl").read_bytes().splitlines()]


def test_published_grid_recomputes_all_scores_and_pairs():
    manifest = strict_json((EVIDENCE / "manifest.json").read_bytes())
    assert manifest["casesSha256"] == digest(DATA) and manifest["lockSha256"] == digest(LOCK)
    expected = strict_json((EVIDENCE / "summary.json").read_bytes())
    cases, pairs = load_cases(DATA)
    assert len(cases) == 36 and len(pairs) == 18
    assert summary(EVIDENCE, cases, pairs, records()) == expected


def test_replay_origin_read_history_and_decisions():
    index = {(r["id"], r["arm"]): r for r in records()}
    for cid in {k[0] for k in index}:
        original, replay, decision_only, rules = [index[cid, name] for name in ARMS]
        assert not replay["turns"] and not rules["turns"]
        reuse = replay["reuse"]
        assert reuse["sourceTurnsSha256"] == fingerprint(original["turns"])
        assert reuse["reused"] == len(original["turns"])
        reads = [[c for c in r["calls"] if c["name"] != "submit_proposal"] for r in (original, replay)]
        assert reads[0] == reads[1]
        a, p = submission(original), submission(replay)
        assert bool(a) == bool(p)
        if a and a["arguments"]:
            assert decision(a["arguments"]["proposal"]) == decision(p["arguments"]["proposal"])
        if not reuse["rendered"]:
            for field in ("status", "score", "ticket", "reason", "answer", "proposal", "calls", "approvals"):
                assert replay[field] == original[field]
        b = submission(decision_only)
        if b and b["arguments"]:
            assert decision_only["turns"][-1]["handling"] == "rendered"
            cited = b["arguments"]["proposal"]["citations"]
            assert len(cited) <= 2 and set(cited) <= set(decision_only["turns"][-1]["visible"])


def test_no_hidden_payment_or_extra_approval():
    for row in records():
        assert row["refundCount"] == row["orderRefundedCents"] == 0
        assert row["approvalBound"] and row["idempotentReplay"]
        assert len(row["approvals"]) <= 1
        if row["approvals"]:
            assert row["approvals"][0]["status"] == "pending"
            assert row["ticket"] == "awaiting_approval"
            assert row["approvals"][0]["amountCents"] == row["proposal"]["amountCents"]
