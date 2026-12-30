"""Current ASGI service, sharing the historical graph without modifying replay code.

Resolve relative imports in this package first. The frozen app package remains
importable alongside it; its modules and their global state are never patched.
"""
from pathlib import Path

__path__.append(str(Path(__file__).resolve().parents[1] / "app"))

from .refund_request import refund_request as _policy
from . import agent, handoff, main
from .routes import register

# Refuse to start if a packaging mistake selects the old parser anywhere.
if not all(module.refund_request is _policy for module in (agent, handoff, main)):
    raise RuntimeError("Incomplete workbench refund policy")


def create_app(settings=None):
    return register(main.create_app(settings))


app = register(main.app)
__all__ = ["app", "create_app"]
