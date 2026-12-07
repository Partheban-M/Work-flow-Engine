"""Unit tests for workflow_engine.core.metrics_calculator (Step 4).

Sample data — a compact WF_TN_NEWRES slice (phases deliberately listed out of order):

    P1 Pre-construction (seq 1)
        C01.01 site survey            est 5d   (sla 7d  -> estimate wins)
        C01.02 soil test              est -    sla 10d  (fallback)
        C01.03 plan approval          est -    sla -    (0d)
        C01.04 structural vetting     est 2d
    P2 Superstructure (seq 2)
        C07.07 shuttering  PER_FLOOR  est 7d
        C07.08 concrete pour PER_FLOOR est 3d
    P3 Finishing (seq 3)
        C09.01 plastering             est 4d
        C09.02 painting               est -    sla 6d   (fallback)

Task states are built by hand so every expected number can be derived on paper.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from workflow_engine.core.clock import FixedClock
from workflow_engine.core.contracts import (
    ConditionVariableSpec,
    DashboardMetrics,
    ExpenseEntry,
    InstanceStatus,
    PhaseSpec,
    RepeatRuleSpec,
    TaskDependencySpec,
    TaskInstanceState,
    TaskSpec,
    TaskStatus,
    WorkflowDefinition,
    WorkflowInstanceState,
    WorkflowSpec,
)
from workflow_engine.core.errors import (
    TaskNotFoundError,
    WorkflowDefinitionError,
    WorkflowEngineError,
)
from workflow_engine.core.metrics_calculator import (
    ACTIVE_STATUSES,
    CLOSED_STATUSES,
    DEFAULT_AT_RISK_WINDOW,
    calculate_dashboard_metrics,
    percent,
    task_duration_days,
)
from workflow_engine.core.state_machine import ActionRequest, apply_action, initialize_workflow

pytestmark = pytest.mark.core

UTC = UTC
IST = timezone(timedelta(hours=5, minutes=30))
T0 = datetime(2026, 1, 5, 4, 30, tzinfo=UTC)
NR = {"workflow_id": "WF_TN_NEWRES", "workflow_version": "3"}
INST = "INST_1"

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


# ======================================================================================
# Builders
# ======================================================================================


def _t(phase: str, task_id: str, seq: int, **kw: Any) -> TaskSpec:
    return TaskSpec(**NR, phase_id=phase, task_id=task_id, task_name=task_id, sequence_no=seq, **kw)


def build_definition(**overrides: Any) -> WorkflowDefinition:
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(**NR, workflow_name="New Residential Construction", region="TN"),
        phases=(
            PhaseSpec(**NR, phase_id="P3", phase_name="Finishing", sequence_no=3),
            PhaseSpec(**NR, phase_id="P1", phase_name="Pre-construction", sequence_no=1),
            PhaseSpec(**NR, phase_id="P2", phase_name="Superstructure", sequence_no=2),
        ),
        tasks=(
            _t("P1", "C01.01", 1, estimated_duration_days="5", sla_days="7"),
            _t("P1", "C01.02", 2, sla_days="10"),
            _t("P1", "C01.03", 3),
            _t("P1", "C01.04", 4, estimated_duration_days="2"),
            _t("P2", "C07.07", 1, repeat_scope="PER_FLOOR", estimated_duration_days="7"),
            _t("P2", "C07.08", 2, repeat_scope="PER_FLOOR", estimated_duration_days="3"),
            _t("P3", "C09.01", 1, estimated_duration_days="4"),
            _t("P3", "C09.02", 2, sla_days="6"),
        ),
        task_dependencies=(
            TaskDependencySpec(**NR, task_id="C01.02", depends_on_task_id="C01.01"),
            TaskDependencySpec(**NR, task_id="C07.07", depends_on_task_id="C01.04"),
            TaskDependencySpec(**NR, task_id="C07.08", depends_on_task_id="C07.07"),
            TaskDependencySpec(**NR, task_id="C09.01", depends_on_task_id="C07.08"),
        ),
        repeat_rules=tuple(
            RepeatRuleSpec(
                **NR,
                task_id=t,
                repeat_scope="PER_FLOOR",
                repeat_variable="num_floors",
                max_repeats=12,
            )
            for t in ("C07.07", "C07.08")
        ),
        condition_variables=(
            ConditionVariableSpec(
                variable_name="num_floors", data_type="INTEGER", default_value="1"
            ),
        ),
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


DEF = build_definition()
PHASE_OF = {t.task_id: t.phase_id for t in DEF.tasks}


def ts(
    task_id: str,
    status: TaskStatus = NS,
    reason: str | None = None,
    *,
    key: str | None = None,
    cost: str = "0",
    spent: str = "0",
    due: datetime | None = None,
    instance_id: str = INST,
) -> TaskInstanceState:
    suffix = f":{key}" if key else ""
    return TaskInstanceState(
        **NR,
        task_instance_id=f"{instance_id}:{task_id}{suffix}",
        instance_id=instance_id,
        task_id=task_id,
        status=status,
        status_reason=reason,
        instance_key=key,
        estimated_cost=cost,
        actual_spent=spent,
        due_at=due,
    )


def instance(
    *,
    budget: str = "0",
    status: InstanceStatus = InstanceStatus.ACTIVE,
    updated_at: datetime | None = None,
    completed_at: datetime | None = None,
    **kw: Any,
) -> WorkflowInstanceState:
    return WorkflowInstanceState(
        **NR,
        instance_id=INST,
        customer_id="CUST_CHN_042",
        current_status=status,
        total_budget=budget,
        created_at=T0,
        updated_at=updated_at or T0,
        completed_at=completed_at,
        **kw,
    )


def expense(task_id: str, amount: str, n: int = 1, instance_id: str = INST) -> ExpenseEntry:
    return ExpenseEntry(
        expense_id=f"E{task_id}-{n}",
        instance_id=instance_id,
        task_id=task_id,
        amount=amount,
        recorded_at=T0,
    )


def calc(
    states: list[TaskInstanceState],
    *,
    now: datetime = T0,
    inst: WorkflowInstanceState | None = None,
    definition: WorkflowDefinition = DEF,
    **kw: Any,
) -> DashboardMetrics:
    return calculate_dashboard_metrics(
        definition, inst or instance(), states, FixedClock(now), **kw
    )


def all_tasks(status: TaskStatus = NS, **kw: Any) -> list[TaskInstanceState]:
    """One instance of every task (single floor)."""
    out = []
    for t in DEF.ordered_tasks():
        key = "floor_1" if t.repeat_scope else None
        out.append(ts(t.task_id, status, key=key, **kw))
    return out


def phase(m: DashboardMetrics, phase_id: str):
    return next(p for p in m.phases if p.phase_id == phase_id)


def is_2dp(value: Decimal) -> bool:
    return isinstance(value, Decimal) and value.as_tuple().exponent == -2


# ======================================================================================
# 1. Overall & phase-wise progress %
# ======================================================================================


class TestProgress:
    def test_not_applicable_excluded_from_denominator(self) -> None:
        m = calc([ts("C01.01", DONE), ts("C01.02", NA), ts("C01.03"), ts("C01.04")])
        assert (m.total_tasks, m.applicable_tasks, m.closed_tasks) == (4, 3, 1)
        assert m.not_applicable_tasks == 1
        assert m.overall_percent_complete == Decimal("33.33")

    @pytest.mark.parametrize("extra_na", [0, 1, 3, 5])
    def test_adding_inapplicable_tasks_never_changes_percent(self, extra_na: int) -> None:
        base = [ts("C01.01", DONE), ts("C01.02")]
        na = [ts(t, NA) for t in ("C01.03", "C01.04", "C09.01", "C09.02", "C07.07")[:extra_na]]
        m = calc(base + na)
        assert m.overall_percent_complete == Decimal("50.00")
        assert m.applicable_tasks == 2
        assert m.total_tasks == 2 + extra_na

    def test_completed_and_waived_both_count_as_done(self) -> None:
        m = calc([ts("C01.01", DONE), ts("C01.02", WV), ts("C01.03"), ts("C01.04", IP)])
        assert m.closed_tasks == 2
        assert m.overall_percent_complete == Decimal("50.00")

    @pytest.mark.parametrize("status", [NS, IP, PA, BL, RM])
    def test_open_statuses_do_not_count_as_done(self, status: TaskStatus) -> None:
        m = calc([ts("C01.01", DONE), ts("C01.02", status)])
        assert m.closed_tasks == 1
        assert m.overall_percent_complete == Decimal("50.00")

    def test_closed_and_active_status_constants(self) -> None:
        assert {DONE, WV} == CLOSED_STATUSES
        assert {IP, PA, RM, BL} == ACTIVE_STATUSES

    def test_everything_closed_is_100(self) -> None:
        states = all_tasks(DONE)
        states[1] = ts("C01.02", WV)
        states[2] = ts("C01.03", NA)
        m = calc(states)
        assert m.overall_percent_complete == Decimal("100.00")
        assert all(p.percent_complete == Decimal("100.00") for p in m.phases)

    @pytest.mark.parametrize(
        ("done", "applicable", "expected"),
        [
            (1, 3, "33.33"),  # 33.333…
            (2, 3, "66.67"),  # 66.666… rounds up
            (1, 6, "16.67"),
            (1, 7, "14.29"),  # 14.2857…
            (5, 7, "71.43"),  # 71.428…
            (1, 8, "12.50"),
            (0, 4, "0.00"),
        ],
    )
    def test_overall_percent_exact_rounding(
        self, done: int, applicable: int, expected: str
    ) -> None:
        ids = [(t.task_id, "floor_1" if t.repeat_scope else None) for t in DEF.ordered_tasks()]
        states = [
            ts(tid, DONE if i < done else NS, key=key)
            for i, (tid, key) in enumerate(ids[:applicable])
        ]
        m = calc(states)
        assert m.overall_percent_complete == Decimal(expected)
        assert is_2dp(m.overall_percent_complete)

    @pytest.mark.parametrize(
        ("part", "whole", "expected"),
        [
            (1, 32, "3.13"),  # 3.125 -> half-UP (banker's would give 3.12)
            (3, 32, "9.38"),  # 9.375 -> 9.38
            (1, 3, "33.33"),
            (2, 3, "66.67"),
            (3, 3, "100.00"),
            (0, 5, "0.00"),
            (0, 0, "100.00"),  # nothing applicable -> nothing left to do
            (Decimal("1"), Decimal("8"), "12.50"),
        ],
    )
    def test_percent_helper_half_up(self, part: int, whole: int, expected: str) -> None:
        result = percent(part, whole)
        assert result == Decimal(expected)
        assert is_2dp(result)

    def test_phases_ordered_by_sequence_not_definition_order(self) -> None:
        m = calc(all_tasks())
        assert [p.phase_id for p in m.phases] == ["P1", "P2", "P3"]
        assert [p.sequence_no for p in m.phases] == [1, 2, 3]
        assert [p.phase_name for p in m.phases] == [
            "Pre-construction",
            "Superstructure",
            "Finishing",
        ]

    def test_phase_percent_and_counts(self) -> None:
        states = [
            ts("C01.01", DONE),
            ts("C01.02", WV),
            ts("C01.03", NA),
            ts("C01.04", IP),
            ts("C07.07", DONE, key="floor_1"),
            ts("C07.08", NS, "READY", key="floor_1"),
            ts("C07.07", NS, "LOCKED", key="floor_2"),
            ts("C07.08", NS, "LOCKED", key="floor_2"),
            ts("C09.01", NS, "LOCKED"),
            ts("C09.02", NS, "LOCKED"),
        ]
        m = calc(states)
        p1, p2, p3 = m.phases
        assert (p1.total_tasks, p1.applicable_tasks, p1.closed_tasks, p1.percent_complete) == (
            4,
            3,
            2,
            Decimal("66.67"),
        )
        assert (p1.in_progress_tasks, p1.not_applicable_tasks) == (1, 1)
        assert (p2.total_tasks, p2.applicable_tasks, p2.closed_tasks, p2.percent_complete) == (
            4,
            4,
            1,
            Decimal("25.00"),
        )
        assert (p2.ready_tasks, p2.locked_tasks) == (1, 2)
        assert (p3.applicable_tasks, p3.closed_tasks, p3.percent_complete) == (
            2,
            0,
            Decimal("0.00"),
        )
        assert m.overall_percent_complete == Decimal("33.33")  # 3 of 9

    def test_phase_with_only_inapplicable_tasks_is_complete(self) -> None:
        m = calc([ts("C01.01"), ts("C09.01", NA), ts("C09.02", NA)])
        p3 = phase(m, "P3")
        assert (p3.total_tasks, p3.applicable_tasks, p3.percent_complete) == (
            2,
            0,
            Decimal("100.00"),
        )

    def test_phase_without_task_states_still_reported(self) -> None:
        m = calc([ts("C01.01")])
        assert [p.phase_id for p in m.phases] == ["P1", "P2", "P3"]
        assert phase(m, "P2").total_tasks == 0

    def test_repeated_floor_instances_count_individually(self) -> None:
        states = [ts("C07.07", DONE, key=f"floor_{i}") for i in (1, 2, 3)] + [
            ts("C07.08", NS, key="floor_1")
        ]
        m = calc(states)
        assert (m.applicable_tasks, m.closed_tasks, m.overall_percent_complete) == (
            4,
            3,
            Decimal("75.00"),
        )

    def test_status_breakdown(self) -> None:
        states = [
            ts("C01.01", DONE),
            ts("C01.02", NS, "READY"),
            ts("C01.03", NS, "LOCKED"),
            ts("C01.04", NS),
            ts("C07.07", IP, key="floor_1"),
            ts("C07.08", PA, key="floor_1"),
            ts("C07.07", BL, "BLOCKED:STEEL_SHORTAGE", key="floor_2"),
            ts("C07.08", RM, key="floor_2"),
            ts("C09.01", WV),
            ts("C09.02", NA, "DORMANT"),
        ]
        m = calc(states)
        assert (m.ready_tasks, m.locked_tasks) == (
            2,
            1,
        )  # NOT_STARTED with no reason counts as ready
        assert (m.in_progress_tasks, m.pending_approval_tasks) == (1, 1)
        assert (m.blocked_tasks, m.remediating_tasks, m.not_applicable_tasks) == (1, 1, 1)
        assert m.closed_tasks == 2
        counts = dict(m.status_counts)
        assert [s for s, _ in m.status_counts] == list(TaskStatus)  # every status, enum order
        assert counts[NS] == 3 and counts[DONE] == 1 and counts[TaskStatus.WAIVED] == 1
        assert sum(counts.values()) == m.total_tasks == 10

    def test_cancelled_excluded_from_denominator(self) -> None:
        cx = TaskStatus.CANCELLED
        m = calc(
            [
                ts("C01.01", DONE, cost="100"),
                ts("C01.02", cx, "CASE_CLOSED", cost="50"),
                ts("C01.03", NA),
                ts("C01.04", NS, cost="25"),
            ]
        )
        assert (m.total_tasks, m.applicable_tasks, m.closed_tasks) == (4, 2, 1)
        assert (m.cancelled_tasks, m.not_applicable_tasks) == (1, 1)
        assert m.overall_percent_complete == Decimal("50.00")
        assert dict(m.status_counts)[cx] == 1
        p1 = phase(m, "P1")
        assert (p1.applicable_tasks, p1.cancelled_tasks, p1.percent_complete) == (
            2,
            1,
            Decimal("50.00"),
        )
        # cancelled work drops out of planned days and estimated cost, like N/A work
        assert m.total_estimated_days == Decimal("7.00")  # C01.01 (5) + C01.04 (2)
        assert m.total_estimated_cost == Decimal("125.00")

    def test_closed_case_with_cancelled_remainder_is_complete(self) -> None:
        closed = instance(status=InstanceStatus.COMPLETED, completed_at=T0 + timedelta(days=3))
        states = [ts("C01.01", DONE), ts("C01.02", DONE)] + [
            ts(t, TaskStatus.CANCELLED, "CASE_CLOSED") for t in ("C01.03", "C01.04", "C09.01")
        ]
        m = calc(states, inst=closed, now=T0 + timedelta(days=5))
        assert m.overall_percent_complete == Decimal("100.00")
        assert m.remaining_days == Decimal("0.00")
        assert m.cancelled_tasks == 3

    # -- D1-3: a cancelled case is not "complete" ----------------------------------------

    def _mixed(self, closing: TaskStatus) -> list[TaskInstanceState]:
        # 2 done, 1 not applicable, 3 open or closed with the case
        return [ts("C01.01", DONE), ts("C01.02", DONE), ts("C01.03", NA)] + [
            ts(t, closing, "CASE_CANCELLED" if closing is TaskStatus.CANCELLED else None)
            for t in ("C01.04", "C09.01", "C09.02")
        ]

    def test_active_case_percent(self) -> None:
        m = calc(self._mixed(NS))
        assert m.instance_status is InstanceStatus.ACTIVE
        assert m.overall_percent_complete == Decimal("40.00")  # 2 of 5 applicable

    def test_completed_case_percent(self) -> None:
        done = instance(status=InstanceStatus.COMPLETED, completed_at=T0 + timedelta(days=1))
        m = calc(self._mixed(DONE), inst=done, now=T0 + timedelta(days=2))
        assert m.instance_status is InstanceStatus.COMPLETED
        assert m.overall_percent_complete == Decimal("100.00")

    def test_cancelled_case_shows_progress_reached_not_100(self) -> None:
        cancelled = instance(status=InstanceStatus.CANCELLED, updated_at=T0 + timedelta(days=1))
        m = calc(self._mixed(TaskStatus.CANCELLED), inst=cancelled, now=T0 + timedelta(days=2))
        assert m.instance_status is InstanceStatus.CANCELLED
        assert m.overall_percent_complete == Decimal("40.00")  # 2 of (2 + 3 cancelled)
        assert (m.applicable_tasks, m.cancelled_tasks, m.closed_tasks) == (2, 3, 2)
        p1, p_last = phase(m, "P1"), phase(m, PHASE_OF["C09.01"])
        assert p1.percent_complete == Decimal("66.67")  # C01.01, C01.02 done; C01.04 cancelled
        assert p_last.percent_complete == Decimal("0.00")  # nothing done before cancellation

    def test_cancelled_case_with_nothing_done_is_0_not_100(self) -> None:
        cancelled = instance(status=InstanceStatus.CANCELLED, updated_at=T0)
        states = [ts(t, TaskStatus.CANCELLED, "CASE_CANCELLED") for t in ("C01.01", "C01.02")]
        m = calc(states + [ts("C01.03", NA)], inst=cancelled)
        assert m.overall_percent_complete == Decimal("0.00")
        assert phase(m, "P1").percent_complete == Decimal("0.00")

    def test_cancel_action_end_to_end(self) -> None:
        clock = FixedClock(T0)
        r = initialize_workflow(DEF, instance_id=INST, customer_id="C", context={}, clock=clock)
        before = calculate_dashboard_metrics(DEF, r.instance_state, r.task_states, clock)
        r = apply_action(
            DEF, r.instance_state, r.task_states, ActionRequest(action="CANCEL"), clock
        )
        m = calculate_dashboard_metrics(DEF, r.instance_state, r.task_states, clock)
        assert m.instance_status is InstanceStatus.CANCELLED
        assert m.overall_percent_complete == before.overall_percent_complete == Decimal("0.00")

    def test_spend_on_cancelled_task_still_counts(self) -> None:
        m = calc([ts("C01.01", TaskStatus.CANCELLED, spent="40")], inst=instance(budget="100"))
        assert m.total_spent == Decimal("40.00") and m.remaining_balance == Decimal("60.00")

    def test_empty_case(self) -> None:
        m = calc([])
        assert (m.total_tasks, m.applicable_tasks, m.overall_percent_complete) == (
            0,
            0,
            Decimal("100.00"),
        )
        assert m.remaining_days == Decimal("0.00")


class TestInputValidation:
    def test_definition_mismatch(self) -> None:
        other = instance().model_copy(update={"workflow_version": "2"})
        with pytest.raises(WorkflowDefinitionError, match="does not match"):
            calc([], inst=other)

    def test_task_from_other_instance(self) -> None:
        with pytest.raises(WorkflowEngineError) as exc:
            calc([ts("C01.01", instance_id="INST_2")])
        assert exc.value.code == "INSTANCE_MISMATCH"

    def test_unknown_task(self) -> None:
        bad = ts("C01.01").model_copy(update={"task_id": "C99.99"})
        with pytest.raises(TaskNotFoundError):
            calc([bad])

    def test_duplicate_task_instance(self) -> None:
        with pytest.raises(WorkflowEngineError) as exc:
            calc([ts("C07.07", key="floor_1"), ts("C07.07", DONE, key="floor_1")])
        assert exc.value.code == "DUPLICATE_TASK_INSTANCE"

    def test_same_task_different_floors_is_fine(self) -> None:
        assert calc([ts("C07.07", key="floor_1"), ts("C07.07", key="floor_2")]).total_tasks == 2

    def test_negative_window_rejected(self) -> None:
        with pytest.raises(ValueError, match="at_risk_window"):
            calc([], at_risk_window=timedelta(hours=-1))

    def test_inputs_untouched_and_result_deterministic(self) -> None:
        states = all_tasks(IP, due=T0 + timedelta(days=1))
        snapshot = [s.model_dump() for s in states]
        first = calc(states, now=T0 + timedelta(hours=3))
        second = calc(states, now=T0 + timedelta(hours=3))
        assert first == second
        assert [s.model_dump() for s in states] == snapshot

    def test_task_state_order_does_not_matter(self) -> None:
        states = all_tasks(IP, due=T0)
        a = calc(states, now=T0 + timedelta(days=1))
        b = calc(list(reversed(states)), now=T0 + timedelta(days=1))
        assert a == b


# ======================================================================================
# 2. Time & SLA tracking
# ======================================================================================


class TestDurations:
    @pytest.mark.parametrize(
        ("kw", "expected"),
        [
            ({"estimated_duration_days": "5", "sla_days": "7"}, "5"),  # estimate wins
            ({"sla_days": "10"}, "10"),  # fallback to SLA
            ({"estimated_duration_days": "0", "sla_days": "9"}, "0"),  # explicit 0 is an estimate
            ({"estimated_duration_days": "2.5"}, "2.5"),
            ({}, "0"),
        ],
    )
    def test_task_duration_days(self, kw: dict[str, str], expected: str) -> None:
        assert task_duration_days(_t("P1", "X", 1, **kw)) == Decimal(expected)

    def test_total_and_remaining_days_with_sla_fallback(self) -> None:
        # applicable durations: C01.01 5 + C01.02 10(sla) + C01.03 0 + C01.04 2
        #                       + C07.07 7 + C07.08 3 + C09.01 4 + C09.02 6(sla) = 37
        m = calc(all_tasks())
        assert m.total_estimated_days == Decimal("37.00")
        assert m.remaining_days == Decimal("37.00")
        assert is_2dp(m.total_estimated_days) and is_2dp(m.remaining_days)

    def test_closed_tasks_leave_remaining_but_stay_in_total(self) -> None:
        states = all_tasks()
        states[0] = ts("C01.01", DONE)  # -5
        states[1] = ts("C01.02", WV)  # -10 (sla fallback)
        states[3] = ts("C01.04", IP)  # in progress: still counted in full
        m = calc(states)
        assert m.total_estimated_days == Decimal("37.00")
        assert m.remaining_days == Decimal("22.00")

    def test_not_applicable_excluded_from_total_and_remaining(self) -> None:
        states = all_tasks()
        states[1] = ts("C01.02", NA)  # 10 sla days gone entirely
        m = calc(states)
        assert (m.total_estimated_days, m.remaining_days) == (Decimal("27.00"), Decimal("27.00"))

    def test_each_floor_adds_its_duration(self) -> None:
        floors = [ts(t, key=f"floor_{i}") for i in (1, 2, 3) for t in ("C07.07", "C07.08")]
        m = calc(floors)
        assert m.total_estimated_days == Decimal("30.00")  # 3 x (7 + 3)
        assert phase(m, "P2").estimated_days == Decimal("30.00")

    def test_phase_estimated_and_remaining_days(self) -> None:
        states = all_tasks()
        states[0] = ts("C01.01", DONE)
        states[7] = ts("C09.02", WV)
        m = calc(states)
        p1, p2, p3 = m.phases
        assert (p1.estimated_days, p1.remaining_estimated_days) == (
            Decimal("17.00"),
            Decimal("12.00"),
        )
        assert (p2.estimated_days, p2.remaining_estimated_days) == (
            Decimal("10.00"),
            Decimal("10.00"),
        )
        assert (p3.estimated_days, p3.remaining_estimated_days) == (
            Decimal("10.00"),
            Decimal("4.00"),
        )
        assert sum(p.remaining_estimated_days for p in m.phases) == m.remaining_days

    @pytest.mark.parametrize(
        ("delta", "expected"),
        [
            (timedelta(0), "0.00"),
            (timedelta(days=3, hours=12), "3.50"),
            (timedelta(days=1, hours=1), "1.04"),  # 1.0416…
            (timedelta(hours=18), "0.75"),
            (timedelta(days=45), "45.00"),
            (timedelta(minutes=7), "0.00"),  # 0.0048… rounds to 0
            (timedelta(minutes=8), "0.01"),  # 0.0055… rounds half-up to 0.01
        ],
    )
    def test_elapsed_days(self, delta: timedelta, expected: str) -> None:
        m = calc([], now=T0 + delta)
        assert m.elapsed_days == Decimal(expected)
        assert is_2dp(m.elapsed_days)

    def test_elapsed_never_negative_if_clock_before_creation(self) -> None:
        assert calc([], now=T0 - timedelta(days=2)).elapsed_days == Decimal("0.00")

    def test_elapsed_independent_of_clock_timezone(self) -> None:
        now = T0 + timedelta(days=2)
        m = calc([], now=now.astimezone(IST))
        assert m.elapsed_days == Decimal("2.00")
        assert m.as_of == now and m.as_of.utcoffset() == timedelta(0)

    def test_expected_completion_is_now_plus_remaining(self) -> None:
        now = T0 + timedelta(days=3)
        m = calc(all_tasks(), now=now)
        assert m.expected_completion_at == now + timedelta(days=37)

    def test_expected_completion_fractional_days(self) -> None:
        d = build_definition(
            tasks=(*DEF.tasks[:-1], _t("P3", "C09.02", 2, estimated_duration_days="2.5"))
        )
        m = calc([ts("C09.02")], definition=d)
        assert m.remaining_days == Decimal("2.50")
        assert m.expected_completion_at == T0 + timedelta(hours=60)

    def test_expected_completion_is_now_when_nothing_remains(self) -> None:
        now = T0 + timedelta(days=9)
        m = calc(all_tasks(DONE), now=now)
        assert m.remaining_days == Decimal("0.00")
        assert m.expected_completion_at == now

    def test_completed_case_freezes_clock_at_completed_at(self) -> None:
        done_at = T0 + timedelta(days=40)
        inst = instance(status=InstanceStatus.COMPLETED, updated_at=done_at, completed_at=done_at)
        m = calc(all_tasks(DONE), inst=inst, now=T0 + timedelta(days=100))
        assert m.elapsed_days == Decimal("40.00")
        assert m.expected_completion_at == done_at

    def test_cancelled_case_freezes_clock_and_has_no_eta(self) -> None:
        cancelled_at = T0 + timedelta(days=12)
        inst = instance(status=InstanceStatus.CANCELLED, updated_at=cancelled_at)
        states = all_tasks(IP, due=T0 + timedelta(days=1))
        m = calc(states, inst=inst, now=T0 + timedelta(days=30))
        assert m.elapsed_days == Decimal("12.00")
        assert m.expected_completion_at is None
        assert m.sla_breached_task_ids == () and m.at_risk_task_ids == ()


class TestSla:
    DUE = T0 + timedelta(days=5)

    @pytest.mark.parametrize(
        ("now", "overdue", "at_risk"),
        [
            (T0, False, False),
            (DUE - timedelta(days=1, seconds=1), False, False),  # just outside the 24h window
            (DUE - timedelta(days=1), False, True),  # exactly 24h before due
            (DUE - timedelta(hours=3), False, True),
            (DUE, False, True),  # due *now* is not yet overdue (strict >)
            (DUE + timedelta(seconds=1), True, False),
            (DUE + timedelta(days=10), True, False),
        ],
    )
    def test_window_boundaries(self, now: datetime, overdue: bool, at_risk: bool) -> None:
        m = calc([ts("C01.01", IP, due=self.DUE)], now=now)
        assert (m.sla_breached_task_ids == ("C01.01",)) is overdue
        assert (m.at_risk_task_ids == ("C01.01",)) is at_risk
        assert not (overdue and at_risk)

    @pytest.mark.parametrize("status", [IP, PA, RM, BL])
    def test_every_active_status_is_tracked(self, status: TaskStatus) -> None:
        m = calc([ts("C01.01", status, due=self.DUE)], now=self.DUE + timedelta(hours=1))
        assert m.sla_breached_task_ids == ("C01.01",)

    @pytest.mark.parametrize("status", [NS, DONE, WV, NA])
    def test_inactive_and_terminal_tasks_never_flagged(self, status: TaskStatus) -> None:
        for now in (self.DUE - timedelta(hours=1), self.DUE + timedelta(days=3)):
            m = calc([ts("C01.01", status, due=self.DUE)], now=now)
            assert m.sla_breached_task_ids == () and m.at_risk_task_ids == ()

    def test_task_without_due_date_never_flagged(self) -> None:
        m = calc([ts("C01.01", IP)], now=T0 + timedelta(days=365))
        assert m.sla_breached_task_ids == () and m.at_risk_task_ids == ()

    def test_advancing_fixed_clock_moves_task_through_states(self) -> None:
        clock = FixedClock(T0)
        states = [ts("C01.01", IP, due=self.DUE)]
        seen = []
        for _ in range(6):
            m = calculate_dashboard_metrics(DEF, instance(), states, clock)
            seen.append((m.at_risk_task_ids, m.sla_breached_task_ids))
            clock.advance(days=1)
        ok, risk = ((), ()), (("C01.01",), ())
        # days 0..3 fine, day 4 = due-24h (at risk), day 5 = due (still at risk)
        assert seen == [ok, ok, ok, ok, risk, risk]
        clock.advance(seconds=1)
        assert calculate_dashboard_metrics(
            DEF, instance(), states, clock
        ).sla_breached_task_ids == ("C01.01",)

    def test_custom_window(self) -> None:
        states = [ts("C01.01", IP, due=self.DUE)]
        now = self.DUE - timedelta(hours=36)
        assert calc(states, now=now).at_risk_task_ids == ()
        assert calc(states, now=now, at_risk_window=timedelta(hours=48)).at_risk_task_ids == (
            "C01.01",
        )
        assert (
            calc(
                states, now=self.DUE - timedelta(minutes=1), at_risk_window=timedelta(0)
            ).at_risk_task_ids
            == ()
        )
        assert timedelta(hours=24) == DEFAULT_AT_RISK_WINDOW

    def test_due_dates_in_other_timezones(self) -> None:
        due_ist = self.DUE.astimezone(IST)
        m = calc([ts("C01.01", IP, due=due_ist)], now=self.DUE + timedelta(minutes=1))
        assert m.sla_breached_task_ids == ("C01.01",)

    def test_mixed_case_labels_ordering_and_phase_split(self) -> None:
        now = T0 + timedelta(days=10)
        states = [
            ts("C09.01", IP, due=now - timedelta(days=1)),  # overdue, P3
            ts("C07.07", IP, key="floor_10", due=now - timedelta(hours=1)),  # overdue, P2
            ts("C07.07", PA, key="floor_2", due=now - timedelta(hours=2)),  # overdue, P2
            ts("C07.08", BL, key="floor_2", due=now + timedelta(hours=5)),  # at risk, P2
            ts("C01.04", RM, due=now + timedelta(hours=23)),  # at risk, P1
            ts("C01.01", IP, due=now + timedelta(days=3)),  # fine
            ts("C01.02", DONE, due=now - timedelta(days=5)),  # closed: ignored
        ]
        m = calc(states, now=now)
        # ordered by phase seq, task seq, then natural floor order (floor_2 before floor_10)
        assert m.sla_breached_task_ids == ("C07.07:floor_2", "C07.07:floor_10", "C09.01")
        assert m.at_risk_task_ids == ("C01.04", "C07.08:floor_2")
        p1, p2, p3 = m.phases
        assert (p1.overdue_task_ids, p1.at_risk_task_ids) == ((), ("C01.04",))
        assert (p2.overdue_task_ids, p2.at_risk_task_ids) == (
            ("C07.07:floor_2", "C07.07:floor_10"),
            ("C07.08:floor_2",),
        )
        assert (p3.overdue_task_ids, p3.at_risk_task_ids) == (("C09.01",), ())

    def test_on_hold_case_still_tracks_sla(self) -> None:
        inst = instance(status=InstanceStatus.ON_HOLD)
        m = calc([ts("C01.01", IP, due=self.DUE)], inst=inst, now=self.DUE + timedelta(hours=1))
        assert m.sla_breached_task_ids == ("C01.01",)
        assert m.expected_completion_at is not None

    def test_with_state_machine_due_dates(self) -> None:
        """START sets due_at = now + sla (C01.01: 7d SLA); metrics see at-risk, then overdue."""
        clock = FixedClock(T0)
        r = initialize_workflow(
            DEF,
            instance_id=INST,
            customer_id="CUST_CHN_042",
            context={},
            clock=clock,
            total_budget="4500000",
        )
        m = calculate_dashboard_metrics(DEF, r.instance_state, r.task_states, clock)
        assert (m.ready_tasks, m.locked_tasks, m.applicable_tasks) == (
            4,
            4,
            8,
        )  # C01.01/03/04 + C09.02 have no deps
        r = apply_action(
            DEF,
            r.instance_state,
            r.task_states,
            ActionRequest(action="START", task_id="C01.01"),
            clock,
        )
        assert r.task("C01.01").due_at == T0 + timedelta(days=7)
        clock.advance(days=6, hours=1)
        m = calculate_dashboard_metrics(DEF, r.instance_state, r.task_states, clock)
        assert m.at_risk_task_ids == ("C01.01",) and m.in_progress_tasks == 1
        assert m.elapsed_days == Decimal("6.04")
        clock.advance(days=1)
        m = calculate_dashboard_metrics(DEF, r.instance_state, r.task_states, clock)
        assert m.sla_breached_task_ids == ("C01.01",) and m.at_risk_task_ids == ()
        assert m.total_budget == Decimal("4500000.00")


# ======================================================================================
# 3. Money & balance
# ======================================================================================


COSTED = [
    ts("C01.01", DONE, cost="25000.00", spent="24000.00"),
    ts("C01.02", DONE, cost="15000.00", spent="18500.50"),
    ts("C01.03", NA, cost="90000.00", spent="0"),
    ts("C07.07", IP, key="floor_1", cost="1200000.00", spent="400000.00"),
    ts("C07.07", NS, key="floor_2", cost="1200000.00"),
    ts("C09.01", NS, cost="350000.00"),
]
# applicable estimated cost: 25000 + 15000 + 1200000 + 1200000 + 350000 = 2,790,000.00
# actual_spent fallback:     24000 + 18500.50 + 400000                   =   442,500.50


class TestMoney:
    def test_budget_from_instance(self) -> None:
        m = calc(COSTED, inst=instance(budget="3000000"))
        assert m.total_budget == Decimal("3000000.00")
        assert m.total_estimated_cost == Decimal("2790000.00")

    def test_budget_falls_back_to_applicable_estimated_cost(self) -> None:
        m = calc(COSTED)  # budget 0
        assert m.total_budget == Decimal("2790000.00")  # NA task's 90,000 excluded
        assert m.total_budget == m.total_estimated_cost

    def test_spent_falls_back_to_actual_spent_without_ledger(self) -> None:
        for expenses in (None, []):
            m = calc(COSTED, inst=instance(budget="3000000"), expenses=expenses)
            assert m.total_spent == Decimal("442500.50")
            assert m.remaining_balance == Decimal("2557499.50")

    def test_ledger_is_authoritative_when_present(self) -> None:
        ledger = [
            expense("C01.01", "10000.25"),
            expense("C01.01", "4999.75", 2),
            expense("C07.07", "500000"),
        ]
        m = calc(COSTED, inst=instance(budget="3000000"), expenses=ledger)
        assert m.total_spent == Decimal("515000.00")  # actual_spent on the states is ignored
        assert m.remaining_balance == Decimal("2485000.00")

    def test_ledger_accepts_any_iterable(self) -> None:
        ledger = (e for e in [expense("C01.01", "100.10"), expense("C09.01", "0.90")])
        assert calc(COSTED, expenses=ledger).total_spent == Decimal("101.00")

    def test_decimal_precision_no_float_drift(self) -> None:
        ledger = [expense("C01.01", "0.10", 1), expense("C01.01", "0.20", 2)]
        m = calc([ts("C01.01", cost="0.30")], expenses=ledger)
        assert m.total_spent == Decimal("0.30")  # 0.1 + 0.2 would be 0.30000000000000004 in float
        assert m.remaining_balance == Decimal("0.00")
        assert m.is_over_budget is False
        for value in (m.total_budget, m.total_spent, m.remaining_balance, m.total_estimated_cost):
            assert is_2dp(value)

    def test_paise_sum_exact(self) -> None:
        ledger = [expense("C01.01", "0.01", n) for n in range(1, 101)]
        assert calc([ts("C01.01")], expenses=ledger).total_spent == Decimal("1.00")

    @pytest.mark.parametrize(
        ("budget", "spent", "balance", "util", "over"),
        [
            ("1000000", "250000", "750000.00", "25.00", False),
            ("1000000", "1000000", "0.00", "100.00", False),  # exactly on budget is not over
            ("1000000", "1000000.01", "-0.01", "100.00", True),  # one paisa over
            ("1000000", "1125000", "-125000.00", "112.50", True),
            ("300000", "100000", "200000.00", "33.33", False),
            ("300000", "200000", "100000.00", "66.67", False),
            ("1000000", "0", "1000000.00", "0.00", False),
        ],
    )
    def test_balance_utilisation_and_overspend(
        self, budget: str, spent: str, balance: str, util: str, over: bool
    ) -> None:
        ledger = [expense("C01.01", spent)] if Decimal(spent) > 0 else []
        m = calc([ts("C01.01")], inst=instance(budget=budget), expenses=ledger)
        assert m.total_spent == Decimal(spent)
        assert m.remaining_balance == Decimal(balance)
        assert m.budget_utilization_pct == Decimal(util)
        assert m.is_over_budget is over
        assert is_2dp(m.budget_utilization_pct)

    def test_utilisation_can_exceed_100(self) -> None:
        m = calc(
            [ts("C01.01")], inst=instance(budget="100000"), expenses=[expense("C01.01", "350000")]
        )
        assert m.budget_utilization_pct == Decimal("350.00")
        assert m.remaining_balance == Decimal("-250000.00")

    def test_zero_budget_and_no_costs(self) -> None:
        m = calc([ts("C01.01")])
        assert (m.total_budget, m.total_spent, m.remaining_balance) == (Decimal("0.00"),) * 3
        assert m.budget_utilization_pct == Decimal("0.00")
        assert m.is_over_budget is False

    def test_spend_without_any_budget(self) -> None:
        m = calc([ts("C01.01")], expenses=[expense("C01.01", "5000")])
        assert m.total_budget == Decimal("0.00")
        assert m.budget_utilization_pct is None  # undefined: x / 0
        assert m.is_over_budget is True
        assert m.remaining_balance == Decimal("-5000.00")

    def test_spend_on_inapplicable_task_still_counts(self) -> None:
        states = [ts("C01.01", cost="1000"), ts("C01.03", NA, cost="90000", spent="7500")]
        m = calc(states)
        assert m.total_budget == Decimal("1000.00")  # NA estimate excluded from fallback budget
        assert m.total_spent == Decimal("7500.00")  # but real money spent is counted
        assert m.is_over_budget is True
        assert phase(m, "P1").actual_spent == Decimal("7500.00")

    def test_phase_money_from_actual_spent(self) -> None:
        m = calc(COSTED, inst=instance(budget="3000000"))
        p1, p2, p3 = m.phases
        assert (p1.estimated_cost, p1.actual_spent, p1.remaining_balance) == (
            Decimal("40000.00"),
            Decimal("42500.50"),
            Decimal("-2500.50"),
        )
        assert (p2.estimated_cost, p2.actual_spent, p2.remaining_balance) == (
            Decimal("2400000.00"),
            Decimal("400000.00"),
            Decimal("2000000.00"),
        )
        assert (p3.estimated_cost, p3.actual_spent, p3.remaining_balance) == (
            Decimal("350000.00"),
            Decimal("0.00"),
            Decimal("350000.00"),
        )
        assert sum(p.estimated_cost for p in m.phases) == m.total_estimated_cost
        assert sum(p.actual_spent for p in m.phases) == m.total_spent

    def test_phase_money_from_ledger(self) -> None:
        ledger = [
            expense("C01.01", "26000"),  # P1 overspent
            expense("C07.07", "300000", 1),  # floor 1
            expense("C07.07", "450000.75", 2),  # floor 2 - same task_id, aggregated
            expense("C09.02", "1200"),  # task with no state in COSTED: still attributed to P3
        ]
        m = calc(COSTED, inst=instance(budget="3000000"), expenses=ledger)
        p1, p2, p3 = m.phases
        assert (p1.actual_spent, p1.remaining_balance) == (Decimal("26000.00"), Decimal("14000.00"))
        assert (p2.actual_spent, p2.remaining_balance) == (
            Decimal("750000.75"),
            Decimal("1649999.25"),
        )
        assert (p3.actual_spent, p3.remaining_balance) == (Decimal("1200.00"), Decimal("348800.00"))
        assert m.total_spent == Decimal("777200.75")
        assert sum(p.actual_spent for p in m.phases) == m.total_spent
        assert all(
            is_2dp(v)
            for p in m.phases
            for v in (p.estimated_cost, p.actual_spent, p.remaining_balance)
        )

    def test_ledger_entry_for_other_instance_rejected(self) -> None:
        with pytest.raises(WorkflowEngineError) as exc:
            calc(COSTED, expenses=[expense("C01.01", "10", instance_id="INST_2")])
        assert exc.value.code == "INSTANCE_MISMATCH"

    def test_ledger_entry_for_unknown_task_rejected(self) -> None:
        with pytest.raises(TaskNotFoundError):
            calc(COSTED, expenses=[expense("C99.99", "10")])


# ======================================================================================
# 4. Dashboard shape
# ======================================================================================


def test_full_dashboard_snapshot() -> None:
    now = T0 + timedelta(days=20, hours=6)
    states = [
        ts("C01.01", DONE, cost="25000", spent="25000"),
        ts("C01.02", WV, cost="15000"),
        ts("C01.03", NA, "APPLICABILITY_RULE"),
        ts("C01.04", DONE, cost="60000", spent="64000"),
        ts(
            "C07.07",
            IP,
            key="floor_1",
            cost="1200000",
            spent="300000",
            due=now + timedelta(hours=10),
        ),
        ts("C07.08", NS, "LOCKED", key="floor_1", cost="800000"),
        ts("C09.01", NS, "LOCKED", cost="350000"),
        ts("C09.02", NS, "LOCKED", cost="150000"),
    ]
    m = calc(states, now=now, inst=instance(budget="2500000"))
    assert m.instance_id == INST and m.as_of == now
    assert (m.total_tasks, m.applicable_tasks, m.closed_tasks) == (8, 7, 3)
    assert m.overall_percent_complete == Decimal("42.86")  # 3/7
    assert [p.percent_complete for p in m.phases] == [
        Decimal("100.00"),
        Decimal("0.00"),
        Decimal("0.00"),
    ]
    # 5 + 10 + 2 + 7 + 3 + 4 + 6 = 37 total; open: 7 + 3 + 4 + 6 = 20
    assert (m.total_estimated_days, m.remaining_days, m.elapsed_days) == (
        Decimal("37.00"),
        Decimal("20.00"),
        Decimal("20.25"),
    )
    assert m.expected_completion_at == now + timedelta(days=20)
    assert m.at_risk_task_ids == ("C07.07:floor_1",) and m.sla_breached_task_ids == ()
    assert (m.total_budget, m.total_estimated_cost, m.total_spent) == (
        Decimal("2500000.00"),
        Decimal("2600000.00"),
        Decimal("389000.00"),
    )
    assert m.remaining_balance == Decimal("2111000.00")
    assert m.budget_utilization_pct == Decimal("15.56")
    assert m.is_over_budget is False
    assert phase(m, "P1").remaining_balance == Decimal("11000.00")  # 100,000 est - 89,000 spent
    # round-trips through JSON without losing precision
    assert DashboardMetrics.model_validate_json(m.model_dump_json()) == m
