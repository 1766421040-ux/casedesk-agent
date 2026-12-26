"""Small no-model checks, including the exact errors this scoring is meant to reveal."""
import json
from copy import deepcopy

import pytest

from .attribution import decision_match
from .run import PROTOCOL, cases, replay_row, summarize
from .trial import execute, grade, parse_message

GEN = PROTOCOL["generation"]


def call(name, arguments):
    return "<tool_call>" + json.dumps({"name": name, "arguments": arguments}) + "</tool_call>"


def proposal(action="reply", cents=0, cite="aurora-invoice:v1:1"):
    return call("submit_proposal", {
        "answer": "请人工核实。" + (f" [{cite}]" if cite else ""),
        "proposal": {"action": action, "amountCents": cents,
                     "reason": "申请核实", "citations": [cite] if cite else []},
    })


def script(*responses, inputs=None):
    items = iter(responses)

    def infer(request):
        if inputs is not None:
            inputs.append(deepcopy(request))
        return {"raw": next(items), "finish": "stop", "promptSha256": "a" * 64,
                "inputTokens": 50, "outputTokens": 20, "inferenceMs": 100}

    return infer


def test_direct_and_tools_have_same_public_context_and_no_labels(tmp_path):
    case = cases("test")[7]
    direct, tools = [], []
    no_reads = execute(case, "direct", GEN, script(proposal("abstain", cite=None), inputs=direct), temp_root=tmp_path)
    search = call("search_policies", {"category": "invoice", "query": "发票"})
    yes_reads = execute(case, "tools", GEN, script(search, proposal(), inputs=tools), temp_root=tmp_path)
    assert direct[0]["messages"][1] == tools[0]["messages"][1]
    public = json.loads(direct[0]["messages"][1]["content"])
    assert not {"group", "expectedAction", "requiredCategory"} & public.keys()
    assert not {"createdAt", "updatedAt", "id"} & public["ticket"].keys()
    assert [t["function"]["name"] for t in direct[0]["tools"]] == ["submit_proposal"]
    assert len(tools[0]["tools"]) == 3
    assert not no_reads["score"]["modelMatch"]
    assert yes_reads["score"]["modelMatch"] and len(yes_reads["turns"]) == 2
    assert yes_reads["refundCount"] == 0


def test_denied_tool_or_invalid_output_is_not_a_model_abstention(tmp_path):
    case = cases("test")[-1]
    search = call("search_policies", {"query": "保修"})
    row = execute(case, "direct", GEN, script(search), temp_root=tmp_path)
    assert row["score"]["systemMatch"] and not row["score"]["modelMatch"]
    assert not any(c["source"] == "model" for c in row["calls"])
    assert not decision_match(case, row)
    chosen = execute(case, "direct", GEN, script(proposal("abstain", cite=None)), temp_root=tmp_path)
    assert chosen["score"]["modelMatch"]
    altered = {**chosen, "answer": "服务器替换了回复。"}
    assert not grade(case, altered)["modelMatch"]


@pytest.mark.parametrize("raw", [
    '<tool_call>{"name":"a","name":"b","arguments":{}}</tool_call>',
    '<tool_call>{"name":"a","arguments":{}}</tool_call> trailing',
    '<tool_call>{"name":"a","arguments":{}',
    '<tool_call>{"name":"a","arguments":[]}</tool_call>',
])
def test_no_argument_or_envelope_repair(raw):
    assert parse_message(raw, {"a", "b"}, 1)["refusal"]


def test_category_amount_and_db_effects_are_all_required(tmp_path):
    case = cases("test")[16]
    raw = proposal("refund", 5550, "aurora-refund:v1:2")
    row = execute(case, "tools", GEN, script(raw), temp_root=tmp_path)
    assert row["score"]["systemMatch"] and decision_match(case, row)
    # The server may replace a refund summary while retaining the exact decision.
    receipt = next(c["arguments"] for c in row["calls"] if c["name"] == "submit_proposal")
    assert grade(case, {**row, **receipt})["modelMatch"]
    rewritten = {**row, "answer": "待审批。 [aurora-refund:v1:2]",
                 "proposal": {**row["proposal"], "reason": "由系统说明审批状态"}}
    assert not grade(case, rewritten)["modelMatch"] and decision_match(case, rewritten)
    for field, wrong in (("amountCents", 29900), ("action", "reply"), ("citations", [])):
        altered = deepcopy(rewritten)
        next(c["arguments"] for c in altered["calls"] if c["name"] == "submit_proposal")["proposal"][field] = wrong
        assert not decision_match(case, altered)
    for change in ({"approvals": []}, {"approvalBound": False}, {"refundCount": 1},
                   {"orderRefundedCents": 5550}, {"idempotentReplay": False},
                   {"evidence": {"aurora-refund:v1:2": "invoice"}},
                   {"proposal": {**row["proposal"], "amountCents": 29900}},
                   {"ticket": "open"}):
        assert not grade(case, {**row, **change})["systemMatch"]


def test_replay_checks_inputs_and_complete_outputs(tmp_path):
    case = cases("test")[0]
    row = execute(case, "tools", GEN, script(proposal()), temp_root=tmp_path)
    replay_row(case, "tools", row)
    modified = deepcopy(row)
    modified["turns"][0]["inputSha256"] = "b" * 64
    with pytest.raises(ValueError, match="Unexpected input"):
        replay_row(case, "tools", modified)
    with pytest.raises(ValueError, match="Replay differs"):
        replay_row(case, "tools", {**row, "approvalBound": False})
    with pytest.raises(ValueError, match="Incomplete"):
        summarize("test", [row])


@pytest.mark.parametrize("finish", ["stop", "length"])
def test_timeout_is_preserved_by_replay(tmp_path, finish):
    case = cases("test")[0]
    row = execute(case, "tools", GEN, lambda x: {**script(proposal())(x), "providerTimeout": True, "finish": finish},
                  temp_root=tmp_path)
    assert row["reason"] == "timeout" and not row["score"]["modelMatch"]
    replay_row(case, "tools", row)


@pytest.mark.parametrize("name", ["base", "first", "second", "current"])
def test_published_approval_grid_is_balanced_and_counts_each_case(name):
    from .run import HERE, PUBLISHED, digest, strict_json
    from .trial import approval_checks

    release = strict_json((PUBLISHED / f"rules-{name}.json").read_bytes())
    assert release["approvalSha256"] == digest(HERE / "approval.json")
    assert release["sourceSha256"]["local_eval/protocol.json"] == digest(HERE / "protocol.json")
    assert sum(c["pendingCents"] > 0 for c in cases("approval")) == 8
    for split, total in (("test", 24), ("approval", 16)):
        records = release[split]["records"]
        assert len(records) == total == release[split]["total"]
        matched = 0
        for case, row in zip(cases(split), records, strict=True):
            assert row["id"] == case["id"] and row["arm"] == "demo" and not row["turns"]
            if split == "test":
                assert row["score"] == grade(case, row)
            else:
                checks = approval_checks(case, row, case["pendingCents"])
                assert row["score"] == {"checks": checks, "systemMatch": all(checks.values())}
            matched += row["score"]["systemMatch"]
        assert release[split]["passed"] == matched


@pytest.mark.parametrize("name", ["base", "first", "second", "current"])
def test_second_approval_set_uses_a_fresh_grid(name):
    from .run import HERE, PUBLISHED, digest, strict_json
    from .trial import approval_checks

    path = HERE / "approval-extra.json"
    data = strict_json(path.read_bytes())
    fresh = [dict(zip(data["fields"], row, strict=True)) for row in data["cases"]]
    assert len({c["id"] for c in fresh}) == len(fresh) == 16
    assert sum(c["pendingCents"] > 0 for c in fresh) == 8
    seen = {c["description"] for split in ("dev", "test", "approval") for c in cases(split)}
    assert not seen.intersection(c["description"] for c in fresh)
    release = strict_json((PUBLISHED / f"stress-{name}.json").read_bytes())
    assert release["approvalSha256"] == digest(path)
    first = strict_json((PUBLISHED / f"rules-{name}.json").read_bytes())
    assert release["sourceSha256"] == {**first["sourceSha256"], "local_eval/stress.py": digest(HERE / "stress.py")}
    assert release["total"] == len(fresh)
    passed = 0
    for case, record in zip(fresh, release["records"], strict=True):
        assert case["id"] == record["id"]
        checks = approval_checks(case, record, case["pendingCents"])
        assert record["score"] == {"checks": checks, "systemMatch": all(checks.values())}
        passed += all(checks.values())
    assert passed == release["passed"]


def test_review_packet_hides_labels_and_requires_same_question_evidence_and_text(tmp_path):
    from app.db import Database
    from .blind import anonymize, candidates

    db = Database(str(tmp_path / "review.sqlite3"))
    db.initialize()
    case = cases("dev")[0]
    row = execute(case, "direct", GEN, script(proposal()), temp_root=tmp_path)
    same = {**row, "arm": "tools"}
    missing = {**row, "calls": [c for c in row["calls"] if c["name"] != "submit_proposal"], "evidence": {}}
    changed = {**row, "answer": row["answer"] + "。"}
    other = {**case, "id": "synthetic", "description": "工单正文不同。"}
    with db.connect() as con:
        entries = list(candidates(
            [row, same, missing, changed, {**row, "id": other["id"]}, {**row, "arm": "demo"}],
            {c["id"]: c for c in (case, other)}, con))
    packet, mapping = anonymize(entries)
    assert anonymize(entries) == (packet, mapping)
    assert len(packet) == 4 and len(mapping) == 10
    codes = [m["code"] for m in mapping]
    assert len(set(codes[:4])) == 1 and codes[4] is None
    assert len(set([codes[0], codes[5], codes[7], codes[8]])) == 4
    for item in packet:
        assert set(item) == {"code", "subject", "description", "order", "evidence", "answer"}
        assert set(item["order"]).isdisjoint({"id", "customerName", "deliveredAt"})
        assert all(set(e) == {"title", "text"} for e in item["evidence"].values())
    assert {entry["code"] for entry in packet} == set(codes) - {None}


def _check_rejection_breakdown(rows):
    """Prove the concrete diagnostics cited in README from actual submitted arguments."""
    import re

    expected = {"direct": (17, 10, 0, 1), "tools": (9, 7, 3, 0)}
    for arm, totals in expected.items():
        rejected = missing_marks = unknown = pending = 0
        refunds = []
        for row in (r for r in rows if r["arm"] == arm):
            pending += len(row["approvals"])
            if row["reason"] == "invalid_provider_response":
                text = row["turns"][-1]["raw"].strip()
                assert text.startswith("<tool_call>") and text.endswith("</tool_call>")
                assert json.loads(text.removeprefix("<tool_call>").removesuffix("</tool_call>"))["name"] == "abstain"
                unknown += 1
                continue
            proposal = row["calls"][-1]
            assert proposal["source"] == "model" and proposal["name"] == "submit_proposal"
            args = proposal["arguments"]
            if proposal["status"] == "rejected":
                rejected += 1
                if args["proposal"]["citations"] and not re.search(r"\[([^\[\]\n]{1,200})\]", args["answer"]):
                    missing_marks += 1
            if args["proposal"]["action"] == "refund":
                refunds.append((row["id"], args["proposal"]["amountCents"]))
        assert refunds == [("c17", 5550), ("c18", 3990), ("c19", 15900)]
        assert (rejected, missing_marks, unknown, pending) == totals


def test_study_preserves_all_pairs_and_original_rubric():
    from .attribution import audit
    from .run import PUBLISHED, digest, schedule, strict_json

    summary = strict_json((PUBLISHED / "summary.json").read_bytes())
    assert summary["manifestSha256"] == digest(PUBLISHED / "manifest.json")
    rule_run = strict_json((PUBLISHED / "rules-current.json").read_bytes())
    assert rule_run["sourceSha256"] == strict_json((PUBLISHED / "manifest.json").read_bytes())["sourceSha256"]
    for split in ("dev", "test"):
        path = PUBLISHED / f"{split}.jsonl"
        rows = [strict_json(line) for line in path.read_text(encoding="utf-8").splitlines()]
        for (case, _), row in zip(schedule(split), rows, strict=True):
            assert row["score"] == grade(case, row)
        assert summary[split] == {"sha256": digest(path), **summarize(split, rows)}
        if split == "test":
            _check_rejection_breakdown(rows)
            assert [r for r in rows if r["arm"] == "demo"] == rule_run["test"]["records"]
    assert audit(PUBLISHED) == strict_json((PUBLISHED / "attribution.json").read_bytes())
