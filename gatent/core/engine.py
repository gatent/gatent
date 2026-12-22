"""The engine entrypoint: run_module."""
from __future__ import annotations

import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from gatent.core.approvals import (
    APPROVAL_TTL,
    config_digest,
    describe_steps,
    needs_approval_before_action,
)
from gatent.core.config_store_protocol import ConfigStore
from gatent.core.pipeline import deliver, execute_pipeline, send_notice
from gatent.core.state_store_protocol import StateStore
from gatent.core.types import (
    AwaitingApproval,
    ErrorClass,
    GatentError,
    Module,
    PermanentError,
    PipelineContext,
    RoutedEntry,
    RunRecord,
    RunStatus,
    SkipModule,
)
from gatent.core.ulid_util import generate_ulid
from gatent.core.vault_protocol import Vault

if TYPE_CHECKING:  # adapters import core, so core must not import adapters at runtime
    from gatent.adapters.registry import AdapterRegistry


@dataclass
class Profile:
    """Install profile — declares which adapters are defaults for this deployment."""
    name: str  # "solo_local" | "cloud_lite" | "power_user"
    default_runner: str
    default_state_store: str
    default_config_store: str
    default_vault: str


class Engine:
    """The Gatent engine. One instance per `gatent serve`."""

    def __init__(
        self,
        registry: AdapterRegistry,
        profile: Profile,
        config_store: ConfigStore,
        state_store: StateStore,
        vault: Vault,
    ):
        self.registry = registry
        self.profile = profile
        self.config_store = config_store
        self.state_store = state_store
        self.vault = vault

    async def run_module(self, module_id: str, trigger_payload: dict | None = None) -> RunRecord:
        run_id = generate_ulid()
        module = await self.config_store.load(module_id)
        record = RunRecord.start(run_id, module_id, trigger_payload or {"type": "manual"})
        await self.state_store.write_run(record)

        ctx = PipelineContext(
            module=module,
            run_id=run_id,
            trigger_payload=trigger_payload or {},
            engine=self,
        )

        if needs_approval_before_action(module):
            await self._pause(ctx, record, kind="action", entries=[])
            return record
        return await self._finish(ctx, record, execute_pipeline(ctx, record))

    # ----- approvals -----

    async def approve(self, approval_id: str) -> RunRecord:
        """Carry out a paused run. Only a person should call this: it is reachable
        from the CLI, and deliberately not from REST or MCP."""
        snapshot, module, record = await self._load_pending(approval_id)
        if config_digest(module) != snapshot["config_digest"]:
            raise PermanentError(
                f"Module '{module.module_id}' changed after this request was made. "
                "Run it again to get a new request."
            )
        await self._claim(approval_id, "approved")

        record.status = RunStatus.RUNNING
        record.ended_at = None
        ctx = PipelineContext(
            module=module,
            run_id=record.run_id,
            trigger_payload=snapshot["trigger_payload"],
            engine=self,
            approved=True,
        )
        if snapshot["kind"] == "action":
            return await self._finish(ctx, record, execute_pipeline(ctx, record))
        entries = [RoutedEntry.from_dict(e) for e in snapshot["entries"]]
        return await self._finish(ctx, record, deliver(ctx, record, entries))

    async def deny(self, approval_id: str) -> RunRecord:
        _, _, record = await self._load_pending(approval_id, need_module=False)
        await self._claim(approval_id, "denied")
        record.status = RunStatus.SKIPPED
        record.error = "Denied by the user."
        record.error_class = ErrorClass.PERMANENT
        record.ended_at = datetime.now(timezone.utc)
        await self.state_store.write_run(record)
        return record

    async def _load_pending(
        self, approval_id: str, need_module: bool = True
    ) -> tuple[dict, Module | None, RunRecord]:
        snapshot = await self.state_store.load_approval_state(approval_id)
        if snapshot is None or "expires_at" not in snapshot:
            raise PermanentError(f"No approval request '{approval_id}'.")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(snapshot["expires_at"]):
            raise PermanentError(
                f"Approval request '{approval_id}' expired. Run the module again."
            )
        record = await self.state_store.read_run(snapshot["run_id"])
        if record is None:
            raise PermanentError(f"The run for approval request '{approval_id}' is missing.")
        module = await self.config_store.load(snapshot["module_id"]) if need_module else None
        return snapshot, module, record

    async def _claim(self, approval_id: str, decision: str) -> None:
        """Record the decision. The store lets only one caller win."""
        claim = getattr(self.state_store, "claim_approval", None)
        if claim is None:
            raise PermanentError(
                f"The '{self.profile.default_state_store}' state store does not support "
                "approvals yet, so this request cannot be decided."
            )
        if not await claim(approval_id, decision):
            raise PermanentError(f"Approval request '{approval_id}' was already decided.")

    async def _pause(
        self, ctx: PipelineContext, record: RunRecord, kind: str, entries: list[RoutedEntry]
    ) -> None:
        approval_id = generate_ulid()
        record.status = RunStatus.AWAITING_APPROVAL
        record.approval_request_id = approval_id
        await self.state_store.stash_approval_state(
            run_id=ctx.run_id,
            approval_request_id=approval_id,
            ctx_snapshot={
                "kind": kind,
                "run_id": ctx.run_id,
                "module_id": ctx.module.module_id,
                "title": ctx.module.title,
                "config_digest": config_digest(ctx.module),
                "trigger_payload": ctx.trigger_payload,
                "steps": describe_steps(ctx.module) if kind == "action" else [],
                "entries": [e.to_dict() for e in entries],
                "expires_at": (datetime.now(timezone.utc) + APPROVAL_TTL).isoformat(),
            },
        )
        await self.state_store.write_run(record)
        await send_notice(
            ctx,
            f"Approval needed: {ctx.module.title}. "
            f"To review it, run: gatent approvals approve {approval_id}",
        )

    async def _finish(self, ctx: PipelineContext, record: RunRecord, work) -> RunRecord:
        try:
            await work
            record.status = RunStatus.SUCCEEDED
        except SkipModule as e:
            record.status = RunStatus.SKIPPED
            record.error = str(e)
            record.error_class = ErrorClass.PERMANENT
        except AwaitingApproval as e:
            await self._pause(ctx, record, kind="delivery", entries=e.entries)
            return record
        except GatentError as e:
            record.status = RunStatus.FAILED
            record.error = str(e)
            record.error_class = e.error_class
        except Exception as e:
            record.status = RunStatus.FAILED
            record.error = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
            record.error_class = ErrorClass.INTERNAL
        record.ended_at = datetime.now(timezone.utc)
        await self.state_store.write_run(record)
        return record
