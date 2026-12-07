"""Developer 2 hardening: database error mapping, external-action outbox, changed-row
writes and workflow definition reload."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError, OperationalError
from workflow_engine.api import DefinitionReloadError, WorkflowService
from workflow_engine.api.app import create_app, create_app_from_env
from workflow_engine.core import (
    READY,
    ActionRequest,
    FixedClock,
    TaskAction,
    WorkflowDefinitionError,
    apply_action,
    initialize_workflow,
)
from workflow_engine.db import (
    ConcurrencyError,
    DatabaseBusyError,
    PersistenceError,
    WorkflowRepository,
    make_engine,
)
from workflow_engine.db.repository import _classify

NEWRES = ("WF_TN_NEWRES", "1.1.0")
CLOCK = FixedClock(datetime(2026, 12, 7, 9, 30, tzinfo=UTC))


@pytest.fixture
def newres(v3_definitions):
    return v3_definitions[NEWRES]


@pytest.fixture
def service(v3_definitions):
    return WorkflowService(v3_definitions, WorkflowRepository(make_engine()), CLOCK)


@pytest.fixture
def client(service):
    return TestClient(create_app(service), raise_server_exceptions=False)


def _create(client, instance_id="I1"):
    r = client.post(
        "/instances",
        json={"workflow_id": NEWRES[0], "customer_id": "C1", "instance_id": instance_id},
    )
    assert r.status_code == 201, r.text


# ======================================================================================
# 1. Database error handling
# ======================================================================================


class _FakeDriverError(Exception):
    def __init__(self, message: str, sqlstate: str | None = None) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate


@pytest.mark.db
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            IntegrityError("x", {}, sqlite3.IntegrityError("UNIQUE constraint failed: t.id")),
            ConcurrencyError,
        ),
        (IntegrityError("x", {}, _FakeDriverError("dup", sqlstate="23505")), ConcurrencyError),
        (
            OperationalError("x", {}, sqlite3.OperationalError("database is locked")),
            DatabaseBusyError,
        ),
        (
            OperationalError("x", {}, _FakeDriverError("deadlock", sqlstate="40P01")),
            DatabaseBusyError,
        ),
        (
            OperationalError("x", {}, _FakeDriverError("serialize", sqlstate="40001")),
            DatabaseBusyError,
        ),
        (
            OperationalError("x", {}, sqlite3.OperationalError("no such table: task_instances")),
            PersistenceError,
        ),
        (OperationalError("x", {}, sqlite3.OperationalError("disk I/O error")), PersistenceError),
        (
            IntegrityError("x", {}, sqlite3.IntegrityError("NOT NULL constraint failed: t.c")),
            PersistenceError,
        ),
    ],
)
def test_database_errors_are_classified(error, expected):
    result = _classify(error)
    assert type(result) is expected
    if expected is PersistenceError:  # never reported as a conflict
        assert not isinstance(result, ConcurrencyError)


@pytest.mark.db
def test_version_conflict_is_409(service, client):
    _create(client)
    inst, tasks, version = service.repo.load("I1")
    ready = next(t for t in tasks if t.status_reason == READY)
    result = apply_action(
        service.definition(*NEWRES),
        inst,
        tasks,
        ActionRequest(action=TaskAction.START, task_id=ready.task_id),
        CLOCK,
    )
    service.repo.save_transition(result, expected_row_version=version)
    with pytest.raises(ConcurrencyError) as caught:
        service.repo.save_transition(result, expected_row_version=version)
    assert caught.value.code == "CONCURRENT_MODIFICATION"


@pytest.mark.db
def test_real_sqlite_lock_is_reported_busy(tmp_path, v3_definitions):
    url = f"sqlite:///{tmp_path / 'lock.db'}"
    engine = make_engine(url, connect_args={"timeout": 0.05})
    service = WorkflowService(v3_definitions, WorkflowRepository(engine), CLOCK)
    client = TestClient(create_app(service), raise_server_exceptions=False)

    blocker = sqlite3.connect(tmp_path / "lock.db", isolation_level=None)
    blocker.execute("BEGIN IMMEDIATE")  # holds the write lock
    try:
        r = client.post(
            "/instances", json={"workflow_id": NEWRES[0], "customer_id": "C", "instance_id": "L"}
        )
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    assert r.status_code == 409
    assert r.json()["code"] == "DATABASE_BUSY"
    # once the lock is gone the same request succeeds: busy means "retry"
    retry = client.post(
        "/instances", json={"workflow_id": NEWRES[0], "customer_id": "C", "instance_id": "L"}
    )
    assert retry.status_code == 201


@pytest.mark.db
def test_unexpected_database_failure_is_500_not_conflict(service, client):
    _create(client)
    with service.repo.engine.begin() as conn:
        conn.execute(text("DROP TABLE task_instances"))
    for method, path in (
        ("GET", "/instances/I1"),
        ("GET", "/instances/I1/todo"),
        ("POST", "/instances/I1/actions"),
    ):
        body = {"action": "START", "task_id": "C01.01"} if method == "POST" else None
        r = client.request(method, path, json=body)
        assert r.status_code == 500, (path, r.text)
        assert r.json() == {
            "code": "DATABASE_ERROR",
            "message": "A database error occurred",
            "details": {},
        }  # no SQL or driver text leaks to the client


@pytest.mark.db
def test_failed_save_writes_nothing(service, newres):
    """Instance, tasks, history and outbox are one transaction."""
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    service.repo.save_transition(r)
    issue = apply_action(
        newres,
        r.instance_state,
        r.task_states,
        ActionRequest(action=TaskAction.REPORT_ISSUE, task_id="C01.01", outcome_code="SLA_BREACH"),
        CLOCK,
    )
    assert issue.external_actions
    bad = issue.model_copy(update={"events": issue.events + r.events[:1]})  # duplicate id
    with pytest.raises(ConcurrencyError):
        service.repo.save_transition(bad, expected_row_version=1)
    assert service.repo.get_row_version("I1") == 1
    assert service.repo.external_actions("I1") == []
    assert len(service.repo.history("I1")) == len(r.events)


# ======================================================================================
# 2. External actions outbox
# ======================================================================================


@pytest.mark.api
def test_external_actions_are_queued_listed_and_completed(client):
    _create(client)
    assert client.get("/instances/I1/external-actions").json() == []

    r = client.post(
        "/instances/I1/actions",
        json={"action": "REPORT_ISSUE", "task_id": "C01.01", "outcome_code": "SLA_BREACH"},
    )
    assert r.status_code == 200
    returned = r.json()["external_actions"]
    assert [a["action_code"] for a in returned] == ["ESCALATE"]

    queued = client.get("/instances/I1/external-actions?status=PENDING").json()
    assert len(queued) == 1
    record = queued[0]
    assert record["status"] == "PENDING"
    assert record["action"] == returned[0]  # the core contract, stored unchanged
    assert record["action"]["role_id"] == "R_PROJECT_MANAGER"
    assert record["created_at"] == r.json()["instance_state"]["updated_at"]

    aid = record["external_action_id"]
    done = client.post(
        f"/instances/I1/external-actions/{aid}/complete", json={"completed_by_user_id": "pm1"}
    )
    assert done.status_code == 200
    assert done.json()["status"] == "DONE"
    assert done.json()["completed_by_user_id"] == "pm1"
    again = client.post(f"/instances/I1/external-actions/{aid}/complete")  # idempotent
    assert again.status_code == 200
    assert again.json() == done.json()

    assert client.get("/instances/I1/external-actions?status=PENDING").json() == []
    assert len(client.get("/instances/I1/external-actions?status=DONE").json()) == 1


@pytest.mark.api
def test_external_action_errors(client):
    _create(client)
    _create(client, "I2")
    client.post(
        "/instances/I1/actions",
        json={"action": "REPORT_ISSUE", "task_id": "C01.01", "outcome_code": "SLA_BREACH"},
    )
    aid = client.get("/instances/I1/external-actions").json()[0]["external_action_id"]
    assert client.get("/instances/NOPE/external-actions").status_code == 404
    r = client.post(f"/instances/I2/external-actions/{aid}/complete")  # other instance
    assert r.status_code == 404
    assert r.json()["code"] == "EXTERNAL_ACTION_NOT_FOUND"
    assert client.post("/instances/I1/external-actions/999/complete").status_code == 404
    assert client.get("/instances/I1/external-actions?status=BOGUS").status_code == 422


# ======================================================================================
# 3A. Only changed task rows are written
# ======================================================================================


@pytest.mark.db
def test_only_changed_task_rows_are_written(service, newres):
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    service.repo.save_transition(r)
    ready = next(t for t in r.task_states if t.status_reason == READY)
    r2 = apply_action(
        newres,
        r.instance_state,
        r.task_states,
        ActionRequest(action=TaskAction.START, task_id=ready.task_id),
        CLOCK,
    )
    changed = sum(a != b for a, b in zip(r.task_states, r2.task_states, strict=True))
    assert 0 < changed < len(r2.task_states)

    writes: list[tuple[str, int]] = []  # (statement verb, rows sent)

    def listener(conn, cursor, statement, parameters, context, executemany):
        if "task_instances" in statement and not statement.lstrip().startswith("SELECT"):
            writes.append((statement.split()[0], len(parameters) if executemany else 1))

    event.listen(service.repo.engine, "before_cursor_execute", listener)
    try:
        service.repo.save_transition(r2, expected_row_version=1)
    finally:
        event.remove(service.repo.engine, "before_cursor_execute", listener)

    assert {verb for verb, _ in writes} == {"UPDATE"}
    assert sum(rows for _, rows in writes) == changed  # not one write per task
    _, stored, _ = service.repo.load("I1")
    assert [t.model_dump() for t in stored] == [t.model_dump() for t in r2.task_states]


@pytest.mark.db
def test_no_task_writes_when_nothing_changed(service, newres):
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    service.repo.save_transition(r)
    same = r.model_copy(update={"events": ()})
    statements: list[str] = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(service.repo.engine, "before_cursor_execute", listener)
    try:
        service.repo.save_transition(same, expected_row_version=1)
    finally:
        event.remove(service.repo.engine, "before_cursor_execute", listener)
    assert not [
        s for s in statements if "task_instances" in s and not s.lstrip().startswith("SELECT")
    ]


@pytest.mark.db
def test_vanished_task_rows_are_deleted(service, newres):
    r = initialize_workflow(newres, instance_id="I1", customer_id="C1", context={}, clock=CLOCK)
    service.repo.save_transition(r)
    fewer = r.model_copy(update={"task_states": r.task_states[:-1], "events": ()})
    service.repo.save_transition(fewer, expected_row_version=1)
    assert len(service.repo.load("I1")[1]) == len(r.task_states) - 1


# ======================================================================================
# 3B. Definition reload
# ======================================================================================


@pytest.mark.api
def test_reload_definitions(v3_definitions):
    service = WorkflowService(
        {NEWRES: v3_definitions[NEWRES]}, WorkflowRepository(make_engine()), CLOCK
    )
    loads: list[str] = []

    def loader():
        loads.append("x")
        return v3_definitions

    client = TestClient(create_app(service, definitions_loader=loader))
    assert [w["workflow_id"] for w in client.get("/workflows").json()] == ["WF_TN_NEWRES"]
    r = client.post("/admin/reload-definitions")
    assert r.status_code == 200
    assert {w["workflow_id"] for w in r.json()} == {"WF_TN_NEWRES", "WF_TN_PURCHASE"}
    assert {w["workflow_id"] for w in client.get("/workflows").json()} == {
        "WF_TN_NEWRES",
        "WF_TN_PURCHASE",
    }
    assert loads == ["x"]


@pytest.mark.api
def test_reload_keeps_versions_used_by_stored_instances(service, v3_definitions):
    purchase_only = {k: v for k, v in v3_definitions.items() if k != NEWRES}
    client = TestClient(
        create_app(service, definitions_loader=lambda: purchase_only),
        raise_server_exceptions=False,
    )
    _create(client)
    r = client.post("/admin/reload-definitions")
    assert r.status_code == 409
    assert r.json()["code"] == "DEFINITION_RELOAD_REJECTED"
    assert "WF_TN_NEWRES@1.1.0" in r.json()["message"]
    assert NEWRES in service.definitions  # unchanged
    assert client.get("/instances/I1/todo").status_code == 200
    with pytest.raises(DefinitionReloadError):
        service.reload_definitions(purchase_only)


@pytest.mark.api
def test_reload_with_invalid_workbook_keeps_current_definitions(service):
    def broken():
        raise WorkflowDefinitionError("bad workbook", sheet="tasks")

    client = TestClient(
        create_app(service, definitions_loader=broken), raise_server_exceptions=False
    )
    before = dict(service.definitions)
    r = client.post("/admin/reload-definitions")
    assert r.status_code == 400
    assert service.definitions == before


@pytest.mark.api
def test_reload_endpoint_only_with_loader(client):
    assert client.post("/admin/reload-definitions").status_code == 404


@pytest.mark.api
def test_startup_from_env_still_loads_and_offers_reload(monkeypatch, workbook_path):
    monkeypatch.setenv("INIHOME_WORKBOOK", str(workbook_path))
    monkeypatch.setenv("INIHOME_DB_URL", "sqlite:///:memory:")
    client = TestClient(create_app_from_env())
    assert {w["workflow_id"] for w in client.get("/workflows").json()} == {
        "WF_TN_NEWRES",
        "WF_TN_PURCHASE",
    }
    assert client.post("/admin/reload-definitions").status_code == 200
