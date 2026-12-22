"""Decide when a human has to approve, and describe what they are approving.

Two cases:
  - "action": the module changes something on a remote site (it submits a form or
    sends a non-GET request) and any of its routes needs approval, or the module
    sets `requires_approval: true`. The run stops before the first request.
  - "delivery": the module only reads. Results are collected, and the gated ones
    are held back from sinks and notifiers.
"""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta

from gatent.core.types import Module

APPROVAL_TTL = timedelta(hours=24)  # after this, a request can no longer be approved


def needs_approval_before_action(module: Module) -> bool:
    cfg = module.config
    if cfg.get("requires_approval"):
        return True
    gated = any(rule.get("requires_approval") for rule in cfg.get("route", []))
    return gated and any(_changes_something(s) for s in _steps(module))


def describe_steps(module: Module) -> list[str]:
    """The requests a person is being asked to allow, without any secret values."""
    lines = []
    for step in _steps(module):
        kind = step.get("type")
        if kind == "api_call":
            lines.append(f"{str(step.get('method', 'GET')).upper()} {step.get('url')}")
        elif kind == "submit_form":
            lines.append(f"Submit form to {step.get('url')}")
        elif kind == "goto":
            lines.append(f"Open {step.get('url')}")
        elif kind not in ("wait_for", "extract_inline"):
            target = step.get("selector") or step.get("url") or ""
            lines.append(f"{kind} {target}".strip())
    return lines


def config_digest(module: Module) -> str:
    """Ties an approval to the exact module the person saw."""
    canonical = json.dumps(module.raw_config, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _steps(module: Module) -> list[dict]:
    return module.config.get("navigate", {}).get("steps", [])


# Steps that only read or wait. Anything else counts as an action, so a new or
# unknown step type is gated by default.
_READ_ONLY = {"goto", "wait_for", "extract_inline", "scroll_to_bottom", "screenshot", "pdf_render"}


def _changes_something(step: dict) -> bool:
    if step.get("type") == "api_call":
        return str(step.get("method", "GET")).upper() not in ("GET", "HEAD", "OPTIONS")
    return step.get("type") not in _READ_ONLY
