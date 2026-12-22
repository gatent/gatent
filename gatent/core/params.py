"""Fill `{{ ... }}` placeholders in a module's navigate section before it runs.

Placeholders can read:
  - `{{ trigger_payload.x }}`  the caller's input
  - `{{ auth.secrets.x }}`     the module's own auth profile
  - `{{ name }}`               an entry under the module's `variables:`

A variable written as "$NAME" comes from the environment. If the module lists
the same name in `mcp.input_schema.properties`, the caller's value wins.

Missing values are an error. Sending a literal "{{ ... }}" or an empty string to
a live site is worse than stopping. Caller values are percent-encoded in URLs so
they cannot change the host, path or query structure.
"""
from __future__ import annotations

import os
import re
from dataclasses import replace
from typing import Any
from urllib.parse import quote

from gatent.core.types import Module, PipelineContext, UserActionRequiredError

_PLACEHOLDER = re.compile(
    r"\{\{\s*([A-Za-z_][\w.]*)\s*(?:\|\s*default\(\s*(.*?)\s*\)\s*)?\}\}"
)
_ENV_REF = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
_MISSING = object()


def render_navigate(module: Module, ctx: PipelineContext) -> Module:
    """Return a copy of the module whose navigate section has no placeholders left."""
    navigate = module.config.get("navigate")
    if not navigate:
        return module
    scope = _Scope(module, ctx)
    return replace(
        module, raw_config={**module.raw_config, "navigate": _walk(navigate, scope, None)}
    )


def resolve_env(config: Any) -> Any:
    """Replace whole-string "$NAME" values in a sink or notifier config."""
    if isinstance(config, dict):
        return {k: resolve_env(v) for k, v in config.items()}
    if isinstance(config, list):
        return [resolve_env(v) for v in config]
    if isinstance(config, str) and (m := _ENV_REF.fullmatch(config)):
        return _env(m.group(1))
    return config


class _Scope:
    def __init__(self, module: Module, ctx: PipelineContext):
        self.payload = ctx.trigger_payload or {}
        self.auth = (
            {"secrets": ctx.auth.secrets, "metadata": ctx.auth.metadata} if ctx.auth else {}
        )
        self.variables = module.config.get("variables", {})
        schema = module.config.get("mcp", {}).get("input_schema", {})
        self.caller_may_set = set(schema.get("properties", {}))

    def lookup(self, path: str) -> tuple[Any, bool]:
        """Return (value, trusted). Trusted values come from the module's owner."""
        root, _, rest = path.partition(".")
        if root == "trigger_payload":
            return _dig(self.payload, rest), False
        if root == "auth":
            return _dig(self.auth, rest), False
        if root in self.caller_may_set and self.payload.get(root) is not None:
            return _dig(self.payload, path), False
        if root in self.variables:
            value = self.variables[root]
            if isinstance(value, str) and (m := _ENV_REF.fullmatch(value)):
                value = os.environ.get(m.group(1)) or _MISSING
            return (_dig(value, rest) if rest else value), True
        return _MISSING, False


def _walk(node: Any, scope: _Scope, key: str | None) -> Any:
    if isinstance(node, dict):
        return {k: _walk(v, scope, k) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk(v, scope, key) for v in node]
    if isinstance(node, str):
        return _render(node, scope, in_url=key == "url")
    return node


def _render(text: str, scope: _Scope, in_url: bool) -> Any:
    def value_of(m: re.Match) -> Any:
        value, trusted = scope.lookup(m.group(1))
        if value is _MISSING or value is None:
            if m.group(2) is None:
                raise UserActionRequiredError(
                    f"No value for '{m.group(1)}'.",
                    remediation=f"Provide '{m.group(1)}' in the run payload, the module's "
                    "variables, or the environment.",
                )
            value = m.group(2).strip("'\"")
        return quote(str(value), safe="") if in_url and not trusted else value

    whole = _PLACEHOLDER.fullmatch(text)
    if whole:
        return value_of(whole)  # keep numbers and booleans as they are
    rendered = _PLACEHOLDER.sub(lambda m: str(value_of(m)), text)
    if "{{" in _PLACEHOLDER.sub("", text):
        raise UserActionRequiredError(
            f"Unsupported placeholder in {text!r}.",
            remediation="Use {{ name }}, {{ a.b }} or {{ name | default(value) }}.",
        )
    return rendered


def _dig(value: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise UserActionRequiredError(
            f"Environment variable {name} is not set.",
            remediation=f"Set {name} before running this module.",
        )
    return value
