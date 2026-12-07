"""SQLAlchemy 2.0 tables for runtime state.

Columns follow the v3 workbook runtime sheets (``workflow_instances``, ``task_instances``,
``status_history``) plus the contract-only fields (``total_budget``, ``estimated_cost``,
``actual_spent``) and an ``expenses`` ledger matching :class:`ExpenseEntry`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import DateTime, TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """Stores aware datetimes as naive UTC; returns aware UTC (SQLite drops tzinfo)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


_CENT = Decimal("0.01")


class MoneyType(TypeDecorator[Decimal]):
    """Money, exact to 2 decimal places on every database.

    SQLite has no decimal type: a ``NUMERIC`` column stores a float, which silently rounds
    amounts above 15 significant digits. On SQLite the amount is therefore written as
    text; other databases keep ``NUMERIC(18, 2)``. A database created before this type
    existed still has the old float column; its values read back through ``str`` so that
    every amount the API accepts (see ``API_MONEY_MAX``) is returned unchanged.
    """

    impl = Numeric(18, 2, asdecimal=True)
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "sqlite":
            return dialect.type_descriptor(String(32))
        return dialect.type_descriptor(Numeric(18, 2, asdecimal=True))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        amount = Decimal(str(value)).quantize(_CENT)
        return format(amount, "f") if dialect.name == "sqlite" else amount

    def process_result_value(self, value: Any, dialect: Any) -> Decimal | None:
        if value is None:
            return None
        amount = Decimal(str(value))
        try:
            return amount.quantize(_CENT)
        except InvalidOperation:  # beyond Decimal precision: the contract rejects it on read
            return amount


Money = MoneyType()


class Base(DeclarativeBase):
    pass


class WorkflowInstanceRow(Base):
    __tablename__ = "workflow_instances"

    instance_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), index=True)
    workflow_version: Mapped[str] = mapped_column(String(32))
    customer_id: Mapped[str] = mapped_column(String(128), index=True)
    current_status: Mapped[str] = mapped_column(String(32))
    variant_code: Mapped[str | None] = mapped_column(String(64))
    context_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    total_budget: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    #: optimistic-lock counter, bumped on every save
    row_version: Mapped[int] = mapped_column(Integer, default=1)


class TaskInstanceRow(Base):
    __tablename__ = "task_instances"

    task_instance_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_instances.instance_id", ondelete="CASCADE"), index=True
    )
    workflow_id: Mapped[str] = mapped_column(String(64))
    workflow_version: Mapped[str] = mapped_column(String(32))
    task_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    status_reason: Mapped[str | None] = mapped_column(Text)
    assigned_role_id: Mapped[str | None] = mapped_column(String(64))
    assigned_user_id: Mapped[str | None] = mapped_column(String(128))
    instance_key: Mapped[str | None] = mapped_column(String(64))
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    estimated_cost: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    actual_spent: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    due_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    #: position in the state machine's task_states tuple (preserves engine ordering)
    seq: Mapped[int] = mapped_column(Integer, default=0)


class StatusHistoryRow(Base):
    __tablename__ = "status_history"
    __table_args__ = (Index("ix_status_history_instance_seq", "instance_id", "seq"),)

    history_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_instances.instance_id", ondelete="CASCADE")
    )
    task_instance_id: Mapped[str | None] = mapped_column(String(256))
    task_id: Mapped[str | None] = mapped_column(String(64))
    old_status: Mapped[str | None] = mapped_column(String(32))
    new_status: Mapped[str | None] = mapped_column(String(32))
    status_reason: Mapped[str | None] = mapped_column(Text)
    changed_at: Mapped[datetime] = mapped_column(UtcDateTime)
    changed_by_user_id: Mapped[str | None] = mapped_column(String(128))
    changed_by_role_id: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)
    seq: Mapped[int] = mapped_column(Integer, default=0)


class ExpenseRow(Base):
    __tablename__ = "expenses"
    __table_args__ = (
        # one row per client retry key; rows without a key (NULL) are never deduplicated
        Index("ux_expenses_idempotency", "instance_id", "idempotency_key", unique=True),
    )

    expense_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_instances.instance_id", ondelete="CASCADE"), index=True
    )
    task_id: Mapped[str] = mapped_column(String(64))
    #: unit of a repeated task (``floor_2``); NULL for a non-repeated task or a legacy row
    instance_key: Mapped[str | None] = mapped_column(String(64))
    #: client-supplied retry key, unique within the instance
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    amount: Mapped[Decimal] = mapped_column(Money)
    category: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)
    recorded_at: Mapped[datetime] = mapped_column(UtcDateTime)


class ExternalActionRow(Base):
    """Outbox for :class:`ExternalAction` (``TransitionResult.external_actions``): outcomes
    the core asks the API layer to carry out (escalations, payment milestones, follow-up
    instances). Written in the same transaction as the state change that produced them."""

    __tablename__ = "external_actions"
    __table_args__ = (Index("ix_external_actions_instance_status", "instance_id", "status"),)

    external_action_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_instances.instance_id", ondelete="CASCADE")
    )
    action_code: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[str | None] = mapped_column(String(64))
    instance_key: Mapped[str | None] = mapped_column(String(64))
    target_task_id: Mapped[str | None] = mapped_column(String(64))
    rule_id: Mapped[str | None] = mapped_column(String(128))
    role_id: Mapped[str | None] = mapped_column(String(64))
    value: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    #: PENDING until the caller reports it carried the action out, then DONE
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    completed_by_user_id: Mapped[str | None] = mapped_column(String(128))


class WaiverApprovalRow(Base):
    """History of waiver approvals: one role's approval to waive one task instance.

    A record, not a standing permission. Each row keeps the task version and the waiver
    requirement it was given under and is ``ACTIVE`` only until it is used
    (``CONSUMED``) or stops matching the task (``INVALIDATED``); rows are never deleted.
    Nothing writes this table over HTTP: recording an approval needs an authenticated
    identity, which the service does not have yet (see ``api/waiver_history.py``).

    ``instance_key`` is ``""`` for a task without repeats. The table name and the first
    eight columns are Developer 2's (commit 0ce4de4); the last five were added so that a
    stored approval cannot be reused. A row without them (written by that commit's
    unauthenticated endpoint) has ``status`` NULL and never counts.
    """

    __tablename__ = "waiver_approvals"
    __table_args__ = (Index("ix_waiver_approvals_target", "instance_id", "task_id"),)

    waiver_approval_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_instances.instance_id", ondelete="CASCADE"), index=True
    )
    task_id: Mapped[str] = mapped_column(String(64))
    instance_key: Mapped[str] = mapped_column(String(64), default="")
    role_id: Mapped[str] = mapped_column(String(64))
    approved_by_user_id: Mapped[str | None] = mapped_column(String(128))
    note: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime] = mapped_column(UtcDateTime)
    #: ``TaskInstanceState.version_no`` when approved; a reopened / retried task has a new one
    task_version_no: Mapped[int | None] = mapped_column(Integer)
    #: ``WorkflowDefinition.waiver_requirement`` when approved
    requirement: Mapped[str | None] = mapped_column(Text)
    #: ACTIVE, CONSUMED or INVALIDATED
    status: Mapped[str | None] = mapped_column(String(16))
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    closed_reason: Mapped[str | None] = mapped_column(String(64))
