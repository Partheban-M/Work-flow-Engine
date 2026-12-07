"""Controlled integration of Developer 2's commits 0ce4de4 / 3af686f into the candidate.

What was taken: ``GET /instances/{id}/expenses`` and the waiver approval history table.
What was not: role checks on a role the client claims, any HTTP path that records a waiver
approval or uses one, and plain CANCEL.

On the real v3 workbook.
"""

from __future__ import annotations

import ast
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from workflow_engine.api import WorkflowService
from workflow_engine.api.app import create_app
from workflow_engine.api.waiver_history import (
    IdentityNotVerifiedError,
    InvalidWaiverApproverError,
    VerifiedIdentity,
    WaiverApprovalsIncompleteError,
    WaiverHistory,
    WaiverNotAvailableError,
)
from workflow_engine.core import (
    AWAITING_TRIGGER,
    READY,
    FixedClock,
    TaskAction,
    TaskStatus,
    TransitionResult,
    allowed_actions,
    project_todo_list,
)
from workflow_engine.db import WaiverApprovalExistsError, WorkflowRepository, make_engine

CLOCK = FixedClock(datetime(2026, 12, 7, tzinfo=UTC))
NEWRES = ("WF_TN_NEWRES", "1.1.0")
GATE = "C06.03"  # contract signing: waiver needs R_CUSTOMER and R_CONTRACTOR (ALL_REQUIRED)
MILESTONE = "C08.09"
A = "/instances/I1/actions"

CUSTOMER = VerifiedIdentity("u-customer", frozenset({"R_CUSTOMER"}), "test-login")
CONTRACTOR = VerifiedIdentity("u-contractor", frozenset({"R_CONTRACTOR"}), "test-login")


@pytest.fixture
def service(v3_definitions):
    return WorkflowService(v3_definitions, WorkflowRepository(make_engine()), CLOCK)


@pytest.fixture
def client(service):
    return TestClient(create_app(service), raise_server_exceptions=False)


def _create(target, instance_id="I1", workflow_id="WF_TN_NEWRES", **context):
    service = target if isinstance(target, WorkflowService) else target.app.state.service
    service.create_instance(
        workflow_id=workflow_id, customer_id="CUST1", instance_id=instance_id, context=context
    )
    return service


def _state(service, task_id, instance_key=None, instance_id="I1"):
    _inst, tasks, _ = service.repo.load(instance_id)
    return next(
        t
        for t in tasks
        if t.task_id == task_id and (instance_key is None or t.instance_key == instance_key)
    )


def _force(service, updates, instance_id="I1"):
    """Put stored tasks into a given state, as the engine would have left them."""
    inst, tasks, row_version = service.repo.load(instance_id)
    new = tuple(
        t.model_copy(update=updates[t.task_id]) if t.task_id in updates else t for t in tasks
    )
    service.repo.save_transition(
        TransitionResult(instance_state=inst, task_states=new), expected_row_version=row_version
    )


def _gate_ready(service):
    """Contract signing can be worked on: everything it depends on is done."""
    definition = service.definitions[NEWRES]
    done = {"status": TaskStatus.COMPLETED, "status_reason": "COMPLETED"}
    updates = {d.depends_on_task_id: done for d in definition.dependencies_of(GATE)}
    updates[GATE] = {"status": TaskStatus.NOT_STARTED, "status_reason": READY}
    _force(service, updates)


def _approve_both(history):
    history.record_approval("I1", task_id=GATE, role_id="R_CUSTOMER", identity=CUSTOMER)
    history.record_approval("I1", task_id=GATE, role_id="R_CONTRACTOR", identity=CONTRACTOR)


def _statuses(history):
    return [(r.role_id, r.status, r.closed_reason) for r in history.history("I1")]


# ====================================================================== no anonymous waiver
def test_the_api_has_no_waiver_endpoint(client):
    paths = {route.path for route in client.app.routes}
    assert not [p for p in paths if "waiver" in p.lower()]
    _create(client)
    body = {"task_id": GATE, "role_id": "R_CUSTOMER", "approved_by_user_id": "anyone"}
    assert client.post("/instances/I1/waiver-approvals", json=body).status_code == 404
    assert client.get("/instances/I1/waiver-approvals").status_code == 404
    assert "waiver-approvals" not in str(client.get("/openapi.json").json()["paths"])


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"waiver_approvals": ["R_CUSTOMER", "R_CONTRACTOR"]},
        {"actor_role_id": "R_CUSTOMER"},
        {"actor_role_id": "R_CONTRACTOR", "waiver_approvals": ["R_CUSTOMER", "R_CONTRACTOR"]},
        {"approved_by_user_id": "u-customer", "role_id": "R_CUSTOMER"},
        {"actor_user_id": "u-customer"},
    ],
)
@pytest.mark.parametrize("action", ["WAIVE", "SKIP"])
def test_no_http_request_can_waive_a_gate(client, action, extra):
    """Whatever the caller claims to be, the gate stays where it was."""
    service = _create(client)
    _gate_ready(service)
    r = client.post(A, json={"action": action, "task_id": GATE} | extra)
    assert r.status_code in (403, 409, 422), r.text
    assert _state(service, GATE).status is TaskStatus.NOT_STARTED
    assert WaiverHistory(service).history("I1") == []


def test_approvals_on_record_are_not_used_by_the_http_api(client):
    """The history is not a back door: with every approval recorded by verified people,
    an HTTP WAIVE is still refused, because the API cannot tell who is asking."""
    service = _create(client)
    _gate_ready(service)
    _approve_both(WaiverHistory(service))
    r = client.post(A, json={"action": "WAIVE", "task_id": GATE})
    assert r.status_code == 409, r.text
    assert _state(service, GATE).status is TaskStatus.NOT_STARTED
    assert [s for _, s, _ in _statuses(WaiverHistory(service))] == ["ACTIVE", "ACTIVE"]


@pytest.mark.parametrize("role", ["R_PROJECT_MANAGER", "R_CUSTOMER", "R_HACKER"])
def test_a_claimed_role_is_refused_not_checked(client, role):
    """A role in the request body proves nothing: right, wrong or unknown, it is refused."""
    _create(client)
    r = client.post(A, json={"action": "START", "task_id": "C01.01", "actor_role_id": role})
    assert (r.status_code, r.json()["code"]) == (403, "ACTOR_ROLE_NOT_ACCEPTED")
    assert not Path("workflow_engine/api/authorization.py").exists()


@pytest.mark.parametrize("extra", [{}, {"actor_role_id": "R_CUSTOMER"}, {"actor_user_id": "u1"}])
def test_plain_cancel_is_refused(client, extra):
    service = _create(client)
    r = client.post(A, json={"action": "CANCEL"} | extra)
    assert r.status_code == 403, r.text
    assert service.get_state("I1").instance_state.current_status.value == "ACTIVE"


# ====================================================================== waiver history rules
@pytest.mark.parametrize(
    "identity",
    [
        None,
        "u-customer",
        {"user_id": "u-customer", "role_ids": ["R_CUSTOMER"]},
        VerifiedIdentity("", frozenset({"R_CUSTOMER"}), "test-login"),
        VerifiedIdentity("u-customer", frozenset({"R_CUSTOMER"}), ""),
    ],
)
def test_an_approval_needs_a_verified_identity(service, identity):
    _create(service)
    _gate_ready(service)
    history = WaiverHistory(service)
    with pytest.raises(IdentityNotVerifiedError):
        history.record_approval("I1", task_id=GATE, role_id="R_CUSTOMER", identity=identity)
    with pytest.raises(IdentityNotVerifiedError):
        history.waive("I1", task_id=GATE, identity=identity)
    assert history.history("I1") == []


def test_an_approval_needs_a_waiver_role_that_the_person_holds(service):
    _create(service)
    _gate_ready(service)
    history = WaiverHistory(service)
    qa = VerifiedIdentity("u-qa", frozenset({"R_QA_ENGINEER"}), "test-login")
    with pytest.raises(InvalidWaiverApproverError):  # not a waiver role of this task
        history.record_approval("I1", task_id=GATE, role_id="R_QA_ENGINEER", identity=qa)
    with pytest.raises(InvalidWaiverApproverError):  # a waiver role, but not theirs
        history.record_approval("I1", task_id=GATE, role_id="R_CONTRACTOR", identity=CUSTOMER)
    assert history.history("I1") == []


def test_a_locked_task_can_be_neither_approved_nor_waived(service):
    _create(service)
    assert _state(service, GATE).status_reason != READY  # a new case: far from this task
    history = WaiverHistory(service)
    with pytest.raises(WaiverNotAvailableError, match="locked"):
        history.record_approval("I1", task_id=GATE, role_id="R_CUSTOMER", identity=CUSTOMER)
    with pytest.raises(WaiverNotAvailableError, match="locked"):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    assert _state(service, GATE).status is TaskStatus.NOT_STARTED
    assert history.history("I1") == []


def test_a_task_waiting_for_its_trigger_can_be_neither_approved_nor_waived(service):
    _create(service)
    held = _state(service, MILESTONE)
    assert held.status_reason == AWAITING_TRIGGER
    history = WaiverHistory(service)
    qa = VerifiedIdentity("u-qa", frozenset({"R_QA_ENGINEER"}), "test-login")
    kwargs = {"task_id": MILESTONE, "instance_key": held.instance_key, "identity": qa}
    with pytest.raises(WaiverNotAvailableError, match="starting event"):
        history.record_approval("I1", role_id="R_QA_ENGINEER", **kwargs)
    with pytest.raises(WaiverNotAvailableError, match="starting event"):
        history.waive("I1", **kwargs)
    assert _state(service, MILESTONE).status_reason == AWAITING_TRIGGER


def test_every_required_role_must_have_approved(service):
    _create(service)
    _gate_ready(service)
    history = WaiverHistory(service)
    with pytest.raises(WaiverApprovalsIncompleteError, match="R_CONTRACTOR, R_CUSTOMER"):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    history.record_approval("I1", task_id=GATE, role_id="R_CUSTOMER", identity=CUSTOMER)
    with pytest.raises(WaiverApprovalsIncompleteError, match="R_CONTRACTOR"):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    with pytest.raises(WaiverApprovalExistsError):  # the same role cannot count twice
        history.record_approval("I1", task_id=GATE, role_id="R_CUSTOMER", identity=CUSTOMER)
    assert _state(service, GATE).status is TaskStatus.NOT_STARTED


def test_a_used_waiver_is_consumed_and_cannot_be_used_again(service):
    _create(service)
    _gate_ready(service)
    history = WaiverHistory(service)
    _approve_both(history)
    history.waive("I1", task_id=GATE, identity=CUSTOMER, note="agreed on site")
    assert _state(service, GATE).status is TaskStatus.WAIVED
    assert _statuses(history) == [
        ("R_CUSTOMER", "CONSUMED", "WAIVED"),
        ("R_CONTRACTOR", "CONSUMED", "WAIVED"),
    ]
    # the same task open again without a new version (the worst case): nothing is left
    _force(service, {GATE: {"status": TaskStatus.NOT_STARTED, "status_reason": READY}})
    assert history.valid_approvals("I1", GATE) == []
    with pytest.raises(WaiverApprovalsIncompleteError):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    assert _state(service, GATE).status is TaskStatus.NOT_STARTED
    # the record of who approved the first waiver is still there
    assert [r.approved_by_user_id for r in history.history("I1")] == ["u-customer", "u-contractor"]


@pytest.mark.parametrize("how", ["reopened", "retried"])
def test_approvals_do_not_survive_a_reopen_or_retry(service, how):
    """The engine gives a reopened or re-run task a new ``version_no``. Approvals given
    for the earlier version are closed, and new ones are needed."""
    _create(service)
    _gate_ready(service)
    history = WaiverHistory(service)
    _approve_both(history)
    version = _state(service, GATE).version_no
    again = (
        {"status": TaskStatus.IN_PROGRESS, "status_reason": "REOPENED"}
        if how == "reopened"
        else {"status": TaskStatus.NOT_STARTED, "status_reason": READY}
    )
    _force(service, {GATE: again | {"version_no": version + 1}})
    with pytest.raises(WaiverApprovalsIncompleteError):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    assert _statuses(history) == [
        ("R_CUSTOMER", "INVALIDATED", "TASK_REOPENED_OR_RETRIED"),
        ("R_CONTRACTOR", "INVALIDATED", "TASK_REOPENED_OR_RETRIED"),
    ]
    # fresh approvals for the new version work, and the old rows stay as history
    _approve_both(history)
    history.waive("I1", task_id=GATE, identity=CONTRACTOR)
    assert _state(service, GATE).status is TaskStatus.WAIVED
    assert [s for _, s, _ in _statuses(history)] == ["INVALIDATED"] * 2 + ["CONSUMED"] * 2


def test_approvals_do_not_survive_a_change_of_the_waiver_requirement(service):
    """The workbook is reloaded with one more waiver role for the task: approvals given
    under the old requirement are closed."""
    _create(service)
    _gate_ready(service)
    history = WaiverHistory(service)
    _approve_both(history)
    definition = service.definitions[NEWRES]
    assert definition.waiver_requirement(GATE) == "ALL_REQUIRED:R_CONTRACTOR,R_CUSTOMER"
    row = next(w for w in definition.hard_stop_waiver_roles if w.task_id == GATE)
    extra = row.model_copy(update={"role_id": "R_LEGAL"})
    service.definitions[NEWRES] = definition.model_copy(
        update={"hard_stop_waiver_roles": (*definition.hard_stop_waiver_roles, extra)}
    )
    assert service.definitions[NEWRES].waiver_requirement(GATE).endswith("R_CUSTOMER,R_LEGAL")
    with pytest.raises(WaiverApprovalsIncompleteError):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    assert {(s, why) for _, s, why in _statuses(history)} == {
        ("INVALIDATED", "REQUIREMENT_CHANGED")
    }
    assert _state(service, GATE).status is TaskStatus.NOT_STARTED


def test_rows_written_by_the_unauthenticated_endpoint_never_count(v3_definitions, tmp_path):
    """A database made by commit 0ce4de4 has ``waiver_approvals`` rows that anyone could
    write. The table is upgraded in place and those rows are kept, but they approve nothing."""
    path = tmp_path / "from_0ce4de4.db"
    service = WorkflowService(
        v3_definitions, WorkflowRepository(make_engine(f"sqlite:///{path}")), CLOCK
    )
    _create(service)
    _gate_ready(service)
    con = sqlite3.connect(path)
    con.executescript(
        """
        DROP TABLE waiver_approvals;
        CREATE TABLE waiver_approvals (
            waiver_approval_id INTEGER NOT NULL PRIMARY KEY,
            instance_id VARCHAR NOT NULL REFERENCES workflow_instances (instance_id),
            task_id VARCHAR(64) NOT NULL, instance_key VARCHAR(64) NOT NULL,
            role_id VARCHAR(64) NOT NULL, approved_by_user_id VARCHAR(128), note TEXT,
            approved_at DATETIME NOT NULL,
            CONSTRAINT uq_waiver_approval UNIQUE (instance_id, task_id, instance_key, role_id));
        INSERT INTO waiver_approvals VALUES
            (1, 'I1', 'C06.03', '', 'R_CUSTOMER', 'anyone', NULL, '2026-12-01'),
            (2, 'I1', 'C06.03', '', 'R_CONTRACTOR', 'anyone', NULL, '2026-12-01');
        """
    )
    con.commit()
    con.close()

    reopened = WorkflowService(
        v3_definitions, WorkflowRepository(make_engine(f"sqlite:///{path}")), CLOCK
    )
    history = WaiverHistory(reopened)
    assert [(r.approved_by_user_id, r.status) for r in history.history("I1")] == [
        ("anyone", None),
        ("anyone", None),
    ]
    assert history.valid_approvals("I1", GATE) == []
    with pytest.raises(WaiverApprovalsIncompleteError):
        history.waive("I1", task_id=GATE, identity=CUSTOMER)
    assert _state(reopened, GATE).status is TaskStatus.NOT_STARTED


# ====================================================================== allowed_actions
def test_resolve_is_never_offered_without_the_handler_in_view(service):
    """Fail closed on the real purchase workflow: P01.06 waits for handler P09.09."""
    _create(service, workflow_id="WF_TN_PURCHASE", property_type="APARTMENT")
    hold = {"status": TaskStatus.REMEDIATING, "status_reason": "EXCEPTION:FUNDING_GAP"}
    # as the engine leaves it after FAIL: the task held, its handler activated
    handler = {"status": TaskStatus.NOT_STARTED, "status_reason": READY}
    _force(service, {"P01.06": hold, "P09.09": handler})
    inst, tasks, _ = service.repo.load("I1")
    definition = service.definitions[("WF_TN_PURCHASE", "1.0.0")]
    held = next(t for t in tasks if t.task_id == "P01.06")
    resolve = TaskAction.RESOLVE_EXCEPTION

    def offered(states):
        return resolve in allowed_actions(definition, inst, held, states)

    without_handler = [t for t in tasks if t.task_id != "P09.09"]
    assert not offered(None)  # no list
    assert not offered([])  # empty list
    assert not offered([held])  # incomplete list
    assert not offered(without_handler)  # handler absent
    assert not offered(tasks)  # handler present, not started
    for status in (TaskStatus.IN_PROGRESS, TaskStatus.PENDING_APPROVAL):  # handler running
        running = [
            t.model_copy(update={"status": status}) if t.task_id == "P09.09" else t for t in tasks
        ]
        assert not offered(running)
    done = [
        t.model_copy(update={"status": TaskStatus.COMPLETED, "status_reason": "COMPLETED"})
        if t.task_id == "P09.09"
        else t
        for t in tasks
    ]
    assert offered(done)  # handler completed
    assert not offered([t for t in done if t.task_id != "P09.09"])  # ...but not in view
    # the to-do list applies the same rule to whatever list it is given
    partial = project_todo_list(definition, inst, without_handler, clock=CLOCK)
    item = next(i for i in partial.blocked_or_remediating if i.task_id == "P01.06")
    assert resolve not in item.allowed_actions
    full = service.todo("I1")
    item = next(i for i in full.blocked_or_remediating if i.task_id == "P01.06")
    assert resolve not in item.allowed_actions


# ====================================================================== expense list
E = "/instances/I1/expenses"


def test_expense_list_is_empty_for_a_new_case(client):
    _create(client)
    r = client.get(E)
    assert (r.status_code, r.json()) == (200, [])


def test_expense_list_of_an_unknown_case_is_404(client):
    r = client.get("/instances/NOPE/expenses")
    assert (r.status_code, r.json()["code"]) == (404, "INSTANCE_NOT_FOUND")


def test_expense_list_shows_what_was_recorded(client):
    _create(client)
    first = client.post(E, json={"task_id": "C01.01", "amount": "100", "description": "fees"})
    second = client.post(E, json={"task_id": "C01.02", "amount": "250.50", "category": "DOCS"})
    assert (first.status_code, second.status_code) == (201, 201)
    listed = sorted(client.get(E).json(), key=lambda e: e["task_id"])
    assert [(e["task_id"], e["amount"], e["instance_key"]) for e in listed] == [
        ("C01.01", "100.00", None),
        ("C01.02", "250.50", None),
    ]
    assert listed[0]["description"] == "fees" and listed[1]["category"] == "DOCS"
    ids = {first.json()["expense_id"], second.json()["expense_id"]}
    assert {e["expense_id"] for e in listed} == ids
    assert all(e["instance_id"] == "I1" for e in listed)
    total = sum(float(e["amount"]) for e in listed)
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == f"{total:.2f}"


def test_expense_list_keeps_the_units_of_a_repeated_task_apart(client):
    _create(client, num_floors=2)
    assert client.post(E, json={"task_id": "C07.07", "amount": "10"}).status_code == 422
    for key, amount in (("floor_1", "100"), ("floor_2", "250"), ("floor_2", "40")):
        body = {"task_id": "C07.07", "instance_key": key, "amount": amount}
        assert client.post(E, json=body).status_code == 201
    unknown = {"task_id": "C07.07", "instance_key": "floor_9", "amount": "1"}
    assert client.post(E, json=unknown).status_code == 404
    listed = client.get(E).json()
    assert sorted((e["instance_key"], e["amount"]) for e in listed) == [
        ("floor_1", "100.00"),
        ("floor_2", "250.00"),
        ("floor_2", "40.00"),
    ]
    todo = client.get("/instances/I1/todo", params={"include_not_applicable": True}).json()
    items = [i for g in todo.values() if isinstance(g, list) for i in g if isinstance(i, dict)]
    spent = {i["instance_key"]: i["actual_spent"] for i in items if i["task_id"] == "C07.07"}
    assert spent == {"floor_1": "100.00", "floor_2": "290.00"}


def test_a_retried_expense_is_listed_once_and_its_key_is_not_shown(client):
    _create(client)
    body = {"task_id": "C01.01", "amount": "75", "idempotency_key": "retry-1"}
    first = client.post(E, json=body)
    again = client.post(E, json=body)
    assert first.status_code == 201 and again.json()["expense_id"] == first.json()["expense_id"]
    # the same key for a different expense is a conflict, not a second entry
    assert client.post(E, json=body | {"amount": "80"}).status_code == 409
    listed = client.get(E).json()
    assert [(e["expense_id"], e["amount"]) for e in listed] == [
        (first.json()["expense_id"], "75.00")
    ]
    assert "idempotency_key" not in listed[0]
    assert "retry-1" not in client.get(E).text


def test_expense_list_holds_only_the_case_asked_for(client):
    service = _create(client)
    _create(service, instance_id="I2")
    client.post(E, json={"task_id": "C01.01", "amount": "100"})
    client.post("/instances/I2/expenses", json={"task_id": "C01.01", "amount": "999"})
    assert [e["amount"] for e in client.get(E).json()] == ["100.00"]
    assert [e["amount"] for e in client.get("/instances/I2/expenses").json()] == ["999.00"]


# ====================================================================== database, runtime
def test_a_database_written_before_this_change_still_reads(v3_definitions, tmp_path):
    """A candidate database (4b3fd7c) has no ``waiver_approvals`` table and stores money
    as text. Opening it adds the table and changes nothing else."""
    path = tmp_path / "candidate.db"
    url = f"sqlite:///{path}"
    before = WorkflowService(v3_definitions, WorkflowRepository(make_engine(url)), CLOCK)
    before.create_instance(
        workflow_id="WF_TN_NEWRES",
        customer_id="CUST1",
        instance_id="I1",
        context={"num_floors": 2},
        total_budget="2500000.50",
    )
    before.add_expense("I1", task_id="C01.01", amount="12500.50", idempotency_key="k1")
    before.add_expense("I1", task_id="C07.07", amount="250", instance_key="floor_2")
    con = sqlite3.connect(path)
    con.execute("DROP TABLE waiver_approvals")  # as 4b3fd7c left it
    con.commit()
    stored = con.execute("SELECT typeof(amount), amount FROM expenses ORDER BY amount").fetchall()
    con.close()
    assert stored == [("text", "12500.50"), ("text", "250.00")]

    after = WorkflowService(v3_definitions, WorkflowRepository(make_engine(url)), CLOCK)
    dashboard = after.dashboard("I1")
    assert (str(dashboard.total_budget), str(dashboard.total_spent)) == ("2500000.50", "12750.50")
    assert sorted((e.task_id, e.instance_key, str(e.amount)) for e in after.expenses("I1")) == [
        ("C01.01", None, "12500.50"),
        ("C07.07", "floor_2", "250.00"),
    ]
    # the retry key still protects the old entry
    again = after.add_expense("I1", task_id="C01.01", amount="12500.50", idempotency_key="k1")
    assert len(after.expenses("I1")) == 2 and str(again.amount) == "12500.50"
    assert WaiverHistory(after).history("I1") == []
    con = sqlite3.connect(path)
    indexes = {r[1] for r in con.execute("PRAGMA index_list(expenses)")}
    con.close()
    assert "ux_expenses_idempotency" in indexes


def test_the_service_code_is_valid_python_3_11():
    """The machines here run Python 3.11: no file may need newer syntax (PEP 695 ...)."""
    files = sorted(Path("workflow_engine").rglob("*.py"))
    assert len(files) > 10
    for file in files:
        ast.parse(file.read_text(encoding="utf-8"), filename=str(file), feature_version=(3, 11))
