"""Read-only second look at messages with an observed approval amount.

Input is one JSON object per line. Nothing here creates or cancels an
application. No customer identifiers, text or model completions are emitted.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import unicodedata

from app.agent_tools import strict_json
from app.db import dumps
from local_eval.run import PUBLISHED, describe_model, worker
from local_eval.trial import require
from . import ballot, triage
from .capacity import priority
from .intent import candidates, prompt, read, route

REASONS = {
    "check_missed_request": "可能漏建申请，请核对客户当前是否要求办理。",
    "check_permission": "已建申请，但留言可能没有授权。请核对原话。",
    "check_amount": "读到的金额与待审金额不同，请核对分、元和改口。",
    "unstable": "选项换序后判断不同，请核对本次诉求和金额。",
    "outside_limit": "读到的金额超过给定上限，请核实申请与可退余额。",
    "invalid": "未取得两次有效判断，请人工核实。",
    "same_amount": "没有发现建单或金额分歧。已建单仍需主管核实。",
    "composite": "复合金额不能拆成两笔，请核对完整金额。",
    "too_many_prices": "候选金额过多，请人工阅读原文。",
}


def parse_line(raw):
    row = strict_json(raw)
    require(type(row) is dict and set(row) == {"text", "ceiling", "pending"}, "Unexpected fields")
    require(type(row["text"]) is str and 0 < len(row["text"].strip()) <= 8000
            and type(row["pending"]) is int and type(row["ceiling"]) is int
            and 0 <= row["pending"] <= row["ceiling"] <= 50000, "Invalid input or amount in cents")
    return row["text"], row["ceiling"], row["pending"]


def audit(message, ceiling, pending, infer, *, one_token=False):
    """Transport-independent interface. The reader sees only text and candidate actions."""
    require(type(message) is str and 0 < len(message.strip()) <= 8000
            and type(pending) is int and type(ceiling) is int and 0 <= pending <= ceiling <= 50000,
            "Expected a bounded service message and nonnegative in-limit integer cents")
    # The experiment reader treated a comma as a possible thousands mark
    # even after words. Separate it only when it cannot be part of a number.
    message = re.sub(r"(?<!\d)[,，](?=\d)", "， ", message)
    rank = None
    if re.search(r"\d\s*(?:元|块钱?)\s*\d+\s*[角毛分]", unicodedata.normalize("NFKC", message)):
        reason = "composite"
    elif len(candidates(message)) > 23:  # Leave three letters for none, open and full.
        reason = "too_many_prices"
    else:
        questions = [ballot.question(message, reverse) if one_token else prompt(message, reverse)[0]
                     for reverse in (False, True)]
        decode = ballot.choice if one_token else read
        replies = [infer(q) for q in questions]
        decisions = []
        for reverse, result in zip((False, True), replies, strict=True):
            valid = (isinstance(result, dict) and isinstance(result.get("raw"), str)
                     and type(result.get("finish")) is str)
            decisions.append(decode(message, reverse, result) if valid else None)
        first, second = decisions
        reason = route(pending, first, second, ceiling)
        if not pending:
            rank = priority(message, ceiling, first, second)["double"]
    return {"hasApproval": pending > 0, "check": reason != "same_amount",
            "reason": reason, "hint": REASONS[reason], "extraReviewTier": rank}


def batch(lines, infer, *, one_token=False):
    for n, line in enumerate(lines, 1):
        try:
            fields = parse_line(line)
        except (ValueError, TypeError, RecursionError):
            raise ValueError(f"Invalid input on line {n}. Expected text, ceiling and pending in cents.") from None
        if infer is None:
            message, _, pending = fields
            yield {"line": n, "hasApproval": pending > 0,
                   "extraReviewTier": None if pending else triage.rank(message)}
        else:
            yield {"line": n, **audit(*fields, infer, one_token=one_token)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--python", type=Path, help="Python with MLX installed")
    p.add_argument("--model", type=Path, help="Local Qwen3-14B MLX model directory")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--one-token", action="store_true", help="Generate one letter instead of up to four tokens")
    mode.add_argument("--rules", action="store_true", help="Rank unsubmitted messages locally without a model")
    p.add_argument("--slots", type=int, help="Draw this many extra reviews instead of streaming ranks")
    p.add_argument("--reserve", type=int, default=0, help="Reserve slots for a uniform sample of the remainder")
    p.add_argument("--seed", type=int, help="Replay a draw with the same Python version and inputs")
    args = p.parse_args()
    if args.slots is None and (args.reserve or args.seed is not None):
        p.error("--reserve and --seed require --slots")
    if args.slots is not None:
        if not 0 <= args.reserve <= args.slots:
            p.error("expected 0 <= reserve <= slots")
        if args.seed is not None and not 0 <= args.seed < 2**53:
            p.error("expected 0 <= seed < 2^53")

    def emit(infer):
        rows = batch(sys.stdin, infer, one_token=args.one_token)
        if args.slots is not None:
            from .sampling import allocate
            print(dumps(allocate(rows, args.slots, args.reserve, args.seed)))
        else:
            for suggestion in rows:
                print(dumps(suggestion), flush=True)

    if args.rules:
        if args.python or args.model:
            p.error("--rules does not use a model")
        emit(None)
        return
    if not (args.model and args.python):
        p.error("Choose --rules or supply --model and --python")
    identity = strict_json((PUBLISHED / "manifest.json").read_bytes())
    model = args.model.resolve(strict=True)
    require(describe_model(model) == identity["weightsAndTokenizer"], "Use the documented model")
    with worker(args.python, model) as (packages, infer):
        require(packages == identity["inference"], "Unexpected runtime")
        emit(infer)


if __name__ == "__main__":
    main()
