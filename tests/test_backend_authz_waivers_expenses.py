"""API-layer role checks, stored waiver approvals and per-instance expenses (v3 workbook).

* D2-2: ``actor_role_id`` is checked against ``task_roles`` before the core is called.
* D2-3: waiver approvals are recorded server-side; ALL_REQUIRED needs every waiver role.
* D2-4: expenses carry ``instance_key`` so repeated task instances keep separate spend.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from workflow_engine.api import WorkflowService
from workflow_engine.api.app import create_app
from workflow_engine.api.authorization import permitted_roles
from workflow_engine.core import FixedClock, TaskAction, TaskStatus
from workflow_engine.db import WorkflowRepository, make_engine

pytestmark = [pytest.mark.api, pytest.mark.db]

NOW = datetime(2026, 12, 7, tzinfo=UTC)


def _client(definitions, *, require_actor_role: bool = False, engine=None) -> TestClient:
    service = WorkflowService(
        definitions,
        WorkflowRepository(engine or make_engine()),
        FixedClock(NOW),
        require_actor_role=require_actor_role,
    )
    return TestClient(create_app(service))


@pytest.fixture
def client(v3_definitions):
    return _client(v3_definitions)


def _create(client, **extra):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "CUST1", "instance_id": "I1"} | extra
    r = client.post("/instances", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _act(client, **body):
    return client.post("/instances/I1/actions", json=body)


def _task(client, task_id, instance_key=None):
    return next(
        t
        for t in client.get("/instances/I1").json()["task_states"]
        if t["task_id"] == task_id and t["instance_key"] == instance_key
    )


# --------------------------------------------------------------------------- D2-2: roles


class TestRoleValidation:
    # C01.01 (ready on day one): R_PROJECT_MANAGER is the only RESPONSIBLE role

    def test_allowed_role_succeeds(self, client):
        _create(client)
        r = _act(client, action="START", task_id="C01.01", actor_role_id="R_PROJECT_MANAGER")
        assert r.status_code == 200, r.text
        assert _task(client, "C01.01")["status"] == "IN_PROGRESS"
        event = client.get("/instances/I1/history").json()[-1]
        assert event["changed_by_role_id"] == "R_PROJECT_MANAGER"

    def test_role_not_on_task_is_rejected_and_nothing_changes(self, client):
        _create(client)
        r = _act(client, action="START", task_id="C01.01", actor_role_id="R_CUSTOMER")
        assert r.status_code == 403
        assert r.json()["code"] == "ROLE_NOT_PERMITTED"
        assert _task(client, "C01.01")["status"] == "NOT_STARTED"

    def test_unknown_role_is_rejected(self, client):
        _create(client)
        r = _act(client, action="START", task_id="C01.01", actor_role_id="R_NOBODY")
        assert r.status_code == 403
        assert r.json()["code"] == "ROLE_NOT_PERMITTED"
        r = _act(client, action="CANCEL", actor_role_id="R_NOBODY")
        assert r.status_code == 403
        assert client.get("/instances/I1").json()["instance_state"]["current_status"] == "ACTIVE"

    def test_cancel_by_a_workflow_role(self, client):
        _create(client)
        r = _act(client, action="CANCEL", actor_role_id="R_CUSTOMER")
        assert r.status_code == 200, r.text

    def test_no_role_keeps_existing_behaviour(self, client):
        _create(client)  # the Customer App sends no actor_role_id
        for action in ("START", "COMPLETE"):
            assert _act(client, action=action, task_id="C01.01").status_code == 200

    def test_role_can_be_made_mandatory(self, v3_definitions):
        client = _client(v3_definitions, require_actor_role=True)
        _create(client)
        r = _act(client, action="START", task_id="C01.01")
        assert r.status_code == 403
        assert r.json()["code"] == "ROLE_NOT_PERMITTED"
        r = _act(client, action="START", task_id="C01.01", actor_role_id="R_PROJECT_MANAGER")
        assert r.status_code == 200

    def test_approval_needs_an_approver_role(self, v3_definitions):
        # C03.09: R_ARCHITECT responsible, R_CUSTOMER supporting and approver
        d = v3_definitions[("WF_TN_NEWRES", "1.1.0")]
        work = permitted_roles(d, TaskAction.COMPLETE, "C03.09")
        assert work == {"R_ARCHITECT", "R_CUSTOMER"}
        service = WorkflowService(v3_definitions, WorkflowRepository(make_engine()))
        state = service.create_instance(workflow_id="WF_TN_NEWRES", customer_id="C").task("C03.09")
        pending = state.model_copy(update={"status": TaskStatus.PENDING_APPROVAL})
        assert permitted_roles(d, TaskAction.COMPLETE, "C03.09", pending) == {"R_CUSTOMER"}
        assert permitted_roles(d, TaskAction.SUBMIT_FOR_APPROVAL, "C03.09") == work


# ------------------------------------------------------------------ D2-3: waiver approvals

# C06.03 "Contract": WAIVER_ONLY hard stop, waiver roles R_CONTRACTOR + R_CUSTOMER,
# approval_mode ALL_REQUIRED


class TestWaiverApprovals:
    def _approve(self, client, role, task_id="C06.03"):
        return client.post(
            "/instances/I1/waiver-approvals",
            json={"task_id": task_id, "role_id": role, "approved_by_user_id": f"u-{role}"},
        )

    def test_valid_approvals_allow_waive(self, client):
        _create(client)
        assert self._approve(client, "R_CUSTOMER").status_code == 201
        r = self._approve(client, "R_CONTRACTOR")
        assert r.status_code == 201, r.text
        assert r.json()["approved_by_user_id"] == "u-R_CONTRACTOR"
        listed = client.get("/instances/I1/waiver-approvals", params={"task_id": "C06.03"})
        assert {a["role_id"] for a in listed.json()} == {"R_CUSTOMER", "R_CONTRACTOR"}

        r = _act(client, action="WAIVE", task_id="C06.03", actor_role_id="R_CUSTOMER")
        assert r.status_code == 200, r.text
        assert _task(client, "C06.03")["status"] == "WAIVED"

    def test_missing_approval_fails(self, client):
        _create(client)
        r = _act(client, action="WAIVE", task_id="C06.03")
        assert r.status_code == 409
        assert r.json()["code"] == "SKIP_NOT_ALLOWED"  # core: no recorded approval
        assert self._approve(client, "R_CUSTOMER").status_code == 201
        r = _act(client, action="WAIVE", task_id="C06.03")  # R_CONTRACTOR still missing
        assert r.status_code == 409
        assert r.json()["code"] == "WAIVER_APPROVALS_INCOMPLETE"
        assert "R_CONTRACTOR" in r.json()["message"]
        assert _task(client, "C06.03")["status"] == "NOT_STARTED"

    def test_invalid_approver_fails(self, client):
        _create(client)
        r = self._approve(client, "R_PROJECT_MANAGER")
        assert r.status_code == 403
        assert r.json()["code"] == "INVALID_WAIVER_APPROVER"
        r = self._approve(client, "R_CUSTOMER", task_id="C01.01")  # no waiver approver
        assert r.status_code == 403
        assert client.get("/instances/I1/waiver-approvals").json() == []

    def test_duplicate_and_unknown_targets(self, client):
        _create(client)
        assert self._approve(client, "R_CUSTOMER").status_code == 201
        r = self._approve(client, "R_CUSTOMER")
        assert r.status_code == 409
        assert r.json()["code"] == "WAIVER_APPROVAL_EXISTS"
        assert self._approve(client, "R_CUSTOMER", task_id="NOPE").status_code == 404
        r = client.post(
            "/instances/NOPE/waiver-approvals", json={"task_id": "C06.03", "role_id": "R_CUSTOMER"}
        )
        assert r.status_code == 404

    def test_client_supplied_approvals_still_rejected(self, client):
        _create(client)
        r = _act(client, action="WAIVE", task_id="C06.03", waiver_approvals=["R_CUSTOMER"])
        assert r.status_code == 403
        assert r.json()["code"] == "WAIVER_APPROVALS_NOT_ACCEPTED"

    def test_waive_by_role_outside_task_is_rejected(self, client):
        _create(client)
        self._approve(client, "R_CUSTOMER")
        self._approve(client, "R_CONTRACTOR")
        r = _act(client, action="WAIVE", task_id="C06.03", actor_role_id="R_ARCHITECT")
        assert r.status_code == 403
        assert _task(client, "C06.03")["status"] == "NOT_STARTED"


# ------------------------------------------------------------- D2-4: per-instance expenses

# C08.01 "Material delivery" repeats PER_DELIVERY: delivery_1, delivery_2


class TestExpensesPerInstance:
    def test_repeated_instances_keep_separate_expenses(self, client):
        _create(client, context={"num_floors": 2})
        for key, amount in (("delivery_1", "1000"), ("delivery_2", "250")):
            r = client.post(
                "/instances/I1/expenses",
                json={"task_id": "C08.01", "instance_key": key, "amount": amount},
            )
            assert r.status_code == 201, r.text
            assert r.json()["instance_key"] == key

        listed = client.get("/instances/I1/expenses").json()
        assert [(e["instance_key"], e["amount"]) for e in listed] == [
            ("delivery_1", "1000.00"),
            ("delivery_2", "250.00"),
        ]
        todo = client.get("/instances/I1/todo").json()
        items = [i for group in todo.values() if isinstance(group, list) for i in group]
        spent = {i["instance_key"]: i["actual_spent"] for i in items if i["task_id"] == "C08.01"}
        assert spent == {"delivery_1": "1000.00", "delivery_2": "250.00"}
        assert client.get("/instances/I1/dashboard").json()["total_spent"] == "1250.00"

    def test_repeated_task_needs_instance_key(self, client):
        _create(client, context={"num_floors": 2})
        r = client.post("/instances/I1/expenses", json={"task_id": "C08.01", "amount": "1"})
        assert r.status_code == 422
        assert r.json()["code"] == "INSTANCE_KEY_REQUIRED"
        r = client.post(
            "/instances/I1/expenses",
            json={"task_id": "C08.01", "instance_key": "delivery_9", "amount": "1"},
        )
        assert r.status_code == 404
        assert client.get("/instances/I1/expenses").json() == []

    def test_single_task_needs_no_key(self, client):
        _create(client)
        r = client.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": "10"})
        assert r.status_code == 201
        assert r.json()["instance_key"] is None

    def test_existing_database_gets_the_column(self, v3_definitions, tmp_path):
        url = f"sqlite:///{tmp_path / 'old.db'}"
        old = create_engine(url)
        with old.begin() as c:  # the expenses table as first released
            c.execute(
                text(
                    "CREATE TABLE expenses (expense_id VARCHAR(128) PRIMARY KEY, "
                    "instance_id VARCHAR(128), task_id VARCHAR(64), amount NUMERIC(18, 2), "
                    "category VARCHAR(64), description TEXT, recorded_at DATETIME)"
                )
            )
        old.dispose()
        engine = make_engine(url)
        assert "instance_key" in {c["name"] for c in inspect(engine).get_columns("expenses")}
        client = _client(v3_definitions, engine=engine)
        _create(client, context={"num_floors": 2})
        with engine.begin() as c:  # a row written before the column existed
            c.execute(
                text(
                    "INSERT INTO expenses (expense_id, instance_id, task_id, amount, "
                    "recorded_at) VALUES ('E0', 'I1', 'C08.01', 7, '2026-12-01 00:00:00')"
                )
            )
        items = client.get("/instances/I1/todo").json()
        flat = [i for g in items.values() if isinstance(g, list) for i in g]
        spent = {i["instance_key"]: i["actual_spent"] for i in flat if i["task_id"] == "C08.01"}
        assert spent["delivery_1"] == "7.00"  # legacy spend shown on the first instance
        assert Decimal(spent["delivery_2"]) == 0
        engine.dispose()
