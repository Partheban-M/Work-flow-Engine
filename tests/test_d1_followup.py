"""D1-2 and D1-3 on the real v3 workbook and over HTTP.

Developer 1's commit 27e5716 fixed both in the core and tested them on the small test
definition. These tests check the same rules where the Customer App meets them: the to-do
list and the dashboard the service returns for the real workflows.

* D1-2: RESOLVE_EXCEPTION is in ``allowed_actions`` exactly when the service would accept it.
* D1-3: a cancelled case is reported as CANCELLED, never as 100 % complete.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from workflow_engine.api import WorkflowService
from workflow_engine.api.app import create_app
from workflow_engine.core import (
    ActionRequest,
    FixedClock,
    InstanceStatus,
    TaskAction,
    TaskStatus,
    allowed_actions,
    apply_action,
    calculate_dashboard_metrics,
    initialize_workflow,
)
from workflow_engine.db import WorkflowRepository, make_engine

CLOCK = FixedClock(datetime(2026, 12, 7, tzinfo=UTC))
RESOLVE = "RESOLVE_EXCEPTION"


@pytest.fixture
def client(v3_definitions):
    service = WorkflowService(v3_definitions, WorkflowRepository(make_engine()), CLOCK)
    return TestClient(create_app(service), raise_server_exceptions=False)


def _create(client, workflow_id, **context):
    body = {"workflow_id": workflow_id, "customer_id": "CUST1", "instance_id": "I1"}
    if context:
        body["context"] = context
    r = client.post("/instances", json=body)
    assert r.status_code == 201, r.text


def _item(client, task_id):
    todo = client.get("/instances/I1/todo", params={"include_not_applicable": True}).json()
    groups = [v for v in todo.values() if isinstance(v, list)]
    return next(i for g in groups for i in g if isinstance(i, dict) and i.get("task_id") == task_id)


def _post(client, action, task_id, **extra):
    body = {"action": action, "task_id": task_id} | extra
    return client.post("/instances/I1/actions", json=body)


def _finish(client, task_id):
    """Close one task the way a user would: only with actions the to-do list offers."""
    for _ in range(4):
        item = _item(client, task_id)
        if item["status"] in ("COMPLETED", "WAIVED"):
            return
        offered = item["allowed_actions"]
        action = next(a for a in ("START", "SUBMIT_FOR_APPROVAL", "COMPLETE") if a in offered)
        r = _post(client, action, task_id)
        assert r.status_code == 200, r.text
    raise AssertionError(f"{task_id} did not close")


def _offered_matches_accepted(client, task_id):
    """The rule itself: what the list offers is what the service does."""
    offered = RESOLVE in _item(client, task_id)["allowed_actions"]
    r = _post(client, RESOLVE, task_id)
    assert (r.status_code == 200) is offered, (offered, r.status_code, r.text)
    return offered


# ====================================================================== D1-2 over HTTP
def test_resolve_is_offered_and_accepted_when_the_exception_has_no_handler(client):
    """C01.02 DOCUMENT_MISSING blocks the task and names no handler task."""
    _create(client, "WF_TN_NEWRES")
    _finish(client, "C01.01")
    assert _post(client, "START", "C01.02").status_code == 200
    r = _post(client, "FAIL", "C01.02", outcome_code="DOCUMENT_MISSING")
    assert r.status_code == 200, r.text
    assert _item(client, "C01.02")["status"] == "BLOCKED"
    assert _offered_matches_accepted(client, "C01.02") is True
    assert _item(client, "C01.02")["status"] not in ("BLOCKED", "REMEDIATING")


def _purchase_blocked_on_funding_gap(client):
    """P01.06 FUNDING_GAP holds the task (REMEDIATING) until handler P09.09 is done."""
    _create(client, "WF_TN_PURCHASE", property_type="INDIVIDUAL_HOUSE")
    for task_id in ("P01.01", "P01.02", "P01.03"):
        _finish(client, task_id)
    assert _post(client, "START", "P01.06").status_code == 200, _item(client, "P01.06")
    r = _post(client, "FAIL", "P01.06", outcome_code="FUNDING_GAP")
    assert r.status_code == 200, r.text
    assert _item(client, "P01.06")["status"] == "REMEDIATING"


def test_resolve_is_not_offered_and_is_refused_while_the_handler_is_pending(client):
    _purchase_blocked_on_funding_gap(client)
    assert _item(client, "P09.09")["status"] == "NOT_STARTED"
    assert RESOLVE not in _item(client, "P01.06")["allowed_actions"]
    r = _post(client, RESOLVE, "P01.06")
    assert r.status_code == 409, r.text
    assert "P09.09" in r.text
    assert _item(client, "P01.06")["status"] == "REMEDIATING"  # nothing changed

    # a handler that was only started is still pending
    assert _post(client, "START", "P09.09").status_code == 200
    assert _item(client, "P09.09")["status"] == "IN_PROGRESS"
    assert _offered_matches_accepted(client, "P01.06") is False


def test_after_the_handler_is_completed_the_task_can_go_on(client):
    """Once P09.09 is done the hold ends: either the engine resumed the task itself or it
    offers RESOLVE_EXCEPTION and accepts it. It never offers what it then refuses."""
    _purchase_blocked_on_funding_gap(client)
    _finish(client, "P09.09")
    item = _item(client, "P01.06")
    if item["status"] in ("BLOCKED", "REMEDIATING"):
        assert _offered_matches_accepted(client, "P01.06") is True
    assert _item(client, "P01.06")["status"] not in ("BLOCKED", "REMEDIATING")


def test_no_blocked_task_in_the_list_offers_a_resolve_the_service_refuses(client):
    """Sweep the whole list in a state with one held task and its handler open."""
    _purchase_blocked_on_funding_gap(client)
    todo = client.get("/instances/I1/todo", params={"include_not_applicable": True}).json()
    items = [i for g in todo.values() if isinstance(g, list) for i in g if isinstance(i, dict)]
    held = [i for i in items if i.get("status") in ("BLOCKED", "REMEDIATING")]
    assert held
    for item in held:
        _offered_matches_accepted(client, item["task_id"])
    # RESOLVE_EXCEPTION is never offered for a task that is not held
    assert all(RESOLVE not in i["allowed_actions"] for i in items if i not in held)


# ====================================================================== D1-2 in the core
def test_a_task_that_is_its_own_handler_can_be_resolved(v3_definitions):
    """C01.07 PRECONDITION_NOT_MET names C01.07 as its own handler. There is no other
    task to wait for, so resolving is offered and works (it could never end otherwise)."""
    d = v3_definitions[("WF_TN_NEWRES", "1.1.0")]
    case = initialize_workflow(d, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    states = tuple(
        t.model_copy(update={"status": TaskStatus.IN_PROGRESS, "status_reason": None})
        if t.task_id == "C01.07"
        else t
        for t in case.task_states
    )
    request = ActionRequest(
        action=TaskAction.FAIL, task_id="C01.07", outcome_code="PRECONDITION_NOT_MET"
    )
    failed = apply_action(d, case.instance_state, states, request, CLOCK)
    held = next(t for t in failed.task_states if t.task_id == "C01.07")
    assert held.status is TaskStatus.BLOCKED
    offered = allowed_actions(d, failed.instance_state, held, failed.task_states)
    assert TaskAction.RESOLVE_EXCEPTION in offered
    resolved = apply_action(
        d,
        failed.instance_state,
        failed.task_states,
        ActionRequest(action=TaskAction.RESOLVE_EXCEPTION, task_id="C01.07"),
        CLOCK,
    )
    after = next(t for t in resolved.task_states if t.task_id == "C01.07")
    assert after.status not in (TaskStatus.BLOCKED, TaskStatus.REMEDIATING)


# ====================================================================== D1-3
def test_active_case_dashboard_says_active(client):
    _create(client, "WF_TN_PURCHASE", property_type="APARTMENT")
    _finish(client, "P01.01")
    d = client.get("/instances/I1/dashboard").json()
    assert d["instance_status"] == "ACTIVE"
    assert (d["closed_tasks"], d["applicable_tasks"], d["cancelled_tasks"]) == (1, 41, 0)
    assert d["overall_percent_complete"] == "2.44"  # 1 of 41, as before the fix


def test_cancelled_case_dashboard_is_cancelled_and_not_100_percent(client):
    """The workbook cancels a purchase case on FEMA_BARRED_ASSET at P01.02. One task was
    done before that: the dashboard shows that progress, not "complete"."""
    _create(client, "WF_TN_PURCHASE", property_type="APARTMENT")
    _finish(client, "P01.01")
    before = client.get("/instances/I1/dashboard").json()
    assert _post(client, "START", "P01.02").status_code == 200
    r = _post(client, "FAIL", "P01.02", outcome_code="FEMA_BARRED_ASSET")
    assert r.status_code == 200, r.text
    assert client.get("/instances/I1").json()["instance_state"]["current_status"] == "CANCELLED"

    d = client.get("/instances/I1/dashboard").json()
    assert d["instance_status"] == "CANCELLED"
    assert d["closed_tasks"] == 1
    assert d["cancelled_tasks"] == before["applicable_tasks"] - 1
    assert Decimal(d["overall_percent_complete"]) == Decimal(before["overall_percent_complete"])
    assert Decimal(d["overall_percent_complete"]) < 100
    assert all(Decimal(p["percent_complete"]) < 100 for p in d["phases"] if p["cancelled_tasks"])
    # nothing can be done on a cancelled case, and the list offers nothing
    todo = client.get("/instances/I1/todo", params={"include_not_applicable": True}).json()
    items = [i for g in todo.values() if isinstance(g, list) for i in g if isinstance(i, dict)]
    assert all(i["allowed_actions"] == [] for i in items)
    assert _post(client, "START", "P01.03").status_code == 409


def test_cancelled_case_with_nothing_done_is_0_percent(client):
    _create(client, "WF_TN_PURCHASE", property_type="PLOT")
    assert _post(client, "START", "P01.01").status_code == 200
    r = _post(client, "FAIL", "P01.01", outcome_code="OUT_OF_SCOPE_STATE")
    assert r.status_code == 200, r.text
    d = client.get("/instances/I1/dashboard").json()
    assert (d["instance_status"], d["overall_percent_complete"]) == ("CANCELLED", "0.00")


def test_completed_case_is_still_100_percent(v3_definitions):
    """The fix changes cancelled cases only: a case whose tasks are all done is complete."""
    d = v3_definitions[("WF_TN_PURCHASE", "1.0.0")]
    case = initialize_workflow(
        d, instance_id="I1", customer_id="C1", context={"property_type": "PLOT"}, clock=CLOCK
    )
    done = tuple(
        t
        if t.status is TaskStatus.NOT_APPLICABLE
        else t.model_copy(update={"status": TaskStatus.COMPLETED, "status_reason": "COMPLETED"})
        for t in case.task_states
    )
    instance = case.instance_state.model_copy(
        update={"current_status": InstanceStatus.COMPLETED, "completed_at": CLOCK.now()}
    )
    m = calculate_dashboard_metrics(d, instance, done, CLOCK)
    assert m.instance_status is InstanceStatus.COMPLETED
    assert m.overall_percent_complete == Decimal("100.00")
    assert m.cancelled_tasks == 0
