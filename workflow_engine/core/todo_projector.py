"""To-Do list projector: groups a case's task instances into the five customer-facing
buckets (actionable now / in progress / blocked or remediating / upcoming-locked /
completed or closed) and enriches each into a :class:`TodoItem` card.

Pure and deterministic: ``definition + instance state + task states`` in, a frozen
:class:`TodoList` out. No I/O; "now" comes only from the injected :class:`Clock`.

Bucket rules
------------
==========================  ==========================================================
``ACTIONABLE_NOW``          ``NOT_STARTED`` with ``status_reason == "READY"``
``IN_PROGRESS``             ``IN_PROGRESS`` / ``PENDING_APPROVAL``
``BLOCKED_OR_REMEDIATING``  ``BLOCKED`` / ``REMEDIATING``
``UPCOMING_LOCKED``         ``NOT_STARTED`` with any other ``status_reason``
``COMPLETED_OR_CLOSED``     ``COMPLETED`` / ``WAIVED`` / ``CANCELLED`` (+ ``NOT_APPLICABLE``
                            only when ``include_not_applicable=True``)
==========================  ==========================================================

Cards
-----
* ``allowed_actions`` and ``blocking_task_ids`` are delegated to the state machine
  (:func:`state_machine.allowed_actions`, :func:`state_machine.get_blocking_task_ids`) so
  the To-Do never offers an action :func:`apply_action` would reject, and never disagrees
  with the engine about what is blocking a task (dependency groups, conditional edges,
  floor chaining, blocking hard stops).
* ``is_overdue`` / ``days_remaining`` are computed only for non-terminal tasks with a
  ``due_at``; ``days_remaining`` is negative once overdue.
* ``assigned_role_id`` falls back to the task's primary role (then its first role) from
  ``task_roles`` when the instance has none assigned.
* Items are ordered by (phase sequence, task sequence, task_id, natural instance_key) so
  ``floor_2`` sorts before ``floor_10``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from ._sorting import natural_key
from .clock import Clock, ensure_utc
from .contracts import (
    TERMINAL_TASK_STATUSES,
    ChecklistItem,
    RequiredDocument,
    TaskInstanceState,
    TaskSpec,
    TaskStatus,
    TodoGroup,
    TodoItem,
    TodoList,
    WorkflowDefinition,
    WorkflowInstanceState,
)
from .errors import WorkflowDefinitionError, WorkflowEngineError
from .state_machine import READY, allowed_actions, get_blocking_task_ids

__all__ = [
    "classify_task",
    "project_todo_item",
    "project_todo_list",
]

_GROUP_BY_STATUS: Final = {
    TaskStatus.IN_PROGRESS: TodoGroup.IN_PROGRESS,
    TaskStatus.PENDING_APPROVAL: TodoGroup.IN_PROGRESS,
    TaskStatus.BLOCKED: TodoGroup.BLOCKED_OR_REMEDIATING,
    TaskStatus.REMEDIATING: TodoGroup.BLOCKED_OR_REMEDIATING,
    TaskStatus.COMPLETED: TodoGroup.COMPLETED_OR_CLOSED,
    TaskStatus.WAIVED: TodoGroup.COMPLETED_OR_CLOSED,
    TaskStatus.NOT_APPLICABLE: TodoGroup.COMPLETED_OR_CLOSED,
    TaskStatus.CANCELLED: TodoGroup.COMPLETED_OR_CLOSED,
}
_TWO_DP: Final = Decimal("0.01")
_SECONDS_PER_DAY: Final = Decimal(86400)


# ======================================================================================
# Helpers
# ======================================================================================


def classify_task(state: TaskInstanceState) -> TodoGroup:
    """The :class:`TodoGroup` bucket for one task instance (``NOT_APPLICABLE`` maps to
    ``COMPLETED_OR_CLOSED``; whether it is shown is the caller's choice)."""
    if state.status is TaskStatus.NOT_STARTED:
        return (
            TodoGroup.ACTIONABLE_NOW if state.status_reason == READY else TodoGroup.UPCOMING_LOCKED
        )
    return _GROUP_BY_STATUS[state.status]


def _days_until(now: datetime, due: datetime) -> Decimal:
    """Signed days from ``now`` to ``due`` (negative when overdue), 2 dp half-up."""
    delta = due - now
    seconds = (
        Decimal(delta.days) * _SECONDS_PER_DAY
        + Decimal(delta.seconds)
        + (Decimal(delta.microseconds) / Decimal(1_000_000))
    )
    return (seconds / _SECONDS_PER_DAY).quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _default_role(definition: WorkflowDefinition, spec: TaskSpec) -> str | None:
    roles = definition.roles_for(spec.task_id)
    primary = next((r.role_id for r in roles if r.is_primary), None)
    return primary or (roles[0].role_id if roles else None)


def _validate(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Sequence[TaskInstanceState],
) -> None:
    if definition.key != (instance_state.workflow_id, instance_state.workflow_version):
        raise WorkflowDefinitionError(
            f"Definition {definition.key} does not match instance "
            f"{instance_state.workflow_id}@{instance_state.workflow_version}"
        )
    seen: set[tuple[str, str | None]] = set()
    for state in task_states:
        if state.instance_id != instance_state.instance_id:
            raise WorkflowEngineError(
                f"Task instance {state.task_instance_id} belongs to instance "
                f"{state.instance_id}, not {instance_state.instance_id}",
                code="INSTANCE_MISMATCH",
                details={"task_id": state.task_id, "instance_id": state.instance_id},
            )
        definition.get_task(state.task_id)  # TaskNotFoundError on unknown task
        key = (state.task_id, state.instance_key)
        if key in seen:
            raise WorkflowEngineError(
                f"Duplicate task instance {state.task_id}"
                f"{'' if state.instance_key is None else ':' + state.instance_key} in task_states",
                code="DUPLICATE_TASK_INSTANCE",
                details={"task_id": state.task_id, "instance_key": state.instance_key},
            )
        seen.add(key)


# ======================================================================================
# Card projection
# ======================================================================================


def project_todo_item(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Sequence[TaskInstanceState],
    state: TaskInstanceState,
    now: datetime,
) -> TodoItem:
    """Build the :class:`TodoItem` card for ``state`` (one of ``task_states``) at ``now``.

    ``task_states`` is the full set of the case's task instances; it is needed to work out
    what is blocking a locked task.
    """
    now = ensure_utc(now)
    spec = definition.get_task(state.task_id)
    phase = definition.get_phase(spec.phase_id)
    group = classify_task(state)

    blocking: tuple[str, ...] = ()
    if group is TodoGroup.UPCOMING_LOCKED:
        blocking = get_blocking_task_ids(
            definition, instance_state, task_states, state.task_id, state.instance_key
        )

    is_overdue = False
    days_remaining: Decimal | None = None
    if state.due_at is not None and state.status not in TERMINAL_TASK_STATUSES:
        is_overdue = now > state.due_at
        days_remaining = _days_until(now, state.due_at)

    return TodoItem(
        task_instance_id=state.task_instance_id,
        task_id=state.task_id,
        task_name=spec.task_name,
        instance_key=state.instance_key,
        phase_id=phase.phase_id,
        phase_name=phase.phase_name,
        phase_sequence_no=phase.sequence_no,
        sequence_no=spec.sequence_no,
        group=group,
        status=state.status,
        status_reason=state.status_reason,
        mandatory_status=spec.mandatory_status,
        approval_required=spec.approval_required,
        is_hard_stop=spec.is_hard_stop or bool(definition.hard_stops_for(spec.task_id)),
        assigned_role_id=state.assigned_role_id or _default_role(definition, spec),
        assigned_user_id=state.assigned_user_id,
        role_ids=tuple(dict.fromkeys(r.role_id for r in definition.roles_for(spec.task_id))),
        due_at=state.due_at,
        is_overdue=is_overdue,
        days_remaining=days_remaining,
        blocking_task_ids=blocking,
        allowed_actions=allowed_actions(definition, instance_state, state, task_states),
        checklist_items=tuple(
            ChecklistItem(
                checklist_item_id=c.checklist_item_id,
                item_text=c.item_text,
                step_no=c.step_no,
                is_mandatory=c.is_mandatory,
            )
            for c in definition.checklist_for(spec.task_id)  # ordered by step_no
        ),
        required_documents=tuple(
            RequiredDocument(
                document_id=d.document_id,
                document_name=d.document_name,
                document_type=d.document_type,
                doc_seq=d.doc_seq,
                is_mandatory=d.is_mandatory,
                description=d.description,
            )
            for d in definition.documents_for(spec.task_id)  # ordered by doc_seq
        ),
        estimated_cost=state.estimated_cost,
        actual_spent=state.actual_spent,
    )


# ======================================================================================
# Public entry point
# ======================================================================================


def project_todo_list(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Iterable[TaskInstanceState],
    clock: Clock,
    *,
    role_id: str | None = None,
    phase_id: str | None = None,
    include_not_applicable: bool = False,
) -> TodoList:
    """Project the case's task instances into a bucketed :class:`TodoList`.

    Args:
        definition: the workflow blueprint the instance runs.
        instance_state: the case.
        task_states: every task instance of the case (as returned by the state machine).
            Filters are applied after blockers are worked out, so pass the full set.
        clock: source of "now" (``generated_at``, overdue checks).
        role_id: keep only tasks assigned to this role, or that list it in ``task_roles``.
        phase_id: keep only tasks in this phase.
        include_not_applicable: also list ``NOT_APPLICABLE`` tasks under
            ``COMPLETED_OR_CLOSED`` (hidden by default).

    Raises:
        WorkflowDefinitionError: definition does not match the instance, or unknown
            ``phase_id`` filter.
        TaskNotFoundError: a task state references an unknown task.
        WorkflowEngineError: ``INSTANCE_MISMATCH`` / ``DUPLICATE_TASK_INSTANCE``.
    """
    now = ensure_utc(clock.now())
    states = list(task_states)
    _validate(definition, instance_state, states)
    if phase_id is not None:
        definition.get_phase(phase_id)  # WorkflowDefinitionError on unknown phase

    rank = {t.task_id: i for i, t in enumerate(definition.ordered_tasks())}
    buckets: dict[TodoGroup, list[TodoItem]] = {g: [] for g in TodoGroup}
    for state in sorted(states, key=lambda s: (rank[s.task_id], natural_key(s.instance_key))):
        if state.status is TaskStatus.NOT_APPLICABLE and not include_not_applicable:
            continue
        if phase_id is not None and definition.get_task(state.task_id).phase_id != phase_id:
            continue
        item = project_todo_item(definition, instance_state, states, state, now)
        if (
            role_id is not None
            and role_id != item.assigned_role_id
            and role_id not in item.role_ids
        ):
            continue
        buckets[item.group].append(item)

    return TodoList(
        instance_id=instance_state.instance_id,
        generated_at=now,
        actionable_now=tuple(buckets[TodoGroup.ACTIONABLE_NOW]),
        in_progress=tuple(buckets[TodoGroup.IN_PROGRESS]),
        blocked_or_remediating=tuple(buckets[TodoGroup.BLOCKED_OR_REMEDIATING]),
        upcoming_locked=tuple(buckets[TodoGroup.UPCOMING_LOCKED]),
        completed_or_closed=tuple(buckets[TodoGroup.COMPLETED_OR_CLOSED]),
    )
