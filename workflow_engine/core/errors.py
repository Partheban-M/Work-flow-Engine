"""Domain exceptions for the INIHOME Workflow Engine core.

Every error raised by ``workflow_engine.core`` derives from :class:`WorkflowEngineError`,
so callers (DB / API layers) can catch a single base type and map it to a response using
the stable machine-readable :attr:`WorkflowEngineError.code` and structured
:attr:`WorkflowEngineError.details`.

This module is stdlib-only and must not import from other ``core`` modules (it sits at the
bottom of the dependency graph). Task statuses and action tokens are therefore accepted as
plain ``str`` values (``StrEnum`` members from ``contracts`` are ``str`` subclasses).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

__all__ = [
    "WorkflowEngineError",
    "WorkflowDefinitionError",
    "CyclicDependencyError",
    "RuleSyntaxError",
    "VariableValidationError",
    "InvalidTransitionError",
    "SkipNotAllowedError",
    "HardStopViolationError",
    "TaskNotFoundError",
    "ExceptionDefinitionNotFoundError",
]


class WorkflowEngineError(Exception):
    """Base class for all workflow engine errors.

    Attributes:
        message: Human-readable description.
        code: Stable machine-readable error code (defaults to the class's ``default_code``).
        details: Structured, JSON-serialisable context for logging and API responses.
    """

    default_code: ClassVar[str] = "WORKFLOW_ENGINE_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message: str = message
        self.code: str = code or self.default_code
        self.details: dict[str, Any] = dict(details) if details else {}

    def to_dict(self) -> dict[str, Any]:
        """Serialise to a plain dict suitable for an API error body or audit log."""
        return {"code": self.code, "message": self.message, "details": dict(self.details)}

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(message={self.message!r}, "
            f"code={self.code!r}, details={self.details!r})"
        )


def _merge(base: Mapping[str, Any], extra: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge caller-supplied details over the structured fields (caller wins)."""
    merged = {k: v for k, v in base.items() if v is not None}
    if extra:
        merged.update(extra)
    return merged


# --------------------------------------------------------------------------------------
# Definition / dataset errors
# --------------------------------------------------------------------------------------


class WorkflowDefinitionError(WorkflowEngineError):
    """The workflow definition (dataset) is invalid.

    Examples: missing required sheet/column, duplicate task IDs, a dependency or rule that
    references an unknown task, an unknown status / transition token.
    """

    default_code = "WORKFLOW_DEFINITION_INVALID"

    def __init__(
        self,
        message: str,
        *,
        sheet: str | None = None,
        row_ref: str | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.sheet = sheet
        self.row_ref = row_ref
        super().__init__(
            message,
            code=code,
            details=_merge({"sheet": sheet, "row_ref": row_ref}, details),
        )


class CyclicDependencyError(WorkflowDefinitionError):
    """A cycle was detected in the task dependency graph.

    ``cycle_path`` lists the task IDs along the cycle, with the first ID repeated at the
    end (e.g. ``["T1", "T2", "T3", "T1"]``).
    """

    default_code = "CYCLIC_DEPENDENCY"

    def __init__(
        self,
        cycle_path: Sequence[str],
        message: str | None = None,
        *,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.cycle_path: list[str] = list(cycle_path)
        super().__init__(
            message or f"Cyclic dependency detected: {' -> '.join(self.cycle_path)}",
            sheet="dependencies",
            code=code,
            details=_merge({"cycle_path": self.cycle_path}, details),
        )


# --------------------------------------------------------------------------------------
# Rule / variable errors
# --------------------------------------------------------------------------------------


class RuleSyntaxError(WorkflowEngineError):
    """A ``decision_rules`` expression is malformed or uses a disallowed construct."""

    default_code = "RULE_SYNTAX_ERROR"

    def __init__(
        self,
        message: str,
        *,
        expression: str | None = None,
        rule_id: str | None = None,
        node_type: str | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.expression = expression
        self.rule_id = rule_id
        self.node_type = node_type
        super().__init__(
            message,
            code=code,
            details=_merge(
                {"expression": expression, "rule_id": rule_id, "node_type": node_type},
                details,
            ),
        )


class VariableValidationError(WorkflowEngineError):
    """A runtime context variable is missing, of the wrong type, or not an allowed value."""

    default_code = "VARIABLE_VALIDATION_ERROR"

    def __init__(
        self,
        message: str,
        *,
        variable: str | None = None,
        expected: str | None = None,
        actual: Any = None,
        allowed_values: Sequence[Any] | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.variable = variable
        self.expected = expected
        self.actual = actual
        self.allowed_values: list[Any] | None = (
            list(allowed_values) if allowed_values is not None else None
        )
        super().__init__(
            message,
            code=code,
            details=_merge(
                {
                    "variable": variable,
                    "expected": expected,
                    "actual": actual,
                    "allowed_values": self.allowed_values,
                },
                details,
            ),
        )


# --------------------------------------------------------------------------------------
# Runtime / transition errors
# --------------------------------------------------------------------------------------


class InvalidTransitionError(WorkflowEngineError):
    """An action token is not permitted for the task's current status."""

    default_code = "INVALID_TRANSITION"

    def __init__(
        self,
        message: str,
        *,
        task_id: str | None = None,
        current_status: str | None = None,
        action: str | None = None,
        target_status: str | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.task_id = task_id
        self.current_status = current_status
        self.action = action
        self.target_status = target_status
        super().__init__(
            message,
            code=code,
            details=_merge(
                {
                    "task_id": task_id,
                    "current_status": current_status,
                    "action": action,
                    "target_status": target_status,
                },
                details,
            ),
        )


class SkipNotAllowedError(InvalidTransitionError):
    """Attempt to SKIP / WAIVE a mandatory task, or without the required risk waiver."""

    default_code = "SKIP_NOT_ALLOWED"

    def __init__(
        self,
        message: str,
        *,
        task_id: str | None = None,
        current_status: str | None = None,
        action: str | None = None,
        reason: str | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.reason = reason
        super().__init__(
            message,
            task_id=task_id,
            current_status=current_status,
            action=action,
            code=code,
            details=_merge({"reason": reason}, details),
        )


class HardStopViolationError(WorkflowEngineError):
    """The requested action is blocked by one or more active ``hard_stops`` gates."""

    default_code = "HARD_STOP_VIOLATION"

    def __init__(
        self,
        message: str,
        *,
        task_id: str | None = None,
        hard_stop_ids: Sequence[str] = (),
        reasons: Sequence[str] = (),
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.task_id = task_id
        self.hard_stop_ids: list[str] = list(hard_stop_ids)
        self.reasons: list[str] = list(reasons)
        super().__init__(
            message,
            code=code,
            details=_merge(
                {
                    "task_id": task_id,
                    "hard_stop_ids": self.hard_stop_ids,
                    "reasons": self.reasons,
                },
                details,
            ),
        )


# --------------------------------------------------------------------------------------
# Lookup errors
# --------------------------------------------------------------------------------------


class TaskNotFoundError(WorkflowEngineError, LookupError):
    """A referenced task ID does not exist in the definition or instance state."""

    default_code = "TASK_NOT_FOUND"

    def __init__(
        self,
        task_id: str,
        message: str | None = None,
        *,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.task_id = task_id
        super().__init__(
            message or f"Task not found: {task_id!r}",
            code=code,
            details=_merge({"task_id": task_id}, details),
        )


class ExceptionDefinitionNotFoundError(WorkflowEngineError, LookupError):
    """A referenced ``exceptions`` sheet entry (issue/remediation definition) does not exist."""

    default_code = "EXCEPTION_DEFINITION_NOT_FOUND"

    def __init__(
        self,
        exception_id: str,
        message: str | None = None,
        *,
        task_id: str | None = None,
        code: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.exception_id = exception_id
        self.task_id = task_id
        super().__init__(
            message or f"Exception definition not found: {exception_id!r}",
            code=code,
            details=_merge({"exception_id": exception_id, "task_id": task_id}, details),
        )
