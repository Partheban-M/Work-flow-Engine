"""Regression tests for the backend remediation: persistence layer."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, inspect, text
from workflow_engine.core import ExpenseEntry, FixedClock, initialize_workflow
from workflow_engine.db import (
    ConcurrencyError,
    InstanceAlreadyExistsError,
    PersistenceError,
    StoredDataError,
    WorkflowRepository,
    make_engine,
)

pytestmark = pytest.mark.db

T0 = datetime(2026, 12, 7, tzinfo=UTC)


@pytest.fixture
def newres(v3_definitions):
    return v3_definitions[("WF_TN_NEWRES", "1.1.0")]


def _init(newres, instance_id="I1", **kw):
    return initialize_workflow(
        newres, instance_id=instance_id, customer_id="C1", context={}, clock=FixedClock(T0), **kw
    )


def _expense(expense_id="E1", amount="10.00", **kw):
    return ExpenseEntry(
        expense_id=expense_id,
        instance_id="I1",
        task_id="C01.01",
        amount=amount,
        recorded_at=T0,
        **kw,
    )


def _url(tmp_path, name="wf.db"):
    return "sqlite:///" + (tmp_path / name).as_posix()


# ------------------------------------------------------------------ C3: exact money
@pytest.mark.parametrize(
    "amount", ["0.01", "0.10", "0.29", "1234567.89", "9999999999999.99", "9999999999999999.99"]
)
def test_money_is_stored_exactly_on_sqlite(tmp_path, newres, amount):
    url = _url(tmp_path)
    repo = WorkflowRepository(make_engine(url))
    repo.save_transition(_init(newres, total_budget=amount))
    repo.add_expense(_expense(amount=amount))

    reopened = WorkflowRepository(make_engine(url))  # a new process on the same file
    inst, tasks, _ = reopened.load("I1")
    assert inst.total_budget == Decimal(amount)
    assert reopened.expenses("I1")[0].amount == Decimal(amount)
    assert all(t.estimated_cost == Decimal("0") for t in tasks)


def test_money_columns_are_text_on_a_new_sqlite_database(tmp_path):
    engine = make_engine(_url(tmp_path))
    types = {c["name"]: str(c["type"]) for c in inspect(engine).get_columns("expenses")}
    assert types["amount"].startswith("VARCHAR")


def test_unreadable_row_is_reported_without_its_contents_and_skipped_in_the_list(newres):
    repo = WorkflowRepository(make_engine())
    repo.save_transition(_init(newres, "GOOD"))
    repo.save_transition(_init(newres, "BAD"))
    with repo.engine.begin() as conn:
        conn.execute(
            text("UPDATE workflow_instances SET total_budget = '1e30' WHERE instance_id = 'BAD'")
        )
    assert [i.instance_id for i in repo.list_instances()] == ["GOOD"]
    with pytest.raises(StoredDataError) as err:
        repo.load("BAD")
    assert "BAD" in str(err.value) and "total_budget" in str(err.value)
    assert "1e30" not in str(err.value).lower()
    assert repo.load("GOOD")[0].instance_id == "GOOD"


# ------------------------------------------------------------------ older databases
_OLD_EXPENSES = """
CREATE TABLE expenses (
    expense_id VARCHAR(128) NOT NULL PRIMARY KEY,
    instance_id VARCHAR(128) NOT NULL REFERENCES workflow_instances (instance_id) ON DELETE CASCADE,
    task_id VARCHAR(64) NOT NULL,
    amount NUMERIC(18, 2) NOT NULL,
    category VARCHAR(64),
    description TEXT,
    recorded_at DATETIME NOT NULL
)
"""


def test_database_from_an_older_build_is_upgraded_in_place(tmp_path, newres):
    url = _url(tmp_path)
    old = create_engine(url)
    with old.begin() as conn:  # the expenses table as the previous build created it
        conn.execute(
            text(
                "CREATE TABLE workflow_instances (instance_id VARCHAR(128) NOT NULL PRIMARY KEY, "
                "workflow_id VARCHAR(64), workflow_version VARCHAR(32), customer_id VARCHAR(128), "
                "current_status VARCHAR(32), variant_code VARCHAR(64), context_json JSON, "
                "total_budget NUMERIC(18, 2), created_at DATETIME, updated_at DATETIME, "
                "completed_at DATETIME, row_version INTEGER)"
            )
        )
        conn.execute(text(_OLD_EXPENSES))
        conn.execute(
            text(
                "INSERT INTO workflow_instances VALUES ('OLD', 'WF_TN_NEWRES', '1.1.0', 'C0', "
                "'ACTIVE', 'ROUTE_A', '{}', 2500000.5, '2026-12-01 00:00:00', "
                "'2026-12-01 00:00:00', NULL, 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO expenses VALUES ('E-OLD', 'OLD', 'C01.01', 1234.5, NULL, NULL, "
                "'2026-12-01 00:00:00')"
            )
        )
    old.dispose()

    repo = WorkflowRepository(make_engine(url))
    columns = {c["name"] for c in inspect(repo.engine).get_columns("expenses")}
    assert {"instance_key", "idempotency_key"} <= columns
    # what was stored before is still read, exactly
    assert repo.list_instances()[0].total_budget == Decimal("2500000.50")
    legacy = repo.expenses("OLD")[0]
    assert (legacy.amount, legacy.instance_key, legacy.idempotency_key) == (
        Decimal("1234.50"),
        None,
        None,
    )
    # and the new features work on it
    repo.save_transition(_init(newres, total_budget="999999999999.99"))
    first = repo.add_expense(_expense("E1", idempotency_key="k"))
    again = repo.add_expense(_expense("E2", idempotency_key="k"))
    assert again.expense_id == first.expense_id == "E1"
    assert repo.load("I1")[0].total_budget == Decimal("999999999999.99")
    WorkflowRepository(make_engine(url))  # starting again changes nothing


# ------------------------------------------------------------------ M7: idempotency
def test_same_key_returns_the_first_entry_and_writes_one_row(newres):
    repo = WorkflowRepository(make_engine())
    repo.save_transition(_init(newres))
    first = repo.add_expense(_expense("E1", idempotency_key="k1"))
    second = repo.add_expense(_expense("E2", idempotency_key="k1"))
    assert second == first
    assert [e.expense_id for e in repo.expenses("I1")] == ["E1"]


def test_entries_without_a_key_are_never_merged(newres):
    repo = WorkflowRepository(make_engine())
    repo.save_transition(_init(newres))
    repo.add_expense(_expense("E1"))
    repo.add_expense(_expense("E2"))
    assert len(repo.expenses("I1")) == 2


def test_unit_and_key_are_stored_with_the_expense(newres):
    repo = WorkflowRepository(make_engine())
    repo.save_transition(_init(newres))
    repo.add_expense(_expense("E1", instance_key="floor_2", idempotency_key="k"))
    stored = repo.expenses("I1")[0]
    assert (stored.instance_key, stored.idempotency_key) == ("floor_2", "k")


# ------------------------------------------------------------------ conflicts and FKs
def test_duplicate_create_is_reported_as_already_exists(newres):
    repo = WorkflowRepository(make_engine())
    repo.save_transition(_init(newres))
    with pytest.raises(InstanceAlreadyExistsError) as err:
        repo.save_transition(_init(newres))
    assert err.value.code == "INSTANCE_ALREADY_EXISTS"
    assert isinstance(err.value, ConcurrencyError)  # still a 409 for existing callers


def test_database_failure_that_is_not_a_lock_is_not_called_a_conflict(newres):
    repo = WorkflowRepository(make_engine())
    repo.save_transition(_init(newres))
    with repo.engine.begin() as conn:
        conn.execute(text("DROP TABLE status_history"))
    result = _init(newres)
    with pytest.raises(PersistenceError) as err:
        repo.save_transition(result, expected_row_version=1)
    assert not isinstance(err.value, ConcurrencyError)
    assert "status_history" not in str(err.value)  # generic message: the cause is logged


@pytest.mark.parametrize("memory", [True, False])
def test_sqlite_enforces_foreign_keys(tmp_path, memory):
    engine = make_engine("sqlite:///:memory:" if memory else _url(tmp_path))
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_expense_for_a_missing_instance_cannot_be_inserted_behind_the_repository(newres):
    from sqlalchemy.exc import IntegrityError

    repo = WorkflowRepository(make_engine())
    with pytest.raises(IntegrityError), repo.engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO expenses (expense_id, instance_id, task_id, amount, recorded_at) "
                "VALUES ('E', 'NO_SUCH', 'C01.01', '1.00', '2026-12-07 00:00:00')"
            )
        )
