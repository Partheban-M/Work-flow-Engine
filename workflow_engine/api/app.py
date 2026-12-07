"""FastAPI application. Response bodies are the core contracts themselves.

Run::

    set INIHOME_WORKBOOK=path\\to\\v3.xlsx
    uvicorn workflow_engine.api.app:create_app_from_env --factory
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from workflow_engine.core import (
    ActionRequest,
    DashboardMetrics,
    ExpenseEntry,
    ExternalAction,
    HardStopViolationError,
    InvalidTransitionError,
    Money,
    StatusHistoryEvent,
    TaskAction,
    TaskNotFoundError,
    TodoList,
    TransitionResult,
    VariableValidationError,
    WorkflowDefinition,
    WorkflowEngineError,
    WorkflowInstanceState,
)
from workflow_engine.core.rule_evaluator import parse_list_literal
from workflow_engine.db import (
    ConcurrencyError,
    ExternalActionNotFoundError,
    InstanceNotFoundError,
    PersistenceError,
    StoredDataError,
    WorkflowRepository,
    make_engine,
)

from .service import (
    DefinitionKey,
    DefinitionNotFoundError,
    DefinitionReloadError,
    IdempotencyKeyReusedError,
    WorkflowService,
    WorkflowVersionError,
)

DefinitionsLoader = Callable[[], Mapping[DefinitionKey, WorkflowDefinition]]

log = logging.getLogger(__name__)

#: Largest money amount a request may carry. 15 significant digits is what a database
#: created by an earlier build (SQLite float column) still returns exactly.
API_MONEY_MAX = Decimal("9999999999999.99")
ApiMoney = Annotated[Money, Field(le=API_MONEY_MAX)]

#: An instance id travels in the URL path, so it is limited to characters that need no
#: escaping there: letters, digits, ``.``, ``_`` and ``-``, starting with a letter or digit.
#: 64 characters leave room for ``<instance_id>:<task_id>:<instance_key>``, the
#: task_instance_id, inside its own 128-character limit.
InstanceId = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=64)
]
#: Other identifiers: any printable text without control characters, sized as their columns.
_PRINTABLE = r"^[^\x00-\x1f\x7f]+$"
CustomerId = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=_PRINTABLE, strip_whitespace=True)
]
UserId = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=_PRINTABLE)]
Code64 = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=_PRINTABLE)]
Code32 = Annotated[str, StringConstraints(min_length=1, max_length=32, pattern=_PRINTABLE)]
IdempotencyKey = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=r"^[\x21-\x7e]+$")
]
FreeText = Annotated[str, StringConstraints(max_length=2000)]

#: limits applied to the free-text fields of an action (the core contract sets none)
_ACTION_LIMITS: dict[str, int] = {
    "task_id": 64,
    "instance_key": 64,
    "actor_user_id": 128,
    "result": 64,
    "outcome_code": 64,
    "note": 2000,
}


class CreateInstanceBody(BaseModel):
    workflow_id: Code64
    customer_id: CustomerId
    workflow_version: Code32 | None = None
    #: omitted (or null): the service generates one. An empty string is not an id: 422
    instance_id: InstanceId | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    total_budget: ApiMoney = Decimal("0")
    #: estimated cost per task_id (applies to each instance of a repeated task)
    estimated_costs: dict[Code64, ApiMoney] = Field(default_factory=dict)
    variant_code: Code64 | None = None
    actor_user_id: UserId | None = None
    #: refused (403): no caller is authenticated, so a role cannot be claimed
    actor_role_id: str | None = None


class ExpenseBody(BaseModel):
    task_id: Code64
    amount: Annotated[ApiMoney, Field(gt=0)]
    category: Code64 | None = None
    description: FreeText | None = None
    #: unit of a repeated task (``floor_2``); optional, as for an action
    instance_key: Code64 | None = None
    #: retry key: the same key never records the expense twice (also ``Idempotency-Key`` header)
    idempotency_key: IdempotencyKey | None = None


class ExpenseListItem(BaseModel):
    """One ledger entry as listed by ``GET /instances/{id}/expenses`` (from Developer 2's
    commit 0ce4de4, on the candidate's storage). Money is a string with two decimals."""

    expense_id: str
    instance_id: str
    task_id: str
    #: unit of a repeated task (``floor_2``); null for a task that is not repeated
    instance_key: str | None = None
    amount: Money
    category: str | None = None
    description: str | None = None
    recorded_at: datetime


class RequiredVariable(BaseModel):
    """A context variable the workflow needs when a case is created
    (``condition_variables.is_required`` without a default)."""

    variable_name: str
    data_type: str
    #: the values the dataset allows (ENUM variables); empty when any value of the type fits
    allowed_values: list[str]


class WorkflowSummary(BaseModel):
    workflow_id: str
    workflow_version: str
    workflow_name: str
    is_active: bool
    task_count: int
    phase_count: int
    variants: list[str]
    #: what ``POST /instances`` must carry in ``context`` for this workflow
    required_context: list[RequiredVariable] = Field(default_factory=list)


class ExternalActionOut(BaseModel):
    """A queued :class:`ExternalAction` (unchanged core contract) and its outbox state."""

    model_config = ConfigDict(from_attributes=True)

    external_action_id: int
    instance_id: str
    status: Literal["PENDING", "DONE"]
    created_at: datetime
    completed_at: datetime | None = None
    completed_by_user_id: str | None = None
    action: ExternalAction


class CompleteExternalActionBody(BaseModel):
    completed_by_user_id: str | None = None


class NotAuthorizedError(PermissionError):
    """Something the API refuses because no caller is authenticated (HTTP 403)."""

    code = "NOT_AUTHORIZED"


class WaiverApprovalsNotAcceptedError(NotAuthorizedError):
    code = "WAIVER_APPROVALS_NOT_ACCEPTED"


class CancelNotAuthorizedError(NotAuthorizedError):
    code = "CANCEL_NOT_AUTHORIZED"


class ActorRoleNotAcceptedError(NotAuthorizedError):
    code = "ACTOR_ROLE_NOT_ACCEPTED"


class ApiValidationError(ValueError):
    """A request field the API itself refuses (same 422 body as FastAPI's own checks)."""

    code = "VALIDATION_ERROR"

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


class ConfigurationError(RuntimeError):
    """The service cannot start: its configuration is missing or wrong."""


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    """The one error body of the API: ``{code, message, details}``."""
    details = extra.pop("details", {})
    return JSONResponse(
        {"code": code, "message": message, "details": details, **extra}, status_code=status
    )


def _validation_response(errors: list[dict[str, Any]]) -> JSONResponse:
    # ``detail`` keeps FastAPI's list for existing clients; ``input`` / ``ctx`` are left out
    # so a request is never echoed back
    items = [
        {
            "loc": list(e.get("loc", ())),
            "msg": str(e.get("msg", "")),
            "type": str(e.get("type", "")),
        }
        for e in errors
    ]
    first = items[0] if items else {"loc": [], "msg": "Invalid request"}
    where = ".".join(str(part) for part in first["loc"] if part != "body")
    message = f"{where}: {first['msg']}" if where else str(first["msg"])
    return _error(422, "VALIDATION_ERROR", message, details={"errors": items}, detail=items)


def _reject_unauthenticated_claims(actor_role_id: str | None) -> None:
    if actor_role_id is not None:
        raise ActorRoleNotAcceptedError(
            "actor_role_id cannot be sent by the client: there is no authentication, so a "
            "role cannot be verified and is not recorded"
        )


def _required_context(definition: WorkflowDefinition) -> list[RequiredVariable]:
    out: list[RequiredVariable] = []
    for spec in definition.condition_variables:
        if not spec.is_required or spec.default_value is not None:
            continue
        allowed = parse_list_literal(spec.allowed_values) if spec.allowed_values else ()
        out.append(
            RequiredVariable(
                variable_name=spec.variable_name,
                data_type=spec.data_type.value,
                allowed_values=[str(v) for v in allowed],
            )
        )
    return out


def _status_for(exc: Exception) -> int:
    if isinstance(exc, PersistenceError):
        return 500
    if isinstance(exc, NotAuthorizedError):
        return 403
    if isinstance(
        exc,
        (
            InstanceNotFoundError,
            DefinitionNotFoundError,
            TaskNotFoundError,
            ExternalActionNotFoundError,
        ),
    ):
        return 404
    if isinstance(
        exc,
        (
            ConcurrencyError,
            InvalidTransitionError,
            HardStopViolationError,
            IdempotencyKeyReusedError,
            DefinitionReloadError,
        ),
    ):
        return 409
    if isinstance(exc, VariableValidationError):
        return 422
    if isinstance(exc, (StoredDataError, WorkflowVersionError)):
        return 500
    return 400


def _summaries(definitions: Mapping[DefinitionKey, WorkflowDefinition]) -> list[WorkflowSummary]:
    return [
        WorkflowSummary(
            workflow_id=d.workflow.workflow_id,
            workflow_version=d.workflow.workflow_version,
            workflow_name=d.workflow.workflow_name,
            is_active=d.workflow.is_active,
            task_count=len(d.tasks),
            phase_count=len(d.phases),
            variants=[v.variant_code for v in d.variants],
            required_context=_required_context(d),
        )
        for d in definitions.values()
    ]


def create_app(
    service: WorkflowService, *, definitions_loader: DefinitionsLoader | None = None
) -> FastAPI:
    """``definitions_loader`` (optional) enables ``POST /admin/reload-definitions``."""
    app = FastAPI(title="INIHOME Workflow Engine", version="0.1.0")
    app.state.service = service

    @app.exception_handler(WorkflowEngineError)
    async def _engine_error(_: Request, exc: WorkflowEngineError) -> JSONResponse:
        return JSONResponse(exc.to_dict(), status_code=_status_for(exc))

    @app.exception_handler(InstanceNotFoundError)
    @app.exception_handler(DefinitionNotFoundError)
    @app.exception_handler(ConcurrencyError)
    @app.exception_handler(NotAuthorizedError)
    @app.exception_handler(IdempotencyKeyReusedError)
    @app.exception_handler(StoredDataError)
    @app.exception_handler(WorkflowVersionError)
    @app.exception_handler(ExternalActionNotFoundError)
    @app.exception_handler(DefinitionReloadError)
    @app.exception_handler(PersistenceError)
    async def _service_error(_: Request, exc: Exception) -> JSONResponse:
        # PersistenceError carries a generic message; the cause is logged, not returned
        code = getattr(exc, "code", type(exc).__name__)
        return _error(_status_for(exc), code, str(exc))

    @app.exception_handler(RequestValidationError)
    async def _request_invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _validation_response(list(exc.errors()))

    @app.exception_handler(ValidationError)
    async def _contract_invalid(_: Request, exc: ValidationError) -> JSONResponse:
        # a value passed the request model but not the core contract built from it
        return _validation_response(list(exc.errors(include_url=False, include_input=False)))

    @app.exception_handler(ApiValidationError)
    async def _api_invalid(_: Request, exc: ApiValidationError) -> JSONResponse:
        return _validation_response(
            [{"loc": ["body", exc.field], "msg": str(exc), "type": "value_error"}]
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        codes = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}
        return _error(
            exc.status_code,
            codes.get(exc.status_code, "HTTP_ERROR"),
            str(exc.detail),
            detail=exc.detail,
        )

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        # the cause goes to the log only: no exception text, path or SQL reaches the client
        log.exception("Unhandled error", exc_info=exc)
        return _error(500, "INTERNAL_ERROR", "The service could not process the request")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/workflows", response_model=list[WorkflowSummary])
    def list_workflows() -> list[WorkflowSummary]:
        return _summaries(service.definitions)

    if definitions_loader is not None:

        @app.post("/admin/reload-definitions", response_model=list[WorkflowSummary])
        def reload_definitions() -> list[WorkflowSummary]:
            # load first: a workbook that fails validation leaves the current set in place
            return _summaries(service.reload_definitions(definitions_loader()))

    @app.post("/instances", response_model=TransitionResult, status_code=201)
    def create_instance(body: CreateInstanceBody) -> TransitionResult:
        _reject_unauthenticated_claims(body.actor_role_id)
        return service.create_instance(**body.model_dump())

    @app.get("/instances", response_model=list[WorkflowInstanceState])
    def list_instances(customer_id: str | None = None) -> list[WorkflowInstanceState]:
        return service.list_instances(customer_id)

    @app.get("/instances/{instance_id}", response_model=TransitionResult)
    def get_instance(instance_id: str) -> TransitionResult:
        return service.get_state(instance_id)

    @app.post("/instances/{instance_id}/actions", response_model=TransitionResult)
    def post_action(instance_id: str, body: ActionRequest) -> TransitionResult:
        # A waiver approval must be recorded server-side for an authenticated role. Until
        # that exists the client cannot send its own, or anyone could waive a hard stop.
        if body.waiver_approvals:
            raise WaiverApprovalsNotAcceptedError(
                "waiver_approvals cannot be sent by the client; approvals are recorded server-side"
            )
        # Cancelling ends the whole case for good. With no authentication there is no one
        # the service could check is allowed to do that, so it is not offered over HTTP.
        if body.action is TaskAction.CANCEL:
            raise CancelNotAuthorizedError(
                "CANCEL is not available: cancelling a case needs an authenticated, "
                "authorised caller, and the service has no authentication yet"
            )
        _reject_unauthenticated_claims(body.actor_role_id)
        for field, limit in _ACTION_LIMITS.items():
            value = getattr(body, field)
            if value is not None and len(value) > limit:
                raise ApiValidationError(field, f"must be at most {limit} characters")
        return service.apply(instance_id, body)

    @app.get("/instances/{instance_id}/dashboard", response_model=DashboardMetrics)
    def dashboard(instance_id: str) -> DashboardMetrics:
        return service.dashboard(instance_id)

    @app.get("/instances/{instance_id}/todo", response_model=TodoList)
    def todo(
        instance_id: str,
        role_id: str | None = None,
        phase_id: str | None = None,
        include_not_applicable: bool = False,
    ) -> TodoList:
        return service.todo(
            instance_id,
            role_id=role_id,
            phase_id=phase_id,
            include_not_applicable=include_not_applicable,
        )

    @app.get("/instances/{instance_id}/history", response_model=list[StatusHistoryEvent])
    def history(instance_id: str) -> list[StatusHistoryEvent]:
        return service.history(instance_id)

    @app.post("/instances/{instance_id}/expenses", response_model=ExpenseEntry, status_code=201)
    def add_expense(
        instance_id: str,
        body: ExpenseBody,
        idempotency_key: Annotated[IdempotencyKey | None, Header()] = None,
    ) -> ExpenseEntry:
        fields = body.model_dump()
        if idempotency_key is not None:
            if fields["idempotency_key"] not in (None, idempotency_key):
                raise ApiValidationError(
                    "idempotency_key", "differs from the Idempotency-Key header"
                )
            fields["idempotency_key"] = idempotency_key
        return service.add_expense(instance_id, **fields)

    @app.get("/instances/{instance_id}/expenses", response_model=list[ExpenseListItem])
    def list_expenses(instance_id: str) -> list[ExpenseListItem]:
        """The expenses recorded on one case. Like every other read here it is open to
        any caller who knows the instance id: there is no login, so no customer
        isolation. The client retry key is not returned."""
        return [
            ExpenseListItem.model_validate(e, from_attributes=True)
            for e in service.expenses(instance_id)
        ]

    @app.get("/instances/{instance_id}/external-actions", response_model=list[ExternalActionOut])
    def external_actions(
        instance_id: str, status: Literal["PENDING", "DONE"] | None = None
    ) -> list[ExternalActionOut]:
        return [
            ExternalActionOut.model_validate(r)
            for r in service.external_actions(instance_id, status)
        ]

    @app.post(
        "/instances/{instance_id}/external-actions/{external_action_id}/complete",
        response_model=ExternalActionOut,
    )
    def complete_external_action(
        instance_id: str,
        external_action_id: int,
        body: CompleteExternalActionBody | None = None,
    ) -> ExternalActionOut:
        record = service.complete_external_action(
            instance_id,
            external_action_id,
            user_id=body.completed_by_user_id if body else None,
        )
        return ExternalActionOut.model_validate(record)

    return app


def create_app_from_env() -> FastAPI:
    """``INIHOME_WORKBOOK`` (required) and ``INIHOME_DB_URL`` (default: local SQLite)."""
    from workflow_engine.loader import load_workbook_definitions

    workbook = os.environ.get("INIHOME_WORKBOOK", "").strip()
    if not workbook:
        raise ConfigurationError(
            "INIHOME_WORKBOOK is not set. Set it to the path of the v3 workflow workbook "
            "(.xlsx) before starting the service."
        )
    if not Path(workbook).is_file():
        raise ConfigurationError(
            f"INIHOME_WORKBOOK points to {workbook!r}, which is not a file. "
            "Set it to the path of the v3 workflow workbook (.xlsx)."
        )
    db_url = os.environ.get("INIHOME_DB_URL", "sqlite:///inihome_workflow.db")

    def loader() -> Mapping[DefinitionKey, WorkflowDefinition]:
        return load_workbook_definitions(workbook)

    service = WorkflowService(loader(), WorkflowRepository(make_engine(db_url)))
    return create_app(service, definitions_loader=loader)
