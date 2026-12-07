"""End-to-end journeys through the public ``workflow_engine.core`` API (Step 6).

Every import comes from the package root, exactly as Developer 2's loader / API layers
will use it. Each journey drives the real state machine with a ``FixedClock`` and checks
the dashboard metrics and To-Do projection at each milestone.

WF_TN_NEWRES — new residential construction (variant by ``project.approval_route``)
    P1 Approvals         NR_T001 site survey (EX-D surveyor unavailable)
                         NR_T010 panchayat approval   (ROUTE_A only)
                         NR_T011 DTCP plan approval   (ROUTE_B only; ABSOLUTE hard stop
                                                       on docs.plan_sanctioned; EX-F
                                                       PLAN_REJECTED -> NR_T012)
                         NR_T012 rectify plan deviations (remediation handler)
                         NR_T013 structural design vetting
    P2 Superstructure    NR_T020 shuttering & rebar  PER_FLOOR
                         NR_T021 slab concrete pour  PER_FLOOR (EX-D client payment hold)
    P3 Finishing         NR_T030 plastering & painting
                         NR_T031 handover (checklist + completion certificate)

WF_TN_PURCHASE — purchase of building & plot (variant by ``property_type``)
    P1 Due diligence     PU_T001 EC   PU_T002 RERA check (apartment)
                         PU_T003 association NOC (apartment)   PU_T004 FMB sketch (plot)
                         PU_T005 legal title opinion
    P2 Registration      PU_T006 draft sale deed   PU_T007 buyer review
                         (CHANGES_REQUESTED -> REOPEN_TASK deed + RESET_TASK review)
                         PU_T008 stamp duty (WAIVER_ONLY guideline-value gate)
                         PU_T009 registration at SRO
    P3 Possession        PU_T010 possession & patta transfer
"""

from __future__ import annotations

import ast
import itertools
import pathlib
import sys
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
import workflow_engine.core as core
from workflow_engine.core import (
    ActionRequest,
    ConditionVariableSpec,
    DashboardMetrics,
    ExpenseEntry,
    FixedClock,
    HardStopSpec,
    HardStopViolationError,
    HardStopWaiverRoleSpec,
    InstanceStatus,
    InvalidTransitionError,
    OutcomeRuleSpec,
    PhaseSpec,
    RepeatRuleSpec,
    RoleSpec,
    StatusHistoryEvent,
    TaskChecklistSpec,
    TaskDependencySpec,
    TaskDocumentSpec,
    TaskExceptionSpec,
    TaskInstanceState,
    TaskRoleSpec,
    TaskSpec,
    TaskStatus,
    TaskVariantSpec,
    TodoGroup,
    TodoList,
    TransitionResult,
    VariantSpec,
    WorkflowDefinition,
    WorkflowSpec,
    apply_action,
    calculate_dashboard_metrics,
    initialize_workflow,
    project_todo_list,
    validate_definition,
)

pytestmark = pytest.mark.core

T0 = datetime(2026, 1, 5, 4, 30, tzinfo=UTC)  # 10:00 IST
NR = {"workflow_id": "WF_TN_NEWRES", "workflow_version": "3"}
PU = {"workflow_id": "WF_TN_PURCHASE", "workflow_version": "3"}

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
D = Decimal


# ======================================================================================
# Blueprints
# ======================================================================================


def _t(scope: dict[str, str], phase: str, task_id: str, seq: int, name: str, **kw: Any) -> TaskSpec:
    return TaskSpec(**scope, phase_id=phase, task_id=task_id, task_name=name, sequence_no=seq, **kw)


def _dep(scope: dict[str, str], task_id: str, on: str) -> TaskDependencySpec:
    return TaskDependencySpec(**scope, task_id=task_id, depends_on_task_id=on)


ROLES = (
    RoleSpec(role_id="CUSTOMER", role_name="Customer"),
    RoleSpec(role_id="ENGINEER", role_name="Site Engineer"),
    RoleSpec(role_id="ARCHITECT", role_name="Architect"),
    RoleSpec(role_id="LEGAL", role_name="Legal Advisor"),
    RoleSpec(role_id="INIHOME_OPS", role_name="INIHOME Operations"),
)


def build_newres() -> WorkflowDefinition:
    floor_tasks = ("NR_T020", "NR_T021")
    return WorkflowDefinition(
        workflow=WorkflowSpec(
            **NR,
            workflow_name="New Residential Construction",
            region="TN",
            variant_group="APPROVAL_ROUTE",
            variant_variable="project.approval_route",
        ),
        phases=(
            PhaseSpec(**NR, phase_id="NR_P01", phase_name="Approvals", sequence_no=1),
            PhaseSpec(**NR, phase_id="NR_P02", phase_name="Superstructure", sequence_no=2),
            PhaseSpec(**NR, phase_id="NR_P03", phase_name="Finishing", sequence_no=3),
        ),
        tasks=(
            _t(
                NR, "NR_P01", "NR_T001", 1, "Site survey", estimated_duration_days="3", sla_days="5"
            ),
            _t(
                NR,
                "NR_P01",
                "NR_T010",
                2,
                "Panchayat approval",
                approval_required=True,
                estimated_duration_days="21",
                sla_days="30",
            ),
            _t(
                NR,
                "NR_P01",
                "NR_T011",
                3,
                "DTCP plan approval",
                approval_required=True,
                is_hard_stop=True,
                govt_approval_or_inspection=True,
                estimated_duration_days="45",
                sla_days="60",
            ),
            _t(
                NR,
                "NR_P01",
                "NR_T012",
                4,
                "Rectify plan deviations",
                is_remediation=True,
                estimated_duration_days="7",
                sla_days="10",
            ),
            _t(
                NR, "NR_P01", "NR_T013", 5, "Structural design vetting", estimated_duration_days="7"
            ),
            _t(
                NR,
                "NR_P02",
                "NR_T020",
                1,
                "Shuttering & rebar",
                repeat_scope="PER_FLOOR",
                estimated_duration_days="10",
                sla_days="12",
            ),
            _t(
                NR,
                "NR_P02",
                "NR_T021",
                2,
                "Slab concrete pour",
                repeat_scope="PER_FLOOR",
                estimated_duration_days="2",
                sla_days="3",
            ),
            _t(NR, "NR_P03", "NR_T030", 1, "Plastering & painting", estimated_duration_days="20"),
            _t(NR, "NR_P03", "NR_T031", 2, "Handover", estimated_duration_days="1"),
        ),
        task_dependencies=(
            _dep(NR, "NR_T011", "NR_T001"),
            _dep(NR, "NR_T010", "NR_T001"),
            _dep(NR, "NR_T013", "NR_T010"),
            _dep(NR, "NR_T013", "NR_T011"),
            _dep(NR, "NR_T020", "NR_T013"),
            _dep(NR, "NR_T021", "NR_T020"),
            _dep(NR, "NR_T030", "NR_T021"),
            _dep(NR, "NR_T031", "NR_T030"),
        ),
        variants=(
            VariantSpec(
                **NR,
                variant_group="APPROVAL_ROUTE",
                variant_code="V_ROUTE_A",
                variant_name="Panchayat",
                variant_value="ROUTE_A",
            ),
            VariantSpec(
                **NR,
                variant_group="APPROVAL_ROUTE",
                variant_code="V_ROUTE_B",
                variant_name="DTCP",
                variant_value="ROUTE_B",
            ),
        ),
        task_variants=(
            TaskVariantSpec(**NR, variant_code="V_ROUTE_A", task_id="NR_T011", is_included=False),
            TaskVariantSpec(**NR, variant_code="V_ROUTE_B", task_id="NR_T010", is_included=False),
        ),
        task_exceptions=(
            TaskExceptionSpec(
                **NR, task_id="NR_T001", exception_type_id="SURVEYOR_UNAVAILABLE", action="EX-D"
            ),
            TaskExceptionSpec(
                **NR,
                task_id="NR_T011",
                exception_type_id="PLAN_REJECTED",
                action="EX-F",
                handler_task_id="NR_T012",
            ),
            TaskExceptionSpec(
                **NR,
                task_id="NR_T021",
                exception_type_id="CLIENT_PAYMENT_HOLD",
                outcome_code="PAYMENT_HOLD",
                action="EX-D",
            ),
        ),
        hard_stops=(
            HardStopSpec(
                **NR,
                hard_stop_id="HS_PLAN",
                task_id="NR_T011",
                hard_stop_level="ABSOLUTE",
                gate_condition="docs.plan_sanctioned",
                reason="Sanctioned plan required (TNCDBR 2019)",
            ),
        ),
        roles=ROLES,
        task_roles=(
            TaskRoleSpec(**NR, task_id="NR_T001", role_id="ENGINEER", is_primary=True),
            TaskRoleSpec(**NR, task_id="NR_T011", role_id="ARCHITECT", is_primary=True),
            TaskRoleSpec(**NR, task_id="NR_T031", role_id="CUSTOMER", is_primary=True),
        ),
        task_checklist=(
            TaskChecklistSpec(
                **NR,
                task_id="NR_T031",
                checklist_item_id="CK_KEYS",
                item_text="Hand over keys",
                step_no=2,
            ),
            TaskChecklistSpec(
                **NR,
                task_id="NR_T031",
                checklist_item_id="CK_WALK",
                item_text="Joint walkthrough",
                step_no=1,
            ),
        ),
        task_documents=(
            TaskDocumentSpec(
                **NR,
                task_id="NR_T031",
                document_id="DOC_CC",
                document_name="Completion certificate",
                doc_seq=1,
            ),
        ),
        repeat_rules=tuple(
            RepeatRuleSpec(
                **NR,
                task_id=t,
                repeat_scope="PER_FLOOR",
                repeat_variable="num_floors",
                max_repeats=5,
            )
            for t in floor_tasks
        ),
        condition_variables=(
            ConditionVariableSpec(
                variable_name="project.approval_route",
                data_type="ENUM",
                allowed_values="ROUTE_A|ROUTE_B",
                is_required=True,
            ),
            ConditionVariableSpec(
                variable_name="num_floors", data_type="INTEGER", default_value="1"
            ),
            ConditionVariableSpec(
                variable_name="docs.plan_sanctioned", data_type="BOOLEAN", default_value="N"
            ),
        ),
    )


def build_purchase() -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow=WorkflowSpec(
            **PU,
            workflow_name="Purchase of Building & Plot",
            region="TN",
            variant_group="PROPERTY_TYPE",
            variant_variable="property_type",
        ),
        phases=(
            PhaseSpec(**PU, phase_id="PU_P01", phase_name="Due diligence", sequence_no=1),
            PhaseSpec(**PU, phase_id="PU_P02", phase_name="Registration", sequence_no=2),
            PhaseSpec(**PU, phase_id="PU_P03", phase_name="Possession", sequence_no=3),
        ),
        tasks=(
            _t(
                PU,
                "PU_P01",
                "PU_T001",
                1,
                "Encumbrance certificate",
                estimated_duration_days="3",
                sla_days="7",
            ),
            _t(
                PU, "PU_P01", "PU_T002", 2, "TNRERA registration check", estimated_duration_days="2"
            ),
            _t(
                PU,
                "PU_P01",
                "PU_T003",
                3,
                "Association NOC",
                approval_required=True,
                estimated_duration_days="10",
            ),
            _t(PU, "PU_P01", "PU_T004", 4, "FMB sketch verification", estimated_duration_days="5"),
            _t(
                PU,
                "PU_P01",
                "PU_T005",
                5,
                "Legal title opinion",
                approval_required=True,
                estimated_duration_days="7",
            ),
            _t(PU, "PU_P02", "PU_T006", 1, "Draft sale deed", estimated_duration_days="4"),
            _t(
                PU,
                "PU_P02",
                "PU_T007",
                2,
                "Buyer review of draft deed",
                estimated_duration_days="2",
            ),
            _t(
                PU,
                "PU_P02",
                "PU_T008",
                3,
                "Pay stamp duty & registration fee",
                is_hard_stop=True,
                estimated_duration_days="1",
            ),
            _t(
                PU,
                "PU_P02",
                "PU_T009",
                4,
                "Registration at SRO",
                estimated_duration_days="1",
                sla_days="2",
            ),
            _t(
                PU,
                "PU_P03",
                "PU_T010",
                1,
                "Possession & patta transfer",
                estimated_duration_days="15",
            ),
        ),
        task_dependencies=(
            _dep(PU, "PU_T005", "PU_T001"),
            _dep(PU, "PU_T005", "PU_T002"),
            _dep(PU, "PU_T005", "PU_T004"),
            _dep(PU, "PU_T006", "PU_T005"),
            _dep(PU, "PU_T007", "PU_T006"),
            _dep(PU, "PU_T008", "PU_T007"),
            _dep(PU, "PU_T009", "PU_T008"),
            _dep(PU, "PU_T009", "PU_T003"),
            _dep(PU, "PU_T010", "PU_T009"),
        ),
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
            TaskVariantSpec(**PU, variant_code="V_PLOT", task_id="PU_T003", is_included=False),
            TaskVariantSpec(**PU, variant_code="V_APARTMENT", task_id="PU_T004", is_included=False),
        ),
        outcome_rules=(
            OutcomeRuleSpec(
                **PU,
                rule_id="OR_DEED_REWORK",
                task_id="PU_T007",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="CHANGES_REQUESTED",
                action_code="REOPEN_TASK",
                target_task_id="PU_T006",
                priority=1,
            ),
            OutcomeRuleSpec(
                **PU,
                rule_id="OR_REVIEW_AGAIN",
                task_id="PU_T007",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="CHANGES_REQUESTED",
                action_code="RESET_TASK",
                target_task_id="PU_T007",
                priority=2,
            ),
        ),
        hard_stops=(
            HardStopSpec(
                **PU,
                hard_stop_id="HS_GUIDELINE",
                task_id="PU_T008",
                hard_stop_level="WAIVER_ONLY",
                gate_condition="valuation.at_or_above_guideline",
                reason="Sale value below guideline value: INIHOME Ops waiver required",
            ),
        ),
        hard_stop_waiver_roles=(
            HardStopWaiverRoleSpec(**PU, task_id="PU_T008", role_id="INIHOME_OPS"),
        ),
        roles=ROLES,
        task_roles=(
            TaskRoleSpec(**PU, task_id="PU_T005", role_id="LEGAL", is_primary=True),
            TaskRoleSpec(**PU, task_id="PU_T007", role_id="CUSTOMER", is_primary=True),
        ),
        condition_variables=(
            ConditionVariableSpec(
                variable_name="property_type",
                data_type="ENUM",
                allowed_values="PLOT|APARTMENT",
                is_required=True,
            ),
            ConditionVariableSpec(
                variable_name="valuation.at_or_above_guideline",
                data_type="BOOLEAN",
                default_value="N",
            ),
        ),
    )


NEWRES = build_newres()
PURCHASE = build_purchase()


# ======================================================================================
# Journey harness
# ======================================================================================


class Journey:
    """One customer case driven through the public API with a deterministic clock."""

    def __init__(
        self, definition: WorkflowDefinition, context: dict[str, Any], *, budget: str
    ) -> None:
        self.d = definition
        self.clock = FixedClock(T0)
        self._ids = (f"H{i:05d}" for i in itertools.count(1))
        self.r: TransitionResult = initialize_workflow(
            definition,
            instance_id="CASE_001",
            customer_id="CUST_CHN_042",
            context=context,
            clock=self.clock,
            total_budget=budget,
            id_factory=lambda: next(self._ids),
        )
        self.events: list[StatusHistoryEvent] = list(self.r.events)
        self.expenses: list[ExpenseEntry] = []

    # actions ---------------------------------------------------------------------------

    def do(
        self,
        action: str,
        task_id: str | None = None,
        key: str | None = None,
        *,
        hours: float = 2,
        **kw: Any,
    ) -> TransitionResult:
        self.clock.advance(hours=hours)
        req = ActionRequest(action=action, task_id=task_id, instance_key=key, **kw)
        self.r = apply_action(
            self.d,
            self.r.instance_state,
            self.r.task_states,
            req,
            self.clock,
            id_factory=lambda: next(self._ids),
        )
        self.events.extend(self.r.events)
        return self.r

    def finish(self, task_id: str, key: str | None = None, **complete_kw: Any) -> None:
        """START (if needed) -> SUBMIT_FOR_APPROVAL (if required) -> COMPLETE."""
        if self.t(task_id, key).status is NS:
            self.do("START", task_id, key)
        if self.d.get_task(task_id).approval_required and self.t(task_id, key).status is IP:
            self.do("SUBMIT_FOR_APPROVAL", task_id, key)
        self.do("COMPLETE", task_id, key, **complete_kw)

    def spend(self, task_id: str, amount: str, category: str) -> None:
        self.expenses.append(
            ExpenseEntry(
                expense_id=f"EXP{len(self.expenses) + 1:03d}",
                instance_id="CASE_001",
                task_id=task_id,
                amount=amount,
                category=category,
                recorded_at=self.clock.now(),
            )
        )

    # views -----------------------------------------------------------------------------

    def t(self, task_id: str, key: str | None = None) -> TaskInstanceState:
        return next(s for s in self.r.task_states if s.task_id == task_id and s.instance_key == key)

    def st(self, task_id: str, key: str | None = None) -> tuple[TaskStatus, str | None]:
        s = self.t(task_id, key)
        return s.status, s.status_reason

    @property
    def case(self) -> InstanceStatus:
        return self.r.instance_state.current_status

    def dashboard(self) -> DashboardMetrics:
        return calculate_dashboard_metrics(
            self.d, self.r.instance_state, self.r.task_states, self.clock, expenses=self.expenses
        )

    def todo(self, **kw: Any) -> TodoList:
        return project_todo_list(
            self.d, self.r.instance_state, self.r.task_states, self.clock, **kw
        )

    def bucket(self, group: TodoGroup) -> list[str]:
        items = self.todo().items(group)
        return [
            i.task_id if i.instance_key is None else f"{i.task_id}:{i.instance_key}" for i in items
        ]

    def status_trail(self, task_id: str, key: str | None = None) -> list[TaskStatus]:
        """Distinct consecutive statuses a task instance passed through (audit trail)."""
        trail: list[TaskStatus] = []
        suffix = f":{key}" if key else task_id
        for e in self.events:
            mine = e.task_id == task_id and (e.task_instance_id or "").endswith(suffix)
            if mine and (not trail or trail[-1] is not e.new_status):
                trail.append(e.new_status)
        return trail


# ======================================================================================
# WF_TN_NEWRES
# ======================================================================================


class TestNewResidentialRouteB:
    """DTCP route, 2 floors: ABSOLUTE gate, EX-F remediation, EX-D holds, floors, money, SLA."""

    def _journey(self) -> Journey:
        return Journey(
            NEWRES, {"project": {"approval_route": "ROUTE_B"}, "num_floors": 2}, budget="2500000"
        )

    def test_initial_variant_pruning_and_todo(self) -> None:
        j = self._journey()
        assert j.r.instance_state.variant_code == "V_ROUTE_B"
        assert j.st("NR_T010") == (NA, "EXCLUDED_BY_VARIANT")  # panchayat route pruned
        assert j.st("NR_T012") == (NA, "DORMANT")  # remediation handler sleeps
        assert j.bucket(TodoGroup.ACTIONABLE_NOW) == ["NR_T001"]
        assert j.bucket(TodoGroup.UPCOMING_LOCKED) == [
            "NR_T011",
            "NR_T013",
            "NR_T020:floor_1",
            "NR_T020:floor_2",
            "NR_T021:floor_1",
            "NR_T021:floor_2",
            "NR_T030",
            "NR_T031",
        ]
        m = j.dashboard()
        assert (m.applicable_tasks, m.not_applicable_tasks, m.overall_percent_complete) == (
            9,
            2,
            D("0.00"),
        )
        # 3 + 45 + 7 + 2 x (10 + 2) + 20 + 1
        assert m.total_estimated_days == m.remaining_days == D("100.00")
        assert m.expected_completion_at == T0 + timedelta(days=100)
        assert m.total_budget == D("2500000.00") and m.remaining_balance == D("2500000.00")

    def test_full_journey(self) -> None:
        j = self._journey()

        # -- site survey: EX-D before start (surveyor unavailable), then done ----------
        j.do(
            "REPORT_ISSUE", "NR_T001", outcome_code="SURVEYOR_UNAVAILABLE", note="Surveyor on leave"
        )
        assert j.st("NR_T001") == (BL, "BLOCKED:SURVEYOR_UNAVAILABLE")
        assert j.bucket(TodoGroup.BLOCKED_OR_REMEDIATING) == ["NR_T001"]
        assert j.dashboard().blocked_tasks == 1
        j.do("RESOLVE_EXCEPTION", "NR_T001", hours=48)
        assert j.st("NR_T001") == (NS, "READY")
        j.spend("NR_T001", "15000.00", "SURVEY_FEE")
        j.finish("NR_T001")
        assert j.st("NR_T011") == (NS, "READY")

        # -- DTCP approval: SLA tracking --------------------------------------------------
        j.do("START", "NR_T011")
        started = j.clock.now()
        assert j.t("NR_T011").due_at == started + timedelta(days=60)
        j.spend("NR_T011", "125000.50", "DTCP_FEES")
        j.clock.advance(days=59, hours=1)  # 23h before due
        m, todo = j.dashboard(), j.todo()
        assert (m.at_risk_task_ids, m.sla_breached_task_ids) == (("NR_T011",), ())
        assert todo.in_progress[0].is_overdue is False and todo.in_progress[0].days_remaining == D(
            "0.96"
        )
        j.clock.advance(days=2)
        m, todo = j.dashboard(), j.todo()
        assert (m.at_risk_task_ids, m.sla_breached_task_ids) == ((), ("NR_T011",))
        assert todo.in_progress[0].is_overdue is True and todo.in_progress[0].days_remaining == D(
            "-1.04"
        )

        # -- EX-F: plan rejected -> remediation handler -> automatic resume -------------
        j.do("SUBMIT_FOR_APPROVAL", "NR_T011")
        j.do(
            "FAIL", "NR_T011", outcome_code="PLAN_REJECTED", note="Setback violation on north side"
        )
        assert j.st("NR_T011") == (RM, "EXCEPTION:PLAN_REJECTED")
        assert j.bucket(TodoGroup.ACTIONABLE_NOW) == ["NR_T012"]
        plan_card = j.todo().blocked_or_remediating[0]
        # handler NR_T012 is still open, so RESOLVE_EXCEPTION is not offered (it would fail)
        assert (plan_card.task_id, list(plan_card.allowed_actions)) == ("NR_T011", [])
        with pytest.raises(InvalidTransitionError, match="Handler task NR_T012"):
            j.do("RESOLVE_EXCEPTION", "NR_T011")
        j.spend("NR_T012", "18500.25", "ARCHITECT_REVISION")
        j.finish("NR_T012")
        plan = j.t("NR_T011")
        assert (plan.status, plan.status_reason, plan.version_no) == (IP, "RESUMED", 2)

        # -- ABSOLUTE hard stop: no completion (or waiver) without the sanctioned plan ---
        j.do("SUBMIT_FOR_APPROVAL", "NR_T011")
        before = j.r
        with pytest.raises(HardStopViolationError) as exc:
            j.do("COMPLETE", "NR_T011", waiver_approvals=("INIHOME_OPS",))
        assert exc.value.details["hard_stop_ids"] == ["HS_PLAN"]
        assert j.r is before and j.st("NR_T011") == (PA, "AWAITING_APPROVAL")
        j.do("COMPLETE", "NR_T011", context_updates={"docs": {"plan_sanctioned": True}})
        assert j.st("NR_T011") == (DONE, "COMPLETED")
        assert j.status_trail("NR_T011") == [NS, IP, PA, RM, IP, PA, DONE]
        j.finish("NR_T013")

        # -- floors: strictly in order, with an EX-D payment hold on floor 1's pour -----
        assert j.bucket(TodoGroup.ACTIONABLE_NOW) == ["NR_T020:floor_1"]
        j.spend("NR_T020", "600000.00", "STEEL_SHUTTERING_F1")
        j.finish("NR_T020", "floor_1")
        j.do("START", "NR_T021", "floor_1")
        j.do(
            "FAIL",
            "NR_T021",
            "floor_1",
            outcome_code="PAYMENT_HOLD",
            note="Stage-2 payment pending",
        )
        assert j.st("NR_T021", "floor_1") == (BL, "BLOCKED:PAYMENT_HOLD")
        locked = {i.task_id + ":" + str(i.instance_key): i for i in j.todo().upcoming_locked}
        assert "NR_T021:floor_1" in locked["NR_T020:floor_2"].blocking_task_ids
        j.do("RESOLVE_EXCEPTION", "NR_T021", "floor_1", hours=72)
        assert j.st("NR_T021", "floor_1") == (IP, "RESUMED")
        j.spend("NR_T021", "240000.75", "RMC_F1")
        j.do("COMPLETE", "NR_T021", "floor_1")
        j.spend("NR_T020", "600000.00", "STEEL_SHUTTERING_F2")
        j.finish("NR_T020", "floor_2")
        j.spend("NR_T021", "240000.75", "RMC_F2")
        j.finish("NR_T021", "floor_2")

        # -- finishing & handover ---------------------------------------------------------
        j.spend("NR_T030", "450000.00", "PLASTER_PAINT")
        j.finish("NR_T030")
        handover = j.todo().actionable_now[0]
        assert handover.task_id == "NR_T031" and handover.assigned_role_id == "CUSTOMER"
        assert [c.item_text for c in handover.checklist_items] == [
            "Joint walkthrough",
            "Hand over keys",
        ]
        assert [d.document_name for d in handover.required_documents] == ["Completion certificate"]
        j.finish("NR_T031")

        # -- final state ------------------------------------------------------------------
        assert j.case is InstanceStatus.COMPLETED
        m = j.dashboard()
        assert (m.overall_percent_complete, m.applicable_tasks, m.closed_tasks) == (
            D("100.00"),
            10,
            10,
        )
        assert (
            m.remaining_days == D("0.00")
            and m.expected_completion_at == j.r.instance_state.completed_at
        )
        assert m.total_estimated_days == D("107.00")  # handler NR_T012 (7d) joined the plan
        assert (m.total_budget, m.total_spent) == (D("2500000.00"), D("2288502.25"))
        assert (m.remaining_balance, m.budget_utilization_pct, m.is_over_budget) == (
            D("211497.75"),
            D("91.54"),
            False,
        )
        assert [(p.phase_id, p.percent_complete, p.actual_spent) for p in m.phases] == [
            ("NR_P01", D("100.00"), D("158500.75")),
            ("NR_P02", D("100.00"), D("1680001.50")),
            ("NR_P03", D("100.00"), D("450000.00")),
        ]
        assert m.sla_breached_task_ids == m.at_risk_task_ids == ()
        assert j.bucket(TodoGroup.ACTIONABLE_NOW) == j.bucket(TodoGroup.UPCOMING_LOCKED) == []
        assert len(j.todo().completed_or_closed) == 10
        assert all(
            i.allowed_actions == () for i in j.todo(include_not_applicable=True).completed_or_closed
        )

        # -- audit trail ------------------------------------------------------------------
        assert len({e.history_id for e in j.events}) == len(j.events)
        assert [e.changed_at for e in j.events] == sorted(e.changed_at for e in j.events)
        assert j.events[-1].note == "CASE_COMPLETED"
        with pytest.raises(InvalidTransitionError) as closed:
            j.do("START", "NR_T031")
        assert closed.value.code == "CASE_NOT_ACTIVE"


class TestNewResidentialRouteA:
    def test_panchayat_route_skips_dtcp_and_its_hard_stop(self) -> None:
        j = Journey(NEWRES, {"project": {"approval_route": "ROUTE_A"}}, budget="1800000")
        assert j.r.instance_state.variant_code == "V_ROUTE_A"
        assert j.st("NR_T011") == (NA, "EXCLUDED_BY_VARIANT")
        assert [t.instance_key for t in j.r.task_states if t.task_id == "NR_T020"] == [
            "floor_1"
        ]  # default 1
        m = j.dashboard()
        assert m.total_estimated_days == D("64.00")  # 3 + 21 + 7 + (10 + 2) + 20 + 1

        j.finish("NR_T001")
        j.finish("NR_T010")  # panchayat approval needs no sanctioned-plan flag
        assert j.st("NR_T013") == (NS, "READY")  # excluded DTCP task satisfies the dependency
        for task_id, key in [
            ("NR_T013", None),
            ("NR_T020", "floor_1"),
            ("NR_T021", "floor_1"),
            ("NR_T030", None),
            ("NR_T031", None),
        ]:
            j.finish(task_id, key)
        assert j.case is InstanceStatus.COMPLETED
        m = j.dashboard()
        assert (m.overall_percent_complete, m.applicable_tasks, m.total_spent) == (
            D("100.00"),
            7,
            D("0.00"),
        )
        assert m.remaining_balance == D("1800000.00")
        assert not any(
            e.task_id in ("NR_T011", "NR_T012") and e.new_status is not NA for e in j.events
        )

    @pytest.mark.parametrize(("floors", "expected"), [(1, 1), (3, 3), (9, 5)])  # max_repeats = 5
    def test_floor_count_drives_repeated_tasks(self, floors: int, expected: int) -> None:
        j = Journey(
            NEWRES, {"project": {"approval_route": "ROUTE_A"}, "num_floors": floors}, budget="0"
        )
        keys = [t.instance_key for t in j.r.task_states if t.task_id == "NR_T021"]
        assert keys == [f"floor_{i}" for i in range(1, expected + 1)]
        assert j.dashboard().total_estimated_days == D(3 + 21 + 7 + 12 * expected + 20 + 1)


# ======================================================================================
# WF_TN_PURCHASE
# ======================================================================================


class TestPurchaseApartment:
    def _journey(self) -> Journey:
        return Journey(PURCHASE, {"property_type": "APARTMENT"}, budget="8250000")

    def test_variant_pruning(self) -> None:
        j = self._journey()
        assert j.r.instance_state.variant_code == "V_APARTMENT"
        assert j.st("PU_T004") == (NA, "EXCLUDED_BY_VARIANT")  # no FMB sketch for a flat
        assert j.bucket(TodoGroup.ACTIONABLE_NOW) == ["PU_T001", "PU_T002", "PU_T003"]
        assert j.dashboard().applicable_tasks == 9

    def test_full_journey(self) -> None:
        j = self._journey()
        j.spend("PU_T001", "1000.00", "EC_FEE")
        j.finish("PU_T001")
        j.finish("PU_T002")
        j.spend("PU_T003", "5000.50", "ASSOCIATION_NOC")
        j.finish("PU_T003")
        j.spend("PU_T005", "25000.00", "LEGAL_FEE")
        j.finish("PU_T005")
        j.finish("PU_T006")

        # -- buyer asks for changes: REOPEN_TASK the deed, RESET_TASK the review ---------
        j.do("START", "PU_T007")
        r = j.do("COMPLETE", "PU_T007", outcome_code="CHANGES_REQUESTED")
        deed, review = j.t("PU_T006"), j.t("PU_T007")
        assert (deed.status, deed.status_reason, deed.version_no) == (IP, "REOPENED", 2)
        assert (review.status, review.status_reason, review.version_no) == (NS, "LOCKED", 2)
        notes = [e.note for e in r.events if e.task_id in ("PU_T006", "PU_T007")]
        assert "OUTCOME_RULE:OR_DEED_REWORK" in notes and "OUTCOME_RULE:OR_REVIEW_AGAIN" in notes
        assert j.st("PU_T008") == (NS, "LOCKED")
        j.do("COMPLETE", "PU_T006", expected_version_no=2)
        j.finish("PU_T007", outcome_code="APPROVED")
        assert j.st("PU_T008") == (NS, "READY")

        # -- WAIVER_ONLY gate: sale value below guideline value --------------------------
        j.do("START", "PU_T008")
        with pytest.raises(HardStopViolationError) as exc:
            j.do("COMPLETE", "PU_T008", waiver_approvals=("CUSTOMER",))
        assert exc.value.details["waiver_roles"] == {"HS_GUIDELINE": ["INIHOME_OPS"]}
        j.spend("PU_T008", "525000.00", "STAMP_DUTY_7PCT")
        j.spend("PU_T008", "150000.00", "REGISTRATION_FEE_2PCT")
        r = j.do(
            "COMPLETE", "PU_T008", waiver_approvals=("INIHOME_OPS",), actor_role_id="INIHOME_OPS"
        )
        assert j.st("PU_T008") == (DONE, "COMPLETED_WITH_WAIVER")
        assert any(e.note == "HARD_STOP_WAIVED:HS_GUIDELINE" for e in r.events)

        j.spend("PU_T009", "7500000.00", "SALE_CONSIDERATION")
        j.finish("PU_T009")
        mid = j.dashboard()
        assert mid.overall_percent_complete == D("88.89")  # 8 of 9
        assert [p.percent_complete for p in mid.phases] == [D("100.00"), D("100.00"), D("0.00")]
        j.finish("PU_T010")

        # -- final completion % & remaining balance ---------------------------------------
        assert j.case is InstanceStatus.COMPLETED
        m = j.dashboard()
        assert (m.overall_percent_complete, m.applicable_tasks, m.closed_tasks) == (
            D("100.00"),
            9,
            9,
        )
        assert (m.total_spent, m.remaining_balance) == (D("8206000.50"), D("43999.50"))
        assert (m.budget_utilization_pct, m.is_over_budget) == (D("99.47"), False)
        assert [(p.phase_id, p.actual_spent) for p in m.phases] == [
            ("PU_P01", D("31000.50")),
            ("PU_P02", D("8175000.00")),
            ("PU_P03", D("0.00")),
        ]
        assert j.t("PU_T006").version_no == 2 and j.t("PU_T007").version_no == 2


class TestPurchasePlot:
    def _journey(self) -> Journey:
        return Journey(PURCHASE, {"property_type": "PLOT"}, budget="3000000")

    def test_plot_vs_apartment_pruning(self) -> None:
        plot, flat = self._journey(), Journey(PURCHASE, {"property_type": "APARTMENT"}, budget="0")
        status = lambda j: {s.task_id: s.status for s in j.r.task_states}  # noqa: E731
        diff = {t for t in status(plot) if (status(plot)[t] is NA) != (status(flat)[t] is NA)}
        assert diff == {"PU_T002", "PU_T003", "PU_T004"}
        assert [t for t, s in status(plot).items() if s is NA] == ["PU_T002", "PU_T003"]
        assert plot.bucket(TodoGroup.ACTIONABLE_NOW) == ["PU_T001", "PU_T004"]
        # 3 + 5 + 7 + 4 + 2 + 1 + 1 + 15 (plot) vs 3 + 2 + 10 + 7 + 4 + 2 + 1 + 1 + 15 (flat)
        assert (plot.dashboard().total_estimated_days, flat.dashboard().total_estimated_days) == (
            D("38.00"),
            D("45.00"),
        )

    def test_full_journey_without_waiver(self) -> None:
        j = self._journey()
        j.spend("PU_T001", "1000.00", "EC_FEE")
        j.finish("PU_T001")
        j.spend("PU_T004", "2500.75", "FMB_SKETCH")
        j.finish("PU_T004")
        j.spend("PU_T005", "15000.00", "LEGAL_FEE")
        j.finish("PU_T005")  # RERA (PU_T002) excluded -> dependency satisfied
        j.finish("PU_T006")
        j.finish("PU_T007", outcome_code="APPROVED")
        j.spend("PU_T008", "189000.00", "STAMP_DUTY_7PCT")
        j.spend("PU_T008", "54000.00", "REGISTRATION_FEE_2PCT")
        j.finish("PU_T008", context_updates={"valuation": {"at_or_above_guideline": True}})
        assert j.st("PU_T008") == (DONE, "COMPLETED")  # gate met: no waiver needed
        j.spend("PU_T009", "2700000.00", "SALE_CONSIDERATION")
        j.finish("PU_T009")  # association NOC (PU_T003) excluded -> satisfied
        j.finish("PU_T010")

        assert j.case is InstanceStatus.COMPLETED
        m = j.dashboard()
        assert (m.overall_percent_complete, m.applicable_tasks) == (D("100.00"), 8)
        assert (m.total_spent, m.remaining_balance, m.budget_utilization_pct) == (
            D("2961500.75"),
            D("38499.25"),
            D("98.72"),
        )
        assert m.is_over_budget is False

        # a late registration penalty tips the case over budget
        j.spend("PU_T009", "50000.00", "LATE_PENALTY")
        m = j.dashboard()
        assert (m.remaining_balance, m.is_over_budget, m.budget_utilization_pct) == (
            D("-11500.75"),
            True,
            D("100.38"),
        )


# ======================================================================================
# Package surface & boundaries (hand-off guarantees for Developer 2)
# ======================================================================================


class TestPublicApi:
    def test_exports_are_complete_and_unique(self) -> None:
        assert len(core.__all__) == len(set(core.__all__))
        assert all(hasattr(core, name) for name in core.__all__)
        for module in (
            "contracts",
            "errors",
            "clock",
            "rule_evaluator",
            "state_machine",
            "metrics_calculator",
            "todo_projector",
        ):
            mod = sys.modules[f"workflow_engine.core.{module}"]
            assert set(mod.__all__) <= set(core.__all__), module

    def test_definitions_validate(self) -> None:
        assert validate_definition(NEWRES)[0] == "NR_T001"
        assert validate_definition(PURCHASE)[-1] == "PU_T010"

    def test_core_imports_only_stdlib_and_pydantic(self) -> None:
        core_dir = pathlib.Path(core.__file__).parent
        allowed = set(sys.stdlib_module_names) | {"pydantic"}
        for path in core_dir.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    roots = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    roots = [(node.module or "").split(".")[0]]
                else:
                    continue
                assert set(roots) <= allowed, f"{path.name} imports {roots}"

    def test_non_utc_clock_still_stores_utc(self) -> None:
        """A clock reporting IST must still yield UTC timestamps in every state & event."""
        ist = timezone(timedelta(hours=5, minutes=30))

        class IstClock:
            def now(self) -> datetime:
                return datetime(2026, 1, 5, 10, 0, tzinfo=ist)

        clock = IstClock()
        r = initialize_workflow(
            NEWRES,
            instance_id="C",
            customer_id="X",
            clock=clock,
            context={"project": {"approval_route": "ROUTE_B"}},
        )
        r = apply_action(
            NEWRES,
            r.instance_state,
            r.task_states,
            ActionRequest(action="START", task_id="NR_T001"),
            clock,
        )
        stamps = [
            r.instance_state.created_at,
            r.instance_state.updated_at,
            r.task("NR_T001").started_at,
            r.task("NR_T001").due_at,
            *(e.changed_at for e in r.events),
        ]
        assert stamps and all(s.tzinfo is UTC and s.utcoffset() == timedelta(0) for s in stamps)
        assert r.task("NR_T001").started_at == T0
        tl = project_todo_list(NEWRES, r.instance_state, r.task_states, clock)
        m = calculate_dashboard_metrics(NEWRES, r.instance_state, r.task_states, clock)
        assert tl.generated_at.tzinfo is UTC and m.as_of.tzinfo is UTC

    def test_naive_clock_rejected(self) -> None:
        class NaiveClock:
            def now(self) -> datetime:
                return datetime(2026, 1, 5, 10, 0)

        with pytest.raises(ValueError, match="(?i)naive"):
            initialize_workflow(
                NEWRES,
                instance_id="C",
                customer_id="X",
                clock=NaiveClock(),
                context={"project": {"approval_route": "ROUTE_A"}},
            )
