"""Repository: maps core runtime contracts <-> SQLAlchemy rows.

The core is the only source of state changes; this layer persists whatever a
:class:`TransitionResult` contains and reads it back as contracts.

Database errors are classified once, here (:func:`_classify`):

* a lost race (stale ``row_version``, duplicate key from a concurrent create) or a lock /
  deadlock / serialization failure -> :class:`ConcurrencyError` (HTTP 409, safe to retry);
* anything else (missing table, connection lost, disk full, constraint bug ...) ->
  :class:`PersistenceError` (HTTP 500). It is never reported as a conflict.
"""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, create_engine, func, inspect, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from workflow_engine.core import (
    ExpenseEntry,
    ExternalAction,
    StatusHistoryEvent,
    TaskInstanceState,
    TransitionResult,
    WorkflowInstanceState,
)

from .models import (
    Base,
    ExpenseRow,
    ExternalActionRow,
    StatusHistoryRow,
    TaskInstanceRow,
    WaiverApprovalRow,
    WorkflowInstanceRow,
)

log = logging.getLogger(__name__)


class InstanceNotFoundError(LookupError):
    code = "INSTANCE_NOT_FOUND"


class ExternalActionNotFoundError(LookupError):
    code = "EXTERNAL_ACTION_NOT_FOUND"


class ConcurrencyError(RuntimeError):
    """Another request changed the same data first, or the database is busy. Retry."""

    code = "CONCURRENT_MODIFICATION"


class DatabaseBusyError(ConcurrencyError):
    """A lock wait, deadlock or serialization failure. Retry."""

    code = "DATABASE_BUSY"


class WaiverApprovalExistsError(ConcurrencyError):
    """The role already approved this waiver."""

    code = "WAIVER_APPROVAL_EXISTS"


class PersistenceError(RuntimeError):
    """An unexpected database failure. Not a conflict: retrying will usually not help."""

    code = "DATABASE_ERROR"


# SQLSTATE classes / codes and driver messages that mean "lost a race" or "busy".
_UNIQUE_SQLSTATES = frozenset({"23505"})  # unique_violation (PostgreSQL, standard)
_BUSY_SQLSTATES = frozenset({"40001", "40P01", "55P03"})  # serialization, deadlock, lock n/a
_UNIQUE_MESSAGES = ("unique constraint failed", "duplicate key", "duplicate entry")
_BUSY_MESSAGES = (
    "database is locked",
    "database table is locked",
    "deadlock",
    "lock wait timeout",
    "could not obtain lock",
    "could not serialize",
)


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = exc.orig
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def _classify(exc: SQLAlchemyError) -> Exception:
    """Map a SQLAlchemy error to ConcurrencyError / DatabaseBusyError / PersistenceError."""
    if isinstance(exc, DBAPIError):
        state = _sqlstate(exc)
        message = str(exc.orig).lower()
        if isinstance(exc, IntegrityError) and (
            state in _UNIQUE_SQLSTATES or any(m in message for m in _UNIQUE_MESSAGES)
        ):
            return ConcurrencyError("The record was changed by another request")
        if state in _BUSY_SQLSTATES or any(m in message for m in _BUSY_MESSAGES):
            return DatabaseBusyError("The database is busy; retry the request")
    log.error("Unexpected database error", exc_info=exc)
    return PersistenceError("A database error occurred")


def _db_errors[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Translate SQLAlchemy errors raised inside a repository method."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return fn(*args, **kwargs)
        except SQLAlchemyError as exc:
            raise _classify(exc) from exc

    return wrapper


def make_engine(url: str = "sqlite:///:memory:", **kwargs: Any) -> Engine:
    if url.startswith("sqlite") and ":memory:" in url:
        from sqlalchemy.pool import StaticPool

        kwargs.setdefault("poolclass", StaticPool)
        kwargs.setdefault("connect_args", {"check_same_thread": False})
    # context_json holds coerced variables (Decimal, date); store those as strings
    kwargs.setdefault("json_serializer", lambda value: json.dumps(value, default=str))
    engine = create_engine(url, **kwargs)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    return engine


#: columns added after the first release: table -> (column, DDL type)
_ADDED_COLUMNS = {"expenses": (("instance_key", "VARCHAR(64)"),)}


def _add_missing_columns(engine: Engine) -> None:
    """``create_all`` does not alter existing tables; add new nullable columns to them."""
    insp = inspect(engine)
    for table, columns in _ADDED_COLUMNS.items():
        if not insp.has_table(table):
            continue
        present = {c["name"] for c in insp.get_columns(table)}
        with engine.begin() as conn:
            for name, ddl in columns:
                if name not in present:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _fields(model_cls: type, contract: Any) -> dict[str, Any]:
    cols = {c.key for c in model_cls.__table__.columns}  # type: ignore[attr-defined]
    return {k: v for k, v in contract.model_dump(mode="python").items() if k in cols}


def _contract(contract_cls: type, row: Any) -> Any:
    names = contract_cls.model_fields  # type: ignore[attr-defined]
    return contract_cls.model_validate({k: getattr(row, k) for k in names if hasattr(row, k)})


@dataclass(frozen=True)
class ExternalActionRecord:
    """A stored external action: the core's :class:`ExternalAction` plus outbox state."""

    external_action_id: int
    instance_id: str
    status: str
    created_at: datetime
    completed_at: datetime | None
    completed_by_user_id: str | None
    action: ExternalAction


@dataclass(frozen=True)
class ExpenseRecord:
    """A stored expense: the core's :class:`ExpenseEntry` plus the task instance it is for."""

    entry: ExpenseEntry
    instance_key: str | None


@dataclass(frozen=True)
class WaiverApprovalRecord:
    waiver_approval_id: int
    instance_id: str
    task_id: str
    instance_key: str | None
    role_id: str
    approved_by_user_id: str | None
    note: str | None
    approved_at: datetime


def _waiver_record(row: WaiverApprovalRow) -> WaiverApprovalRecord:
    return WaiverApprovalRecord(
        waiver_approval_id=row.waiver_approval_id,
        instance_id=row.instance_id,
        task_id=row.task_id,
        instance_key=row.instance_key or None,
        role_id=row.role_id,
        approved_by_user_id=row.approved_by_user_id,
        note=row.note,
        approved_at=row.approved_at,
    )


def _external_record(row: ExternalActionRow) -> ExternalActionRecord:
    return ExternalActionRecord(
        external_action_id=row.external_action_id,
        instance_id=row.instance_id,
        status=row.status,
        created_at=row.created_at,
        completed_at=row.completed_at,
        completed_by_user_id=row.completed_by_user_id,
        action=_contract(ExternalAction, row),
    )


class WorkflowRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    # ------------------------------------------------------------------ writes
    @_db_errors
    def save_transition(
        self, result: TransitionResult, *, expected_row_version: int | None = None
    ) -> int:
        """Upsert the instance and its task instances, append history events and queue
        external actions, in one transaction.

        ``expected_row_version`` (from :meth:`get_row_version`) guards against a
        concurrent writer; ``None`` means create. Returns the new row version.
        Only task rows whose values changed are written.
        """
        inst = result.instance_state
        with self._sessions.begin() as s:
            row = s.get(WorkflowInstanceRow, inst.instance_id, with_for_update=True)
            if expected_row_version is None:
                if row is not None:
                    raise ConcurrencyError(f"Instance {inst.instance_id} already exists")
                row = WorkflowInstanceRow(**_fields(WorkflowInstanceRow, inst), row_version=1)
                s.add(row)
            else:
                if row is None:
                    raise InstanceNotFoundError(inst.instance_id)
                if row.row_version != expected_row_version:
                    raise ConcurrencyError(
                        f"Instance {inst.instance_id} changed "
                        f"(expected v{expected_row_version}, found v{row.row_version})"
                    )
                # the version check is part of the UPDATE itself, so it also holds on
                # databases that ignore SELECT ... FOR UPDATE (SQLite)
                changed = s.execute(
                    update(WorkflowInstanceRow)
                    .where(
                        WorkflowInstanceRow.instance_id == inst.instance_id,
                        WorkflowInstanceRow.row_version == expected_row_version,
                    )
                    .values(
                        **_fields(WorkflowInstanceRow, inst),
                        row_version=expected_row_version + 1,
                    )
                )
                if changed.rowcount != 1:
                    raise ConcurrencyError(f"Instance {inst.instance_id} changed during save")
                s.refresh(row)
            s.flush()

            self._sync_tasks(
                s, inst.instance_id, result.task_states, new=expected_row_version is None
            )

            next_seq = (
                s.scalar(
                    select(func.max(StatusHistoryRow.seq)).where(
                        StatusHistoryRow.instance_id == inst.instance_id
                    )
                )
                or 0
            )
            s.add_all(
                StatusHistoryRow(**_fields(StatusHistoryRow, e), seq=next_seq + i + 1)
                for i, e in enumerate(result.events)
            )
            s.add_all(
                ExternalActionRow(
                    **a.model_dump(mode="python"),
                    instance_id=inst.instance_id,
                    status="PENDING",
                    created_at=inst.updated_at,
                )
                for a in result.external_actions
            )
            return row.row_version

    @staticmethod
    def _sync_tasks(
        s: Session, instance_id: str, task_states: tuple[TaskInstanceState, ...], *, new: bool
    ) -> None:
        """Insert new, update changed and delete vanished task rows; leave the rest alone."""
        existing: dict[str, TaskInstanceRow] = (
            {}
            if new
            else {
                r.task_instance_id: r
                for r in s.scalars(
                    select(TaskInstanceRow).where(TaskInstanceRow.instance_id == instance_id)
                )
            }
        )
        for seq, state in enumerate(task_states):
            values = {**_fields(TaskInstanceRow, state), "seq": seq}
            row = existing.pop(state.task_instance_id, None)
            if row is None:
                s.add(TaskInstanceRow(**values))
                continue
            for key, value in values.items():
                if getattr(row, key) != value:
                    setattr(row, key, value)  # the ORM updates only rows with changes
        for gone in existing.values():
            s.delete(gone)

    @_db_errors
    def add_expense(self, expense: ExpenseEntry, *, instance_key: str | None = None) -> None:
        with self._sessions.begin() as s:
            if s.get(WorkflowInstanceRow, expense.instance_id) is None:
                raise InstanceNotFoundError(expense.instance_id)
            s.add(ExpenseRow(**_fields(ExpenseRow, expense), instance_key=instance_key))

    @_db_errors
    def add_waiver_approval(
        self,
        *,
        instance_id: str,
        task_id: str,
        instance_key: str | None,
        role_id: str,
        approved_at: datetime,
        approved_by_user_id: str | None = None,
        note: str | None = None,
    ) -> WaiverApprovalRecord:
        """Store one role's waiver approval; :class:`WaiverApprovalExistsError` if the role
        already approved this task instance."""
        try:
            with self._sessions.begin() as s:
                self._instance_row(s, instance_id)
                dup = s.scalar(
                    select(WaiverApprovalRow.waiver_approval_id).where(
                        WaiverApprovalRow.instance_id == instance_id,
                        WaiverApprovalRow.task_id == task_id,
                        WaiverApprovalRow.instance_key == (instance_key or ""),
                        WaiverApprovalRow.role_id == role_id,
                    )
                )
                if dup is not None:
                    raise WaiverApprovalExistsError(
                        f"Role {role_id} already approved the waiver of {task_id}"
                    )
                row = WaiverApprovalRow(
                    instance_id=instance_id,
                    task_id=task_id,
                    instance_key=instance_key or "",
                    role_id=role_id,
                    approved_by_user_id=approved_by_user_id,
                    note=note,
                    approved_at=approved_at,
                )
                s.add(row)
                s.flush()
                return _waiver_record(row)
        except IntegrityError as exc:  # a concurrent duplicate
            raise WaiverApprovalExistsError(
                f"Role {role_id} already approved the waiver of {task_id}"
            ) from exc

    @_db_errors
    def complete_external_action(
        self,
        instance_id: str,
        external_action_id: int,
        *,
        completed_at: datetime,
        completed_by_user_id: str | None = None,
    ) -> ExternalActionRecord:
        """Mark an external action DONE. Completing a DONE action again changes nothing."""
        with self._sessions.begin() as s:
            row = s.get(ExternalActionRow, external_action_id)
            if row is None or row.instance_id != instance_id:
                raise ExternalActionNotFoundError(
                    f"External action {external_action_id} of instance {instance_id}"
                )
            if row.status != "DONE":
                row.status = "DONE"
                row.completed_at = completed_at
                row.completed_by_user_id = completed_by_user_id
            s.flush()
            return _external_record(row)

    # ------------------------------------------------------------------ reads
    def _instance_row(self, s: Session, instance_id: str) -> WorkflowInstanceRow:
        row = s.get(WorkflowInstanceRow, instance_id)
        if row is None:
            raise InstanceNotFoundError(instance_id)
        return row

    @_db_errors
    def get_row_version(self, instance_id: str) -> int:
        with self._sessions() as s:
            return self._instance_row(s, instance_id).row_version

    @_db_errors
    def load(
        self, instance_id: str
    ) -> tuple[WorkflowInstanceState, tuple[TaskInstanceState, ...], int]:
        """Instance state, its task states (engine order) and the row version."""
        with self._sessions() as s:
            row = self._instance_row(s, instance_id)
            tasks = s.scalars(
                select(TaskInstanceRow)
                .where(TaskInstanceRow.instance_id == instance_id)
                .order_by(TaskInstanceRow.seq)
            ).all()
            return (
                _contract(WorkflowInstanceState, row),
                tuple(_contract(TaskInstanceState, t) for t in tasks),
                row.row_version,
            )

    @_db_errors
    def list_instances(self, customer_id: str | None = None) -> list[WorkflowInstanceState]:
        with self._sessions() as s:
            q = select(WorkflowInstanceRow).order_by(WorkflowInstanceRow.created_at)
            if customer_id:
                q = q.where(WorkflowInstanceRow.customer_id == customer_id)
            return [_contract(WorkflowInstanceState, r) for r in s.scalars(q)]

    @_db_errors
    def definition_keys_in_use(self) -> set[tuple[str, str]]:
        """``(workflow_id, workflow_version)`` of every stored instance."""
        with self._sessions() as s:
            rows = s.execute(
                select(
                    WorkflowInstanceRow.workflow_id, WorkflowInstanceRow.workflow_version
                ).distinct()
            )
            return {(wid, ver) for wid, ver in rows}

    @_db_errors
    def history(self, instance_id: str) -> list[StatusHistoryEvent]:
        with self._sessions() as s:
            self._instance_row(s, instance_id)
            rows = s.scalars(
                select(StatusHistoryRow)
                .where(StatusHistoryRow.instance_id == instance_id)
                .order_by(StatusHistoryRow.seq)
            )
            return [_contract(StatusHistoryEvent, r) for r in rows]

    @_db_errors
    def expenses(self, instance_id: str) -> list[ExpenseEntry]:
        with self._sessions() as s:
            rows = s.scalars(
                select(ExpenseRow)
                .where(ExpenseRow.instance_id == instance_id)
                .order_by(ExpenseRow.recorded_at)
            )
            return [_contract(ExpenseEntry, r) for r in rows]

    @_db_errors
    def expense_records(self, instance_id: str) -> list[ExpenseRecord]:
        """Expenses with the task instance (``instance_key``) each was recorded against."""
        with self._sessions() as s:
            rows = s.scalars(
                select(ExpenseRow)
                .where(ExpenseRow.instance_id == instance_id)
                .order_by(ExpenseRow.recorded_at)
            )
            return [ExpenseRecord(_contract(ExpenseEntry, r), r.instance_key) for r in rows]

    @_db_errors
    def waiver_approvals(
        self,
        instance_id: str,
        task_id: str | None = None,
        instance_key: str | None = None,
    ) -> list[WaiverApprovalRecord]:
        """Stored waiver approvals; with ``task_id``, only that task instance's."""
        with self._sessions() as s:
            self._instance_row(s, instance_id)
            q = (
                select(WaiverApprovalRow)
                .where(WaiverApprovalRow.instance_id == instance_id)
                .order_by(WaiverApprovalRow.waiver_approval_id)
            )
            if task_id is not None:
                q = q.where(
                    WaiverApprovalRow.task_id == task_id,
                    WaiverApprovalRow.instance_key == (instance_key or ""),
                )
            return [_waiver_record(r) for r in s.scalars(q)]

    @_db_errors
    def external_actions(
        self, instance_id: str, status: str | None = None
    ) -> list[ExternalActionRecord]:
        with self._sessions() as s:
            self._instance_row(s, instance_id)
            q = (
                select(ExternalActionRow)
                .where(ExternalActionRow.instance_id == instance_id)
                .order_by(ExternalActionRow.external_action_id)
            )
            if status:
                q = q.where(ExternalActionRow.status == status)
            return [_external_record(r) for r in s.scalars(q)]
