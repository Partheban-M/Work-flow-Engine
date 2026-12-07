"""Role check for task actions, done in the API layer before the core engine is called.

The core engine records ``actor_role_id`` but does not check it. Authorization is kept out
of the core on purpose: the engine stays independent of who is logged in. This module
compares the acting role with the workbook's ``task_roles`` sheet:

* START / SUBMIT_FOR_APPROVAL / FAIL / REPORT_ISSUE / SKIP / COMPLETE (normal work):
  a RESPONSIBLE or SUPPORTING role of the task;
* COMPLETE on a PENDING_APPROVAL task (the approval itself): an APPROVER role of the task,
  or a RESPONSIBLE role when the task lists no approver;
* RESOLVE_EXCEPTION: any role listed for the task;
* WAIVE: any role listed for the task or in its ``hard_stop_waiver_roles``;
* CANCEL (the whole case): any role of the workflow.

A role that the workflow does not know is always rejected. A task with no ``task_roles``
rows accepts any role of the workflow. Who may claim a role is not checked here: there is
no login yet, so ``actor_role_id`` is whatever the caller sends.
"""

from __future__ import annotations

from collections.abc import Sequence

from workflow_engine.core import (
    ActionRequest,
    TaskAction,
    TaskInstanceState,
    TaskStatus,
    WorkflowDefinition,
)

RESPONSIBLE = "RESPONSIBLE"
SUPPORTING = "SUPPORTING"
APPROVER = "APPROVER"


class RoleNotPermittedError(PermissionError):
    code = "ROLE_NOT_PERMITTED"


def workflow_roles(definition: WorkflowDefinition) -> frozenset[str]:
    """Every role the workflow names (role map, task roles and waiver roles)."""
    return frozenset(
        [r.role_id for r in definition.workflow_role_map]
        + [r.role_id for r in definition.task_roles]
        + [w.role_id for w in definition.hard_stop_waiver_roles]
    )


def _roles_of(definition: WorkflowDefinition, task_id: str, *types: str) -> frozenset[str]:
    return frozenset(
        r.role_id
        for r in definition.roles_for(task_id)
        if (r.assignment_type or "").upper() in types
    )


def permitted_roles(
    definition: WorkflowDefinition,
    action: TaskAction,
    task_id: str,
    task_state: TaskInstanceState | None = None,
) -> frozenset[str]:
    """Roles allowed to take ``action`` on ``task_id`` (empty: any workflow role)."""
    listed = frozenset(r.role_id for r in definition.roles_for(task_id))
    if not listed:
        return frozenset()
    if action is TaskAction.RESOLVE_EXCEPTION:
        return listed
    if action is TaskAction.WAIVE:
        return listed | definition.waiver_roles_for(task_id)
    if (
        action is TaskAction.COMPLETE
        and task_state is not None
        and task_state.status is TaskStatus.PENDING_APPROVAL
    ):
        return _roles_of(definition, task_id, APPROVER) or _roles_of(
            definition, task_id, RESPONSIBLE
        )
    return _roles_of(definition, task_id, RESPONSIBLE, SUPPORTING)


def check_action_role(
    definition: WorkflowDefinition,
    request: ActionRequest,
    task_states: Sequence[TaskInstanceState],
) -> None:
    """Raise :class:`RoleNotPermittedError` if ``request.actor_role_id`` may not act.

    A request without ``actor_role_id`` is not checked here (see
    ``WorkflowService(require_actor_role=...)``).
    """
    role = request.actor_role_id
    if role is None:
        return
    if role not in workflow_roles(definition):
        raise RoleNotPermittedError(
            f"Role {role} is not a role of workflow {definition.workflow.workflow_id}"
        )
    if request.action is TaskAction.CANCEL or request.task_id is None:
        return  # no task: the core rejects a task action without task_id
    matches = [
        t
        for t in task_states
        if t.task_id == request.task_id
        and (request.instance_key is None or t.instance_key == request.instance_key)
    ]
    state = matches[0] if len(matches) == 1 else None
    allowed = permitted_roles(definition, request.action, request.task_id, state)
    if allowed and role not in allowed:
        raise RoleNotPermittedError(
            f"Role {role} may not {request.action.value} task {request.task_id}; "
            f"allowed: {', '.join(sorted(allowed))}"
        )
