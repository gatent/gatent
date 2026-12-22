"""Filesystem config store: one YAML file per module."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import yaml

from gatent.adapters.registry import registry
from gatent.core.types import Module, PermanentError

_MODULE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


@registry.config_store("yaml_files")
class YamlFilesConfigStore:
    def __init__(self, modules_dir: str = "./modules"):
        self.modules_dir = Path(modules_dir).expanduser().resolve()
        self.modules_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, module_id: str) -> Path:
        """Module ids become file names, so refuse anything that could leave modules_dir."""
        if not isinstance(module_id, str) or not _MODULE_ID.fullmatch(module_id):
            raise PermanentError(
                f"Invalid module id {module_id!r}: use letters, digits, '.', '_' and '-'."
            )
        return self.modules_dir / f"{module_id}.yaml"

    async def load(self, module_id: str) -> Module:
        path = self._path(module_id)
        if not path.exists():
            raise FileNotFoundError(f"Module '{module_id}' not found at {path}")
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return self._parse(module_id, raw)

    async def list_modules(self, tag: Optional[str] = None) -> list[Module]:
        results = []
        for path in self.modules_dir.glob("*.yaml"):
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8"))
                module = self._parse(path.stem, raw)
                if tag is None or tag in module.tags:
                    results.append(module)
            except Exception:
                continue  # malformed; skip
        return results

    async def save(self, module: Module) -> None:
        path = self._path(module.module_id)
        path.write_text(yaml.safe_dump(module.raw_config, sort_keys=False), encoding="utf-8")

    async def delete(self, module_id: str) -> None:
        path = self._path(module_id)
        if path.exists():
            path.unlink()

    @staticmethod
    def _parse(module_id: str, raw: dict) -> Module:
        return Module(
            module_id=module_id,
            schema_version=raw.get("schema_version", 0),
            module_version=raw.get("module_version", "0.1.0"),
            title=raw.get("title", module_id),
            description=raw.get("description", ""),
            tags=raw.get("tags", []),
            raw_config=raw,
            auth_profile_id=raw.get("auth_profile_id"),
        )
