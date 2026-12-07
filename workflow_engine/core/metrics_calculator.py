"""Dashboard metrics: overall / phase completion %, elapsed / remaining / SLA days, and
budget vs. spent vs. remaining balance.

Pure and deterministic: ``definition + instance state + task states (+ expense ledger)``
in, a frozen :class:`DashboardMetrics` out. No I/O; "now" comes only from the injected
:class:`Clock`. All money and day arithmetic is :class:`decimal.Decimal`.

Conventions
-----------
* **Applicable** = every task instance whose status is not ``NOT_APPLICABLE`` or
  ``CANCELLED``. Inapplicable tasks (excluded by variant/rule, dormant remediation handlers)
  and tasks cancelled when the case was closed never enter a denominator.
* **Closed** (the completion numerator) = ``COMPLETED`` or ``WAIVED``.
* ``NOT_STARTED`` is split into **ready** / **locked** using the ``status_reason`` the state
  machine maintains (``"LOCKED"`` -> locked, anything else -> ready).
* A task's duration is ``estimated_duration_days``, falling back to ``sla_days``, then 0.
  Repeated instances (e.g. per-floor) each count in full.
* ``remaining_days`` is the serial sum of the durations of applicable, not-yet-closed
  tasks (in-progress tasks count in full) - a conservative estimate, not a critical path.
* A phase / case with no applicable tasks is reported as 100 % complete (nothing left).
* A **cancelled case** is not "complete": tasks cancelled with the case count as not done,
  so its percentages show how far the journey got before it was cancelled.
  ``DashboardMetrics.instance_status`` carries the case status for the UI.
* Money spent is real money: ledger entries (or ``actual_spent``) of NOT_APPLICABLE tasks
  still count towards ``total_spent`` and the phase's ``actual_spent``.
* Task identifiers in the SLA lists are ``task_id`` for single tasks and
  ``task_id:instance_key`` for repeated ones (e.g. ``C07.09:floor_2``).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from ._sorting import natural_key
from .clock import Clock, ensure_utc
from .contracts import (
    DashboardMetrics,
    ExpenseEntry,
    InstanceStatus,
    PhaseMetrics,
    TaskInstanceState,
    TaskSpec,
    TaskStatus,
    WorkflowDefinition,
    WorkflowInstanceState,
)
from .errors import TaskNotFoundError, WorkflowDefinitionError, WorkflowEngineError

__all__ = [
    "CLOSED_STATUSES",
    "EXCLUDED_STATUSES",
    "ACTIVE_STATUSES",
    "DEFAULT_AT_RISK_WINDOW",
    "calculate_dashboard_metrics",
    "task_duration_days",
    "percent",
]

#: Statuses kept out of every denominator (completion %, estimated days / cost).
EXCLUDED_STATUSES: Final = frozenset({TaskStatus.NOT_APPLICABLE, TaskStatus.CANCELLED})
#: Statuses that count as "done" in the completion %.
CLOSED_STATUSES: Final = frozenset({TaskStatus.COMPLETED, TaskStatus.WAIVED})
#: Statuses whose ``due_at`` is checked for SLA breach / risk.
ACTIVE_STATUSES: Final = frozenset(
    {
        TaskStatus.IN_PROGRESS,
        TaskStatus.PENDING_APPROVAL,
        TaskStatus.REMEDIATING,
        TaskStatus.BLOCKED,
    }
)
#: An active task due within this window (and not yet overdue) is "at risk".
DEFAULT_AT_RISK_WINDOW: Final = timedelta(hours=24)

_LOCKED_REASON: Final = "LOCKED"
_TWO_DP: Final = Decimal("0.01")
_ZERO: Final = Decimal("0")
_HUNDRED: Final = Decimal("100")
_SECONDS_PER_DAY: Final = Decimal(86400)
_TERMINAL_CASE: Final = frozenset({InstanceStatus.COMPLETED, InstanceStatus.CANCELLED})


# ======================================================================================
# Small pure helpers
# ======================================================================================


def _q(value: Decimal) -> Decimal:
    """Round to 2 dp, half-up (money / days / percent)."""
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def percent(part: int | Decimal, whole: int | Decimal) -> Decimal:
    """``part / whole * 100`` rounded half-up to 2 dp. ``whole == 0`` -> ``100.00``
    (nothing applicable means nothing left to do)."""
    if whole == 0:
        return _q(_HUNDRED)
    return _q(Decimal(part) * _HUNDRED / Decimal(whole))


def task_duration_days(spec: TaskSpec) -> Decimal:
    """Planned duration: ``estimated_duration_days`` -> ``sla_days`` -> 0."""
    if spec.estimated_duration_days is not None:
        return spec.estimated_duration_days
    if spec.sla_days is not None:
        return spec.sla_days
    return _ZERO


def _days_between(start: datetime, end: datetime) -> Decimal:
    """Exact (non-negative) number of days from ``start`` to ``end``, 2 dp."""
    delta = end - start
    if delta <= timedelta(0):
        return _ZERO.quantize(_TWO_DP)
    seconds = (
        Decimal(delta.days) * _SECONDS_PER_DAY
        + Decimal(delta.seconds)
        + (Decimal(delta.microseconds) / Decimal(1_000_000))
    )
    return _q(seconds / _SECONDS_PER_DAY)


def _days_to_timedelta(days: Decimal) -> timedelta:
    """Whole-second timedelta for a Decimal number of days (no float rounding drift)."""
    seconds = (days * _SECONDS_PER_DAY).to_integral_value(rounding=ROUND_HALF_UP)
    return timedelta(seconds=int(seconds))


def _label(state: TaskInstanceState) -> str:
    return state.task_id if state.instance_key is None else f"{state.task_id}:{state.instance_key}"


# ======================================================================================
# Input validation & ordering
# ======================================================================================


@dataclass(frozen=True, slots=True)
class _Row:
    """One task instance joined with its spec."""

    state: TaskInstanceState
    spec: TaskSpec
    order: tuple

    @property
    def applicable(self) -> bool:
        return self.state.status not in EXCLUDED_STATUSES

    @property
    def closed(self) -> bool:
        return self.state.status in CLOSED_STATUSES

    @property
    def duration(self) -> Decimal:
        return task_duration_days(self.spec)


def _validate_and_join(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Iterable[TaskInstanceState],
) -> list[_Row]:
    if definition.key != (instance_state.workflow_id, instance_state.workflow_version):
        raise WorkflowDefinitionError(
            f"Definition {definition.key} does not match instance "
            f"{instance_state.workflow_id}@{instance_state.workflow_version}"
        )
    rank = {t.task_id: i for i, t in enumerate(definition.ordered_tasks())}
    seen: set[tuple[str, str | None]] = set()
    rows: list[_Row] = []
    for state in task_states:
        if state.instance_id != instance_state.instance_id:
            raise WorkflowEngineError(
                f"Task instance {state.task_instance_id} belongs to instance "
                f"{state.instance_id}, not {instance_state.instance_id}",
                code="INSTANCE_MISMATCH",
                details={"task_id": state.task_id, "instance_id": state.instance_id},
            )
        spec = definition.get_task(state.task_id)  # TaskNotFoundError on unknown task
        key = (state.task_id, state.instance_key)
        if key in seen:
            raise WorkflowEngineError(
                f"Duplicate task instance {_label(state)} in task_states",
                code="DUPLICATE_TASK_INSTANCE",
                details={"task_id": state.task_id, "instance_key": state.instance_key},
            )
        seen.add(key)
        rows.append(_Row(state, spec, (rank[state.task_id], natural_key(state.instance_key))))
    rows.sort(key=lambda r: r.order)
    return rows


def _spent_by_task(
    instance_state: WorkflowInstanceState,
    rows: Sequence[_Row],
    expenses: Iterable[ExpenseEntry] | None,
    definition: WorkflowDefinition,
) -> dict[str, Decimal]:
    """Money actually spent per ``task_id``. Uses the ledger when it has entries,
    otherwise falls back to ``TaskInstanceState.actual_spent``."""
    ledger = list(expenses or ())
    spent: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    if ledger:
        for entry in ledger:
            if entry.instance_id != instance_state.instance_id:
                raise WorkflowEngineError(
                    f"Expense {entry.expense_id} belongs to instance {entry.instance_id}, "
                    f"not {instance_state.instance_id}",
                    code="INSTANCE_MISMATCH",
                    details={"expense_id": entry.expense_id, "instance_id": entry.instance_id},
                )
            if not definition.has_task(entry.task_id):
                raise TaskNotFoundError(entry.task_id)
            spent[entry.task_id] += entry.amount
        return dict(spent)
    for row in rows:
        spent[row.state.task_id] += row.state.actual_spent
    return dict(spent)


# ======================================================================================
# SLA
# ======================================================================================


def _sla_flags(
    rows: Sequence[_Row], now: datetime, window: timedelta, *, enabled: bool
) -> tuple[list[str], list[str]]:
    """(overdue labels, at-risk labels) for active tasks with a ``due_at``."""
    overdue: list[str] = []
    at_risk: list[str] = []
    if not enabled:
        return overdue, at_risk
    horizon = now + window
    for row in rows:
        due = row.state.due_at
        if row.state.status not in ACTIVE_STATUSES or due is None:
            continue
        if now > due:
            overdue.append(_label(row.state))
        elif due <= horizon:
            at_risk.append(_label(row.state))
    return overdue, at_risk


# ======================================================================================
# Phase metrics
# ======================================================================================


def _status_breakdown(rows: Iterable[_Row]) -> dict[str, int]:
    counts = {
        "ready_tasks": 0,
        "locked_tasks": 0,
        "in_progress_tasks": 0,
        "pending_approval_tasks": 0,
        "blocked_tasks": 0,
        "remediating_tasks": 0,
        "not_applicable_tasks": 0,
        "cancelled_tasks": 0,
    }
    field_by_status = {
        TaskStatus.IN_PROGRESS: "in_progress_tasks",
        TaskStatus.PENDING_APPROVAL: "pending_approval_tasks",
        TaskStatus.BLOCKED: "blocked_tasks",
        TaskStatus.REMEDIATING: "remediating_tasks",
        TaskStatus.NOT_APPLICABLE: "not_applicable_tasks",
        TaskStatus.CANCELLED: "cancelled_tasks",
    }
    for row in rows:
        status = row.state.status
        if status is TaskStatus.NOT_STARTED:
            locked = row.state.status_reason == _LOCKED_REASON
            counts["locked_tasks" if locked else "ready_tasks"] += 1
        elif status in field_by_status:
            counts[field_by_status[status]] += 1
    return counts


def _progress_base(rows: Sequence[_Row], applicable: Sequence[_Row], case_cancelled: bool) -> int:
    """Denominator for a progress percentage: the applicable tasks, plus (for a cancelled
    case) the tasks cancelled with it, which are unfinished work rather than "nothing
    left to do"."""
    if not case_cancelled:
        return len(applicable)
    return len(applicable) + sum(1 for r in rows if r.state.status is TaskStatus.CANCELLED)


def _phase_metrics(
    definition: WorkflowDefinition,
    rows_by_phase: dict[str, list[_Row]],
    spent_by_task: dict[str, Decimal],
    overdue: Iterable[str],
    at_risk: Iterable[str],
    *,
    case_cancelled: bool = False,
) -> tuple[PhaseMetrics, ...]:
    """One :class:`PhaseMetrics` per definition phase, ordered by ``sequence_no``."""
    overdue_set, at_risk_set = set(overdue), set(at_risk)
    phases: list[PhaseMetrics] = []
    for phase in definition.ordered_phases():
        rows = rows_by_phase.get(phase.phase_id, [])
        labels = [_label(r.state) for r in rows]
        applicable = [r for r in rows if r.applicable]
        closed = sum(1 for r in applicable if r.closed)
        progress_base = _progress_base(rows, applicable, case_cancelled)
        estimated_cost = sum((r.state.estimated_cost for r in applicable), _ZERO)
        task_ids = {r.state.task_id for r in rows} | {
            t.task_id for t in definition.tasks_in_phase(phase.phase_id)
        }
        actual_spent = sum((spent_by_task.get(tid, _ZERO) for tid in sorted(task_ids)), _ZERO)
        phases.append(
            PhaseMetrics(
                phase_id=phase.phase_id,
                phase_name=phase.phase_name,
                sequence_no=phase.sequence_no,
                total_tasks=len(rows),
                applicable_tasks=len(applicable),
                closed_tasks=closed,
                percent_complete=percent(closed, progress_base),
                **_status_breakdown(rows),
                estimated_days=_q(sum((r.duration for r in applicable), _ZERO)),
                remaining_estimated_days=_q(
                    sum((r.duration for r in applicable if not r.closed), _ZERO)
                ),
                overdue_task_ids=tuple(lb for lb in labels if lb in overdue_set),
                at_risk_task_ids=tuple(lb for lb in labels if lb in at_risk_set),
                estimated_cost=_q(estimated_cost),
                actual_spent=_q(actual_spent),
                remaining_balance=_q(estimated_cost - actual_spent),
            )
        )
    return tuple(phases)


# ======================================================================================
# Public entry point
# ======================================================================================


def calculate_dashboard_metrics(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Iterable[TaskInstanceState],
    clock: Clock,
    *,
    expenses: Iterable[ExpenseEntry] | None = None,
    at_risk_window: timedelta = DEFAULT_AT_RISK_WINDOW,
) -> DashboardMetrics:
    """Compute the case dashboard at ``clock.now()``.

    Args:
        definition: the workflow blueprint the instance runs.
        instance_state: the case (budget, created_at, status).
        task_states: every task instance of the case (as returned by the state machine).
        clock: source of "now".
        expenses: expense ledger rows. When empty / ``None`` spend falls back to
            ``TaskInstanceState.actual_spent``.
        at_risk_window: an active task due within this window (and not overdue) is at risk.

    Raises:
        WorkflowDefinitionError: definition does not match the instance.
        TaskNotFoundError: a task state or expense references an unknown task.
        WorkflowEngineError: ``INSTANCE_MISMATCH`` / ``DUPLICATE_TASK_INSTANCE``.
        ValueError: ``at_risk_window`` is negative, or the clock returns a naive datetime.
    """
    if at_risk_window < timedelta(0):
        raise ValueError("at_risk_window must be non-negative")
    now = ensure_utc(clock.now())
    rows = _validate_and_join(definition, instance_state, task_states)
    applicable = [r for r in rows if r.applicable]
    closed = sum(1 for r in applicable if r.closed)

    # ---- time ------------------------------------------------------------------------
    case_status = instance_state.current_status
    if case_status is InstanceStatus.COMPLETED:
        clock_stop = instance_state.completed_at or now
    elif case_status is InstanceStatus.CANCELLED:
        clock_stop = instance_state.updated_at
    else:
        clock_stop = now
    elapsed = _days_between(instance_state.created_at, clock_stop)
    total_days = _q(sum((r.duration for r in applicable), _ZERO))
    remaining_days = _q(sum((r.duration for r in applicable if not r.closed), _ZERO))
    if case_status is InstanceStatus.CANCELLED:
        expected_at: datetime | None = None
    elif case_status is InstanceStatus.COMPLETED:
        expected_at = clock_stop
    else:
        expected_at = now + _days_to_timedelta(remaining_days)
    overdue, at_risk = _sla_flags(
        rows, now, at_risk_window, enabled=case_status not in _TERMINAL_CASE
    )

    # ---- money -----------------------------------------------------------------------
    spent_by_task = _spent_by_task(instance_state, rows, expenses, definition)
    total_estimated_cost = _q(sum((r.state.estimated_cost for r in applicable), _ZERO))
    total_budget = (
        _q(instance_state.total_budget) if instance_state.total_budget > 0 else total_estimated_cost
    )
    total_spent = _q(sum(spent_by_task.values(), _ZERO))
    if total_budget > 0:
        utilization: Decimal | None = _q(total_spent * _HUNDRED / total_budget)
    else:
        utilization = _q(_ZERO) if total_spent == 0 else None

    # ---- phases ----------------------------------------------------------------------
    rows_by_phase: dict[str, list[_Row]] = defaultdict(list)
    for row in rows:
        rows_by_phase[row.spec.phase_id].append(row)
    case_cancelled = case_status is InstanceStatus.CANCELLED
    phases = _phase_metrics(
        definition, rows_by_phase, spent_by_task, overdue, at_risk, case_cancelled=case_cancelled
    )

    status_counter = Counter(r.state.status for r in rows)
    return DashboardMetrics(
        instance_id=instance_state.instance_id,
        as_of=now,
        instance_status=case_status,
        overall_percent_complete=percent(closed, _progress_base(rows, applicable, case_cancelled)),
        total_tasks=len(rows),
        applicable_tasks=len(applicable),
        closed_tasks=closed,
        **_status_breakdown(rows),
        status_counts=tuple((s, status_counter.get(s, 0)) for s in TaskStatus),
        phases=phases,
        total_estimated_days=total_days,
        elapsed_days=elapsed,
        remaining_days=remaining_days,
        expected_completion_at=expected_at,
        sla_breached_task_ids=tuple(overdue),
        at_risk_task_ids=tuple(at_risk),
        total_budget=total_budget,
        total_estimated_cost=total_estimated_cost,
        total_spent=total_spent,
        remaining_balance=_q(total_budget - total_spent),
        is_over_budget=total_spent > total_budget,
        budget_utilization_pct=utilization,
    )
