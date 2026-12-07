"""Persistence round-trips of core runtime contracts."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from workflow_engine.core import (
    READY,
    ActionRequest,
    ExpenseEntry,
    FixedClock,
    TaskAction,
    apply_action,
    initialize_workflow,
)
from workflow_engine.db import (
    ConcurrencyError,
    InstanceNotFoundError,
    WorkflowRepository,
    make_engine,
)

pytestmark = pytest.mark.db

CLOCK = FixedClock(datetime(2026, 12, 7, 9, 30, tzinfo=UTC))


@pytest.fixture
def repo():
    return WorkflowRepository(make_engine())


@pytest.fixture
def newres(v3_definitions):
    return v3_definitions[("WF_TN_NEWRES", "1.1.0")]


def _dump(items):
    return [x.model_dump() for x in items]


def test_roundtrip_initialised_instance(repo, newres):
    r = initialize_workflow(
        newres,
        instance_id="I1",
        customer_id="C1",
        context={"project": {"approval_route": "ROUTE_B"}},
        clock=CLOCK,
        total_budget="2500000.50",
    )
    assert repo.save_transition(r) == 1
    inst, tasks, version = repo.load("I1")
    assert inst == r.instance_state
    assert _dump(tasks) == _dump(r.task_states)
    assert inst.total_budget == Decimal("2500000.50")
    assert inst.created_at.tzinfo is not None
    assert version == 1
    assert _dump(repo.history("I1")) == _dump(r.events)


def test_action_update_and_history_append(repo, newres):
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    repo.save_transition(r)
    ready = next(t for t in r.task_states if t.status_reason == READY)
    r2 = apply_action(
        newres,
        r.instance_state,
        r.task_states,
        ActionRequest(action=TaskAction.START, task_id=ready.task_id),
        CLOCK,
    )
    assert repo.save_transition(r2, expected_row_version=1) == 2
    _, tasks, _ = repo.load("I1")
    assert _dump(tasks) == _dump(r2.task_states)
    assert _dump(repo.history("I1")) == _dump(r.events + r2.events)


def test_stale_write_rejected(repo, newres):
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    repo.save_transition(r)
    no_events = r.model_copy(update={"events": ()})
    repo.save_transition(no_events, expected_row_version=1)
    with pytest.raises(ConcurrencyError):
        repo.save_transition(no_events, expected_row_version=1)
    with pytest.raises(ConcurrencyError):
        repo.save_transition(r)  # duplicate create


def test_missing_instance(repo):
    with pytest.raises(InstanceNotFoundError):
        repo.load("nope")


def test_expenses_and_listing(repo, newres):
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    repo.save_transition(r)
    e = ExpenseEntry(
        expense_id="E1",
        instance_id="I1",
        task_id="C01.01",
        amount=Decimal("100.25"),
        recorded_at=CLOCK.now(),
    )
    repo.add_expense(e)
    assert repo.expenses("I1") == [e]
    assert [i.instance_id for i in repo.list_instances("C1")] == ["I1"]
    assert repo.list_instances("other") == []


def test_context_with_decimal_and_date_is_saved(repo, newres):
    """Coerced NUMBER / DATE variables must not break the JSON column."""
    ctx = {"site": {"plot_area": Decimal("1200.5"), "start_date": date(2026, 12, 7)}}
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context=ctx, clock=CLOCK)
    assert r.instance_state.context_json["site"]["plot_area"] == Decimal("1200.5")
    repo.save_transition(r)
    inst, _, _ = repo.load("I1")
    assert inst.context_json["site"] == {"plot_area": "1200.5", "start_date": "2026-12-07"}


def test_database_conflict_is_a_concurrency_error(repo, newres):
    """A duplicate key from a racing writer is reported as a conflict, not a raw DB error."""
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    repo.save_transition(r)
    with pytest.raises(ConcurrencyError):
        repo.save_transition(r, expected_row_version=1)  # same history ids a second time
    assert repo.load("I1")[2] == 1  # nothing was half-saved
