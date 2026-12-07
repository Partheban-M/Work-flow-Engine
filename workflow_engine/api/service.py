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
    StatusHistoryEvent,
    SystemClock,
    TaskInstanceState,
    TodoList,
    TransitionResult,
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


def _version_key(d: WorkflowDefinition) -> tuple[date, tuple[int | str, ...]]:
    """Latest ``effective_from``, then semantic version (``1.10.0`` > ``1.9.0``)."""
    parts = tuple(
        int(p) if p.isdigit() else p for p in re.split(r"[.\-]", d.workflow.workflow_version)
    )
    return (d.workflow.effective_from or date.min, parts)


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

    # ------------------------------------------------------------- definitions
    def definition(
        self, workflow_id: str, workflow_version: str | None = None
    ) -> WorkflowDefinition:
        if workflow_version is not None:
            d = self.definitions.get((workflow_id, workflow_version))
            if d is None:
                raise DefinitionNotFoundError(f"{workflow_id}@{workflow_version}")
            return d
        candidates = [
            d
            for (wid, _), d in self.definitions.items()
            if wid == workflow_id and d.workflow.is_active
        ]
        if not candidates:
            raise DefinitionNotFoundError(workflow_id)
        return max(candidates, key=_version_key)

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
        # Show the expense ledger on the to-do items, as the dashboard does. The ledger has
        # no instance_key, so a repeated task's spend is shown on its first instance.
        spent: dict[str, Decimal] = {}
        for entry in self.repo.expenses(instance_id):
            spent[entry.task_id] = spent.get(entry.task_id, Decimal("0")) + entry.amount
        with_spend: list[TaskInstanceState] = []
        for t in tasks:
            if t.task_id in spent:
                t = t.model_copy(update={"actual_spent": spent.pop(t.task_id)})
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
    ) -> ExpenseEntry:
        inst, _, _ = self.repo.load(instance_id)
        self._definition_for(inst).get_task(task_id)  # TaskNotFoundError if unknown
        entry = ExpenseEntry(
            expense_id=f"EXP-{uuid.uuid4().hex[:12].upper()}",
            instance_id=instance_id,
            task_id=task_id,
            amount=amount,
            category=category,
            description=description,
            recorded_at=self.clock.now(),
        )
        self.repo.add_expense(entry)
        return entry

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
