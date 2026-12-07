"""Repository: maps core runtime contracts <-> SQLAlchemy rows.

The core is the only source of state changes; this layer persists whatever a
:class:`TransitionResult` contains and reads it back as contracts.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, delete, event, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from workflow_engine.core import (
    ExpenseEntry,
    StatusHistoryEvent,
    TaskInstanceState,
    TransitionResult,
    WorkflowInstanceState,
)

from .models import Base, ExpenseRow, StatusHistoryRow, TaskInstanceRow, WorkflowInstanceRow


class InstanceNotFoundError(LookupError):
    code = "INSTANCE_NOT_FOUND"


class ConcurrencyError(RuntimeError):
    code = "CONCURRENT_MODIFICATION"


class InstanceAlreadyExistsError(ConcurrencyError):
    """A create was sent for an ``instance_id`` that is already stored."""

    code = "INSTANCE_ALREADY_EXISTS"


class StoredDataError(RuntimeError):
    """A stored row no longer fits its contract (for example a legacy money value that
    lost precision). The message names the row, never its contents."""

    code = "STORED_DATA_INVALID"


log = logging.getLogger(__name__)

#: additive columns of tables that ``create_all`` may find already created by an older build
_ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "expenses": {"instance_key": "VARCHAR(64)", "idempotency_key": "VARCHAR(128)"},
}


def _upgrade_schema(engine: Engine) -> None:
    """Add the nullable columns / indexes a database from an older build is missing.

    There is no migration tool in the project; this covers only additive, nullable changes
    so that an existing database keeps working. Nothing is dropped or rewritten.
    """
    with engine.begin() as conn:
        existing = inspect(conn)
        for table_name, columns in _ADDED_COLUMNS.items():
            present = {c["name"] for c in existing.get_columns(table_name)}
            for name, ddl in columns.items():
                if name not in present:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {name} {ddl}"))
        for table in Base.metadata.sorted_tables:
            for index in table.indexes:
                index.create(conn, checkfirst=True)


def is_lock_conflict(exc: OperationalError) -> bool:
    """Whether ``exc`` is a lock / serialisation conflict that a retry can get past."""
    message = str(exc.orig).lower()
    return any(word in message for word in ("locked", "busy", "deadlock", "serializ"))


def make_engine(url: str = "sqlite:///:memory:", **kwargs: Any) -> Engine:
    if url.startswith("sqlite") and ":memory:" in url:
        from sqlalchemy.pool import StaticPool

        kwargs.setdefault("poolclass", StaticPool)
        kwargs.setdefault("connect_args", {"check_same_thread": False})
    # context_json holds coerced variables (Decimal, date); store those as strings
    kwargs.setdefault("json_serializer", lambda value: json.dumps(value, default=str))
    engine = create_engine(url, **kwargs)
    if engine.dialect.name == "sqlite":

        @event.listens_for(engine, "connect")
        def _enforce_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
            # SQLite ignores FOREIGN KEY / ON DELETE CASCADE unless asked on every connection
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    Base.metadata.create_all(engine)
    _upgrade_schema(engine)
    return engine


def _fields(model_cls: type, contract: Any) -> dict[str, Any]:
    cols = {c.key for c in model_cls.__table__.columns}  # type: ignore[attr-defined]
    return {k: v for k, v in contract.model_dump(mode="python").items() if k in cols}


def _contract(contract_cls: type, row: Any) -> Any:
    names = contract_cls.model_fields  # type: ignore[attr-defined]
    try:
        return contract_cls.model_validate({k: getattr(row, k) for k in names if hasattr(row, k)})
    except ValidationError as exc:
        key = inspect(row).identity
        fields = sorted({str(e["loc"][0]) for e in exc.errors() if e["loc"]})
        raise StoredDataError(
            f"Stored {type(row).__tablename__} row {key[0] if key else '?'} is not readable "
            f"(invalid: {', '.join(fields)})"
        ) from exc


class WorkflowRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)

    # ------------------------------------------------------------------ writes
    def save_transition(
        self, result: TransitionResult, *, expected_row_version: int | None = None
    ) -> int:
        """Upsert instance + all task instances, append history events.

        ``expected_row_version`` (from :meth:`get_row_version`) guards against a
        concurrent writer; ``None`` means create. Returns the new row version.
        """
        instance_id = result.instance_state.instance_id
        try:
            return self._save_transition(result, expected_row_version)
        except IntegrityError as exc:
            if expected_row_version is None:  # two creates raced for the same id
                raise InstanceAlreadyExistsError(f"Instance {instance_id} already exists") from exc
            raise ConcurrencyError(
                f"Instance {instance_id} was changed by another request"
            ) from exc
        except OperationalError as exc:
            if not is_lock_conflict(exc):
                raise  # a real database failure (disk, schema): not a conflict to retry
            # a concurrent writer got there first (SQLite "database is locked")
            raise ConcurrencyError(
                f"Instance {instance_id} was changed by another request"
            ) from exc

    def _save_transition(self, result: TransitionResult, expected_row_version: int | None) -> int:
        inst = result.instance_state
        with self._sessions.begin() as s:
            row = s.get(WorkflowInstanceRow, inst.instance_id, with_for_update=True)
            if expected_row_version is None:
                if row is not None:
                    raise InstanceAlreadyExistsError(f"Instance {inst.instance_id} already exists")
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

            s.execute(
                delete(TaskInstanceRow).where(TaskInstanceRow.instance_id == inst.instance_id)
            )
            s.add_all(
                TaskInstanceRow(**_fields(TaskInstanceRow, t), seq=i)
                for i, t in enumerate(result.task_states)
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
            return row.row_version

    def add_expense(self, expense: ExpenseEntry) -> ExpenseEntry:
        """Store ``expense`` and return the stored entry.

        With an ``idempotency_key`` the entry already stored under that key (for the same
        instance) is returned instead of writing a second row; the caller compares it
        with what was asked. This also holds when two requests race: the unique index
        refuses the second insert, and the first one's row is returned.
        """
        key = expense.idempotency_key
        try:
            with self._sessions.begin() as s:
                if s.get(WorkflowInstanceRow, expense.instance_id) is None:
                    raise InstanceNotFoundError(expense.instance_id)
                if key is not None:
                    existing = self._expense_by_key(s, expense.instance_id, key)
                    if existing is not None:
                        return existing
                s.add(ExpenseRow(**_fields(ExpenseRow, expense)))
        except IntegrityError:
            if key is None:
                raise
            with self._sessions() as s:
                existing = self._expense_by_key(s, expense.instance_id, key)
            if existing is None:
                raise
            return existing
        return expense

    @staticmethod
    def _expense_by_key(s: Session, instance_id: str, key: str) -> ExpenseEntry | None:
        row = s.scalar(
            select(ExpenseRow).where(
                ExpenseRow.instance_id == instance_id, ExpenseRow.idempotency_key == key
            )
        )
        return None if row is None else _contract(ExpenseEntry, row)

    # ------------------------------------------------------------------ reads
    def _instance_row(self, s: Session, instance_id: str) -> WorkflowInstanceRow:
        row = s.get(WorkflowInstanceRow, instance_id)
        if row is None:
            raise InstanceNotFoundError(instance_id)
        return row

    def get_row_version(self, instance_id: str) -> int:
        with self._sessions() as s:
            return self._instance_row(s, instance_id).row_version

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

    def list_instances(self, customer_id: str | None = None) -> list[WorkflowInstanceState]:
        with self._sessions() as s:
            q = select(WorkflowInstanceRow).order_by(WorkflowInstanceRow.created_at)
            if customer_id:
                q = q.where(WorkflowInstanceRow.customer_id == customer_id)
            out: list[WorkflowInstanceState] = []
            for row in s.scalars(q):
                try:
                    out.append(_contract(WorkflowInstanceState, row))
                except StoredDataError as exc:
                    # one unreadable row must not take the whole list down for everyone
                    log.error("Skipping unreadable instance in list: %s", exc)
            return out

    def history(self, instance_id: str) -> list[StatusHistoryEvent]:
        with self._sessions() as s:
            self._instance_row(s, instance_id)
            rows = s.scalars(
                select(StatusHistoryRow)
                .where(StatusHistoryRow.instance_id == instance_id)
                .order_by(StatusHistoryRow.seq)
            )
            return [_contract(StatusHistoryEvent, r) for r in rows]

    def expenses(self, instance_id: str) -> list[ExpenseEntry]:
        with self._sessions() as s:
            rows = s.scalars(
                select(ExpenseRow)
                .where(ExpenseRow.instance_id == instance_id)
                .order_by(ExpenseRow.recorded_at)
            )
            return [_contract(ExpenseEntry, r) for r in rows]
