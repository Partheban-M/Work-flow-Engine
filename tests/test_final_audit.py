"""Regression tests for the final audit: trigger-driven tasks, waiver approvals, expenses
on repeated tasks. On the real v3 workbook.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from workflow_engine.api import WorkflowService
from workflow_engine.api.app import create_app
from workflow_engine.core import (
    AWAITING_TRIGGER,
    READY,
    ActionRequest,
    FixedClock,
    InvalidTransitionError,
    TaskAction,
    TaskStatus,
    WorkflowEngineError,
    allowed_actions,
    apply_action,
    initialize_workflow,
    project_todo_list,
)
from workflow_engine.db import WorkflowRepository, make_engine

CLOCK = FixedClock(datetime(2026, 12, 7, tzinfo=UTC))
HOUSE = {"property_type": "INDIVIDUAL_HOUSE"}


@pytest.fixture(scope="module")
def newres(v3_definitions):
    return v3_definitions[("WF_TN_NEWRES", "1.1.0")]


@pytest.fixture(scope="module")
def purchase(v3_definitions):
    return v3_definitions[("WF_TN_PURCHASE", "1.0.0")]


def _init(definition, **context):
    return initialize_workflow(
        definition, instance_id="I1", customer_id="C1", context=context, clock=CLOCK
    )


def _state(result, task_id, instance_key=None):
    units = [t for t in result.task_states if t.task_id == task_id]
    if instance_key is None and len(units) == 1:
        return units[0]
    return next(t for t in units if t.instance_key == instance_key)


def _with_status(result, statuses):
    states = tuple(
        t.model_copy(update={"status": statuses[t.task_id], "status_reason": None})
        if t.task_id in statuses
        else t
        for t in result.task_states
    )
    return result.model_copy(update={"task_states": states})


def _act(definition, case, action, task_id, **kw):
    key = kw.pop("instance_key", None) or _state(case, task_id).instance_key
    request = ActionRequest(action=action, task_id=task_id, instance_key=key, **kw)
    return apply_action(definition, case.instance_state, case.task_states, request, CLOCK)


# ====================================================================== trigger-driven tasks
# The workbook (task_triggers) says these tasks are started by an event. The engine
# receives no events, so without a hold they were READY the moment the case was created.
MILESTONE = "C08.09"  # Stage QC & milestone release: PASS emits RELEASE_PAYMENT_MILESTONE


def test_milestone_release_is_not_available_on_a_new_case(newres):
    result = _init(newres)
    task = _state(result, MILESTONE)
    assert (task.status, task.status_reason) == (TaskStatus.NOT_STARTED, AWAITING_TRIGGER)
    assert allowed_actions(newres, result.instance_state, task) == ()
    todo = project_todo_list(newres, result.instance_state, result.task_states, CLOCK)
    assert MILESTONE not in [item.task_id for item in todo.actionable_now]


@pytest.mark.parametrize(
    "action",
    [
        TaskAction.START,
        TaskAction.SUBMIT_FOR_APPROVAL,
        TaskAction.COMPLETE,
        TaskAction.SKIP,
        TaskAction.WAIVE,
        TaskAction.FAIL,
        TaskAction.REPORT_ISSUE,
    ],
)
def test_no_action_reaches_a_milestone_that_does_not_exist(newres, action):
    result = _init(newres)
    extra = {"outcome_code": "EX-F"} if action in (TaskAction.FAIL, TaskAction.REPORT_ISSUE) else {}
    with pytest.raises(InvalidTransitionError) as err:
        _act(newres, result, action, MILESTONE, waiver_approvals=("R_PROJECT_MANAGER",), **extra)
    assert err.value.code == "AWAITING_TRIGGER"


def test_early_work_on_a_new_case_never_releases_a_payment(newres):
    """From creation, do every task the engine offers, as far as it goes without the
    held tasks: no RELEASE_PAYMENT_MILESTONE may come out and C08.09 stays held."""
    result = _init(newres)
    emitted: list[str] = []
    for _ in range(40):
        ready = [
            t
            for t in result.task_states
            if t.status is TaskStatus.NOT_STARTED and t.status_reason == READY
        ]
        if not ready:
            break
        task = ready[0]
        spec = newres.get_task(task.task_id)
        steps = [TaskAction.START]
        steps += [TaskAction.SUBMIT_FOR_APPROVAL] if spec.approval_required else []
        steps += [TaskAction.COMPLETE]
        try:
            for step in steps:
                result = _act(
                    newres, result, step, task.task_id, instance_key=task.instance_key
                )
                emitted += [str(a.action_code) for a in result.external_actions]
        except WorkflowEngineError:
            break
    assert not [code for code in emitted if "PAYMENT" in code]
    assert _state(result, MILESTONE).status_reason == AWAITING_TRIGGER


def test_starting_the_schedule_task_does_not_release_the_milestone(newres):
    """C08.09 is the target of an ACTIVATE rule (C08.04 PASS): only that rule releases it,
    not work on its trigger's source task C04.06 (the payment schedule)."""
    result = _with_status(_init(newres), {"C04.06": TaskStatus.COMPLETED})
    after = _act(newres, result, TaskAction.START, "C01.01")
    assert _state(after, MILESTONE).status_reason == AWAITING_TRIGGER


def test_milestone_release_opens_when_the_cube_results_pass(newres):
    """The workbook's own rule: C08.04 (cube results) PASS activates C08.09."""
    result = _with_status(
        _init(newres), {"C08.03": TaskStatus.COMPLETED, "C08.04": TaskStatus.PENDING_APPROVAL}
    )
    assert _state(result, MILESTONE).status_reason == AWAITING_TRIGGER
    after = _act(newres, result, TaskAction.COMPLETE, "C08.04", result="PASS")
    released = _state(after, MILESTONE)
    assert released.status is TaskStatus.NOT_STARTED
    assert released.status_reason == READY
    assert TaskAction.START in allowed_actions(newres, after.instance_state, released)


@pytest.mark.parametrize(
    ("held", "source"),
    [("C08.03", "C07.04"), ("C08.03", "C07.09"), ("C08.01", "C06.07")],
)
def test_event_task_without_an_activation_rule_waits_for_its_source_to_begin(
    newres, held, source
):
    """Sampling cannot happen before a pour starts, nor a delivery inspection before
    procurement: such a task is held until a source task of its trigger has begun."""
    result = _init(newres)
    assert _state(result, held).status_reason == AWAITING_TRIGGER
    with pytest.raises(InvalidTransitionError) as err:
        _act(newres, result, TaskAction.START, held)
    assert err.value.code == "AWAITING_TRIGGER"

    begun = _with_status(result, {source: TaskStatus.IN_PROGRESS})
    after = _act(newres, begun, TaskAction.START, "C01.01")  # any action recomputes readiness
    assert _state(after, held).status_reason == READY


def test_tasks_with_dependencies_are_left_to_their_dependencies(newres, purchase):
    """The hold is only for trigger-driven tasks that wait for no other task."""
    result = _init(newres)
    for task_id in ("C10.02", "C10.05", "C10.06"):  # triggered, but behind C10.01
        assert _state(result, task_id).status_reason == "LOCKED", task_id
    assert _state(result, "C01.01").status_reason == READY
    held = {t.task_id for t in result.task_states if t.status_reason == AWAITING_TRIGGER}
    assert held == {"C08.01", "C08.03", "C08.09"}
    # the purchase workbook has no triggers: nothing is held there
    bought = _init(purchase, **HOUSE)
    assert not [t for t in bought.task_states if t.status_reason == AWAITING_TRIGGER]


# ====================================================================== waiver approvals
def test_all_required_waiver_roles_must_approve(newres):
    """hard_stop_waiver_roles.approval_mode = ALL_REQUIRED (C06.03: customer and contractor)."""
    missing = newres.waiver_roles_missing
    assert missing("C06.03", ()) == {"R_CUSTOMER", "R_CONTRACTOR"}
    assert missing("C06.03", ("R_CUSTOMER",)) == {"R_CONTRACTOR"}
    assert missing("C06.03", ("R_CUSTOMER", "R_CUSTOMER")) == {"R_CONTRACTOR"}  # duplicate
    assert missing("C06.03", ("R_NOBODY", "", "R_QA_ENGINEER")) == {"R_CUSTOMER", "R_CONTRACTOR"}
    assert missing("C06.03", ("R_CONTRACTOR", "R_CUSTOMER")) == frozenset()
    assert missing("C06.03", ("R_CONTRACTOR", "R_CUSTOMER", "R_NOBODY")) == frozenset()


def test_single_waiver_role_is_enough_where_only_one_is_listed(newres):
    assert newres.waiver_roles_for("C05.04") == {"R_PROJECT_MANAGER"}
    assert newres.waiver_roles_missing("C05.04", ("R_PROJECT_MANAGER",)) == frozenset()
    assert newres.waiver_roles_missing("C05.04", ("R_CUSTOMER",)) == {"R_PROJECT_MANAGER"}


def _contract_signing_ready(newres):
    done = {d.depends_on_task_id: TaskStatus.COMPLETED for d in newres.dependencies_of("C06.03")}
    return _with_status(_init(newres), done)


@pytest.mark.parametrize(
    "approvals",
    [(), ("R_CUSTOMER",), ("R_CONTRACTOR",), ("R_CUSTOMER", "R_CUSTOMER"), ("R_NOBODY",)],
)
def test_core_refuses_a_waiver_without_every_required_role(newres, approvals):
    result = _contract_signing_ready(newres)
    with pytest.raises(WorkflowEngineError):
        _act(newres, result, TaskAction.WAIVE, "C06.03", waiver_approvals=approvals)


def test_core_accepts_a_waiver_with_every_required_role(newres):
    result = _contract_signing_ready(newres)
    after = _act(
        newres, result, TaskAction.WAIVE, "C06.03", waiver_approvals=("R_CONTRACTOR", "R_CUSTOMER")
    )
    assert _state(after, "C06.03").status is TaskStatus.WAIVED


def test_approvals_are_not_remembered_between_requests(newres):
    """Approvals travel with one request and are stored nowhere: a second waiver attempt
    (after the task is reset) needs them again."""
    result = _contract_signing_ready(newres)
    both = ("R_CONTRACTOR", "R_CUSTOMER")
    waived = _act(newres, result, TaskAction.WAIVE, "C06.03", waiver_approvals=both)
    assert _state(waived, "C06.03").status is TaskStatus.WAIVED
    # the same task, not started again (as after a reset): no approval is carried over
    again = _with_status(waived, {"C06.03": TaskStatus.NOT_STARTED})
    with pytest.raises(WorkflowEngineError):
        _act(newres, again, TaskAction.WAIVE, "C06.03")
    with pytest.raises(WorkflowEngineError):
        _act(newres, again, TaskAction.WAIVE, "C06.03", waiver_approvals=("R_CUSTOMER",))


# ====================================================================== over HTTP
@pytest.fixture
def client(v3_definitions):
    service = WorkflowService(v3_definitions, WorkflowRepository(make_engine()), CLOCK)
    return TestClient(create_app(service), raise_server_exceptions=False)


def _create(client, **extra):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "CUST1", "instance_id": "I1"} | extra
    r = client.post("/instances", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_new_case_offers_no_milestone_release_over_http(client):
    _create(client)
    todo = client.get("/instances/I1/todo").json()
    assert MILESTONE not in [i["task_id"] for i in todo["actionable_now"]]
    held = next(i for i in todo["upcoming_locked"] if i["task_id"] == MILESTONE)
    assert held["status_reason"] == "AWAITING_TRIGGER" and held["allowed_actions"] == []
    for action in ("START", "COMPLETE", "SKIP"):
        body = {"action": action, "task_id": MILESTONE, "instance_key": held["instance_key"]}
        r = client.post("/instances/I1/actions", json=body)
        assert (r.status_code, r.json()["code"]) == (409, "AWAITING_TRIGGER"), r.text
    assert client.get("/instances/I1/external-actions").json() == []
    # the hold is stored with the case, not recomputed away on the next request
    state = client.get("/instances/I1").json()
    reasons = {t["task_id"]: t["status_reason"] for t in state["task_states"]}
    assert reasons[MILESTONE] == "AWAITING_TRIGGER"


def test_client_supplied_waiver_approvals_are_still_refused_over_http(client):
    """There is no authentication: a caller cannot hand in approvals, however many."""
    _create(client)
    body = {
        "action": "WAIVE",
        "task_id": "C06.03",
        "waiver_approvals": ["R_CONTRACTOR", "R_CUSTOMER"],
    }
    r = client.post("/instances/I1/actions", json=body)
    assert (r.status_code, r.json()["code"]) == (403, "WAIVER_APPROVALS_NOT_ACCEPTED")


# ---------------------------------------------------------------- expenses, repeated task
def _spent(client, task_id):
    todo = client.get("/instances/I1/todo", params={"include_not_applicable": True}).json()
    items = [i for value in todo.values() if isinstance(value, list) for i in value]
    return {i["instance_key"]: i["actual_spent"] for i in items if i["task_id"] == task_id}


def test_expense_on_a_repeated_task_must_name_its_unit(client):
    _create(client, context={"num_floors": 3})
    r = client.post("/instances/I1/expenses", json={"task_id": "C07.07", "amount": "7.00"})
    assert (r.status_code, r.json()["code"]) == (422, "INSTANCE_KEY_REQUIRED"), r.text
    assert r.json()["details"]["allowed_values"] == ["floor_1", "floor_2", "floor_3"]
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "0.00"

    unknown = {"task_id": "C07.07", "amount": "7.00", "instance_key": "floor_9"}
    assert client.post("/instances/I1/expenses", json=unknown).status_code == 404


def test_expenses_of_different_units_are_kept_apart(client):
    _create(client, context={"num_floors": 3})
    for key, amount in (("floor_1", "100.10"), ("floor_3", "250.25"), ("floor_3", "0.05")):
        body = {"task_id": "C07.07", "amount": amount, "instance_key": key}
        assert client.post("/instances/I1/expenses", json=body).status_code == 201
    assert _spent(client, "C07.07") == {
        "floor_1": "100.10",
        "floor_2": "0.00",
        "floor_3": "250.30",
    }
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "350.40"


def test_single_instance_task_needs_no_unit(client):
    _create(client)
    r = client.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": "12.00"})
    assert r.status_code == 201 and r.json()["instance_key"] is None
    # a repeated task with a single unit: nothing to choose, recorded on that unit
    r = client.post("/instances/I1/expenses", json={"task_id": "C07.07", "amount": "3.00"})
    assert r.status_code == 201 and r.json()["instance_key"] == "floor_1"
    assert _spent(client, "C07.07") == {"floor_1": "3.00"}
