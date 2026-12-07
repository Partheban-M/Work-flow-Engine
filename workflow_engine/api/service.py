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
    TaskAction,
    TaskInstanceState,
    TaskNotFoundError,
    TodoList,
    TransitionResult,
    WorkflowDefinition,
    WorkflowInstanceState,
    apply_action,
    calculate_dashboard_metrics,
    initialize_workflow,
    project_todo_list,
)
from workflow_engine.db import (
    ExpenseRecord,
    ExternalActionRecord,
    WaiverApprovalRecord,
    WorkflowRepository,
)

from .authorization import RoleNotPermittedError, check_action_role

DefinitionKey = tuple[str, str]


class DefinitionNotFoundError(LookupError):
    code = "DEFINITION_NOT_FOUND"


class DefinitionReloadError(RuntimeError):
    """A reload would drop a workflow version that stored instances still run on."""

    code = "DEFINITION_RELOAD_REJECTED"


class InvalidWaiverApproverError(PermissionError):
    """The role may not approve a waiver of this task."""

    code = "INVALID_WAIVER_APPROVER"


class WaiverApprovalsIncompleteError(RuntimeError):
    """Some, but not all, of the roles an ALL_REQUIRED waiver needs have approved it."""

    code = "WAIVER_APPROVALS_INCOMPLETE"


class InstanceKeyRequiredError(ValueError):
    """A repeated task has several instances: the expense must name one."""

    code = "INSTANCE_KEY_REQUIRED"


#: actions whose hard-stop / skip checks read ``ActionRequest.waiver_approvals``
_WAIVER_ACTIONS = frozenset({TaskAction.WAIVE, TaskAction.COMPLETE, TaskAction.SKIP})


def _instances_of(
    tasks: tuple[TaskInstanceState, ...], task_id: str, instance_key: str | None
) -> list[TaskInstanceState]:
    return [
        t
        for t in tasks
        if t.task_id == task_id and (instance_key is None or t.instance_key == instance_key)
    ]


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
        *,
        require_actor_role: bool = False,
    ) -> None:
        """``require_actor_role``: reject task actions that do not name ``actor_role_id``.
        Off by default, because the Customer App does not send one yet."""
        self.definitions = dict(definitions)
        self.repo = repository
        self.clock = clock or SystemClock()
        self.require_actor_role = require_actor_role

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
        """Check the actor's role, add the stored waiver approvals, then run the core.

        ``request.waiver_approvals`` is replaced by the approvals stored for the target
        task instance (see :meth:`record_waiver_approval`); the API does not accept them
        from the client.
        """
        inst, tasks, row_version = self.repo.load(instance_id)
        definition = self._definition_for(inst)
        if self.require_actor_role and request.actor_role_id is None:
            raise RoleNotPermittedError("actor_role_id is required")
        check_action_role(definition, request, tasks)
        if request.task_id is not None and request.action in _WAIVER_ACTIONS:
            request = request.model_copy(
                update={"waiver_approvals": self._granted_waivers(definition, inst, tasks, request)}
            )
        result = apply_action(definition, inst, tasks, request, self.clock)
        self.repo.save_transition(result, expected_row_version=row_version)
        return result

    # ---------------------------------------------------------- waiver approvals
    @staticmethod
    def waiver_approver_roles(definition: WorkflowDefinition, task_id: str) -> frozenset[str]:
        """Roles that may approve waiving ``task_id``: its ``hard_stop_waiver_roles``, or
        for a WITH_WAIVER skip without waiver rows, the task's APPROVER roles."""
        roles = definition.waiver_roles_for(task_id)
        if roles:
            return roles
        return frozenset(
            r.role_id
            for r in definition.roles_for(task_id)
            if (r.assignment_type or "").upper() == "APPROVER"
        )

    @staticmethod
    def _all_required(definition: WorkflowDefinition, task_id: str) -> bool:
        return any(
            (w.approval_mode or "").upper() == "ALL_REQUIRED"
            for w in definition.hard_stop_waiver_roles
            if w.task_id == task_id
        )

    def _granted_waivers(
        self,
        definition: WorkflowDefinition,
        inst: WorkflowInstanceState,
        tasks: tuple[TaskInstanceState, ...],
        request: ActionRequest,
    ) -> tuple[str, ...]:
        """The stored approvals to pass to the core, once they satisfy ``approval_mode``.

        ALL_REQUIRED (every workbook row today) needs every waiver role; otherwise one
        approval is enough. An incomplete set is passed as none, and a WAIVE with an
        incomplete set fails with :class:`WaiverApprovalsIncompleteError`.
        """
        assert request.task_id is not None
        matches = _instances_of(tasks, request.task_id, request.instance_key)
        if len(matches) != 1:
            return ()  # unknown / ambiguous target: the core reports it
        target = matches[0]
        approved = {
            a.role_id
            for a in self.repo.waiver_approvals(
                inst.instance_id, target.task_id, target.instance_key
            )
        }
        if not approved:
            return ()
        missing = (
            self.waiver_approver_roles(definition, target.task_id) - approved
            if self._all_required(definition, target.task_id)
            else frozenset()
        )
        if missing:
            if request.action is TaskAction.WAIVE:
                raise WaiverApprovalsIncompleteError(
                    f"Waiver of {target.task_id} still needs approval from: "
                    f"{', '.join(sorted(missing))}"
                )
            return ()
        return tuple(sorted(approved))

    def record_waiver_approval(
        self,
        instance_id: str,
        *,
        task_id: str,
        role_id: str,
        instance_key: str | None = None,
        approved_by_user_id: str | None = None,
        note: str | None = None,
    ) -> WaiverApprovalRecord:
        """Store ``role_id``'s approval to waive a task instance.

        The role must be one of :meth:`waiver_approver_roles`
        (:class:`InvalidWaiverApproverError` otherwise). Each role approves once.
        """
        inst, tasks, _ = self.repo.load(instance_id)
        definition = self._definition_for(inst)
        definition.get_task(task_id)  # TaskNotFoundError if unknown
        matches = _instances_of(tasks, task_id, instance_key)
        if len(matches) != 1:
            raise TaskNotFoundError(
                task_id,
                f"Task instance {task_id}"
                + (f" [{instance_key}]" if instance_key else " (instance_key required)")
                + f" not found in instance {instance_id}",
            )
        allowed = self.waiver_approver_roles(definition, task_id)
        if role_id not in allowed:
            raise InvalidWaiverApproverError(
                f"Role {role_id} may not approve a waiver of {task_id}; "
                + (
                    f"approvers: {', '.join(sorted(allowed))}"
                    if allowed
                    else "the task has no waiver approver"
                )
            )
        return self.repo.add_waiver_approval(
            instance_id=instance_id,
            task_id=task_id,
            instance_key=matches[0].instance_key,
            role_id=role_id,
            approved_at=self.clock.now(),
            approved_by_user_id=approved_by_user_id,
            note=note,
        )

    def waiver_approvals(
        self, instance_id: str, task_id: str | None = None, instance_key: str | None = None
    ) -> list[WaiverApprovalRecord]:
        return self.repo.waiver_approvals(instance_id, task_id, instance_key)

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
        # Show the expense ledger on the to-do items, per task instance. An expense without
        # instance_key (a single task, or a row from before the column) goes on the
        # task's first instance.
        first_key = {}
        for t in tasks:
            first_key.setdefault(t.task_id, t.instance_key)
        spent: dict[tuple[str, str | None], Decimal] = {}
        for rec in self.repo.expense_records(instance_id):
            task_id = rec.entry.task_id
            key = (task_id, rec.instance_key if rec.instance_key else first_key.get(task_id))
            spent[key] = spent.get(key, Decimal("0")) + rec.entry.amount
        tasks = tuple(
            t.model_copy(update={"actual_spent": spent[(t.task_id, t.instance_key)]})
            if (t.task_id, t.instance_key) in spent
            else t
            for t in tasks
        )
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
    ) -> ExpenseRecord:
        """Record money spent on one task instance.

        ``instance_key`` names the instance of a repeated task (``floor_2``); it is
        required when the task has several instances, so each keeps its own spend.
        """
        inst, tasks, _ = self.repo.load(instance_id)
        self._definition_for(inst).get_task(task_id)  # TaskNotFoundError if unknown
        instances = [t for t in tasks if t.task_id == task_id]
        if instance_key is not None:
            if not any(t.instance_key == instance_key for t in instances):
                raise TaskNotFoundError(
                    task_id, f"Task instance {task_id} [{instance_key}] not found in {instance_id}"
                )
        elif len(instances) > 1:
            raise InstanceKeyRequiredError(
                f"Task {task_id} has {len(instances)} instances; give instance_key "
                f"({', '.join(str(t.instance_key) for t in instances)})"
            )
        elif instances:
            instance_key = instances[0].instance_key
        entry = ExpenseEntry(
            expense_id=f"EXP-{uuid.uuid4().hex[:12].upper()}",
            instance_id=instance_id,
            task_id=task_id,
            amount=amount,
            category=category,
            description=description,
            recorded_at=self.clock.now(),
        )
        self.repo.add_expense(entry, instance_key=instance_key)
        return ExpenseRecord(entry, instance_key)

    def expenses(self, instance_id: str) -> list[ExpenseRecord]:
        self.repo.load(instance_id)  # InstanceNotFoundError if unknown
        return self.repo.expense_records(instance_id)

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
