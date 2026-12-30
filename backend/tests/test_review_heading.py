"""The title can veto a proposal. It cannot supply a price or a request."""
import pytest

from assist.amount import partial_heading, refund_request
from assist.heading import conflict
from review_queue import heading


def request(subject, description):
    return refund_request({"subject": subject, "description": description, "orderId": "AURORA-1001"})


@pytest.mark.parametrize("title", ["退一部分", "本次只退一部分", "退一小部分货款", "这单仅申请退回一部分钱"])
def test_bare_scope_needs_exact_amount_in_body(title):
    assert partial_heading(title) == "部分退款"
    assert request(title, "请申请部分退款26.05元。").cents == 2605
    for message in ("请帮我申请退款。", "可以退款26.05元吗？", "请申请全额退款159元。", "我不退了。"):
        assert request(title, message).mode not in ("full", "request", "exact")


@pytest.mark.parametrize("title", [
    "不用退我钱了", "先不要送审", "退一部分，算了", "取消退款", "先不退一部分",
    "如果我退一部分", "退一部分 12 元", "AURORA-1002 退一部分", "只退5元",
])
def test_normalization_does_not_discard_disagreement(title):
    assert partial_heading(title) == title
    assert request(title, "请给我申请退款26.50元。").mode not in ("full", "request", "exact")


@pytest.mark.parametrize("keep", ["我不寄回了", "我留下", "我自己留着", "无需退货"])
def test_physical_return_is_distinct_from_money(keep):
    send = "商品我会寄回去"
    assert conflict(keep, send) and conflict(send, keep)
    assert not conflict(keep, keep)
    assert not conflict(send, send)
    assert not conflict(keep, "请申请部分退款。")


def test_both_heading_trials_recompute():
    data = heading.report(heading.REPORT)
    for split, batch in data["sets"].items():
        summary = batch["summary"]
        assert summary["tickets"] == 48 and summary["requests"] == 24
        assert summary["guarded"]["unexpected"] == summary["guarded"]["wrongAmount"] == 0
        assert summary["guarded"]["missed"] > 0
        assert not summary["guarded"]["lost"] and not summary["partial"]["lost"]
        if split == "later":
            assert summary["initialDisputed"] == ["q03y", "q08y"]
            assert summary["initialAgreedCorrect"]["guarded"] == 36
            assert not summary["disputed"]
            assert summary["guarded"]["correct"] == summary["guarded"]["agreedCorrect"] == 38
            for mode in heading.MODES:
                assert batch["receipts"][mode]["q03y"] == ["refund", 15900, "full"]
                assert batch["defaultSeedChanges"][mode] == {"q03y": ["abstain", 0, "full"]}
        else:
            assert not any(batch["defaultSeedChanges"].values())
