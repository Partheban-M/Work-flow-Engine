"""Shared data contracts for the INIHOME Workflow Engine.

These frozen Pydantic v2 models are the ONLY interface between:

* the **core** engine (``rule_evaluator``, ``state_machine``, ``metrics_calculator``,
  ``todo_projector``) — pure functions that take and return these models;
* the **dataset loader** (Developer 2) — builds a :class:`WorkflowDefinition` from the
  ``INIHOME Workflow Engine - Common Schema (Construction + Purchase) v3.xlsx`` workbook;
* the **DB / API layers** (Developer 2) — persist runtime state and serve UI outputs.

Sections
    1. Enums
    2. Field types & base models
    3. Blueprint definition models (one per v3 sheet) + :class:`WorkflowDefinition`
    4. Runtime state & event models
    5. Dashboard / To-Do output models

Conventions
    * All models are frozen and reject unknown fields (``extra="forbid"``). Collections are
      ``tuple`` so instances are deeply immutable; derive new state with ``model_copy``.
    * Money is ``Decimal`` (2 dp, no NaN/Inf). Timestamps are timezone-aware datetimes.
    * Empty strings (blank Excel cells) are normalised to ``None`` before validation.
    * Numeric cells are coerced to ``str`` for ID / code columns (e.g. ``workflow_version``
      read from Excel as ``3``).

Column provenance
    Definition models follow the v3 workbook headers (validated by Developer 2 against
    ``INIHOME Workflow Engine - Common Schema (Construction + Purchase) v3.xlsx``). Where a
    v3 sheet leaves a natural key blank it is derived (``hard_stop_id``,
    ``checklist_item_id``, ``document_id``). Models still marked ``PROVISIONAL`` were not
    part of that review; ``extra="forbid"`` flags any header mismatch loudly.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from functools import cached_property
from typing import Annotated, Any, ClassVar, Self

from pydantic import (
    AfterValidator,
    AliasChoices,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from .errors import ExceptionDefinitionNotFoundError, TaskNotFoundError, WorkflowDefinitionError

__all__ = [
    # enums
    "TaskStatus",
    "ActionCode",
    "ACTION_CODE_ALIASES",
    "TaskAction",
    "MandatoryStatus",
    "SkipPolicy",
    "GroupLogic",
    "RuleOperator",
    "HardStopLevel",
    "ExceptionSeverity",
    "TodoGroup",
    "InstanceStatus",
    "VariableDataType",
    "ExceptionInstanceStatus",
    "TERMINAL_TASK_STATUSES",
    "DEPENDENCY_SATISFYING_STATUSES",
    "ENGINE_SCOPE",
    # field types
    "Money",
    "SignedMoney",
    "Days",
    "Percent",
    "OpenPercent",
    "UtcDatetime",
    # definition models
    "WorkflowSpec",
    "PhaseSpec",
    "TaskSpec",
    "TaskDependencySpec",
    "ApplicabilityRuleSpec",
    "OutcomeRuleSpec",
    "RoleSpec",
    "TaskRoleSpec",
    "WorkflowRoleMapSpec",
    "ExceptionTypeSpec",
    "TaskExceptionSpec",
    "StatusSpec",
    "VariantSpec",
    "TaskVariantSpec",
    "HardStopSpec",
    "HardStopWaiverRoleSpec",
    "TaskChecklistSpec",
    "TaskDocumentSpec",
    "TaskTriggerSpec",
    "RepeatRuleSpec",
    "ConditionVariableSpec",
    "ActionCodeSpec",
    "StatusMappingSpec",
    "WorkflowDefinition",
    # runtime models
    "WorkflowInstanceState",
    "TaskInstanceState",
    "ExpenseEntry",
    "StatusHistoryEvent",
    "ExceptionInstanceState",
    "ExternalAction",
    "TransitionResult",
    # output models
    "ChecklistItem",
    "RequiredDocument",
    "PhaseMetrics",
    "DashboardMetrics",
    "TodoItem",
    "TodoList",
]


# ======================================================================================
# 1. Enums
# ======================================================================================


class TaskStatus(StrEnum):
    """Task status codes (v3 ``statuses`` sheet).

    There is no LOCKED/UNLOCKED status: a ``NOT_STARTED`` task is *actionable* when its
    dependencies are satisfied and *upcoming/locked* otherwise (derived by the engine).
    ``CANCELLED`` is terminal but does not satisfy dependencies (the work never happened);
    the engine sets it on every open task when the case is cancelled or closed.
    """

    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    REMEDIATING = "REMEDIATING"
    WAIVED = "WAIVED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    CANCELLED = "CANCELLED"


#: Statuses after which no further work is expected on the task (defaults; the ``statuses``
#: sheet's ``is_terminal`` column is authoritative when present).
TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.WAIVED, TaskStatus.NOT_APPLICABLE, TaskStatus.CANCELLED}
)

#: Statuses that satisfy a downstream dependency (defaults; the ``statuses`` sheet's
#: ``satisfies_dependency`` column is authoritative when present).
DEPENDENCY_SATISFYING_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.COMPLETED, TaskStatus.WAIVED, TaskStatus.NOT_APPLICABLE}
)


class ActionCode(StrEnum):
    """Action tokens from the v3 ``action_codes`` sheet (all 20 rows).

    Used in ``outcome_rules.action_code``, ``task_exceptions.action`` and
    ``exception_types.default_action``. Parsing is case-insensitive and accepts a few legacy
    spellings (``REOPEN`` -> ``REOPEN_TASK``, ``MARK_NOT_APPLICABLE`` ->
    ``SET_NOT_APPLICABLE``, ...); see :data:`ACTION_CODE_ALIASES`.
    """

    # task lifecycle
    ACTIVATE = "ACTIVATE"
    REOPEN_TASK = "REOPEN_TASK"
    RESET_TASK = "RESET_TASK"
    SET_NOT_APPLICABLE = "SET_NOT_APPLICABLE"
    # exceptions / remediation
    START_REMEDIATION = "START_REMEDIATION"
    RESUME_ORIGIN_TASK = "RESUME_ORIGIN_TASK"
    BLOCK_TASK = "BLOCK_TASK"
    AWAIT_DOCUMENT = "AWAIT_DOCUMENT"
    ESCALATE = "ESCALATE"
    APPLY_RECOVERY = "APPLY_RECOVERY"
    CHANGE_REQUEST = "CHANGE_REQUEST"
    # skip / waiver
    DENY_SKIP = "DENY_SKIP"
    REQUEST_WAIVER = "REQUEST_WAIVER"
    # case level
    SET_VARIANT = "SET_VARIANT"
    CANCEL_CASE = "CANCEL_CASE"
    CLOSE_INSTANCE = "CLOSE_INSTANCE"
    CLOSE_WORKFLOW = "CLOSE_WORKFLOW"
    CREATE_NEXT_INSTANCE = "CREATE_NEXT_INSTANCE"
    # payments (executed by the API layer, see ExternalAction)
    RELEASE_PAYMENT_MILESTONE = "RELEASE_PAYMENT_MILESTONE"
    FREEZE_PAYMENT_MILESTONE = "FREEZE_PAYMENT_MILESTONE"

    @classmethod
    def _missing_(cls, value: object) -> ActionCode | None:
        if not isinstance(value, str):
            return None
        token = value.strip().upper().replace("-", "_").replace(" ", "_")
        token = ACTION_CODE_ALIASES.get(token, token)
        return cls.__members__.get(token)


#: Legacy / shorthand spellings accepted for :class:`ActionCode`.
ACTION_CODE_ALIASES: dict[str, str] = {
    "REOPEN": "REOPEN_TASK",
    "RESET": "RESET_TASK",
    "CANCEL": "CANCEL_CASE",
    "MARK_NOT_APPLICABLE": "SET_NOT_APPLICABLE",
    "NOT_APPLICABLE": "SET_NOT_APPLICABLE",
    "BLOCK": "BLOCK_TASK",
    "RESUME": "RESUME_ORIGIN_TASK",
    "REMEDIATE": "START_REMEDIATION",
}


class TaskAction(StrEnum):
    """Actions a user (or system integration) can request on a task / case.

    These are the tokens accepted by ``state_machine.apply_action`` and offered in
    ``TodoItem.allowed_actions``. (``ActionCode`` is the separate vocabulary of
    outcome-rule actions from the ``action_codes`` sheet.)
    """

    START = "START"
    SUBMIT_FOR_APPROVAL = "SUBMIT_FOR_APPROVAL"
    COMPLETE = "COMPLETE"
    SKIP = "SKIP"
    WAIVE = "WAIVE"
    FAIL = "FAIL"
    REPORT_ISSUE = "REPORT_ISSUE"
    RESOLVE_EXCEPTION = "RESOLVE_EXCEPTION"
    CANCEL = "CANCEL"


class MandatoryStatus(StrEnum):
    MANDATORY = "MANDATORY"
    CONDITIONAL = "CONDITIONAL"
    OPTIONAL = "OPTIONAL"


class SkipPolicy(StrEnum):
    NOT_ALLOWED = "NOT_ALLOWED"
    WITH_WAIVER = "WITH_WAIVER"
    NOT_APPLICABLE_ONLY = "NOT_APPLICABLE_ONLY"
    ALLOWED = "ALLOWED"


class GroupLogic(StrEnum):
    ALL = "ALL"
    ANY = "ANY"


class RuleOperator(StrEnum):
    EQ = "EQ"
    NEQ = "NEQ"
    IN = "IN"
    NOT_IN = "NOT_IN"
    GT = "GT"
    GTE = "GTE"
    LT = "LT"
    LTE = "LTE"
    IS_TRUE = "IS_TRUE"
    IS_FALSE = "IS_FALSE"


class HardStopLevel(StrEnum):
    ABSOLUTE = "ABSOLUTE"
    WAIVER_ONLY = "WAIVER_ONLY"


class ExceptionSeverity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class TodoGroup(StrEnum):
    ACTIONABLE_NOW = "ACTIONABLE_NOW"
    IN_PROGRESS = "IN_PROGRESS"
    BLOCKED_OR_REMEDIATING = "BLOCKED_OR_REMEDIATING"
    UPCOMING_LOCKED = "UPCOMING_LOCKED"
    COMPLETED_OR_CLOSED = "COMPLETED_OR_CLOSED"


class InstanceStatus(StrEnum):
    """Case-level status of a workflow instance. PROVISIONAL — confirm against v3."""

    ACTIVE = "ACTIVE"
    ON_HOLD = "ON_HOLD"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class VariableDataType(StrEnum):
    """Data types for ``condition_variables`` (v3)."""

    STRING = "STRING"
    INTEGER = "INTEGER"
    NUMBER = "NUMBER"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    DATE = "DATE"
    ENUM = "ENUM"


class ExceptionInstanceStatus(StrEnum):
    """Lifecycle of a raised exception (runtime ``exception_instances`` table)."""

    OPEN = "OPEN"
    RESOLVED = "RESOLVED"
    CANCELLED = "CANCELLED"


# ======================================================================================
# 2. Field types & base models
# ======================================================================================

#: Non-empty identifier / code (whitespace stripped by model config).
Id = Annotated[str, StringConstraints(min_length=1, max_length=128)]
#: Non-negative money amount, 2 dp.
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2, allow_inf_nan=False)]
#: Signed money amount, 2 dp (e.g. remaining balance, which can go negative on overspend).
SignedMoney = Annotated[Decimal, Field(max_digits=18, decimal_places=2, allow_inf_nan=False)]
#: Non-negative duration in days (fractional allowed, e.g. 0.5).
Days = Annotated[Decimal, Field(ge=0, max_digits=9, decimal_places=2, allow_inf_nan=False)]


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


#: Timezone-aware datetime, normalised to UTC on validation (naive values are rejected).
UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
#: Percentage in [0, 100].
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]


class FrozenModel(BaseModel):
    """Base for every contract: immutable, strict about unknown fields."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        str_strip_whitespace=True,
        coerce_numbers_to_str=True,
    )

    @model_validator(mode="before")
    @classmethod
    def _blank_strings_to_none(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {
                k: (None if isinstance(v, str) and not v.strip() else v) for k, v in data.items()
            }
        return data


def _parse_action_token(value: Any) -> Any:
    """``ActionCode`` when the cell names one (any case / alias), else the trimmed
    upper-case token (e.g. ``EX-F``)."""
    if isinstance(value, str) and value.strip():
        try:
            return ActionCode(value)
        except ValueError:
            return value.strip().upper()
    return value


#: ``ActionCode`` or a raw ``EX-*`` token, normalised by :func:`_parse_action_token`.
ActionToken = Annotated[ActionCode | str, BeforeValidator(_parse_action_token)]


def _set_derived(model: BaseModel, field: str, value: Any) -> None:
    """Fill a derived default on a (frozen) model during its own after-validation."""
    object.__setattr__(model, field, value)
    model.__pydantic_fields_set__.add(field)


class WorkflowScopedSpec(FrozenModel):
    """Base for sheets keyed by ``workflow_id`` + ``workflow_version``."""

    workflow_id: Id
    workflow_version: Id


# ======================================================================================
# 3. Blueprint definition models (v3 common schema sheets)
# ======================================================================================


class WorkflowSpec(WorkflowScopedSpec):
    """``workflows`` sheet."""

    workflow_name: Id
    description: str | None = None
    effective_from: date | None = None
    is_active: bool = True
    variant_group: str | None = None
    variant_variable: str | None = None
    region: str | None = None
    legacy_workflow_id: str | None = None


class PhaseSpec(WorkflowScopedSpec):
    """``phases`` sheet."""

    phase_id: Id
    phase_name: Id
    sequence_no: int = Field(ge=0)


class TaskSpec(WorkflowScopedSpec):
    """``tasks`` sheet."""

    phase_id: Id
    task_id: Id
    task_name: Id
    task_description: str | None = None
    task_type: str | None = None
    sequence_no: int = Field(ge=0)
    completion_criteria: str | None = None
    mandatory_status: MandatoryStatus = MandatoryStatus.MANDATORY
    approval_required: bool = False
    skip_policy: SkipPolicy = SkipPolicy.NOT_ALLOWED
    estimated_duration_days: Days | None = None
    sla_days: Days | None = None
    repeat_scope: str | None = None
    regulation_category: str | None = None
    gate_type: str | None = None
    is_hard_stop: bool = False
    is_remediation: bool = False
    #: v3: the kind of government approval / inspection (e.g. ``"DTCP"``), blank otherwise.
    #: ``True`` / ``False`` from older fixtures map to ``"YES"`` / ``None``.
    govt_approval_or_inspection: str | None = None
    decision_question: str | None = None
    min_duration_days: Days | None = None
    max_duration_days: Days | None = None
    risk_level: str | None = None
    risk_if_skipped: str | None = None
    duration_source: str | None = None
    sla_source: str | None = None

    @field_validator("govt_approval_or_inspection", mode="before")
    @classmethod
    def _govt_flag(cls, value: Any) -> Any:
        if isinstance(value, bool):
            return "YES" if value else None
        return value

    @property
    def is_govt_step(self) -> bool:
        return self.govt_approval_or_inspection is not None

    @model_validator(mode="after")
    def _check_duration_range(self) -> Self:
        lo, hi = self.min_duration_days, self.max_duration_days
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(
                f"task {self.task_id}: min_duration_days ({lo}) > max_duration_days ({hi})"
            )
        return self


class TaskDependencySpec(WorkflowScopedSpec):
    """``task_dependencies`` sheet. ``task_id`` depends on ``depends_on_task_id``."""

    task_id: Id
    depends_on_task_id: Id
    dependency_type: str | None = None
    dependency_group: str | None = None
    condition: str | None = None
    group_logic: GroupLogic = GroupLogic.ALL
    note: str | None = None

    @model_validator(mode="after")
    def _no_self_dependency(self) -> Self:
        if self.task_id == self.depends_on_task_id:
            raise ValueError(f"task {self.task_id} cannot depend on itself")
        return self


class ApplicabilityRuleSpec(WorkflowScopedSpec):
    """``applicability_rules`` sheet.

    Rows sharing ``rule_group_id`` are combined with ``group_logic``. When the group
    evaluates to false, the target task gets ``when_false_status`` (typically
    ``NOT_APPLICABLE``). ``condition_value`` is kept raw; the rule evaluator parses it
    using the variable's ``condition_variables`` data type.
    """

    rule_id: Id
    rule_group_id: str | None = None
    group_logic: GroupLogic = GroupLogic.ALL
    task_id: str | None = None
    condition_variable: Id
    operator: RuleOperator
    condition_value: str | None = None
    outcome_code: str | None = None
    target_task_id: str | None = None
    when_false_status: TaskStatus = TaskStatus.NOT_APPLICABLE


class OutcomeRuleSpec(WorkflowScopedSpec):
    """``outcome_rules`` sheet: what happens after ``task_id`` produces an outcome."""

    rule_id: Id
    task_id: Id
    condition_seq: int = Field(default=0, ge=0)
    condition_variable: str | None = None
    operator: RuleOperator | None = None
    condition_value: str | None = None
    outcome_code: str | None = None
    target_task_id: str | None = None
    action_code: ActionCode | None = None
    set_variable: str | None = None
    set_value: str | None = None
    priority: int = 0
    guard_rule_group_id: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _operator_needs_variable(self) -> Self:
        if self.operator is not None and self.condition_variable is None:
            raise ValueError(
                f"outcome rule {self.rule_id}: operator set without condition_variable"
            )
        return self


class RoleSpec(FrozenModel):
    """``roles`` sheet."""

    role_id: Id
    role_name: Id
    role_category: str | None = None
    description: str | None = None


class TaskRoleSpec(WorkflowScopedSpec):
    """``task_roles`` sheet. ``assignment_type`` (v3) also accepts the ``responsibility``
    header (e.g. RESPONSIBLE / APPROVER / INFORMED)."""

    task_id: Id
    role_id: Id
    assignment_type: str | None = Field(
        default=None, validation_alias=AliasChoices("assignment_type", "responsibility")
    )
    is_primary: bool = False

    @property
    def responsibility(self) -> str | None:
        """Legacy alias of :attr:`assignment_type`."""
        return self.assignment_type


class WorkflowRoleMapSpec(WorkflowScopedSpec):
    """``workflow_role_map`` sheet: the workflow's own name for a catalog role."""

    role_id: Id
    workflow_role_code: str | None = None
    workflow_role_name: str | None = None
    role_alias: str | None = None
    note: str | None = None


class ExceptionTypeSpec(FrozenModel):
    """``exception_types`` sheet (e.g. ``EX-F`` fix, ``EX-D`` delay, ``EX-R`` redo).

    ``default_action`` is used for ``task_exceptions`` rows that leave ``action`` blank.
    """

    exception_type_id: Id
    exception_name: Id
    description: str | None = None
    severity: ExceptionSeverity = ExceptionSeverity.MEDIUM
    default_action: ActionToken | None = None
    engine_behaviour: str | None = None
    resume_rule: str | None = None


class TaskExceptionSpec(WorkflowScopedSpec):
    """``task_exceptions`` sheet: which issues a task can raise and how to remediate.

    A reported code matches a row by ``outcome_code`` first, then ``exception_type_id``.
    ``action`` (an :class:`ActionCode` or an ``EX-*`` token) selects the handling - fix
    (REMEDIATING + activate ``handler_task_id``), delay (BLOCKED) or redo (REOPEN); blank
    falls back to the exception type's ``default_action``, then ``resulting_status``.
    ``resume_task_id`` is the task re-run once the handler completes (default: ``task_id``).
    ``remediation_task_id`` is accepted as a legacy alias of ``handler_task_id``.
    """

    task_exception_id: Id | None = None
    task_id: Id
    exception_type_id: Id
    outcome_code: str | None = None
    trigger_condition: str | None = None
    action: ActionToken | None = None
    handler_task_id: str | None = Field(
        default=None, validation_alias=AliasChoices("handler_task_id", "remediation_task_id")
    )
    resume_task_id: str | None = None
    resulting_status: TaskStatus = TaskStatus.REMEDIATING
    escalation_role_id: str | None = None
    resolution_detail: str | None = None
    severity: ExceptionSeverity | None = None
    note: str | None = None

    @property
    def remediation_task_id(self) -> str | None:
        """Legacy alias of :attr:`handler_task_id`."""
        return self.handler_task_id


class StatusSpec(FrozenModel):
    """``statuses`` sheet."""

    status_code: TaskStatus
    status_name: Id
    description: str | None = None
    is_terminal: bool = False
    satisfies_dependency: bool = False


class VariantSpec(WorkflowScopedSpec):
    """``variants`` sheet. Matched to a workflow by ``workflow_id`` only; a blank
    ``workflow_version`` is filled in from the definition's ``workflows`` row.

    ``variant_value`` is the value of the workflow's ``variant_variable`` that selects
    this variant (e.g. ``property_type == "APARTMENT"``).
    """

    workflow_version: str | None = None  # type: ignore[assignment]
    variant_group: str | None = None
    variant_code: Id
    variant_name: Id
    variant_value: str | None = None
    thresholds: str | None = None
    selection_rule: str | None = None  # safe boolean expression, e.g. property_type == "VILLA"
    selection_priority: int = 0  # lower is evaluated first
    description: str | None = None


class TaskVariantSpec(WorkflowScopedSpec):
    """``task_variants`` sheet: per-variant task inclusion / overrides."""

    variant_code: Id
    task_id: Id
    is_included: bool = True
    mandatory_status: MandatoryStatus | None = None
    skip_policy: SkipPolicy | None = None
    estimated_duration_days: Days | None = None
    sla_days: Days | None = None
    note: str | None = None


class HardStopSpec(WorkflowScopedSpec):
    """``hard_stops`` sheet.

    ``task_id`` is the gate task that must be satisfied; ``blocked_task_id`` is the task
    it blocks (``None`` = every task that transitively depends on the gate).
    ``hard_stop_id`` defaults to ``HS-<task_id>``.
    """

    hard_stop_id: str | None = None
    task_id: Id
    blocked_task_id: str | None = None
    hard_stop_level: HardStopLevel = HardStopLevel.ABSOLUTE
    regulation_category: str | None = None
    gate_type: str | None = None
    #: Safe boolean expression that must hold to complete the gate task (blank = always met).
    gate_condition: str | None = Field(
        default=None, validation_alias=AliasChoices("gate_condition", "condition")
    )
    #: Whether an authorised role may WAIVE the gate task itself.
    waiver_allowed: bool = False
    reason: str | None = None

    @model_validator(mode="after")
    def _default_id(self) -> Self:
        if self.hard_stop_id is None:
            _set_derived(self, "hard_stop_id", f"HS-{self.task_id}")
        return self


class HardStopWaiverRoleSpec(WorkflowScopedSpec):
    """``hard_stop_waiver_roles`` sheet: roles allowed to waive the WAIVER_ONLY hard
    stop(s) gated by ``task_id``."""

    task_id: Id
    role_id: Id
    approval_mode: str | None = None


class TaskChecklistSpec(WorkflowScopedSpec):
    """``task_checklist`` sheet. ``checklist_item_id`` defaults to ``<task_id>-<step_no>``."""

    task_id: Id
    checklist_item_id: str | None = None
    item_text: Id
    item_type: str | None = None
    #: Display order; the v3 column is ``step_no`` (``sequence_no`` accepted too).
    sequence_no: int = Field(
        default=0, ge=0, validation_alias=AliasChoices("step_no", "sequence_no")
    )
    is_mandatory: bool = True

    @property
    def step_no(self) -> int:
        return self.sequence_no

    @model_validator(mode="after")
    def _default_id(self) -> Self:
        if self.checklist_item_id is None:
            _set_derived(self, "checklist_item_id", f"{self.task_id}-{self.sequence_no}")
        return self


class TaskDocumentSpec(WorkflowScopedSpec):
    """``task_documents`` sheet. ``document_id`` defaults to ``<task_id>-D<doc_seq>``;
    ``direction`` is e.g. IN / OUT and ``source_task_id`` the task that produces it."""

    task_id: Id
    document_id: str | None = None
    document_name: Id
    document_type: str | None = None
    direction: str | None = None
    source_task_id: str | None = None
    is_mandatory: bool = True
    description: str | None = None
    doc_seq: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _default_id(self) -> Self:
        if self.document_id is None:
            _set_derived(self, "document_id", f"{self.task_id}-D{self.doc_seq}")
        return self


class TaskTriggerSpec(WorkflowScopedSpec):
    """``task_triggers`` sheet: what starts ``task_id`` (informational for the engine,
    which derives readiness from ``task_dependencies``)."""

    trigger_id: Id
    task_id: Id
    trigger_type: Id
    event_code: str | None = None
    source_task_id: str | None = None
    description: str | None = None


class RepeatRuleSpec(WorkflowScopedSpec):
    """``repeat_rules`` sheet. ``instance_key`` / ``instance_dependency`` describe the
    per-unit key pattern and chaining (the engine uses ``<unit>_<n>`` keys and chains
    unit n to unit n-1)."""

    task_id: Id
    repeat_scope: Id
    repeat_variable: str | None = None
    max_repeats: int | None = Field(default=None, ge=1)
    instance_key: str | None = None
    instance_dependency: str | None = None
    note: str | None = None


#: ``condition_variables.scope`` for variables shared by every workflow.
ENGINE_SCOPE = "ENGINE"


class ConditionVariableSpec(FrozenModel):
    """``condition_variables`` sheet.

    ``scope`` is ``ENGINE`` (shared by all workflows) or ``WORKFLOW`` (only for
    ``workflow_id`` / ``workflow_version``; a blank version matches every version).
    ``allowed_values`` is the raw cell (e.g. ``"PLOT|VILLA|APARTMENT"``); parsing is the
    rule evaluator's job. ``value_constraint`` is descriptive; ``set_by_task_id`` names the
    task that captures the value.
    """

    variable_id: str | None = None
    variable_name: Id
    scope: str = "WORKFLOW"
    workflow_id: str | None = None
    workflow_version: str | None = None
    data_type: VariableDataType = VariableDataType.STRING
    allowed_values: str | None = None
    value_constraint: str | None = None
    is_required: bool = False
    default_value: str | None = None
    set_by_task_id: str | None = None
    description: str | None = None

    @property
    def is_engine_scope(self) -> bool:
        return self.scope.upper() == ENGINE_SCOPE or self.workflow_id is None

    def applies_to(self, workflow_id: str, workflow_version: str) -> bool:
        if self.is_engine_scope:
            return True
        return self.workflow_id == workflow_id and self.workflow_version in (
            None,
            workflow_version,
        )


class ActionCodeSpec(FrozenModel):
    """``action_codes`` sheet."""

    action_code: ActionCode
    action_name: str | None = None
    description: str | None = None
    requires_target_task: bool = False
    used_in: str | None = None
    target_status: TaskStatus | None = None
    is_case_level: bool = False


class StatusMappingSpec(FrozenModel):
    """``status_mapping`` sheet: maps a legacy / display status to an engine
    :class:`TaskStatus` (+ the ``status_reason`` that distinguishes e.g. READY)."""

    source_status: Id = Field(validation_alias=AliasChoices("source_status", "legacy_status"))
    status_code: TaskStatus
    status_reason: str | None = None
    workflow_id: str | None = None
    display_name: str | None = None
    description: str | None = None


def _index_unique(items: Iterable[Any], key: str, sheet: str) -> dict[str, Any]:
    index: dict[str, Any] = {}
    for item in items:
        k = getattr(item, key)
        if k in index:
            raise WorkflowDefinitionError(
                f"Duplicate {key} {k!r} in sheet {sheet!r}", sheet=sheet, row_ref=str(k)
            )
        index[k] = item
    return index


def _is_declared(name: str, variables: dict[str, Any]) -> bool:
    """``name`` is declared, is an engine task variable, or lives under a declared one."""
    if name in variables or name == "task" or name.startswith("task."):
        return True
    parts = name.split(".")
    return any(".".join(parts[:i]) in variables for i in range(1, len(parts)))


def _group_by(items: Iterable[Any], key: str) -> dict[str, tuple[Any, ...]]:
    grouped: dict[str, list[Any]] = defaultdict(list)
    for item in items:
        grouped[getattr(item, key)].append(item)
    return {k: tuple(v) for k, v in grouped.items()}


class WorkflowDefinition(FrozenModel):
    """Complete blueprint for one ``workflow_id`` + ``workflow_version``.

    Construction validates intra-definition integrity (scope, unique IDs, references) and
    raises :class:`WorkflowDefinitionError`. Cycle detection in the dependency DAG is done
    by the state machine.

    Global catalog sheets (``roles``, ``exception_types``, ``statuses``,
    ``condition_variables``, ``action_codes``, ``status_mapping``) are included so the
    definition is self-contained.

    Normalisation on construction:
        * ``variants`` are matched by ``workflow_id`` only; a blank ``workflow_version``
          is filled in from ``workflow``.
        * ``condition_variables`` keeps ``ENGINE``-scope rows and the rows scoped to this
          workflow (rows for other workflows are dropped, so the loader may pass the whole
          sheet). A workflow-scoped row overrides an ENGINE row of the same name.

    Reference checks for variable names (``applicability_rules.condition_variable``,
    ``outcome_rules.condition_variable`` / ``set_variable``) apply only when
    ``condition_variables`` is supplied; ``task.*`` names (the engine's task-result
    variables) and dotted children of a declared variable are always accepted.
    """

    workflow: WorkflowSpec
    phases: tuple[PhaseSpec, ...] = ()
    tasks: tuple[TaskSpec, ...] = ()
    task_dependencies: tuple[TaskDependencySpec, ...] = ()
    applicability_rules: tuple[ApplicabilityRuleSpec, ...] = ()
    outcome_rules: tuple[OutcomeRuleSpec, ...] = ()
    roles: tuple[RoleSpec, ...] = ()
    task_roles: tuple[TaskRoleSpec, ...] = ()
    workflow_role_map: tuple[WorkflowRoleMapSpec, ...] = ()
    exception_types: tuple[ExceptionTypeSpec, ...] = ()
    task_exceptions: tuple[TaskExceptionSpec, ...] = ()
    statuses: tuple[StatusSpec, ...] = ()
    variants: tuple[VariantSpec, ...] = ()
    task_variants: tuple[TaskVariantSpec, ...] = ()
    hard_stops: tuple[HardStopSpec, ...] = ()
    hard_stop_waiver_roles: tuple[HardStopWaiverRoleSpec, ...] = ()
    task_checklist: tuple[TaskChecklistSpec, ...] = ()
    task_documents: tuple[TaskDocumentSpec, ...] = ()
    task_triggers: tuple[TaskTriggerSpec, ...] = ()
    repeat_rules: tuple[RepeatRuleSpec, ...] = ()
    condition_variables: tuple[ConditionVariableSpec, ...] = ()
    action_codes: tuple[ActionCodeSpec, ...] = ()
    status_mapping: tuple[StatusMappingSpec, ...] = ()

    # ---------------------------------------------------------------- validation

    def _normalise_rows(self) -> None:
        wf_id, wf_version = self.workflow.workflow_id, self.workflow.workflow_version
        for v in self.variants:
            if v.workflow_id != wf_id:
                raise WorkflowDefinitionError(
                    f"Variant {v.variant_code} belongs to {v.workflow_id}, expected {wf_id}",
                    sheet="variants",
                    row_ref=v.variant_code,
                )
        if any(v.workflow_version is None for v in self.variants):
            _set_derived(
                self,
                "variants",
                tuple(
                    v.model_copy(update={"workflow_version": wf_version})
                    if v.workflow_version is None
                    else v
                    for v in self.variants
                ),
            )

        kept: dict[str, ConditionVariableSpec] = {}
        for cv in self.condition_variables:
            if not cv.applies_to(wf_id, wf_version):
                continue
            existing = kept.get(cv.variable_name)
            if existing is not None and existing.is_engine_scope == cv.is_engine_scope:
                raise WorkflowDefinitionError(
                    f"Duplicate variable_name {cv.variable_name!r} in sheet 'condition_variables'",
                    sheet="condition_variables",
                    row_ref=cv.variable_name,
                )
            if existing is None or existing.is_engine_scope:
                kept[cv.variable_name] = cv
        if len(kept) != len(self.condition_variables):
            _set_derived(self, "condition_variables", tuple(kept.values()))

    @model_validator(mode="after")
    def _validate_integrity(self) -> Self:
        self._normalise_rows()
        wf_key = (self.workflow.workflow_id, self.workflow.workflow_version)
        scoped_sheets = (
            "phases",
            "tasks",
            "task_dependencies",
            "applicability_rules",
            "outcome_rules",
            "task_roles",
            "workflow_role_map",
            "task_exceptions",
            "task_variants",
            "hard_stops",
            "hard_stop_waiver_roles",
            "task_checklist",
            "task_documents",
            "task_triggers",
            "repeat_rules",
        )
        for sheet in scoped_sheets:
            for row in getattr(self, sheet):
                if (row.workflow_id, row.workflow_version) != wf_key:
                    raise WorkflowDefinitionError(
                        f"Row belongs to {row.workflow_id}@{row.workflow_version}, "
                        f"expected {wf_key[0]}@{wf_key[1]}",
                        sheet=sheet,
                    )

        # unique keys (indexes are built here so duplicates fail at construction)
        phases = _index_unique(self.phases, "phase_id", "phases")
        tasks = _index_unique(self.tasks, "task_id", "tasks")
        _index_unique(self.applicability_rules, "rule_id", "applicability_rules")
        # outcome rules span several rows (one per condition_seq) sharing a rule_id
        seen_outcome_rows: set[tuple[str, int]] = set()
        for o in self.outcome_rules:
            row_key = (o.rule_id, o.condition_seq)
            if row_key in seen_outcome_rows:
                raise WorkflowDefinitionError(
                    f"Duplicate (rule_id, condition_seq) {row_key!r} in sheet 'outcome_rules'",
                    sheet="outcome_rules",
                    row_ref=o.rule_id,
                )
            seen_outcome_rows.add(row_key)
        roles = _index_unique(self.roles, "role_id", "roles")
        exc_types = _index_unique(self.exception_types, "exception_type_id", "exception_types")
        _index_unique(self.statuses, "status_code", "statuses")
        variants = _index_unique(self.variants, "variant_code", "variants")
        _index_unique(self.hard_stops, "hard_stop_id", "hard_stops")
        variables = _index_unique(self.condition_variables, "variable_name", "condition_variables")
        _index_unique(self.action_codes, "action_code", "action_codes")
        _index_unique(
            (te for te in self.task_exceptions if te.task_exception_id is not None),
            "task_exception_id",
            "task_exceptions",
        )
        gates = {hs.task_id for hs in self.hard_stops}
        rule_groups = {r.rule_group_id for r in self.applicability_rules if r.rule_group_id}

        def need(ref: str | None, index: dict[str, Any], what: str, sheet: str) -> None:
            if ref is not None and ref not in index:
                raise WorkflowDefinitionError(
                    f"Unknown {what} {ref!r} referenced", sheet=sheet, row_ref=ref
                )

        for t in self.tasks:
            need(t.phase_id, phases, "phase_id", "tasks")
        for d in self.task_dependencies:
            need(d.task_id, tasks, "task_id", "task_dependencies")
            need(d.depends_on_task_id, tasks, "depends_on_task_id", "task_dependencies")
        for r in self.applicability_rules:
            need(r.task_id, tasks, "task_id", "applicability_rules")
            need(r.target_task_id, tasks, "target_task_id", "applicability_rules")
        for o in self.outcome_rules:
            need(o.task_id, tasks, "task_id", "outcome_rules")
            need(o.target_task_id, tasks, "target_task_id", "outcome_rules")
            if o.guard_rule_group_id is not None and o.guard_rule_group_id not in rule_groups:
                raise WorkflowDefinitionError(
                    f"Unknown guard_rule_group_id {o.guard_rule_group_id!r} referenced "
                    f"(no applicability_rules row has that rule_group_id)",
                    sheet="outcome_rules",
                    row_ref=o.rule_id,
                )

        def need_variable(name: str | None, sheet: str, row_ref: str) -> None:
            if name is None or not variables or _is_declared(name, variables):
                return
            raise WorkflowDefinitionError(
                f"Unknown condition variable {name!r} referenced (not in condition_variables)",
                sheet=sheet,
                row_ref=row_ref,
                details={"variable": name},
            )

        for r in self.applicability_rules:
            need_variable(r.condition_variable, "applicability_rules", r.rule_id)
        for o in self.outcome_rules:
            need_variable(o.condition_variable, "outcome_rules", o.rule_id)
            need_variable(o.set_variable, "outcome_rules", o.rule_id)
        for cv in self.condition_variables:
            if not cv.is_engine_scope:
                need(cv.set_by_task_id, tasks, "set_by_task_id", "condition_variables")
        for sheet in (
            "task_roles",
            "task_checklist",
            "task_documents",
            "repeat_rules",
            "task_exceptions",
            "task_variants",
            "hard_stops",
            "task_triggers",
        ):
            for row in getattr(self, sheet):
                need(row.task_id, tasks, "task_id", sheet)
        for te in self.task_exceptions:
            need(te.handler_task_id, tasks, "handler_task_id", "task_exceptions")
            need(te.resume_task_id, tasks, "resume_task_id", "task_exceptions")
            if self.exception_types:
                need(te.exception_type_id, exc_types, "exception_type_id", "task_exceptions")
        for hs in self.hard_stops:
            need(hs.blocked_task_id, tasks, "blocked_task_id", "hard_stops")
        for hw in self.hard_stop_waiver_roles:
            need(hw.task_id, tasks, "task_id", "hard_stop_waiver_roles")
            if hw.task_id not in gates:
                raise WorkflowDefinitionError(
                    f"Task {hw.task_id!r} has waiver roles but is not a hard-stop gate",
                    sheet="hard_stop_waiver_roles",
                    row_ref=hw.task_id,
                )
        for doc in self.task_documents:
            need(doc.source_task_id, tasks, "source_task_id", "task_documents")
        for tt in self.task_triggers:
            need(tt.source_task_id, tasks, "source_task_id", "task_triggers")
        for tv in self.task_variants:
            if self.variants:
                need(tv.variant_code, variants, "variant_code", "task_variants")
        if self.roles:  # only enforce role refs when the roles catalog is supplied
            for sheet in ("task_roles", "workflow_role_map", "hard_stop_waiver_roles"):
                for row in getattr(self, sheet):
                    need(row.role_id, roles, "role_id", sheet)
            for te in self.task_exceptions:
                need(te.escalation_role_id, roles, "escalation_role_id", "task_exceptions")
        return self

    # ---------------------------------------------------------------- indexes

    @property
    def key(self) -> tuple[str, str]:
        return (self.workflow.workflow_id, self.workflow.workflow_version)

    @cached_property
    def _tasks_by_id(self) -> dict[str, TaskSpec]:
        return {t.task_id: t for t in self.tasks}

    @cached_property
    def _phases_by_id(self) -> dict[str, PhaseSpec]:
        return {p.phase_id: p for p in self.phases}

    @cached_property
    def _deps_by_task(self) -> dict[str, tuple[TaskDependencySpec, ...]]:
        return _group_by(self.task_dependencies, "task_id")

    @cached_property
    def _dependents_by_task(self) -> dict[str, tuple[TaskDependencySpec, ...]]:
        return _group_by(self.task_dependencies, "depends_on_task_id")

    @cached_property
    def _status_specs(self) -> dict[TaskStatus, StatusSpec]:
        return {s.status_code: s for s in self.statuses}

    # ---------------------------------------------------------------- lookups

    def has_task(self, task_id: str) -> bool:
        return task_id in self._tasks_by_id

    def get_task(self, task_id: str) -> TaskSpec:
        try:
            return self._tasks_by_id[task_id]
        except KeyError:
            raise TaskNotFoundError(task_id) from None

    def get_phase(self, phase_id: str) -> PhaseSpec:
        try:
            return self._phases_by_id[phase_id]
        except KeyError:
            raise WorkflowDefinitionError(
                f"Unknown phase_id {phase_id!r}", sheet="phases"
            ) from None

    def ordered_phases(self) -> tuple[PhaseSpec, ...]:
        return tuple(sorted(self.phases, key=lambda p: (p.sequence_no, p.phase_id)))

    def ordered_tasks(self) -> tuple[TaskSpec, ...]:
        """Tasks ordered by (phase sequence, task sequence, task_id)."""
        phase_seq = {p.phase_id: p.sequence_no for p in self.phases}
        return tuple(
            sorted(self.tasks, key=lambda t: (phase_seq[t.phase_id], t.sequence_no, t.task_id))
        )

    def tasks_in_phase(self, phase_id: str) -> tuple[TaskSpec, ...]:
        return tuple(t for t in self.ordered_tasks() if t.phase_id == phase_id)

    def dependencies_of(self, task_id: str) -> tuple[TaskDependencySpec, ...]:
        """Edges where ``task_id`` is the dependent (its prerequisites)."""
        return self._deps_by_task.get(task_id, ())

    def dependents_of(self, task_id: str) -> tuple[TaskDependencySpec, ...]:
        """Edges where ``task_id`` is the prerequisite."""
        return self._dependents_by_task.get(task_id, ())

    def applicability_rules_for(self, task_id: str) -> tuple[ApplicabilityRuleSpec, ...]:
        """Rules that decide applicability of ``task_id`` (via ``target_task_id`` or
        ``task_id`` when no target is set)."""
        return tuple(
            r for r in self.applicability_rules if (r.target_task_id or r.task_id) == task_id
        )

    def outcome_rules_for(self, task_id: str) -> tuple[OutcomeRuleSpec, ...]:
        """Outcome rules for ``task_id`` ordered by (priority, condition_seq, rule_id)."""
        return tuple(
            sorted(
                (r for r in self.outcome_rules if r.task_id == task_id),
                key=lambda r: (r.priority, r.condition_seq, r.rule_id),
            )
        )

    def roles_for(self, task_id: str) -> tuple[TaskRoleSpec, ...]:
        return tuple(r for r in self.task_roles if r.task_id == task_id)

    def checklist_for(self, task_id: str) -> tuple[TaskChecklistSpec, ...]:
        return tuple(
            sorted(
                (c for c in self.task_checklist if c.task_id == task_id),
                key=lambda c: (c.sequence_no, c.checklist_item_id),
            )
        )

    def documents_for(self, task_id: str) -> tuple[TaskDocumentSpec, ...]:
        return tuple(
            sorted(
                (d for d in self.task_documents if d.task_id == task_id),
                key=lambda d: (d.doc_seq, d.document_id),
            )
        )

    def hard_stops_for(self, task_id: str) -> tuple[HardStopSpec, ...]:
        """Hard stops whose gate is ``task_id``."""
        return tuple(h for h in self.hard_stops if h.task_id == task_id)

    def waiver_roles_for(self, task_id: str) -> frozenset[str]:
        """Roles allowed to waive the WAIVER_ONLY hard stop(s) gated by ``task_id``."""
        return frozenset(w.role_id for w in self.hard_stop_waiver_roles if w.task_id == task_id)

    def waiver_roles_missing(self, task_id: str, approvals: Iterable[str]) -> frozenset[str]:
        """Waiver roles of ``task_id`` still needed after ``approvals`` (empty: granted).

        The one definition of "is this waiver approved", for every layer.
        ``hard_stop_waiver_roles.approval_mode = ALL_REQUIRED``: every listed role must
        have approved. Any other mode (or none): one listed role is enough. Approvals by
        roles that are not listed never count. A gate with no listed role needs any one
        approval (reported as ``{"*"}`` while there is none).
        """
        rows = [w for w in self.hard_stop_waiver_roles if w.task_id == task_id]
        given = {str(a).strip() for a in approvals if str(a).strip()}
        if not rows:
            return frozenset() if given else frozenset({"*"})
        roles = frozenset(w.role_id for w in rows)
        all_required = any((w.approval_mode or "").strip().upper() == "ALL_REQUIRED" for w in rows)
        if all_required:
            return roles - given
        return frozenset() if roles & given else roles

    def waiver_requirement(self, task_id: str) -> str:
        """What a waiver of ``task_id`` needs, as one comparable string
        (``ALL_REQUIRED:R_A,R_B`` / ``ANY_ONE:R_A,R_B`` / ``""`` when no role is listed).

        A recorded approval keeps the string it was given under; when the workbook's
        waiver roles or mode change, the strings differ and the old approval no longer
        counts. Reads the same rows as :meth:`waiver_roles_missing`.
        """
        rows = [w for w in self.hard_stop_waiver_roles if w.task_id == task_id]
        if not rows:
            return ""
        all_required = any((w.approval_mode or "").strip().upper() == "ALL_REQUIRED" for w in rows)
        roles = ",".join(sorted({w.role_id for w in rows}))
        return f"{'ALL_REQUIRED' if all_required else 'ANY_ONE'}:{roles}"

    def exceptions_for(self, task_id: str) -> tuple[TaskExceptionSpec, ...]:
        return tuple(e for e in self.task_exceptions if e.task_id == task_id)

    def get_task_exception(
        self,
        task_id: str,
        exception_type_id: str | None = None,
        outcome_code: str | None = None,
    ) -> TaskExceptionSpec:
        """The ``task_exceptions`` row for ``task_id`` matching the given keys.

        With both keys a row must match both. With only ``outcome_code``, a row whose
        ``outcome_code`` matches wins; otherwise the code is tried as an
        ``exception_type_id`` (so reporting ``"EX-D"`` finds the task's EX-D row).

        Raises:
            ExceptionDefinitionNotFoundError: no matching row (or no key given).
        """
        rows = self.exceptions_for(task_id)
        if exception_type_id is not None and outcome_code is not None:
            found = next(
                (
                    e
                    for e in rows
                    if e.exception_type_id == exception_type_id and e.outcome_code == outcome_code
                ),
                None,
            )
        elif outcome_code is not None:
            found = next((e for e in rows if e.outcome_code == outcome_code), None) or next(
                (e for e in rows if e.exception_type_id == outcome_code), None
            )
        elif exception_type_id is not None:
            found = next((e for e in rows if e.exception_type_id == exception_type_id), None)
        else:
            found = None
        if found is None:
            raise ExceptionDefinitionNotFoundError(
                outcome_code or exception_type_id or "<none>", task_id=task_id
            )
        return found

    def get_exception_type(self, exception_type_id: str) -> ExceptionTypeSpec | None:
        return next(
            (e for e in self.exception_types if e.exception_type_id == exception_type_id), None
        )

    def task_variant_overrides(self, variant_code: str) -> dict[str, TaskVariantSpec]:
        return {tv.task_id: tv for tv in self.task_variants if tv.variant_code == variant_code}

    def variant_is_membership_list(self, variant_code: str) -> bool:
        """True when ``task_variants`` lists the variant's tasks (v3 ``VARIANT_FILTER``):
        it has at least one plain row (included, no override columns). Tasks without a
        row are then not part of the variant."""
        return variant_code in self._membership_variants

    @cached_property
    def _membership_variants(self) -> frozenset[str]:
        overrides = ("mandatory_status", "skip_policy", "estimated_duration_days", "sla_days")
        return frozenset(
            tv.variant_code
            for tv in self.task_variants
            if tv.is_included and all(getattr(tv, f) is None for f in overrides)
        )

    def triggers_for(self, task_id: str) -> tuple[TaskTriggerSpec, ...]:
        return tuple(t for t in self.task_triggers if t.task_id == task_id)

    def get_condition_variable(self, name: str) -> ConditionVariableSpec | None:
        return next((v for v in self.condition_variables if v.variable_name == name), None)

    def is_terminal(self, status: TaskStatus) -> bool:
        spec = self._status_specs.get(status)
        return spec.is_terminal if spec else status in TERMINAL_TASK_STATUSES

    def satisfies_dependency(self, status: TaskStatus) -> bool:
        spec = self._status_specs.get(status)
        return spec.satisfies_dependency if spec else status in DEPENDENCY_SATISFYING_STATUSES


# ======================================================================================
# 4. Runtime state & event models
# ======================================================================================


class WorkflowInstanceState(FrozenModel):
    """``workflow_instances`` row: one customer's run of a workflow."""

    instance_id: Id
    workflow_id: Id
    workflow_version: Id
    customer_id: Id
    current_status: InstanceStatus = InstanceStatus.ACTIVE
    variant_code: str | None = None
    context_json: dict[str, Any] = Field(default_factory=dict)
    total_budget: Money = Decimal("0")
    created_at: UtcDatetime
    updated_at: UtcDatetime
    completed_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _check_timestamps(self) -> Self:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must be >= created_at")
        if self.completed_at is not None and self.completed_at < self.created_at:
            raise ValueError("completed_at must be >= created_at")
        return self


class TaskInstanceState(FrozenModel):
    """``task_instances`` row: runtime state of one task in one instance.

    ``instance_key`` distinguishes repeated occurrences of the same task (``repeat_scope``);
    ``version_no`` increments on REOPEN / RESET for optimistic concurrency and history.
    """

    task_instance_id: Id
    instance_id: Id
    workflow_id: Id
    workflow_version: Id
    task_id: Id
    status: TaskStatus = TaskStatus.NOT_STARTED
    status_reason: str | None = None
    assigned_role_id: str | None = None
    assigned_user_id: str | None = None
    instance_key: str | None = None
    version_no: int = Field(default=1, ge=1)
    estimated_cost: Money = Decimal("0")
    actual_spent: Money = Decimal("0")
    started_at: UtcDatetime | None = None
    due_at: UtcDatetime | None = None
    completed_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def _check_timestamps(self) -> Self:
        if self.started_at and self.completed_at and self.completed_at < self.started_at:
            raise ValueError(f"task {self.task_id}: completed_at must be >= started_at")
        return self


class ExpenseEntry(FrozenModel):
    """``expense_ledger`` row: money actually spent against a task."""

    expense_id: Id
    instance_id: Id
    task_id: Id
    #: unit of a repeated task the money was spent on (``None``: not repeated / not stated)
    instance_key: str | None = None
    #: client retry key: the same key never records the expense twice
    idempotency_key: str | None = None
    amount: Annotated[Money, Field(gt=0)]
    category: str | None = None
    description: str | None = None
    recorded_at: UtcDatetime


class StatusHistoryEvent(FrozenModel):
    """``status_history`` row. Task fields are ``None`` for case-level events
    (e.g. ``CANCEL_CASE``); ``old_status`` is ``None`` when a task is first created."""

    history_id: Id
    instance_id: Id
    task_instance_id: str | None = None
    task_id: str | None = None
    old_status: TaskStatus | None = None
    new_status: TaskStatus | None = None
    status_reason: str | None = None
    changed_at: UtcDatetime
    changed_by_user_id: str | None = None
    changed_by_role_id: str | None = None
    note: str | None = None


class ExceptionInstanceState(FrozenModel):
    """``exception_instances`` row: one raised exception on a task instance (for the DB /
    API layers to track; the state machine encodes the open exception in the task's
    ``status_reason``)."""

    exception_instance_id: Id
    instance_id: Id
    task_instance_id: Id
    task_id: Id
    instance_key: str | None = None
    exception_type_id: Id
    task_exception_id: str | None = None
    outcome_code: str | None = None
    action: ActionToken | None = None
    status: ExceptionInstanceStatus = ExceptionInstanceStatus.OPEN
    handler_task_id: str | None = None
    resume_task_id: str | None = None
    escalation_role_id: str | None = None
    raised_at: UtcDatetime
    raised_by_user_id: str | None = None
    resolved_at: UtcDatetime | None = None
    resolved_by_user_id: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _check_resolution(self) -> Self:
        if self.resolved_at is not None and self.resolved_at < self.raised_at:
            raise ValueError("resolved_at must be >= raised_at")
        if self.status is ExceptionInstanceStatus.RESOLVED and self.resolved_at is None:
            raise ValueError("a RESOLVED exception needs resolved_at")
        return self


class ExternalAction(FrozenModel):
    """An outcome the core cannot carry out itself (payments, notifications, follow-up
    instances, waiver requests). Returned in :attr:`TransitionResult.external_actions` for
    the API layer to execute; each one is also recorded as a history event."""

    action_code: ActionCode
    task_id: str | None = None
    instance_key: str | None = None
    target_task_id: str | None = None
    rule_id: str | None = None
    role_id: str | None = None
    value: str | None = None
    note: str | None = None


class TransitionResult(FrozenModel):
    """Output of every state-machine operation: the new state plus the audit events.

    ``task_states`` holds the full set of task instances after the transition (not just
    the changed ones), so callers can persist or diff as they prefer.
    """

    instance_state: WorkflowInstanceState
    task_states: tuple[TaskInstanceState, ...]
    events: tuple[StatusHistoryEvent, ...] = ()
    external_actions: tuple[ExternalAction, ...] = ()

    @cached_property
    def _by_task_id(self) -> dict[str, TaskInstanceState]:
        return {t.task_id: t for t in self.task_states if t.instance_key is None}

    def task(self, task_id: str) -> TaskInstanceState:
        """Primary (non-repeated) task instance for ``task_id``."""
        try:
            return self._by_task_id[task_id]
        except KeyError:
            raise TaskNotFoundError(task_id) from None


# ======================================================================================
# 5. Dashboard / To-Do output models
# ======================================================================================


#: Non-negative percentage that may exceed 100 (e.g. budget utilisation on overspend).
OpenPercent = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2, allow_inf_nan=False)]


class PhaseMetrics(FrozenModel):
    """Per-phase progress / time / money. ``applicable_tasks`` excludes NOT_APPLICABLE
    and CANCELLED;
    ``closed_tasks`` counts COMPLETED + WAIVED (the "completed" numerator)."""

    phase_id: Id
    phase_name: Id
    sequence_no: int
    total_tasks: int = Field(ge=0)
    applicable_tasks: int = Field(ge=0)
    closed_tasks: int = Field(ge=0)
    percent_complete: Percent
    # status breakdown (NOT_STARTED is split into ready / locked)
    ready_tasks: int = Field(default=0, ge=0)
    locked_tasks: int = Field(default=0, ge=0)
    in_progress_tasks: int = Field(default=0, ge=0)
    pending_approval_tasks: int = Field(default=0, ge=0)
    blocked_tasks: int = Field(default=0, ge=0)
    remediating_tasks: int = Field(default=0, ge=0)
    not_applicable_tasks: int = Field(default=0, ge=0)
    cancelled_tasks: int = Field(default=0, ge=0)
    # time
    estimated_days: Days = Decimal("0")
    remaining_estimated_days: Days = Decimal("0")
    overdue_task_ids: tuple[str, ...] = ()
    at_risk_task_ids: tuple[str, ...] = ()
    # money
    estimated_cost: Money = Decimal("0")
    actual_spent: Money = Decimal("0")
    remaining_balance: SignedMoney = Decimal("0")


class DashboardMetrics(FrozenModel):
    """Case dashboard. ``remaining_days`` is the remaining estimated effort;
    ``sla_breached_task_ids`` are overdue active tasks, ``at_risk_task_ids`` are due
    within the warning window."""

    instance_id: Id
    as_of: UtcDatetime
    #: case status, so a UI can show CANCELLED separately from progress
    instance_status: InstanceStatus = InstanceStatus.ACTIVE
    # progress
    overall_percent_complete: Percent
    total_tasks: int = Field(ge=0)
    applicable_tasks: int = Field(ge=0)
    closed_tasks: int = Field(ge=0)
    ready_tasks: int = Field(default=0, ge=0)
    locked_tasks: int = Field(default=0, ge=0)
    in_progress_tasks: int = Field(default=0, ge=0)
    pending_approval_tasks: int = Field(default=0, ge=0)
    blocked_tasks: int = Field(default=0, ge=0)
    remediating_tasks: int = Field(default=0, ge=0)
    not_applicable_tasks: int = Field(default=0, ge=0)
    cancelled_tasks: int = Field(default=0, ge=0)
    status_counts: tuple[tuple[TaskStatus, int], ...] = ()
    phases: tuple[PhaseMetrics, ...] = ()
    # time
    total_estimated_days: Days
    elapsed_days: Days
    remaining_days: Days
    expected_completion_at: UtcDatetime | None = None
    sla_breached_task_ids: tuple[str, ...] = ()
    at_risk_task_ids: tuple[str, ...] = ()
    # money
    total_budget: Money
    total_estimated_cost: Money
    total_spent: Money
    remaining_balance: SignedMoney
    is_over_budget: bool = False
    budget_utilization_pct: OpenPercent | None = None


class ChecklistItem(FrozenModel):
    """Checklist line on a To-Do card (from ``task_checklist``)."""

    checklist_item_id: Id
    item_text: Id
    step_no: int = Field(default=0, ge=0)
    is_mandatory: bool = True


class RequiredDocument(FrozenModel):
    """Document required on a To-Do card (from ``task_documents``)."""

    document_id: Id
    document_name: Id
    document_type: str | None = None
    doc_seq: int = Field(default=0, ge=0)
    is_mandatory: bool = True
    description: str | None = None


class TodoItem(FrozenModel):
    task_instance_id: Id
    task_id: Id
    task_name: Id
    instance_key: str | None = None
    phase_id: Id
    phase_name: Id
    phase_sequence_no: int
    sequence_no: int
    group: TodoGroup
    status: TaskStatus
    status_reason: str | None = None
    mandatory_status: MandatoryStatus
    approval_required: bool = False
    is_hard_stop: bool = False
    assigned_role_id: str | None = None
    assigned_user_id: str | None = None
    role_ids: tuple[str, ...] = ()
    due_at: UtcDatetime | None = None
    is_overdue: bool = False
    days_remaining: Decimal | None = None  # negative when overdue
    #: Unfinished upstream tasks keeping a locked task from READY (``task_id`` or
    #: ``task_id:instance_key`` for the previous floor). ``blocked_by_task_ids`` accepted.
    blocking_task_ids: tuple[str, ...] = Field(
        default=(), validation_alias=AliasChoices("blocking_task_ids", "blocked_by_task_ids")
    )
    allowed_actions: tuple[TaskAction, ...] = ()
    checklist_items: tuple[ChecklistItem, ...] = ()
    required_documents: tuple[RequiredDocument, ...] = ()
    estimated_cost: Money = Decimal("0")
    actual_spent: Money = Decimal("0")


class TodoList(FrozenModel):
    instance_id: Id
    generated_at: UtcDatetime
    actionable_now: tuple[TodoItem, ...] = ()
    in_progress: tuple[TodoItem, ...] = ()
    blocked_or_remediating: tuple[TodoItem, ...] = ()
    upcoming_locked: tuple[TodoItem, ...] = ()
    completed_or_closed: tuple[TodoItem, ...] = ()

    _FIELD_BY_GROUP: ClassVar[dict[TodoGroup, str]] = {
        TodoGroup.ACTIONABLE_NOW: "actionable_now",
        TodoGroup.IN_PROGRESS: "in_progress",
        TodoGroup.BLOCKED_OR_REMEDIATING: "blocked_or_remediating",
        TodoGroup.UPCOMING_LOCKED: "upcoming_locked",
        TodoGroup.COMPLETED_OR_CLOSED: "completed_or_closed",
    }

    @model_validator(mode="after")
    def _items_in_matching_bucket(self) -> Self:
        for group, field in self._FIELD_BY_GROUP.items():
            for item in getattr(self, field):
                if item.group is not group:
                    raise ValueError(f"{item.task_id} has group {item.group} but is in {field}")
        return self

    def items(self, group: TodoGroup) -> tuple[TodoItem, ...]:
        return getattr(self, self._FIELD_BY_GROUP[group])
