"""SQLAlchemy 2.0 tables for runtime state.

Columns follow the v3 workbook runtime sheets (``workflow_instances``, ``task_instances``,
``status_history``) plus the contract-only fields (``total_budget``, ``estimated_cost``,
``actual_spent``) and an ``expenses`` ledger matching :class:`ExpenseEntry`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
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


Money = Numeric(18, 2, asdecimal=True)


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

    expense_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey("workflow_instances.instance_id", ondelete="CASCADE"), index=True
    )
    task_id: Mapped[str] = mapped_column(String(64))
    #: the task instance the money was spent on (``floor_2`` ...); ``None`` for a single
    #: task and for rows written before this column existed (shown on the first instance)
    instance_key: Mapped[str | None] = mapped_column(String(64))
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
    """One role's approval to waive a task instance's hard stop / WITH_WAIVER skip.

    ``instance_key`` is stored as ``""`` for a task without repeats, so that the unique
    constraint also holds on databases where NULLs never collide.
    """

    __tablename__ = "waiver_approvals"
    __table_args__ = (
        UniqueConstraint(
            "instance_id", "task_id", "instance_key", "role_id", name="uq_waiver_approval"
        ),
    )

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
