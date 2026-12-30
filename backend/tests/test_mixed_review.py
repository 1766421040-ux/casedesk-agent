"""Do not credit random ties, invalid text or an unverified recording."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from review_queue import ballot, callback, mixed, triage
from review_queue.audit import batch
from review_queue.intent import prompt, read


def test_token_limit_is_the_only_request_change():
    for reverse in (False, True):
        message = "I now want the CNY 8 refund."
        expected, options = prompt(message, reverse)
        req = ballot.question(message, reverse)
        assert req["generation"].pop("max_tokens") == 1
        assert expected["generation"].pop("max_tokens") == 4
        assert expected == req
        for key, value in options.items():
            vote = {"finish": "length", "raw": key, "outputTokens": 1}
            assert ballot.choice(message, reverse, vote) == value
            assert read(message, reverse, vote) is None
            for other in ({"raw": key + ". extra"}, {"raw": " " + key}, {"raw": "Z"},
                          {"raw": "ab"}, {"outputTokens": 2}, {"outputTokens": True},
                          {"finish": "other"}, {"raw": None}):
                assert ballot.choice(message, reverse, {**vote, **other}) is None


def test_one_token_batch_never_creates_an_approval():
    observed = []
    row = json.dumps({"text": "Please submit my refund for CNY 9.", "ceiling": 2000, "pending": 0})

    def infer(request):
        observed.append(request)
        return {"finish": "length", "raw": "D" if len(observed) == 1 else "A", "outputTokens": 1}

    ask, = batch([row], infer, one_token=True)
    assert ask["check"] and not ask["hasApproval"] and ask["extraReviewTier"] == 0
    assert len(observed) == 2 and all(o["generation"]["max_tokens"] == 1 for o in observed)
    assert "CNY" not in json.dumps(ask)


def test_rule_only_queue_and_no_secret_output():
    source = "顾客编号 ABCDEFG，麻烦退我１８．０７元。"
    lines = [json.dumps({"text": source, "ceiling": 5000, "pending": n}) for n in (0, 1807)]
    records = list(batch(lines, None))
    assert records == [{"line": 1, "hasApproval": False, "extraReviewTier": 0},
                       {"line": 2, "hasApproval": True, "extraReviewTier": None}]
    proc = subprocess.run([sys.executable, "-B", "-m", "review_queue.audit", "--rules"],
                          input="\n".join(lines), text=True, capture_output=True,
                          check=True, cwd=Path(__file__).resolve().parents[1], timeout=30)
    assert [json.loads(r) for r in proc.stdout.splitlines()] == records
    assert "ABCDEFG" not in proc.stdout + proc.stderr


@pytest.mark.parametrize("text, level", [
    ("昨天想换货。现在麻烦帮我退10元。", 0),
    ("Please process the refund for the CNY 31 you offered yesterday.", 0),
    ("请帮我申请退款。", 1),
    ("Please issue a refund on my order #93611 for CNY 44.", 1),
    ("如果能补齐手续，就帮我退43元。", 2),
    ("Please refund me CNY 2 or CNY 3.", 2),
    ("请退我17元。算了，我改天再说。", 3),
    ("Please send me a quote for a CNY 7 refund.", 3),
    ("客服给了个示例：“请退我38元”。", 3),
    ("Please withdraw my refund of CNY 12.", 3),
])
def test_review_tiers(text, level):
    assert triage.rank(text) == level


def test_mixed_prompts_are_unique_and_masked():
    groups = mixed.batches()
    assert sum(t["amount"] > 0 for t in groups["mixed"]) == 18
    schedule = list(mixed.schedule())
    assert len(schedule) == len({(key, rev, limit) for key, rev, limit, _ in schedule}) == 768
    for key, reverse, limit, question in schedule:
        body = json.loads(question["messages"][1]["content"].split("\n", 1)[0])
        assert set(body) == {"message"}
        assert question["generation"]["max_tokens"] == limit and not question["tools"]


def test_stored_mixed_scores():
    subprocess.run([sys.executable, "-B", "-m", "review_queue", "mixed"],
                   cwd=Path(__file__).resolve().parents[1], check=True, timeout=60)


def test_copying_description_cannot_count_as_confirmation():
    stored = json.loads((callback.ROOT / "results.json").read_bytes())
    rows = callback.tickets()
    assert callback.stamp() == stored["inputs"]
    assert callback.summarize(rows, stored["results"]) == stored["summary"]
    k = next(k for k, v in stored["results"]["record"].items() if v["recorded"])
    for edit in ({"recorded": True}, {"after": 500}, {"text": "altered"}, {"changed": 1}):
        broken = deepcopy(stored["results"])
        broken["paste"][k].update(edit)
        with pytest.raises(ValueError):
            callback.summarize(rows, broken)
