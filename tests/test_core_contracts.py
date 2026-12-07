"""Unit tests for core contracts, clock and error hierarchy (Step 1).

Sample rows are realistic Tamil Nadu examples from both reference workflows:
    * WF_TN_NEWRES   — New Residential Construction
    * WF_TN_PURCHASE — Purchase of Building & Plot
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError
from workflow_engine.core.clock import Clock, FixedClock, SystemClock, ensure_utc
from workflow_engine.core.contracts import (
    ACTION_CODE_ALIASES,
    DEPENDENCY_SATISFYING_STATUSES,
    TERMINAL_TASK_STATUSES,
    ActionCode,
    ActionCodeSpec,
    ApplicabilityRuleSpec,
    ConditionVariableSpec,
    DashboardMetrics,
    ExceptionInstanceState,
    ExceptionInstanceStatus,
    ExceptionSeverity,
    ExceptionTypeSpec,
    ExpenseEntry,
    ExternalAction,
    GroupLogic,
    HardStopLevel,
    HardStopSpec,
    HardStopWaiverRoleSpec,
    MandatoryStatus,
    OutcomeRuleSpec,
    PhaseMetrics,
    PhaseSpec,
    RepeatRuleSpec,
    RoleSpec,
    RuleOperator,
    SkipPolicy,
    StatusHistoryEvent,
    StatusMappingSpec,
    StatusSpec,
    TaskAction,
    TaskChecklistSpec,
    TaskDependencySpec,
    TaskDocumentSpec,
    TaskExceptionSpec,
    TaskInstanceState,
    TaskRoleSpec,
    TaskSpec,
    TaskStatus,
    TaskTriggerSpec,
    TaskVariantSpec,
    TodoGroup,
    TodoItem,
    TodoList,
    TransitionResult,
    VariableDataType,
    VariantSpec,
    WorkflowDefinition,
    WorkflowInstanceState,
    WorkflowRoleMapSpec,
    WorkflowSpec,
)
from workflow_engine.core.errors import (
    CyclicDependencyError,
    ExceptionDefinitionNotFoundError,
    HardStopViolationError,
    InvalidTransitionError,
    RuleSyntaxError,
    SkipNotAllowedError,
    TaskNotFoundError,
    VariableValidationError,
    WorkflowDefinitionError,
    WorkflowEngineError,
)

pytestmark = pytest.mark.core

UTC = UTC
IST = timezone(timedelta(hours=5, minutes=30))
T0 = datetime(2026, 1, 5, 4, 30, tzinfo=UTC)  # 10:00 IST

NR = {"workflow_id": "WF_TN_NEWRES", "workflow_version": "3"}
PU = {"workflow_id": "WF_TN_PURCHASE", "workflow_version": "3"}


# ======================================================================================
# Sample data builders
# ======================================================================================


def _task(
    scope: dict[str, str], phase_id: str, task_id: str, name: str, seq: int, **kw: Any
) -> TaskSpec:
    return TaskSpec(
        **scope, phase_id=phase_id, task_id=task_id, task_name=name, sequence_no=seq, **kw
    )


def _dep(scope: dict[str, str], task_id: str, depends_on: str, **kw: Any) -> TaskDependencySpec:
    return TaskDependencySpec(**scope, task_id=task_id, depends_on_task_id=depends_on, **kw)


STATUSES = (
    StatusSpec(status_code="NOT_STARTED", status_name="Not Started"),
    StatusSpec(status_code="IN_PROGRESS", status_name="In Progress"),
    StatusSpec(status_code="PENDING_APPROVAL", status_name="Pending Approval"),
    StatusSpec(
        status_code="COMPLETED",
        status_name="Completed",
        is_terminal=True,
        satisfies_dependency=True,
    ),
    StatusSpec(status_code="BLOCKED", status_name="Blocked"),
    StatusSpec(status_code="REMEDIATING", status_name="Remediating"),
    StatusSpec(
        status_code="WAIVED", status_name="Waived", is_terminal=True, satisfies_dependency=True
    ),
    StatusSpec(
        status_code="NOT_APPLICABLE",
        status_name="Not Applicable",
        is_terminal=True,
        satisfies_dependency=True,
    ),
)

CONDITION_VARIABLES = (
    ConditionVariableSpec(
        variable_name="property_type",
        data_type="ENUM",
        allowed_values="PLOT|INDIVIDUAL_HOUSE|VILLA|APARTMENT|COMMERCIAL",
        is_required=True,
    ),
    ConditionVariableSpec(
        variable_name="payment_mode",
        data_type="ENUM",
        allowed_values="SELF_FUNDED|LOAN",
        is_required=True,
    ),
    ConditionVariableSpec(variable_name="property_value", data_type="DECIMAL", is_required=True),
    ConditionVariableSpec(
        variable_name="seller_residency",
        data_type="ENUM",
        allowed_values="RESIDENT|NRI",
        default_value="RESIDENT",
    ),
    ConditionVariableSpec(variable_name="num_floors", data_type="INTEGER", default_value="1"),
    ConditionVariableSpec(variable_name="plan_approved", data_type="BOOLEAN"),
    ConditionVariableSpec(variable_name="title_clear", data_type="BOOLEAN"),
)


def build_newres_definition(**overrides: Any) -> WorkflowDefinition:
    phases = (
        PhaseSpec(**NR, phase_id="NR_P01", phase_name="Land & Approvals", sequence_no=1),
        PhaseSpec(**NR, phase_id="NR_P02", phase_name="Construction", sequence_no=2),
    )
    tasks = (
        _task(
            NR,
            "NR_P01",
            "NR_T001",
            "Verify patta, chitta & title documents",
            1,
            estimated_duration_days="7",
            sla_days="10",
            regulation_category="LAND_RECORDS",
            risk_level="HIGH",
            risk_if_skipped="Title dispute / encroachment",
        ),
        _task(
            NR,
            "NR_P01",
            "NR_T002",
            "Soil test report",
            2,
            mandatory_status="OPTIONAL",
            skip_policy="ALLOWED",
            estimated_duration_days="3",
        ),
        _task(
            NR,
            "NR_P01",
            "NR_T003",
            "Building plan approval (DTCP / CMDA / local body)",
            3,
            approval_required=True,
            is_hard_stop=True,
            gate_type="STATUTORY",
            govt_approval_or_inspection="DTCP / local body plan approval",
            estimated_duration_days="30",
            sla_days="45",
            min_duration_days="21",
            max_duration_days="60",
            sla_source="TNCDBR 2019",
        ),
        _task(
            NR,
            "NR_P01",
            "NR_T004",
            "Rectify plan deviations & resubmit",
            4,
            mandatory_status="CONDITIONAL",
            is_remediation=True,
            estimated_duration_days="10",
        ),
        _task(NR, "NR_P02", "NR_T101", "Foundation & plinth", 1, estimated_duration_days="21"),
        _task(
            NR,
            "NR_P02",
            "NR_T102",
            "Roof slab casting",
            2,
            repeat_scope="PER_FLOOR",
            estimated_duration_days="14",
        ),
    )
    deps = (
        _dep(NR, "NR_T003", "NR_T001", dependency_type="FINISH_TO_START"),
        _dep(NR, "NR_T101", "NR_T003", dependency_type="FINISH_TO_START"),
        _dep(NR, "NR_T101", "NR_T002", dependency_group="G_SITE", group_logic="ANY"),
        _dep(NR, "NR_T102", "NR_T101"),
    )
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(
            **NR,
            workflow_name="New Residential Construction",
            description="Individual house construction in Tamil Nadu",
            effective_from=date(2026, 1, 1),
            region="TN",
        ),
        phases=phases,
        tasks=tasks,
        task_dependencies=deps,
        applicability_rules=(
            ApplicabilityRuleSpec(
                **NR,
                rule_id="AR_NR_01",
                condition_variable="num_floors",
                operator="GTE",
                condition_value="1",
                target_task_id="NR_T102",
            ),
        ),
        outcome_rules=(
            OutcomeRuleSpec(
                **NR,
                rule_id="OR_NR_01",
                task_id="NR_T003",
                condition_seq=1,
                condition_variable="plan_approved",
                operator="IS_FALSE",
                outcome_code="PLAN_REJECTED",
                target_task_id="NR_T004",
                action_code="ACTIVATE",
                priority=1,
            ),
        ),
        roles=(
            RoleSpec(role_id="CUSTOMER", role_name="Customer"),
            RoleSpec(role_id="ENGINEER", role_name="Site Engineer"),
            RoleSpec(role_id="INIHOME_OPS", role_name="INIHOME Operations"),
        ),
        exception_types=(
            ExceptionTypeSpec(
                exception_type_id="PLAN_REJECTED", exception_name="Plan rejected", severity="HIGH"
            ),
        ),
        task_exceptions=(
            TaskExceptionSpec(
                **NR,
                task_id="NR_T003",
                exception_type_id="PLAN_REJECTED",
                remediation_task_id="NR_T004",
            ),
        ),
        statuses=STATUSES,
        hard_stops=(
            HardStopSpec(
                **NR,
                hard_stop_id="HS_NR_01",
                task_id="NR_T003",
                blocked_task_id="NR_T101",
                hard_stop_level="ABSOLUTE",
                reason="No construction without sanctioned building plan",
            ),
        ),
        repeat_rules=(
            RepeatRuleSpec(
                **NR,
                task_id="NR_T102",
                repeat_scope="PER_FLOOR",
                repeat_variable="num_floors",
                max_repeats=4,
            ),
        ),
        task_triggers=(
            TaskTriggerSpec(
                **NR,
                trigger_id="TR_NR_01",
                task_id="NR_T004",
                trigger_type="ON_ISSUE",
                event_code="PLAN_REJECTED",
                source_task_id="NR_T003",
            ),
        ),
        condition_variables=CONDITION_VARIABLES,
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


def build_purchase_definition(**overrides: Any) -> WorkflowDefinition:
    phases = (
        PhaseSpec(**PU, phase_id="PU_P01", phase_name="Due Diligence", sequence_no=1),
        PhaseSpec(**PU, phase_id="PU_P02", phase_name="Finance", sequence_no=2),
        PhaseSpec(**PU, phase_id="PU_P03", phase_name="Registration", sequence_no=3),
    )
    tasks = (
        _task(
            PU,
            "PU_P01",
            "PU_T001",
            "Obtain Encumbrance Certificate (30 yrs) from TNREGINET",
            1,
            estimated_duration_days="3",
            sla_days="5",
            regulation_category="REGISTRATION",
        ),
        _task(
            PU,
            "PU_P01",
            "PU_T002",
            "Verify TNRERA project registration",
            2,
            mandatory_status="CONDITIONAL",
            skip_policy="NOT_APPLICABLE_ONLY",
        ),
        _task(
            PU,
            "PU_P01",
            "PU_T003",
            "Legal scrutiny & title opinion",
            3,
            skip_policy="WITH_WAIVER",
            risk_level="HIGH",
        ),
        _task(
            PU,
            "PU_P02",
            "PU_T101",
            "Home loan sanction",
            1,
            mandatory_status="CONDITIONAL",
            skip_policy="NOT_APPLICABLE_ONLY",
            sla_days="21",
        ),
        _task(
            PU,
            "PU_P02",
            "PU_T102",
            "Deduct 1% TDS (Sec 194-IA) & file Form 26QB",
            2,
            mandatory_status="CONDITIONAL",
            skip_policy="NOT_APPLICABLE_ONLY",
        ),
        _task(
            PU,
            "PU_P03",
            "PU_T201",
            "Pay stamp duty (7%) & registration fee (2%)",
            1,
            is_hard_stop=True,
            sla_days="2",
        ),
        _task(
            PU,
            "PU_P03",
            "PU_T202",
            "Register sale deed at Sub-Registrar Office",
            2,
            govt_approval_or_inspection="SRO",
            approval_required=True,
        ),
    )
    deps = (
        _dep(PU, "PU_T003", "PU_T001"),
        _dep(PU, "PU_T003", "PU_T002"),
        _dep(PU, "PU_T201", "PU_T003"),
        _dep(PU, "PU_T201", "PU_T101", dependency_group="G_FUNDS", group_logic="ANY"),
        _dep(PU, "PU_T202", "PU_T201"),
        _dep(PU, "PU_T202", "PU_T102"),
    )
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(
            **PU,
            workflow_name="Purchase of Building & Plot",
            effective_from="2026-01-01",
            region="TN",
            variant_group="PROPERTY_TYPE",
            variant_variable="property_type",
        ),
        phases=phases,
        tasks=tasks,
        task_dependencies=deps,
        applicability_rules=(
            ApplicabilityRuleSpec(
                **PU,
                rule_id="AR_PU_01",
                rule_group_id="RG_RERA",
                group_logic="ALL",
                condition_variable="property_type",
                operator="IN",
                condition_value="APARTMENT|VILLA",
                target_task_id="PU_T002",
            ),
            ApplicabilityRuleSpec(
                **PU,
                rule_id="AR_PU_02",
                condition_variable="payment_mode",
                operator="EQ",
                condition_value="LOAN",
                target_task_id="PU_T101",
            ),
            ApplicabilityRuleSpec(
                **PU,
                rule_id="AR_PU_03",
                condition_variable="property_value",
                operator="GTE",
                condition_value="5000000",
                target_task_id="PU_T102",
            ),
        ),
        outcome_rules=(
            OutcomeRuleSpec(
                **PU, rule_id="OR_PU_02", task_id="PU_T003", priority=2, outcome_code="CLEAR_TITLE"
            ),
            OutcomeRuleSpec(
                **PU,
                rule_id="OR_PU_01",
                task_id="PU_T003",
                priority=1,
                condition_variable="title_clear",
                operator="IS_FALSE",
                outcome_code="TITLE_DEFECT",
                action_code="CANCEL_CASE",
            ),
        ),
        statuses=STATUSES,
        variants=(
            VariantSpec(
                **PU,
                variant_group="PROPERTY_TYPE",
                variant_code="V_PLOT",
                variant_name="Plot",
                variant_value="PLOT",
            ),
            VariantSpec(
                **PU,
                variant_group="PROPERTY_TYPE",
                variant_code="V_APARTMENT",
                variant_name="Apartment",
                variant_value="APARTMENT",
            ),
        ),
        task_variants=(
            TaskVariantSpec(**PU, variant_code="V_PLOT", task_id="PU_T002", is_included=False),
            TaskVariantSpec(
                **PU,
                variant_code="V_APARTMENT",
                task_id="PU_T002",
                mandatory_status="MANDATORY",
                sla_days="7",
            ),
        ),
        hard_stops=(
            HardStopSpec(
                **PU,
                hard_stop_id="HS_PU_01",
                task_id="PU_T201",
                blocked_task_id="PU_T202",
                hard_stop_level="WAIVER_ONLY",
                reason="Deed cannot be registered before duty is paid",
            ),
        ),
        hard_stop_waiver_roles=(
            HardStopWaiverRoleSpec(**PU, task_id="PU_T201", role_id="INIHOME_OPS"),
        ),
        condition_variables=CONDITION_VARIABLES,
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


@pytest.fixture(scope="module")
def newres() -> WorkflowDefinition:
    return build_newres_definition()


@pytest.fixture(scope="module")
def purchase() -> WorkflowDefinition:
    return build_purchase_definition()


def _instance(**kw: Any) -> WorkflowInstanceState:
    base: dict[str, Any] = dict(
        instance_id="INST_PU_0001",
        **PU,
        customer_id="CUST_CHN_042",
        variant_code="V_APARTMENT",
        context_json={
            "property_type": "APARTMENT",
            "payment_mode": "LOAN",
            "property_value": "7500000",
        },
        total_budget="8250000.00",
        created_at=T0,
        updated_at=T0,
    )
    base.update(kw)
    return WorkflowInstanceState(**base)


def _task_state(task_id: str = "PU_T001", **kw: Any) -> TaskInstanceState:
    base: dict[str, Any] = dict(
        task_instance_id=f"TI_{task_id}", instance_id="INST_PU_0001", **PU, task_id=task_id
    )
    base.update(kw)
    return TaskInstanceState(**base)


def _todo_item(group: TodoGroup = TodoGroup.ACTIONABLE_NOW, **kw: Any) -> TodoItem:
    base: dict[str, Any] = dict(
        task_instance_id="TI_PU_T001",
        task_id="PU_T001",
        task_name="Obtain EC",
        phase_id="PU_P01",
        phase_name="Due Diligence",
        phase_sequence_no=1,
        sequence_no=1,
        group=group,
        status="NOT_STARTED",
        mandatory_status="MANDATORY",
    )
    base.update(kw)
    return TodoItem(**base)


def _dashboard(**kw: Any) -> DashboardMetrics:
    base: dict[str, Any] = dict(
        instance_id="INST_PU_0001",
        as_of=T0,
        overall_percent_complete="42.86",
        total_tasks=7,
        applicable_tasks=7,
        closed_tasks=3,
        total_estimated_days="45.5",
        elapsed_days="12",
        remaining_days="33.5",
        total_budget="8250000.00",
        total_estimated_cost="8100000.00",
        total_spent="3150000.75",
        remaining_balance="5099999.25",
    )
    base.update(kw)
    return DashboardMetrics(**base)


# ======================================================================================
# 1. Definition models
# ======================================================================================


class TestWorkflowSpec:
    def test_newres_and_purchase_rows(self) -> None:
        nr = WorkflowSpec(**NR, workflow_name="New Residential Construction", region="TN")
        pu = WorkflowSpec(
            **PU,
            workflow_name="Purchase",
            variant_group="PROPERTY_TYPE",
            variant_variable="property_type",
            effective_from="2026-01-01",
            is_active="Y",
        )
        assert nr.is_active is True and nr.effective_from is None
        assert pu.effective_from == date(2026, 1, 1) and pu.is_active is True
        assert pu.variant_variable == "property_type"

    def test_numeric_version_from_excel_coerced_to_str(self) -> None:
        spec = WorkflowSpec(workflow_id="WF_TN_NEWRES", workflow_version=3, workflow_name="X")
        assert spec.workflow_version == "3"

    def test_blank_cells_become_none_and_whitespace_stripped(self) -> None:
        spec = WorkflowSpec(
            **NR, workflow_name="  New Res  ", description="   ", legacy_workflow_id=""
        )
        assert spec.workflow_name == "New Res"
        assert spec.description is None and spec.legacy_workflow_id is None

    @pytest.mark.parametrize("field", ["workflow_id", "workflow_version", "workflow_name"])
    def test_required_identifier_cannot_be_blank(self, field: str) -> None:
        data = {**NR, "workflow_name": "X", field: ""}
        with pytest.raises(ValidationError):
            WorkflowSpec(**data)


class TestPhaseAndTaskSpec:
    def test_phase(self) -> None:
        p = PhaseSpec(**NR, phase_id="NR_P01", phase_name="Land & Approvals", sequence_no="1")
        assert p.sequence_no == 1

    def test_phase_negative_sequence_rejected(self) -> None:
        with pytest.raises(ValidationError):
            PhaseSpec(**NR, phase_id="NR_P01", phase_name="X", sequence_no=-1)

    def test_task_defaults(self) -> None:
        t = _task(PU, "PU_P01", "PU_T001", "EC", 1)
        assert t.mandatory_status is MandatoryStatus.MANDATORY
        assert t.skip_policy is SkipPolicy.NOT_ALLOWED
        assert t.approval_required is False and t.is_hard_stop is False
        assert t.estimated_duration_days is None and t.sla_days is None

    def test_task_full_row_parses_excel_style_values(self, newres: WorkflowDefinition) -> None:
        t = newres.get_task("NR_T003")
        assert t.approval_required is True and t.is_hard_stop is True
        assert t.govt_approval_or_inspection == "DTCP / local body plan approval"
        assert t.is_govt_step is True
        assert t.estimated_duration_days == Decimal("30") and t.sla_days == Decimal("45")
        assert t.min_duration_days == Decimal("21") and t.max_duration_days == Decimal("60")

    @pytest.mark.parametrize("flag", ["Y", "yes", "TRUE", "1", True])
    def test_task_boolean_flags_accept_excel_truthy(self, flag: Any) -> None:
        assert _task(NR, "NR_P01", "T", "X", 1, approval_required=flag).approval_required is True

    def test_fractional_days(self) -> None:
        assert _task(
            NR, "NR_P01", "T", "X", 1, estimated_duration_days="0.5"
        ).estimated_duration_days == Decimal("0.5")

    def test_min_duration_greater_than_max_rejected(self) -> None:
        with pytest.raises(ValidationError, match="min_duration_days"):
            _task(NR, "NR_P01", "T", "X", 1, min_duration_days="10", max_duration_days="5")

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("mandatory_status", "SOMETIMES"),
            ("skip_policy", "MAYBE"),
            ("sla_days", "-1"),
            ("estimated_duration_days", "abc"),
        ],
    )
    def test_task_invalid_values_rejected(self, field: str, value: Any) -> None:
        with pytest.raises(ValidationError):
            _task(NR, "NR_P01", "T", "X", 1, **{field: value})


class TestDependencyAndRuleSpecs:
    def test_dependency_defaults_and_group_logic(self) -> None:
        d = _dep(PU, "PU_T201", "PU_T101", dependency_group="G_FUNDS", group_logic="ANY")
        assert d.group_logic is GroupLogic.ANY
        assert _dep(PU, "PU_T003", "PU_T001").group_logic is GroupLogic.ALL

    def test_self_dependency_rejected(self) -> None:
        with pytest.raises(ValidationError, match="cannot depend on itself"):
            _dep(NR, "NR_T001", "NR_T001")

    def test_applicability_rule(self) -> None:
        r = ApplicabilityRuleSpec(
            **PU,
            rule_id="AR_PU_01",
            condition_variable="property_type",
            operator="IN",
            condition_value="APARTMENT|VILLA",
            target_task_id="PU_T002",
        )
        assert r.operator is RuleOperator.IN
        assert r.group_logic is GroupLogic.ALL
        assert r.when_false_status is TaskStatus.NOT_APPLICABLE
        assert r.condition_value == "APARTMENT|VILLA"

    def test_applicability_numeric_condition_value_kept_as_str(self) -> None:
        r = ApplicabilityRuleSpec(
            **PU,
            rule_id="AR",
            condition_variable="property_value",
            operator="GTE",
            condition_value=5000000,
        )
        assert r.condition_value == "5000000"

    @pytest.mark.parametrize("op", [o.value for o in RuleOperator])
    def test_all_operators_accepted(self, op: str) -> None:
        r = ApplicabilityRuleSpec(**PU, rule_id="AR", condition_variable="v", operator=op)
        assert r.operator == op

    def test_unknown_operator_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ApplicabilityRuleSpec(**PU, rule_id="AR", condition_variable="v", operator="LIKE")

    def test_outcome_rule(self) -> None:
        o = OutcomeRuleSpec(
            **NR,
            rule_id="OR_NR_01",
            task_id="NR_T003",
            condition_seq="1",
            condition_variable="plan_approved",
            operator="IS_FALSE",
            outcome_code="PLAN_REJECTED",
            target_task_id="NR_T004",
            action_code="ACTIVATE",
            set_variable="plan_status",
            set_value="REJECTED",
            priority="1",
        )
        assert o.action_code is ActionCode.ACTIVATE
        assert o.condition_seq == 1 and o.priority == 1

    def test_outcome_rule_operator_without_variable_rejected(self) -> None:
        with pytest.raises(ValidationError, match="condition_variable"):
            OutcomeRuleSpec(
                **NR, rule_id="OR", task_id="NR_T003", operator="EQ", condition_value="X"
            )

    def test_outcome_rule_unknown_action_code_rejected(self) -> None:
        with pytest.raises(ValidationError):
            OutcomeRuleSpec(**NR, rule_id="OR", task_id="NR_T003", action_code="TELEPORT")


class TestCatalogAndAuxSpecs:
    def test_hard_stop(self) -> None:
        h = HardStopSpec(
            **PU, hard_stop_id="HS_PU_01", task_id="PU_T201", hard_stop_level="WAIVER_ONLY"
        )
        assert h.hard_stop_level is HardStopLevel.WAIVER_ONLY and h.blocked_task_id is None
        assert (
            HardStopSpec(**NR, hard_stop_id="H", task_id="NR_T003").hard_stop_level
            is HardStopLevel.ABSOLUTE
        )

    def test_task_exception(self) -> None:
        e = TaskExceptionSpec(
            **NR, task_id="NR_T003", exception_type_id="PLAN_REJECTED", severity="HIGH"
        )
        assert e.resulting_status is TaskStatus.REMEDIATING
        assert e.severity is ExceptionSeverity.HIGH and e.remediation_task_id is None

    def test_status_spec(self) -> None:
        s = StatusSpec(
            status_code="WAIVED", status_name="Waived", is_terminal="TRUE", satisfies_dependency="Y"
        )
        assert s.status_code is TaskStatus.WAIVED and s.is_terminal and s.satisfies_dependency

    def test_status_spec_unknown_code_rejected(self) -> None:
        with pytest.raises(ValidationError):
            StatusSpec(status_code="LOCKED", status_name="Locked")

    def test_variant_and_task_variant(self) -> None:
        v = VariantSpec(
            **PU,
            variant_group="PROPERTY_TYPE",
            variant_code="V_PLOT",
            variant_name="Plot",
            variant_value="PLOT",
        )
        tv = TaskVariantSpec(**PU, variant_code="V_PLOT", task_id="PU_T002", is_included="N")
        assert v.variant_value == "PLOT"
        assert tv.is_included is False and tv.mandatory_status is None

    def test_repeat_rule(self) -> None:
        r = RepeatRuleSpec(
            **NR,
            task_id="NR_T102",
            repeat_scope="PER_FLOOR",
            repeat_variable="num_floors",
            max_repeats="4",
        )
        assert r.max_repeats == 4

    def test_repeat_rule_max_repeats_must_be_positive(self) -> None:
        with pytest.raises(ValidationError):
            RepeatRuleSpec(**NR, task_id="NR_T102", repeat_scope="PER_FLOOR", max_repeats=0)

    def test_task_trigger(self) -> None:
        t = TaskTriggerSpec(
            **NR,
            trigger_id="TR",
            task_id="NR_T004",
            trigger_type="ON_ISSUE",
            event_code="",
            source_task_id="NR_T003",
            description="Activated when plan approval fails",
        )
        assert t.trigger_type == "ON_ISSUE" and t.event_code is None
        assert t.source_task_id == "NR_T003"

    def test_condition_variable(self) -> None:
        cv = CONDITION_VARIABLES[0]
        assert cv.data_type is VariableDataType.ENUM and cv.is_required is True
        assert "APARTMENT" in (cv.allowed_values or "").split("|")
        assert ConditionVariableSpec(variable_name="x").data_type is VariableDataType.STRING


class TestWorkflowDefinition:
    def test_newres_builds_and_orders(self, newres: WorkflowDefinition) -> None:
        assert newres.key == ("WF_TN_NEWRES", "3")
        assert [p.phase_id for p in newres.ordered_phases()] == ["NR_P01", "NR_P02"]
        assert [t.task_id for t in newres.ordered_tasks()] == [
            "NR_T001",
            "NR_T002",
            "NR_T003",
            "NR_T004",
            "NR_T101",
            "NR_T102",
        ]
        assert [t.task_id for t in newres.tasks_in_phase("NR_P02")] == ["NR_T101", "NR_T102"]

    def test_purchase_builds_and_orders(self, purchase: WorkflowDefinition) -> None:
        assert purchase.key == ("WF_TN_PURCHASE", "3")
        assert [p.phase_id for p in purchase.ordered_phases()] == ["PU_P01", "PU_P02", "PU_P03"]
        assert purchase.ordered_tasks()[-1].task_id == "PU_T202"

    def test_phases_ordered_by_sequence_not_input_order(self) -> None:
        d = build_newres_definition(phases=tuple(reversed(build_newres_definition().phases)))
        assert [p.phase_id for p in d.ordered_phases()] == ["NR_P01", "NR_P02"]

    def test_dependency_lookups(self, purchase: WorkflowDefinition) -> None:
        assert [d.depends_on_task_id for d in purchase.dependencies_of("PU_T003")] == [
            "PU_T001",
            "PU_T002",
        ]
        assert {d.task_id for d in purchase.dependents_of("PU_T201")} == {"PU_T202"}
        assert purchase.dependencies_of("PU_T001") == ()

    def test_rule_lookups(self, purchase: WorkflowDefinition, newres: WorkflowDefinition) -> None:
        assert [r.rule_id for r in purchase.applicability_rules_for("PU_T002")] == ["AR_PU_01"]
        assert [r.rule_id for r in purchase.outcome_rules_for("PU_T003")] == [
            "OR_PU_01",
            "OR_PU_02",
        ]
        assert newres.outcome_rules_for("NR_T001") == ()

    def test_aux_lookups(self, newres: WorkflowDefinition, purchase: WorkflowDefinition) -> None:
        assert newres.hard_stops_for("NR_T003")[0].hard_stop_id == "HS_NR_01"
        assert purchase.waiver_roles_for("PU_T201") == frozenset({"INIHOME_OPS"})
        assert (
            newres.get_task_exception("NR_T003", "PLAN_REJECTED").remediation_task_id == "NR_T004"
        )
        assert newres.triggers_for("NR_T004")[0].source_task_id == "NR_T003"
        overrides = purchase.task_variant_overrides("V_PLOT")
        assert overrides["PU_T002"].is_included is False
        assert purchase.get_condition_variable("payment_mode").allowed_values == "SELF_FUNDED|LOAN"  # type: ignore[union-attr]
        assert purchase.get_condition_variable("unknown") is None

    def test_status_semantics_from_statuses_sheet(self, newres: WorkflowDefinition) -> None:
        assert newres.is_terminal(TaskStatus.COMPLETED) and not newres.is_terminal(
            TaskStatus.BLOCKED
        )
        assert newres.satisfies_dependency(TaskStatus.NOT_APPLICABLE)
        assert not newres.satisfies_dependency(TaskStatus.PENDING_APPROVAL)

    def test_statuses_sheet_overrides_defaults(self) -> None:
        strict = tuple(
            s.model_copy(update={"satisfies_dependency": False})
            if s.status_code is TaskStatus.WAIVED
            else s
            for s in STATUSES
        )
        d = build_purchase_definition(statuses=strict)
        assert d.satisfies_dependency(TaskStatus.WAIVED) is False

    def test_default_status_semantics_without_statuses_sheet(self) -> None:
        d = build_purchase_definition(statuses=())
        assert d.satisfies_dependency(TaskStatus.WAIVED) and d.is_terminal(
            TaskStatus.NOT_APPLICABLE
        )
        assert not d.is_terminal(TaskStatus.REMEDIATING)

    def test_lookup_errors(self, newres: WorkflowDefinition) -> None:
        with pytest.raises(TaskNotFoundError) as exc:
            newres.get_task("NR_T999")
        assert exc.value.task_id == "NR_T999" and exc.value.code == "TASK_NOT_FOUND"
        assert isinstance(exc.value, LookupError)
        with pytest.raises(ExceptionDefinitionNotFoundError):
            newres.get_task_exception("NR_T003", "SOIL_FAILURE")
        with pytest.raises(WorkflowDefinitionError):
            newres.get_phase("NR_P99")
        assert newres.has_task("NR_T001") and not newres.has_task("NR_T999")

    def test_duplicate_task_id_rejected(self) -> None:
        base = build_newres_definition()
        with pytest.raises(WorkflowDefinitionError, match="Duplicate task_id") as exc:
            build_newres_definition(tasks=base.tasks + (base.tasks[0],))
        assert exc.value.sheet == "tasks"

    def test_duplicate_rule_id_rejected(self, purchase: WorkflowDefinition) -> None:
        rules = purchase.applicability_rules + (purchase.applicability_rules[0],)
        with pytest.raises(WorkflowDefinitionError, match="Duplicate rule_id"):
            build_purchase_definition(applicability_rules=rules)

    @pytest.mark.parametrize(
        ("sheet", "row"),
        [
            ("task_dependencies", lambda: (_dep(PU, "PU_T202", "PU_T999"),)),
            ("tasks", lambda: (_task(PU, "PU_P99", "PU_T001", "EC", 1),)),
            (
                "applicability_rules",
                lambda: (
                    ApplicabilityRuleSpec(
                        **PU,
                        rule_id="AR",
                        condition_variable="v",
                        operator="EQ",
                        target_task_id="PU_T999",
                    ),
                ),
            ),
            ("outcome_rules", lambda: (OutcomeRuleSpec(**PU, rule_id="OR", task_id="PU_T999"),)),
            ("hard_stops", lambda: (HardStopSpec(**PU, hard_stop_id="H", task_id="PU_T999"),)),
            (
                "hard_stop_waiver_roles",
                lambda: (HardStopWaiverRoleSpec(**PU, task_id="PU_T999", role_id="R"),),
            ),
            (
                "task_variants",
                lambda: (TaskVariantSpec(**PU, variant_code="V_UNKNOWN", task_id="PU_T002"),),
            ),
        ],
    )
    def test_unknown_reference_rejected(self, sheet: str, row: Any) -> None:
        with pytest.raises(WorkflowDefinitionError, match="Unknown") as exc:
            build_purchase_definition(**{sheet: row()})
        assert exc.value.sheet == sheet

    def test_unknown_role_rejected_when_roles_catalog_supplied(self) -> None:
        with pytest.raises(WorkflowDefinitionError, match="role_id"):
            build_newres_definition(
                task_roles=(TaskRoleSpec(**NR, task_id="NR_T001", role_id="ARCHITECT"),)
            )

    def test_rows_from_other_workflow_rejected(self) -> None:
        foreign = (PhaseSpec(**NR, phase_id="NR_P01", phase_name="X", sequence_no=1),)
        with pytest.raises(WorkflowDefinitionError, match="WF_TN_NEWRES@3"):
            build_purchase_definition(phases=foreign)

    def test_rows_from_other_version_rejected(self) -> None:
        old = tuple(
            t.model_copy(update={"workflow_version": "2"}) for t in build_newres_definition().tasks
        )
        with pytest.raises(WorkflowDefinitionError, match="expected WF_TN_NEWRES@3"):
            build_newres_definition(tasks=old)

    def test_definition_is_hashable_and_round_trips(self, purchase: WorkflowDefinition) -> None:
        assert hash(purchase) == hash(build_purchase_definition())
        clone = WorkflowDefinition.model_validate_json(purchase.model_dump_json())
        assert clone == purchase
        assert isinstance(clone.tasks, tuple)


# ======================================================================================
# 2. Runtime models: Decimal precision & timezone-aware datetimes
# ======================================================================================


class TestMoneyPrecision:
    def test_budget_parsed_as_exact_decimal(self) -> None:
        inst = _instance(total_budget="8250000.50")
        assert inst.total_budget == Decimal("8250000.50") and isinstance(inst.total_budget, Decimal)

    def test_decimal_sum_is_exact(self) -> None:
        a = ExpenseEntry(
            expense_id="E1", instance_id="I", task_id="PU_T201", amount="0.10", recorded_at=T0
        )
        b = ExpenseEntry(
            expense_id="E2", instance_id="I", task_id="PU_T201", amount="0.20", recorded_at=T0
        )
        assert a.amount + b.amount == Decimal("0.30")

    @pytest.mark.parametrize("bad", ["1.234", "NaN", "Infinity", "-1", "abc"])
    def test_invalid_budget_rejected(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            _instance(total_budget=bad)

    @pytest.mark.parametrize("bad", ["0", "0.00", "-500", "10.001"])
    def test_expense_amount_must_be_positive_2dp(self, bad: str) -> None:
        with pytest.raises(ValidationError):
            ExpenseEntry(
                expense_id="E", instance_id="I", task_id="PU_T201", amount=bad, recorded_at=T0
            )

    def test_stamp_duty_expense(self) -> None:
        e = ExpenseEntry(
            expense_id="EXP_001",
            instance_id="INST_PU_0001",
            task_id="PU_T201",
            amount="525000.00",
            category="STAMP_DUTY",
            description="7% stamp duty on 75L guideline value",
            recorded_at=T0,
        )
        assert e.amount == Decimal("525000.00")

    def test_task_costs(self) -> None:
        ts = _task_state("PU_T201", estimated_cost="675000.00", actual_spent="675000.00")
        assert ts.actual_spent == ts.estimated_cost == Decimal("675000.00")
        with pytest.raises(ValidationError):
            _task_state(actual_spent="-1")

    def test_dashboard_remaining_balance_can_be_negative(self) -> None:
        dm = _dashboard(
            total_spent="8300000.00", remaining_balance="-50000.00", is_over_budget=True
        )
        assert dm.remaining_balance == Decimal("-50000.00") and dm.is_over_budget

    def test_dashboard_spent_cannot_be_negative(self) -> None:
        with pytest.raises(ValidationError):
            _dashboard(total_spent="-1")

    @pytest.mark.parametrize("pct", ["-0.01", "100.01", "33.333"])
    def test_percent_bounds_and_precision(self, pct: str) -> None:
        with pytest.raises(ValidationError):
            _dashboard(overall_percent_complete=pct)

    def test_money_serialised_as_string_in_json(self) -> None:
        js = _dashboard().model_dump(mode="json")
        assert js["total_budget"] == "8250000.00"
        assert js["remaining_balance"] == "5099999.25"
        assert js["overall_percent_complete"] == "42.86"


class TestDatetimes:
    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _instance(created_at=datetime(2026, 1, 5, 10, 0), updated_at=T0)

    def test_naive_iso_string_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ExpenseEntry(
                expense_id="E",
                instance_id="I",
                task_id="T",
                amount="1",
                recorded_at="2026-01-05T10:00:00",
            )

    def test_ist_and_utc_are_same_instant(self) -> None:
        ist = datetime(2026, 1, 5, 10, 0, tzinfo=IST)
        inst = _instance(created_at=ist, updated_at=T0)
        assert inst.created_at == T0
        assert ensure_utc(inst.created_at).tzinfo is UTC

    def test_iso_string_with_offset_parsed(self) -> None:
        e = ExpenseEntry(
            expense_id="E",
            instance_id="I",
            task_id="T",
            amount="1",
            recorded_at="2026-01-05T04:30:00Z",
        )
        assert e.recorded_at == T0 and e.recorded_at.utcoffset() == timedelta(0)

    def test_ist_offset_normalised_to_utc_on_every_model(self) -> None:
        ist = datetime(2026, 1, 5, 10, 0, tzinfo=IST)  # == T0
        models = [
            _instance(created_at=ist, updated_at=ist, completed_at=ist),
            _task_state(started_at=ist, due_at=ist, completed_at=ist),
            ExpenseEntry(expense_id="E", instance_id="I", task_id="T", amount="1", recorded_at=ist),
            StatusHistoryEvent(history_id="H", instance_id="I", changed_at=ist),
            _dashboard(as_of=ist, expected_completion_at=ist),
            _todo_item(due_at=ist),
            TodoList(instance_id="I", generated_at=ist),
        ]
        for model in models:
            stamps = [v for v in model.__dict__.values() if isinstance(v, datetime)]
            assert stamps, type(model).__name__
            for value in stamps:
                assert value == T0
                assert value.tzinfo is UTC, (type(model).__name__, value)

    def test_iso_string_with_offset_normalised(self) -> None:
        e = ExpenseEntry(
            expense_id="E",
            instance_id="I",
            task_id="T",
            amount="1",
            recorded_at="2026-01-05T10:00:00+05:30",
        )
        assert e.recorded_at.tzinfo is UTC and e.recorded_at.hour == 4
        assert e.model_dump_json().count("Z") + e.model_dump_json().count("+00:00") >= 1

    def test_instance_updated_before_created_rejected(self) -> None:
        with pytest.raises(ValidationError, match="updated_at"):
            _instance(updated_at=T0 - timedelta(seconds=1))

    def test_instance_completed_before_created_rejected(self) -> None:
        with pytest.raises(ValidationError, match="completed_at"):
            _instance(completed_at=T0 - timedelta(days=1))

    def test_task_completed_before_started_rejected(self) -> None:
        with pytest.raises(ValidationError, match="completed_at"):
            _task_state(started_at=T0, completed_at=T0 - timedelta(hours=1))


class TestRuntimeModels:
    def test_instance_defaults(self) -> None:
        inst = _instance()
        assert inst.current_status == "ACTIVE" and inst.completed_at is None
        assert inst.context_json["payment_mode"] == "LOAN"

    def test_task_instance_defaults(self) -> None:
        ts = _task_state()
        assert ts.status is TaskStatus.NOT_STARTED and ts.version_no == 1
        assert ts.actual_spent == Decimal("0") and ts.instance_key is None

    def test_task_instance_version_no_positive(self) -> None:
        with pytest.raises(ValidationError):
            _task_state(version_no=0)

    def test_repeated_task_instance_key(self) -> None:
        ts = TaskInstanceState(
            task_instance_id="TI_NR_T102_F2",
            instance_id="INST_NR_0001",
            **NR,
            task_id="NR_T102",
            instance_key="FLOOR_2",
            status="IN_PROGRESS",
            started_at=T0,
            due_at=T0 + timedelta(days=14),
        )
        assert ts.instance_key == "FLOOR_2" and ts.status is TaskStatus.IN_PROGRESS

    def test_status_history_event(self) -> None:
        ev = StatusHistoryEvent(
            history_id="H1",
            instance_id="INST_PU_0001",
            task_instance_id="TI_PU_T001",
            task_id="PU_T001",
            old_status="NOT_STARTED",
            new_status="IN_PROGRESS",
            changed_at=T0,
            changed_by_role_id="CUSTOMER",
        )
        assert ev.old_status is TaskStatus.NOT_STARTED and ev.new_status is TaskStatus.IN_PROGRESS

    def test_case_level_event_has_no_task(self) -> None:
        ev = StatusHistoryEvent(
            history_id="H2", instance_id="INST_PU_0001", changed_at=T0, note="CANCEL_CASE"
        )
        assert ev.task_id is None and ev.old_status is None

    def test_transition_result(self) -> None:
        states = [
            _task_state(
                "PU_T001", status="COMPLETED", started_at=T0, completed_at=T0 + timedelta(days=2)
            ),
            _task_state("PU_T003"),
        ]
        ev = StatusHistoryEvent(
            history_id="H1",
            instance_id="INST_PU_0001",
            task_id="PU_T001",
            old_status="IN_PROGRESS",
            new_status="COMPLETED",
            changed_at=T0,
        )
        tr = TransitionResult(instance_state=_instance(), task_states=states, events=[ev])
        assert isinstance(tr.task_states, tuple) and isinstance(tr.events, tuple)
        assert tr.task("PU_T001").status is TaskStatus.COMPLETED
        with pytest.raises(TaskNotFoundError):
            tr.task("PU_T999")

    def test_transition_result_task_ignores_repeated_instances(self) -> None:
        states = [
            TaskInstanceState(
                task_instance_id="TI_1",
                instance_id="I",
                **NR,
                task_id="NR_T102",
                instance_key="FLOOR_1",
            ),
        ]
        tr = TransitionResult(instance_state=_instance(**NR), task_states=states)
        with pytest.raises(TaskNotFoundError):
            tr.task("NR_T102")

    def test_dashboard_with_phases(self) -> None:
        pm = PhaseMetrics(
            phase_id="PU_P01",
            phase_name="Due Diligence",
            sequence_no=1,
            total_tasks=3,
            applicable_tasks=3,
            closed_tasks=3,
            percent_complete="100",
            estimated_cost="25000.00",
            actual_spent="27500.00",
        )
        dm = _dashboard(
            phases=[pm],
            status_counts=[("COMPLETED", 3), ("NOT_STARTED", 4)],
            sla_breached_task_ids=["PU_T101"],
        )
        assert dm.phases[0].percent_complete == Decimal("100")
        assert dict(dm.status_counts)[TaskStatus.COMPLETED] == 3
        assert dm.sla_breached_task_ids == ("PU_T101",)

    def test_todo_list_grouping(self) -> None:
        actionable = _todo_item(allowed_actions=["START"])
        blocked = _todo_item(
            TodoGroup.BLOCKED_OR_REMEDIATING,
            task_id="NR_T003",
            status="REMEDIATING",
            blocked_by_task_ids=["NR_T004"],
            days_remaining="-3",
            is_overdue=True,
        )
        tl = TodoList(
            instance_id="I",
            generated_at=T0,
            actionable_now=[actionable],
            blocked_or_remediating=[blocked],
        )
        assert tl.items(TodoGroup.ACTIONABLE_NOW) == (actionable,)
        assert tl.items(TodoGroup.BLOCKED_OR_REMEDIATING)[0].days_remaining == Decimal("-3")
        assert tl.items(TodoGroup.UPCOMING_LOCKED) == ()
        assert actionable.allowed_actions == (TaskAction.START,)

    def test_todo_item_in_wrong_bucket_rejected(self) -> None:
        with pytest.raises(ValidationError, match="ACTIONABLE_NOW"):
            TodoList(
                instance_id="I", generated_at=T0, in_progress=[_todo_item(TodoGroup.ACTIONABLE_NOW)]
            )

    def test_todo_item_unknown_action_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _todo_item(allowed_actions=["FLY"])


# ======================================================================================
# 3. Immutability & extra="forbid"
# ======================================================================================

FROZEN_SAMPLES: list[tuple[str, Any, str, Any]] = [
    ("WorkflowSpec", lambda: build_newres_definition().workflow, "region", "KA"),
    ("TaskSpec", lambda: build_newres_definition().tasks[0], "sla_days", Decimal("1")),
    ("WorkflowDefinition", build_purchase_definition, "tasks", ()),
    ("WorkflowInstanceState", _instance, "total_budget", Decimal("1")),
    ("TaskInstanceState", _task_state, "status", TaskStatus.COMPLETED),
    ("DashboardMetrics", _dashboard, "remaining_balance", Decimal("0")),
    ("TodoItem", _todo_item, "group", TodoGroup.IN_PROGRESS),
]


@pytest.mark.parametrize(
    ("name", "factory", "field", "value"), FROZEN_SAMPLES, ids=[s[0] for s in FROZEN_SAMPLES]
)
def test_models_are_frozen(name: str, factory: Any, field: str, value: Any) -> None:
    obj = factory()
    with pytest.raises(ValidationError, match="frozen"):
        setattr(obj, field, value)


def test_collections_are_immutable_tuples(purchase: WorkflowDefinition) -> None:
    assert isinstance(purchase.tasks, tuple)
    with pytest.raises(AttributeError):
        purchase.tasks.append(purchase.tasks[0])  # type: ignore[attr-defined]


def test_model_copy_derives_new_state_without_mutating() -> None:
    ts = _task_state()
    started = ts.model_copy(update={"status": TaskStatus.IN_PROGRESS, "started_at": T0})
    assert ts.status is TaskStatus.NOT_STARTED and started.status is TaskStatus.IN_PROGRESS


EXTRA_SAMPLES: list[tuple[type[BaseModel], dict[str, Any]]] = [
    (WorkflowSpec, {**NR, "workflow_name": "X"}),
    (PhaseSpec, {**NR, "phase_id": "P", "phase_name": "X", "sequence_no": 1}),
    (TaskSpec, {**NR, "phase_id": "P", "task_id": "T", "task_name": "X", "sequence_no": 1}),
    (TaskDependencySpec, {**NR, "task_id": "A", "depends_on_task_id": "B"}),
    (ApplicabilityRuleSpec, {**PU, "rule_id": "R", "condition_variable": "v", "operator": "EQ"}),
    (OutcomeRuleSpec, {**PU, "rule_id": "R", "task_id": "T"}),
    (HardStopSpec, {**PU, "hard_stop_id": "H", "task_id": "T"}),
    (TaskExceptionSpec, {**NR, "task_id": "T", "exception_type_id": "E"}),
    (StatusSpec, {"status_code": "COMPLETED", "status_name": "Done"}),
    (VariantSpec, {**PU, "variant_code": "V", "variant_name": "X"}),
    (TaskVariantSpec, {**PU, "variant_code": "V", "task_id": "T"}),
    (RepeatRuleSpec, {**NR, "task_id": "T", "repeat_scope": "PER_FLOOR"}),
    (TaskTriggerSpec, {**NR, "trigger_id": "TR", "task_id": "T", "trigger_type": "ON_COMPLETE"}),
    (ConditionVariableSpec, {"variable_name": "v"}),
    (
        ExpenseEntry,
        {"expense_id": "E", "instance_id": "I", "task_id": "T", "amount": "1", "recorded_at": T0},
    ),
    (StatusHistoryEvent, {"history_id": "H", "instance_id": "I", "changed_at": T0}),
]


@pytest.mark.parametrize(
    ("model", "data"), EXTRA_SAMPLES, ids=[m.__name__ for m, _ in EXTRA_SAMPLES]
)
def test_extra_fields_forbidden(model: type[BaseModel], data: dict[str, Any]) -> None:
    model(**data)  # baseline is valid
    with pytest.raises(ValidationError) as exc:
        model(**data, unexpected_column="x")
    assert exc.value.errors()[0]["type"] == "extra_forbidden"


def test_definition_rejects_unknown_sheet() -> None:
    with pytest.raises(ValidationError):
        WorkflowDefinition(workflow=build_newres_definition().workflow, vendor_orders=())


# ======================================================================================
# 4. Clock & error hierarchy
# ======================================================================================


class TestClock:
    def test_system_clock_is_utc_aware(self) -> None:
        c = SystemClock()
        assert isinstance(c, Clock)
        assert c.now().tzinfo is UTC

    def test_fixed_clock_is_stable_until_moved(self) -> None:
        c = FixedClock(T0)
        assert isinstance(c, Clock)
        assert c.now() == c.now() == T0

    def test_advance_and_chain(self) -> None:
        c = FixedClock(T0)
        assert c.advance(days=10, hours=2, minutes=30, seconds=15).now() == T0 + timedelta(
            days=10, hours=2, minutes=30, seconds=15
        )

    def test_sla_breach_scenario(self) -> None:
        c = FixedClock(T0)
        due = T0 + timedelta(days=5)  # EC SLA = 5 days
        c.advance(days=5)
        assert not c.now() > due
        c.advance(seconds=1)
        assert c.now() > due

    def test_set_normalises_to_utc_and_can_go_back(self) -> None:
        c = FixedClock(T0).advance(days=3)
        c.set(datetime(2026, 1, 5, 10, 0, tzinfo=IST))
        assert c.now() == T0 and c.now().tzinfo is UTC

    def test_constructor_normalises_to_utc(self) -> None:
        assert FixedClock(datetime(2026, 1, 5, 10, 0, tzinfo=IST)).now().tzinfo is UTC

    def test_naive_datetime_rejected(self) -> None:
        with pytest.raises(ValueError, match="Naive"):
            FixedClock(datetime(2026, 1, 5))
        with pytest.raises(ValueError, match="Naive"):
            FixedClock(T0).set(datetime(2026, 1, 5))

    def test_negative_advance_rejected(self) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            FixedClock(T0).advance(days=-1)

    def test_non_datetime_rejected(self) -> None:
        with pytest.raises(TypeError):
            FixedClock("2026-01-05")  # type: ignore[arg-type]


ALL_ERRORS: list[tuple[type[WorkflowEngineError], WorkflowEngineError, str]] = [
    (
        WorkflowDefinitionError,
        WorkflowDefinitionError("bad", sheet="tasks"),
        "WORKFLOW_DEFINITION_INVALID",
    ),
    (
        CyclicDependencyError,
        CyclicDependencyError(["NR_T001", "NR_T003", "NR_T001"]),
        "CYCLIC_DEPENDENCY",
    ),
    (RuleSyntaxError, RuleSyntaxError("bad", expression="__import__('os')"), "RULE_SYNTAX_ERROR"),
    (
        VariableValidationError,
        VariableValidationError("bad", variable="payment_mode"),
        "VARIABLE_VALIDATION_ERROR",
    ),
    (
        InvalidTransitionError,
        InvalidTransitionError("bad", task_id="PU_T001"),
        "INVALID_TRANSITION",
    ),
    (SkipNotAllowedError, SkipNotAllowedError("bad", task_id="PU_T201"), "SKIP_NOT_ALLOWED"),
    (
        HardStopViolationError,
        HardStopViolationError("bad", hard_stop_ids=["HS_PU_01"]),
        "HARD_STOP_VIOLATION",
    ),
    (TaskNotFoundError, TaskNotFoundError("PU_T999"), "TASK_NOT_FOUND"),
    (
        ExceptionDefinitionNotFoundError,
        ExceptionDefinitionNotFoundError("SOIL_FAILURE"),
        "EXCEPTION_DEFINITION_NOT_FOUND",
    ),
]


class TestErrors:
    @pytest.mark.parametrize(
        ("cls", "err", "code"), ALL_ERRORS, ids=[c.__name__ for c, _, _ in ALL_ERRORS]
    )
    def test_hierarchy_and_default_codes(
        self, cls: type, err: WorkflowEngineError, code: str
    ) -> None:
        assert (
            isinstance(err, cls)
            and isinstance(err, WorkflowEngineError)
            and isinstance(err, Exception)
        )
        assert err.code == code
        d = err.to_dict()
        assert set(d) == {"code", "message", "details"} and d["code"] == code
        assert str(err).startswith(f"[{code}]")

    def test_subclass_relationships(self) -> None:
        assert issubclass(CyclicDependencyError, WorkflowDefinitionError)
        assert issubclass(SkipNotAllowedError, InvalidTransitionError)
        assert issubclass(TaskNotFoundError, LookupError)
        assert issubclass(ExceptionDefinitionNotFoundError, LookupError)
        assert not issubclass(HardStopViolationError, InvalidTransitionError)

    def test_cyclic_dependency_details(self) -> None:
        err = CyclicDependencyError(("NR_T001", "NR_T003", "NR_T101", "NR_T001"))
        assert err.cycle_path == ["NR_T001", "NR_T003", "NR_T101", "NR_T001"]
        assert "NR_T001 -> NR_T003 -> NR_T101 -> NR_T001" in err.message
        assert err.details == {"sheet": "dependencies", "cycle_path": err.cycle_path}

    def test_skip_not_allowed_details(self) -> None:
        err = SkipNotAllowedError(
            "Mandatory task cannot be skipped",
            task_id="PU_T201",
            current_status="NOT_STARTED",
            action="WAIVE_TASK",
            reason="SKIP_POLICY_NOT_ALLOWED",
        )
        assert err.details == {
            "task_id": "PU_T201",
            "current_status": "NOT_STARTED",
            "action": "WAIVE_TASK",
            "reason": "SKIP_POLICY_NOT_ALLOWED",
        }

    def test_hard_stop_details(self) -> None:
        err = HardStopViolationError(
            "Stamp duty unpaid",
            task_id="PU_T202",
            hard_stop_ids=["HS_PU_01"],
            reasons=["duty unpaid"],
        )
        assert err.hard_stop_ids == ["HS_PU_01"] and err.details["reasons"] == ["duty unpaid"]

    def test_none_fields_omitted_and_caller_details_win(self) -> None:
        err = InvalidTransitionError("x", task_id="T1", details={"task_id": "OVERRIDE", "extra": 1})
        assert err.details == {"task_id": "OVERRIDE", "extra": 1}

    def test_custom_code_override(self) -> None:
        assert WorkflowEngineError("x", code="CUSTOM").code == "CUSTOM"
        assert TaskNotFoundError("T", code="TASK_GONE").code == "TASK_GONE"

    def test_details_are_copied(self) -> None:
        src = {"a": 1}
        err = WorkflowEngineError("x", details=src)
        src["a"] = 2
        assert err.details == {"a": 1}

    def test_catchable_by_base(self) -> None:
        with pytest.raises(WorkflowEngineError):
            raise SkipNotAllowedError("nope")

    def test_variable_validation_details(self) -> None:
        err = VariableValidationError(
            "invalid property_type",
            variable="property_type",
            expected="ENUM",
            actual="FARMHOUSE",
            allowed_values=("PLOT", "VILLA"),
        )
        assert err.allowed_values == ["PLOT", "VILLA"] and err.details["actual"] == "FARMHOUSE"


# ======================================================================================
# v3 workbook alignment
# ======================================================================================

V3_ACTION_CODES = (
    "ACTIVATE",
    "REOPEN_TASK",
    "RESET_TASK",
    "CANCEL_CASE",
    "START_REMEDIATION",
    "RESUME_ORIGIN_TASK",
    "BLOCK_TASK",
    "AWAIT_DOCUMENT",
    "ESCALATE",
    "APPLY_RECOVERY",
    "CHANGE_REQUEST",
    "SET_VARIANT",
    "SET_NOT_APPLICABLE",
    "CLOSE_INSTANCE",
    "CLOSE_WORKFLOW",
    "CREATE_NEXT_INSTANCE",
    "RELEASE_PAYMENT_MILESTONE",
    "FREEZE_PAYMENT_MILESTONE",
    "DENY_SKIP",
    "REQUEST_WAIVER",
)


class TestV3Enums:
    def test_cancelled_status(self) -> None:
        assert TaskStatus("CANCELLED") is TaskStatus.CANCELLED
        assert TaskStatus.CANCELLED in TERMINAL_TASK_STATUSES
        assert TaskStatus.CANCELLED not in DEPENDENCY_SATISFYING_STATUSES
        assert StatusSpec(status_code="CANCELLED", status_name="Cancelled", is_terminal=True)

    def test_action_codes_match_v3_sheet_exactly(self) -> None:
        assert {a.value for a in ActionCode} == set(V3_ACTION_CODES)
        assert len(ActionCode) == 20

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("reopen_task", ActionCode.REOPEN_TASK),
            (" Block-Task ", ActionCode.BLOCK_TASK),
            ("REOPEN", ActionCode.REOPEN_TASK),
            ("MARK_NOT_APPLICABLE", ActionCode.SET_NOT_APPLICABLE),
            ("resume", ActionCode.RESUME_ORIGIN_TASK),
        ],
    )
    def test_action_code_aliases_and_case(self, raw: str, expected: ActionCode) -> None:
        assert ActionCode(raw) is expected
        rule = OutcomeRuleSpec(**NR, rule_id="R", task_id="T", action_code=raw)
        assert rule.action_code is expected

    def test_aliases_point_at_real_members(self) -> None:
        assert set(ACTION_CODE_ALIASES.values()) <= set(V3_ACTION_CODES)

    @pytest.mark.parametrize("raw", ["START_TASK", "APPROVE", "WAIVE_TASK", "RESOLVE_ISSUE"])
    def test_old_provisional_codes_rejected(self, raw: str) -> None:
        with pytest.raises(ValueError):
            ActionCode(raw)

    def test_variable_data_type_no_longer_provisional(self) -> None:
        assert "PROVISIONAL" not in (VariableDataType.__doc__ or "")


class TestV3DefinitionColumns:
    def test_govt_step(self) -> None:
        t = _task(NR, "P", "T", "Plan", 1, govt_approval_or_inspection="DTCP")
        assert t.govt_approval_or_inspection == "DTCP" and t.is_govt_step
        assert not _task(NR, "P", "T", "Plan", 1).is_govt_step
        assert not _task(NR, "P", "T", "Plan", 1, govt_approval_or_inspection="  ").is_govt_step
        assert _task(NR, "P", "T", "Plan", 1, govt_approval_or_inspection=True).is_govt_step
        assert not _task(NR, "P", "T", "Plan", 1, govt_approval_or_inspection=False).is_govt_step

    def test_hard_stop_id_derived(self) -> None:
        h = HardStopSpec(
            **NR, task_id="NR_T003", regulation_category="TNCDBR", gate_type="STATUTORY"
        )
        assert h.hard_stop_id == "HS-NR_T003"
        assert h.model_dump()["hard_stop_id"] == "HS-NR_T003"
        assert (h.regulation_category, h.gate_type) == ("TNCDBR", "STATUTORY")
        assert HardStopSpec(**NR, hard_stop_id="", task_id="X").hard_stop_id == "HS-X"
        assert HardStopSpec(**NR, hard_stop_id="HS_1", task_id="X").hard_stop_id == "HS_1"
        assert h == HardStopSpec(
            **NR, task_id="NR_T003", regulation_category="TNCDBR", gate_type="STATUTORY"
        )

    def test_checklist_id_derived(self) -> None:
        c = TaskChecklistSpec(
            **NR, task_id="NR_T001", item_text="Check patta", step_no=3, item_type="DOC"
        )
        assert c.checklist_item_id == "NR_T001-3" and c.item_type == "DOC"
        explicit = TaskChecklistSpec(
            **NR, task_id="NR_T001", checklist_item_id="CK1", item_text="x"
        )
        assert explicit.checklist_item_id == "CK1"

    def test_document_id_derived(self) -> None:
        d = TaskDocumentSpec(
            **NR,
            task_id="NR_T003",
            document_name="Sanctioned plan",
            doc_seq=2,
            direction="OUT",
            source_task_id="NR_T003",
        )
        assert d.document_id == "NR_T003-D2" and d.direction == "OUT"

    def test_waiver_role_keyed_by_gate_task(self) -> None:
        w = HardStopWaiverRoleSpec(
            **PU, task_id="PU_T201", role_id="INIHOME_OPS", approval_mode="ANY"
        )
        assert (w.task_id, w.approval_mode) == ("PU_T201", "ANY")
        with pytest.raises(ValidationError):
            HardStopWaiverRoleSpec(**PU, hard_stop_id="HS_PU_01", role_id="INIHOME_OPS")

    def test_variant_version_optional(self) -> None:
        v = VariantSpec(
            workflow_id="WF_TN_PURCHASE",
            variant_code="V",
            variant_name="V",
            thresholds="<= 2 floors",
        )
        assert v.workflow_version is None and v.variant_value is None and v.thresholds

    def test_action_code_spec(self) -> None:
        a = ActionCodeSpec(
            action_code="set_variant", requires_target_task="N", used_in="outcome_rules"
        )
        assert a.action_code is ActionCode.SET_VARIANT and a.action_name is None
        assert a.requires_target_task is False and a.used_in == "outcome_rules"

    def test_condition_variable_scope(self) -> None:
        engine = ConditionVariableSpec(variable_name="num_floors", scope="ENGINE")
        assert engine.is_engine_scope and engine.applies_to("ANY", "9")
        wf = ConditionVariableSpec(
            variable_name="x",
            workflow_id="WF_TN_NEWRES",
            value_constraint=">= 0",
            set_by_task_id="NR_T001",
        )
        assert wf.scope == "WORKFLOW" and not wf.is_engine_scope
        assert wf.applies_to("WF_TN_NEWRES", "3") and not wf.applies_to("WF_TN_PURCHASE", "3")
        pinned = ConditionVariableSpec(
            variable_name="x", workflow_id="WF_TN_NEWRES", workflow_version="2"
        )
        assert not pinned.applies_to("WF_TN_NEWRES", "3")

    def test_role_and_assignment_columns(self) -> None:
        assert (
            RoleSpec(role_id="R", role_name="R", role_category="INTERNAL").role_category
            == "INTERNAL"
        )
        new = TaskRoleSpec(**NR, task_id="T", role_id="R", assignment_type="APPROVER")
        old = TaskRoleSpec(**NR, task_id="T", role_id="R", responsibility="APPROVER")
        assert new == old and old.responsibility == "APPROVER"
        m = WorkflowRoleMapSpec(
            **NR, role_id="R", workflow_role_code="SE", workflow_role_name="Site Eng"
        )
        assert (m.workflow_role_code, m.workflow_role_name) == ("SE", "Site Eng")

    def test_exception_columns(self) -> None:
        et = ExceptionTypeSpec(
            exception_type_id="EX-D",
            exception_name="Delay",
            default_action="block_task",
            engine_behaviour="BLOCK",
            resume_rule="ON_RESOLVE",
        )
        assert et.default_action is ActionCode.BLOCK_TASK
        te = TaskExceptionSpec(
            **NR,
            task_exception_id="TE1",
            task_id="T",
            exception_type_id="EX-F",
            action="ex-f",
            escalation_role_id="INIHOME_OPS",
            trigger_condition="cube strength < 20",
            resolution_detail="Recast",
        )
        assert te.action == "EX-F" and te.task_exception_id == "TE1"

    def test_repeat_rule_columns(self) -> None:
        r = RepeatRuleSpec(
            **NR,
            task_id="T",
            repeat_scope="PER_POUR",
            instance_key="pour_{n}",
            instance_dependency="PREVIOUS",
        )
        assert (r.instance_key, r.instance_dependency) == ("pour_{n}", "PREVIOUS")

    def test_status_mapping(self) -> None:
        m = StatusMappingSpec(legacy_status="ON_HOLD", status_code="BLOCKED")
        assert m.source_status == "ON_HOLD" and m.status_code is TaskStatus.BLOCKED
        d = build_newres_definition(status_mapping=(m,))
        assert d.status_mapping == (m,)


class TestV3DefinitionIntegrity:
    def test_variants_matched_by_workflow_id_and_version_filled(self) -> None:
        v = VariantSpec(workflow_id="WF_TN_NEWRES", variant_code="V_A", variant_name="A")
        d = build_newres_definition(variants=(v,))
        assert d.variants[0].workflow_version == "3"
        other_version = VariantSpec(
            workflow_id="WF_TN_NEWRES", workflow_version="2", variant_code="V_B", variant_name="B"
        )
        assert build_newres_definition(variants=(other_version,)).variants == (other_version,)
        with pytest.raises(WorkflowDefinitionError, match="belongs to WF_TN_PURCHASE"):
            build_newres_definition(
                variants=(VariantSpec(**PU, variant_code="V", variant_name="V"),)
            )

    def test_condition_variables_filtered_by_scope(self) -> None:
        rows = (
            *CONDITION_VARIABLES,
            ConditionVariableSpec(variable_name="global_flag", scope="ENGINE", data_type="BOOLEAN"),
            ConditionVariableSpec(variable_name="buyer_type", workflow_id="WF_TN_PURCHASE"),
            ConditionVariableSpec(
                variable_name="num_floors",
                workflow_id="WF_TN_NEWRES",
                data_type="INTEGER",
                default_value="2",
            ),
        )
        d = build_newres_definition(condition_variables=rows)
        names = [v.variable_name for v in d.condition_variables]
        assert "global_flag" in names and "buyer_type" not in names
        assert names.count("num_floors") == 1
        assert d.get_condition_variable("num_floors").default_value == "2"  # type: ignore[union-attr]

    def test_duplicate_variable_in_same_scope_rejected(self) -> None:
        dup = (*CONDITION_VARIABLES, ConditionVariableSpec(variable_name="num_floors"))
        with pytest.raises(WorkflowDefinitionError, match="Duplicate variable_name"):
            build_newres_definition(condition_variables=dup)

    @pytest.mark.parametrize(
        ("sheet", "rows", "match"),
        [
            (
                "hard_stop_waiver_roles",
                lambda: (HardStopWaiverRoleSpec(**NR, task_id="NR_T001", role_id="INIHOME_OPS"),),
                "not a hard-stop gate",
            ),
            (
                "task_documents",
                lambda: (
                    TaskDocumentSpec(
                        **NR, task_id="NR_T003", document_name="x", source_task_id="NOPE"
                    ),
                ),
                "source_task_id",
            ),
            (
                "task_triggers",
                lambda: (
                    TaskTriggerSpec(
                        **NR,
                        trigger_id="TR",
                        task_id="NR_T004",
                        trigger_type="X",
                        source_task_id="NOPE",
                    ),
                ),
                "source_task_id",
            ),
            (
                "condition_variables",
                lambda: (
                    *CONDITION_VARIABLES,
                    ConditionVariableSpec(
                        variable_name="soil_ok", workflow_id="WF_TN_NEWRES", set_by_task_id="NOPE"
                    ),
                ),
                "set_by_task_id",
            ),
            (
                "task_exceptions",
                lambda: (
                    TaskExceptionSpec(
                        **NR,
                        task_id="NR_T003",
                        exception_type_id="PLAN_REJECTED",
                        escalation_role_id="NOBODY",
                    ),
                ),
                "escalation_role_id",
            ),
            (
                "applicability_rules",
                lambda: (
                    ApplicabilityRuleSpec(
                        **NR, rule_id="AR", condition_variable="undeclared", operator="IS_TRUE"
                    ),
                ),
                "undeclared",
            ),
            (
                "outcome_rules",
                lambda: (
                    OutcomeRuleSpec(
                        **NR,
                        rule_id="OR",
                        task_id="NR_T003",
                        condition_variable="nope",
                        operator="IS_TRUE",
                    ),
                ),
                "nope",
            ),
            (
                "outcome_rules",
                lambda: (
                    OutcomeRuleSpec(**NR, rule_id="OR", task_id="NR_T003", set_variable="nope"),
                ),
                "nope",
            ),
            (
                "outcome_rules",
                lambda: (
                    OutcomeRuleSpec(
                        **NR, rule_id="OR", task_id="NR_T003", guard_rule_group_id="G_NONE"
                    ),
                ),
                "guard_rule_group_id",
            ),
        ],
    )
    def test_new_reference_checks(self, sheet: str, rows: Any, match: str) -> None:
        with pytest.raises(WorkflowDefinitionError, match=match) as exc:
            build_newres_definition(**{sheet: rows()})
        assert exc.value.details["sheet"] == sheet

    def test_task_variables_and_children_of_declared_variables_accepted(self) -> None:
        rules = (
            OutcomeRuleSpec(
                **NR,
                rule_id="OR",
                task_id="NR_T003",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="X",
                set_variable="plan_approved",
                set_value="Y",
            ),
        )
        assert build_newres_definition(outcome_rules=rules).outcome_rules == rules
        # no catalog -> no variable checks (fixtures and partial loads)
        assert build_newres_definition(
            outcome_rules=(
                OutcomeRuleSpec(**NR, rule_id="OR", task_id="NR_T003", set_variable="any.thing"),
            ),
            condition_variables=(),
        )

    def test_task_exception_id_unique(self) -> None:
        rows = tuple(
            TaskExceptionSpec(
                **NR,
                task_exception_id="TE1",
                task_id="NR_T003",
                exception_type_id="PLAN_REJECTED",
                outcome_code=c,
            )
            for c in ("A", "B")
        )
        with pytest.raises(WorkflowDefinitionError, match="task_exception_id"):
            build_newres_definition(task_exceptions=rows)

    def test_derived_hard_stop_ids_must_be_unique(self) -> None:
        stops = (
            HardStopSpec(**NR, task_id="NR_T003", blocked_task_id="NR_T101"),
            HardStopSpec(**NR, task_id="NR_T003", blocked_task_id="NR_T102"),
        )
        with pytest.raises(WorkflowDefinitionError, match="HS-NR_T003"):
            build_newres_definition(hard_stops=stops)

    def test_get_task_exception_lookup(self) -> None:
        rows = (
            TaskExceptionSpec(**NR, task_id="NR_T003", exception_type_id="PLAN_REJECTED"),
            TaskExceptionSpec(
                **NR,
                task_id="NR_T003",
                exception_type_id="PLAN_REJECTED",
                outcome_code="FSI_EXCEEDED",
            ),
        )
        d = build_newres_definition(task_exceptions=rows)
        assert d.get_task_exception("NR_T003", outcome_code="FSI_EXCEEDED") is d.task_exceptions[1]
        assert d.get_task_exception("NR_T003", outcome_code="PLAN_REJECTED") is d.task_exceptions[0]
        assert d.get_task_exception("NR_T003", "PLAN_REJECTED") is d.task_exceptions[0]
        assert (
            d.get_task_exception("NR_T003", "PLAN_REJECTED", outcome_code="FSI_EXCEEDED")
            is d.task_exceptions[1]
        )
        for kw in (
            {},
            {"outcome_code": "UNKNOWN"},
            {"exception_type_id": "PLAN_REJECTED", "outcome_code": "X"},
        ):
            with pytest.raises(ExceptionDefinitionNotFoundError):
                d.get_task_exception("NR_T003", **kw)

    def test_exception_type_lookup(self, newres: WorkflowDefinition) -> None:
        assert newres.get_exception_type("PLAN_REJECTED").severity is ExceptionSeverity.HIGH  # type: ignore[union-attr]
        assert newres.get_exception_type("NOPE") is None


class TestV3RuntimeModels:
    def test_exception_instance_state(self) -> None:
        e = ExceptionInstanceState(
            exception_instance_id="EXI1",
            instance_id="I",
            task_instance_id="I:T",
            task_id="T",
            exception_type_id="EX-D",
            action="await_document",
            raised_at="2026-01-05T10:00:00+05:30",
        )
        assert e.status is ExceptionInstanceStatus.OPEN and e.action is ActionCode.AWAIT_DOCUMENT
        assert e.raised_at.tzinfo is UTC
        resolved = e.model_copy(
            update={"status": ExceptionInstanceStatus.RESOLVED, "resolved_at": e.raised_at}
        )
        assert resolved.status is ExceptionInstanceStatus.RESOLVED

    def test_exception_instance_validation(self) -> None:
        base = {
            "exception_instance_id": "E",
            "instance_id": "I",
            "task_instance_id": "I:T",
            "task_id": "T",
            "exception_type_id": "EX-F",
            "raised_at": T0,
        }
        with pytest.raises(ValidationError, match="needs resolved_at"):
            ExceptionInstanceState(**base, status="RESOLVED")
        with pytest.raises(ValidationError, match="resolved_at must be"):
            ExceptionInstanceState(**base, resolved_at=T0 - timedelta(hours=1))

    def test_external_action_and_transition_result(self) -> None:
        ext = ExternalAction(action_code="release_payment_milestone", task_id="T", rule_id="R")
        assert ext.action_code is ActionCode.RELEASE_PAYMENT_MILESTONE
        r = TransitionResult(instance_state=_instance(), task_states=(), external_actions=(ext,))
        assert r.external_actions == (ext,)
        assert TransitionResult(instance_state=_instance(), task_states=()).external_actions == ()
