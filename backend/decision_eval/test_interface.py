"""These tests use scripted packets from the original pilot domain, never the new case labels."""
from copy import deepcopy

import pytest

from app.db import dumps
from local_eval.run import cases
from .adapter import decision, render, visible
from .run import ticket
from .score import score
from .session import execute, submission

BILL = "aurora-invoice:v1:1"
REFUND = "aurora-refund:v1:2"
CANDIDATE = {"action": "reply", "amountCents": 0, "citations": [BILL]}


def tool(name, args):
    return "<tool_call>" + dumps({"name": name, "arguments": args}) + "</tool_call>"


def native(choice=CANDIDATE, answer="补开票据需要另收费。"):
    return tool("submit_proposal", {"answer": answer, "proposal": {**choice, "reason": "示例理由"}})


def scripted(*messages, seen=None, finish="stop"):
    replies = iter(messages)

    def infer(data):
        if seen is not None:
            seen.append(deepcopy(data))
        return {"raw": next(replies), "finish": finish, "inputTokens": 10, "outputTokens": 20,
                "inferenceMs": 100, "promptSha256": "1" * 64}
    return infer


def test_counterfactual_keeps_all_prior_turns_and_all_three_decision_fields():
    case = cases("dev")[1]
    lookup = tool("search_policies", {"query": "工作日", "category": "shipping"})
    choice = {**CANDIDATE, "citations": ["aurora-shipping:v1:1"]}
    a = execute(ticket(case), "A", infer=scripted(lookup, native(choice)))
    assert a["reason"] == "proposal_rejected" and score(case, a)["selected"] and not score(case, a)["primary"]
    replay = execute(ticket(case), "A_prime", recorded=a)
    assert replay["reuse"]["rendered"] and replay["reuse"]["reused"] == 2 and not replay["turns"]
    assert a["calls"][:-1] == replay["calls"][:-1]
    assert decision(submission(replay)["arguments"]["proposal"]) == choice
    assert score(case, replay)["primary"] and score(case, replay)["replyQuotes"]["displayed"] == 1
    wrong = deepcopy(a)
    wrong["turns"][-1]["inputSha256"] = "3" * 64
    with pytest.raises(ValueError, match="different earlier turn"):
        execute(ticket(case), "A_prime", recorded=wrong)


@pytest.mark.parametrize("response,finish", [
    (native(), "length"), ("<tool_call>{", "stop"),
    (tool("abstain", {}), "stop"), (native({**CANDIDATE, "citations": ["invented"]}), "stop"),
    (native({**CANDIDATE, "citations": []}), "stop"),
    (tool("submit_proposal", {"action": "reply"}), "stop"),
])
def test_replay_cannot_repair_a_missing_or_invalid_selection(response, finish):
    case = cases("dev")[0]
    a = execute(ticket(case), "A", infer=scripted(response, finish=finish))
    replay = execute(ticket(case), "A_prime", recorded=a)
    assert not replay["reuse"]["rendered"] and replay["calls"] == a["calls"]
    assert score(case, a) == score(case, replay)
    assert not score(case, replay)["primary"]


def test_wrong_amount_is_rejected_by_the_real_tool_after_both_renderings():
    case = cases("test")[16]
    choice = {"action": "refund", "amountCents": 29900, "citations": [REFUND]}
    a = execute(ticket(case), "A", infer=scripted(native(choice)))
    for row in (execute(ticket(case), "A_prime", recorded=a),
                execute(ticket(case), "B", infer=scripted(dumps(choice)))):
        assert row["reason"] == "proposal_rejected" and not row["approvals"]
        assert decision(submission(row)["arguments"]["proposal"]) == choice
        assert not score(case, row)["primary"]


def test_b_only_the_visible_choices_change_after_a_read():
    case = cases("dev")[1]
    seen = []
    cid = "aurora-shipping:v1:1"
    lookup = tool("search_policies", {"query": "工作日", "category": "shipping"})
    response = tool("submit_proposal", {**CANDIDATE, "citations": [cid]})
    b = execute(ticket(case), "B", infer=scripted(lookup, response, seen=seen))
    schemas = [next(t["function"]["parameters"] for t in x["tools"]
                    if t["function"]["name"] == "submit_proposal")["properties"] for x in seen]
    assert schemas[0]["citations"]["maxItems"] == 0
    assert schemas[1]["citations"]["items"]["enum"] == [cid]
    assert all(set(schema) == set(CANDIDATE) for schema in schemas)
    assert all("expectedAction" not in dumps(x) and "requiredCategory" not in dumps(x) for x in seen)
    assert score(case, b)["primary"]
    assert execute(ticket(case), "B", recorded=b) == b
    with pytest.raises(ValueError, match="public ticket"):
        execute(case, "B", infer=scripted(response))


def test_b_does_not_accept_prose_extra_keys_or_hidden_choices():
    visible_one = {BILL: {"text": "只能显示此句。"}}
    assert render(CANDIDATE, visible_one)["answer"] == f"只能显示此句。 [{BILL}]"
    for modified in ({"citations": [REFUND]}, {"citations": [BILL, BILL]}, {"amountCents": False},
                     {"amountCents": 1.2}, {"answer": "保证到账"}, {"action": "abstain"}):
        with pytest.raises(ValueError):
            render({**CANDIDATE, **modified}, visible_one)
    case = cases("dev")[0]
    rejected = execute(ticket(case), "B", infer=scripted(native(answer=f"额外正文。 [{BILL}]")))
    assert not submission(rejected) and not score(case, rejected)["primary"]


def test_fallback_not_credited_and_template_cannot_hide_missing_approval():
    outside = cases("dev")[-1]
    refused = execute(ticket(outside), "B", infer=scripted(tool("abstain", {})))
    assert score(outside, refused)["system"] and not score(outside, refused)["primary"]
    active = execute(ticket(outside), "B", infer=scripted(
        dumps({"action": "abstain", "amountCents": 0, "citations": []})))
    assert score(outside, active)["primary"]
    case = cases("dev")[2]
    row = execute(ticket(case), "B", infer=scripted(tool("submit_proposal", {
        "action": "refund", "amountCents": 29900, "citations": [REFUND]})))
    assert score(case, row)["primary"] and score(case, row)["rewritten"]
    for edit in ({"approvals": []}, {"refundCount": 1}, {"orderRefundedCents": 29900},
                 {"ticket": "open"}, {"idempotentReplay": False}, {"approvalBound": False}):
        assert not score(case, {**row, **edit})["primary"]


def test_server_can_hide_an_otherwise_correct_quoted_reply():
    case = cases("test")[12]
    b = execute(ticket(case), "B", infer=scripted(tool("submit_proposal", CANDIDATE)))
    assert score(case, b)["primary"] and score(case, b)["rewritten"]
    assert score(case, b)["replyQuotes"] == {"selected": 1, "submitted": 1, "displayed": 0}


def test_invisible_superseded_and_expired_chunks_do_not_reappear():
    def part(key, ver=1):
        return {"chunkId": f"{key}v{ver}", "documentId": str(key), "version": ver}
    first = {"role": "user", "content": dumps({"evidence": [part(i) for i in range(8)]})}
    second = {"role": "tool", "content": dumps({"evidence": [part(4, 2), part(9)]})}
    assert set(visible([first, second])) == {"1v1", "2v1", "3v1", "5v1", "6v1", "7v1", "4v2", "9v1"}


def test_pair_validator_rejects_missing_or_duplicated_ids(tmp_path):
    from .run import load_cases
    from .session import PLAN

    sample = cases("dev")[0]
    fake = [{**sample, "id": f"pilot{i}", "group": f"g{i//6}"} for i in range(36)]
    pairs = [[a["id"], b["id"]] for a, b in zip(fake[::2], fake[1::2], strict=True)]
    path = tmp_path / "fixture.json"

    def read(pairing):
        path.write_text(dumps({"caseFields": PLAN["fields"], "pairs": pairing,
                               "test": [[c[k] for k in PLAN["fields"]] for c in fake]}))
        return load_cases(path)

    assert read(pairs) == (fake, pairs)
    for invalid in (pairs[:-1], pairs + [pairs[0]], [pairs[2], *pairs[1:]]):
        with pytest.raises(ValueError, match="exactly one"):
            read(invalid)


def test_a_prime_preserves_provider_timeout_and_makes_no_new_call():
    case = cases("dev")[0]
    row = execute(ticket(case), "A", infer=lambda x: {**scripted(native())(x), "providerTimeout": True})
    assert row["status"] == "failed" and row["reason"] == "timeout"
    replay = execute(ticket(case), "A_prime", recorded=row)
    assert replay["reason"] == "timeout" and not replay["reuse"]["rendered"] and not replay["turns"]
    assert not score(case, replay)["primary"]
    with pytest.raises(ValueError, match="must replay"):
        execute(ticket(case), "A_prime", infer=scripted(native()), recorded=row)


def test_summary_pairs_and_counterfactual_cost():
    from .score import schedule, summarize

    selected = [cases("dev")[0], cases("dev")[-1]]
    rows, originals = [], {}
    for case, arm in schedule(selected):
        choice = (CANDIDATE if case["orderId"] else
                  {"action": "abstain", "amountCents": 0, "citations": []})
        if arm == "A_prime":
            row = execute(ticket(case), arm, recorded=originals[case["id"]])
        elif arm == "demo":
            row = execute(ticket(case), arm)
        else:
            raw = native(choice) if arm == "A" else tool("submit_proposal", choice)
            row = execute(ticket(case), arm, infer=scripted(raw))
        row["score"] = score(case, row)
        if arm == "A":
            originals[case["id"]] = row
        rows.append(row)
    pairs = [[c["id"] for c in selected]]
    summary = summarize(selected, pairs, rows)
    assert summary["A"]["pairsBothPass"] == 0 and summary["B"]["pairsBothPass"] == 1
    assert summary["A_prime"]["modelCalls"] == summary["A_prime"]["inputTokens"] == 0
    assert summary["A_prime"]["reusedTurns"] == 2
    with pytest.raises(ValueError, match="Incomplete"):
        summarize(selected, pairs, rows[:-1])
