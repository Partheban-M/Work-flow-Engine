"""Application service: loads state from the repository, calls the pure core, saves the
result. The only place that combines definitions, persistence and the clock."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any

from workflow_engine.core import (
    ActionRequest,
    Clock,
    DashboardMetrics,
    ExpenseEntry,
    InstanceStatus,
    InvalidTransitionError,
    StatusHistoryEvent,
    SystemClock,
    TaskInstanceState,
    TaskNotFoundError,
    TaskStatus,
    TodoList,
    TransitionResult,
    VariableValidationError,
    WorkflowDefinition,
    WorkflowInstanceState,
    apply_action,
    calculate_dashboard_metrics,
    initialize_workflow,
    project_todo_list,
)
from workflow_engine.db import ExternalActionRecord, WorkflowRepository

DefinitionKey = tuple[str, str]


class DefinitionNotFoundError(LookupError):
    code = "DEFINITION_NOT_FOUND"


class DefinitionReloadError(RuntimeError):
    """A reload would drop a workflow version that stored instances still run on."""

    code = "DEFINITION_RELOAD_REJECTED"


class WorkflowVersionError(ValueError):
    """Two versions of one workflow cannot be put in order (bad format, or a tie)."""

    code = "WORKFLOW_VERSION_INVALID"


class IdempotencyKeyReusedError(RuntimeError):
    """An idempotency key was sent again with a different request."""

    code = "IDEMPOTENCY_KEY_REUSED"


_VERSION_RE = re.compile(
    r"^[vV]?(?P<release>[0-9]+(?:\.[0-9]+)*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)

VersionKey = tuple[tuple[int, ...], tuple[int, tuple[tuple[int, int | str], ...]]]


def parse_version(version: str) -> VersionKey:
    """Ordering key of a workflow version, following Semantic Versioning precedence.

    Accepted: dotted numbers with an optional ``v`` prefix, ``-prerelease`` and ``+build``
    (``1.2``, ``v2``, ``1.2.0-rc.1``, ``1.2.0+build5``). Trailing zeros do not count
    (``1.2`` equals ``1.2.0``), a prerelease sorts before its release (``1.2.0-rc1`` <
    ``1.2.0``), numeric prerelease parts sort before text ones, and build metadata is
    ignored. Anything else raises :class:`WorkflowVersionError`.
    """
    match = _VERSION_RE.match(version.strip()) if isinstance(version, str) else None
    if match is None or not version.strip().isascii():
        raise WorkflowVersionError(
            f"Workflow version {version!r} is not a valid version "
            "(expected numbers separated by dots, for example 1.2.0 or 1.2.0-rc1)"
        )
    release = [int(part) for part in match["release"].split(".")]
    while len(release) > 1 and release[-1] == 0:
        release.pop()
    if match["pre"] is None:
        return tuple(release), (1, ())
    pre = tuple((0, int(part)) if part.isdigit() else (1, part) for part in match["pre"].split("."))
    return tuple(release), (0, pre)


def _version_key(d: WorkflowDefinition) -> tuple[date, VersionKey]:
    """Latest ``effective_from``, then semantic version (``1.10.0`` > ``1.9.0``)."""
    return (d.workflow.effective_from or date.min, parse_version(d.workflow.workflow_version))


def _latest(workflow_id: str, candidates: list[WorkflowDefinition]) -> WorkflowDefinition:
    """The newest of ``candidates``; a single candidate needs no ordering at all."""
    if len(candidates) == 1:
        return candidates[0]
    keyed = sorted(((_version_key(d), d) for d in candidates), key=lambda pair: pair[0])
    (top_key, top), (second_key, second) = keyed[-1], keyed[-2]
    if top_key == second_key:
        raise WorkflowVersionError(
            f"Workflow {workflow_id} has two active versions that rank the same: "
            f"{second.workflow.workflow_version!r} and {top.workflow.workflow_version!r}. "
            "Give one a later effective_from or a different version number."
        )
    return top


class WorkflowService:
    def __init__(
        self,
        definitions: Mapping[DefinitionKey, WorkflowDefinition],
        repository: WorkflowRepository,
        clock: Clock | None = None,
    ) -> None:
        self.definitions = dict(definitions)
        self.repo = repository
        self.clock = clock or SystemClock()
        # fail at start-up, not on a customer's request, when versions cannot be ordered
        for workflow_id in {wid for wid, _ in self.definitions}:
            active = self._active(workflow_id)
            if active:
                _latest(workflow_id, active)

    # ------------------------------------------------------------- definitions
    def definition(
        self, workflow_id: str, workflow_version: str | None = None
    ) -> WorkflowDefinition:
        if workflow_version is not None:
            d = self.definitions.get((workflow_id, workflow_version))
            if d is None:
                raise DefinitionNotFoundError(f"{workflow_id}@{workflow_version}")
            return d
        candidates = self._active(workflow_id)
        if not candidates:
            raise DefinitionNotFoundError(workflow_id)
        return _latest(workflow_id, candidates)

    def _active(self, workflow_id: str) -> list[WorkflowDefinition]:
        return [
            d
            for (wid, _), d in self.definitions.items()
            if wid == workflow_id and d.workflow.is_active
        ]

    def reload_definitions(
        self, definitions: Mapping[DefinitionKey, WorkflowDefinition]
    ) -> dict[DefinitionKey, WorkflowDefinition]:
        """Replace the loaded definitions (for example after the workbook changed).

        The new set must still contain every ``(workflow_id, workflow_version)`` that a
        stored instance runs on; otherwise nothing changes and
        :class:`DefinitionReloadError` is raised. The swap is a single assignment, so a
        request sees either the old set or the new one, never a mix.
        """
        new = dict(definitions)
        # the same start-up check: a set whose versions cannot be ordered is not loaded
        for workflow_id in {wid for wid, _ in new}:
            active = [
                d
                for (wid, _), d in new.items()
                if wid == workflow_id and d.workflow.is_active
            ]
            if active:
                _latest(workflow_id, active)
        missing = sorted(self.repo.definition_keys_in_use() - new.keys())
        if missing:
            raise DefinitionReloadError(
                "Stored instances still use workflow versions missing from the new "
                f"definitions: {', '.join(f'{w}@{v}' for w, v in missing)}"
            )
        self.definitions = new
        return new

    def _definition_for(self, inst: WorkflowInstanceState) -> WorkflowDefinition:
        return self.definition(inst.workflow_id, inst.workflow_version)

    # ------------------------------------------------------------------ cases
    def create_instance(
        self,
        *,
        workflow_id: str,
        customer_id: str,
        context: Mapping[str, Any] | None = None,
        workflow_version: str | None = None,
        instance_id: str | None = None,
        total_budget: Decimal | int | str = Decimal("0"),
        variant_code: str | None = None,
        actor_user_id: str | None = None,
        actor_role_id: str | None = None,
        estimated_costs: Mapping[str, Decimal | int | str] | None = None,
    ) -> TransitionResult:
        d = self.definition(workflow_id, workflow_version)
        for task_id in estimated_costs or {}:
            d.get_task(task_id)  # TaskNotFoundError if unknown
        result = initialize_workflow(
            d,
            instance_id=instance_id or f"INST-{uuid.uuid4().hex[:12].upper()}",
            customer_id=customer_id,
            context=context or {},
            clock=self.clock,
            total_budget=total_budget,
            variant_code=variant_code,
            actor_user_id=actor_user_id,
            actor_role_id=actor_role_id,
        )
        if estimated_costs:  # the workbook has no cost column, so costs come with the request
            result = result.model_copy(
                update={
                    "task_states": tuple(
                        TaskInstanceState.model_validate(
                            {**t.model_dump(), "estimated_cost": estimated_costs[t.task_id]}
                        )
                        if t.task_id in estimated_costs
                        else t
                        for t in result.task_states
                    )
                }
            )
        self.repo.save_transition(result)
        return result

    def expenses(self, instance_id: str) -> list[ExpenseEntry]:
        """The expense ledger of a case, oldest first. Each entry names its task and, for
        a repeated task, the unit (``instance_key``)."""
        self.repo.load(instance_id)  # InstanceNotFoundError if unknown
        return self.repo.expenses(instance_id)

    def apply(self, instance_id: str, request: ActionRequest) -> TransitionResult:
        inst, tasks, row_version = self.repo.load(instance_id)
        result = apply_action(self._definition_for(inst), inst, tasks, request, self.clock)
        self.repo.save_transition(result, expected_row_version=row_version)
        return result

    def get_state(self, instance_id: str) -> TransitionResult:
        inst, tasks, _ = self.repo.load(instance_id)
        return TransitionResult(instance_state=inst, task_states=tasks)

    def list_instances(self, customer_id: str | None = None) -> list[WorkflowInstanceState]:
        return self.repo.list_instances(customer_id)

    def history(self, instance_id: str) -> list[StatusHistoryEvent]:
        return self.repo.history(instance_id)

    # ------------------------------------------------------------- read models
    def dashboard(self, instance_id: str) -> DashboardMetrics:
        inst, tasks, _ = self.repo.load(instance_id)
        return calculate_dashboard_metrics(
            self._definition_for(inst),
            inst,
            tasks,
            self.clock,
            expenses=self.repo.expenses(instance_id),
        )

    def todo(
        self,
        instance_id: str,
        *,
        role_id: str | None = None,
        phase_id: str | None = None,
        include_not_applicable: bool = False,
    ) -> TodoList:
        inst, tasks, _ = self.repo.load(instance_id)
        # Show the expense ledger on the to-do items, as the dashboard does. An entry that
        # names its unit (instance_key) is shown on that unit. An entry without one (a
        # non-repeated task, or a repeated task whose unit was not stated) is shown on
        # the task's first instance.
        keys = {(t.task_id, t.instance_key) for t in tasks}
        by_unit: dict[tuple[str, str | None], Decimal] = {}
        by_task: dict[str, Decimal] = {}
        for entry in self.repo.expenses(instance_id):
            unit = (entry.task_id, entry.instance_key)
            if entry.instance_key is not None and unit in keys:
                by_unit[unit] = by_unit.get(unit, Decimal("0")) + entry.amount
            else:
                by_task[entry.task_id] = by_task.get(entry.task_id, Decimal("0")) + entry.amount
        with_spend: list[TaskInstanceState] = []
        for t in tasks:
            amount = by_unit.get((t.task_id, t.instance_key), Decimal("0")) + by_task.pop(
                t.task_id, Decimal("0")
            )
            if amount:
                t = t.model_copy(update={"actual_spent": amount})
            with_spend.append(t)
        tasks = tuple(with_spend)
        return project_todo_list(
            self._definition_for(inst),
            inst,
            tasks,
            self.clock,
            role_id=role_id,
            phase_id=phase_id,
            include_not_applicable=include_not_applicable,
        )

    def add_expense(
        self,
        instance_id: str,
        *,
        task_id: str,
        amount: Decimal | str | int,
        category: str | None = None,
        description: str | None = None,
        instance_key: str | None = None,
        idempotency_key: str | None = None,
    ) -> ExpenseEntry:
        """Record money spent on a task.

        Refused on a cancelled case and on a task (unit) that is NOT_APPLICABLE or
        CANCELLED. ``instance_key`` names the unit of a repeated task. A request repeated
        with the same ``idempotency_key`` returns the entry recorded the first time.
        """
        inst, tasks, _ = self.repo.load(instance_id)
        self._definition_for(inst).get_task(task_id)  # TaskNotFoundError if unknown
        if inst.current_status is InstanceStatus.CANCELLED:
            raise InvalidTransitionError(
                f"Case {instance_id} is CANCELLED: no expense can be recorded on it",
                code="CASE_NOT_ACTIVE",
                task_id=task_id,
                action="ADD_EXPENSE",
            )
        units = [t for t in tasks if t.task_id == task_id]
        if instance_key is None:
            # A repeated task has one unit per floor / pour / ...: the expense must say
            # which one, or the money of different units would be mixed. With a single
            # unit there is nothing to choose, and the entry is recorded on that unit.
            keys = [t.instance_key for t in units if t.instance_key is not None]
            if len(keys) > 1:
                raise VariableValidationError(
                    f"Task {task_id} is repeated ({len(keys)} units): instance_key is required",
                    variable="instance_key",
                    allowed_values=keys,
                    code="INSTANCE_KEY_REQUIRED",
                )
            if len(keys) == 1:
                instance_key = keys[0]
        if instance_key is not None:
            units = [t for t in units if t.instance_key == instance_key]
            if not units:
                raise TaskNotFoundError(
                    task_id, f"Task instance not found: {task_id!r} / {instance_key!r}"
                )
        closed = (TaskStatus.NOT_APPLICABLE, TaskStatus.CANCELLED)
        if units and all(t.status in closed for t in units):
            raise InvalidTransitionError(
                f"Task {task_id} is {units[0].status.value}: no expense can be recorded on it",
                code="EXPENSE_NOT_ALLOWED",
                task_id=task_id,
                current_status=units[0].status.value,
                action="ADD_EXPENSE",
            )
        entry = ExpenseEntry(
            expense_id=f"EXP-{uuid.uuid4().hex[:12].upper()}",
            instance_id=instance_id,
            task_id=task_id,
            instance_key=instance_key,
            idempotency_key=idempotency_key,
            amount=amount,
            category=category,
            description=description,
            recorded_at=self.clock.now(),
        )
        stored = self.repo.add_expense(entry)
        if stored.expense_id != entry.expense_id:  # the key was used before
            same = (stored.task_id, stored.instance_key, stored.amount, stored.category) == (
                entry.task_id,
                entry.instance_key,
                entry.amount,
                entry.category,
            ) and (stored.description or "") == (entry.description or "")
            if not same:
                raise IdempotencyKeyReusedError(
                    f"Idempotency key {idempotency_key!r} was already used for a different "
                    f"expense on instance {instance_id}"
                )
        return stored

    # -------------------------------------------------------- external actions
    def external_actions(
        self, instance_id: str, status: str | None = None
    ) -> list[ExternalActionRecord]:
        return self.repo.external_actions(instance_id, status)

    def complete_external_action(
        self, instance_id: str, external_action_id: int, *, user_id: str | None = None
    ) -> ExternalActionRecord:
        return self.repo.complete_external_action(
            instance_id,
            external_action_id,
            completed_at=self.clock.now(),
            completed_by_user_id=user_id,
        )
