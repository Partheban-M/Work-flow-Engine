"""Regression tests for the backend remediation: REST API, on the real v3 workbook.

Each section names the review finding it guards (C1, C2, C3, M7, M8, M9, M10 and the
minor validation items).
"""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from workflow_engine.api import WorkflowService
from workflow_engine.api.app import (
    API_MONEY_MAX,
    ConfigurationError,
    create_app,
    create_app_from_env,
)
from workflow_engine.api.service import WorkflowVersionError, parse_version
from workflow_engine.core import ActionRequest, FixedClock, TaskAction
from workflow_engine.db import WorkflowRepository, make_engine

pytestmark = pytest.mark.api

CLOCK = FixedClock(datetime(2026, 12, 7, tzinfo=UTC))


def _service(v3_definitions, url="sqlite:///:memory:"):
    return WorkflowService(v3_definitions, WorkflowRepository(make_engine(url)), CLOCK)


@pytest.fixture
def service(v3_definitions):
    return _service(v3_definitions)


@pytest.fixture
def client(service):
    # server errors are returned as responses, as a real client would see them
    return TestClient(create_app(service), raise_server_exceptions=False)


def _file_url(tmp_path, name="wf.db"):
    return "sqlite:///" + (tmp_path / name).as_posix()


def _create(client, **extra):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "CUST1", "instance_id": "I1"} | extra
    r = client.post("/instances", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _todo_items(client, instance_id="I1", **params):
    todo = client.get(f"/instances/{instance_id}/todo", params=params).json()
    return [item for value in todo.values() if isinstance(value, list) for item in value]


def _spent_per_unit(client, task_id):
    return {
        i["instance_key"]: i["actual_spent"] for i in _todo_items(client) if i["task_id"] == task_id
    }


def _assert_error(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert body["code"] == code
    assert isinstance(body["message"], str) and body["message"]
    assert isinstance(body["details"], dict)
    return body


# ====================================================================== C3: money
def test_largest_accepted_money_round_trips_exactly(client):
    top = str(API_MONEY_MAX)
    _create(client, total_budget=top, estimated_costs={"C01.01": top})
    assert client.get("/instances/I1").json()["instance_state"]["total_budget"] == top
    assert client.get("/instances").status_code == 200

    r = client.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": top})
    assert r.status_code == 201 and r.json()["amount"] == top
    dash = client.get("/instances/I1/dashboard")
    assert dash.status_code == 200 and dash.json()["total_spent"] == top
    assert client.get("/instances/I1/todo").status_code == 200


@pytest.mark.parametrize(
    "amount", ["10000000000000.00", "9999999999999999.99", "1e20", "NaN", "Infinity", "-1", "1.001"]
)
def test_money_outside_the_accepted_range_is_rejected(client, amount):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"}
    _assert_error(
        client.post("/instances", json=body | {"total_budget": amount}), 422, "VALIDATION_ERROR"
    )
    _assert_error(
        client.post("/instances", json=body | {"estimated_costs": {"C01.01": amount}}),
        422,
        "VALIDATION_ERROR",
    )
    _create(client)
    r = client.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": amount})
    _assert_error(r, 422, "VALIDATION_ERROR")
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "0.00"


@pytest.mark.parametrize("amount", ["0.01", "0.10", "1234567.89", "999999999999.99"])
def test_money_survives_a_restart_on_a_file_database(v3_definitions, tmp_path, amount):
    url = _file_url(tmp_path)
    first = TestClient(create_app(_service(v3_definitions, url)))
    _create(first, total_budget=amount)
    spent = first.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": amount})
    assert spent.status_code == 201

    second = TestClient(create_app(_service(v3_definitions, url)))
    assert second.get("/instances/I1").json()["instance_state"]["total_budget"] == amount
    assert second.get("/instances/I1/dashboard").json()["total_spent"] == amount


def test_unreadable_legacy_row_does_not_break_the_list_or_other_cases(client, service):
    _create(client, instance_id="GOOD")
    _create(client, instance_id="BAD")
    # a value an earlier build accepted and SQLite then rounded past 18 digits
    with service.repo.engine.begin() as conn:
        conn.execute(
            text("UPDATE workflow_instances SET total_budget = :v WHERE instance_id = 'BAD'"),
            {"v": "10000000000000000.00"},
        )

    listed = client.get("/instances")
    assert listed.status_code == 200
    assert [i["instance_id"] for i in listed.json()] == ["GOOD"]
    assert client.get("/instances/GOOD").status_code == 200
    assert client.get("/instances/GOOD/dashboard").status_code == 200

    body = _assert_error(client.get("/instances/BAD"), 500, "STORED_DATA_INVALID")
    assert "BAD" in body["message"] and "10000000000000000" not in body["message"]


# ====================================================================== M7: expenses
def test_expense_refused_on_a_cancelled_case(client, service):
    _create(client)
    service.apply("I1", ActionRequest(action=TaskAction.CANCEL))
    r = client.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": "5"})
    _assert_error(r, 409, "CASE_NOT_ACTIVE")
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "0.00"


def test_expense_refused_on_a_not_applicable_task(client):
    state = _create(client)
    na = next(t["task_id"] for t in state["task_states"] if t["status"] == "NOT_APPLICABLE")
    r = client.post("/instances/I1/expenses", json={"task_id": na, "amount": "5"})
    _assert_error(r, 409, "EXPENSE_NOT_ALLOWED")
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "0.00"


def test_expense_without_a_key_is_recorded_each_time_as_before(client):
    _create(client)
    body = {"task_id": "C01.01", "amount": "10.00"}
    first = client.post("/instances/I1/expenses", json=body)
    second = client.post("/instances/I1/expenses", json=body)
    assert first.status_code == second.status_code == 201
    assert first.json()["expense_id"] != second.json()["expense_id"]
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "20.00"


@pytest.mark.parametrize("via", ["body", "header"])
def test_retry_with_the_same_key_records_the_expense_once(client, via):
    _create(client)
    body = {"task_id": "C01.01", "amount": "10.00", "description": "cement"}
    headers = {}
    if via == "body":
        body["idempotency_key"] = "retry-1"
    else:
        headers["Idempotency-Key"] = "retry-1"

    first = client.post("/instances/I1/expenses", json=body, headers=headers)
    second = client.post("/instances/I1/expenses", json=body, headers=headers)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert first.json()["idempotency_key"] == "retry-1"
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "10.00"


def test_same_key_with_a_different_expense_is_a_conflict(client):
    _create(client)
    body = {"task_id": "C01.01", "amount": "10.00", "idempotency_key": "k"}
    assert client.post("/instances/I1/expenses", json=body).status_code == 201
    r = client.post("/instances/I1/expenses", json=body | {"amount": "11.00"})
    _assert_error(r, 409, "IDEMPOTENCY_KEY_REUSED")
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "10.00"


def test_same_key_on_another_case_is_independent(client):
    _create(client, instance_id="A")
    _create(client, instance_id="B")
    body = {"task_id": "C01.01", "amount": "10.00", "idempotency_key": "k"}
    assert client.post("/instances/A/expenses", json=body).status_code == 201
    assert client.post("/instances/B/expenses", json=body).status_code == 201
    assert client.get("/instances/B/dashboard").json()["total_spent"] == "10.00"


def test_body_key_and_header_key_must_agree(client):
    _create(client)
    r = client.post(
        "/instances/I1/expenses",
        json={"task_id": "C01.01", "amount": "1", "idempotency_key": "a"},
        headers={"Idempotency-Key": "b"},
    )
    _assert_error(r, 422, "VALIDATION_ERROR")


def test_concurrent_retries_with_one_key_record_one_expense(v3_definitions, tmp_path):
    client = TestClient(create_app(_service(v3_definitions, _file_url(tmp_path))))
    _create(client)
    body = {"task_id": "C01.01", "amount": "10.00", "idempotency_key": "same"}
    results: list[tuple[int, str | None]] = []

    def post() -> None:
        r = client.post("/instances/I1/expenses", json=body)
        results.append((r.status_code, r.json().get("expense_id")))

    threads = [threading.Thread(target=post) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert [status for status, _ in results] == [201] * 8
    assert len({expense_id for _, expense_id in results}) == 1
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "10.00"


def test_concurrent_expenses_without_a_key_are_all_recorded(v3_definitions, tmp_path):
    client = TestClient(create_app(_service(v3_definitions, _file_url(tmp_path))))
    _create(client)
    codes: list[int] = []

    def post() -> None:
        r = client.post("/instances/I1/expenses", json={"task_id": "C01.01", "amount": "10.00"})
        codes.append(r.status_code)

    threads = [threading.Thread(target=post) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [201] * 8
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "80.00"


def test_expense_on_a_repeated_task_is_shown_on_the_unit_it_names(client):
    _create(client, context={"num_floors": 3})
    r = client.post(
        "/instances/I1/expenses",
        json={"task_id": "C07.07", "instance_key": "floor_2", "amount": "50.00"},
    )
    assert r.status_code == 201 and r.json()["instance_key"] == "floor_2"

    assert _spent_per_unit(client, "C07.07") == {
        "floor_1": "0.00",
        "floor_2": "50.00",
        "floor_3": "0.00",
    }
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "50.00"


def test_expense_on_an_unknown_unit_is_not_found(client):
    _create(client, context={"num_floors": 2})
    r = client.post(
        "/instances/I1/expenses",
        json={"task_id": "C07.07", "instance_key": "floor_9", "amount": "1"},
    )
    _assert_error(r, 404, "TASK_NOT_FOUND")


def test_expense_on_a_repeated_task_without_a_unit_is_refused(client):
    """Replaces the earlier rule (accepted and shown on the first unit): the final audit
    requires the unit, so money of different floors is never mixed. The Customer App now
    sends it. See tests/test_final_audit.py for the full behaviour."""
    _create(client, context={"num_floors": 2})
    r = client.post("/instances/I1/expenses", json={"task_id": "C07.07", "amount": "7.00"})
    _assert_error(r, 422, "INSTANCE_KEY_REQUIRED")
    assert _spent_per_unit(client, "C07.07") == {"floor_1": "0.00", "floor_2": "0.00"}


# ====================================================================== M8: errors
@pytest.mark.parametrize(
    "instance_id",
    ["x" * 65, "x" * 5000, "a/b", "a b", "../etc", "a?b", "a#b", "a%2Fb", ".hidden", ""],
)
def test_unusable_instance_id_is_rejected_at_creation(client, instance_id):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": instance_id}
    _assert_error(client.post("/instances", json=body), 422, "VALIDATION_ERROR")
    assert client.get("/instances").json() == []


@pytest.mark.parametrize("instance_id", ["I1", "INST-0A1B2C3D4E5F", "case_1.v2", "x" * 64])
def test_every_accepted_instance_id_can_be_read_back(client, instance_id):
    _create(client, instance_id=instance_id)
    for path in ("", "/todo", "/dashboard", "/history"):
        assert client.get(f"/instances/{instance_id}{path}").status_code == 200


def test_omitted_instance_id_is_generated(client):
    r = client.post("/instances", json={"workflow_id": "WF_TN_NEWRES", "customer_id": "C"})
    assert r.status_code == 201
    generated = r.json()["instance_state"]["instance_id"]
    assert client.get(f"/instances/{generated}").status_code == 200


@pytest.mark.parametrize("field", ["customer_id", "workflow_id", "actor_user_id", "variant_code"])
def test_oversized_identifier_is_rejected(client, field):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"}
    r = client.post("/instances", json=body | {field: "x" * 500})
    _assert_error(r, 422, "VALIDATION_ERROR")


@pytest.mark.parametrize("customer_id", ["", "   ", "a\x00b", "a\nb"])
def test_blank_or_control_character_customer_id_is_rejected(client, customer_id):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": customer_id, "instance_id": "I1"}
    _assert_error(client.post("/instances", json=body), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize(
    ("field", "size"),
    [("note", 2001), ("actor_user_id", 129), ("task_id", 65), ("outcome_code", 65)],
)
def test_oversized_action_field_is_rejected(client, field, size):
    _create(client)
    body = {"action": "START", "task_id": "C01.01"} | {field: "x" * size}
    r = client.post("/instances/I1/actions", json=body)
    _assert_error(r, 422, "VALIDATION_ERROR")
    assert "x" * 50 not in r.text  # the request is not echoed back


def test_validation_error_has_the_common_shape_and_keeps_detail(client):
    r = client.post("/instances", json={"customer_id": "C"})
    body = _assert_error(r, 422, "VALIDATION_ERROR")
    assert "workflow_id" in body["message"]
    # FastAPI's list is kept for clients that read it
    assert body["detail"] == body["details"]["errors"]
    assert body["detail"][0]["loc"] == ["body", "workflow_id"]
    assert "input" not in body["detail"][0]


def test_unknown_route_and_wrong_method_use_the_common_shape(client):
    _assert_error(client.get("/nope"), 404, "NOT_FOUND")
    _assert_error(client.delete("/instances"), 405, "METHOD_NOT_ALLOWED")


def test_unexpected_failure_is_a_structured_500_without_internals(client, service, monkeypatch):
    def boom(_instance_id):
        raise RuntimeError(r"secret token=abc123 at C:\srv\inihome\workflow.db")

    monkeypatch.setattr(service, "get_state", boom)
    r = client.get("/instances/I1")
    body = _assert_error(r, 500, "INTERNAL_ERROR")
    for leaked in ("secret", "abc123", "C:\\", "workflow.db", "Traceback", "RuntimeError"):
        assert leaked not in r.text
    assert body["details"] == {}


def test_duplicate_instance_id_has_its_own_conflict_code(client):
    _create(client)
    r = client.post(
        "/instances", json={"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"}
    )
    _assert_error(r, 409, "INSTANCE_ALREADY_EXISTS")


def test_concurrent_creates_of_one_id_make_one_case(v3_definitions, tmp_path):
    client = TestClient(create_app(_service(v3_definitions, _file_url(tmp_path))))
    codes: list[int] = []

    def post() -> None:
        body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "RACE"}
        codes.append(client.post("/instances", json=body).status_code)

    threads = [threading.Thread(target=post) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201] + [409] * 5
    assert len(client.get("/instances").json()) == 1


# ====================================================================== M9 / variant
@pytest.mark.parametrize("floors", [0, -3, 101, 20000, "many"])
def test_repeat_count_out_of_range_is_rejected_quickly(client, floors):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"}
    r = client.post("/instances", json=body | {"context": {"num_floors": floors}})
    assert r.status_code == 422, r.text
    assert r.json()["code"] in ("REPEAT_COUNT_OUT_OF_RANGE", "VARIABLE_VALIDATION_ERROR")
    assert client.get("/instances").json() == []


def test_unknown_variant_code_is_rejected(client):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"}
    r = client.post("/instances", json=body | {"variant_code": "NOPE"})
    assert r.status_code == 422, r.text
    assert "NOPE" in r.json()["message"]
    assert client.get("/instances").json() == []


# ====================================================================== C1 over HTTP
def test_fee_payment_is_not_actionable_on_day_zero(client):
    _create(client, context={"project": {"approval_route": "ROUTE_A"}})
    todo = client.get("/instances/I1/todo").json()
    assert "C05.04" not in [i["task_id"] for i in todo["actionable_now"]]
    locked = next(i for i in todo["upcoming_locked"] if i["task_id"] == "C05.04")
    assert locked["blocking_task_ids"] == ["C05.02"]
    r = client.post("/instances/I1/actions", json={"action": "START", "task_id": "C05.04"})
    _assert_error(r, 409, "INVALID_TRANSITION")


# ====================================================================== C2: no auth
def test_cancel_is_refused_over_http_and_changes_nothing(client):
    before = _create(client)
    for body in ({"action": "CANCEL"}, {"action": "CANCEL", "task_id": "C01.01"}):
        _assert_error(
            client.post("/instances/I1/actions", json=body), 403, "CANCEL_NOT_AUTHORIZED"
        )
    after = client.get("/instances/I1").json()
    assert after["instance_state"]["current_status"] == "ACTIVE"
    assert [(t["task_instance_id"], t["status"]) for t in after["task_states"]] == [
        (t["task_instance_id"], t["status"]) for t in before["task_states"]
    ]
    history = client.get("/instances/I1/history").json()
    assert not any(e["new_status"] == "CANCELLED" for e in history)


def test_claimed_role_is_refused_and_never_reaches_the_history(client):
    r = client.post(
        "/instances",
        json={
            "workflow_id": "WF_TN_NEWRES",
            "customer_id": "C",
            "instance_id": "I1",
            "actor_role_id": "R_ADMIN",
        },
    )
    _assert_error(r, 403, "ACTOR_ROLE_NOT_ACCEPTED")
    assert client.get("/instances").json() == []

    _create(client)
    r = client.post(
        "/instances/I1/actions",
        json={"action": "START", "task_id": "C01.01", "actor_role_id": "TOTALLY_FAKE_ROLE"},
    )
    _assert_error(r, 403, "ACTOR_ROLE_NOT_ACCEPTED")
    history = client.get("/instances/I1/history").json()
    assert {e["changed_by_role_id"] for e in history} == {None}
    assert not any(e["new_status"] == "IN_PROGRESS" for e in history)


def test_action_without_a_role_still_works(client):
    _create(client)
    r = client.post(
        "/instances/I1/actions",
        json={"action": "START", "task_id": "C01.01", "actor_user_id": "cus_1"},
    )
    assert r.status_code == 200, r.text


# ====================================================================== M10: versions
def test_version_order_follows_semantic_versioning():
    ordered = [
        "0.9",
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "1.0.0-alpha.beta",
        "1.0.0-beta.2",
        "1.0.0-beta.11",
        "1.0.0-rc.1",
        "1.0.0",
        "1.2.0-rc1",
        "1.2.0",
        "1.9.0",
        "1.10.0",
        "v2",
        "2.0.1",
    ]
    keys = [parse_version(v) for v in ordered]
    assert keys == sorted(keys)
    assert len(set(keys)) == len(keys)


def test_equivalent_versions_have_the_same_rank():
    assert parse_version("1.0") == parse_version("1.0.0") == parse_version("v1")
    assert parse_version("1.0.0+build5") == parse_version("1.0.0")
    assert parse_version("1.0.0-rc1+b7") == parse_version("1.0.0-rc1")


@pytest.mark.parametrize(
    "bad",
    ["", "draft", "1.2.x", "1..0", "1.2.beta", "1.0-", "1.0+", "1,0", "1.\u00b2", "1.0 final"],
)
def test_invalid_version_is_refused_clearly(bad):
    with pytest.raises(WorkflowVersionError) as err:
        parse_version(bad)
    assert "not a valid version" in str(err.value)


def _versions(v3_definitions, *versions, effective=None):
    base = v3_definitions[("WF_TN_NEWRES", "1.1.0")]
    defs = {}
    for i, version in enumerate(versions):
        update = {"workflow_version": version}
        if effective is not None:
            update["effective_from"] = effective[i]
        defs[("WF_TN_NEWRES", version)] = base.model_copy(
            update={"workflow": base.workflow.model_copy(update=update)}
        )
    return defs


@pytest.mark.parametrize(
    ("versions", "latest"),
    [
        (("1.2.0-rc1", "1.2.0"), "1.2.0"),
        (("1.2.0", "1.2.0-rc1"), "1.2.0"),
        (("1.9.0", "1.10.0", "1.10.0-beta"), "1.10.0"),
        (("v2", "1.10.0"), "v2"),
        (("1.0.0+build5", "1.0.1"), "1.0.1"),
    ],
)
def test_latest_version_is_chosen_semantically(v3_definitions, versions, latest):
    defs = _versions(v3_definitions, *versions)
    service = WorkflowService(defs, WorkflowRepository(make_engine()))
    assert service.definition("WF_TN_NEWRES").workflow.workflow_version == latest


def test_later_effective_date_still_wins_over_a_higher_version(v3_definitions):
    defs = _versions(
        v3_definitions, "2.0.0", "1.0.0", effective=[date(2026, 1, 1), date(2026, 6, 1)]
    )
    service = WorkflowService(defs, WorkflowRepository(make_engine()))
    assert service.definition("WF_TN_NEWRES").workflow.workflow_version == "1.0.0"


@pytest.mark.parametrize(
    "versions",
    [("1.2.0", "1.2.beta"), ("draft", "1.0.0"), ("1.0", "1.0.0"), ("1.0.0+a", "1.0.0+b")],
)
def test_versions_that_cannot_be_ordered_stop_the_service_at_start(v3_definitions, versions):
    with pytest.raises(WorkflowVersionError):
        WorkflowService(_versions(v3_definitions, *versions), WorkflowRepository(make_engine()))


def test_a_single_version_needs_no_ordering(v3_definitions):
    service = WorkflowService(_versions(v3_definitions, "draft"), WorkflowRepository(make_engine()))
    assert service.definition("WF_TN_NEWRES").workflow.workflow_version == "draft"
    assert service.definition("WF_TN_NEWRES", "draft").workflow.workflow_version == "draft"


# ====================================================================== configuration
def test_missing_workbook_setting_is_a_clear_start_up_error(monkeypatch):
    monkeypatch.delenv("INIHOME_WORKBOOK", raising=False)
    with pytest.raises(ConfigurationError, match="INIHOME_WORKBOOK is not set"):
        create_app_from_env()


def test_workbook_path_that_is_not_a_file_is_a_clear_start_up_error(monkeypatch, tmp_path):
    monkeypatch.setenv("INIHOME_WORKBOOK", str(tmp_path / "missing.xlsx"))
    with pytest.raises(ConfigurationError, match="is not a file"):
        create_app_from_env()


def test_app_starts_from_the_environment(monkeypatch, tmp_path, workbook_path):
    monkeypatch.setenv("INIHOME_WORKBOOK", str(workbook_path))
    monkeypatch.setenv("INIHOME_DB_URL", _file_url(tmp_path))
    client = TestClient(create_app_from_env())
    assert len(client.get("/workflows").json()) == 2


# ====================================================================== route / property type
def _purchase(client, **extra):
    body = {"workflow_id": "WF_TN_PURCHASE", "customer_id": "CUST1", "instance_id": "P1"} | extra
    return client.post("/instances", json=body)


def _statuses(client, instance_id):
    state = client.get(f"/instances/{instance_id}").json()
    return {t["task_id"]: t["status"] for t in state["task_states"] if not t["instance_key"]}


def test_default_route_is_persisted_and_survives_a_restart(v3_definitions, tmp_path):
    url = _file_url(tmp_path)
    first = TestClient(create_app(_service(v3_definitions, url)))
    created = _create(first)  # the Customer App sends no context for construction
    assert created["instance_state"]["variant_code"] == "ROUTE_D"
    assert created["instance_state"]["context_json"]["project"]["approval_route"] == "ROUTE_D"

    second = TestClient(create_app(_service(v3_definitions, url)))
    state = second.get("/instances/I1").json()["instance_state"]
    assert state["context_json"]["project"]["approval_route"] == "ROUTE_D"
    statuses = _statuses(second, "I1")
    assert (statuses["C05.03"], statuses["C05.04"]) == ("NOT_STARTED", "NOT_STARTED")
    # an action after the reload judges the route the same way
    r = second.post("/instances/I1/actions", json={"action": "START", "task_id": "C01.01"})
    assert r.status_code == 200, r.text
    assert _statuses(second, "I1")["C05.03"] == "NOT_STARTED"


@pytest.mark.parametrize(
    ("route", "scrutiny"),
    [("ROUTE_A", "NOT_APPLICABLE"), ("ROUTE_B", "NOT_STARTED"), ("ROUTE_D", "NOT_STARTED")],
)
def test_explicit_route_is_kept_after_a_restart(v3_definitions, tmp_path, route, scrutiny):
    url = _file_url(tmp_path)
    first = TestClient(create_app(_service(v3_definitions, url)))
    _create(first, context={"project": {"approval_route": route}})
    second = TestClient(create_app(_service(v3_definitions, url)))
    state = second.get("/instances/I1").json()["instance_state"]
    assert (state["variant_code"], state["context_json"]["project"]["approval_route"]) == (
        route,
        route,
    )
    statuses = _statuses(second, "I1")
    assert (statuses["C05.03"], statuses["C05.04"]) == (scrutiny, "NOT_STARTED")


def test_invalid_or_contradicting_route_is_rejected(client):
    body = {"workflow_id": "WF_TN_NEWRES", "customer_id": "C", "instance_id": "I1"}
    r = client.post("/instances", json=body | {"context": {"project": {"approval_route": "X"}}})
    assert r.status_code == 422, r.text
    r = client.post(
        "/instances",
        json=body
        | {"variant_code": "ROUTE_C", "context": {"project": {"approval_route": "ROUTE_A"}}},
    )
    _assert_error(r, 422, "VARIANT_MISMATCH")
    assert client.get("/instances").json() == []


def test_floor_count_changes_only_per_floor_tasks_over_http(client):
    _create(client, context={"num_floors": 3})
    units: dict[str, int] = {}
    for item in _todo_items(client, include_not_applicable=True):
        units[item["task_id"]] = units.get(item["task_id"], 0) + 1
    assert {t: n for t, n in units.items() if n > 1} == {"C07.07": 3, "C07.08": 3, "C07.09": 3}


@pytest.mark.parametrize(
    "property_type", ["PLOT", "INDIVIDUAL_HOUSE", "VILLA", "APARTMENT", "COMMERCIAL"]
)
def test_purchase_with_each_property_type_persists_it(v3_definitions, tmp_path, property_type):
    url = _file_url(tmp_path)
    first = TestClient(create_app(_service(v3_definitions, url)))
    r = _purchase(first, context={"property_type": property_type})
    assert r.status_code == 201, r.text
    before = _statuses(first, "P1")

    second = TestClient(create_app(_service(v3_definitions, url)))
    state = second.get("/instances/P1").json()["instance_state"]
    assert state["variant_code"] == property_type
    assert state["context_json"]["property_type"] == property_type
    assert _statuses(second, "P1") == before
    assert list(before.values()).count("NOT_STARTED") > 30


def test_purchase_without_a_property_type_is_refused_and_creates_nothing(client):
    r = _purchase(client)
    body = _assert_error(r, 422, "VARIABLE_VALIDATION_ERROR")
    assert "property_type" in body["message"]
    assert client.get("/instances").json() == []


@pytest.mark.parametrize("bad", ["BUNGALOW", "plot", "", None, 3])
def test_purchase_with_an_unsupported_property_type_is_refused(client, bad):
    r = _purchase(client, context={"property_type": bad})
    assert r.status_code == 422, r.text
    assert client.get("/instances").json() == []


def test_workflow_list_says_what_a_purchase_case_needs(client):
    workflows = {w["workflow_id"]: w for w in client.get("/workflows").json()}
    purchase = workflows["WF_TN_PURCHASE"]
    types = ["PLOT", "INDIVIDUAL_HOUSE", "VILLA", "APARTMENT", "COMMERCIAL"]
    assert purchase["variants"] == types
    assert purchase["required_context"] == [
        {"variable_name": "property_type", "data_type": "ENUM", "allowed_values": types}
    ]
    # construction needs nothing from the customer: its route is chosen by the service
    assert workflows["WF_TN_NEWRES"]["required_context"] == []
    assert workflows["WF_TN_NEWRES"]["task_count"] == 97


# ====================================================================== database errors
def test_database_failure_is_a_safe_500_not_a_conflict(client, service):
    _create(client)
    with service.repo.engine.begin() as conn:
        conn.execute(text("DROP TABLE status_history"))

    for response in (
        client.post("/instances/I1/actions", json={"action": "START", "task_id": "C01.01"}),
        client.get("/instances/I1/history"),
    ):
        body = _assert_error(response, 500, "DATABASE_ERROR")
        assert body["details"] == {}
        for leaked in ("status_history", "SELECT", "INSERT", "sqlite", "no such table", "[SQL"):
            assert leaked not in response.text
    # nothing was half-saved: the task is still as it was
    assert _statuses(client, "I1")["C01.01"] == "NOT_STARTED"


def test_database_lock_is_a_retryable_409(v3_definitions, tmp_path):
    import sqlite3

    path = tmp_path / "wf.db"
    engine = make_engine("sqlite:///" + path.as_posix(), connect_args={"timeout": 0.2})
    service = WorkflowService(v3_definitions, WorkflowRepository(engine), CLOCK)
    client = TestClient(create_app(service), raise_server_exceptions=False)
    _create(client)

    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")  # another writer holds the database
    try:
        action = client.post(
            "/instances/I1/actions", json={"action": "START", "task_id": "C01.01"}
        )
        expense = client.post(
            "/instances/I1/expenses", json={"task_id": "C01.01", "amount": "5.00"}
        )
    finally:
        other.execute("ROLLBACK")
        other.close()
    # DATABASE_BUSY is Developer 2's code for a lock (a kind of conflict: still 409)
    _assert_error(action, 409, "DATABASE_BUSY")
    _assert_error(expense, 409, "DATABASE_BUSY")
    assert "locked" not in action.text and "locked" not in expense.text

    # once the other writer is gone the same requests go through
    again = client.post("/instances/I1/actions", json={"action": "START", "task_id": "C01.01"})
    assert again.status_code == 200, again.text
    assert client.get("/instances/I1/dashboard").json()["total_spent"] == "0.00"
