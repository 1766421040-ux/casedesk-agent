"""The checks here validate accounting and traceability, not the truth of a review."""
import pytest

from .verify import check, compare, stats, verify


def test_release_rebuilds_from_blind_codes_and_sqlite():
    result = verify()
    assert sum(result["flags"].values()) == result["unique"]
    assert sum(result["judgmentPairs"].values()) == result["unique"]
    for arm in ("direct", "tools"):
        for group in result[arm].values():
            assert group["available"] + len(group["missing"]) == group["total"] == 24
            assert group["bothFlag"] + group["onlyOneFlags"] <= group["available"]


def test_quotes_and_codes_must_match():
    a = {"code": "a", "label": "extra", "quote": "一定能退", "why": "没有退款保证"}
    text = {"a": "一定能退钱。"}
    assert check([a], text) == {"a": "extra"}
    for rows in ([], [a, a], [{**a, "quote": "一定能退。"}], [{**a, "quote": ""}],
                 [{**a, "label": "unknown"}], [{**a, "code": "b"}], [{**a, "why": "  "}]):
        with pytest.raises(ValueError):
            check(rows, text)


def test_coincident_flags_need_not_agree_on_the_subtype():
    assert compare("extra", "conflict") == "both"
    assert compare("clear", "conflict") == compare("extra", "unclear") == "split"
    assert compare("unclear", "clear") == "neither"
    entries = [{"id": str(i), "arm": "direct", "code": k} for i, k in enumerate(("a", None, "b"))]
    decisions = {(t, "direct"): ["systemMatch"] for t in ("0", "1", "2")}
    result = stats(entries, decisions, [{"a": "extra", "b": "clear"}, {"a": "conflict", "b": "extra"}])
    assert result["available"] == 2 and result["missing"] == ["1"]
    assert result["amongMatches"]["systemMatch"] == {"available": 2, "bothFlag": 1}
    assert result["onlyOneFlags"] == 1
