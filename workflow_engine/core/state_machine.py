"""Task DAG engine: validation, initialisation, action transitions, hard stops, exception
remediation, outcome rules and dependency propagation.

Pure functions over the frozen contracts: callers pass the current state in and receive a
:class:`~workflow_engine.core.contracts.TransitionResult` (new instance state, the full set
of task states, and one :class:`StatusHistoryEvent` per change). Nothing is mutated and
there is no I/O; time comes from the injected :class:`Clock`.

Public API
    TaskAction                 user / system actions on a task (START, COMPLETE, ...)
    ActionRequest              one action invocation (actor, outcome, waivers, context)
    validate_dag               cycle check -> topological order
    validate_definition        load-time checks (DAG + exception actions) -> topological order
    initialize_workflow        create instance + task instances for a customer journey
    apply_action               apply one ActionRequest -> TransitionResult
    get_blocking_task_ids      why a NOT_STARTED task is still LOCKED
    allowed_actions            actions currently valid for a task (UI buttons)

Readiness
    v3 has no LOCKED / UNLOCKED status. A ``NOT_STARTED`` task carries
    ``status_reason = "READY"`` when its dependencies (and blocking hard stops) are
    satisfied, otherwise ``"LOCKED"``. Readiness is recomputed for the whole DAG after every
    action, and every READY <-> LOCKED flip is recorded as a history event.

Dependencies
    Rows of ``task_dependencies`` for a task are grouped by ``dependency_group`` (rows
    without a group are each their own group). Groups are ANDed; rows inside a group use
    ``group_logic`` (ALL / ANY). A row whose ``condition`` expression is false is ignored.
    A predecessor satisfies the dependency when its status ``satisfies_dependency`` (the
    ``statuses`` sheet; defaults COMPLETED / WAIVED / NOT_APPLICABLE). ``dependency_type``
    ``START_TO_START`` / ``SS`` is also satisfied once the predecessor has started.

Repeated tasks
    Tasks with a ``repeat_rules`` row (or a ``repeat_scope`` on the task) get one instance
    per unit: ``PER_FLOOR`` with ``repeat_variable = num_floors`` creates ``floor_1`` ..
    ``floor_n``. Dependencies between two repeated tasks are matched per unit, and unit k
    of a task also depends on unit k-1 of the same task (floors are chained). A
    non-repeated task depending on a repeated one waits for all units.

Remediation tasks
    Tasks with ``is_remediation = True`` start dormant (``NOT_APPLICABLE`` /
    ``"DORMANT"``) and are activated by an exception (``EX-F`` / ``EX-D``) or an
    ``ACTIVATE`` outcome.

Exceptions (``task_exceptions.action``)
    A reported code finds its row by ``outcome_code``, then ``exception_type_id``; the
    task's ``status_reason`` records the reported code.
    fix    ``EX-F`` / START_REMEDIATION / APPLY_RECOVERY: task -> REMEDIATING
           (``"EXCEPTION:<code>"``), handler activated; resumes automatically when the
           handler is done (or via RESOLVE_EXCEPTION once it is).
    delay  ``EX-D`` / ``EX-M`` / BLOCK_TASK / AWAIT_DOCUMENT / ESCALATE: external / client
           delay or document hold: task -> BLOCKED (``"BLOCKED:<code>"``), handler
           activated if configured; RESOLVE_EXCEPTION (after the handler, if any) returns
           the task - or ``resume_task_id`` - to IN_PROGRESS / READY. ESCALATE also
           returns an ``ExternalAction`` (with ``escalation_role_id``).
    redo   ``EX-R`` / REOPEN_TASK (task reopened) / RESET_TASK (task back to NOT_STARTED).
    cancel CANCEL_CASE: the case is cancelled.
    A blank action falls back to the exception type's ``default_action``, then to the
    ``exception_type_id`` itself when it is an ``EX-*`` token, then to
    ``resulting_status`` (BLOCKED -> delay, IN_PROGRESS / NOT_STARTED -> redo, otherwise
    fix). Unknown actions are rejected at load time by :func:`validate_definition`.

Outcome rules (``outcome_rules.action_code``)
    Run after COMPLETE (result PASS), FAIL / REPORT_ISSUE (result FAIL) and SKIP / WAIVE
    (result PASS; ``task.action`` tells them apart).
    ACTIVATE / APPLY_RECOVERY / CHANGE_REQUEST  bring the target task (back) into play
    REOPEN_TASK / RESET_TASK                    reopen / reset the target (default: self)
    SET_NOT_APPLICABLE                          target (NOT_STARTED / BLOCKED) -> N/A
    START_REMEDIATION                           activate the target handler; this task ->
                                                REMEDIATING until it is done
    RESUME_ORIGIN_TASK                          lift the target (default: tasks waiting on
                                                this handler) out of REMEDIATING / BLOCKED
    BLOCK_TASK / AWAIT_DOCUMENT                 target (default: self) -> BLOCKED
    SET_VARIANT                                 switch the case variant (``set_value`` or
                                                re-derived after ``set_variable``)
    DENY_SKIP / REQUEST_WAIVER                  during SKIP / WAIVE: reject the skip (the
                                                latter only without waiver approvals)
    CANCEL_CASE / CLOSE_WORKFLOW                end the case; open tasks -> CANCELLED
    CLOSE_INSTANCE                              close the current (repeating) task instance
                                                -- or the target's -- as COMPLETED; the
                                                case stays open (v3: lot accepted, ticket
                                                closed, visit done)
    ESCALATE, REQUEST_WAIVER (outside a skip), CREATE_NEXT_INSTANCE,
    RELEASE_PAYMENT_MILESTONE, FREEZE_PAYMENT_MILESTONE
                                                returned as ``ExternalAction`` for the API

Locked tasks
    A NOT_STARTED task that is still LOCKED (unfinished dependencies or an open blocking
    hard stop) cannot be started, skipped or have an issue reported against it.

Cycles
    Conditional dependency rows (non-blank ``condition``) are left out of static cycle
    detection: v3 models per-pour / per-floor loops (e.g. ``C07.04 -> C08.02 -> C07.08
    -> ... -> C07.04``) with conditional back edges that are evaluated at runtime.
"""

from __future__ import annotations

import heapq
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Self

from pydantic import Field, model_validator

from .clock import Clock, ensure_utc
from .contracts import (
    ActionCode,
    ExternalAction,
    FrozenModel,
    GroupLogic,
    HardStopLevel,
    HardStopSpec,
    InstanceStatus,
    SkipPolicy,
    StatusHistoryEvent,
    TaskAction,
    TaskDependencySpec,
    TaskExceptionSpec,
    TaskInstanceState,
    TaskSpec,
    TaskStatus,
    TransitionResult,
    WorkflowDefinition,
    WorkflowInstanceState,
)
from .errors import (
    CyclicDependencyError,
    ExceptionDefinitionNotFoundError,
    HardStopViolationError,
    InvalidTransitionError,
    RuleSyntaxError,
    SkipNotAllowedError,
    TaskNotFoundError,
    VariableValidationError,
    WorkflowDefinitionError,
)
from .rule_evaluator import (
    MISSING,
    coerce_value,
    compile_expression,
    determine_variant,
    evaluate_expression,
    evaluate_outcome_rules,
    evaluate_task_applicability,
    get_variable,
    merge_context,
    set_variable,
    validate_and_coerce_context,
)

__all__ = [
    "TaskAction",
    "ActionRequest",
    "READY",
    "LOCKED",
    "DORMANT",
    "AWAITING_TRIGGER",
    "validate_dag",
    "validate_definition",
    "initialize_workflow",
    "apply_action",
    "get_blocking_task_ids",
    "allowed_actions",
    "task_instance_id_for",
]

# status_reason codes
READY: Final = "READY"
LOCKED: Final = "LOCKED"
DORMANT: Final = "DORMANT"
#: NOT_STARTED, and not available yet: the event that starts the task has not happened
AWAITING_TRIGGER: Final = "AWAITING_TRIGGER"

_EX_FIX: Final = "EX-F"
_EX_REDO: Final = "EX-R"
_EX_DELAY: Final = "EX-D"
_EX_CANCEL: Final = "CANCEL"
#: Accepted ``task_exceptions.action`` tokens -> canonical mode.
_EXCEPTION_ACTIONS: Final[dict[str, str]] = {
    _EX_FIX: _EX_FIX,
    _EX_REDO: _EX_REDO,
    _EX_DELAY: _EX_DELAY,
    "EX-M": _EX_DELAY,  # legacy "manual block"
    "REOPEN": _EX_REDO,
    ActionCode.START_REMEDIATION.value: _EX_FIX,
    ActionCode.APPLY_RECOVERY.value: _EX_FIX,
    ActionCode.BLOCK_TASK.value: _EX_DELAY,
    ActionCode.AWAIT_DOCUMENT.value: _EX_DELAY,
    ActionCode.ESCALATE.value: _EX_DELAY,
    # v3 EX-C: held (BLOCKED) until the customer approves the change request
    ActionCode.CHANGE_REQUEST.value: _EX_DELAY,
    ActionCode.REOPEN_TASK.value: _EX_REDO,
    ActionCode.RESET_TASK.value: _EX_REDO,
    ActionCode.CANCEL_CASE.value: _EX_CANCEL,
}
_SKIP_ACTIONS: Final = frozenset({TaskAction.SKIP, TaskAction.WAIVE})
#: status_reason prefix of a task waiting on a START_REMEDIATION handler.
_REMEDIATION_PREFIX: Final = "REMEDIATION:"
_START_TO_START: Final = frozenset({"START_TO_START", "SS"})
_STARTED_STATUSES: Final = frozenset({TaskStatus.IN_PROGRESS, TaskStatus.PENDING_APPROVAL})

TaskKey = tuple[str, str | None]
IdFactory = Callable[[], str]


class ActionRequest(FrozenModel):
    """One requested action.

    Attributes:
        task_id / instance_key: target task instance (``instance_key`` for repeated
            tasks, e.g. ``"floor_2"``). Not needed for ``CANCEL``.
        result: ``task.result`` for COMPLETE (``PASS``, default) / FAIL.
        outcome_code: ``task.outcome_code`` (required for FAIL / REPORT_ISSUE).
        waiver_approvals: role IDs whose waiver approval has been recorded (by the API /
            DB layer) for this action; checked against ``hard_stop_waiver_roles``.
        context_updates: variables to merge into the instance context before the action
            (validated against ``condition_variables``).
        expected_version_no: optimistic-concurrency guard on the task's ``version_no``.
    """

    action: TaskAction
    task_id: str | None = None
    instance_key: str | None = None
    actor_user_id: str | None = None
    actor_role_id: str | None = None
    result: str | None = None
    outcome_code: str | None = None
    note: str | None = None
    waiver_approvals: tuple[str, ...] = ()
    context_updates: dict[str, Any] = Field(default_factory=dict)
    expected_version_no: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _task_required(self) -> Self:
        if self.action is not TaskAction.CANCEL and not self.task_id:
            raise ValueError(f"task_id is required for {self.action.value}")
        if self.action in (TaskAction.FAIL, TaskAction.REPORT_ISSUE) and not self.outcome_code:
            raise ValueError(f"outcome_code is required for {self.action.value}")
        return self


# ======================================================================================
# DAG validation
# ======================================================================================


def _is_failure_edge(dep: TaskDependencySpec) -> bool:
    """v3 ``DEPENDENCY_FAILURE``: routes a failure to its handler; never blocks."""
    return (dep.dependency_type or "").strip().upper() == "FAILURE"


def _is_exception_edge(dependency_type: str | None) -> bool:
    return (dependency_type or "").strip().upper() == "EXCEPTION"


def validate_dag(definition: WorkflowDefinition) -> tuple[str, ...]:
    """Return task IDs in a deterministic topological order.

    Ties are broken by (phase sequence, task sequence, task_id). Conditional dependency
    rows (non-blank ``condition``) are skipped: they model runtime loops such as
    ``PER_POUR`` / ``PER_FLOOR`` back edges and are evaluated when readiness is computed.
    ``FAILURE`` rows are skipped too: v3 ``DEPENDENCY_FAILURE`` never blocks (they route a
    failed task to its handler, e.g. into C08.10 NCR).

    Raises:
        CyclicDependencyError: with ``cycle_path`` such as ``["A", "B", "C", "A"]`` where
            each task must finish before the next.
    """
    rank = {t.task_id: i for i, t in enumerate(definition.ordered_tasks())}
    successors: dict[str, list[str]] = {t: [] for t in rank}
    predecessors: dict[str, list[str]] = {t: [] for t in rank}
    indegree = dict.fromkeys(rank, 0)
    for dep in definition.task_dependencies:
        if (dep.condition is not None and dep.condition.strip() != "") or _is_failure_edge(dep):
            continue
        successors[dep.depends_on_task_id].append(dep.task_id)
        predecessors[dep.task_id].append(dep.depends_on_task_id)
        indegree[dep.task_id] += 1

    heap = [(rank[t], t) for t, n in indegree.items() if n == 0]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        _, task_id = heapq.heappop(heap)
        order.append(task_id)
        for nxt in successors[task_id]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, (rank[nxt], nxt))

    if len(order) < len(rank):
        remaining = {t for t, n in indegree.items() if n > 0}
        raise CyclicDependencyError(_find_cycle(remaining, predecessors, rank))
    return tuple(order)


def _find_cycle(
    remaining: set[str], predecessors: Mapping[str, list[str]], rank: Mapping[str, int]
) -> list[str]:
    """Every node left after Kahn's algorithm has a predecessor that is also left, so
    walking predecessors must revisit a node; that loop is the cycle."""
    node = min(remaining, key=rank.__getitem__)
    seen: dict[str, int] = {}
    walk: list[str] = []
    while node not in seen:
        seen[node] = len(walk)
        walk.append(node)
        node = min((p for p in predecessors[node] if p in remaining), key=rank.__getitem__)
    loop = walk[seen[node] :]
    loop.reverse()  # predecessor -> successor order
    return [*loop, loop[0]]


# ======================================================================================
# Helpers: identity, repeats, effective spec values
# ======================================================================================


def task_instance_id_for(instance_id: str, task_id: str, instance_key: str | None = None) -> str:
    """Deterministic ``task_instance_id``."""
    return f"{instance_id}:{task_id}" + (f":{instance_key}" if instance_key else "")


def _unit_prefix(repeat_scope: str) -> str:
    scope = repeat_scope.strip().upper()
    return "floor" if scope == "PER_FLOOR" else scope.removeprefix("PER_").lower() or "unit"


#: Upper bound on the units of one repeated task (floors, pours, ...). The workbook sets no
#: limit of its own (``repeat_rules.max_repeats`` is empty); without one a single request
#: could ask for an unbounded number of task instances.
#: This number is a technical safety limit, not a confirmed business rule.
MAX_REPEAT_UNITS: Final = 100
_FLOOR_SCOPE: Final = "PER_FLOOR"
_FLOOR_COUNT_VARIABLE: Final = "num_floors"


def _repeat_variable(definition: WorkflowDefinition, task: TaskSpec) -> str | None:
    """The context variable that counts the units of ``task`` (``None``: there is none).

    ``num_floors`` counts floors and nothing else: it is the default source only for
    PER_FLOOR. Any other scope (PER_POUR, PER_TICKET, PER_OWNER, ...) is counted by the
    variable its own repeat rule names; without one the task has a single unit.
    """
    rule = next((r for r in definition.repeat_rules if r.task_id == task.task_id), None)
    scope = rule.repeat_scope if rule else task.repeat_scope
    if not scope:
        return None
    variable = (rule.repeat_variable if rule else None) or None
    if variable is None and scope.strip().upper() == _FLOOR_SCOPE:
        variable = _FLOOR_COUNT_VARIABLE
    return variable


def _repeat_keys(
    definition: WorkflowDefinition,
    task: TaskSpec,
    context: Mapping[str, Any],
    *,
    strict: bool = True,
) -> list[str | None]:
    """Instance keys of ``task``: ``[None]`` when it is not repeated, else one per unit.

    ``strict`` (the default) rejects a repeat count below 1 or above
    :data:`MAX_REPEAT_UNITS`; ``strict=False`` reads the count of an already stored case
    as it is.
    """
    rule = next((r for r in definition.repeat_rules if r.task_id == task.task_id), None)
    scope = rule.repeat_scope if rule else task.repeat_scope
    if not scope:
        return [None]
    variable = _repeat_variable(definition, task)
    if variable is None:
        return [f"{_unit_prefix(scope)}_1"]
    raw = get_variable(context, variable)
    count = 1 if raw is None or raw is MISSING else coerce_value(raw, "INTEGER", variable=variable)
    if strict and not 1 <= count <= MAX_REPEAT_UNITS:
        raise VariableValidationError(
            f"{variable} must be between 1 and {MAX_REPEAT_UNITS} (got {count})",
            variable=variable,
            expected=f"INTEGER 1..{MAX_REPEAT_UNITS}",
            actual=count,
            code="REPEAT_COUNT_OUT_OF_RANGE",
        )
    if rule and rule.max_repeats is not None:
        count = min(count, rule.max_repeats)
    prefix = _unit_prefix(scope)
    return [f"{prefix}_{i}" for i in range(1, max(count, 0) + 1)]


def _repeat_scope_of(definition: WorkflowDefinition, task: TaskSpec) -> str | None:
    rule = next((r for r in definition.repeat_rules if r.task_id == task.task_id), None)
    scope = rule.repeat_scope if rule else task.repeat_scope
    return scope.strip().upper() if scope else None


def _same_scope_tasks(definition: WorkflowDefinition, task_id: str) -> tuple[str, ...]:
    """Repeated tasks sharing ``task_id``'s repeat scope, in workflow order."""
    scope = _repeat_scope_of(definition, definition.get_task(task_id))
    return tuple(
        t.task_id
        for t in definition.ordered_tasks()
        if scope and _repeat_scope_of(definition, t) == scope
    )


def _unit_index(instance_key: str | None) -> int | None:
    if not instance_key or "_" not in instance_key:
        return None
    prefix, _, idx = instance_key.rpartition("_")
    return int(idx) if idx.isdigit() and prefix else None


def _previous_unit(instance_key: str) -> str | None:
    idx = _unit_index(instance_key)
    if idx is None or idx <= 1:
        return None
    return f"{instance_key.rpartition('_')[0]}_{idx - 1}"


def _effective_skip_policy(
    definition: WorkflowDefinition, task: TaskSpec, variant: str | None
) -> SkipPolicy:
    override = definition.task_variant_overrides(variant).get(task.task_id) if variant else None
    return (override.skip_policy if override and override.skip_policy else None) or task.skip_policy


def _effective_sla_days(
    definition: WorkflowDefinition, task: TaskSpec, variant: str | None
) -> Decimal | None:
    override = definition.task_variant_overrides(variant).get(task.task_id) if variant else None
    if override and override.sla_days is not None:
        return override.sla_days
    return task.sla_days if task.sla_days is not None else task.estimated_duration_days


def _days(days: Decimal) -> timedelta:
    return timedelta(seconds=int(days * 86400))


def _primary_role(definition: WorkflowDefinition, task_id: str) -> str | None:
    roles = definition.roles_for(task_id)
    primary = next((r for r in roles if r.is_primary), None) or (roles[0] if roles else None)
    return primary.role_id if primary else None


def _strip_task_vars(context: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in context.items() if k != "task" and not k.startswith("task.")}


# ======================================================================================
# Working session (internal, mutable; never escapes)
# ======================================================================================


class _Session:
    def __init__(
        self,
        definition: WorkflowDefinition,
        instance: WorkflowInstanceState,
        tasks: Iterable[TaskInstanceState],
        now: datetime,
        id_factory: IdFactory,
        actor_user_id: str | None = None,
        actor_role_id: str | None = None,
    ) -> None:
        self.d = definition
        self.instance = instance
        self.tasks: dict[TaskKey, TaskInstanceState] = {}
        for t in tasks:
            key = (t.task_id, t.instance_key)
            if key in self.tasks:
                raise WorkflowDefinitionError(f"Duplicate task instance {key!r} in state")
            self.tasks[key] = t
        self.now = now
        self.new_id = id_factory
        self.actor_user_id = actor_user_id
        self.actor_role_id = actor_role_id
        self.context: dict[str, Any] = dict(instance.context_json)
        self.context_changed = False
        self.protected: set[TaskKey] = set()  # activated this action: skip applicability re-check
        self.events: list[StatusHistoryEvent] = []
        self.external: list[ExternalAction] = []

    # ---------------------------------------------------------------- lookup

    @property
    def variant(self) -> str | None:
        return self.instance.variant_code

    def spec(self, task_id: str) -> TaskSpec:
        return self.d.get_task(task_id)

    def get(self, task_id: str, instance_key: str | None = None) -> TaskInstanceState:
        found = self.tasks.get((task_id, instance_key))
        if found is None:
            units = [k for (t, k) in self.tasks if t == task_id and k]
            hint = (
                f" (repeated task: pass instance_key, one of {units})"
                if units and instance_key is None
                else ""
            )
            raise TaskNotFoundError(
                task_id, f"Task instance not found: {task_id!r} / {instance_key!r}{hint}"
            )
        return found

    def instances_of(self, task_id: str) -> list[TaskInstanceState]:
        return [t for (tid, _), t in self.tasks.items() if tid == task_id]

    def is_repeated(self, task_id: str) -> bool:
        return any(k is not None for (tid, k) in self.tasks if tid == task_id)

    # ---------------------------------------------------------------- mutation

    def add(self, state: TaskInstanceState) -> None:
        self.tasks[(state.task_id, state.instance_key)] = state

    def update(
        self, state: TaskInstanceState, *, note: str | None = None, **changes: Any
    ) -> TaskInstanceState:
        current = self.tasks[(state.task_id, state.instance_key)]
        new = current.model_copy(update=changes)
        self.tasks[(new.task_id, new.instance_key)] = new
        if new.status != current.status or new.status_reason != current.status_reason:
            self.emit(current.status, new, note)
        return new

    def emit(
        self, old_status: TaskStatus | None, state: TaskInstanceState, note: str | None
    ) -> None:
        self.events.append(
            StatusHistoryEvent(
                history_id=self.new_id(),
                instance_id=self.instance.instance_id,
                task_instance_id=state.task_instance_id,
                task_id=state.task_id,
                old_status=old_status,
                new_status=state.status,
                status_reason=state.status_reason,
                changed_at=self.now,
                changed_by_user_id=self.actor_user_id,
                changed_by_role_id=self.actor_role_id,
                note=note,
            )
        )

    def emit_case(self, note: str) -> None:
        self.events.append(
            StatusHistoryEvent(
                history_id=self.new_id(),
                instance_id=self.instance.instance_id,
                changed_at=self.now,
                changed_by_user_id=self.actor_user_id,
                changed_by_role_id=self.actor_role_id,
                note=note,
            )
        )

    def set_context(self, context: Mapping[str, Any]) -> None:
        new = dict(context)
        if new != self.context:
            self.context = new
            self.context_changed = True

    def request_external(
        self,
        code: ActionCode,
        state: TaskInstanceState | None,
        *,
        rule_id: str | None = None,
        target_task_id: str | None = None,
        role_id: str | None = None,
        value: str | None = None,
    ) -> None:
        """Record an outcome the API layer must carry out, plus an audit event."""
        note = f"{code.value}:{rule_id or (state.task_id if state else '')}"
        self.external.append(
            ExternalAction(
                action_code=code,
                task_id=state.task_id if state else None,
                instance_key=state.instance_key if state else None,
                target_task_id=target_task_id,
                rule_id=rule_id,
                role_id=role_id,
                value=value,
                note=note,
            )
        )
        if state is None:
            self.emit_case(note)
        else:
            self.emit(state.status, state, note)

    def close_case(self, status: InstanceStatus, note: str) -> None:
        """End the case (CANCELLED / COMPLETED); every open task becomes CANCELLED."""
        if self.instance.current_status is not InstanceStatus.ACTIVE:
            return
        reason = "CASE_CANCELLED" if status is InstanceStatus.CANCELLED else "CASE_CLOSED"
        for state in list(self.tasks.values()):
            if not self.d.is_terminal(state.status):
                self.update(state, note=note, status=TaskStatus.CANCELLED, status_reason=reason)
        update: dict[str, Any] = {"current_status": status}
        if status is InstanceStatus.COMPLETED:
            update["completed_at"] = self.now
        self.instance = self.instance.model_copy(update=update)
        self.emit_case(note)

    def cancel_case(self, note: str) -> None:
        self.close_case(InstanceStatus.CANCELLED, note)

    def result(self) -> TransitionResult:
        instance = self.instance.model_copy(
            update={"context_json": dict(self.context), "updated_at": self.now}
        )
        return TransitionResult(
            instance_state=instance,
            task_states=tuple(self.tasks.values()),
            events=tuple(self.events),
            external_actions=tuple(self.external),
        )

    # ---------------------------------------------------------------- derived

    def due_at(self, task_id: str) -> datetime | None:
        sla = _effective_sla_days(self.d, self.spec(task_id), self.variant)
        return self.now + _days(sla) if sla is not None else None

    def satisfies(self, state: TaskInstanceState, dependency_type: str | None = None) -> bool:
        if (
            dependency_type
            and dependency_type.strip().upper() in _START_TO_START
            and state.status in _STARTED_STATUSES
        ):
            return True
        if _is_exception_edge(dependency_type):
            # v3 DEPENDENCY_EXCEPTION: resolved once the handler instance is closed
            # (COMPLETED / CANCELLED / dormant) - no open exception instance remains
            return self.d.is_terminal(state.status)
        return self.d.satisfies_dependency(state.status)


# ======================================================================================
# Readiness / dependency evaluation
# ======================================================================================


#: NOT_APPLICABLE reasons of a task that was never due (as opposed to SKIPPED, which
#: required the task to be unlocked first, or a DORMANT remediation handler).
_NEVER_DUE_REASONS: Final = frozenset({"APPLICABILITY_RULE", "EXCLUDED_BY_VARIANT"})


def _dependency_blockers(
    s: _Session,
    dep: TaskDependencySpec,
    instance_key: str | None,
    seen: frozenset[TaskKey],
) -> list[str]:
    """Task IDs that keep dependency ``dep`` unsatisfied (empty when it is satisfied).

    A predecessor that is NOT_APPLICABLE because of an applicability rule or the variant
    satisfies the dependency only once its own prerequisites are met: a step that does
    not apply must not unlock its successors ahead of the steps it would itself have
    waited for (C05.04 "fee payment" behind a not-applicable C05.03 still waits for
    C05.02). The blockers reported are then the real ones behind it.
    """
    preds = s.instances_of(dep.depends_on_task_id)
    if instance_key is not None and s.is_repeated(dep.depends_on_task_id):
        same_unit = [p for p in preds if p.instance_key == instance_key]
        preds = same_unit or preds
    blocking: list[str] = []
    for pred in preds:
        if not s.satisfies(pred, dep.dependency_type):
            blocking.append(dep.depends_on_task_id)
            continue
        key = (pred.task_id, pred.instance_key)
        if (
            pred.status is TaskStatus.NOT_APPLICABLE
            and pred.status_reason in _NEVER_DUE_REASONS
            and not _is_exception_edge(dep.dependency_type)
            and key not in seen
        ):
            blocking.extend(_blockers(s, pred, seen | {key}))
    return list(dict.fromkeys(blocking))


def _blockers(
    s: _Session, state: TaskInstanceState, seen: frozenset[TaskKey] = frozenset()
) -> list[str]:
    seen = seen | {(state.task_id, state.instance_key)}
    groups: dict[str, list[TaskDependencySpec]] = {}
    for dep in s.d.dependencies_of(state.task_id):
        groups.setdefault(dep.dependency_group or f"__{dep.depends_on_task_id}", []).append(dep)

    blocking: list[str] = []
    for rows in groups.values():
        active = [
            r
            for r in rows
            if not _is_failure_edge(r)
            and (r.condition is None or evaluate_expression(r.condition, s.context))
        ]
        if not active:
            continue
        results = [_dependency_blockers(s, r, state.instance_key, seen) for r in active]
        logic = rows[0].group_logic
        ok = (
            all(not found for found in results)
            if logic is GroupLogic.ALL
            else any(not found for found in results)
        )
        if not ok:
            for found in results:
                blocking.extend(found)

    prev = _previous_unit(state.instance_key) if state.instance_key is not None else None
    if prev is not None:  # chain units: floor_k waits for floor_{k-1}
        scope_tasks = _same_scope_tasks(s.d, state.task_id)
        is_entry = not any(
            dep.depends_on_task_id in scope_tasks for dep in s.d.dependencies_of(state.task_id)
        )
        # the first task of a unit waits for the whole previous unit; later tasks chain to
        # their own previous unit (and reach the rest through intra-unit dependencies)
        for task_id in scope_tasks if is_entry else (state.task_id,):
            prev_state = s.tasks.get((task_id, prev))
            if prev_state is not None and not s.satisfies(prev_state):
                blocking.append(f"{task_id}:{prev}")

    for hs in s.d.hard_stops:  # blocking hard stops: gate task must be satisfied first
        if hs.blocked_task_id == state.task_id and not all(
            s.satisfies(g) for g in s.instances_of(hs.task_id)
        ):
            blocking.append(hs.task_id)
    return list(dict.fromkeys(blocking))


def get_blocking_task_ids(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Sequence[TaskInstanceState],
    task_id: str,
    instance_key: str | None = None,
) -> tuple[str, ...]:
    """Task IDs currently preventing ``task_id`` from being READY (empty when ready).

    Unit chaining blockers are reported as ``"<task_id>:<previous instance_key>"``.
    """
    s = _Session(definition, instance_state, task_states, instance_state.updated_at, lambda: "")
    return tuple(_blockers(s, s.get(task_id, instance_key)))


def _gating_dependencies(definition: WorkflowDefinition, task_id: str) -> bool:
    """Whether ``task_id`` waits for another task to be completed or approved."""
    return any(
        (dep.dependency_type or "COMPLETION").strip().upper() not in ("EXCEPTION", "FAILURE")
        for dep in definition.dependencies_of(task_id)
    )


def _activators(definition: WorkflowDefinition, task_id: str) -> bool:
    """Whether an ACTIVATE outcome rule of another task targets ``task_id``."""
    return any(
        rule.action_code is ActionCode.ACTIVATE
        and rule.target_task_id == task_id
        and rule.task_id != task_id
        for rule in definition.outcome_rules
    )


def _trigger_sources(definition: WorkflowDefinition, task_id: str) -> frozenset[str]:
    return frozenset(t.source_task_id for t in definition.triggers_for(task_id) if t.source_task_id)


def _awaits_trigger(definition: WorkflowDefinition, task_id: str) -> bool:
    """Whether ``task_id`` starts out unavailable because an event has to start it.

    The ``task_triggers`` sheet says which tasks are started by an event (a delivery, a
    pour, a payment milestone falling due). The engine receives no such events. A
    trigger-driven task that waits for no other task would therefore be READY the moment
    the case is created: "Stage QC & milestone release" (C08.09) could be completed, and
    RELEASE_PAYMENT_MILESTONE emitted, on day 0. Such a task is held as AWAITING_TRIGGER
    until the earliest point the workbook itself allows (see :func:`_trigger_released`).

    Tasks with completion / approval dependencies are left to those dependencies, and
    remediation handlers stay dormant as before.
    """
    spec = definition.get_task(task_id)
    if spec.is_remediation or not definition.triggers_for(task_id):
        return False
    if _gating_dependencies(definition, task_id):
        return False
    return _activators(definition, task_id) or bool(_trigger_sources(definition, task_id))


#: statuses of a task on which work has begun (so an event "from" it can exist)
_BEGUN: Final = frozenset(
    {
        TaskStatus.IN_PROGRESS,
        TaskStatus.PENDING_APPROVAL,
        TaskStatus.COMPLETED,
        TaskStatus.WAIVED,
        TaskStatus.BLOCKED,
        TaskStatus.REMEDIATING,
    }
)


def _trigger_released(s: _Session, state: TaskInstanceState) -> bool:
    """Whether a task held as AWAITING_TRIGGER may now be judged by its dependencies.

    * An ACTIVATE outcome rule targets the task (C08.04 PASS -> C08.09): only that rule
      releases it (:func:`_activate`), never this check.
    * Otherwise: once a source task of one of its triggers has been started. This is the
      earliest moment the event can exist (concrete cannot be sampled before a pour
      starts); it is a lower bound, not the event itself. What exactly raises each
      event is a dataset-owner decision.
    """
    if _activators(s.d, state.task_id):
        return False
    return any(
        source.status in _BEGUN
        for source_id in _trigger_sources(s.d, state.task_id)
        for source in s.instances_of(source_id)
    )


def _recompute_readiness(s: _Session, *, emit: bool = True) -> None:
    for state in list(s.tasks.values()):
        if state.status is not TaskStatus.NOT_STARTED:
            continue
        if state.status_reason == AWAITING_TRIGGER and not _trigger_released(s, state):
            continue
        spec = s.spec(state.task_id)
        reason = READY if spec.is_remediation or not _blockers(s, state) else LOCKED
        if state.status_reason == reason:
            continue
        if emit:
            s.update(state, status_reason=reason, note="UNLOCKED" if reason == READY else "LOCKED")
        else:
            s.add(state.model_copy(update={"status_reason": reason}))


def _reapply_applicability(s: _Session) -> None:
    """After a context change, NOT_STARTED tasks whose applicability rules now fail become
    NOT_APPLICABLE. (Tasks are never resurrected here; use an ACTIVATE outcome.)"""
    for key, state in list(s.tasks.items()):
        if (
            state.status is not TaskStatus.NOT_STARTED
            or key in s.protected
            or s.spec(state.task_id).is_remediation
        ):
            continue
        res = evaluate_task_applicability(s.d, state.task_id, s.context, variant_code=s.variant)
        if not res.is_applicable:
            s.update(
                state,
                status=res.resulting_status or TaskStatus.NOT_APPLICABLE,
                status_reason=_na_reason(res.failed_rule_group_ids),
                note=res.reason,
            )


def _na_reason(failed_rule_group_ids: Sequence[str]) -> str:
    return "APPLICABILITY_RULE" if failed_rule_group_ids else "EXCLUDED_BY_VARIANT"


def _check_completion(s: _Session) -> None:
    if s.instance.current_status is not InstanceStatus.ACTIVE:
        return
    if s.tasks and all(s.d.is_terminal(t.status) for t in s.tasks.values()):
        s.instance = s.instance.model_copy(
            update={"current_status": InstanceStatus.COMPLETED, "completed_at": s.now}
        )
        s.emit_case("CASE_COMPLETED")


# ======================================================================================
# Initialisation
# ======================================================================================


def _default_id_factory() -> str:
    return uuid.uuid4().hex


def validate_definition(definition: WorkflowDefinition) -> tuple[str, ...]:
    """Load-time checks the contracts cannot do on their own: the dependency DAG is
    acyclic (ignoring conditional edges) and every ``task_exceptions`` row resolves to a
    known handling (its ``action``, the exception type's ``default_action``, ...).
    Returns the topological task order.

    Raises:
        CyclicDependencyError: the dependency graph has a cycle.
        WorkflowDefinitionError: an unknown exception action.
    """
    order = validate_dag(definition)
    for te in definition.task_exceptions:
        _exception_handling(definition, te)
    return order


def _store_variant_variable(
    definition: WorkflowDefinition, ctx: dict[str, Any], variant: str | None
) -> dict[str, Any]:
    """Write the resolved ``variant_code`` into ``workflows.variant_variable`` when the
    context does not set it (v3: a ``default`` route such as ROUTE_D is then visible to
    rules like ``project.approval_route IN [...]``). Skipped when the code is not a valid
    value of that variable."""
    selector = definition.workflow.variant_variable
    if variant is None or not selector:
        return ctx
    current = get_variable(ctx, selector)
    if current is not MISSING and current is not None:
        return ctx
    try:
        return validate_and_coerce_context(definition, set_variable(ctx, selector, variant))
    except VariableValidationError:
        return ctx


def _check_variant_matches_variable(
    definition: WorkflowDefinition, ctx: Mapping[str, Any], variant: str | None
) -> None:
    """Refuse a case whose ``variant_variable`` names one variant while ``variant_code``
    names another (``project.approval_route = ROUTE_A`` with ``variant_code = ROUTE_C``):
    the tasks would be judged by two different routes."""
    selector = definition.workflow.variant_variable
    known = {v.variant_code for v in definition.variants}
    if not selector or variant is None or variant not in known:
        return
    current = get_variable(ctx, selector)
    if current is MISSING or current is None:
        return
    if str(current).strip() in known and str(current).strip() != variant:
        raise VariableValidationError(
            f"{selector} is {str(current).strip()!r} but variant_code is {variant!r}: "
            "they must name the same variant",
            variable=selector,
            actual=str(current).strip(),
            expected=variant,
            code="VARIANT_MISMATCH",
        )


def initialize_workflow(
    definition: WorkflowDefinition,
    *,
    instance_id: str,
    customer_id: str,
    context: Mapping[str, Any],
    clock: Clock,
    total_budget: Decimal | int | str = Decimal("0"),
    variant_code: str | None = None,
    actor_user_id: str | None = None,
    actor_role_id: str | None = None,
    id_factory: IdFactory | None = None,
) -> TransitionResult:
    """Create a workflow instance and all task instances for a customer journey.

    Steps: validate the definition (DAG + exception actions); validate / coerce the
    context; resolve the variant; expand repeated tasks; evaluate applicability (excluded
    -> NOT_APPLICABLE, remediation -> dormant); compute READY / LOCKED; emit one creation
    event per task instance.
    """
    validate_definition(definition)
    now = ensure_utc(clock.now())
    ctx = validate_and_coerce_context(definition, context)
    known_variants = {v.variant_code for v in definition.variants}
    if variant_code is not None and known_variants and variant_code not in known_variants:
        raise VariableValidationError(
            f"Unknown variant_code {variant_code!r}",
            variable="variant_code",
            actual=variant_code,
            allowed_values=sorted(known_variants),
        )
    variant = variant_code or determine_variant(definition, ctx)
    wf = definition.workflow
    _check_variant_matches_variable(definition, ctx, variant)
    ctx = _store_variant_variable(definition, ctx, variant)
    instance = WorkflowInstanceState(
        instance_id=instance_id,
        workflow_id=wf.workflow_id,
        workflow_version=wf.workflow_version,
        customer_id=customer_id,
        current_status=InstanceStatus.ACTIVE,
        variant_code=variant,
        context_json=ctx,
        total_budget=total_budget,
        created_at=now,
        updated_at=now,
    )
    s = _Session(
        definition,
        instance,
        (),
        now,
        id_factory or _default_id_factory,
        actor_user_id,
        actor_role_id,
    )

    for task in definition.ordered_tasks():
        for key in _repeat_keys(definition, task, ctx):
            if task.is_remediation:
                status, reason = TaskStatus.NOT_APPLICABLE, DORMANT
            else:
                res = evaluate_task_applicability(
                    definition, task.task_id, ctx, variant_code=variant
                )
                if res.is_applicable:
                    status = TaskStatus.NOT_STARTED
                    held = _awaits_trigger(definition, task.task_id)
                    reason = AWAITING_TRIGGER if held else LOCKED
                else:
                    status = res.resulting_status or TaskStatus.NOT_APPLICABLE
                    reason = _na_reason(res.failed_rule_group_ids)
            s.add(
                TaskInstanceState(
                    task_instance_id=task_instance_id_for(instance_id, task.task_id, key),
                    instance_id=instance_id,
                    workflow_id=wf.workflow_id,
                    workflow_version=wf.workflow_version,
                    task_id=task.task_id,
                    status=status,
                    status_reason=reason,
                    assigned_role_id=_primary_role(definition, task.task_id),
                    instance_key=key,
                )
            )

    _recompute_readiness(s, emit=False)
    for state in s.tasks.values():
        s.emit(None, state, "CREATED")
    _check_completion(s)
    return s.result()


# ======================================================================================
# Hard stops
# ======================================================================================


def _gate_context(s: _Session, state: TaskInstanceState, request: ActionRequest) -> dict[str, Any]:
    return {
        **s.context,
        "task": {
            "task_id": state.task_id,
            "instance_key": state.instance_key,
            "result": (request.result or "PASS").upper(),
            "outcome_code": request.outcome_code,
        },
    }


def _waiver_granted(s: _Session, hs: HardStopSpec, approvals: Sequence[str]) -> bool:
    # the rule itself (ALL_REQUIRED or one role) lives in the definition, in one place
    return not s.d.waiver_roles_missing(hs.task_id, approvals)


def _is_gate_expression(definition: WorkflowDefinition, gate_condition: str | None) -> bool:
    """Whether ``gate_condition`` is a machine-checkable expression.

    The v3 workbook states most gates as prose (``Receipt``, ``Opinion = Clear``); those
    are descriptive and enforced by the gate task's own outcome rules. An expression is
    enforced when it parses and every variable it reads is declared in
    ``condition_variables`` (or is a ``task.*`` gate variable). Without a variable
    catalog every parseable expression is enforced.
    """
    if gate_condition is None or not gate_condition.strip():
        return False
    try:
        compiled = compile_expression(gate_condition)
    except RuleSyntaxError:
        return False
    if not definition.condition_variables:
        return True
    declared = {v.variable_name for v in definition.condition_variables}
    return all(
        name.startswith("task.") or name in declared or name.split(".")[0] in declared
        for name in compiled.variables
    )


def _check_gate_hard_stops(
    s: _Session, state: TaskInstanceState, request: ActionRequest
) -> list[str]:
    """Return IDs of hard stops waived for this completion; raise on violations."""
    ctx = _gate_context(s, state, request)
    waived: list[str] = []
    violated: list[HardStopSpec] = []
    for hs in s.d.hard_stops_for(state.task_id):
        if not _is_gate_expression(s.d, hs.gate_condition) or evaluate_expression(
            hs.gate_condition, ctx
        ):
            continue
        if hs.hard_stop_level is HardStopLevel.WAIVER_ONLY and _waiver_granted(
            s, hs, request.waiver_approvals
        ):
            waived.append(hs.hard_stop_id or hs.task_id)
        else:
            violated.append(hs)
    if violated:
        raise HardStopViolationError(
            f"Task {state.task_id} is blocked by hard stop(s): "
            f"{', '.join(str(h.hard_stop_id) for h in violated)}",
            task_id=state.task_id,
            hard_stop_ids=[str(h.hard_stop_id) for h in violated],
            reasons=[h.reason or f"gate_condition not met: {h.gate_condition}" for h in violated],
            details={
                "levels": [h.hard_stop_level.value for h in violated],
                "waiver_roles": {
                    str(h.hard_stop_id): sorted(s.d.waiver_roles_for(h.task_id)) for h in violated
                },
            },
        )
    return waived


def _check_blocking_hard_stops(s: _Session, state: TaskInstanceState) -> None:
    open_stops = [
        hs
        for hs in s.d.hard_stops
        if hs.blocked_task_id == state.task_id
        and not all(s.satisfies(g) for g in s.instances_of(hs.task_id))
    ]
    if open_stops:
        raise HardStopViolationError(
            f"Task {state.task_id} cannot start: gate task(s) "
            f"{', '.join(h.task_id for h in open_stops)} not satisfied",
            task_id=state.task_id,
            hard_stop_ids=[str(h.hard_stop_id) for h in open_stops],
            reasons=[h.reason or f"{h.task_id} must be completed first" for h in open_stops],
        )


# ======================================================================================
# Transition primitives
# ======================================================================================


def _invalid(
    state: TaskInstanceState, request: ActionRequest, message: str, **details: Any
) -> InvalidTransitionError:
    return InvalidTransitionError(
        message,
        task_id=state.task_id,
        current_status=state.status.value,
        action=request.action.value,
        details={
            "instance_key": state.instance_key,
            "status_reason": state.status_reason,
            **details,
        },
    )


def _require_status(
    state: TaskInstanceState, request: ActionRequest, allowed: Iterable[TaskStatus]
) -> None:
    allowed = tuple(allowed)
    if state.status not in allowed:
        raise _invalid(
            state,
            request,
            f"{request.action.value} not allowed for task {state.task_id} "
            f"in status {state.status.value}",
            allowed_statuses=[a.value for a in allowed],
        )


def _activate(s: _Session, state: TaskInstanceState, note: str) -> None:
    """Bring a task (back) into play as NOT_STARTED; readiness is recomputed later.

    Active tasks (started, remediating, blocked) are left alone. Re-activating finished
    work (COMPLETED / WAIVED, e.g. a remediation handler used twice) starts a new version.
    """
    key = (state.task_id, state.instance_key)
    s.protected.add(key)
    if state.status is TaskStatus.NOT_STARTED and state.status_reason == AWAITING_TRIGGER:
        # the workbook's ACTIVATE rule is the trigger: from here on dependencies decide
        s.update(state, note=note, status_reason=LOCKED)
        return
    if state.status not in (TaskStatus.NOT_APPLICABLE, TaskStatus.COMPLETED, TaskStatus.WAIVED):
        return
    rerun = state.status in (TaskStatus.COMPLETED, TaskStatus.WAIVED)
    s.update(
        state,
        note=note,
        status=TaskStatus.NOT_STARTED,
        status_reason=LOCKED,
        version_no=state.version_no + (1 if rerun else 0),
        started_at=None,
        due_at=None,
        completed_at=None,
    )


def _reopen(s: _Session, state: TaskInstanceState, note: str) -> None:
    """REOPEN_TASK: back to IN_PROGRESS as a new version."""
    s.update(
        state,
        note=note,
        status=TaskStatus.IN_PROGRESS,
        status_reason="REOPENED",
        version_no=state.version_no + 1,
        started_at=s.now,
        due_at=s.due_at(state.task_id),
        completed_at=None,
    )
    s.protected.add((state.task_id, state.instance_key))


def _reset(s: _Session, state: TaskInstanceState, note: str) -> None:
    """RESET_TASK: back to NOT_STARTED as a new version (readiness recomputed later)."""
    s.update(
        state,
        note=note,
        status=TaskStatus.NOT_STARTED,
        status_reason=LOCKED,
        version_no=state.version_no + 1,
        started_at=None,
        due_at=None,
        completed_at=None,
    )
    s.protected.add((state.task_id, state.instance_key))


def _targets(
    s: _Session, target_task_id: str | None, current: TaskInstanceState
) -> list[TaskInstanceState]:
    if target_task_id is None:
        return [current]
    units = s.instances_of(target_task_id)
    if current.instance_key is not None and s.is_repeated(target_task_id):
        same = [u for u in units if u.instance_key == current.instance_key]
        return same or units
    return units


# ======================================================================================
# Exceptions (task_exceptions)
# ======================================================================================


def _find_exception(s: _Session, task_id: str, code: str) -> TaskExceptionSpec:
    return s.d.get_task_exception(task_id, outcome_code=code)


def _exception_handling(
    definition: WorkflowDefinition, te: TaskExceptionSpec
) -> tuple[str, str | None]:
    """``(mode, token)`` for a task_exceptions row: mode is ``EX-F`` / ``EX-D`` / ``EX-R``
    / ``CANCEL``; token is the action token it came from (``None`` when derived from
    ``resulting_status``)."""
    sheet, row_ref = "task_exceptions", f"{te.task_id}/{te.exception_type_id}"
    token: str | None = None
    if te.action is not None:
        token = str(te.action)
    else:
        et = definition.get_exception_type(te.exception_type_id)
        if et is not None and et.default_action is not None:
            token, sheet, row_ref = str(et.default_action), "exception_types", et.exception_type_id
        elif te.exception_type_id.strip().upper() in _EXCEPTION_ACTIONS:
            token = te.exception_type_id.strip().upper()
    if token is not None:
        mode = _EXCEPTION_ACTIONS.get(token)
        if mode is None:
            raise WorkflowDefinitionError(
                f"Unknown exception action {token!r} for {te.task_id}/{te.exception_type_id} "
                f"(expected one of {', '.join(sorted(_EXCEPTION_ACTIONS))})",
                sheet=sheet,
                row_ref=row_ref,
                details={"action": token, "allowed": sorted(_EXCEPTION_ACTIONS)},
            )
        return mode, token
    match te.resulting_status:
        case TaskStatus.BLOCKED:
            return _EX_DELAY, None
        case TaskStatus.IN_PROGRESS | TaskStatus.NOT_STARTED:
            return _EX_REDO, None
        case _:
            return _EX_FIX, None


_OPEN_EXCEPTION_PREFIX: Final = {
    TaskStatus.REMEDIATING: "EXCEPTION:",
    TaskStatus.BLOCKED: "BLOCKED:",
}


def _open_exception(s: _Session, state: TaskInstanceState) -> TaskExceptionSpec | None:
    """The task_exceptions row behind a REMEDIATING / BLOCKED task, if any."""
    prefix = _OPEN_EXCEPTION_PREFIX.get(state.status)
    reason = state.status_reason or ""
    if prefix is None or not reason.startswith(prefix):
        return None
    try:
        return _find_exception(s, state.task_id, reason.removeprefix(prefix))
    except ExceptionDefinitionNotFoundError:
        return None


def _pending_handler_id(s: _Session, state: TaskInstanceState) -> str | None:
    """Handler task a REMEDIATING / BLOCKED task is waiting on (exception handler or a
    START_REMEDIATION target)."""
    te = _open_exception(s, state)
    if te is not None:
        return te.handler_task_id
    reason = state.status_reason or ""
    if state.status is TaskStatus.REMEDIATING and reason.startswith(_REMEDIATION_PREFIX):
        return reason.removeprefix(_REMEDIATION_PREFIX) or None
    return None


def _waiting_on(s: _Session, handler_task_id: str) -> list[TaskInstanceState]:
    return [
        t
        for t in s.tasks.values()
        if t.status in (TaskStatus.REMEDIATING, TaskStatus.BLOCKED)
        and _pending_handler_id(s, t) == handler_task_id
    ]


def _resume(s: _Session, state: TaskInstanceState, te: TaskExceptionSpec | None, note: str) -> None:
    resume_id = te.resume_task_id if te and te.resume_task_id else state.task_id
    if resume_id == state.task_id:
        s.update(
            state,
            note=note,
            status=TaskStatus.IN_PROGRESS,
            status_reason="RESUMED",
            version_no=state.version_no + 1,
            started_at=state.started_at or s.now,
            completed_at=None,
        )
        return
    for target in _targets(s, resume_id, state):
        _reopen(s, target, note)
    _reset(s, state, note)


def _lift(s: _Session, state: TaskInstanceState, te: TaskExceptionSpec | None, note: str) -> None:
    """Take a REMEDIATING / BLOCKED task out of its exception."""
    if state.status is TaskStatus.REMEDIATING:
        _resume(s, state, te, note)
    elif te and te.resume_task_id and te.resume_task_id != state.task_id:
        _resume(s, state, te, note)  # hand back to resume_task_id
    elif state.started_at is not None:
        s.update(state, note=note, status=TaskStatus.IN_PROGRESS, status_reason="RESUMED")
    else:  # never started: back to NOT_STARTED, readiness recomputed (READY / LOCKED)
        s.update(state, note=note, status=TaskStatus.NOT_STARTED, status_reason=LOCKED)


def _auto_resume_after_handler(s: _Session, handler: TaskInstanceState) -> None:
    """A REMEDIATING task (EX-F or START_REMEDIATION) resumes once its handler is done.
    (EX-D delays are lifted explicitly with RESOLVE_EXCEPTION / RESUME_ORIGIN_TASK.)"""
    if not all(s.satisfies(h) for h in s.instances_of(handler.task_id)):
        return
    for waiting in _waiting_on(s, handler.task_id):
        if waiting.status is TaskStatus.REMEDIATING:
            _resume(s, waiting, _open_exception(s, waiting), f"HANDLER_DONE:{handler.task_id}")


# ======================================================================================
# Outcome rules
# ======================================================================================


def _activate_targets(s: _Session, targets: Iterable[TaskInstanceState], note: str) -> None:
    for target in targets:
        if not s.d.is_terminal(target.status) or target.status in (
            TaskStatus.NOT_APPLICABLE,
            TaskStatus.COMPLETED,
            TaskStatus.WAIVED,
        ):
            _activate(s, target, note)


def _fresh(s: _Session, state: TaskInstanceState) -> TaskInstanceState:
    return s.tasks[(state.task_id, state.instance_key)]


def _start_remediation(
    s: _Session, origin: TaskInstanceState, handler_task_id: str, note: str
) -> None:
    _activate_targets(s, _targets(s, handler_task_id, origin), note)
    origin = _fresh(s, origin)
    if origin.status in (TaskStatus.REMEDIATING, TaskStatus.BLOCKED, TaskStatus.CANCELLED):
        return
    rerun = origin.status in (TaskStatus.COMPLETED, TaskStatus.WAIVED)
    s.update(
        origin,
        note=note,
        status=TaskStatus.REMEDIATING,
        status_reason=f"{_REMEDIATION_PREFIX}{handler_task_id}",
        version_no=origin.version_no + (1 if rerun else 0),
        started_at=origin.started_at or s.now,
        completed_at=None,
    )
    s.protected.add((origin.task_id, origin.instance_key))


def _change_variant(s: _Session, code: str | None, note: str) -> None:
    known = {v.variant_code for v in s.d.variants}
    if code is not None and known and code not in known:
        raise VariableValidationError(
            f"Unknown variant_code {code!r}",
            variable="variant_code",
            actual=code,
            allowed_values=sorted(known),
        )
    old = s.instance.variant_code
    if code == old:
        return
    s.instance = s.instance.model_copy(update={"variant_code": code})
    s.emit_case(f"VARIANT_CHANGED:{old}->{code}:{note}")
    for state in list(s.tasks.values()):  # bring back tasks the old variant excluded
        if state.status is TaskStatus.NOT_APPLICABLE and state.status_reason == (
            "EXCLUDED_BY_VARIANT"
        ):
            res = evaluate_task_applicability(s.d, state.task_id, s.context, variant_code=code)
            if res.is_applicable:
                s.update(state, note=note, status=TaskStatus.NOT_STARTED, status_reason=LOCKED)
    s.context_changed = True  # re-check applicability of NOT_STARTED tasks


def _deny_skip(
    s: _Session, state: TaskInstanceState, request: ActionRequest, rule_id: str, reason: str
) -> SkipNotAllowedError:
    return SkipNotAllowedError(
        f"{request.action.value} of task {state.task_id} denied by outcome rule {rule_id}",
        task_id=state.task_id,
        current_status=state.status.value,
        action=request.action.value,
        reason=reason,
        details={"rule_id": rule_id},
    )


_EXTERNAL_ONLY: Final = frozenset(
    {
        ActionCode.ESCALATE,
        ActionCode.CREATE_NEXT_INSTANCE,
        ActionCode.RELEASE_PAYMENT_MILESTONE,
        ActionCode.FREEZE_PAYMENT_MILESTONE,
    }
)


def _run_outcome_rules(
    s: _Session, state: TaskInstanceState, request: ActionRequest, result: str
) -> None:
    ctx = {
        **s.context,
        "task": {
            "task_id": state.task_id,
            "instance_key": state.instance_key,
            "result": result,
            "outcome_code": request.outcome_code,
            "action": request.action.value,
        },
    }
    actions = evaluate_outcome_rules(s.d, state.task_id, ctx)
    if not actions:
        return
    s.set_context(_strip_task_vars(actions[-1].updated_context))
    skipping = request.action in _SKIP_ACTIONS
    for a in actions:
        note = f"OUTCOME_RULE:{a.rule_id}"
        if a.forced_not_applicable:
            for target in _targets(s, a.target_task_id, state):
                if target.status in (TaskStatus.NOT_STARTED, TaskStatus.BLOCKED):
                    s.update(
                        target,
                        note=note,
                        status=TaskStatus.NOT_APPLICABLE,
                        status_reason=f"GUARD_FALSE:{a.rule_id}",
                    )
            continue
        if not a.should_execute_action:
            continue
        code = a.action_code
        current = _fresh(s, state)
        targets = [_fresh(s, t) for t in _targets(s, a.target_task_id, current)]
        match code:
            case ActionCode.ACTIVATE | ActionCode.APPLY_RECOVERY | ActionCode.CHANGE_REQUEST:
                if a.target_task_id:
                    _activate_targets(s, targets, note)
            case ActionCode.REOPEN_TASK:
                for target in targets:
                    _reopen(s, _fresh(s, target), note)
            case ActionCode.RESET_TASK:
                for target in targets:
                    _reset(s, _fresh(s, target), note)
            case ActionCode.SET_NOT_APPLICABLE:
                for target in targets:
                    if target.status in (TaskStatus.NOT_STARTED, TaskStatus.BLOCKED):
                        s.update(
                            target,
                            note=note,
                            status=TaskStatus.NOT_APPLICABLE,
                            status_reason=f"SET_NOT_APPLICABLE:{a.rule_id}",
                        )
            case ActionCode.START_REMEDIATION:
                if not a.target_task_id:
                    raise WorkflowDefinitionError(
                        f"Outcome rule {a.rule_id}: START_REMEDIATION needs target_task_id "
                        "(the remediation handler)",
                        sheet="outcome_rules",
                        row_ref=a.rule_id,
                    )
                _start_remediation(s, current, a.target_task_id, note)
            case ActionCode.RESUME_ORIGIN_TASK:
                origins = targets if a.target_task_id else _waiting_on(s, current.task_id)
                for origin in origins:
                    origin = _fresh(s, origin)
                    if origin.status in (TaskStatus.REMEDIATING, TaskStatus.BLOCKED):
                        _lift(s, origin, _open_exception(s, origin), note)
            case ActionCode.BLOCK_TASK | ActionCode.AWAIT_DOCUMENT:
                prefix = "BLOCKED" if code is ActionCode.BLOCK_TASK else "AWAITING_DOCUMENT"
                for target in targets:
                    if target.status in (
                        TaskStatus.NOT_STARTED,
                        TaskStatus.IN_PROGRESS,
                        TaskStatus.PENDING_APPROVAL,
                    ):
                        s.update(
                            target,
                            note=note,
                            status=TaskStatus.BLOCKED,
                            status_reason=f"{prefix}:{a.rule_id}",
                        )
            case ActionCode.SET_VARIANT:
                if a.set_variable is not None or a.set_value is None:
                    new_code = determine_variant(s.d, s.context)
                else:
                    new_code = str(a.set_value)
                _change_variant(s, new_code, note)
            case ActionCode.DENY_SKIP:
                if skipping:
                    raise _deny_skip(s, current, request, a.rule_id, "DENIED_BY_RULE")
            case ActionCode.REQUEST_WAIVER:
                if skipping and not request.waiver_approvals:
                    raise _deny_skip(s, current, request, a.rule_id, "WAIVER_REQUIRED")
                if not skipping:
                    s.request_external(
                        code, current, rule_id=a.rule_id, target_task_id=a.target_task_id
                    )
            case ActionCode.CANCEL_CASE:
                s.close_case(InstanceStatus.CANCELLED, note)
                return
            case ActionCode.CLOSE_INSTANCE:
                for target in _targets(s, a.target_task_id, current):
                    if not s.d.is_terminal(target.status):
                        s.update(
                            target,
                            note=note,
                            status=TaskStatus.COMPLETED,
                            status_reason=f"CLOSE_INSTANCE:{a.rule_id}",
                            completed_at=s.now,
                        )
            case ActionCode.CLOSE_WORKFLOW:
                s.close_case(InstanceStatus.COMPLETED, f"{code.value}:{a.rule_id}")
                return
            case _ if code in _EXTERNAL_ONLY:
                s.request_external(
                    code, current, rule_id=a.rule_id, target_task_id=a.target_task_id
                )
            case _:  # pragma: no cover - every ActionCode is handled above
                raise WorkflowDefinitionError(
                    f"Outcome rule {a.rule_id}: action_code {code} "
                    "is not executable by the state machine",
                    sheet="outcome_rules",
                    row_ref=a.rule_id,
                )


# ======================================================================================
# Action handlers
# ======================================================================================


def _require_unlocked(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    """Reject actions on a NOT_STARTED task whose dependencies are not yet satisfied."""
    if state.status is not TaskStatus.NOT_STARTED or s.spec(state.task_id).is_remediation:
        return
    blockers = _blockers(s, state)
    if blockers:
        raise _invalid(
            state,
            request,
            f"{request.action.value} not allowed: task {state.task_id} "
            f"is locked by {', '.join(blockers)}",
            blocked_by=blockers,
        )


def _do_start(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    _require_status(state, request, (TaskStatus.NOT_STARTED,))
    _check_blocking_hard_stops(s, state)
    _require_unlocked(s, state, request)
    s.update(
        state,
        note=request.note,
        status=TaskStatus.IN_PROGRESS,
        status_reason="STARTED",
        started_at=s.now,
        due_at=s.due_at(state.task_id),
    )


def _do_submit(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    _require_status(state, request, (TaskStatus.IN_PROGRESS,))
    if not s.spec(state.task_id).approval_required:
        raise _invalid(
            state, request, f"Task {state.task_id} does not require approval; use COMPLETE"
        )
    s.update(
        state,
        note=request.note,
        status=TaskStatus.PENDING_APPROVAL,
        status_reason="AWAITING_APPROVAL",
    )


def _do_complete(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    spec = s.spec(state.task_id)
    result = (request.result or "PASS").strip().upper()
    if result != "PASS":
        raise _invalid(
            state, request, f"COMPLETE requires result PASS (got {result}); use FAIL", result=result
        )
    if spec.approval_required:
        if state.status is not TaskStatus.PENDING_APPROVAL:
            raise _invalid(
                state, request, f"Task {state.task_id} requires approval: SUBMIT_FOR_APPROVAL first"
            )
    else:
        _require_status(
            state,
            request,
            (TaskStatus.IN_PROGRESS, TaskStatus.NOT_STARTED, TaskStatus.PENDING_APPROVAL),
        )
        if state.status is TaskStatus.NOT_STARTED:  # quick tick-off of a READY task
            _do_start(
                s, state, request.model_copy(update={"action": TaskAction.START, "note": None})
            )
            state = s.get(state.task_id, state.instance_key)

    waived = _check_gate_hard_stops(s, state, request)
    state = s.update(
        state,
        note=request.note or (f"HARD_STOP_WAIVED:{','.join(waived)}" if waived else None),
        status=TaskStatus.COMPLETED,
        status_reason="COMPLETED_WITH_WAIVER" if waived else "COMPLETED",
        completed_at=s.now,
        started_at=state.started_at or s.now,
    )
    _auto_resume_after_handler(s, state)
    _run_outcome_rules(s, state, request, result)


def _do_skip(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    _require_status(
        state, request, (TaskStatus.NOT_STARTED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED)
    )
    _require_unlocked(s, state, request)
    spec = s.spec(state.task_id)
    absolute = [
        str(h.hard_stop_id)
        for h in s.d.hard_stops_for(state.task_id)
        if h.hard_stop_level is HardStopLevel.ABSOLUTE
    ]
    if absolute:
        raise HardStopViolationError(
            f"Task {state.task_id} is an ABSOLUTE hard-stop gate and cannot be skipped",
            task_id=state.task_id,
            hard_stop_ids=absolute,
        )
    policy = _effective_skip_policy(s.d, spec, s.variant)
    common = {
        "task_id": state.task_id,
        "current_status": state.status.value,
        "action": request.action.value,
    }
    # a WAIVER_ONLY gate is passed only with its recorded waiver, whatever the skip policy
    unwaived = [
        str(h.hard_stop_id)
        for h in s.d.hard_stops_for(state.task_id)
        if h.hard_stop_level is HardStopLevel.WAIVER_ONLY
        and not _waiver_granted(s, h, request.waiver_approvals)
    ]
    if unwaived and policy is not SkipPolicy.NOT_ALLOWED:
        raise SkipNotAllowedError(
            f"Task {state.task_id} is a WAIVER_ONLY hard-stop gate and can only be skipped "
            "with a recorded waiver approval",
            reason="WAIVER_REQUIRED",
            details={"hard_stop_ids": unwaived},
            **common,
        )
    match policy:
        case SkipPolicy.NOT_ALLOWED:
            raise SkipNotAllowedError(
                f"Task {state.task_id} cannot be skipped (skip_policy NOT_ALLOWED)",
                reason="SKIP_POLICY_NOT_ALLOWED",
                details={"mandatory_status": spec.mandatory_status.value},
                **common,
            )
        case SkipPolicy.WITH_WAIVER:
            if not request.waiver_approvals:
                raise SkipNotAllowedError(
                    f"Task {state.task_id} can only be skipped with a recorded waiver approval",
                    reason="WAIVER_REQUIRED",
                    details={"risk_if_skipped": spec.risk_if_skipped},
                    **common,
                )
            new_status, reason = TaskStatus.WAIVED, "SKIPPED_WITH_WAIVER"
        case SkipPolicy.NOT_APPLICABLE_ONLY:
            new_status, reason = TaskStatus.NOT_APPLICABLE, "SKIPPED"
        case _:
            new_status, reason = TaskStatus.WAIVED, "SKIPPED"
    state = s.update(state, note=request.note, status=new_status, status_reason=reason)
    _auto_resume_after_handler(s, state)
    _run_outcome_rules(s, state, request, "PASS")


def _do_waive(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    _require_status(
        state, request, (TaskStatus.NOT_STARTED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED)
    )
    spec = s.spec(state.task_id)
    policy_ok = _effective_skip_policy(s.d, spec, s.variant) is SkipPolicy.WITH_WAIVER and bool(
        request.waiver_approvals
    )
    hs_ok = any(
        hs.waiver_allowed and _waiver_granted(s, hs, request.waiver_approvals)
        for hs in s.d.hard_stops_for(state.task_id)
    )
    if not (policy_ok or hs_ok):
        raise SkipNotAllowedError(
            f"Task {state.task_id} cannot be waived (needs skip_policy WITH_WAIVER "
            "or a waivable hard stop, "
            "plus a recorded waiver approval)",
            task_id=state.task_id,
            current_status=state.status.value,
            action=request.action.value,
            reason="WAIVE_NOT_PERMITTED",
        )
    state = s.update(state, note=request.note, status=TaskStatus.WAIVED, status_reason="WAIVED")
    _auto_resume_after_handler(s, state)
    _run_outcome_rules(s, state, request, "PASS")


def _do_report_issue(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    allowed = [TaskStatus.IN_PROGRESS, TaskStatus.PENDING_APPROVAL]
    if request.action is TaskAction.REPORT_ISSUE:
        allowed.append(TaskStatus.NOT_STARTED)
    _require_status(state, request, allowed)
    _require_unlocked(s, state, request)
    code = request.outcome_code or ""
    te = _find_exception(s, state.task_id, code)
    note = request.note or f"{request.action.value}:{code}"
    mode, token = _exception_handling(s.d, te)
    match mode:
        case "EX-F":
            s.update(
                state, note=note, status=TaskStatus.REMEDIATING, status_reason=f"EXCEPTION:{code}"
            )
            _activate_handler(s, te, state)
        case "EX-R":
            if token == ActionCode.RESET_TASK:
                _reset(s, state, f"RESET:{code}")
            else:
                _reopen(s, state, f"REOPENED:{code}")
        case "EX-D":  # external / client delay or document hold
            s.update(state, note=note, status=TaskStatus.BLOCKED, status_reason=f"BLOCKED:{code}")
            _activate_handler(s, te, state)
        case _:  # CANCEL_CASE
            s.close_case(InstanceStatus.CANCELLED, note)
            return
    if token in (ActionCode.ESCALATE, ActionCode.CHANGE_REQUEST):
        s.request_external(
            ActionCode(token),
            s.get(state.task_id, state.instance_key),
            target_task_id=te.handler_task_id,
            role_id=te.escalation_role_id,
            value=code,
        )
    _run_outcome_rules(s, s.get(state.task_id, state.instance_key), request, "FAIL")


def _activate_handler(s: _Session, te: TaskExceptionSpec, state: TaskInstanceState) -> None:
    if te.handler_task_id:
        for handler in _targets(s, te.handler_task_id, state):
            _activate(s, handler, f"HANDLER_FOR:{state.task_id}")


def _unfinished_handler(s: _Session, state: TaskInstanceState) -> str | None:
    """Handler task ``state`` still waits on (some instance not yet satisfied), else None.

    Single source for both :func:`_do_resolve` and :func:`allowed_actions`, so the UI is
    never offered a RESOLVE_EXCEPTION the engine would refuse.
    """
    handler_id = _pending_handler_id(s, state)
    # a task named as its own handler has no separate handler task to wait for: waiting
    # for itself could never end (41 task_exceptions rows of WF_TN_NEWRES are written so)
    if not handler_id or handler_id == state.task_id:
        return None
    if any(not s.satisfies(h) for h in s.instances_of(handler_id)):
        return handler_id
    return None


def _resolve_can_be_offered(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    state: TaskInstanceState,
    task_states: Sequence[TaskInstanceState] | None,
) -> bool:
    """Whether a UI may offer RESOLVE_EXCEPTION for ``state``: only when
    :func:`_do_resolve` would accept it. Fails closed: a handler task that cannot be
    seen (no task list, or a list without it) counts as unfinished."""
    known = (state,) if task_states is None else task_states
    s = _Session(definition, instance_state, known, instance_state.updated_at, str)
    handler_id = _pending_handler_id(s, state)
    if not handler_id or handler_id == state.task_id:
        return True  # nothing to wait for: the same answer _unfinished_handler gives
    if task_states is None or not s.instances_of(handler_id):
        return False
    return _unfinished_handler(s, state) is None


def _do_resolve(s: _Session, state: TaskInstanceState, request: ActionRequest) -> None:
    _require_status(state, request, (TaskStatus.REMEDIATING, TaskStatus.BLOCKED))
    note = request.note or "EXCEPTION_RESOLVED"
    te = _open_exception(s, state)
    handler_id = _unfinished_handler(s, state)
    if handler_id:
        raise _invalid(
            state,
            request,
            f"Handler task {handler_id} must be completed before resolving",
            handler_task_id=handler_id,
        )
    _lift(s, state, te, note)


_HANDLERS: Final[dict[TaskAction, Callable[[_Session, TaskInstanceState, ActionRequest], None]]] = {
    TaskAction.START: _do_start,
    TaskAction.SUBMIT_FOR_APPROVAL: _do_submit,
    TaskAction.COMPLETE: _do_complete,
    TaskAction.SKIP: _do_skip,
    TaskAction.WAIVE: _do_waive,
    TaskAction.FAIL: _do_report_issue,
    TaskAction.REPORT_ISSUE: _do_report_issue,
    TaskAction.RESOLVE_EXCEPTION: _do_resolve,
}


# ======================================================================================
# Public entry point
# ======================================================================================


def apply_action(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_states: Sequence[TaskInstanceState],
    action: ActionRequest,
    clock: Clock,
    *,
    id_factory: IdFactory | None = None,
) -> TransitionResult:
    """Apply one action and cascade its effects.

    Order: context updates (deep-merged) -> action handler (hard stops, skip policy, exceptions) ->
    outcome rules (all matching, by priority) -> applicability re-check (if context
    changed) -> READY / LOCKED recomputation across the DAG -> case completion.

    Raises:
        WorkflowDefinitionError: definition does not match the instance.
        InvalidTransitionError: case not ACTIVE, wrong status, locked, version conflict.
        SkipNotAllowedError / HardStopViolationError / ExceptionDefinitionNotFoundError.
        TaskNotFoundError / VariableValidationError.
    """
    if definition.key != (instance_state.workflow_id, instance_state.workflow_version):
        raise WorkflowDefinitionError(
            f"Definition {definition.key} does not match instance "
            f"{instance_state.workflow_id}@{instance_state.workflow_version}"
        )
    if instance_state.current_status is not InstanceStatus.ACTIVE:
        raise InvalidTransitionError(
            f"Case {instance_state.instance_id} is {instance_state.current_status.value}",
            code="CASE_NOT_ACTIVE",
            action=action.action.value,
            task_id=action.task_id,
        )

    s = _Session(
        definition,
        instance_state,
        task_states,
        ensure_utc(clock.now()),
        id_factory or _default_id_factory,
        action.actor_user_id,
        action.actor_role_id,
    )
    if action.context_updates:  # deep merge: nested updates keep sibling keys
        merged = validate_and_coerce_context(
            definition, merge_context(s.context, action.context_updates)
        )
        # repeated task instances (floor_1 .. floor_n) are created once, at initialisation
        for task in definition.ordered_tasks():
            # The 1..MAX_REPEAT_UNITS range is checked only for a count this request
            # supplies or changes. A count stored before the limit existed is read as it
            # is, so it does not make every unrelated update of that case fail.
            variable = _repeat_variable(definition, task)
            supplied = variable is not None and get_variable(merged, variable) != get_variable(
                s.context, variable
            )
            if _repeat_keys(definition, task, merged, strict=supplied) != _repeat_keys(
                definition, task, s.context, strict=False
            ):
                raise VariableValidationError(
                    f"The number of repeated units of task {task.task_id} cannot change "
                    "after the case is created",
                    code="REPEAT_COUNT_FIXED",
                    details={"task_id": task.task_id},
                )
        s.set_context(merged)

    if action.action is TaskAction.CANCEL:
        s.close_case(InstanceStatus.CANCELLED, action.note or "CANCELLED")
        return s.result()

    state = s.get(action.task_id or "", action.instance_key)
    if action.expected_version_no is not None and action.expected_version_no != state.version_no:
        raise InvalidTransitionError(
            f"Version conflict on {state.task_id}: expected {action.expected_version_no}, "
            f"found {state.version_no}",
            code="VERSION_CONFLICT",
            task_id=state.task_id,
            current_status=state.status.value,
            action=action.action.value,
        )
    if state.status is TaskStatus.NOT_STARTED and state.status_reason == AWAITING_TRIGGER:
        raise InvalidTransitionError(
            f"{action.action.value} not allowed: task {state.task_id} is waiting for the "
            "event that starts it",
            code="AWAITING_TRIGGER",
            task_id=state.task_id,
            current_status=state.status.value,
            action=action.action.value,
        )

    _HANDLERS[action.action](s, state, action)

    if s.instance.current_status is InstanceStatus.ACTIVE:
        if s.context_changed:
            _reapply_applicability(s)
        _recompute_readiness(s)
        _check_completion(s)
    return s.result()


# ======================================================================================
# UI helper
# ======================================================================================


def allowed_actions(
    definition: WorkflowDefinition,
    instance_state: WorkflowInstanceState,
    task_state: TaskInstanceState,
    task_states: Sequence[TaskInstanceState] | None = None,
) -> tuple[TaskAction, ...]:
    """Actions a UI may offer for ``task_state`` (final checks still happen in
    :func:`apply_action`, e.g. hard-stop gates and waiver approvals).

    Pass the case's full ``task_states`` (as :func:`project_todo_list` does) so that
    RESOLVE_EXCEPTION is offered once the exception's handler task is finished (or when
    there is no handler). It is never offered on a guess: without ``task_states``, or with
    a list that does not hold the handler task, the handler cannot be inspected and
    RESOLVE_EXCEPTION is left out. An exception with no separate handler task needs no
    list and is offered either way.
    """
    if instance_state.current_status is not InstanceStatus.ACTIVE:
        return ()
    if (
        task_state.status is TaskStatus.NOT_STARTED
        and task_state.status_reason == AWAITING_TRIGGER
    ):
        return ()  # nothing can be done to a task whose starting event has not happened
    spec = definition.get_task(task_state.task_id)
    policy = _effective_skip_policy(definition, spec, instance_state.variant_code)
    can_skip = policy is not SkipPolicy.NOT_ALLOWED and not any(
        h.hard_stop_level is HardStopLevel.ABSOLUTE for h in definition.hard_stops_for(spec.task_id)
    )
    can_waive = policy is SkipPolicy.WITH_WAIVER or any(
        h.waiver_allowed for h in definition.hard_stops_for(spec.task_id)
    )
    has_exceptions = bool(definition.exceptions_for(spec.task_id))
    out: list[TaskAction] = []
    match task_state.status:
        case TaskStatus.NOT_STARTED if task_state.status_reason == READY:
            out.append(TaskAction.START)
            if not spec.approval_required:
                out.append(TaskAction.COMPLETE)
        case TaskStatus.IN_PROGRESS:
            out.append(
                TaskAction.SUBMIT_FOR_APPROVAL if spec.approval_required else TaskAction.COMPLETE
            )
            if has_exceptions:
                out.append(TaskAction.FAIL)
        case TaskStatus.PENDING_APPROVAL:
            out.append(TaskAction.COMPLETE)
            if has_exceptions:
                out.append(TaskAction.FAIL)
        case TaskStatus.REMEDIATING | TaskStatus.BLOCKED:
            if _resolve_can_be_offered(definition, instance_state, task_state, task_states):
                out.append(TaskAction.RESOLVE_EXCEPTION)
    locked = task_state.status is TaskStatus.NOT_STARTED and task_state.status_reason != READY
    if task_state.status in (TaskStatus.NOT_STARTED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED):
        if can_skip and not locked:
            out.append(TaskAction.SKIP)
        if can_waive:
            out.append(TaskAction.WAIVE)
    # REPORT_ISSUE: a READY task can flag an issue before starting (started tasks use FAIL)
    if has_exceptions and task_state.status is TaskStatus.NOT_STARTED and not locked:
        out.append(TaskAction.REPORT_ISSUE)
    return tuple(out)
