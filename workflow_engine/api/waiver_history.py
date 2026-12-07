"""Recorded waiver approvals: history and rules for a future authenticated waiver flow.

NOT REACHABLE OVER HTTP. ``api/app.py`` does not import this module and no endpoint calls
it. The service has no login, so it cannot know who approves a waiver; until it can, the
API refuses every waiver (client-sent ``waiver_approvals``, ``actor_role_id``) and a WAIVE
without approvals is refused by the core.

What is kept from Developer 2's commit 0ce4de4 is the idea of an approval history (table
``waiver_approvals``: who, which role, when, note). What is different:

* Recording needs a :class:`VerifiedIdentity`, which only an authentication layer may
  build. A role or user id taken from a request body is not one.
* An approval is a record, not a standing permission. It counts only while it is
  ``ACTIVE``, was given for the task's current ``version_no`` (a reopened or retried task
  has a new one) and under the waiver requirement the workbook has now. Otherwise it is
  closed as ``INVALIDATED``. A waiver that is carried out closes its approvals as
  ``CONSUMED``. Rows are never deleted.
* A task that is locked or waits for its trigger can be neither approved nor waived.
* "Is the waiver approved" is asked of the core
  (:meth:`WorkflowDefinition.waiver_roles_missing`) and enforced again by the core when
  the WAIVE is applied. There is no second rule here.
"""

from __future__ import annotations

from dataclasses import dataclass

from workflow_engine.core import (
    AWAITING_TRIGGER,
    READY,
    ActionRequest,
    InstanceStatus,
    TaskAction,
    TaskInstanceState,
    TaskNotFoundError,
    TaskStatus,
    TransitionResult,
    WorkflowDefinition,
    WorkflowInstanceState,
    apply_action,
)
from workflow_engine.db import WaiverApprovalRecord

from .service import WorkflowService

ACTIVE = "ACTIVE"
CONSUMED = "CONSUMED"
INVALIDATED = "INVALIDATED"


@dataclass(frozen=True)
class VerifiedIdentity:
    """A caller whose identity and roles were established by an authentication layer.

    Nothing in this code base creates one from an HTTP request. ``verified_by`` names the
    mechanism that vouches for it (for example the name of a login provider).
    """

    user_id: str
    role_ids: frozenset[str]
    verified_by: str


class IdentityNotVerifiedError(PermissionError):
    code = "IDENTITY_NOT_VERIFIED"


class InvalidWaiverApproverError(PermissionError):
    """The role may not approve a waiver of this task, or the caller does not hold it."""

    code = "INVALID_WAIVER_APPROVER"


class WaiverNotAvailableError(RuntimeError):
    """The task cannot be approved for waiver or waived in its present state."""

    code = "WAIVER_NOT_AVAILABLE"


class WaiverApprovalsIncompleteError(RuntimeError):
    """Not every approval the waiver needs is on record (and still valid)."""

    code = "WAIVER_APPROVALS_INCOMPLETE"


def _require_identity(identity: object) -> VerifiedIdentity:
    if (
        not isinstance(identity, VerifiedIdentity)
        or not identity.user_id.strip()
        or not identity.verified_by.strip()
    ):
        raise IdentityNotVerifiedError(
            "A waiver approval needs an authenticated identity; a role or user id sent by "
            "the client is not one"
        )
    return identity


class WaiverHistory:
    """Record, check and use waiver approvals for the cases of one :class:`WorkflowService`."""

    def __init__(self, service: WorkflowService) -> None:
        self._service = service
        self._repo = service.repo

    # ------------------------------------------------------------------ helpers
    def _target(
        self, instance_id: str, task_id: str, instance_key: str | None
    ) -> tuple[
        WorkflowInstanceState,
        WorkflowDefinition,
        tuple[TaskInstanceState, ...],
        int,
        TaskInstanceState,
    ]:
        inst, tasks, row_version = self._repo.load(instance_id)
        definition = self._service._definition_for(inst)
        definition.get_task(task_id)  # TaskNotFoundError if unknown
        matches = [
            t
            for t in tasks
            if t.task_id == task_id and (instance_key is None or t.instance_key == instance_key)
        ]
        if len(matches) != 1:
            raise TaskNotFoundError(
                task_id, f"Task instance not found: {task_id!r} / {instance_key!r}"
            )
        return inst, definition, tasks, row_version, matches[0]

    @staticmethod
    def _require_open(inst: WorkflowInstanceState, state: TaskInstanceState) -> None:
        """Only a task that can be worked on now can be approved for waiver or waived."""
        if inst.current_status is not InstanceStatus.ACTIVE:
            raise WaiverNotAvailableError(
                f"Case {inst.instance_id} is {inst.current_status.value}: nothing can be waived"
            )
        if state.status is TaskStatus.NOT_STARTED and state.status_reason != READY:
            why = (
                "waits for its starting event"
                if state.status_reason == AWAITING_TRIGGER
                else "is locked: earlier tasks are not finished"
            )
            raise WaiverNotAvailableError(f"Task {state.task_id} {why}; it cannot be waived yet")
        if state.status not in (
            TaskStatus.NOT_STARTED,
            TaskStatus.IN_PROGRESS,
            TaskStatus.BLOCKED,
        ):
            raise WaiverNotAvailableError(
                f"Task {state.task_id} is {state.status.value}: it cannot be waived"
            )

    def _valid(
        self, definition: WorkflowDefinition, state: TaskInstanceState
    ) -> list[WaiverApprovalRecord]:
        """ACTIVE approvals that still match the task; the others are closed as INVALIDATED."""
        requirement = definition.waiver_requirement(state.task_id)
        rows = self._repo.waiver_approvals(
            state.instance_id, state.task_id, state.instance_key, status=ACTIVE
        )
        valid: list[WaiverApprovalRecord] = []
        stale: dict[str, list[int]] = {}
        for row in rows:
            if row.task_version_no != state.version_no:
                stale.setdefault("TASK_REOPENED_OR_RETRIED", []).append(row.waiver_approval_id)
            elif row.requirement != requirement:
                stale.setdefault("REQUIREMENT_CHANGED", []).append(row.waiver_approval_id)
            else:
                valid.append(row)
        for reason, ids in stale.items():
            self._repo.close_waiver_approvals(
                ids, status=INVALIDATED, reason=reason, closed_at=self._service.clock.now()
            )
        return valid

    # ------------------------------------------------------------------ operations
    def record_approval(
        self,
        instance_id: str,
        *,
        task_id: str,
        role_id: str,
        identity: VerifiedIdentity,
        instance_key: str | None = None,
        note: str | None = None,
    ) -> WaiverApprovalRecord:
        """Record that ``identity``, acting as ``role_id``, approves waiving a task instance.

        Refused unless the identity is verified and holds the role, the role is one of the
        task's waiver roles, and the task can be worked on now.
        """
        who = _require_identity(identity)
        inst, definition, _tasks, _version, state = self._target(instance_id, task_id, instance_key)
        self._require_open(inst, state)
        allowed = definition.waiver_roles_for(task_id)
        if role_id not in allowed:
            raise InvalidWaiverApproverError(
                f"Role {role_id} may not approve a waiver of {task_id}"
                + (f"; waiver roles: {', '.join(sorted(allowed))}" if allowed else "")
            )
        if role_id not in who.role_ids:
            raise InvalidWaiverApproverError(f"{who.user_id} does not hold role {role_id}")
        self._valid(definition, state)  # close approvals the task has outgrown first
        return self._repo.add_waiver_approval(
            instance_id=instance_id,
            task_id=task_id,
            instance_key=state.instance_key,
            role_id=role_id,
            approved_by_user_id=who.user_id,
            approved_at=self._service.clock.now(),
            task_version_no=state.version_no,
            requirement=definition.waiver_requirement(task_id),
            note=note,
        )

    def valid_approvals(
        self, instance_id: str, task_id: str, instance_key: str | None = None
    ) -> list[WaiverApprovalRecord]:
        """The approvals that count for the task as it stands now."""
        _inst, definition, _tasks, _version, state = self._target(
            instance_id, task_id, instance_key
        )
        return self._valid(definition, state)

    def history(self, instance_id: str) -> list[WaiverApprovalRecord]:
        """Every approval ever recorded on the case, whatever became of it."""
        return self._repo.waiver_approvals(instance_id)

    def waive(
        self,
        instance_id: str,
        *,
        task_id: str,
        identity: VerifiedIdentity,
        instance_key: str | None = None,
        note: str | None = None,
    ) -> TransitionResult:
        """Waive a task instance with the approvals on record, and use them up."""
        who = _require_identity(identity)
        inst, definition, tasks, row_version, state = self._target(
            instance_id, task_id, instance_key
        )
        self._require_open(inst, state)
        approvals = self._valid(definition, state)
        roles = {a.role_id for a in approvals}
        missing = definition.waiver_roles_missing(task_id, roles)
        if missing:
            raise WaiverApprovalsIncompleteError(
                f"Waiver of {task_id} still needs approval from: {', '.join(sorted(missing))}"
            )
        request = ActionRequest(
            action=TaskAction.WAIVE,
            task_id=task_id,
            instance_key=state.instance_key,
            waiver_approvals=tuple(sorted(roles)),
            actor_user_id=who.user_id,
            note=note,
        )
        result = apply_action(definition, inst, tasks, request, self._service.clock)
        self._repo.save_transition(result, expected_row_version=row_version)
        self._repo.close_waiver_approvals(
            [a.waiver_approval_id for a in approvals],
            status=CONSUMED,
            reason="WAIVED",
            closed_at=self._service.clock.now(),
        )
        return result
