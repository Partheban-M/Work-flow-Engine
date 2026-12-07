"""REST API over the real v3 workbook definitions."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from workflow_engine.api import WorkflowService
from workflow_engine.api.app import create_app
from workflow_engine.core import FixedClock
from workflow_engine.db import WorkflowRepository, make_engine

pytestmark = pytest.mark.api


@pytest.fixture
def client(v3_definitions):
    service = WorkflowService(
        v3_definitions,
        WorkflowRepository(make_engine()),
        FixedClock(datetime(2026, 12, 7, tzinfo=UTC)),
    )
    return TestClient(create_app(service))


def _create(client, **extra):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "CUST1", "instance_id": "I1"} | extra
    r = client.post("/instances", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _first_ready(client, instance_id="I1"):
    todo = client.get(f"/instances/{instance_id}/todo").json()
    return todo["actionable_now"][0]


def test_list_workflows(client):
    wfs = {w["workflow_id"]: w for w in client.get("/workflows").json()}
    assert wfs["WF_TN_NEWRES"]["task_count"] == 97
    assert wfs["WF_TN_PURCHASE"]["task_count"] == 71


def test_journey_start_complete_dashboard_history(client):
    created = _create(client, total_budget="1000000")
    assert created["instance_state"]["workflow_version"] == "1.1.0"

    item = _first_ready(client)
    assert "START" in item["allowed_actions"]
    task_id = item["task_id"]
    for action in ("START", "COMPLETE"):
        r = client.post("/instances/I1/actions", json={"action": action, "task_id": task_id})
        assert r.status_code == 200, r.text

    state = client.get("/instances/I1").json()
    task = next(t for t in state["task_states"] if t["task_id"] == task_id)
    assert task["status"] == "COMPLETED"

    dash = client.get("/instances/I1/dashboard").json()
    assert dash["closed_tasks"] >= 1
    hist = client.get("/instances/I1/history").json()
    assert [h["new_status"] for h in hist if h["task_id"] == task_id][-2:] == [
        "IN_PROGRESS",
        "COMPLETED",
    ]

    r = client.post("/instances/I1/expenses", json={"task_id": task_id, "amount": "5000"})
    assert r.status_code == 201
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "5000.00"


def test_errors(client):
    assert client.get("/instances/missing").status_code == 404
    assert (
        client.post("/instances", json={"workflow_id": "NOPE", "customer_id": "C"}).status_code
        == 404
    )
    _create(client)
    locked = client.get("/instances/I1/todo").json()["upcoming_locked"][0]["task_id"]
    r = client.post("/instances/I1/actions", json={"action": "COMPLETE", "task_id": locked})
    assert r.status_code == 409
    assert "code" in r.json()
    assert (
        client.post(
            "/instances",
            json={"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"},
        ).status_code
        == 409
    )
    r = client.post("/instances/I1/actions", json={"action": "FAIL", "task_id": locked})
    assert r.status_code == 422  # outcome_code required (request validation)


def test_latest_version_selected_semantically(v3_definitions):
    base = v3_definitions[("WF_TN_NEWRES", "1.1.0")]
    newer = base.model_copy(
        update={"workflow": base.workflow.model_copy(update={"workflow_version": "1.10.0"})}
    )
    older = base.model_copy(
        update={"workflow": base.workflow.model_copy(update={"workflow_version": "1.9.0"})}
    )
    defs = {("WF_TN_NEWRES", "1.10.0"): newer, ("WF_TN_NEWRES", "1.9.0"): older}
    service = WorkflowService(defs, WorkflowRepository(make_engine()))
    assert service.definition("WF_TN_NEWRES").workflow.workflow_version == "1.10.0"
