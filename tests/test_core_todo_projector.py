"""Unit tests for workflow_engine.core.todo_projector (Step 5).

Sample data — a compact WF_TN_NEWRES slice (phases and tasks deliberately listed out of
order) whose task specs are chosen to pin down every ``allowed_actions`` shape:

    P1 Approvals (seq 1)
        C01.01 site survey        no approval, skip NOT_ALLOWED, EX-M exception
                                  roles ENGINEER (primary) + CUSTOMER, 3-step checklist
        C01.02 soil test          no approval, skip ALLOWED
        C01.03 plan approval      approval, ABSOLUTE hard stop, EX-F -> C01.04, 3 documents
        C01.04 rectify deviations remediation handler
        C01.05 bank valuation     approval, skip ALLOWED
        C01.06 design vetting     approval, skip NOT_ALLOWED          (depends on C01.03)
        C01.07 loan sanction      approval, skip WITH_WAIVER
    P2 Superstructure (seq 2)
        C07.07 shuttering    PER_FLOOR                                (depends on C01.06, C01.02)
        C07.08 concrete pour PER_FLOOR, exception STEEL_SHORTAGE (BLOCKED)
    P3 Finishing (seq 3)
        C09.01 plastering                                             (depends on C07.08)
        C09.02 handover      WAIVER_ONLY hard stop (task flag not set) (depends on C09.01)

Most tests build task states by hand so each bucket / card can be pinned exactly; the
integration tests drive the real state machine.
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from workflow_engine.core.clock import FixedClock
from workflow_engine.core.contracts import (
    ConditionVariableSpec,
    HardStopSpec,
    HardStopWaiverRoleSpec,
    InstanceStatus,
    PhaseSpec,
    RepeatRuleSpec,
    RoleSpec,
    TaskAction,
    TaskChecklistSpec,
    TaskDependencySpec,
    TaskDocumentSpec,
    TaskExceptionSpec,
    TaskInstanceState,
    TaskRoleSpec,
    TaskSpec,
    TaskStatus,
    TodoGroup,
    TodoItem,
    TodoList,
    WorkflowDefinition,
    WorkflowInstanceState,
    WorkflowSpec,
)
from workflow_engine.core.errors import (
    TaskNotFoundError,
    WorkflowDefinitionError,
    WorkflowEngineError,
)
from workflow_engine.core.state_machine import ActionRequest, apply_action, initialize_workflow
from workflow_engine.core.todo_projector import classify_task, project_todo_item, project_todo_list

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
A = TaskAction
G = TodoGroup


# ======================================================================================
# Builders
# ======================================================================================


def _t(phase: str, task_id: str, seq: int, name: str, **kw: Any) -> TaskSpec:
    return TaskSpec(**NR, phase_id=phase, task_id=task_id, task_name=name, sequence_no=seq, **kw)


def _dep(task_id: str, on: str) -> TaskDependencySpec:
    return TaskDependencySpec(**NR, task_id=task_id, depends_on_task_id=on)


def build_definition(**overrides: Any) -> WorkflowDefinition:
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(**NR, workflow_name="New Residential Construction", region="TN"),
        phases=(
            PhaseSpec(**NR, phase_id="P2", phase_name="Superstructure", sequence_no=2),
            PhaseSpec(**NR, phase_id="P3", phase_name="Finishing", sequence_no=3),
            PhaseSpec(**NR, phase_id="P1", phase_name="Approvals", sequence_no=1),
        ),
        tasks=(
            _t("P3", "C09.02", 2, "Handover"),
            _t(
                "P1",
                "C01.03",
                3,
                "Building plan approval",
                approval_required=True,
                is_hard_stop=True,
            ),
            _t("P1", "C01.01", 1, "Site survey"),
            _t("P1", "C01.02", 2, "Soil test", skip_policy="ALLOWED", mandatory_status="OPTIONAL"),
            _t("P1", "C01.04", 4, "Rectify plan deviations", is_remediation=True),
            _t("P1", "C01.05", 5, "Bank valuation", approval_required=True, skip_policy="ALLOWED"),
            _t("P1", "C01.06", 6, "Structural design vetting", approval_required=True),
            _t(
                "P1",
                "C01.07",
                7,
                "Loan sanction",
                approval_required=True,
                skip_policy="WITH_WAIVER",
            ),
            _t("P2", "C07.08", 2, "Concrete pour", repeat_scope="PER_FLOOR"),
            _t("P2", "C07.07", 1, "Shuttering", repeat_scope="PER_FLOOR"),
            _t("P3", "C09.01", 1, "Plastering"),
        ),
        task_dependencies=(
            _dep("C01.03", "C01.01"),
            _dep("C01.06", "C01.03"),
            _dep("C07.07", "C01.06"),
            _dep("C07.07", "C01.02"),
            _dep("C07.08", "C07.07"),
            _dep("C09.01", "C07.08"),
            _dep("C09.02", "C09.01"),
        ),
        task_exceptions=(
            TaskExceptionSpec(
                **NR, task_id="C01.01", exception_type_id="SURVEYOR_DELAY", action="EX-M"
            ),
            TaskExceptionSpec(
                **NR,
                task_id="C01.03",
                exception_type_id="PLAN_REJECTED",
                action="EX-F",
                handler_task_id="C01.04",
            ),
            TaskExceptionSpec(
                **NR,
                task_id="C07.08",
                exception_type_id="STEEL_SHORTAGE",
                resulting_status="BLOCKED",
            ),
        ),
        hard_stops=(
            HardStopSpec(
                **NR,
                hard_stop_id="HS_PLAN",
                task_id="C01.03",
                hard_stop_level="ABSOLUTE",
                reason="Sanctioned building plan required (TNCDBR 2019)",
            ),
            HardStopSpec(
                **NR,
                hard_stop_id="HS_HANDOVER",
                task_id="C09.02",
                hard_stop_level="WAIVER_ONLY",
                waiver_allowed=True,
                reason="Completion certificate pending",
            ),
        ),
        hard_stop_waiver_roles=(
            HardStopWaiverRoleSpec(**NR, task_id="C09.02", role_id="INIHOME_OPS"),
        ),
        roles=(
            RoleSpec(role_id="CUSTOMER", role_name="Customer"),
            RoleSpec(role_id="ENGINEER", role_name="Site Engineer"),
            RoleSpec(role_id="ARCHITECT", role_name="Architect"),
            RoleSpec(role_id="MASON", role_name="Mason"),
            RoleSpec(role_id="INIHOME_OPS", role_name="INIHOME Operations"),
        ),
        task_roles=(
            TaskRoleSpec(**NR, task_id="C01.01", role_id="CUSTOMER"),
            TaskRoleSpec(**NR, task_id="C01.01", role_id="ENGINEER", is_primary=True),
            TaskRoleSpec(**NR, task_id="C01.03", role_id="ARCHITECT"),
            TaskRoleSpec(**NR, task_id="C07.07", role_id="MASON", is_primary=True),
            TaskRoleSpec(**NR, task_id="C07.08", role_id="MASON", is_primary=True),
            TaskRoleSpec(**NR, task_id="C07.08", role_id="ENGINEER"),
        ),
        task_checklist=(
            TaskChecklistSpec(
                **NR,
                task_id="C01.01",
                checklist_item_id="CK_PEGS",
                item_text="Fix boundary pegs",
                step_no=3,
            ),
            TaskChecklistSpec(
                **NR,
                task_id="C01.01",
                checklist_item_id="CK_FMB",
                item_text="Verify FMB sketch",
                step_no=1,
            ),
            TaskChecklistSpec(
                **NR,
                task_id="C01.01",
                checklist_item_id="CK_LEVEL",
                item_text="Record site levels",
                step_no=2,
                is_mandatory=False,
            ),
        ),
        task_documents=(
            TaskDocumentSpec(
                **NR,
                task_id="C01.03",
                document_id="DOC_SITE_PLAN",
                document_name="Site plan",
                document_type="DRAWING",
                doc_seq=2,
            ),
            TaskDocumentSpec(
                **NR,
                task_id="C01.03",
                document_id="DOC_PATTA",
                document_name="Patta",
                document_type="TITLE",
                doc_seq=1,
            ),
            TaskDocumentSpec(
                **NR,
                task_id="C01.03",
                document_id="DOC_EC",
                document_name="Encumbrance certificate",
                doc_seq=3,
                is_mandatory=False,
                description="Last 30 years",
            ),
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


def ts(
    task_id: str,
    status: TaskStatus = NS,
    reason: str | None = None,
    *,
    key: str | None = None,
    due: datetime | None = None,
    role: str | None = None,
    user: str | None = None,
    instance_id: str = INST,
    **kw: Any,
) -> TaskInstanceState:
    """Task state; NOT_STARTED defaults to READY."""
    if status is NS and reason is None:
        reason = "READY"
    suffix = f":{key}" if key else ""
    return TaskInstanceState(
        **NR,
        task_instance_id=f"{instance_id}:{task_id}{suffix}",
        instance_id=instance_id,
        task_id=task_id,
        status=status,
        status_reason=reason,
        instance_key=key,
        due_at=due,
        assigned_role_id=role,
        assigned_user_id=user,
        **kw,
    )


def instance(status: InstanceStatus = InstanceStatus.ACTIVE, **kw: Any) -> WorkflowInstanceState:
    return WorkflowInstanceState(
        **NR,
        instance_id=INST,
        customer_id="CUST_CHN_042",
        current_status=status,
        created_at=T0,
        updated_at=T0,
        **kw,
    )


def todo(
    states: list[TaskInstanceState],
    *,
    now: datetime = T0,
    inst: WorkflowInstanceState | None = None,
    definition: WorkflowDefinition = DEF,
    **kw: Any,
) -> TodoList:
    return project_todo_list(definition, inst or instance(), states, FixedClock(now), **kw)


def all_items(tl: TodoList) -> list[TodoItem]:
    return [i for g in G for i in tl.items(g)]


def ids(items: tuple[TodoItem, ...] | list[TodoItem]) -> list[str]:
    return [i.task_id if i.instance_key is None else f"{i.task_id}:{i.instance_key}" for i in items]


def card(tl: TodoList, task_id: str, key: str | None = None) -> TodoItem:
    return next(i for i in all_items(tl) if i.task_id == task_id and i.instance_key == key)


def bucket_of(tl: TodoList, task_id: str, key: str | None = None) -> TodoGroup:
    return card(tl, task_id, key).group


def mid_case() -> list[TaskInstanceState]:
    """A realistic mid-construction snapshot with every bucket populated."""
    return [
        ts("C01.01", DONE, "COMPLETED"),
        ts("C01.02", WV, "SKIPPED_WITH_WAIVER"),
        ts("C01.03", PA, "AWAITING_APPROVAL"),
        ts("C01.04", NA, "DORMANT"),
        ts("C01.05", NS, "READY"),
        ts("C01.06", NS, "LOCKED"),
        ts("C01.07", NA, "APPLICABILITY_RULE"),
        ts("C07.07", NS, "LOCKED", key="floor_1"),
        ts("C07.08", NS, "LOCKED", key="floor_1"),
        ts("C07.07", NS, "LOCKED", key="floor_2"),
        ts("C07.08", NS, "LOCKED", key="floor_2"),
        ts("C09.01", NS, "LOCKED"),
        ts("C09.02", NS, "LOCKED"),
    ]


# ======================================================================================
# 1. Bucket classification
# ======================================================================================


class TestBuckets:
    @pytest.mark.parametrize(
        ("status", "reason", "group"),
        [
            (NS, "READY", G.ACTIONABLE_NOW),
            (NS, "LOCKED", G.UPCOMING_LOCKED),
            (NS, None, G.UPCOMING_LOCKED),  # unknown readiness is never shown as actionable
            (NS, "REOPENED", G.UPCOMING_LOCKED),
            (IP, "STARTED", G.IN_PROGRESS),
            (PA, "AWAITING_APPROVAL", G.IN_PROGRESS),
            (BL, "BLOCKED:STEEL_SHORTAGE", G.BLOCKED_OR_REMEDIATING),
            (RM, "EXCEPTION:PLAN_REJECTED", G.BLOCKED_OR_REMEDIATING),
            (DONE, "COMPLETED", G.COMPLETED_OR_CLOSED),
            (WV, "WAIVED", G.COMPLETED_OR_CLOSED),
            (NA, "DORMANT", G.COMPLETED_OR_CLOSED),
        ],
    )
    def test_classify_task(self, status: TaskStatus, reason: str | None, group: TodoGroup) -> None:
        state = TaskInstanceState(
            **NR,
            task_instance_id="X",
            instance_id=INST,
            task_id="C01.01",
            status=status,
            status_reason=reason,
        )
        assert classify_task(state) is group

    def test_every_status_has_a_bucket(self) -> None:
        for status in TaskStatus:
            state = TaskInstanceState(
                **NR, task_instance_id="X", instance_id=INST, task_id="C01.01", status=status
            )
            assert classify_task(state) in set(G)

    def test_mid_case_routing(self) -> None:
        tl = todo(mid_case())
        assert ids(tl.actionable_now) == ["C01.05"]
        assert ids(tl.in_progress) == ["C01.03"]
        assert ids(tl.blocked_or_remediating) == []
        assert ids(tl.upcoming_locked) == [
            "C01.06",
            "C07.07:floor_1",
            "C07.07:floor_2",
            "C07.08:floor_1",
            "C07.08:floor_2",
            "C09.01",
            "C09.02",
        ]
        assert ids(tl.completed_or_closed) == ["C01.01", "C01.02"]

    def test_in_progress_bucket_holds_both_active_statuses(self) -> None:
        tl = todo([ts("C01.01", IP, "STARTED"), ts("C01.03", PA, "AWAITING_APPROVAL")])
        assert [(i.task_id, i.status) for i in tl.in_progress] == [("C01.01", IP), ("C01.03", PA)]

    def test_blocked_bucket_holds_blocked_and_remediating(self) -> None:
        tl = todo(
            [
                ts("C01.03", RM, "EXCEPTION:PLAN_REJECTED"),
                ts("C07.08", BL, "BLOCKED:STEEL_SHORTAGE", key="floor_1"),
            ]
        )
        assert [(i.task_id, i.status) for i in tl.blocked_or_remediating] == [
            ("C01.03", RM),
            ("C07.08", BL),
        ]
        assert tl.blocked_or_remediating[1].status_reason == "BLOCKED:STEEL_SHORTAGE"

    def test_completed_bucket_holds_completed_and_waived(self) -> None:
        tl = todo([ts("C01.01", DONE, "COMPLETED"), ts("C01.02", WV, "SKIPPED_WITH_WAIVER")])
        assert [(i.task_id, i.status) for i in tl.completed_or_closed] == [
            ("C01.01", DONE),
            ("C01.02", WV),
        ]

    def test_not_applicable_hidden_by_default(self) -> None:
        tl = todo(mid_case())
        assert all(i.status is not NA for i in all_items(tl))
        assert len(all_items(tl)) == len(mid_case()) - 2

    def test_not_applicable_included_on_request(self) -> None:
        tl = todo(mid_case(), include_not_applicable=True)
        assert ids(tl.completed_or_closed) == ["C01.01", "C01.02", "C01.04", "C01.07"]
        dormant = card(tl, "C01.04")
        assert (dormant.status, dormant.status_reason, dormant.group) == (
            NA,
            "DORMANT",
            G.COMPLETED_OR_CLOSED,
        )
        assert dormant.allowed_actions == ()
        assert len(all_items(tl)) == len(mid_case())

    def test_cancelled_tasks_are_closed_and_always_shown(self) -> None:
        cx = TaskStatus.CANCELLED
        states = [
            ts("C01.01", DONE, "COMPLETED"),
            ts("C01.03", cx, "CASE_CANCELLED"),
            ts("C01.04", NA, "DORMANT"),
        ]
        tl = todo(states, inst=instance(InstanceStatus.CANCELLED))
        assert ids(tl.completed_or_closed) == ["C01.01", "C01.03"]
        cancelled = card(tl, "C01.03")
        assert (cancelled.group, cancelled.allowed_actions, cancelled.is_overdue) == (
            G.COMPLETED_OR_CLOSED,
            (),
            False,
        )
        assert classify_task(states[1]) is G.COMPLETED_OR_CLOSED

    def test_every_item_sits_in_its_own_bucket(self) -> None:
        tl = todo(mid_case(), include_not_applicable=True)
        for group in G:
            assert all(i.group is group for i in tl.items(group))

    def test_empty_case(self) -> None:
        tl = todo([])
        assert all_items(tl) == []
        assert (tl.instance_id, tl.generated_at) == (INST, T0)

    def test_generated_at_is_clock_now_in_utc(self) -> None:
        now = (T0 + timedelta(days=3)).astimezone(IST)
        tl = todo([], now=now)
        assert tl.generated_at == now and tl.generated_at.utcoffset() == timedelta(0)


# ======================================================================================
# 2. Card projection
# ======================================================================================


class TestCardFields:
    def test_core_fields_joined_from_specs(self) -> None:
        state = ts(
            "C07.08",
            BL,
            "BLOCKED:STEEL_SHORTAGE",
            key="floor_2",
            user="U_MASON_7",
            estimated_cost="450000.00",
            actual_spent="120000.50",
        )
        item = card(todo([state]), "C07.08", "floor_2")
        assert (item.task_instance_id, item.task_id, item.task_name, item.instance_key) == (
            "INST_1:C07.08:floor_2",
            "C07.08",
            "Concrete pour",
            "floor_2",
        )
        assert (item.phase_id, item.phase_name, item.phase_sequence_no, item.sequence_no) == (
            "P2",
            "Superstructure",
            2,
            2,
        )
        assert (item.status, item.status_reason) == (BL, "BLOCKED:STEEL_SHORTAGE")
        assert item.mandatory_status == "MANDATORY"
        assert item.assigned_user_id == "U_MASON_7"
        assert (item.estimated_cost, item.actual_spent) == (
            Decimal("450000.00"),
            Decimal("120000.50"),
        )

    def test_checklist_ordered_by_step_no(self) -> None:
        item = card(todo([ts("C01.01")]), "C01.01")
        assert [(c.step_no, c.checklist_item_id, c.item_text) for c in item.checklist_items] == [
            (1, "CK_FMB", "Verify FMB sketch"),
            (2, "CK_LEVEL", "Record site levels"),
            (3, "CK_PEGS", "Fix boundary pegs"),
        ]
        assert [c.is_mandatory for c in item.checklist_items] == [True, False, True]

    def test_checklist_accepts_legacy_sequence_no_column(self) -> None:
        legacy = TaskChecklistSpec(
            **NR, task_id="C01.02", checklist_item_id="CK_X", item_text="Bore 3 pits", sequence_no=4
        )
        d = build_definition(task_checklist=(*DEF.task_checklist, legacy))
        assert [
            c.step_no for c in card(todo([ts("C01.02")], definition=d), "C01.02").checklist_items
        ] == [4]

    def test_documents_ordered_by_doc_seq(self) -> None:
        item = card(todo([ts("C01.03")]), "C01.03")
        assert [(d.doc_seq, d.document_id) for d in item.required_documents] == [
            (1, "DOC_PATTA"),
            (2, "DOC_SITE_PLAN"),
            (3, "DOC_EC"),
        ]
        ec = item.required_documents[2]
        assert (ec.document_name, ec.is_mandatory, ec.description) == (
            "Encumbrance certificate",
            False,
            "Last 30 years",
        )
        assert item.required_documents[1].document_type == "DRAWING"

    def test_documents_with_equal_doc_seq_tie_break_on_id(self) -> None:
        extra = (
            TaskDocumentSpec(
                **NR, task_id="C01.05", document_id="DOC_B", document_name="B", doc_seq=1
            ),
            TaskDocumentSpec(
                **NR, task_id="C01.05", document_id="DOC_A", document_name="A", doc_seq=1
            ),
        )
        d = build_definition(task_documents=(*DEF.task_documents, *extra))
        assert [
            x.document_id
            for x in card(todo([ts("C01.05")], definition=d), "C01.05").required_documents
        ] == [
            "DOC_A",
            "DOC_B",
        ]

    def test_tasks_without_checklist_or_documents_get_empty_tuples(self) -> None:
        item = card(todo([ts("C01.02")]), "C01.02")
        assert (item.checklist_items, item.required_documents) == ((), ())

    @pytest.mark.parametrize(
        ("task_id", "expected"),
        [
            ("C01.03", True),  # TaskSpec.is_hard_stop + ABSOLUTE hard stop row
            ("C09.02", True),  # flag not set on the task, but it gates a hard stop
            ("C01.01", False),
            ("C07.07", False),
        ],
    )
    def test_is_hard_stop(self, task_id: str, expected: bool) -> None:
        key = "floor_1" if task_id.startswith("C07") else None
        assert card(todo([ts(task_id, key=key)]), task_id, key).is_hard_stop is expected

    def test_approval_required_flag(self) -> None:
        tl = todo([ts("C01.03"), ts("C01.02")])
        assert (card(tl, "C01.03").approval_required, card(tl, "C01.02").approval_required) == (
            True,
            False,
        )

    def test_assigned_role_prefers_instance_then_primary_then_first(self) -> None:
        tl = todo(
            [ts("C01.01"), ts("C01.03"), ts("C01.02"), ts("C07.07", key="floor_1", role="ENGINEER")]
        )
        assert card(tl, "C01.01").assigned_role_id == "ENGINEER"  # primary of CUSTOMER/ENGINEER
        assert card(tl, "C01.03").assigned_role_id == "ARCHITECT"  # only role, not primary
        assert card(tl, "C01.02").assigned_role_id is None  # no task_roles
        assert (
            card(tl, "C07.07", "floor_1").assigned_role_id == "ENGINEER"
        )  # instance assignment wins
        assert card(tl, "C01.01").role_ids == ("CUSTOMER", "ENGINEER")


class TestBlockingTaskIds:
    def test_locked_task_lists_unfinished_upstream(self) -> None:
        tl = todo([ts("C01.01", IP, "STARTED"), ts("C01.03", NS, "LOCKED")])
        assert card(tl, "C01.03").blocking_task_ids == ("C01.01",)

    def test_multiple_upstream_blockers(self) -> None:
        states = [
            ts("C01.02", NS, "READY"),
            ts("C01.06", PA, "AWAITING_APPROVAL"),
            ts("C07.07", NS, "LOCKED", key="floor_1"),
        ]
        assert set(card(todo(states), "C07.07", "floor_1").blocking_task_ids) == {
            "C01.06",
            "C01.02",
        }

    def test_satisfied_upstream_not_listed(self) -> None:
        states = [
            ts("C01.02", WV, "SKIPPED"),
            ts("C01.06", PA, "AWAITING_APPROVAL"),
            ts("C07.07", NS, "LOCKED", key="floor_1"),
        ]
        assert card(todo(states), "C07.07", "floor_1").blocking_task_ids == ("C01.06",)

    def test_upper_floor_waits_for_previous_floor(self) -> None:
        states = [
            ts("C01.02", DONE, "COMPLETED"),
            ts("C01.06", DONE, "COMPLETED"),
            ts("C07.07", DONE, "COMPLETED", key="floor_1"),
            ts("C07.08", IP, "STARTED", key="floor_1"),
            ts("C07.07", NS, "LOCKED", key="floor_2"),
            ts("C07.08", NS, "LOCKED", key="floor_2"),
        ]
        tl = todo(states)
        assert card(tl, "C07.07", "floor_2").blocking_task_ids == ("C07.08:floor_1",)
        assert set(card(tl, "C07.08", "floor_2").blocking_task_ids) == {"C07.07", "C07.08:floor_1"}

    @pytest.mark.parametrize("status", [IP, PA, BL, RM, DONE, WV])
    def test_only_locked_tasks_get_blockers(self, status: TaskStatus) -> None:
        # C01.03's upstream C01.01 is unfinished, but C01.03 is not in the locked bucket
        tl = todo([ts("C01.01", IP, "STARTED"), ts("C01.03", status, "X")])
        assert card(tl, "C01.03").blocking_task_ids == ()

    def test_ready_task_has_no_blockers(self) -> None:
        assert (
            card(todo([ts("C01.01", DONE, "COMPLETED"), ts("C01.03")]), "C01.03").blocking_task_ids
            == ()
        )

    def test_blockers_ignore_filters(self) -> None:
        """Blockers come from the whole case even when the upstream task is filtered out."""
        tl = todo(
            [
                ts("C01.06", IP, "STARTED"),
                ts("C01.02", NS),
                ts("C07.07", NS, "LOCKED", key="floor_1"),
            ],
            phase_id="P2",
        )
        assert ids(all_items(tl)) == ["C07.07:floor_1"]
        assert set(tl.upcoming_locked[0].blocking_task_ids) == {"C01.06", "C01.02"}


class TestOverdue:
    DUE = T0 + timedelta(days=5)

    @pytest.mark.parametrize(
        ("now", "overdue", "days"),
        [
            (T0, False, "5.00"),
            (DUE - timedelta(hours=6), False, "0.25"),
            (DUE, False, "0.00"),  # due *now* is not yet overdue (strict >)
            (DUE + timedelta(seconds=1), True, "0.00"),  # -0.0000116 rounds to -0.00 == 0
            (DUE + timedelta(hours=36), True, "-1.50"),
            (DUE + timedelta(days=10), True, "-10.00"),
        ],
    )
    def test_is_overdue_with_fixed_clock(self, now: datetime, overdue: bool, days: str) -> None:
        item = card(todo([ts("C01.01", IP, "STARTED", due=self.DUE)], now=now), "C01.01")
        assert item.is_overdue is overdue
        assert item.days_remaining == Decimal(days)
        assert item.due_at == self.DUE

    def test_advancing_clock_flips_overdue(self) -> None:
        clock = FixedClock(T0)
        states = [ts("C01.01", IP, "STARTED", due=self.DUE)]
        flags = []
        for _ in range(7):
            flags.append(
                project_todo_list(DEF, instance(), states, clock).in_progress[0].is_overdue
            )
            clock.advance(days=1)
        assert flags == [False, False, False, False, False, False, True]  # day 5 == due -> not yet

    @pytest.mark.parametrize("status", [IP, PA, BL, RM, NS])
    def test_non_terminal_statuses_can_be_overdue(self, status: TaskStatus) -> None:
        item = card(
            todo(
                [ts("C01.01", status, "X" if status is not NS else "READY", due=self.DUE)],
                now=self.DUE + timedelta(days=1),
            ),
            "C01.01",
        )
        assert item.is_overdue is True
        assert item.days_remaining == Decimal("-1.00")

    @pytest.mark.parametrize("status", [DONE, WV, NA])
    def test_terminal_tasks_never_overdue(self, status: TaskStatus) -> None:
        tl = todo(
            [ts("C01.01", status, "X", due=self.DUE)],
            now=self.DUE + timedelta(days=30),
            include_not_applicable=True,
        )
        item = card(tl, "C01.01")
        assert item.is_overdue is False and item.days_remaining is None

    def test_no_due_date_means_never_overdue(self) -> None:
        item = card(todo([ts("C01.01", IP, "STARTED")], now=T0 + timedelta(days=999)), "C01.01")
        assert item.is_overdue is False and item.days_remaining is None

    def test_due_date_in_other_timezone(self) -> None:
        item = card(
            todo(
                [ts("C01.01", IP, "STARTED", due=self.DUE.astimezone(IST))],
                now=self.DUE + timedelta(minutes=1),
            ),
            "C01.01",
        )
        assert item.is_overdue is True


# ======================================================================================
# 2b. Dynamic allowed actions
# ======================================================================================


class TestAllowedActions:
    @pytest.mark.parametrize(
        ("task_id", "status", "reason", "expected"),
        [
            # READY: START, + SKIP when skip_policy != NOT_ALLOWED
            ("C01.06", NS, "READY", [A.START]),  # approval, NOT_ALLOWED
            ("C01.05", NS, "READY", [A.START, A.SKIP]),  # approval, ALLOWED
            ("C01.07", NS, "READY", [A.START, A.SKIP, A.WAIVE]),  # approval, WITH_WAIVER
            (
                "C01.02",
                NS,
                "READY",
                [A.START, A.COMPLETE, A.SKIP],
            ),  # no approval: quick COMPLETE too
            (
                "C01.03",
                NS,
                "READY",
                [A.START, A.REPORT_ISSUE],
            ),  # ABSOLUTE stop: no skip; has exceptions
            ("C09.02", NS, "READY", [A.START, A.COMPLETE, A.WAIVE]),  # waivable hard stop
            # IN_PROGRESS: SUBMIT_FOR_APPROVAL when approval_required, else COMPLETE (+ FAIL)
            ("C01.06", IP, "STARTED", [A.SUBMIT_FOR_APPROVAL]),
            ("C01.03", IP, "STARTED", [A.SUBMIT_FOR_APPROVAL, A.FAIL]),
            ("C01.01", IP, "STARTED", [A.COMPLETE, A.FAIL]),
            ("C09.01", IP, "STARTED", [A.COMPLETE]),  # no exceptions defined -> no FAIL
            ("C01.02", IP, "STARTED", [A.COMPLETE, A.SKIP]),
            # PENDING_APPROVAL: COMPLETE (+ FAIL)
            ("C01.03", PA, "AWAITING_APPROVAL", [A.COMPLETE, A.FAIL]),
            ("C01.06", PA, "AWAITING_APPROVAL", [A.COMPLETE]),
            # BLOCKED / REMEDIATING: RESOLVE_EXCEPTION
            # handler C01.04 is not in the list given: fail closed, nothing offered
            ("C01.03", RM, "EXCEPTION:PLAN_REJECTED", []),
            ("C09.01", BL, "BLOCKED:RAIN", [A.RESOLVE_EXCEPTION]),
            (
                "C01.01",
                BL,
                "BLOCKED:SURVEYOR_DELAY",
                [A.RESOLVE_EXCEPTION],
            ),  # exceptions defined: still only resolve
            # closed
            ("C01.01", DONE, "COMPLETED", []),
            ("C01.02", WV, "SKIPPED_WITH_WAIVER", []),
            # locked: no START / SKIP / REPORT_ISSUE until READY (a waiver may be pre-approved)
            ("C01.06", NS, "LOCKED", []),
            ("C01.03", NS, "LOCKED", []),
            ("C01.05", NS, "LOCKED", []),
            ("C01.07", NS, "LOCKED", [A.WAIVE]),
        ],
    )
    def test_actions_by_status_and_spec(
        self, task_id: str, status: TaskStatus, reason: str, expected: list[TaskAction]
    ) -> None:
        item = card(todo([ts(task_id, status, reason)]), task_id)
        assert list(item.allowed_actions) == expected

    def test_actions_are_plain_string_tokens(self) -> None:
        item = card(todo([ts("C01.05")]), "C01.05")
        assert list(item.allowed_actions) == ["START", "SKIP"]
        assert item.model_dump(mode="json")["allowed_actions"] == ["START", "SKIP"]

    def test_floor_instance_actions(self) -> None:
        item = card(todo([ts("C07.08", IP, "STARTED", key="floor_3")]), "C07.08", "floor_3")
        assert list(item.allowed_actions) == [A.COMPLETE, A.FAIL]

    @pytest.mark.parametrize(
        "case_status", [InstanceStatus.CANCELLED, InstanceStatus.COMPLETED, InstanceStatus.ON_HOLD]
    )
    def test_inactive_case_offers_no_actions_but_still_lists_tasks(
        self, case_status: InstanceStatus
    ) -> None:
        tl = todo(mid_case(), inst=instance(case_status))
        assert all(i.allowed_actions == () for i in all_items(tl))
        assert ids(tl.actionable_now) == ["C01.05"] and ids(tl.in_progress) == ["C01.03"]

    def test_variant_skip_override_respected(self) -> None:
        from workflow_engine.core.contracts import TaskVariantSpec, VariantSpec

        d = build_definition(
            variants=(VariantSpec(**NR, variant_code="V_FAST", variant_name="Fast track"),),
            task_variants=(
                TaskVariantSpec(
                    **NR, variant_code="V_FAST", task_id="C01.06", skip_policy="ALLOWED"
                ),
            ),
        )
        tl = todo([ts("C01.06")], definition=d, inst=instance(variant_code="V_FAST"))
        assert list(card(tl, "C01.06").allowed_actions) == [A.START, A.SKIP]


# ======================================================================================
# 3. Filtering & ordering
# ======================================================================================


class TestFilters:
    def test_role_filter_matches_assigned_or_task_roles(self) -> None:
        states = [
            ts("C01.01", IP, "STARTED"),  # roles CUSTOMER + ENGINEER
            ts("C01.03", PA, "AWAITING_APPROVAL"),  # ARCHITECT
            ts("C01.05"),  # no roles
            ts("C07.07", NS, "LOCKED", key="floor_1"),  # MASON
            ts("C07.08", NS, "LOCKED", key="floor_1"),  # MASON (primary) + ENGINEER
            ts("C09.01", NS, "LOCKED", role="ENGINEER"),  # assigned on the instance only
        ]
        all_ids = lambda **kw: ids(all_items(todo(states, **kw)))  # noqa: E731
        assert all_ids(role_id="ENGINEER") == ["C01.01", "C07.08:floor_1", "C09.01"]
        assert all_ids(role_id="CUSTOMER") == ["C01.01"]
        assert all_ids(role_id="MASON") == ["C07.07:floor_1", "C07.08:floor_1"]
        assert all_ids(role_id="ARCHITECT") == ["C01.03"]
        assert all_ids(role_id="NOBODY") == []
        assert len(all_ids()) == len(states)

    def test_phase_filter(self) -> None:
        tl = todo(mid_case(), phase_id="P2")
        assert {i.phase_id for i in all_items(tl)} == {"P2"}
        assert ids(tl.upcoming_locked) == [
            "C07.07:floor_1",
            "C07.07:floor_2",
            "C07.08:floor_1",
            "C07.08:floor_2",
        ]
        assert ids(all_items(todo(mid_case(), phase_id="P1"))) == [
            "C01.05",
            "C01.03",
            "C01.06",
            "C01.01",
            "C01.02",
        ]

    def test_phase_filter_with_no_tasks(self) -> None:
        assert all_items(todo([ts("C01.01")], phase_id="P3")) == []

    def test_unknown_phase_filter_rejected(self) -> None:
        with pytest.raises(WorkflowDefinitionError):
            todo(mid_case(), phase_id="P9")

    def test_filters_combine(self) -> None:
        tl = todo(mid_case(), role_id="MASON", phase_id="P2")
        assert ids(all_items(tl)) == [
            "C07.07:floor_1",
            "C07.07:floor_2",
            "C07.08:floor_1",
            "C07.08:floor_2",
        ]
        assert all_items(todo(mid_case(), role_id="MASON", phase_id="P1")) == []

    def test_role_and_na_filters_combine(self) -> None:
        tl = todo(mid_case(), role_id="ARCHITECT", include_not_applicable=True)
        assert ids(all_items(tl)) == ["C01.03"]


class TestOrdering:
    def test_sorted_by_phase_seq_then_task_seq(self) -> None:
        # definition lists phases P2, P3, P1 and tasks shuffled; all READY -> one bucket
        states = [ts(t.task_id, key="floor_1" if t.repeat_scope else None) for t in DEF.tasks]
        tl = todo(states)
        assert ids(tl.actionable_now) == [
            "C01.01",
            "C01.02",
            "C01.03",
            "C01.04",
            "C01.05",
            "C01.06",
            "C01.07",
            "C07.07:floor_1",
            "C07.08:floor_1",
            "C09.01",
            "C09.02",
        ]
        keys = [
            (i.phase_sequence_no, i.sequence_no, i.instance_key or "") for i in tl.actionable_now
        ]
        assert keys == sorted(keys)

    def test_input_order_irrelevant(self) -> None:
        states = mid_case()
        expected = todo(states)
        rng = random.Random(42)
        for _ in range(5):
            shuffled = states[:]
            rng.shuffle(shuffled)
            assert todo(shuffled) == expected

    def test_floors_sorted_within_task(self) -> None:
        states = [ts("C07.07", IP, "STARTED", key=f"floor_{n}") for n in (3, 1, 2)]
        assert ids(todo(states).in_progress) == [
            "C07.07:floor_1",
            "C07.07:floor_2",
            "C07.07:floor_3",
        ]

    def test_floors_sorted_naturally(self) -> None:
        """floor_10 after floor_9 (a plain string sort would put it after floor_1)."""
        states = [ts("C07.07", IP, "STARTED", key=f"floor_{n}") for n in (10, 2, 1, 9, 11)]
        assert ids(todo(states).in_progress) == [f"C07.07:floor_{n}" for n in (1, 2, 9, 10, 11)]

    def test_single_task_before_its_repeated_siblings(self) -> None:
        states = [ts("C07.07", IP, "STARTED", key="floor_1"), ts("C07.07", IP, "STARTED")]
        assert ids(todo(states).in_progress) == ["C07.07", "C07.07:floor_1"]

    def test_each_bucket_independently_ordered(self) -> None:
        tl = todo(mid_case(), include_not_applicable=True)
        for group in G:
            keys = [(i.phase_sequence_no, i.sequence_no, i.task_id) for i in tl.items(group)]
            assert keys == sorted(keys), group


# ======================================================================================
# Input validation & purity
# ======================================================================================


class TestValidation:
    def test_definition_mismatch(self) -> None:
        with pytest.raises(WorkflowDefinitionError, match="does not match"):
            todo([], inst=instance().model_copy(update={"workflow_version": "2"}))

    def test_task_from_other_instance(self) -> None:
        with pytest.raises(WorkflowEngineError) as exc:
            todo([ts("C01.01", instance_id="INST_2")])
        assert exc.value.code == "INSTANCE_MISMATCH"

    def test_unknown_task(self) -> None:
        with pytest.raises(TaskNotFoundError):
            todo([ts("C01.01").model_copy(update={"task_id": "C99.99"})])

    def test_duplicate_instance(self) -> None:
        with pytest.raises(WorkflowEngineError) as exc:
            todo([ts("C07.07", key="floor_1"), ts("C07.07", IP, "STARTED", key="floor_1")])
        assert exc.value.code == "DUPLICATE_TASK_INSTANCE"

    def test_accepts_any_iterable(self) -> None:
        assert todo(iter(mid_case())) == todo(mid_case())  # type: ignore[arg-type]

    def test_inputs_untouched_and_deterministic(self) -> None:
        states = mid_case()
        snapshot = [s.model_dump() for s in states]
        assert todo(states) == todo(states)
        assert [s.model_dump() for s in states] == snapshot

    def test_project_todo_item_directly(self) -> None:
        states = mid_case()
        item = project_todo_item(DEF, instance(), states, states[5], T0)  # C01.06 locked
        assert (item.group, item.blocking_task_ids) == (G.UPCOMING_LOCKED, ("C01.03",))

    def test_project_todo_item_rejects_naive_now(self) -> None:
        with pytest.raises(ValueError):
            project_todo_item(DEF, instance(), mid_case(), mid_case()[0], datetime(2026, 1, 5))

    def test_json_round_trip(self) -> None:
        tl = todo(mid_case(), now=T0 + timedelta(days=2), include_not_applicable=True)
        assert TodoList.model_validate_json(tl.model_dump_json()) == tl


# ======================================================================================
# Integration with the real state machine
# ======================================================================================


class TestWithStateMachine:
    def _start(self, num_floors: int = 2):
        clock = FixedClock(T0)
        r = initialize_workflow(
            DEF,
            instance_id=INST,
            customer_id="CUST_CHN_042",
            context={"num_floors": num_floors},
            clock=clock,
        )
        return clock, r

    def _act(self, clock: FixedClock, r, action: str, task_id: str, key: str | None = None):
        clock.advance(hours=1)
        return apply_action(
            DEF,
            r.instance_state,
            r.task_states,
            ActionRequest(action=action, task_id=task_id, instance_key=key),
            clock,
        )

    def test_fresh_case(self) -> None:
        clock, r = self._start()
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert ids(tl.actionable_now) == ["C01.01", "C01.02", "C01.05", "C01.07"]
        assert ids(tl.upcoming_locked) == [
            "C01.03",
            "C01.06",
            "C07.07:floor_1",
            "C07.07:floor_2",
            "C07.08:floor_1",
            "C07.08:floor_2",
            "C09.01",
            "C09.02",
        ]
        assert tl.in_progress == tl.blocked_or_remediating == tl.completed_or_closed == ()
        # the dormant remediation handler only shows when asked
        na = project_todo_list(
            DEF, r.instance_state, r.task_states, clock, include_not_applicable=True
        )
        assert ids(na.completed_or_closed) == ["C01.04"]

    def test_cancelled_case_moves_open_work_to_closed(self) -> None:
        clock, r = self._start()
        r = self._act(clock, r, "COMPLETE", "C01.01")
        clock.advance(hours=1)
        r = apply_action(
            DEF, r.instance_state, r.task_states, ActionRequest(action="CANCEL"), clock
        )
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert tl.actionable_now == tl.upcoming_locked == tl.in_progress == ()
        assert {i.status for i in tl.completed_or_closed} == {DONE, TaskStatus.CANCELLED}

    def test_locked_items_always_have_blockers_and_ready_items_none(self) -> None:
        clock, r = self._start(num_floors=3)
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert all(i.blocking_task_ids for i in tl.upcoming_locked)
        assert all(not i.blocking_task_ids for i in tl.actionable_now)

    def test_offered_start_is_accepted_by_engine(self) -> None:
        clock, r = self._start()
        for item in project_todo_list(DEF, r.instance_state, r.task_states, clock).actionable_now:
            assert A.START in item.allowed_actions
            nxt = self._act(clock, r, "START", item.task_id, item.instance_key)
            assert nxt.task(item.task_id).status is IP

    def test_cards_follow_the_case(self) -> None:
        clock, r = self._start()
        r = self._act(clock, r, "START", "C01.01")
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert bucket_of(tl, "C01.01") is G.IN_PROGRESS
        assert card(tl, "C01.03").blocking_task_ids == ("C01.01",)

        r = self._act(clock, r, "COMPLETE", "C01.01")
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert bucket_of(tl, "C01.01") is G.COMPLETED_OR_CLOSED
        assert bucket_of(tl, "C01.03") is G.ACTIONABLE_NOW
        assert list(card(tl, "C01.03").allowed_actions) == [A.START, A.REPORT_ISSUE]
        assert [d.document_id for d in card(tl, "C01.03").required_documents] == [
            "DOC_PATTA",
            "DOC_SITE_PLAN",
            "DOC_EC",
        ]

        r = self._act(clock, r, "START", "C01.03")
        r = self._act(clock, r, "SUBMIT_FOR_APPROVAL", "C01.03")
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert (card(tl, "C01.03").status, card(tl, "C01.03").group) == (PA, G.IN_PROGRESS)
        assert card(tl, "C01.06").blocking_task_ids == ("C01.03",)

    def test_remediation_loop_buckets(self) -> None:
        clock, r = self._start()
        r = self._act(clock, r, "COMPLETE", "C01.01")
        r = self._act(clock, r, "START", "C01.03")
        clock.advance(hours=1)
        r = apply_action(
            DEF,
            r.instance_state,
            r.task_states,
            ActionRequest(action="FAIL", task_id="C01.03", outcome_code="PLAN_REJECTED"),
            clock,
        )
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        plan = card(tl, "C01.03")
        assert (plan.group, plan.status) == (G.BLOCKED_OR_REMEDIATING, RM)
        assert list(plan.allowed_actions) == []  # handler C01.04 not finished yet
        assert bucket_of(tl, "C01.04") is G.ACTIONABLE_NOW  # handler woke up

    def test_cancelled_case(self) -> None:
        clock, r = self._start()
        clock.advance(hours=1)
        r = apply_action(
            DEF, r.instance_state, r.task_states, ActionRequest(action="CANCEL"), clock
        )
        tl = project_todo_list(DEF, r.instance_state, r.task_states, clock)
        assert all(i.allowed_actions == () for i in all_items(tl))
