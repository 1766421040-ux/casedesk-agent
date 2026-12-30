"""Keep the read-only audit separate from the approval and payment paths."""
from fractions import Fraction
from itertools import combinations, product
import json
from pathlib import Path
import subprocess
import sys

import pytest

from review_queue import capacity
from review_queue.audit import audit, batch, parse_line
from review_queue.binding import binding
from review_queue.experiment import DATA, SPLITS, inventory
from review_queue.intent import candidates, prompt, read, recommendation, route
from review_queue.score import counts, coverage, service_counts

NONE = ("none", 0)
ALL = ("full", 0)
REQUEST = ("request", 0)
EXACT = ("exact", 5550)


def test_candidates_are_literal_cents_not_arithmetic():
    assert candidates("现申请 55.50 元，报价是 ￥57，之前提过55.5块。") == (5550, 5700)
    assert candidates("20分钟、6期、300天、80 分、0.01元") == (80, 1)
    # Preserve this miss in the published reader, then exercise the CLI fix.
    assert candidates("20分钟，6期，300天，80 分，0.01元") == ()
    messages = []
    def inspect_menu(request):
        messages.append(request["messages"][1]["content"])
        return {"finish": "stop", "raw": "A"}
    audit("20分钟，6期，300天，80 分，0.01元", 15900, 0, inspect_menu)
    assert len(messages) == 2 and all("80 分）" in x and "1 分）" in x for x in messages)
    assert audit("20元35分", 15900, 0, lambda _: pytest.fail())["reason"] == "composite"
    assert candidates("USD 1,100.65 or 123.456元 / -53元 / 0元 / 1984") == ()
    assert candidates("RMB8.2 and CNY 0.7 or 50 yuan") == (820, 70, 5000)
    # Even a price that describes the old offer stays in the menu.
    assert candidates("历史报价 25 元，现在只退 75 分。") == (2500, 75)


def test_personal_details_stay_in_the_local_input_only():
    text = "只申请退款55.50元。\n备注 PRIVATE"
    modes = []
    for reverse in (False, True):
        request, choices = prompt(text, reverse)
        assert request["tools"] == [] and request["generation"]["temperature"] == 0
        raw, _ = request["messages"][1]["content"].split("\n", 1)
        assert json.loads(raw) == {"message": text}
        modes.append(list(choices.values()))
        for letter, action in choices.items():
            assert read(text, reverse, {"raw": letter + "\n", "finish": "stop"}) == action
        for reply in ("", "A B", "A.", "a", "I", "Z", "B\nA"):
            assert read(text, reverse, {"raw": reply, "finish": "stop"}) is None
        assert read(text, reverse, {"raw": "A", "finish": "length"}) is None
    assert modes[0] == modes[1][::-1]
    assert modes[0] == [NONE, REQUEST, ALL, EXACT]
    assert recommendation(EXACT, 1) is None
    assert recommendation(ALL, 29900) == recommendation(REQUEST, 29900) == 29900
    assert route(29900, ALL, REQUEST, 29900) == "unstable"


@pytest.mark.parametrize("a,b,recorded,expected", [
    (NONE, NONE, 0, "same_amount"), (NONE, NONE, 10, "check_permission"),
    (EXACT, EXACT, 0, "check_missed_request"), (EXACT, EXACT, 5550, "same_amount"),
    (EXACT, EXACT, 100, "check_amount"), (EXACT, REQUEST, 0, "unstable"),
    (None, REQUEST, 0, "invalid"), (ALL, None, 10, "invalid"),
    (("exact", 30001), ("exact", 30001), 0, "outside_limit"),
])
def test_advice_cannot_apply_or_correct(a, b, recorded, expected):
    assert route(recorded, a, b, 29900) == expected


def test_audit_cli_logic_uses_only_the_body():
    rows = [{"text": "PRIVATE 只退55.50元", "ceiling": 15900, "pending": cents}
            for cents in (0, 5550, 1000)]
    seen = []

    def infer(req):
        seen.append(req)
        return {"raw": "D" if len(seen) % 2 else "A", "finish": "stop"}

    out = list(batch(map(json.dumps, rows), infer))
    assert len(seen) == 6
    assert seen[::2] == [seen[0]]*3 and seen[1::2] == [seen[1]]*3
    assert [r["reason"] for r in out] == ["check_missed_request", "same_amount", "check_amount"]
    assert [r["extraReviewTier"] for r in out] == [0, None, None]
    assert "PRIVATE" not in json.dumps(out)
    assert audit("退款", 10000, 0, lambda _: {})["check"]
    long = " ".join(f"{i}元" for i in range(1, 25))
    assert audit(long, 10000, 0, lambda _: pytest.fail())["reason"] == "too_many_prices"


@pytest.mark.parametrize("raw", ["true", "{}", '{"text":"a","text":"b","ceiling":0,"pending":0}',
                                  '{"text":" ","ceiling":0,"pending":0}', '{"text":"hi","ceiling":1,"pending":2}',
                                  '{"text":"hi","ceiling":10,"pending":true}',
                                  '{"text":"hi","ceiling":null,"pending":0}',
                                  '{"text":"hi","ceiling":100.0,"pending":0}',
                                  '{"text":"hi","ceiling":NaN,"pending":0}'])
def test_bad_inputs_fail_before_inference(raw):
    with pytest.raises(ValueError):
        parse_line(raw)
    with pytest.raises(ValueError, match="line 1"):
        list(batch([raw], lambda _: pytest.fail()))


def test_service_and_review_are_different_counts():
    rows = [{"id": str(i), "ceiling": 100, "amount": x} for i, x in enumerate([100, 0, 100, 0])]
    amounts = {"0": 0, "1": 50, "2": 50, "3": 0}
    assert counts(rows, amounts) == {
        "correct": 1, "pairs": 0, "unexpected": 1, "wrongAmount": 1, "missed": 1, "invalid": 0}
    audit = coverage(rows, amounts, {k: "same_amount" if k == "0" else "unstable" for k in amounts})
    assert audit["caught"] == 2 and audit["missedIds"] == ["0"] and audit["unnecessary"] == 1
    assert amounts["0"] == 0
    with pytest.raises(ValueError):
        service_counts(rows, {"queue": {}, "neutral": {}})


def test_budget_expectation_and_bounds_against_all_draws():
    for n, m in product(range(5), repeat=2):
        for e, f in product(range(n+1), range(m+1)):
            a, b = [1]*e+[0]*(n-e), [1]*f+[0]*(m-f)
            for budget in range(n+m+2):
                result = capacity.at_budget([(n, e), (m, f)], budget)
                draws = [sum(x)+sum(y) for x in combinations(a, min(n, budget))
                         for y in combinations(b, max(0, min(m, budget-n)))]
                assert result["checked"] == min(n+m, budget)
                assert result["min"] == min(draws) and result["max"] == max(draws)
                assert Fraction(*result["expected"]) == Fraction(sum(draws), len(draws))
    for args in [([(2, 3)], 1), ([(2, -1)], 1), ([], -1), ([], True)]:
        with pytest.raises(ValueError):
            capacity.at_budget(*args)


def test_priority_does_not_depend_on_the_answer():
    row = dict(description="请退款 55.50 元", id="x", ceiling=8000)
    receipts = {"x": ["reply", 0, "inquiry"]}
    votes = {"x": {"first": EXACT, "second": NONE}}
    for label in (0, 5550):
        result = capacity.compare([{**row, "amount": label}], receipts, votes)
        assert result["double"]["tiers"] == [[1, 1, int(bool(label))]]
    assert capacity.priority("?", 200, None, None)["double"] == 2
    assert capacity.priority("?", 200, ALL, REQUEST)["double"] == 0


def test_sets_and_snapshot_are_separate():
    rows = inventory()
    assert len(rows) == 192 and len(binding()) == 48
    for action in ("binding", "score"):
        subprocess.run([sys.executable, "-B", "-m", "review_queue", action],
                       check=True, timeout=60, cwd=DATA.parents[1])


def test_published_budget_and_viewer(tmp_path):
    protocol = json.loads((DATA / "budget-protocol.json").read_bytes())
    result = capacity.results()
    assert result == json.loads((DATA / "capacity.json").read_bytes())
    assert protocol["budget"] == 16 and protocol["plan"] == result["plan"]
    assert protocol["script"] == result["policies"]
    assert protocol["serviceResults"] == capacity.digest(DATA / "apps.json")
    assert protocol["seal"] == capacity.digest(DATA.parent / "lock.json")
    for split in SPLITS:
        methods = result["splits"][split]
        eligible = {sum(t[1] for t in m["tiers"]) for m in methods.values()}
        errors = {sum(t[2] for t in m["tiers"]) for m in methods.values()}
        assert len(eligible) == len(errors) == 1
    dest = tmp_path / "queue.html"
    command = [sys.executable, "-B", "-m", "review_queue", "export", "--output", str(dest)]
    subprocess.run(command, cwd=DATA.parents[1], check=True, timeout=60)
    assert dest.read_bytes() == (DATA.parent / "demo.html").read_bytes()
    assert subprocess.run(command, cwd=DATA.parents[1], capture_output=True, timeout=60).returncode != 0
