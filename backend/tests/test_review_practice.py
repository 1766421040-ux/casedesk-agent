"""Cross-check the eight-ticket exercise against the original synthetic records."""
from collections import Counter
from itertools import combinations, product
import json
import subprocess
import sys

from review_queue.practice import HERE, SOURCE, exercise, render
from review_queue.sampling import draw, estimate
from review_queue.triage import rank


def test_sample_uses_published_receipts_and_truth_only_after_drawing():
    sample = exercise()
    rows = json.loads((SOURCE / "tickets.json").read_bytes())
    receipts = json.loads((SOURCE / "apps.json").read_bytes())["receipts"]
    pool = [row for row in rows if receipts[row["id"]][0] != "refund"]
    lookup = {r["id"]: r for r in pool}
    assert len(lookup) == sample["population"] == 90
    assert len({item["id"] for item in sample["items"]}) == 8
    for item in sample["items"]:
        row = lookup[item["id"]]
        assert (item["text"], item["order"]) == (row["body"], "AURORA-" + row["order"])
        assert (item["yes"], item["cents"]) == (row["cents"] > 0, row["cents"])
    plan = draw([rank(r["body"]) for r in pool], 8, 2, 42)
    for group in ("focus", "random"):
        assert {i["id"] for i in sample["items"] if i["group"] == group} == {
            pool[n - 1]["id"] for n in plan[group]
        }
    for answers in product((False, True), repeat=8):
        labels = dict(zip(map(str, plan["focus"] + plan["random"]), answers, strict=True))
        observed = estimate(plan, labels)
        assert observed["estimatedTotal"] == [sum(answers[:6]) + 42 * sum(answers[6:]), 1]


def test_enumerate_every_possible_draw_from_the_remainder():
    sample = exercise()
    rows = json.loads((SOURCE / "tickets.json").read_bytes())
    receipts = json.loads((SOURCE / "apps.json").read_bytes())["receipts"]
    pool = {r["id"]: r["cents"] > 0 for r in rows if receipts[r["id"]][0] != "refund"}
    focused = [r for r in sample["items"] if r["group"] == "focus"]
    assert sum(pool.values()) == sample["truth"] == 12
    a = sum(pool.pop(row["id"]) for row in focused)
    counts = Counter(sum(pair) for pair in combinations(pool.values(), 2))
    assert sum(counts.values()) == 3486 and len(pool) == 84
    assert sample["distribution"] == [
        {"b": b, "ways": counts[b], "total": 3486, "estimate": a + 42 * b} for b in range(3)
    ]
    assert sum(d["ways"] * d["estimate"] for d in sample["distribution"]) == 3486 * 12


def test_published_practice_page_matches_the_generator_and_keeps_existing_files(tmp_path):
    generated = render()
    assert generated.encode() == (HERE / "practice.html").read_bytes()
    page = tmp_path / "publish.html"
    page.write_text("in use", encoding="utf-8")
    command = [sys.executable, "-B", "-m", "review_queue.practice", "--output", str(page)]
    failed = subprocess.run(command, cwd=HERE.parent, capture_output=True, timeout=15)
    assert failed.returncode and page.read_text(encoding="utf-8") == "in use"
