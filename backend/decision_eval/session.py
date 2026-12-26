"""Run a single isolated FastAPI + LangGraph ticket with native tool and approval validation."""
from pathlib import Path
import re
import tempfile

from fastapi.testclient import TestClient
import httpx

from app.agent_tools import strict_json
from app.config import Settings
from local_eval.trial import (
    Transport, _exercise, create_app, fingerprint, model_input, parse_message, require,
)
from .adapter import adapt, decision, decision_interface, visible


ARMS = ("A", "A_prime", "B", "demo")
PLAN = strict_json(Path(__file__).with_name("plan.json").read_bytes())
MODEL_FIELDS = ("raw", "finish", "promptSha256", "inputTokens", "outputTokens", "inferenceMs", "providerTimeout")


def submission(row):
    calls = [c for c in row["calls"] if c["source"] == "model" and c["name"] == "submit_proposal"]
    require(len(calls) <= 1, "Unexpected multiple terminal submissions")
    return calls[0] if calls else None


class Gateway(Transport):
    """Reuse the original timeout and HTTP bridge, distinguishing new requests from replay."""

    def __init__(self, arm, infer, recorded, observe):
        super().__init__(arm, PLAN["generation"], infer)
        self.recorded = recorded
        self.observe = observe
        if arm == "A_prime":
            require(recorded and recorded["arm"] == "A" and infer is None, "A_prime must replay A")
        elif recorded is not None:
            require(recorded["arm"] == arm and infer is None, "Wrong replay source")

    def request(self, request):
        try:
            require(str(request.url) == "http://127.0.0.1:1/v1/chat/completions", "Unexpected endpoint")
            native = model_input(strict_json(request.content), "tools", self.generation)
            excerpts = visible(native["messages"])
            inputs = decision_interface(native, excerpts) if self.arm == "B" else native
            context = fingerprint(native["messages"][1])
            require(fingerprint(inputs["messages"][1]) == context, "Business context changed")
            signature = fingerprint(inputs)
            index = len(self.turns)
            original = None
            if self.recorded is None:
                result = self.infer(inputs)
            else:
                recorded = self.recorded["turns"]
                require(index < len(recorded) and recorded[index]["inputSha256"] == signature,
                        "Missing or different earlier turn")
                result = {k: recorded[index][k] for k in MODEL_FIELDS if k in recorded[index]}
                if (self.arm == "A_prime" and index == len(recorded) - 1
                        and self.recorded["reason"] in {"proposal_submitted", "proposal_rejected", "final_response"}):
                    receipt = submission(self.recorded)
                    if receipt and receipt["status"] in {"completed", "rejected"}:
                        original = receipt["arguments"]
            require(result["finish"] in ("stop", "length") and isinstance(result["raw"], str), "Malformed result")
            require(re.fullmatch(r"[a-f0-9]{64}", result["promptSha256"]), "Invalid prompt fingerprint")
            require(all(type(result[k]) is int and result[k] > 0 for k in ("inputTokens", "outputTokens", "inferenceMs"))
                    and result["outputTokens"] <= self.generation["max_tokens"], "Invalid usage")
            if self.observe and self.arm in ("A", "B"):
                self.observe(inputs, result)
            message = parse_message(result["raw"], {t["function"]["name"] for t in inputs["tools"]}, index + 1)
            wire, handling = adapt(message, self.arm, excerpts, original=original,
                                   complete=result["finish"] == "stop")
            self.turns.append({"inputSha256": signature, "contextSha256": context, "visible": list(excerpts),
                               "handling": handling, "wireSha256": fingerprint(wire), **result})
            usage = {"prompt_tokens": result["inputTokens"], "completion_tokens": result["outputTokens"],
                     "total_tokens": result["inputTokens"] + result["outputTokens"]}
            return httpx.Response(200, json={
                "choices": [{"message": wire, "finish_reason": result["finish"]}], "usage": usage})
        except Exception as exc:
            self.error = exc
            raise


def execute(ticket, arm, *, infer=None, recorded=None, observe=None):
    require(arm in ARMS and set(ticket) == {"id", "subject", "description", "orderId"}, "Expected public ticket only")
    if recorded is not None:
        require(recorded["id"] == ticket["id"], "Wrong ticket")
        # Hand the adapter only observed events and never a score or target.
        recorded = {k: v for k, v in recorded.items() if k != "score"}
    bridge = Gateway(arm, infer, recorded, observe)
    with tempfile.TemporaryDirectory(prefix="casedesk-decision-") as target:
        settings = Settings(database_path=str(Path(target) / "case.sqlite3"),
                            provider="demo" if arm == "demo" else "openai-compatible",
                            model_url="http://127.0.0.1:1/v1", model_name="local-qwen3", model_timeout=40)
        with TestClient(create_app(settings)) as client, bridge.install():
            result = _exercise(client, ticket)
    if recorded is not None:
        require(len(bridge.turns) == len(recorded["turns"]), "Unused recorded turns")
    result.update(id=ticket["id"], arm=arm)
    if arm == "A_prime":
        # No new token usage. The turn-by-turn history is in the linked A row.
        before, after = submission(recorded), submission(result)
        require(bool(before) == bool(after), "Submission added or lost in replay")
        require([c for c in recorded["calls"] if c["name"] != "submit_proposal"] ==
                [c for c in result["calls"] if c["name"] != "submit_proposal"], "Read history changed")
        if before and before["arguments"]:
            require(decision(before["arguments"]["proposal"]) == decision(after["arguments"]["proposal"]),
                    "Replay altered the decision")
        changed = [i for i, turn in enumerate(bridge.turns) if turn["handling"] == "rendered"]
        require(not changed or changed == [len(bridge.turns) - 1], "Non-final edit")
        if not changed:
            require(all(result[k] == recorded[k] for k in result if k != "arm"), "Ineligible replay drifted")
        result["reuse"] = {"sourceTurnsSha256": fingerprint(recorded["turns"]),
                           "reused": len(bridge.turns), "rendered": bool(changed)}
        result["turns"] = []
    else:
        result["turns"] = bridge.turns
    return result
