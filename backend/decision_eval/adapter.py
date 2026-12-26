"""Only read public model messages. No case label, database or policy dictionary enters the renderer."""
from copy import deepcopy

from app.agent_tools import strict_json, validate_arguments
from app.db import dumps
from local_eval.trial import require


NATIVE = (
    "Use Chinese. Every factual answer must cite supplied chunkId values in brackets and proposal.citations. "
    "If evidence insufficient choose abstain and amountCents=0."
)
CHOICE = (
    "Submit exactly three fields: action, amountCents (integer cents), citations (a list of chunkId strings). "
    "The host quotes the selected passages. Never write prose or reasons. "
    "Use reply with one or two relevant visible chunkIds for supported questions. "
    "Use refund with the requested cents and refund citations for eligible refund requests. "
    "If evidence is missing, try a relevant read if useful. Otherwise call submit_proposal with "
    '{"action":"abstain","amountCents":0,"citations":[]}. abstain is an action, not a tool.'
)
FIELDS = ("action", "amountCents", "citations")


def visible(messages):
    """Mirror the application's version replacement and eight-passage retention."""
    active = {}
    for message in messages:
        if message["role"] not in {"user", "tool"}:
            continue
        new = strict_json(message["content"]).get("evidence", [])
        versions = {item["documentId"]: item["version"] for item in new}
        active = {key: item for key, item in active.items()
                  if versions.get(item["documentId"], item["version"]) == item["version"]}
        active.update((item["chunkId"], item) for item in new)
        active = dict(list(active.items())[-8:])
    return active


def decision_interface(native, excerpts):
    request = deepcopy(native)
    system = request["messages"][0]["content"]
    require(system.count(NATIVE) == 1, "Review new application prompt")
    request["messages"][0]["content"] = system.replace(NATIVE, CHOICE)
    tools = {tool["function"]["name"]: tool["function"] for tool in request["tools"]}
    require(set(tools) == {"submit_proposal", "search_policies", "lookup_order"}, "Unexpected tools")
    citations = {"type": "array", "items": {"type": "string"}, "uniqueItems": True,
                 "maxItems": min(2, len(excerpts))}
    if excerpts:
        citations["items"]["enum"] = list(excerpts)
    tools["submit_proposal"].update(
        description="Submit one final decision alone. Non-abstentions need relevant visible citations. No payments.",
        parameters={
            "type": "object", "additionalProperties": False, "required": list(FIELDS),
            "properties": {
                "action": {"type": "string", "enum": ["reply", "refund", "abstain"]},
                "amountCents": {"type": "integer", "minimum": 0, "maximum": 10_000_000},
                "citations": citations,
            },
        })
    return request


def decision(proposal):
    return {key: proposal[key] for key in FIELDS}


def render(choice, excerpts):
    """Make a draft only. Amount eligibility, tenant boundaries and execution stay in the application."""
    if not isinstance(choice, dict) or set(choice) != set(FIELDS):
        raise ValueError("decision_fields")
    action, amount, ids = (choice[k] for k in FIELDS)
    if action not in ("reply", "refund", "abstain") or type(amount) is not int or not 0 <= amount <= 10_000_000:
        raise ValueError("decision_value")
    if (not isinstance(ids, list) or len(ids) > 2 or not all(type(k) is str and k in excerpts for k in ids)
            or len(set(ids)) != len(ids) or bool(ids) != (action != "abstain")):
        raise ValueError("decision_citations")
    passages = "\n\n".join(f"{excerpts[k]['text']} [{k}]" for k in ids)
    if action == "abstain":
        answer = reason = "当前资料不足，请转人工核实。"
    elif action == "refund":
        reason = f"拟申请退款 {amount // 100}.{amount % 100:02d} 元，需独立审批，尚未执行。"
        answer = reason + "\n\n" + passages
    else:
        answer, reason = passages, "摘录所选政策，供客服核对。"
    return {"answer": answer, "proposal": {**choice, "reason": reason}}


def adapt(message, arm, excerpts, *, original=None, complete=True):
    """Transform a lone final submission only. Leave mixed batches to the normal application rejection."""
    if arm == "A" or not complete or message.get("refusal"):
        return message, "unchanged"
    calls = message.get("tool_calls")
    if calls and (len(calls) != 1 or calls[0]["function"]["name"] != "submit_proposal"):
        return message, "unchanged"
    if arm == "A_prime" and original is None:
        return message, "unchanged"
    encoded = calls[0]["function"]["arguments"] if calls else message["content"]
    try:
        args = strict_json(encoded)
        if arm == "A_prime":
            parsed = validate_arguments("submit_proposal", args)
            require(parsed == original and decision(parsed["proposal"]) == decision(args["proposal"]),
                    "decision_changed")
            args = decision(original["proposal"])
        assembled = render(args, excerpts)
    except (ValueError, TypeError) as error:
        # A_prime never turns a previously invalid call into a different call.
        if arm == "A_prime":
            return message, "ineligible"
        label = str(error) if str(error) in {"decision_fields", "decision_value", "decision_citations"} else "invalid_json"
        return {"role": "assistant", "content": "", "refusal": label}, label
    result = deepcopy(message)
    if calls:
        result["tool_calls"][0]["function"]["arguments"] = dumps(assembled)
    else:
        result["content"] = dumps(assembled)
    return result, "rendered"
