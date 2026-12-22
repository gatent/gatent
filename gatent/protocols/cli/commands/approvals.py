"""Review paused runs. This is the only place a run can be approved."""
import asyncio
import json
import sys

import click
from rich.console import Console
from rich.markup import escape

from gatent.core import GatentError, RunStatus
from gatent.protocols.shared.engine_factory import build_engine

console = Console()


@click.group()
def approvals():
    """Review and decide paused runs."""


@approvals.command(name="list")
@click.pass_context
def list_cmd(ctx):
    """List requests waiting for a decision."""
    asyncio.run(_list(ctx.obj.get("profile")))


async def _list(profile):
    engine = build_engine(profile)
    list_pending = getattr(engine.state_store, "list_pending_approvals", None)
    if list_pending is None:
        console.print("[red]This profile does not support approvals yet.[/]")
        sys.exit(1)
    pending = await list_pending()
    if not pending:
        console.print("Nothing is waiting for approval.")
        return
    for p in pending:
        console.print(f"[bold]{p['approval_id']}[/] {escape(p['title'])} "
                      f"[dim]expires {p['expires_at'][:16]} UTC[/]")


@approvals.command()
@click.argument("approval_id")
@click.pass_context
def approve(ctx, approval_id):
    """Show what will happen, then ask before doing it."""
    asyncio.run(_decide(ctx.obj.get("profile"), approval_id, approve=True))


@approvals.command()
@click.argument("approval_id")
@click.pass_context
def deny(ctx, approval_id):
    """Turn a request down."""
    asyncio.run(_decide(ctx.obj.get("profile"), approval_id, approve=False))


async def _decide(profile, approval_id, approve):
    engine = build_engine(profile)
    try:
        if approve:
            snapshot = await engine.state_store.load_approval_state(approval_id)
            if snapshot and "expires_at" in snapshot:
                _describe(snapshot)
                click.confirm("Go ahead?", abort=True)
            record = await engine.approve(approval_id)
        else:
            record = await engine.deny(approval_id)
    except (GatentError, FileNotFoundError) as exc:
        console.print(f"[red]Error:[/] {escape(str(exc))}")
        sys.exit(1)
    console.print(f"Run {record.run_id}: {record.status.value}")
    if record.error:
        console.print(escape(record.error))
    if record.status is RunStatus.FAILED:
        sys.exit(1)


def _describe(snapshot):
    console.print(f"[bold]{escape(snapshot['title'])}[/]")
    inputs = {k: v for k, v in snapshot["trigger_payload"].items() if k not in ("type", "source")}
    if inputs:
        console.print(f"Input: {escape(json.dumps(inputs))}")
    if snapshot["kind"] == "action":
        console.print("This will:")
        for step in snapshot["steps"]:
            console.print(f"  - {escape(step)}")
    else:
        console.print(f"This will send {len(snapshot['entries'])} result(s):")
        for entry in snapshot["entries"][:10]:
            targets = ", ".join(entry["sinks"] + entry["notifiers"])
            payload = json.dumps(entry["event"]["payload"])[:200]
            console.print(f"  - {escape(payload)} -> {escape(targets)}")
