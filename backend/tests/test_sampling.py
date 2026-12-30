"""Exercise the actual draw and compare its analytic moments with enumeration."""
from fractions import Fraction
from itertools import combinations, product
import json
from pathlib import Path
import subprocess
import sys

import pytest

from review_queue.audit import batch
from review_queue.sampling import allocate, draw, estimate
from review_queue.sampling_metrics import metrics


def test_overlapping_requests_do_not_consume_extra_capacity():
    plan = draw([None, 1, 1, 0, 2, None, 3], 4, 2, 23)
    assert plan["supervisor"] == [1, 6]
    assert plan["focus"][0] == 4 and plan["focus"][1] in (2, 3)
    assert set(plan["random"]) <= {2, 3, 5, 7} - set(plan["focus"])
    a, b = plan["focus"]
    c, d = plan["random"]
    labels = {str(a): True, str(b): False, str(c): True, str(d): False}
    result = estimate(dict(reversed(plan.items())), labels)
    assert result["estimatedTotal"] == [5, 2]
    assert result["possibleTotal"] == [2, 3]
    for invalid in ({}, {**labels, "1": False}, {**labels, str(c): 1}):
        with pytest.raises(ValueError):
            estimate(plan, invalid)
    for altered in ([1, d], [a, c], [d, c], [float(c), d]):
        with pytest.raises(ValueError):
            estimate({**plan, "random": altered}, labels)


def test_no_random_observations_and_census_are_different():
    ranks = [None, 0, 1, 3]
    assert estimate(draw(ranks, 1, 0, 0), {"2": True})["estimatedTotal"] is None
    assert estimate(draw(ranks, 0, 0, 0), {})["possibleTotal"] == [0, 3]
    assert estimate(draw([None], 0, 0, 0), {})["estimatedTotal"] == [0, 1]
    labels = {"2": True, "3": False, "4": True}
    for reserve in (0, 1, 3, 5):
        result = estimate(draw(ranks, 5, reserve, 2), labels)
        assert result["estimatedTotal"] == [2, 1]
        assert result["possibleTotal"] == [2, 2]


@pytest.mark.parametrize("bad", [(0, 1, 0), (3, -1, 3), (False, 0, 4), (1, 0, -2), (1, 0, 2**53)])
def test_draw_rejects_invalid_budget_or_seed(bad):
    with pytest.raises(ValueError):
        draw([None, 3, 1], *bad)


def test_unreadable_unsubmitted_request_is_not_hidden_with_approvals():
    messages = [json.dumps({"text": "请退七元", "ceiling": 800, "pending": 0}),
                json.dumps({"text": "退6元4角", "ceiling": 800, "pending": 0})]
    plan = allocate(batch(messages, lambda req: None), 1, 0, 4)
    assert plan["tiers"][1] == -1 and plan["focus"] == [2]
    assert "七元" not in str(plan)


def test_rule_draw_and_annotation_cli_round_trip(tmp_path):
    here = Path(__file__).resolve().parents[1]
    lines = [
        json.dumps({"text": text, "ceiling": 1700, "pending": old}, ensure_ascii=False)
        for text, old in [("我想了解政策", 0), ("请帮我申请退款15元", 0), ("我已经提交", 1500)]
    ]
    p = subprocess.run(
        [sys.executable, "-B", "-m", "review_queue.audit", "--rules",
         "--slots", "1", "--reserve", "1", "--seed", "55"], cwd=here,
        input="\n".join(lines), text=True, capture_output=True, check=True, timeout=60,
    )
    assert not any(x in p.stdout + p.stderr for x in ["政策", "15元", "提交"])
    chosen = json.loads(p.stdout)
    assert chosen["supervisor"] == [3] and chosen["random"][0] in (1, 2)
    receipt, labels = tmp_path / "draw.json", tmp_path / "labels.json"
    receipt.write_text(p.stdout)
    labels.write_text(json.dumps({str(chosen["random"][0]): True}))
    check = [sys.executable, "-B", "-m", "review_queue.sampling", str(receipt), str(labels)]
    result = subprocess.run(check, cwd=here, capture_output=True, text=True, check=True, timeout=60)
    assert json.loads(result.stdout)["estimatedTotal"] == [2, 1]
    labels.write_text('{"1":true,"1":false}')
    invalid = subprocess.run(check, cwd=here, capture_output=True, text=True, timeout=60)
    assert invalid.returncode == 2 and not invalid.stdout


def test_finite_population_moments_include_the_cutoff_tie():
    # IDs 0..2 and 3..4 form two tiers. Enumerate every gold assignment,
    # admissible first draw and uniform residual subset, without simulation.
    for truth in product((0, 1), repeat=5):
        groups = [(3, sum(truth[:3])), (2, sum(truth[3:]))]
        for budget in range(1, 6):
            for reserve in range(budget+1):
                focus = budget - reserve
                found, weighted = [], []
                for first in combinations(range(5), focus):
                    if sum(i < 3 for i in first) != min(focus, 3):
                        continue
                    a = sum(truth[i] for i in first)
                    for extra in combinations(set(range(5)) - set(first), reserve):
                        b = sum(truth[i] for i in extra)
                        found.append(a + b)
                        if reserve:
                            weighted.append(a + Fraction((5-focus)*b, reserve))
                result = metrics(groups, budget, reserve)
                actual = Fraction(sum(found), len(found))
                assert result["found"] == actual
                assert result["naiveBias"] == 5*actual/budget - sum(truth)
                if reserve:
                    assert sum(weighted)/len(weighted) == sum(truth)
                    variance = sum((v-sum(truth))**2 for v in weighted)/len(weighted)
                    assert result["variance"] == variance
                else:
                    assert result["variance"] == (0 if budget == 5 else None)


def test_letter_diagnostic_keeps_pending_approvals_separate():
    from review_queue.letters import compare

    assert compare() == {
        "pairs": 576, "sameFirstLetter": 576, "stoppedAtLimit": 285,
        "1": {"alreadyPending": 1, "additional": 16},
        "4": {"alreadyPending": 1, "additional": 74},
    }


def test_selection_page_rebuilds_and_does_not_overwrite(tmp_path):
    from review_queue.selection_page import HERE, render

    page = render()
    assert (HERE / "selection.html").read_bytes() == page.encode("utf-8")
    target = tmp_path / "out.html"
    command = [sys.executable, "-B", "-m", "review_queue.selection_page", "--output", str(target)]
    subprocess.run(command, check=True, cwd=HERE.parent, timeout=60)
    assert target.read_bytes() == page.encode("utf-8")
    target.write_text("previous")
    attempt = subprocess.run(command, capture_output=True, cwd=HERE.parent, timeout=60)
    assert attempt.returncode != 0 and target.read_text() == "previous"
