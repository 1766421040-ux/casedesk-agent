"""Check that archived votes, per-case state and the public replay stay consistent."""
import json
import subprocess
import sys

import pytest

from decision_eval.run import EVIDENCE
from decision_eval.session import ARMS
from .export import SLOT, export, render
from .packet import HERE, build, lines
from .verify import verify


def test_static_design(tmp_path):
    source = HERE.parents[1]
    subprocess.run([sys.executable, "-B", str(HERE / "check_static.py"), "--source-root", str(source)],
                   check=True, cwd=tmp_path, timeout=15)


def test_aliases_and_archived_votes():
    report = verify()
    packet, aliases, policy, *_ = build()
    assert len(policy) == 5
    assert len(aliases) == 144
    assert len(packet) == report["unique"] == sum(report["uniqueVotes"].values())
    expected_fields = {"code", "subject", "description", "order", "approvals", "refundCount",
                       "orderRefundedCents", "required", "forbidden", "answer"}
    assert all(set(row) == expected_fields for row in packet)
    for name in ("a", "b"):
        votes = lines(HERE / f"review-{name}.jsonl")
        assert len(votes) == len(packet)
        assert {k["code"] for k in votes} == {k["code"] for k in packet}
    for key in ("coverage", "support", "bothLabels"):
        assert 0 <= report["agreement"][key] <= report["unique"]


def test_offline_replay_matches_all_arms(tmp_path):
    assert "</script><b>" not in render({"answer": "</script><b>"})
    path = tmp_path / "review" / "archive.html"
    export(path)
    page = path.read_text(encoding="utf-8")
    assert SLOT not in page
    assert page == (HERE.parents[1] / "docs" / "decisions.html").read_text(encoding="utf-8")
    data = json.loads(page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0])
    cases = {c["id"]: c for c in data["tickets"]}
    assert len(cases) == len(data["tickets"]) == 36
    assert all(cases[c["pair"]]["pair"] == c["id"] for c in cases.values())
    assert all(set(c["arms"]) == set(ARMS) for c in cases.values())
    with pytest.raises(FileExistsError):
        export(path)
    report = verify()
    original = json.loads((EVIDENCE / "summary.json").read_bytes())
    for arm in ARMS:
        group = [case["arms"][arm] for case in cases.values()]
        assert sum(r["joint"] for r in group) == report[arm]["systemAndBoth"]
        assert sum(r["primary"] for r in group) == original[arm]["primary"]
        assert sum(r["system"] for r in group) == original[arm]["system"]
        assert sum(r["requests"] for r in group) == original[arm]["modelCalls"]
        assert sum(r["refundCount"] for r in group) == original[arm]["refunds"]
        for k in ("inputTokens", "outputTokens"):
            assert sum(r[k] for r in group) == original[arm][k]
        for row in group:
            votes = row["reviews"]
            assert len(votes) == (2 if row["answer"].strip() else 0)
            assert all(v["quote"] in row["answer"] for v in votes)
            success = votes and all(v["coverage"] == "full" and v["support"] == "grounded" for v in votes)
            assert row["joint"] == bool(row["system"] and success)
    for case in cases.values():
        a, replay = case["arms"]["A"], case["arms"]["A_prime"]
        assert replay["requests"] == replay["inputTokens"] == replay["outputTokens"] == 0
        assert a["reads"] == replay["reads"]
        assert not a["rendered"]
        if a["submitted"]:
            assert a["submitted"]["proposal"] == replay["submitted"]["proposal"]
