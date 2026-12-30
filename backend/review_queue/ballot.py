"""Request one menu letter. No parsing of truncated multi-token explanations."""
from .intent import prompt


def question(body, reverse):
    query, _ = prompt(body, reverse)
    query["generation"]["max_tokens"] = 1
    return query


def choice(body, reverse, response):
    """The complete one-token output must be one of the offered letters."""
    if (not isinstance(response, dict) or type(response.get("outputTokens")) is not int
            or response["outputTokens"] != 1 or response.get("finish") not in ("length", "stop")
            or not isinstance(response.get("raw"), str)):
        return None
    _, menu = prompt(body, reverse)
    return menu.get(response["raw"])
