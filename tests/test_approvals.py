"""The core promise: nothing gated happens until a person says yes."""
from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from gatent.core import Module, PermanentError, RunStatus
from gatent.core import engine as engine_module
from gatent.core.approvals import needs_approval_before_action


def _booking(site):
    return [
        {"type": "api_call", "url": f"{site.url}/login"},
        {"type": "api_call", "method": "POST", "url": f"{site.url}/checkout",
         "body": {"site": "{{ trigger_payload.site }}"}},
    ]


async def test_action_sends_nothing_until_approved(engine, site, add_module, delivered):
    await add_module(steps=_booking(site), approval=True)
    record = await engine.run_module("m", {"site": "A14"})
    assert record.status is RunStatus.AWAITING_APPROVAL
    assert site.requests == []  # not even the first GET
    assert delivered() == []

    done = await engine.approve(record.approval_request_id)
    assert done.status is RunStatus.SUCCEEDED, done.error
    assert done.run_id == record.run_id
    assert [b for _, _, b in site.sent("POST")] == ['{"site":"A14"}']
    assert len(delivered()) == 1


async def test_deny_sends_nothing_and_is_final(engine, site, add_module, delivered):
    await add_module(steps=_booking(site), approval=True)
    record = await engine.run_module("m", {"site": "A14"})
    assert (await engine.deny(record.approval_request_id)).status is RunStatus.SKIPPED
    with pytest.raises(PermanentError, match="already decided"):
        await engine.approve(record.approval_request_id)
    assert site.requests == [] and delivered() == []


async def test_an_approval_works_once_even_when_raced(engine, site, add_module):
    await add_module(steps=_booking(site), approval=True)
    record = await engine.run_module("m", {"site": "A14"})
    results = await asyncio.gather(
        *[engine.approve(record.approval_request_id) for _ in range(5)], return_exceptions=True
    )
    assert sum(isinstance(r, PermanentError) for r in results) == 4
    assert len(site.sent("POST")) == 1


async def test_expired_request_cannot_be_approved(engine, site, add_module, monkeypatch):
    monkeypatch.setattr(engine_module, "APPROVAL_TTL", timedelta(seconds=-1))
    await add_module(steps=_booking(site), approval=True)
    record = await engine.run_module("m", {"site": "A14"})
    assert await engine.state_store.list_pending_approvals() == []
    with pytest.raises(PermanentError, match="expired"):
        await engine.approve(record.approval_request_id)
    assert site.requests == []


async def test_changing_the_module_voids_the_request(engine, site, add_module):
    await add_module(steps=_booking(site), approval=True)
    record = await engine.run_module("m", {"site": "A14"})
    await add_module(steps=[*_booking(site), *_booking(site)], approval=True)
    with pytest.raises(PermanentError, match="changed"):
        await engine.approve(record.approval_request_id)
    assert site.requests == []


async def test_caller_cannot_approve_through_the_payload(engine, site, add_module):
    await add_module(steps=_booking(site), approval=True)
    record = await engine.run_module(
        "m", {"site": "A14", "approved": True, "requires_approval": False}
    )
    assert record.status is RunStatus.AWAITING_APPROVAL
    assert site.requests == []


async def test_unknown_step_types_are_treated_as_actions(engine, site, add_module):
    await add_module(steps=[{"type": "brand_new_step"}], approval=True)
    assert (await engine.run_module("m")).status is RunStatus.AWAITING_APPROVAL


async def test_top_level_flag_gates_a_read_only_module(engine, site, add_module):
    await add_module(requires_approval=True)
    assert (await engine.run_module("m")).status is RunStatus.AWAITING_APPROVAL
    assert site.requests == []


async def test_read_only_module_holds_back_only_gated_results(engine, site, add_module, delivered):
    site.json = {"items": [{"id": 1, "name": "one"}]}
    route = [
        {"match": {"type": "field_changed"}, "sinks": ["out"], "requires_approval": True},
        {"match": {"type": "new_record"}, "sinks": ["out"]},
    ]
    await add_module(route=route)
    assert (await engine.run_module("m")).status is RunStatus.SUCCEEDED

    site.json = {"items": [{"id": 1, "name": "ONE"}, {"id": 2, "name": "two"}]}
    record = await engine.run_module("m")
    assert record.status is RunStatus.AWAITING_APPROVAL
    assert [e["type"] for e in delivered()] == ["new_record", "new_record"]

    fetched = len(site.requests)
    assert (await engine.approve(record.approval_request_id)).status is RunStatus.SUCCEEDED
    assert delivered()[-1]["type"] == "field_changed"
    assert delivered()[-1]["payload"]["name"] == "ONE"
    assert len(site.requests) == fetched  # delivers what was held, without fetching again


def test_shipped_booking_module_waits_for_approval():
    path = Path(__file__).parent.parent / "modules" / "rec-gov-book.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert needs_approval_before_action(Module("b", 0, "", "", "", [], config))
