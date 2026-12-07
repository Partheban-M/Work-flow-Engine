"""Unit tests for workflow_engine.core.state_machine (Step 3).

Sample data
    WF_TN_NEWRES (construction)
        C01.01 site survey (WAIVER_ONLY boundary hard stop)   C01.02 soil test (ALLOWED skip)
        C01.03 building plan approval (approval + ABSOLUTE gate, EX-F exceptions)
        C01.04 rectify plan deviations (remediation handler) C01.05 special NOC (conditional)
        C01.06 structural design vetting (WITH_WAIVER)       C01.07 bank loan disbursal (LOAN only)
        C01.08 bank technical valuation (guarded by outcome rule)
        C07.07 / C07.08 / C07.09 shuttering / rebar / concrete pour  (PER_FLOOR, max 4)
        C09.01 plastering  C09.02 wall putty  C09.03 painting (ANY)  C09.04 handover
    WF_TN_PURCHASE
        PU_T001 EC  PU_T002 RERA (excluded for PLOT)  PU_T003 loan  PU_T004 stamp duty (gate)
        PU_T005 registration (blocked by stamp-duty hard stop)  PU_T006 movers (START_TO_START)
"""

from __future__ import annotations

import itertools
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from workflow_engine.core.clock import FixedClock
from workflow_engine.core.contracts import (
    TERMINAL_TASK_STATUSES,
    ActionCode,
    ApplicabilityRuleSpec,
    ConditionVariableSpec,
    ExceptionTypeSpec,
    HardStopSpec,
    HardStopWaiverRoleSpec,
    InstanceStatus,
    OutcomeRuleSpec,
    PhaseSpec,
    RepeatRuleSpec,
    RoleSpec,
    TaskDependencySpec,
    TaskExceptionSpec,
    TaskInstanceState,
    TaskRoleSpec,
    TaskSpec,
    TaskStatus,
    TaskVariantSpec,
    TransitionResult,
    VariantSpec,
    WorkflowDefinition,
    WorkflowSpec,
)
from workflow_engine.core.errors import (
    CyclicDependencyError,
    ExceptionDefinitionNotFoundError,
    HardStopViolationError,
    InvalidTransitionError,
    SkipNotAllowedError,
    TaskNotFoundError,
    VariableValidationError,
    WorkflowDefinitionError,
)
from workflow_engine.core.state_machine import (
    DORMANT,
    LOCKED,
    READY,
    ActionRequest,
    TaskAction,
    allowed_actions,
    apply_action,
    get_blocking_task_ids,
    initialize_workflow,
    task_instance_id_for,
    validate_dag,
    validate_definition,
)

pytestmark = pytest.mark.core

UTC = UTC
T0 = datetime(2026, 1, 5, 4, 30, tzinfo=UTC)
NR = {"workflow_id": "WF_TN_NEWRES", "workflow_version": "3"}
PU = {"workflow_id": "WF_TN_PURCHASE", "workflow_version": "3"}
FLOOR_TASKS = ("C07.07", "C07.08", "C07.09")
NS, IP, PA, DONE = (
    TaskStatus.NOT_STARTED,
    TaskStatus.IN_PROGRESS,
    TaskStatus.PENDING_APPROVAL,
    TaskStatus.COMPLETED,
)
NA, WV, BL, RM = (
    TaskStatus.NOT_APPLICABLE,
    TaskStatus.WAIVED,
    TaskStatus.BLOCKED,
    TaskStatus.REMEDIATING,
)
CX = TaskStatus.CANCELLED


# ======================================================================================
# Builders
# ======================================================================================


def _t(scope: dict[str, str], phase: str, task_id: str, seq: int, **kw: Any) -> TaskSpec:
    return TaskSpec(
        **scope, phase_id=phase, task_id=task_id, task_name=task_id, sequence_no=seq, **kw
    )


def _d(scope: dict[str, str], task_id: str, on: str, **kw: Any) -> TaskDependencySpec:
    return TaskDependencySpec(**scope, task_id=task_id, depends_on_task_id=on, **kw)


def _or(rule_id: str, task_id: str, outcome: str, priority: int = 1, **kw: Any) -> OutcomeRuleSpec:
    return OutcomeRuleSpec(
        **NR,
        rule_id=rule_id,
        task_id=task_id,
        condition_variable="task.outcome_code",
        operator="EQ",
        condition_value=outcome,
        priority=priority,
        **kw,
    )


def build_newres(**overrides: Any) -> WorkflowDefinition:
    tasks = (
        _t(NR, "P1", "C01.01", 1, sla_days="5"),
        _t(
            NR,
            "P1",
            "C01.02",
            2,
            skip_policy="ALLOWED",
            mandatory_status="OPTIONAL",
            estimated_duration_days="3",
        ),
        _t(
            NR,
            "P1",
            "C01.03",
            3,
            approval_required=True,
            is_hard_stop=True,
            sla_days="45",
            govt_approval_or_inspection=True,
        ),
        _t(NR, "P1", "C01.04", 4, is_remediation=True, sla_days="10"),
        _t(
            NR, "P1", "C01.05", 5, mandatory_status="CONDITIONAL", skip_policy="NOT_APPLICABLE_ONLY"
        ),
        _t(NR, "P1", "C01.06", 6, skip_policy="WITH_WAIVER", risk_if_skipped="Structural failure"),
        _t(NR, "P1", "C01.07", 7, mandatory_status="CONDITIONAL"),
        _t(NR, "P1", "C01.08", 8),
        _t(NR, "P2", "C07.07", 1, repeat_scope="PER_FLOOR", sla_days="7"),
        _t(NR, "P2", "C07.08", 2, repeat_scope="PER_FLOOR"),
        _t(NR, "P2", "C07.09", 3, repeat_scope="PER_FLOOR"),
        _t(NR, "P3", "C09.01", 1),
        _t(NR, "P3", "C09.02", 2),
        _t(NR, "P3", "C09.03", 3),
        _t(NR, "P3", "C09.04", 4),
    )
    deps = (
        _d(NR, "C01.03", "C01.01"),
        _d(NR, "C01.06", "C01.03"),
        _d(NR, "C07.07", "C01.03", dependency_group="G_APPROVALS", group_logic="ALL"),
        _d(NR, "C07.07", "C01.06", dependency_group="G_APPROVALS", group_logic="ALL"),
        _d(NR, "C07.07", "C01.02"),
        _d(NR, "C07.07", "C01.05"),
        _d(NR, "C07.07", "C01.07"),
        _d(NR, "C07.08", "C07.07"),
        _d(NR, "C07.09", "C07.08"),
        _d(NR, "C09.01", "C07.09"),
        _d(NR, "C09.02", "C07.09"),
        _d(NR, "C09.03", "C09.01", dependency_group="G_SURFACE", group_logic="ANY"),
        _d(NR, "C09.03", "C09.02", dependency_group="G_SURFACE", group_logic="ANY"),
        _d(NR, "C09.04", "C09.03"),
        _d(NR, "C09.04", "C01.05", condition="site.special_noc_required"),
    )
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(**NR, workflow_name="New Residential Construction", region="TN"),
        phases=(
            PhaseSpec(**NR, phase_id="P1", phase_name="Pre-construction", sequence_no=1),
            PhaseSpec(**NR, phase_id="P2", phase_name="Superstructure", sequence_no=2),
            PhaseSpec(**NR, phase_id="P3", phase_name="Finishing", sequence_no=3),
        ),
        tasks=tasks,
        task_dependencies=deps,
        applicability_rules=(
            ApplicabilityRuleSpec(
                **NR,
                rule_id="AR_NOC",
                condition_variable="site.special_noc_required",
                operator="IS_TRUE",
                target_task_id="C01.05",
            ),
            ApplicabilityRuleSpec(
                **NR,
                rule_id="AR_LOAN",
                condition_variable="payment_mode",
                operator="EQ",
                condition_value="LOAN",
                target_task_id="C01.07",
            ),
            ApplicabilityRuleSpec(
                **NR,
                rule_id="AR_G_LOAN",
                rule_group_id="G_LOAN",
                condition_variable="payment_mode",
                operator="EQ",
                condition_value="LOAN",
            ),
        ),
        outcome_rules=(
            _or(
                "OR_NOC_ZONE",
                "C01.01",
                "NOC_ZONE",
                set_variable="site.special_noc_required",
                set_value="Y",
                action_code="ACTIVATE",
                target_task_id="C01.05",
            ),
            _or(
                "OR_VALUATION",
                "C01.01",
                "SURVEY_OK",
                guard_rule_group_id="G_LOAN",
                action_code="ACTIVATE",
                target_task_id="C01.08",
            ),
            _or("OR_LAND_DISPUTE", "C01.01", "LAND_DISPUTE", action_code="CANCEL_CASE"),
            _or(
                "OR_DESIGN_REVISED",
                "C01.06",
                "DESIGN_REVISED",
                action_code="RESET_TASK",
                target_task_id="C01.02",
            ),
            _or(
                "OR_HONEYCOMB",
                "C07.09",
                "HONEYCOMBING",
                action_code="REOPEN_TASK",
                target_task_id="C07.08",
            ),
            _or("OR_SELF_REOPEN", "C09.01", "UNEVEN_FINISH", action_code="REOPEN_TASK"),
        ),
        task_exceptions=(
            TaskExceptionSpec(
                **NR,
                task_id="C01.03",
                exception_type_id="PLAN_REJECTED",
                action="EX-F",
                handler_task_id="C01.04",
            ),
            TaskExceptionSpec(
                **NR,
                task_id="C01.03",
                exception_type_id="SETBACK_VIOLATION",
                action="EX-F",
                handler_task_id="C01.04",
                resume_task_id="C01.01",
            ),
            TaskExceptionSpec(
                **NR, task_id="C01.03", exception_type_id="MISSING_DOCS", action="EX-F"
            ),
            TaskExceptionSpec(
                **NR,
                task_id="C01.01",
                exception_type_id="SURVEYOR_DELAY",
                outcome_code="DELAY",
                action="EX-M",
            ),
            TaskExceptionSpec(
                **NR,
                task_id="C07.08",
                exception_type_id="STEEL_SHORTAGE",
                resulting_status="BLOCKED",
            ),
            TaskExceptionSpec(
                **NR, task_id="C07.09", exception_type_id="CUBE_TEST_FAIL", action="EX-R"
            ),
        ),
        hard_stops=(
            HardStopSpec(
                **NR,
                hard_stop_id="HS_PLAN",
                task_id="C01.03",
                gate_condition="docs.plan_sanctioned",
                hard_stop_level="ABSOLUTE",
                reason="Sanctioned building plan required (TNCDBR 2019)",
            ),
            HardStopSpec(
                **NR,
                hard_stop_id="HS_BOUNDARY",
                task_id="C01.01",
                gate_condition="survey.boundary_ok",
                hard_stop_level="WAIVER_ONLY",
                waiver_allowed=True,
                reason="Boundary dispute unresolved",
            ),
        ),
        hard_stop_waiver_roles=(
            HardStopWaiverRoleSpec(**NR, task_id="C01.01", role_id="INIHOME_OPS"),
        ),
        roles=(
            RoleSpec(role_id="CUSTOMER", role_name="Customer"),
            RoleSpec(role_id="ENGINEER", role_name="Site Engineer"),
            RoleSpec(role_id="INIHOME_OPS", role_name="INIHOME Operations"),
        ),
        task_roles=(
            TaskRoleSpec(**NR, task_id="C01.01", role_id="CUSTOMER"),
            TaskRoleSpec(**NR, task_id="C01.01", role_id="ENGINEER", is_primary=True),
        ),
        repeat_rules=tuple(
            RepeatRuleSpec(
                **NR,
                task_id=t,
                repeat_scope="PER_FLOOR",
                repeat_variable="num_floors",
                max_repeats=4,
            )
            for t in FLOOR_TASKS
        ),
        condition_variables=(
            ConditionVariableSpec(
                variable_name="num_floors", data_type="INTEGER", default_value="1"
            ),
            ConditionVariableSpec(
                variable_name="payment_mode",
                data_type="ENUM",
                allowed_values="SELF_FUNDED|LOAN",
                default_value="SELF_FUNDED",
            ),
            ConditionVariableSpec(
                variable_name="site.special_noc_required", data_type="BOOLEAN", default_value="N"
            ),
            ConditionVariableSpec(variable_name="survey.boundary_ok", data_type="BOOLEAN"),
            ConditionVariableSpec(variable_name="docs.plan_sanctioned", data_type="BOOLEAN"),
        ),
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


def build_purchase(**overrides: Any) -> WorkflowDefinition:
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(
            **PU, workflow_name="Purchase", variant_group="PT", variant_variable="property_type"
        ),
        phases=(PhaseSpec(**PU, phase_id="PU_P1", phase_name="Purchase", sequence_no=1),),
        tasks=(
            _t(PU, "PU_P1", "PU_T001", 1, sla_days="5"),
            _t(PU, "PU_P1", "PU_T002", 2),
            _t(PU, "PU_P1", "PU_T003", 3),
            _t(PU, "PU_P1", "PU_T004", 4, is_hard_stop=True),
            _t(PU, "PU_P1", "PU_T005", 5),
            _t(PU, "PU_P1", "PU_T006", 6),
        ),
        task_dependencies=(
            _d(PU, "PU_T004", "PU_T001"),
            _d(PU, "PU_T004", "PU_T002"),
            _d(PU, "PU_T004", "PU_T003"),
            _d(PU, "PU_T006", "PU_T005", dependency_type="START_TO_START"),
        ),
        variants=(
            VariantSpec(
                **PU,
                variant_group="PT",
                variant_code="V_PLOT",
                variant_name="Plot",
                variant_value="PLOT",
            ),
            VariantSpec(
                **PU,
                variant_group="PT",
                variant_code="V_APT",
                variant_name="Apt",
                variant_value="APARTMENT",
            ),
        ),
        task_variants=(
            TaskVariantSpec(**PU, variant_code="V_PLOT", task_id="PU_T002", is_included=False),
        ),
        applicability_rules=(
            ApplicabilityRuleSpec(
                **PU,
                rule_id="AR_LOAN",
                condition_variable="payment_mode",
                operator="EQ",
                condition_value="LOAN",
                target_task_id="PU_T003",
            ),
        ),
        hard_stops=(
            HardStopSpec(
                **PU,
                hard_stop_id="HS_DUTY",
                task_id="PU_T004",
                blocked_task_id="PU_T005",
                gate_condition="payment.stamp_duty_paid",
                reason="Stamp duty must be paid",
            ),
        ),
        roles=(RoleSpec(role_id="LEGAL", role_name="Legal Advisor"),),
        task_roles=(TaskRoleSpec(**PU, task_id="PU_T001", role_id="LEGAL"),),
        condition_variables=(
            ConditionVariableSpec(
                variable_name="property_type",
                data_type="ENUM",
                allowed_values="PLOT|APARTMENT",
                is_required=True,
            ),
            ConditionVariableSpec(
                variable_name="payment_mode",
                data_type="ENUM",
                allowed_values="SELF_FUNDED|LOAN",
                default_value="SELF_FUNDED",
            ),
            ConditionVariableSpec(variable_name="payment.stamp_duty_paid", data_type="BOOLEAN"),
        ),
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


NEWRES = build_newres()
PURCHASE = build_purchase()


def nr_context(**kw: Any) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "num_floors": 2,
        "payment_mode": "SELF_FUNDED",
        "site": {"special_noc_required": False},
        "survey": {},
        "docs": {},
    }
    ctx.update(kw)
    return ctx


class Flow:
    """Drives one instance through actions; failed actions leave the state untouched."""

    def __init__(self, definition: WorkflowDefinition, context: dict[str, Any], **kw: Any) -> None:
        self.d = definition
        self.clock = FixedClock(T0)
        self._ids = (f"H{i:04d}" for i in itertools.count(1))
        self.r: TransitionResult = initialize_workflow(
            definition,
            instance_id="INST_1",
            customer_id="CUST_CHN_042",
            context=context,
            clock=self.clock,
            id_factory=self.next_id,
            **kw,
        )
        self.history: list[TransitionResult] = [self.r]

    def next_id(self) -> str:
        return next(self._ids)

    def do(
        self,
        action: str,
        task_id: str | None = None,
        key: str | None = None,
        *,
        advance_h: float = 1,
        **kw: Any,
    ) -> TransitionResult:
        self.clock.advance(hours=advance_h)
        req = ActionRequest(action=action, task_id=task_id, instance_key=key, **kw)
        self.r = apply_action(
            self.d,
            self.r.instance_state,
            self.r.task_states,
            req,
            self.clock,
            id_factory=self.next_id,
        )
        self.history.append(self.r)
        return self.r

    def t(self, task_id: str, key: str | None = None) -> TaskInstanceState:
        return next(s for s in self.r.task_states if s.task_id == task_id and s.instance_key == key)

    def st(self, task_id: str, key: str | None = None) -> tuple[TaskStatus, str | None]:
        s = self.t(task_id, key)
        return s.status, s.status_reason

    def blockers(self, task_id: str, key: str | None = None) -> tuple[str, ...]:
        return get_blocking_task_ids(
            self.d, self.r.instance_state, self.r.task_states, task_id, key
        )

    @property
    def tasks(self) -> tuple[TaskInstanceState, ...]:
        return self.r.task_states

    @property
    def case(self) -> InstanceStatus:
        return self.r.instance_state.current_status

    @property
    def ctx(self) -> dict[str, Any]:
        return self.r.instance_state.context_json

    # common journeys -----------------------------------------------------------------

    def approve_plan(self) -> None:
        self.do("START", "C01.03")
        self.do("SUBMIT_FOR_APPROVAL", "C01.03")
        self.do("COMPLETE", "C01.03", context_updates={"docs": {"plan_sanctioned": True}})

    def to_superstructure(self) -> None:
        self.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        self.do("COMPLETE", "C01.02")
        self.approve_plan()
        self.do("COMPLETE", "C01.06")

    def build_floor(self, key: str) -> None:
        for task_id in FLOOR_TASKS:
            self.do("COMPLETE", task_id, key)


@pytest.fixture
def flow() -> Flow:
    return Flow(NEWRES, nr_context())


# ======================================================================================
# 1. DAG validation & initialisation
# ======================================================================================


class TestDag:
    def test_topological_order_respects_every_dependency(self) -> None:
        order = validate_dag(NEWRES)
        pos = {t: i for i, t in enumerate(order)}
        assert set(order) == {t.task_id for t in NEWRES.tasks}
        for dep in NEWRES.task_dependencies:
            assert pos[dep.depends_on_task_id] < pos[dep.task_id]

    def test_order_is_deterministic_by_sequence(self) -> None:
        order = validate_dag(PURCHASE)
        assert order == ("PU_T001", "PU_T002", "PU_T003", "PU_T004", "PU_T005", "PU_T006")
        assert validate_dag(NEWRES) == validate_dag(
            build_newres(task_dependencies=tuple(reversed(NEWRES.task_dependencies)))
        )

    @pytest.mark.parametrize(
        ("extra", "expected_members"),
        [
            ((_d(NR, "C01.01", "C01.03"),), {"C01.01", "C01.03"}),
            ((_d(NR, "C01.01", "C01.06"),), {"C01.01", "C01.03", "C01.06"}),
            (
                (_d(NR, "C01.01", "C09.04"),),
                {
                    "C01.01",
                    "C01.03",
                    "C01.06",
                    "C07.07",
                    "C07.08",
                    "C07.09",
                    "C09.01",
                    "C09.03",
                    "C09.04",
                },
            ),
        ],
    )
    def test_cycle_detected_with_path(
        self, extra: tuple[TaskDependencySpec, ...], expected_members: set[str]
    ) -> None:
        d = build_newres(task_dependencies=NEWRES.task_dependencies + extra)
        with pytest.raises(CyclicDependencyError) as exc:
            validate_dag(d)
        path = exc.value.cycle_path
        assert path[0] == path[-1] and len(path) == len(set(path)) + 1
        assert set(path) <= expected_members and "C01.01" in path
        edges = {(x.depends_on_task_id, x.task_id) for x in d.task_dependencies}
        for a, b in itertools.pairwise(path):
            assert (a, b) in edges, f"{a} -> {b} is not a dependency edge"
        assert exc.value.code == "CYCLIC_DEPENDENCY" and exc.value.details["cycle_path"] == path
        assert isinstance(exc.value, WorkflowDefinitionError)

    def test_conditional_back_edge_skipped_in_cycle_detection(self) -> None:
        # v3 PER_POUR / PER_FLOOR loops close with a conditional back edge
        d = build_newres(
            task_dependencies=NEWRES.task_dependencies
            + (_d(NR, "C01.05", "C09.04", condition="num_floors > 1"),)
        )
        assert validate_dag(d) == validate_dag(NEWRES)

    def test_blank_condition_edge_still_counts_for_cycles(self) -> None:
        d = build_newres(
            task_dependencies=NEWRES.task_dependencies
            + (_d(NR, "C01.05", "C09.04", condition=" "),)
        )
        with pytest.raises(CyclicDependencyError):
            validate_dag(d)

    def test_initialize_rejects_cyclic_definition(self) -> None:
        d = build_newres(task_dependencies=NEWRES.task_dependencies + (_d(NR, "C01.01", "C01.03"),))
        with pytest.raises(CyclicDependencyError):
            Flow(d, nr_context())


class TestInitialization:
    def test_initial_readiness_and_applicability(self, flow: Flow) -> None:
        assert flow.case is InstanceStatus.ACTIVE
        expected = {
            ("C01.01", None): (NS, READY),
            ("C01.02", None): (NS, READY),
            ("C01.03", None): (NS, LOCKED),
            ("C01.04", None): (NA, DORMANT),
            ("C01.05", None): (NA, "APPLICABILITY_RULE"),
            ("C01.06", None): (NS, LOCKED),
            ("C01.07", None): (NA, "APPLICABILITY_RULE"),
            ("C01.08", None): (NS, READY),
            ("C07.07", "floor_1"): (NS, LOCKED),
            ("C07.07", "floor_2"): (NS, LOCKED),
            ("C07.09", "floor_2"): (NS, LOCKED),
            ("C09.03", None): (NS, LOCKED),
            ("C09.04", None): (NS, LOCKED),
        }
        for (task_id, key), status in expected.items():
            assert flow.st(task_id, key) == status, (task_id, key)

    def test_context_triggers_conditional_tasks(self) -> None:
        f = Flow(NEWRES, nr_context(payment_mode="LOAN", site={"special_noc_required": "Y"}))
        assert f.st("C01.05") == (NS, READY)
        assert f.st("C01.07") == (NS, READY)

    def test_instance_fields(self, flow: Flow) -> None:
        inst = flow.r.instance_state
        assert inst.instance_id == "INST_1" and inst.customer_id == "CUST_CHN_042"
        assert (inst.workflow_id, inst.workflow_version) == ("WF_TN_NEWRES", "3")
        assert inst.created_at == inst.updated_at == T0 and inst.completed_at is None
        assert (
            inst.context_json["num_floors"] == 2
            and inst.context_json["site"]["special_noc_required"] is False
        )

    def test_one_creation_event_per_task_instance(self, flow: Flow) -> None:
        events = flow.r.events
        assert len(events) == len(flow.r.task_states) == 8 + 3 * 2 + 4
        assert all(
            e.old_status is None and e.note == "CREATED" and e.changed_at == T0 for e in events
        )
        assert {e.task_instance_id for e in events} == {
            s.task_instance_id for s in flow.r.task_states
        }
        assert [e.history_id for e in events][:2] == ["H0001", "H0002"]

    def test_task_instance_ids_and_roles(self, flow: Flow) -> None:
        assert (
            flow.t("C01.01").task_instance_id
            == task_instance_id_for("INST_1", "C01.01")
            == "INST_1:C01.01"
        )
        assert flow.t("C07.08", "floor_2").task_instance_id == "INST_1:C07.08:floor_2"
        assert flow.t("C01.01").assigned_role_id == "ENGINEER"  # is_primary wins
        assert flow.t("C01.02").assigned_role_id is None
        assert all(s.version_no == 1 and s.started_at is None for s in flow.r.task_states)

    def test_purchase_variant_exclusion(self) -> None:
        plot = Flow(PURCHASE, {"property_type": "PLOT"})
        assert plot.r.instance_state.variant_code == "V_PLOT"
        assert plot.st("PU_T002") == (NA, "EXCLUDED_BY_VARIANT")
        assert plot.st("PU_T003") == (NA, "APPLICABILITY_RULE")
        assert plot.st("PU_T001") == (NS, READY) and plot.st("PU_T004") == (NS, LOCKED)
        assert plot.t("PU_T001").assigned_role_id == "LEGAL"
        apt = Flow(PURCHASE, {"property_type": "APARTMENT"})
        assert apt.r.instance_state.variant_code == "V_APT" and apt.st("PU_T002") == (NS, READY)

    def test_explicit_variant_code(self) -> None:
        f = Flow(PURCHASE, {"property_type": "APARTMENT"}, variant_code="V_PLOT")
        assert f.st("PU_T002") == (NA, "EXCLUDED_BY_VARIANT")

    def test_invalid_context_rejected(self) -> None:
        with pytest.raises(VariableValidationError):
            Flow(NEWRES, nr_context(payment_mode="CASH"))
        with pytest.raises(VariableValidationError):
            Flow(PURCHASE, {})

    def test_deterministic(self) -> None:
        assert Flow(NEWRES, nr_context()).r == Flow(NEWRES, nr_context()).r

    def test_case_with_only_inapplicable_tasks_completes(self) -> None:
        d = build_purchase(
            tasks=(_t(PU, "PU_P1", "PU_T003", 1),),
            task_dependencies=(),
            task_variants=(),
            hard_stops=(),
            task_roles=(),
        )
        f = Flow(d, {"property_type": "PLOT"})
        assert f.case is InstanceStatus.COMPLETED and f.r.events[-1].note == "CASE_COMPLETED"


class TestDependencyLogic:
    def test_all_group_needs_every_row(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("COMPLETE", "C01.02")
        flow.approve_plan()
        assert flow.st("C07.07", "floor_1") == (NS, LOCKED)
        assert flow.blockers("C07.07", "floor_1") == ("C01.06",)
        flow.do("COMPLETE", "C01.06")
        assert flow.st("C07.07", "floor_1") == (NS, READY)

    def test_any_group_needs_one_row(self, flow: Flow) -> None:
        flow.to_superstructure()
        flow.build_floor("floor_1")
        flow.build_floor("floor_2")
        assert flow.st("C09.03") == (NS, LOCKED)
        assert set(flow.blockers("C09.03")) == {"C09.01", "C09.02"}
        flow.do("COMPLETE", "C09.02")
        assert flow.st("C09.03") == (NS, READY) and flow.st("C09.01") == (NS, READY)

    def test_cascade_through_not_applicable_and_waived(self, flow: Flow) -> None:
        # C07.07 also depends on C01.05 / C01.07 (NOT_APPLICABLE) and C01.02 (skipped -> WAIVED)
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("SKIP", "C01.02")
        assert flow.st("C01.02") == (WV, "SKIPPED")
        flow.approve_plan()
        flow.do("SKIP", "C01.06", waiver_approvals=("ENGINEER",))
        assert flow.st("C01.06") == (WV, "SKIPPED_WITH_WAIVER")
        assert flow.st("C07.07", "floor_1") == (NS, READY)
        assert flow.blockers("C07.07", "floor_1") == ()

    def test_unlock_events_emitted(self, flow: Flow) -> None:
        r = flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        unlock = [e for e in r.events if e.note == "UNLOCKED"]
        assert [e.task_id for e in unlock] == ["C01.03"]
        assert (
            unlock[0].old_status is NS
            and unlock[0].new_status is NS
            and unlock[0].status_reason == READY
        )

    def test_conditional_dependency_row(self) -> None:
        def handover_blockers(noc: bool) -> tuple[str, ...]:
            f = Flow(NEWRES, nr_context(site={"special_noc_required": noc}))
            return f.blockers("C09.04")

        assert "C01.05" in handover_blockers(True)
        assert "C01.05" not in handover_blockers(False)

    def test_start_to_start_dependency(self) -> None:
        f = Flow(PURCHASE, {"property_type": "PLOT"})
        assert f.st("PU_T006") == (NS, LOCKED)
        f.do("COMPLETE", "PU_T001")
        f.do("COMPLETE", "PU_T004", context_updates={"payment": {"stamp_duty_paid": True}})
        f.do("START", "PU_T005")
        assert f.st("PU_T006") == (NS, READY)  # predecessor started is enough

    def test_downstream_relocks_when_upstream_reset(self) -> None:
        # C07.07 is READY once C01.06 completes, but the DESIGN_REVISED outcome on C01.06
        # resets the soil test (C01.02), so C07.07 must stay / become LOCKED again.
        f = Flow(NEWRES, nr_context())
        f.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        f.do("COMPLETE", "C01.02")
        f.approve_plan()
        f.do("COMPLETE", "C01.06", outcome_code="DESIGN_REVISED")
        assert f.st("C01.02") == (NS, READY) and f.t("C01.02").version_no == 2
        assert f.st("C07.07", "floor_1") == (NS, LOCKED)
        assert f.blockers("C07.07", "floor_1") == ("C01.02",)


# ======================================================================================
# 2. Standard lifecycle
# ======================================================================================


class TestLifecycle:
    def test_start_sets_timestamps_from_clock(self, flow: Flow) -> None:
        r = flow.do("START", "C01.01", actor_user_id="U1", actor_role_id="CUSTOMER")
        s = flow.t("C01.01")
        now = T0 + timedelta(hours=1)
        assert (s.status, s.status_reason) == (IP, "STARTED")
        assert (
            s.started_at == now and s.due_at == now + timedelta(days=5) and s.completed_at is None
        )
        (ev,) = r.events
        assert (ev.old_status, ev.new_status, ev.changed_at) == (NS, IP, now)
        assert (ev.changed_by_user_id, ev.changed_by_role_id) == ("U1", "CUSTOMER")
        assert r.instance_state.updated_at == now

    def test_due_at_falls_back_to_estimated_duration_or_none(self, flow: Flow) -> None:
        flow.do("START", "C01.02")
        assert flow.t("C01.02").due_at == flow.t("C01.02").started_at + timedelta(days=3)  # type: ignore[operator]
        flow.do("START", "C01.08")
        assert flow.t("C01.08").due_at is None

    def test_approval_flow(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("START", "C01.03")
        with pytest.raises(InvalidTransitionError, match="requires approval"):
            flow.do("COMPLETE", "C01.03", context_updates={"docs": {"plan_sanctioned": True}})
        flow.do("SUBMIT_FOR_APPROVAL", "C01.03")
        assert flow.st("C01.03") == (PA, "AWAITING_APPROVAL")
        flow.do("COMPLETE", "C01.03", context_updates={"docs": {"plan_sanctioned": True}})
        s = flow.t("C01.03")
        assert (s.status, s.status_reason) == (DONE, "COMPLETED")
        assert s.completed_at == flow.clock.now() and s.started_at < s.completed_at  # type: ignore[operator]

    def test_submit_requires_approval_flag(self, flow: Flow) -> None:
        flow.do("START", "C01.01")
        with pytest.raises(InvalidTransitionError, match="does not require approval"):
            flow.do("SUBMIT_FOR_APPROVAL", "C01.01")

    def test_complete_ready_task_directly(self, flow: Flow) -> None:
        r = flow.do("COMPLETE", "C01.02")
        s = flow.t("C01.02")
        assert s.status is DONE and s.started_at == s.completed_at == flow.clock.now()
        assert [(e.old_status, e.new_status) for e in r.events if e.task_id == "C01.02"] == [
            (NS, IP),
            (IP, DONE),
        ]

    def test_complete_with_failed_result_rejected(self, flow: Flow) -> None:
        flow.do("START", "C01.02")
        with pytest.raises(InvalidTransitionError, match="use FAIL"):
            flow.do("COMPLETE", "C01.02", result="FAIL")

    def test_start_locked_task_rejected(self, flow: Flow) -> None:
        with pytest.raises(InvalidTransitionError, match="locked") as exc:
            flow.do("START", "C01.03")
        assert exc.value.details["blocked_by"] == ["C01.01"]
        assert exc.value.current_status == "NOT_STARTED" and exc.value.action == "START"
        assert flow.st("C01.03") == (NS, LOCKED)  # state untouched

    @pytest.mark.parametrize(
        ("setup", "action", "task_id"),
        [
            ([("START", "C01.01")], "START", "C01.01"),
            ([], "SUBMIT_FOR_APPROVAL", "C01.01"),
            ([], "RESOLVE_EXCEPTION", "C01.01"),
            ([("COMPLETE", "C01.02")], "COMPLETE", "C01.02"),
            ([("COMPLETE", "C01.02")], "SKIP", "C01.02"),
            ([], "START", "C01.04"),  # dormant remediation task
            ([], "START", "C01.05"),  # not applicable
        ],
    )
    def test_invalid_transitions(
        self, flow: Flow, setup: list[tuple[str, str]], action: str, task_id: str
    ) -> None:
        for a, t in setup:
            flow.do(a, t)
        with pytest.raises(InvalidTransitionError) as exc:
            flow.do(action, task_id)
        assert exc.value.details["allowed_statuses"]

    def test_cancel_case(self, flow: Flow) -> None:
        flow.do("START", "C01.01")
        r = flow.do("CANCEL", note="Customer withdrew", actor_role_id="CUSTOMER")
        assert flow.case is InstanceStatus.CANCELLED
        *task_events, ev = r.events
        assert (
            ev.task_id is None
            and ev.note == "Customer withdrew"
            and ev.changed_by_role_id == "CUSTOMER"
        )
        # every open task is closed out as CANCELLED; terminal tasks are left alone
        assert flow.st("C01.01") == (CX, "CASE_CANCELLED")
        assert task_events and all(e.new_status is CX for e in task_events)
        assert {e.task_id for e in task_events} == {t.task_id for t in flow.tasks if t.status is CX}
        assert all(t.status in TERMINAL_TASK_STATUSES for t in flow.tasks)
        with pytest.raises(InvalidTransitionError) as exc:
            flow.do("COMPLETE", "C01.01")
        assert exc.value.code == "CASE_NOT_ACTIVE"

    def test_case_completes_when_all_tasks_terminal(self) -> None:
        f = Flow(PURCHASE, {"property_type": "PLOT"})
        f.do("COMPLETE", "PU_T001")
        f.do("COMPLETE", "PU_T004", context_updates={"payment": {"stamp_duty_paid": "Y"}})
        f.do("COMPLETE", "PU_T005")
        assert f.case is InstanceStatus.ACTIVE
        r = f.do("COMPLETE", "PU_T006")
        assert f.case is InstanceStatus.COMPLETED
        assert (
            r.instance_state.completed_at == f.clock.now() and r.events[-1].note == "CASE_COMPLETED"
        )
        with pytest.raises(InvalidTransitionError):
            f.do("CANCEL")

    def test_version_conflict(self, flow: Flow) -> None:
        with pytest.raises(InvalidTransitionError) as exc:
            flow.do("START", "C01.01", expected_version_no=2)
        assert exc.value.code == "VERSION_CONFLICT"
        flow.do("START", "C01.01", expected_version_no=1)

    def test_unknown_task_and_definition_mismatch(self, flow: Flow) -> None:
        with pytest.raises(TaskNotFoundError):
            flow.do("START", "C99.99")
        with pytest.raises(WorkflowDefinitionError, match="does not match"):
            apply_action(
                PURCHASE,
                flow.r.instance_state,
                flow.r.task_states,
                ActionRequest(action="CANCEL"),
                flow.clock,
            )

    def test_context_updates_validated(self, flow: Flow) -> None:
        with pytest.raises(VariableValidationError):
            flow.do("START", "C01.01", context_updates={"payment_mode": "BARTER"})

    def test_apply_action_is_pure(self, flow: Flow) -> None:
        before = flow.r
        snapshot = before.model_dump()
        flow.do("START", "C01.01")
        assert before.model_dump() == snapshot and flow.r is not before

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"action": "START"},
            {"action": "FAIL", "task_id": "C01.01"},
            {"action": "TELEPORT", "task_id": "C01.01"},
        ],
    )
    def test_action_request_validation(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            ActionRequest(**kwargs)

    def test_history_ids_unique_across_actions(self, flow: Flow) -> None:
        flow.to_superstructure()
        ids = [e.history_id for r in flow.history for e in r.events]
        assert len(ids) == len(set(ids))


# ======================================================================================
# 3. Skip policy, waivers & hard stops
# ======================================================================================


class TestSkipPolicy:
    def test_not_allowed(self, flow: Flow) -> None:
        with pytest.raises(SkipNotAllowedError) as exc:
            flow.do("SKIP", "C01.08")
        assert (
            exc.value.reason == "SKIP_POLICY_NOT_ALLOWED" and exc.value.code == "SKIP_NOT_ALLOWED"
        )
        assert isinstance(exc.value, InvalidTransitionError)

    def test_with_waiver_requires_approval(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.approve_plan()
        with pytest.raises(SkipNotAllowedError) as exc:
            flow.do("SKIP", "C01.06")
        assert (
            exc.value.reason == "WAIVER_REQUIRED"
            and exc.value.details["risk_if_skipped"] == "Structural failure"
        )
        flow.do("SKIP", "C01.06", waiver_approvals=("ENGINEER",))
        assert flow.st("C01.06") == (WV, "SKIPPED_WITH_WAIVER")

    def test_allowed(self, flow: Flow) -> None:
        flow.do("START", "C01.02")
        flow.do("SKIP", "C01.02")
        assert flow.st("C01.02") == (WV, "SKIPPED")

    def test_not_applicable_only(self) -> None:
        f = Flow(NEWRES, nr_context(site={"special_noc_required": True}))
        f.do("SKIP", "C01.05")
        assert f.st("C01.05") == (NA, "SKIPPED")

    def test_absolute_gate_cannot_be_skipped(self, flow: Flow) -> None:
        d = build_newres(
            tasks=tuple(
                t.model_copy(update={"skip_policy": "ALLOWED"}) if t.task_id == "C01.03" else t
                for t in NEWRES.tasks
            )
        )
        f = Flow(d, nr_context())
        f.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        with pytest.raises(HardStopViolationError) as exc:
            f.do("SKIP", "C01.03")
        assert exc.value.hard_stop_ids == ["HS_PLAN"]

    def test_variant_skip_policy_override(self) -> None:
        d = build_purchase(
            task_variants=(
                *PURCHASE.task_variants,
                TaskVariantSpec(
                    **PU, variant_code="V_APT", task_id="PU_T001", skip_policy="ALLOWED"
                ),
            )
        )
        apt = Flow(d, {"property_type": "APARTMENT"})
        apt.do("SKIP", "PU_T001")
        assert apt.st("PU_T001") == (WV, "SKIPPED")
        with pytest.raises(SkipNotAllowedError):
            Flow(d, {"property_type": "PLOT"}).do("SKIP", "PU_T001")


class TestWaive:
    def test_waive_with_waiver_policy(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.approve_plan()
        flow.do("WAIVE", "C01.06", waiver_approvals=("INIHOME_OPS",))
        assert flow.st("C01.06") == (WV, "WAIVED")

    def test_waive_via_waivable_hard_stop(self, flow: Flow) -> None:
        with pytest.raises(SkipNotAllowedError, match="cannot be waived"):
            flow.do("WAIVE", "C01.01", waiver_approvals=("CUSTOMER",))  # wrong role
        flow.do("WAIVE", "C01.01", waiver_approvals=("INIHOME_OPS",))
        assert flow.st("C01.01") == (WV, "WAIVED") and flow.st("C01.03") == (NS, READY)

    def test_waive_not_permitted(self, flow: Flow) -> None:
        with pytest.raises(SkipNotAllowedError) as exc:
            flow.do(
                "WAIVE", "C01.02", waiver_approvals=("INIHOME_OPS",)
            )  # ALLOWED policy, no waivable stop
        assert exc.value.reason == "WAIVE_NOT_PERMITTED"


class TestHardStops:
    def _to_plan_approval(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("START", "C01.03")
        flow.do("SUBMIT_FOR_APPROVAL", "C01.03")

    def test_absolute_gate_blocks_until_condition_met(self, flow: Flow) -> None:
        self._to_plan_approval(flow)
        with pytest.raises(HardStopViolationError) as exc:
            flow.do("COMPLETE", "C01.03")
        err = exc.value
        assert err.hard_stop_ids == ["HS_PLAN"] and err.task_id == "C01.03"
        assert err.reasons == ["Sanctioned building plan required (TNCDBR 2019)"]
        assert err.details["levels"] == ["ABSOLUTE"] and err.code == "HARD_STOP_VIOLATION"
        assert flow.st("C01.03") == (PA, "AWAITING_APPROVAL")
        flow.do("COMPLETE", "C01.03", context_updates={"docs": {"plan_sanctioned": "Y"}})
        assert flow.st("C01.03") == (DONE, "COMPLETED")

    def test_absolute_gate_ignores_waivers(self, flow: Flow) -> None:
        self._to_plan_approval(flow)
        with pytest.raises(HardStopViolationError):
            flow.do("COMPLETE", "C01.03", waiver_approvals=("INIHOME_OPS",))

    def test_waiver_only_requires_authorised_role(self, flow: Flow) -> None:
        flow.do("START", "C01.01")
        with pytest.raises(HardStopViolationError) as exc:
            flow.do("COMPLETE", "C01.01")
        assert exc.value.hard_stop_ids == ["HS_BOUNDARY"]
        assert exc.value.details["waiver_roles"] == {"HS_BOUNDARY": ["INIHOME_OPS"]}
        with pytest.raises(HardStopViolationError):
            flow.do("COMPLETE", "C01.01", waiver_approvals=("CUSTOMER", "ENGINEER"))
        r = flow.do("COMPLETE", "C01.01", waiver_approvals=("INIHOME_OPS",))
        assert flow.st("C01.01") == (DONE, "COMPLETED_WITH_WAIVER")
        assert (
            next(e for e in r.events if e.task_id == "C01.01").note
            == "HARD_STOP_WAIVED:HS_BOUNDARY"
        )

    def test_waiver_only_passes_when_condition_met(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        assert flow.st("C01.01") == (DONE, "COMPLETED")

    def test_waiver_only_without_role_table_accepts_any_approval(self) -> None:
        d = build_newres(hard_stop_waiver_roles=())
        f = Flow(d, nr_context())
        f.do("COMPLETE", "C01.01", waiver_approvals=("ANY_ROLE",))
        assert f.st("C01.01") == (DONE, "COMPLETED_WITH_WAIVER")

    def test_blocking_hard_stop_locks_target(self) -> None:
        f = Flow(PURCHASE, {"property_type": "PLOT"})
        assert f.st("PU_T005") == (NS, LOCKED) and f.blockers("PU_T005") == ("PU_T004",)
        with pytest.raises(HardStopViolationError) as exc:
            f.do("START", "PU_T005")
        assert exc.value.hard_stop_ids == ["HS_DUTY"] and exc.value.reasons == [
            "Stamp duty must be paid"
        ]
        f.do("COMPLETE", "PU_T001")
        with pytest.raises(HardStopViolationError):
            f.do("COMPLETE", "PU_T004")  # gate condition: stamp duty not yet paid
        f.do("COMPLETE", "PU_T004", context_updates={"payment": {"stamp_duty_paid": True}})
        assert f.st("PU_T005") == (NS, READY)


# ======================================================================================
# 4. Exceptions & remediation loops
# ======================================================================================


class TestExceptions:
    def _plan_pending(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("START", "C01.03")
        flow.do("SUBMIT_FOR_APPROVAL", "C01.03")

    def test_ex_f_remediation_loop(self, flow: Flow) -> None:
        self._plan_pending(flow)
        r = flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        assert flow.st("C01.03") == (RM, "EXCEPTION:PLAN_REJECTED")
        assert flow.st("C01.04") == (NS, READY)  # handler woke from DORMANT
        assert {e.task_id for e in r.events} >= {"C01.03", "C01.04"}
        assert flow.st("C01.06") == (NS, LOCKED)  # dependents stay locked

        with pytest.raises(InvalidTransitionError, match="Handler task C01.04"):
            flow.do("RESOLVE_EXCEPTION", "C01.03")

        flow.do("START", "C01.04")
        r = flow.do("COMPLETE", "C01.04")
        plan = flow.t("C01.03")
        assert (plan.status, plan.status_reason, plan.version_no) == (IP, "RESUMED", 2)
        assert next(e for e in r.events if e.task_id == "C01.03").note == "HANDLER_DONE:C01.04"

        flow.do("SUBMIT_FOR_APPROVAL", "C01.03")
        flow.do("COMPLETE", "C01.03", context_updates={"docs": {"plan_sanctioned": True}})
        assert flow.st("C01.06") == (NS, READY)

    # -- D1-2: RESOLVE_EXCEPTION is offered only when it can succeed -------------------

    def test_resolve_not_offered_while_handler_unfinished(self, flow: Flow) -> None:
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")  # handler C01.04
        plan = flow.t("C01.03")
        actions = allowed_actions(flow.d, flow.r.instance_state, plan, flow.tasks)
        assert TaskAction.RESOLVE_EXCEPTION not in actions
        with pytest.raises(InvalidTransitionError, match="Handler task C01.04"):
            flow.do("RESOLVE_EXCEPTION", "C01.03")  # the engine agrees
        flow.do("START", "C01.04")  # handler in progress: still not offered
        plan = flow.t("C01.03")
        assert TaskAction.RESOLVE_EXCEPTION not in allowed_actions(
            flow.d, flow.r.instance_state, plan, flow.tasks
        )

    def test_resolve_offered_once_handler_completed(self, flow: Flow) -> None:
        # MISSING_DOCS escalates with a handler that is completed out of band: build that
        # state by finishing C01.04 while C01.03 is still REMEDIATING on PLAN_REJECTED
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        handler_done = [
            t.model_copy(update={"status": TaskStatus.COMPLETED, "status_reason": "COMPLETED"})
            if t.task_id == "C01.04"
            else t
            for t in flow.tasks
        ]
        plan = flow.t("C01.03")
        assert plan.status is TaskStatus.REMEDIATING
        actions = allowed_actions(flow.d, flow.r.instance_state, plan, handler_done)
        assert TaskAction.RESOLVE_EXCEPTION in actions
        result = apply_action(
            flow.d,
            flow.r.instance_state,
            handler_done,
            ActionRequest(action="RESOLVE_EXCEPTION", task_id="C01.03"),
            flow.clock,
        )
        assert result.task("C01.03").status is TaskStatus.IN_PROGRESS

    def test_resolve_offered_when_no_handler(self, flow: Flow) -> None:
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="MISSING_DOCS")  # no handler task
        plan = flow.t("C01.03")
        assert TaskAction.RESOLVE_EXCEPTION in allowed_actions(
            flow.d, flow.r.instance_state, plan, flow.tasks
        )
        flow.do("RESOLVE_EXCEPTION", "C01.03")
        assert flow.st("C01.03") == (IP, "RESUMED")

    def test_resolve_not_offered_when_the_handler_cannot_be_inspected(self, flow: Flow) -> None:
        """Fail closed (owner decision, replaces the earlier "keeps old signature" test):
        without the case's task list, or with a list that does not hold the handler task,
        RESOLVE_EXCEPTION is not offered, because the engine might refuse it."""
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")  # handler C01.04
        plan = flow.t("C01.03")
        inst = flow.r.instance_state
        assert TaskAction.RESOLVE_EXCEPTION not in allowed_actions(flow.d, inst, plan)
        assert TaskAction.RESOLVE_EXCEPTION not in allowed_actions(flow.d, inst, plan, [])
        assert TaskAction.RESOLVE_EXCEPTION not in allowed_actions(flow.d, inst, plan, [plan])
        without_handler = [t for t in flow.tasks if t.task_id != "C01.04"]
        assert TaskAction.RESOLVE_EXCEPTION not in allowed_actions(
            flow.d, inst, plan, without_handler
        )
        # even a finished handler does not help when the list given does not show it
        handler_done = [
            t.model_copy(update={"status": TaskStatus.COMPLETED, "status_reason": "COMPLETED"})
            if t.task_id == "C01.04"
            else t
            for t in flow.tasks
        ]
        assert TaskAction.RESOLVE_EXCEPTION in allowed_actions(flow.d, inst, plan, handler_done)
        assert TaskAction.RESOLVE_EXCEPTION not in allowed_actions(
            flow.d, inst, plan, [t for t in handler_done if t.task_id != "C01.04"]
        )

    def test_resolve_offered_without_a_list_when_there_is_no_handler(self, flow: Flow) -> None:
        """An exception that names no handler task has nothing to inspect: offered."""
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="MISSING_DOCS")
        plan = flow.t("C01.03")
        assert TaskAction.RESOLVE_EXCEPTION in allowed_actions(flow.d, flow.r.instance_state, plan)
        flow.do("RESOLVE_EXCEPTION", "C01.03")
        assert flow.st("C01.03") == (IP, "RESUMED")

    def test_ex_f_handler_reused_creates_new_version(self, flow: Flow) -> None:
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        flow.do("COMPLETE", "C01.04")
        flow.do("SUBMIT_FOR_APPROVAL", "C01.03")
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        handler = flow.t("C01.04")
        assert (handler.status, handler.status_reason, handler.version_no) == (NS, READY, 2)
        assert handler.completed_at is None

    def test_ex_f_resume_task_id(self, flow: Flow) -> None:
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="SETBACK_VIOLATION")
        flow.do("COMPLETE", "C01.04")
        survey, plan = flow.t("C01.01"), flow.t("C01.03")
        assert (survey.status, survey.status_reason, survey.version_no) == (IP, "REOPENED", 2)
        assert survey.completed_at is None and survey.started_at == flow.clock.now()
        assert (plan.status, plan.status_reason, plan.version_no) == (NS, LOCKED, 2)
        assert flow.blockers("C01.03") == ("C01.01",)

    def test_ex_f_without_handler_resolved_explicitly(self, flow: Flow) -> None:
        self._plan_pending(flow)
        flow.do("FAIL", "C01.03", outcome_code="MISSING_DOCS")
        assert flow.st("C01.03") == (RM, "EXCEPTION:MISSING_DOCS")
        flow.do("RESOLVE_EXCEPTION", "C01.03", note="Patta copy uploaded")
        assert flow.st("C01.03") == (IP, "RESUMED")

    def test_ex_r_reopens_with_new_version(self, flow: Flow) -> None:
        flow.to_superstructure()
        flow.do("COMPLETE", "C07.07", "floor_1")
        flow.do("COMPLETE", "C07.08", "floor_1")
        flow.do("START", "C07.09", "floor_1")
        first_start = flow.t("C07.09", "floor_1").started_at
        r = flow.do("FAIL", "C07.09", "floor_1", outcome_code="CUBE_TEST_FAIL")
        pour = flow.t("C07.09", "floor_1")
        assert (pour.status, pour.status_reason, pour.version_no) == (IP, "REOPENED", 2)
        assert pour.started_at == flow.clock.now() != first_start
        assert next(e for e in r.events if e.task_id == "C07.09").note == "REOPENED:CUBE_TEST_FAIL"
        flow.do("COMPLETE", "C07.09", "floor_1", expected_version_no=2)
        assert flow.st("C07.09", "floor_1") == (DONE, "COMPLETED")

    def test_ex_m_blocks_and_resumes(self, flow: Flow) -> None:
        flow.to_superstructure()
        flow.do("COMPLETE", "C07.07", "floor_1")
        flow.do("START", "C07.08", "floor_1")
        flow.do(
            "FAIL", "C07.08", "floor_1", outcome_code="STEEL_SHORTAGE"
        )  # derived from resulting_status
        assert flow.st("C07.08", "floor_1") == (BL, "BLOCKED:STEEL_SHORTAGE")
        assert flow.st("C07.09", "floor_1") == (NS, LOCKED)
        flow.do("RESOLVE_EXCEPTION", "C07.08", "floor_1")
        assert flow.st("C07.08", "floor_1") == (IP, "RESUMED")

    def test_report_issue_before_start_matches_outcome_code(self, flow: Flow) -> None:
        flow.do(
            "REPORT_ISSUE", "C01.01", outcome_code="DELAY"
        )  # matched by task_exceptions.outcome_code
        assert flow.st("C01.01") == (BL, "BLOCKED:DELAY")
        flow.do("RESOLVE_EXCEPTION", "C01.01")
        assert flow.st("C01.01") == (NS, READY)

    def test_fail_requires_started_task(self, flow: Flow) -> None:
        with pytest.raises(InvalidTransitionError):
            flow.do("FAIL", "C01.01", outcome_code="DELAY")

    def test_unknown_exception_code(self, flow: Flow) -> None:
        flow.do("START", "C01.01")
        with pytest.raises(ExceptionDefinitionNotFoundError) as exc:
            flow.do("FAIL", "C01.01", outcome_code="ALIEN_INVASION")
        assert exc.value.exception_id == "ALIEN_INVASION" and exc.value.task_id == "C01.01"

    def test_ex_m_action_is_alias_of_ex_d(self) -> None:
        legacy = TaskExceptionSpec(**NR, task_id="C01.01", exception_type_id="RAIN", action="EX-M")
        f = Flow(build_newres(task_exceptions=(*NEWRES.task_exceptions, legacy)), nr_context())
        f.do("START", "C01.01")
        f.do("FAIL", "C01.01", outcome_code="RAIN")
        assert f.st("C01.01") == (BL, "BLOCKED:RAIN")
        f.do("RESOLVE_EXCEPTION", "C01.01")
        assert f.st("C01.01") == (IP, "RESUMED")


class TestDelayExceptions:
    """EX-D: external / client delay or document hold -> BLOCKED, optional handler,
    explicit RESOLVE_EXCEPTION back to IN_PROGRESS / READY (or to resume_task_id)."""

    DOCS_HOLD = TaskExceptionSpec(
        **NR,
        task_id="C01.03",
        exception_type_id="CLIENT_DOCS_PENDING",
        outcome_code="DOCS_HOLD",
        action="EX-D",
        handler_task_id="C01.04",
    )
    CLIENT_DELAY = TaskExceptionSpec(
        **NR, task_id="C01.03", exception_type_id="CLIENT_DELAY", action="EX-D"
    )
    SURVEY_DISPUTE = TaskExceptionSpec(
        **NR,
        task_id="C01.03",
        exception_type_id="SURVEY_DISPUTE",
        action="ex-d ",
        resume_task_id="C01.01",
    )

    def _flow(self) -> Flow:
        extra = (self.DOCS_HOLD, self.CLIENT_DELAY, self.SURVEY_DISPUTE)
        f = Flow(build_newres(task_exceptions=(*NEWRES.task_exceptions, *extra)), nr_context())
        f.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        return f

    def test_blocks_task_and_records_code(self) -> None:
        f = self._flow()
        f.do("START", "C01.03")
        f.do("SUBMIT_FOR_APPROVAL", "C01.03")
        r = f.do("FAIL", "C01.03", outcome_code="CLIENT_DELAY", note="Owner abroad till March")
        plan = f.t("C01.03")
        assert (plan.status, plan.status_reason, plan.version_no) == (BL, "BLOCKED:CLIENT_DELAY", 1)
        event = next(e for e in r.events if e.task_id == "C01.03")
        assert (event.old_status, event.new_status, event.note) == (
            PA,
            BL,
            "Owner abroad till March",
        )
        assert f.st("C01.06") == (NS, LOCKED)  # dependents wait
        assert f.st("C01.04") == (NA, DORMANT)  # no handler configured for this delay

    def test_resolve_returns_started_task_to_in_progress(self) -> None:
        f = self._flow()
        f.do("START", "C01.03")
        f.do("FAIL", "C01.03", outcome_code="CLIENT_DELAY")
        r = f.do("RESOLVE_EXCEPTION", "C01.03", note="Owner back")
        plan = f.t("C01.03")
        assert (plan.status, plan.status_reason, plan.version_no) == (IP, "RESUMED", 1)
        assert plan.started_at is not None
        assert next(e for e in r.events if e.task_id == "C01.03").note == "Owner back"

    def test_report_before_start_then_resolve_to_ready(self) -> None:
        f = self._flow()
        f.do("REPORT_ISSUE", "C01.03", outcome_code="CLIENT_DELAY")
        assert f.st("C01.03") == (BL, "BLOCKED:CLIENT_DELAY")
        f.do("RESOLVE_EXCEPTION", "C01.03")
        assert f.st("C01.03") == (NS, READY)
        assert f.t("C01.03").started_at is None

    def test_handler_activated_and_must_finish_first(self) -> None:
        f = self._flow()
        f.do("START", "C01.03")
        f.do("FAIL", "C01.03", outcome_code="DOCS_HOLD")  # matched via outcome_code
        assert f.st("C01.03") == (BL, "BLOCKED:DOCS_HOLD")
        assert f.st("C01.04") == (NS, READY)  # document-collection handler woke up
        with pytest.raises(InvalidTransitionError, match="Handler task C01.04"):
            f.do("RESOLVE_EXCEPTION", "C01.03")
        f.do("COMPLETE", "C01.04")
        assert f.st("C01.03") == (BL, "BLOCKED:DOCS_HOLD")  # EX-D never auto-resumes
        f.do("RESOLVE_EXCEPTION", "C01.03")
        assert f.st("C01.03") == (IP, "RESUMED")

    def test_resume_task_id_reopens_upstream(self) -> None:
        f = self._flow()
        f.do("START", "C01.03")
        f.do("FAIL", "C01.03", outcome_code="SURVEY_DISPUTE")  # action " ex-d " normalised
        assert f.st("C01.03") == (BL, "BLOCKED:SURVEY_DISPUTE")
        f.do("RESOLVE_EXCEPTION", "C01.03")
        survey, plan = f.t("C01.01"), f.t("C01.03")
        assert (survey.status, survey.status_reason, survey.version_no) == (IP, "REOPENED", 2)
        assert (plan.status, plan.status_reason, plan.version_no) == (NS, LOCKED, 2)
        assert f.blockers("C01.03") == ("C01.01",)

    def test_blocked_task_offers_resolve(self) -> None:
        f = self._flow()
        f.do("START", "C01.03")
        f.do("FAIL", "C01.03", outcome_code="CLIENT_DELAY")
        assert allowed_actions(f.d, f.r.instance_state, f.t("C01.03")) == (
            TaskAction.RESOLVE_EXCEPTION,
        )


class TestLoadTimeValidation:
    def _with(self, action: str | None, **kw: Any) -> WorkflowDefinition:
        te = TaskExceptionSpec(**NR, task_id="C01.01", exception_type_id="X", action=action, **kw)
        return build_newres(task_exceptions=(*NEWRES.task_exceptions, te))

    def test_unknown_action_rejected_by_initialize(self) -> None:
        with pytest.raises(WorkflowDefinitionError, match="EX-Z") as exc:
            Flow(self._with("EX-Z"), nr_context())
        assert exc.value.details["sheet"] == "task_exceptions"
        assert exc.value.details["row_ref"] == "C01.01/X"
        assert "EX-D" in exc.value.details["allowed"]

    def test_validate_definition_directly(self) -> None:
        with pytest.raises(WorkflowDefinitionError, match="Unknown exception action 'DELAY'"):
            validate_definition(self._with("DELAY"))
        order = validate_definition(NEWRES)
        assert order == validate_dag(NEWRES)

    def test_validate_definition_still_detects_cycles(self) -> None:
        cyc = build_newres(
            task_dependencies=(*NEWRES.task_dependencies, _d(NR, "C01.01", "C09.04"))
        )
        with pytest.raises(CyclicDependencyError):
            validate_definition(cyc)

    @pytest.mark.parametrize(
        "action", ["EX-F", "EX-D", "EX-R", "EX-M", "ex-d", " EX-F ", "REOPEN_TASK", "REOPEN", None]
    )
    def test_known_actions_and_aliases_accepted(self, action: str | None) -> None:
        validate_definition(self._with(action))
        Flow(self._with(action), nr_context())  # initialises without error

    @pytest.mark.parametrize(
        ("resulting_status", "expected"),
        [
            ("BLOCKED", (BL, "BLOCKED:X")),
            ("REMEDIATING", (RM, "EXCEPTION:X")),
            ("IN_PROGRESS", (IP, "REOPENED")),
        ],
    )
    def test_blank_action_derived_from_resulting_status(
        self, resulting_status: str, expected: tuple
    ) -> None:
        f = Flow(self._with(None, resulting_status=resulting_status), nr_context())
        f.do("START", "C01.01")
        f.do("FAIL", "C01.01", outcome_code="X")
        assert f.st("C01.01") == expected


class TestLockedGuards:
    def test_report_issue_on_locked_task_rejected(self, flow: Flow) -> None:
        assert flow.st("C01.03") == (NS, LOCKED)
        with pytest.raises(InvalidTransitionError, match="locked by C01.01") as exc:
            flow.do("REPORT_ISSUE", "C01.03", outcome_code="PLAN_REJECTED")
        assert exc.value.details["blocked_by"] == ["C01.01"]
        assert flow.st("C01.03") == (NS, LOCKED)

    def test_skip_on_locked_task_rejected(self, flow: Flow) -> None:
        assert flow.st("C01.06") == (NS, LOCKED)  # WITH_WAIVER, waits on plan approval
        with pytest.raises(InvalidTransitionError, match="SKIP not allowed: task C01.06 is locked"):
            flow.do("SKIP", "C01.06", waiver_approvals=("INIHOME_OPS",))

    def test_same_actions_allowed_once_ready(self, flow: Flow) -> None:
        flow.do("REPORT_ISSUE", "C01.01", outcome_code="DELAY")  # C01.01 is READY
        assert flow.st("C01.01") == (BL, "BLOCKED:DELAY")
        flow.do("SKIP", "C01.02")  # READY, skip ALLOWED
        assert flow.st("C01.02") == (WV, "SKIPPED")

    def test_remediation_handler_never_locked(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("START", "C01.03")
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        assert flow.st("C01.04") == (NS, READY)

    def test_legacy_remediation_task_id_alias(self) -> None:
        legacy = TaskExceptionSpec(
            **NR, task_id="C01.03", exception_type_id="PLAN_REJECTED", remediation_task_id="C01.04"
        )
        assert legacy.handler_task_id == legacy.remediation_task_id == "C01.04"
        f = Flow(build_newres(task_exceptions=(legacy,)), nr_context())
        f.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        f.do("START", "C01.03")
        f.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")  # no action -> derived EX-F
        assert f.st("C01.03")[0] is RM and f.st("C01.04") == (NS, READY)


# ======================================================================================
# 5. Outcome rules & repeating floor tasks
# ======================================================================================


class TestOutcomeRules:
    def test_activate_and_set_variable(self, flow: Flow) -> None:
        assert flow.st("C01.05") == (NA, "APPLICABILITY_RULE")
        r = flow.do(
            "COMPLETE",
            "C01.01",
            outcome_code="NOC_ZONE",
            context_updates={"survey": {"boundary_ok": True}},
        )
        assert flow.st("C01.05") == (NS, READY)
        assert flow.ctx["site"]["special_noc_required"] is True
        assert "task" not in flow.ctx  # task.* variables are not persisted
        notes = [e.note for e in r.events if e.task_id == "C01.05"]
        assert notes == ["OUTCOME_RULE:OR_NOC_ZONE", "UNLOCKED"]
        assert "C01.05" in flow.blockers("C09.04")  # conditional dependency now active

    def test_guard_false_forces_not_applicable(self, flow: Flow) -> None:
        flow.do(
            "COMPLETE",
            "C01.01",
            outcome_code="SURVEY_OK",
            context_updates={"survey": {"boundary_ok": True}},
        )
        assert flow.st("C01.08") == (NA, "GUARD_FALSE:OR_VALUATION")

    def test_guard_true_keeps_target(self) -> None:
        f = Flow(NEWRES, nr_context(payment_mode="LOAN"))
        f.do(
            "COMPLETE",
            "C01.01",
            outcome_code="SURVEY_OK",
            context_updates={"survey": {"boundary_ok": True}},
        )
        assert f.st("C01.08") == (NS, READY)

    def test_reopen_task_same_floor(self, flow: Flow) -> None:
        flow.to_superstructure()
        flow.build_floor("floor_1")
        flow.do("COMPLETE", "C07.07", "floor_2")
        flow.do("COMPLETE", "C07.08", "floor_2")
        flow.do("COMPLETE", "C07.09", "floor_2", outcome_code="HONEYCOMBING")
        rebar2 = flow.t("C07.08", "floor_2")
        assert (rebar2.status, rebar2.status_reason, rebar2.version_no) == (IP, "REOPENED", 2)
        assert flow.st("C07.08", "floor_1") == (DONE, "COMPLETED")  # other floor untouched

    def test_reopen_task_without_target_reopens_self(self, flow: Flow) -> None:
        flow.to_superstructure()
        flow.build_floor("floor_1")
        flow.build_floor("floor_2")
        flow.do("COMPLETE", "C09.01", outcome_code="UNEVEN_FINISH")
        s = flow.t("C09.01")
        assert (s.status, s.status_reason, s.version_no) == (IP, "REOPENED", 2)

    def test_reset_task(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("COMPLETE", "C01.02")
        flow.approve_plan()
        r = flow.do("COMPLETE", "C01.06", outcome_code="DESIGN_REVISED")
        soil = flow.t("C01.02")
        assert (soil.status, soil.status_reason, soil.version_no) == (NS, READY, 2)
        assert soil.started_at is None and soil.completed_at is None
        assert [e.note for e in r.events if e.task_id == "C01.02"] == [
            "OUTCOME_RULE:OR_DESIGN_REVISED",
            "UNLOCKED",
        ]

    def test_cancel_case_outcome(self, flow: Flow) -> None:
        r = flow.do(
            "COMPLETE",
            "C01.01",
            outcome_code="LAND_DISPUTE",
            context_updates={"survey": {"boundary_ok": True}},
        )
        assert flow.case is InstanceStatus.CANCELLED
        assert r.events[-1].note == "OUTCOME_RULE:OR_LAND_DISPUTE" and r.events[-1].task_id is None
        assert flow.st("C01.03") == (CX, "CASE_CANCELLED")  # open tasks closed out
        with pytest.raises(InvalidTransitionError):
            flow.do("START", "C01.02")

    def test_no_outcome_code_no_rules(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        assert flow.st("C01.08") == (NS, READY) and flow.st("C01.05")[0] is NA

    def test_unknown_action_code_rejected_at_load(self) -> None:
        # only the 20 v3 action_codes exist; anything else fails when the sheet is parsed
        with pytest.raises(ValidationError, match="action_code"):
            _or("OR_X", "C01.02", "X", action_code="APPROVE")


class TestRepeatingFloors:
    @pytest.mark.parametrize(("floors", "expected"), [(1, 1), (3, 3), ("4", 4), (6, 4)])
    def test_floor_instances_created(self, floors: Any, expected: int) -> None:
        f = Flow(NEWRES, nr_context(num_floors=floors))
        for task_id in FLOOR_TASKS:
            keys = [s.instance_key for s in f.r.task_states if s.task_id == task_id]
            assert keys == [f"floor_{i}" for i in range(1, expected + 1)]

    def test_default_one_floor(self) -> None:
        ctx = nr_context()
        del ctx["num_floors"]
        f = Flow(NEWRES, ctx)
        assert [s.instance_key for s in f.r.task_states if s.task_id == "C07.07"] == ["floor_1"]

    def test_floors_chain_sequentially(self) -> None:
        f = Flow(NEWRES, nr_context(num_floors=3))
        f.to_superstructure()
        assert f.st("C07.07", "floor_1") == (NS, READY)
        assert set(f.blockers("C07.07", "floor_2")) == {
            "C07.07:floor_1",
            "C07.08:floor_1",
            "C07.09:floor_1",
        }
        with pytest.raises(InvalidTransitionError):
            f.do("START", "C07.07", "floor_2")

        f.do("COMPLETE", "C07.07", "floor_1")
        assert f.st("C07.08", "floor_1") == (NS, READY)
        assert f.st("C07.07", "floor_2") == (NS, LOCKED)  # previous floor not poured yet
        assert f.blockers("C07.08", "floor_2") == ("C07.07", "C07.08:floor_1")

        f.do("COMPLETE", "C07.08", "floor_1")
        f.do("COMPLETE", "C07.09", "floor_1")
        assert f.st("C07.07", "floor_2") == (NS, READY)
        assert f.st("C07.07", "floor_3") == (NS, LOCKED)
        assert f.st("C09.01") == (NS, LOCKED)  # waits for every floor's pour

        f.build_floor("floor_2")
        f.build_floor("floor_3")
        assert f.st("C09.01") == (NS, READY) and f.st("C09.02") == (NS, READY)

    def test_repeated_task_requires_instance_key(self, flow: Flow) -> None:
        with pytest.raises(TaskNotFoundError, match="floor_1"):
            flow.do("START", "C07.07")
        with pytest.raises(TaskNotFoundError):
            flow.r.task("C07.07")

    def test_full_construction_run_completes_case(self) -> None:
        f = Flow(NEWRES, nr_context(num_floors=2))
        f.to_superstructure()
        f.do("COMPLETE", "C01.08")
        f.build_floor("floor_1")
        f.build_floor("floor_2")
        for task_id in ("C09.01", "C09.02", "C09.03"):
            f.do("COMPLETE", task_id)
        assert f.case is InstanceStatus.ACTIVE
        f.do("COMPLETE", "C09.04")
        assert f.case is InstanceStatus.COMPLETED
        assert all(NEWRES.is_terminal(s.status) for s in f.r.task_states)
        assert f.t("C01.04").status_reason == DORMANT  # never needed


# ======================================================================================
# Helpers
# ======================================================================================


class TestHelpers:
    def _actions(self, f: Flow, task_id: str, key: str | None = None) -> tuple[TaskAction, ...]:
        return allowed_actions(f.d, f.r.instance_state, f.t(task_id, key))

    def test_allowed_actions(self, flow: Flow) -> None:
        A = TaskAction
        assert self._actions(flow, "C01.01") == (A.START, A.COMPLETE, A.WAIVE, A.REPORT_ISSUE)
        assert self._actions(flow, "C01.02") == (A.START, A.COMPLETE, A.SKIP)
        # locked: nothing to do yet - no START, SKIP or REPORT_ISSUE until it is READY
        assert self._actions(flow, "C01.03") == ()
        assert self._actions(flow, "C01.06") == (
            A.WAIVE,
        )  # WITH_WAIVER: waiver may be pre-approved
        assert self._actions(flow, "C01.05") == ()  # not applicable
        flow.do("COMPLETE", "C01.01", context_updates={"survey": {"boundary_ok": True}})
        flow.do("START", "C01.03")
        assert self._actions(flow, "C01.03") == (A.SUBMIT_FOR_APPROVAL, A.FAIL)
        flow.do("SUBMIT_FOR_APPROVAL", "C01.03")
        assert self._actions(flow, "C01.03") == (A.COMPLETE, A.FAIL)
        flow.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        # handler C01.04 is open: not offered with the list, nor (fail closed) without it
        assert self._actions(flow, "C01.03") == ()
        assert allowed_actions(flow.d, flow.r.instance_state, flow.t("C01.03"), flow.tasks) == ()
        flow.do("CANCEL")
        assert self._actions(flow, "C01.04") == ()

    def test_get_blocking_task_ids(self, flow: Flow) -> None:
        assert flow.blockers("C01.01") == ()
        assert flow.blockers("C01.06") == ("C01.03",)
        assert set(flow.blockers("C07.07", "floor_1")) == {"C01.03", "C01.06", "C01.02"}
        with pytest.raises(TaskNotFoundError):
            flow.blockers("C07.07")

    def test_money_fields_untouched_by_transitions(self, flow: Flow) -> None:
        flow.to_superstructure()
        assert all(s.actual_spent == Decimal("0") for s in flow.r.task_states)


# ======================================================================================
# v3 alignment: conditional loops, CANCELLED, the 20 action codes, exception tokens
# ======================================================================================

SURVEY_OK = {"survey": {"boundary_ok": True}}


def _rule(rule_id: str, task_id: str, variable: str, value: str, **kw: Any) -> OutcomeRuleSpec:
    """Outcome rule matching ``variable == value`` (e.g. ``task.action == SKIP``)."""
    return OutcomeRuleSpec(
        **NR,
        rule_id=rule_id,
        task_id=task_id,
        condition_variable=variable,
        operator="EQ",
        condition_value=value,
        priority=1,
        **kw,
    )


def _with_rules(*rules: OutcomeRuleSpec) -> Flow:
    return Flow(build_newres(outcome_rules=(*NEWRES.outcome_rules, *rules)), nr_context())


def _with_exception(**kw: Any) -> Flow:
    te = TaskExceptionSpec(**NR, task_id="C01.08", **kw)
    return Flow(build_newres(task_exceptions=(*NEWRES.task_exceptions, te)), nr_context())


class TestConditionalLoops:
    def test_per_pour_style_loop_initialises(self) -> None:
        # C07.07 -> C07.08 -> C07.09 -> (conditional) C07.07: a runtime loop, not a cycle
        loop = _d(NR, "C07.07", "C07.09", condition="num_floors > 99")
        d = build_newres(task_dependencies=(*NEWRES.task_dependencies, loop))
        assert validate_definition(d) == validate_dag(NEWRES)
        f = Flow(d, nr_context())
        assert "C07.09" not in f.blockers("C07.07", "floor_1")

    def test_conditional_back_edge_applies_at_runtime_when_true(self) -> None:
        loop = _d(NR, "C07.07", "C07.09", condition="num_floors >= 2")
        f = Flow(build_newres(task_dependencies=(*NEWRES.task_dependencies, loop)), nr_context())
        assert "C07.09" in f.blockers("C07.07", "floor_1")

    def test_unconditional_cycle_still_rejected(self) -> None:
        loop = _d(NR, "C07.07", "C07.09")
        with pytest.raises(CyclicDependencyError):
            validate_definition(build_newres(task_dependencies=(*NEWRES.task_dependencies, loop)))


class TestCancelledStatus:
    def test_cancelled_is_terminal_but_not_satisfying(self) -> None:
        assert CX in TERMINAL_TASK_STATUSES
        assert NEWRES.is_terminal(CX) and not NEWRES.satisfies_dependency(CX)

    def test_cancelled_tasks_offer_no_actions(self, flow: Flow) -> None:
        flow.do("CANCEL")
        cancelled = [t for t in flow.tasks if t.status is CX]
        assert cancelled and all(t.status_reason == "CASE_CANCELLED" for t in cancelled)
        assert all(allowed_actions(flow.d, flow.r.instance_state, t) == () for t in cancelled)

    def test_terminal_tasks_keep_their_status_on_cancel(self, flow: Flow) -> None:
        flow.do("COMPLETE", "C01.01", context_updates=SURVEY_OK)
        flow.do("CANCEL")
        assert flow.st("C01.01") == (DONE, "COMPLETED")
        assert flow.st("C01.04") == (NA, DORMANT)


class TestSkipAndWaiveRunOutcomeRules:
    def test_skip_runs_pass_rules(self) -> None:
        f = _with_rules(
            _rule(
                "OR_SKIP",
                "C01.02",
                "task.result",
                "PASS",
                action_code="ACTIVATE",
                target_task_id="C01.04",
            )
        )
        r = f.do("SKIP", "C01.02")
        assert f.st("C01.02") == (WV, "SKIPPED")
        assert f.st("C01.04") == (NS, READY)
        assert "OUTCOME_RULE:OR_SKIP" in [e.note for e in r.events]

    def test_rules_can_tell_skip_from_complete(self) -> None:
        rule = _rule(
            "OR_ON_SKIP",
            "C01.02",
            "task.action",
            "SKIP",
            action_code="ACTIVATE",
            target_task_id="C01.04",
        )
        f = _with_rules(rule)
        f.do("COMPLETE", "C01.02")
        assert f.st("C01.04") == (NA, DORMANT)
        g = _with_rules(rule)
        g.do("SKIP", "C01.02")
        assert g.st("C01.04") == (NS, READY)

    def test_waive_runs_pass_rules(self) -> None:
        f = _with_rules(
            _rule(
                "OR_WAIVED",
                "C01.06",
                "task.action",
                "WAIVE",
                action_code="SET_NOT_APPLICABLE",
                target_task_id="C01.08",
            )
        )
        f.do("WAIVE", "C01.06", waiver_approvals=("INIHOME_OPS",))
        assert f.st("C01.06") == (WV, "WAIVED")
        assert f.st("C01.08") == (NA, "SET_NOT_APPLICABLE:OR_WAIVED")

    def test_deny_skip_rejects_the_skip_only(self) -> None:
        f = _with_rules(_rule("OR_DENY", "C01.02", "task.result", "PASS", action_code="DENY_SKIP"))
        before = f.r
        with pytest.raises(SkipNotAllowedError) as exc:
            f.do("SKIP", "C01.02")
        assert exc.value.details["reason"] == "DENIED_BY_RULE"
        assert exc.value.details["rule_id"] == "OR_DENY"
        assert f.r is before  # nothing applied
        f.do("COMPLETE", "C01.02")  # DENY_SKIP is a no-op outside a skip
        assert f.st("C01.02") == (DONE, "COMPLETED")

    def test_request_waiver_needs_approval_to_skip(self) -> None:
        rule = _rule("OR_WAIVER", "C01.02", "task.result", "PASS", action_code="REQUEST_WAIVER")
        f = _with_rules(rule)
        with pytest.raises(SkipNotAllowedError) as exc:
            f.do("SKIP", "C01.02")
        assert exc.value.details["reason"] == "WAIVER_REQUIRED"
        r = f.do("SKIP", "C01.02", waiver_approvals=("INIHOME_OPS",))
        assert f.st("C01.02") == (WV, "SKIPPED") and r.external_actions == ()

    def test_request_waiver_outside_skip_is_external(self) -> None:
        f = _with_rules(
            _rule("OR_WAIVER", "C01.02", "task.result", "PASS", action_code="REQUEST_WAIVER")
        )
        r = f.do("COMPLETE", "C01.02")
        (ext,) = r.external_actions
        assert (ext.action_code, ext.rule_id, ext.task_id) == (
            ActionCode.REQUEST_WAIVER,
            "OR_WAIVER",
            "C01.02",
        )


class TestRemediationActionCodes:
    def _flow(self) -> Flow:
        return _with_rules(
            _or(
                "OR_ENCROACH",
                "C01.01",
                "ENCROACHMENT",
                action_code="START_REMEDIATION",
                target_task_id="C01.04",
            ),
            _or(
                "OR_RESUME",
                "C01.04",
                "FIXED",
                action_code="RESUME_ORIGIN_TASK",
                target_task_id="C01.01",
            ),
        )

    def test_start_remediation_holds_origin_until_handler_done(self) -> None:
        f = self._flow()
        f.do("COMPLETE", "C01.01", outcome_code="ENCROACHMENT", context_updates=SURVEY_OK)
        origin = f.t("C01.01")
        assert (origin.status, origin.status_reason, origin.version_no) == (
            RM,
            "REMEDIATION:C01.04",
            2,
        )
        assert origin.completed_at is None
        assert f.st("C01.04") == (NS, READY)
        assert f.st("C01.03") == (NS, LOCKED)  # downstream waits again
        with pytest.raises(InvalidTransitionError) as exc:
            f.do("RESOLVE_EXCEPTION", "C01.01")
        assert exc.value.details["handler_task_id"] == "C01.04"
        f.do("COMPLETE", "C01.04")  # auto-resume
        assert f.st("C01.01") == (IP, "RESUMED")

    def test_resume_origin_task_rule(self) -> None:
        f = self._flow()
        f.do("COMPLETE", "C01.01", outcome_code="ENCROACHMENT", context_updates=SURVEY_OK)
        r = f.do("COMPLETE", "C01.04", outcome_code="FIXED")
        assert f.st("C01.01") == (IP, "RESUMED")
        assert "HANDLER_DONE:C01.04" in [e.note for e in r.events if e.task_id == "C01.01"]

    def test_resume_origin_without_target_finds_waiting_tasks(self) -> None:
        # an EX-D hold with a handler never lifts by itself ...
        te = TaskExceptionSpec(
            **NR,
            task_id="C01.08",
            exception_type_id="EX-D",
            outcome_code="NOC",
            handler_task_id="C01.04",
        )
        rule = _or("OR_GO", "C01.04", "NOC_ISSUED", action_code="RESUME_ORIGIN_TASK")
        for rules, expected in (((), (BL, "BLOCKED:NOC")), ((rule,), (IP, "RESUMED"))):
            d = build_newres(
                task_exceptions=(*NEWRES.task_exceptions, te),
                outcome_rules=(*NEWRES.outcome_rules, *rules),
            )
            f = Flow(d, nr_context())
            f.do("START", "C01.08")
            f.do("FAIL", "C01.08", outcome_code="NOC")
            f.do("COMPLETE", "C01.04", outcome_code="NOC_ISSUED")
            # ... unless the handler's RESUME_ORIGIN_TASK rule lifts every task waiting on it
            assert f.st("C01.08") == expected

    def test_start_remediation_needs_target(self) -> None:
        f = _with_rules(_or("OR_BAD", "C01.08", "X", action_code="START_REMEDIATION"))
        with pytest.raises(WorkflowDefinitionError, match="needs target_task_id"):
            f.do("COMPLETE", "C01.08", outcome_code="X")

    def test_apply_recovery_and_change_request_activate_target(self) -> None:
        for code in ("APPLY_RECOVERY", "CHANGE_REQUEST"):
            f = _with_rules(_or("OR_A", "C01.08", "X", action_code=code, target_task_id="C01.04"))
            f.do("COMPLETE", "C01.08", outcome_code="X")
            assert f.st("C01.04") == (NS, READY), code


class TestBlockingActionCodes:
    def _blocked(self, code: str) -> Flow:
        f = _with_rules(_or("OR_HOLD", "C01.08", "HOLD", action_code=code, target_task_id="C01.02"))
        f.do("START", "C01.02")
        f.do("COMPLETE", "C01.08", outcome_code="HOLD")
        return f

    def test_block_task(self) -> None:
        f = self._blocked("BLOCK_TASK")
        assert f.st("C01.02") == (BL, "BLOCKED:OR_HOLD")
        assert TaskAction.RESOLVE_EXCEPTION in allowed_actions(
            f.d, f.r.instance_state, f.t("C01.02")
        )
        f.do("RESOLVE_EXCEPTION", "C01.02")
        assert f.st("C01.02") == (IP, "RESUMED")

    def test_await_document(self) -> None:
        f = self._blocked("AWAIT_DOCUMENT")
        assert f.st("C01.02") == (BL, "AWAITING_DOCUMENT:OR_HOLD")
        f.do("RESOLVE_EXCEPTION", "C01.02")
        assert f.st("C01.02") == (IP, "RESUMED")

    def test_block_never_started_task_resolves_to_ready(self) -> None:
        f = _with_rules(
            _or("OR_HOLD", "C01.08", "HOLD", action_code="BLOCK_TASK", target_task_id="C01.02")
        )
        f.do("COMPLETE", "C01.08", outcome_code="HOLD")
        assert f.st("C01.02") == (BL, "BLOCKED:OR_HOLD")
        f.do("RESOLVE_EXCEPTION", "C01.02")
        assert f.st("C01.02") == (NS, READY)

    def test_terminal_targets_are_not_blocked(self) -> None:
        f = _with_rules(_or("OR_HOLD", "C01.08", "HOLD", action_code="BLOCK_TASK"))
        f.do("COMPLETE", "C01.08", outcome_code="HOLD")  # target defaults to itself
        assert f.st("C01.08") == (DONE, "COMPLETED")

    def test_set_not_applicable(self) -> None:
        f = _with_rules(
            _or(
                "OR_NA",
                "C01.01",
                "NO_LOAN",
                action_code="SET_NOT_APPLICABLE",
                target_task_id="C01.08",
            )
        )
        f.do("COMPLETE", "C01.01", outcome_code="NO_LOAN", context_updates=SURVEY_OK)
        assert f.st("C01.08") == (NA, "SET_NOT_APPLICABLE:OR_NA")


class TestCaseLevelActionCodes:
    @pytest.mark.parametrize("code", ["CLOSE_WORKFLOW"])
    def test_close_completes_case_and_cancels_open_tasks(self, code: str) -> None:
        f = _with_rules(_or("OR_CLOSE", "C01.08", "SOLD", action_code=code))
        r = f.do("COMPLETE", "C01.08", outcome_code="SOLD")
        assert f.case is InstanceStatus.COMPLETED
        assert r.instance_state.completed_at == f.clock.now()
        assert f.st("C01.02") == (CX, "CASE_CLOSED")
        assert f.st("C01.08") == (DONE, "COMPLETED")
        assert r.events[-1].task_id is None and r.events[-1].note == f"{code}:OR_CLOSE"
        with pytest.raises(InvalidTransitionError) as exc:
            f.do("START", "C01.02")
        assert exc.value.code == "CASE_NOT_ACTIVE"

    @pytest.mark.parametrize(
        "code",
        [
            "ESCALATE",
            "CREATE_NEXT_INSTANCE",
            "RELEASE_PAYMENT_MILESTONE",
            "FREEZE_PAYMENT_MILESTONE",
        ],
    )
    def test_external_action_codes(self, code: str) -> None:
        f = _with_rules(_or("OR_EXT", "C01.08", "GO", action_code=code, target_task_id="C09.04"))
        r = f.do("COMPLETE", "C01.08", outcome_code="GO")
        (ext,) = r.external_actions
        assert ext.action_code is ActionCode(code)
        assert (ext.task_id, ext.target_task_id, ext.rule_id) == ("C01.08", "C09.04", "OR_EXT")
        assert f"{code}:OR_EXT" in [e.note for e in r.events]
        assert f.case is InstanceStatus.ACTIVE
        assert f.do("START", "C01.02").external_actions == ()  # not carried over

    def test_set_variant_from_set_value(self) -> None:
        rule = OutcomeRuleSpec(
            **PU,
            rule_id="OR_TO_APT",
            task_id="PU_T001",
            condition_variable="task.outcome_code",
            operator="EQ",
            condition_value="IS_APARTMENT",
            action_code="SET_VARIANT",
            set_value="V_APT",
        )
        f = Flow(build_purchase(outcome_rules=(rule,)), {"property_type": "PLOT"})
        assert f.r.instance_state.variant_code == "V_PLOT"
        assert f.st("PU_T002") == (NA, "EXCLUDED_BY_VARIANT")
        r = f.do("COMPLETE", "PU_T001", outcome_code="IS_APARTMENT")
        assert r.instance_state.variant_code == "V_APT"
        assert f.st("PU_T002") == (NS, READY)
        assert any(e.note and e.note.startswith("VARIANT_CHANGED:V_PLOT->V_APT") for e in r.events)

    def test_set_variant_rederived_after_set_variable(self) -> None:
        rule = OutcomeRuleSpec(
            **PU,
            rule_id="OR_TO_APT",
            task_id="PU_T001",
            condition_variable="task.outcome_code",
            operator="EQ",
            condition_value="IS_APARTMENT",
            action_code="SET_VARIANT",
            set_variable="property_type",
            set_value="APARTMENT",
        )
        f = Flow(build_purchase(outcome_rules=(rule,)), {"property_type": "PLOT"})
        r = f.do("COMPLETE", "PU_T001", outcome_code="IS_APARTMENT")
        assert r.instance_state.variant_code == "V_APT"
        assert r.instance_state.context_json["property_type"] == "APARTMENT"

    def test_set_variant_unknown_code_rejected(self) -> None:
        rule = OutcomeRuleSpec(
            **PU,
            rule_id="OR_BAD",
            task_id="PU_T001",
            condition_variable="task.outcome_code",
            operator="EQ",
            condition_value="X",
            action_code="SET_VARIANT",
            set_value="V_CASTLE",
        )
        f = Flow(build_purchase(outcome_rules=(rule,)), {"property_type": "PLOT"})
        with pytest.raises(VariableValidationError, match="V_CASTLE"):
            f.do("COMPLETE", "PU_T001", outcome_code="X")


class TestExceptionActionTokens:
    def test_block_task_token(self) -> None:
        f = _with_exception(
            exception_type_id="EX-D", outcome_code="NOC_PENDING", action="block_task"
        )
        f.do("REPORT_ISSUE", "C01.08", outcome_code="NOC_PENDING")
        assert f.st("C01.08") == (BL, "BLOCKED:NOC_PENDING")

    def test_await_document_token(self) -> None:
        f = _with_exception(
            exception_type_id="EX-D", outcome_code="EB_BILL", action="AWAIT_DOCUMENT"
        )
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="EB_BILL")
        assert f.st("C01.08") == (BL, "BLOCKED:EB_BILL")
        f.do("RESOLVE_EXCEPTION", "C01.08")
        assert f.st("C01.08") == (IP, "RESUMED")

    def test_escalate_token_returns_external_action(self) -> None:
        f = _with_exception(
            exception_type_id="EX-D",
            outcome_code="VENDOR_SILENT",
            action="ESCALATE",
            escalation_role_id="INIHOME_OPS",
        )
        f.do("START", "C01.08")
        r = f.do("FAIL", "C01.08", outcome_code="VENDOR_SILENT")
        assert f.st("C01.08") == (BL, "BLOCKED:VENDOR_SILENT")
        (ext,) = r.external_actions
        assert (ext.action_code, ext.role_id, ext.value) == (
            ActionCode.ESCALATE,
            "INIHOME_OPS",
            "VENDOR_SILENT",
        )

    def test_reset_task_token(self) -> None:
        f = _with_exception(
            exception_type_id="EX-R", outcome_code="WRONG_SPEC", action="RESET_TASK"
        )
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="WRONG_SPEC")
        t = f.t("C01.08")
        assert (t.status, t.status_reason, t.version_no, t.started_at) == (NS, READY, 2, None)

    def test_start_remediation_token(self) -> None:
        f = _with_exception(
            exception_type_id="EX-F",
            outcome_code="CRACKS",
            action="START_REMEDIATION",
            handler_task_id="C01.04",
        )
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="CRACKS")
        assert f.st("C01.08") == (RM, "EXCEPTION:CRACKS")
        f.do("COMPLETE", "C01.04")
        assert f.st("C01.08") == (IP, "RESUMED")

    def test_cancel_case_token(self) -> None:
        f = _with_exception(exception_type_id="EX-C", outcome_code="DEAL_OFF", action="CANCEL_CASE")
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="DEAL_OFF")
        assert f.case is InstanceStatus.CANCELLED
        assert f.st("C01.08") == (CX, "CASE_CANCELLED")

    def test_blank_action_uses_exception_type_id_token(self) -> None:
        f = _with_exception(exception_type_id="EX-D", outcome_code="RAIN")
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="RAIN")
        assert f.st("C01.08") == (BL, "BLOCKED:RAIN")

    def test_blank_action_uses_exception_type_default_action(self) -> None:
        catalog = tuple(
            ExceptionTypeSpec(exception_type_id=i, exception_name=i)
            for i in sorted({te.exception_type_id for te in NEWRES.task_exceptions})
        ) + (
            ExceptionTypeSpec(
                exception_type_id="DOC_HOLD",
                exception_name="Document hold",
                default_action="AWAIT_DOCUMENT",
            ),
        )
        te = TaskExceptionSpec(**NR, task_id="C01.08", exception_type_id="DOC_HOLD")
        d = build_newres(task_exceptions=(*NEWRES.task_exceptions, te), exception_types=catalog)
        f = Flow(d, nr_context())
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="DOC_HOLD")
        assert f.st("C01.08") == (BL, "BLOCKED:DOC_HOLD")

    def test_unknown_default_action_rejected_at_load(self) -> None:
        catalog = tuple(
            ExceptionTypeSpec(exception_type_id=i, exception_name=i)
            for i in sorted({te.exception_type_id for te in NEWRES.task_exceptions})
        ) + (
            ExceptionTypeSpec(
                exception_type_id="ODD", exception_name="Odd", default_action="NOTIFY"
            ),
        )
        te = TaskExceptionSpec(**NR, task_id="C01.08", exception_type_id="ODD")
        d = build_newres(task_exceptions=(*NEWRES.task_exceptions, te), exception_types=catalog)
        with pytest.raises(WorkflowDefinitionError, match="NOTIFY") as exc:
            validate_definition(d)
        assert exc.value.details["sheet"] == "exception_types"

    def test_rows_sharing_a_type_resolve_by_outcome_code(self) -> None:
        rows = (
            TaskExceptionSpec(
                **NR, task_id="C01.08", exception_type_id="EX-D", outcome_code="RAIN"
            ),
            TaskExceptionSpec(
                **NR,
                task_id="C01.08",
                exception_type_id="EX-D",
                outcome_code="NOC",
                handler_task_id="C01.04",
            ),
        )
        f = Flow(build_newres(task_exceptions=(*NEWRES.task_exceptions, *rows)), nr_context())
        f.do("START", "C01.08")
        f.do("FAIL", "C01.08", outcome_code="NOC")
        assert f.st("C01.08") == (BL, "BLOCKED:NOC")
        assert f.st("C01.04") == (NS, READY)  # the NOC row's handler, not the RAIN row's
        with pytest.raises(InvalidTransitionError):
            f.do("RESOLVE_EXCEPTION", "C01.08")


class TestDerivedHardStopId:
    def test_violation_reports_derived_id(self) -> None:
        stops = tuple(h for h in NEWRES.hard_stops if h.task_id != "C01.03") + (
            HardStopSpec(**NR, task_id="C01.03", gate_condition="docs.plan_sanctioned"),
        )
        f = Flow(build_newres(hard_stops=stops), nr_context())
        f.do("COMPLETE", "C01.01", context_updates=SURVEY_OK)
        f.do("START", "C01.03")
        f.do("SUBMIT_FOR_APPROVAL", "C01.03")
        with pytest.raises(HardStopViolationError) as exc:
            f.do("COMPLETE", "C01.03")
        assert exc.value.details["hard_stop_ids"] == ["HS-C01.03"]


# ======================================================================================
# v3 workbook regressions (FAILURE / EXCEPTION edges, prose gates, EX-C, CLOSE_INSTANCE)
# ======================================================================================


class TestV3DependencyTypes:
    def _build(self) -> WorkflowDefinition:
        deps = (
            _d(NR, "C01.04", "C01.03", dependency_type="FAILURE"),
            _d(NR, "C01.04", "C01.08", dependency_type="FAILURE"),
            _d(NR, "C01.08", "C01.04", dependency_type="EXCEPTION"),
        )
        return build_newres(task_dependencies=(*NEWRES.task_dependencies, *deps))

    def test_failure_edges_do_not_form_cycles(self) -> None:
        # C01.04 <-FAILURE- C01.08 <-EXCEPTION- C01.04 is not a cycle: FAILURE never blocks
        assert validate_definition(self._build()) == validate_dag(NEWRES)

    def test_exception_edge_blocks_only_while_handler_open(self) -> None:
        f = Flow(self._build(), nr_context())
        assert f.st("C01.04") == (NA, "DORMANT")
        assert "C01.04" not in f.blockers("C01.08")  # dormant handler: nothing open
        f.do("COMPLETE", "C01.01", context_updates=SURVEY_OK)
        f.do("START", "C01.03")
        f.do("SUBMIT_FOR_APPROVAL", "C01.03")
        f.do("FAIL", "C01.03", outcome_code="PLAN_REJECTED")
        assert f.st("C01.04") == (NS, READY)
        assert f.blockers("C01.08") == ("C01.04",)
        assert f.st("C01.08") == (NS, LOCKED)
        f.do("COMPLETE", "C01.04")
        assert f.blockers("C01.08") == ()
        assert f.st("C01.08") == (NS, READY)


class TestV3HardStopGates:
    @pytest.mark.parametrize("gate", ["Receipt", "Opinion = Clear", "EC 30 yrs (nil / cleared)"])
    def test_prose_gate_condition_is_descriptive(self, gate: str) -> None:
        stop = HardStopSpec(**NR, task_id="C01.08", gate_condition=gate)
        f = Flow(build_newres(hard_stops=(*NEWRES.hard_stops, stop)), nr_context())
        f.do("COMPLETE", "C01.08")
        assert f.st("C01.08") == (DONE, "COMPLETED")

    def test_declared_variable_gate_still_enforced(self) -> None:
        stop = HardStopSpec(**NR, task_id="C01.08", gate_condition="docs.plan_sanctioned = true")
        f = Flow(build_newres(hard_stops=(*NEWRES.hard_stops, stop)), nr_context())
        with pytest.raises(HardStopViolationError):
            f.do("COMPLETE", "C01.08")


class TestV3ExceptionAndCloseActions:
    def test_change_request_token_holds_task_and_requests_approval(self) -> None:
        f = _with_exception(
            exception_type_id="EX-C", outcome_code="CHANGE_REQUESTED", action="CHANGE_REQUEST"
        )
        f.do("START", "C01.08")
        r = f.do("REPORT_ISSUE", "C01.08", outcome_code="CHANGE_REQUESTED")
        assert f.st("C01.08") == (BL, "BLOCKED:CHANGE_REQUESTED")
        (ext,) = r.external_actions
        assert ext.action_code is ActionCode.CHANGE_REQUEST
        f.do("RESOLVE_EXCEPTION", "C01.08")
        assert f.st("C01.08") == (IP, "RESUMED")

    def test_close_instance_closes_task_instance_not_case(self) -> None:
        f = _with_rules(
            _or("OR_CLOSE", "C01.08", "LOT_OK", action_code="CLOSE_INSTANCE"),
            _or(
                "OR_CLOSE_T",
                "C01.08",
                "LOT_OK",
                action_code="CLOSE_INSTANCE",
                target_task_id="C01.02",
            ),
        )
        f.do("COMPLETE", "C01.08", outcome_code="LOT_OK")
        assert f.case is InstanceStatus.ACTIVE
        assert f.st("C01.08") == (DONE, "COMPLETED")
        assert f.st("C01.02") == (DONE, "CLOSE_INSTANCE:OR_CLOSE_T")


# ======================================================================================
# Integration review: variant stored at init, num_floors expands PER_FLOOR only
# ======================================================================================


def _routed_newres(**overrides: Any) -> WorkflowDefinition:
    """NEWRES with the v3 approval routes: ROUTE_D is the ``default`` fallback and
    C01.08 only applies to routes B/C/D (like C05.03 in the workbook)."""
    routes = ("ROUTE_A", "ROUTE_B", "ROUTE_C", "ROUTE_D")
    return build_newres(
        workflow=NEWRES.workflow.model_copy(
            update={"variant_group": "APPROVAL_ROUTE", "variant_variable": "project.approval_route"}
        ),
        variants=tuple(
            VariantSpec(
                **NR,
                variant_group="APPROVAL_ROUTE",
                variant_code=code,
                variant_name=code,
                selection_rule=(
                    "self_cert_eligible = true"
                    if code == "ROUTE_A"
                    else "default (no earlier variant matched)"
                    if code == "ROUTE_D"
                    else f'project.approval_route EQ "{code}"'
                ),
                selection_priority=i,
            )
            for i, code in enumerate(routes, start=1)
        ),
        condition_variables=(
            *NEWRES.condition_variables,
            ConditionVariableSpec(
                variable_name="project.approval_route",
                data_type="ENUM",
                allowed_values=str(list(routes)).replace("'", '"'),
            ),
            ConditionVariableSpec(variable_name="self_cert_eligible", data_type="BOOLEAN"),
        ),
        applicability_rules=(
            *NEWRES.applicability_rules,
            ApplicabilityRuleSpec(
                **NR,
                rule_id="AR_ROUTE_BCD",
                condition_variable="project.approval_route",
                operator="IN",
                condition_value='["ROUTE_B", "ROUTE_C", "ROUTE_D"]',
                target_task_id="C01.08",
            ),
        ),
        **overrides,
    )


class TestVariantStoredAtInit:
    def test_default_route_is_stored_in_variant_variable(self) -> None:
        f = Flow(_routed_newres(), nr_context())
        assert f.r.instance_state.variant_code == "ROUTE_D"
        assert f.ctx["project"]["approval_route"] == "ROUTE_D"
        assert f.st("C01.08")[0] is NS  # route-gated task applicable, not NOT_APPLICABLE

    def test_selected_route_is_stored(self) -> None:
        f = Flow(_routed_newres(), nr_context(self_cert_eligible=True))
        assert f.r.instance_state.variant_code == "ROUTE_A"
        assert f.ctx["project"]["approval_route"] == "ROUTE_A"
        assert f.st("C01.08")[0] is NA

    def test_explicit_context_value_is_kept(self) -> None:
        f = Flow(_routed_newres(), nr_context(project={"approval_route": "ROUTE_B"}))
        assert f.r.instance_state.variant_code == "ROUTE_B"
        assert f.ctx["project"]["approval_route"] == "ROUTE_B"

    def test_code_outside_allowed_values_not_written(self) -> None:
        f = Flow(_routed_newres(), nr_context(), variant_code="ROUTE_C")
        assert f.ctx["project"]["approval_route"] == "ROUTE_C"
        # a variant code the variable cannot hold leaves the context untouched
        d = _routed_newres()
        d2 = build_newres(
            workflow=d.workflow,
            variants=(
                *d.variants,
                VariantSpec(
                    **NR, variant_group="APPROVAL_ROUTE", variant_code="ROUTE_X", variant_name="X"
                ),
            ),
            condition_variables=d.condition_variables,
            applicability_rules=d.applicability_rules,
        )
        f2 = Flow(d2, nr_context(), variant_code="ROUTE_X")
        assert "approval_route" not in f2.ctx.get("project", {})

    def test_no_variant_variable_leaves_context_alone(self) -> None:
        f = Flow(NEWRES, nr_context())
        assert "project" not in f.ctx


class TestNumFloorsExpandsPerFloorOnly:
    EVENT_SCOPES = (
        "PER_POUR",
        "PER_DELIVERY",
        "PER_TICKET",
        "PER_NCR",
        "PER_VISIT",
        "PER_PAYMENT_MILESTONE",
        "PER_OWNER",
        "PER_HEIR",
    )

    def _build(self) -> WorkflowDefinition:
        extra = tuple(
            _t(NR, "P3", f"C08.{i:02d}", 10 + i, repeat_scope=scope)
            for i, scope in enumerate(self.EVENT_SCOPES, start=1)
        )
        return build_newres(tasks=(*NEWRES.tasks, *extra))

    @pytest.mark.parametrize("floors", [1, 3])
    def test_only_per_floor_tasks_expand(self, floors: int) -> None:
        f = Flow(self._build(), nr_context(num_floors=floors))
        counts = {
            t: sum(1 for s in f.tasks if s.task_id == t) for t in {s.task_id for s in f.tasks}
        }
        for task_id in FLOOR_TASKS:
            assert counts[task_id] == floors
        for i, _scope in enumerate(self.EVENT_SCOPES, start=1):
            assert counts[f"C08.{i:02d}"] == 1

    def test_event_scope_keeps_unit_key(self) -> None:
        f = Flow(self._build(), nr_context(num_floors=3))
        keys = {s.task_id: s.instance_key for s in f.tasks if s.task_id.startswith("C08.")}
        assert keys["C08.01"] == "pour_1"
        assert keys["C08.06"] == "payment_milestone_1"

    def test_repeat_rule_without_variable_on_event_scope(self) -> None:
        rule = RepeatRuleSpec(
            **NR, task_id="C08.01", repeat_scope="PER_POUR", instance_key="pour_id"
        )
        d = build_newres(tasks=self._build().tasks, repeat_rules=(rule,))
        f = Flow(d, nr_context(num_floors=4))
        assert sum(1 for s in f.tasks if s.task_id == "C08.01") == 1
