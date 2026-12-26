import pytest

from .packet import anonymize
from .verify import check, classify


def test_alias_only_with_identical_evaluation_context():
    item = {"answer": "已签收。", "order": {"status": "delivered"}, "approvals": []}
    packet, mapping = anonymize([
        ({"id": "a", "arm": "A"}, item),
        ({"id": "a", "arm": "A_prime"}, item),
        ({"id": "b", "arm": "A"}, {**item, "order": {"status": "shipping"}}),
        ({"id": "a", "arm": "B"}, {**item, "approvals": [{"status": "pending"}]}),
        ({"id": "b", "arm": "B"}, None)])
    assert len(packet) == 3 and len(mapping) == 5
    assert mapping[0]["code"] == mapping[1]["code"]
    assert len({mapping[i]["code"] for i in (0, 2, 3)}) == 3
    assert mapping[-1]["code"] is None
    assert all(set(o) == set(item) | {"code"} for o in packet)


def test_only_two_supported_and_complete_reviews_count_as_consensus():
    packet = [{"code": "ABC", "answer": "配送需要三到五个工作日。"}]
    base = {"code": "ABC", "coverage": "full", "support": "grounded",
            "quote": "三到五个工作日", "why": "给出完整配送区间。"}
    good = check([base], packet)
    part = check([{**base, "coverage": "partial"}], packet)
    extra = check([{**base, "support": "extra"}], packet)
    assert classify(base, [good, good]) == "both"
    assert classify(base, [part, good]) == classify(base, [extra, good]) == "one"
    assert classify(base, [part, extra]) == "neither"
    assert classify({"code": None}, [good, good]) == "missing"
    for invalid in ([], [base, base], [{**base, "code": "DEF"}], [{**base, "support": "correct"}],
                    [{**base, "quote": "五个自然日"}], [{**base, "why": " "}] ):
        with pytest.raises(ValueError):
            check(invalid, packet)
