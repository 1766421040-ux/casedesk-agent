"""Replay the product study, including workflow deadlines after tool completion.

The frozen gateway already replays provider timeouts. A separate budget checked
between graph nodes can expire after the last tool and before the next checkpoint.
Replay the latter event at its observable boundary. Do not edit archived responses
or inject decisions, guards, settlement statuses, expected answers or scores.
"""
import argparse
from contextlib import contextmanager
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

from app import agent
from decision_eval.run import check_prompts
from local_eval.run import describe_model
from local_eval.trial import fingerprint, require
from .release import ARMS, STUDY, checked, exercise, read


@contextmanager
def deadline_after_last_tool(record):
    if record["reason"] != "timeout" or any(t.get("providerTimeout") for t in record["turns"]):
        yield False
        return

    final = record["calls"][-1]
    require(record["arm"] == "B" and record["status"] == "failed" and not record["approvals"]
            and final["source"] == "model" and final["status"] == "completed",
            "Unrecognized workflow timeout, inspect the record before replay")
    elapsed = 0
    call = agent.AgentWorkflow.call_tool

    def invoke(workflow, state, call_id, name, arguments, source):
        nonlocal elapsed
        result = call(workflow, state, call_id, name, arguments, source)
        if len(state["tool_calls"]) == len(record["calls"]):
            require(source == final["source"] and name == final["name"], "Wrong final tool")
            elapsed = 60  # beyond the application's 45-second total budget
        return result

    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed)
    with patch.object(agent, "time", clock), patch.object(agent.AgentWorkflow, "call_tool", invoke):
        yield True
    require(elapsed, "No matching tool observed")


def verify(folder, model=None, python=None):
    cases, _, rows = checked(folder)
    samples, timeouts = [], []
    for (case, arm), row in zip(((c, a) for a in ARMS for c in cases), rows, strict=True):
        def capture(inputs, reply):
            samples.append({"where": f"{case['id']}/{arm}", "request": inputs,
                            "sha256": reply["promptSha256"], "inputTokens": reply["inputTokens"]})

        with deadline_after_last_tool(row) as expired:
            if expired:
                timeouts.append(case["id"])
            actual = exercise(case, arm, recorded=row if arm == "B" else None, observe=capture)
        require(fingerprint(actual) == fingerprint(row), f"Changed replay at {case['id']} / {arm}")

    if model:
        require(describe_model(model) == read(folder / "manifest.json")["weightsAndTokenizer"], "Changed model")
    if python:
        check_prompts(python, model, samples)
    print("Replayed workflow deadline after last tool:", timeouts)
    print(f"Verified {len(rows)} HTTP trials and {len(samples)} recorded model calls. No inference.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=STUDY / "evidence")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--python", type=Path)
    args = parser.parse_args()
    if args.python and not args.model:
        parser.error("checking the tokenizer also requires --model")
    verify(args.folder, args.model, args.python)


if __name__ == "__main__":
    main()
