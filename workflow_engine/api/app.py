"""FastAPI application. Response bodies are the core contracts themselves.

Run::

    set INIHOME_WORKBOOK=path\\to\\v3.xlsx
    uvicorn workflow_engine.api.app:create_app_from_env --factory
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from workflow_engine.core import (
    ActionRequest,
    DashboardMetrics,
    ExpenseEntry,
    ExternalAction,
    HardStopViolationError,
    InvalidTransitionError,
    Money,
    StatusHistoryEvent,
    TaskNotFoundError,
    TodoList,
    TransitionResult,
    VariableValidationError,
    WorkflowDefinition,
    WorkflowEngineError,
    WorkflowInstanceState,
)
from workflow_engine.db import (
    ConcurrencyError,
    ExpenseRecord,
    ExternalActionNotFoundError,
    InstanceNotFoundError,
    PersistenceError,
    WorkflowRepository,
    make_engine,
)

from .authorization import RoleNotPermittedError
from .service import (
    DefinitionKey,
    DefinitionNotFoundError,
    DefinitionReloadError,
    InstanceKeyRequiredError,
    InvalidWaiverApproverError,
    WaiverApprovalsIncompleteError,
    WorkflowService,
)

DefinitionsLoader = Callable[[], Mapping[DefinitionKey, WorkflowDefinition]]


class CreateInstanceBody(BaseModel):
    workflow_id: str
    customer_id: str
    workflow_version: str | None = None
    instance_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    total_budget: Money = Decimal("0")
    #: estimated cost per task_id (applies to each instance of a repeated task)
    estimated_costs: dict[str, Money] = Field(default_factory=dict)
    variant_code: str | None = None
    actor_user_id: str | None = None
    actor_role_id: str | None = None


class ExpenseBody(BaseModel):
    task_id: str
    #: the instance of a repeated task (``floor_2``); required when it has several
    instance_key: str | None = None
    amount: Annotated[Money, Field(gt=0)]
    category: str | None = None
    description: str | None = None


class ExpenseOut(ExpenseEntry):
    """:class:`ExpenseEntry` (unchanged core contract) plus the task instance it is for."""

    instance_key: str | None = None

    @classmethod
    def of(cls, record: ExpenseRecord) -> ExpenseOut:
        data = record.entry.model_dump()
        return cls.model_validate({**data, "instance_key": record.instance_key})


class WaiverApprovalBody(BaseModel):
    task_id: str
    instance_key: str | None = None
    #: the approving role; must be one of the task's waiver roles
    role_id: str
    approved_by_user_id: str | None = None
    note: str | None = None


class WaiverApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    waiver_approval_id: int
    instance_id: str
    task_id: str
    instance_key: str | None = None
    role_id: str
    approved_by_user_id: str | None = None
    note: str | None = None
    approved_at: datetime


class WorkflowSummary(BaseModel):
    workflow_id: str
    workflow_version: str
    workflow_name: str
    is_active: bool
    task_count: int
    phase_count: int
    variants: list[str]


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


class WaiverApprovalsNotAcceptedError(PermissionError):
    code = "WAIVER_APPROVALS_NOT_ACCEPTED"


def _status_for(exc: Exception) -> int:
    if isinstance(exc, PersistenceError):
        return 500
    if isinstance(
        exc, (WaiverApprovalsNotAcceptedError, RoleNotPermittedError, InvalidWaiverApproverError)
    ):
        return 403
    if isinstance(exc, InstanceKeyRequiredError):
        return 422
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
            DefinitionReloadError,
            WaiverApprovalsIncompleteError,
        ),
    ):
        return 409
    if isinstance(exc, VariableValidationError):
        return 422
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
    @app.exception_handler(WaiverApprovalsNotAcceptedError)
    @app.exception_handler(ExternalActionNotFoundError)
    @app.exception_handler(DefinitionReloadError)
    @app.exception_handler(PersistenceError)
    @app.exception_handler(RoleNotPermittedError)
    @app.exception_handler(InvalidWaiverApproverError)
    @app.exception_handler(WaiverApprovalsIncompleteError)
    @app.exception_handler(InstanceKeyRequiredError)
    async def _service_error(_: Request, exc: Exception) -> JSONResponse:
        # PersistenceError carries a generic message; the cause is logged, not returned
        code = getattr(exc, "code", type(exc).__name__)
        return JSONResponse(
            {"code": code, "message": str(exc), "details": {}}, status_code=_status_for(exc)
        )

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

    @app.post("/instances/{instance_id}/expenses", response_model=ExpenseOut, status_code=201)
    def add_expense(instance_id: str, body: ExpenseBody) -> ExpenseOut:
        return ExpenseOut.of(service.add_expense(instance_id, **body.model_dump()))

    @app.get("/instances/{instance_id}/expenses", response_model=list[ExpenseOut])
    def list_expenses(instance_id: str) -> list[ExpenseOut]:
        return [ExpenseOut.of(r) for r in service.expenses(instance_id)]

    @app.post(
        "/instances/{instance_id}/waiver-approvals",
        response_model=WaiverApprovalOut,
        status_code=201,
    )
    def record_waiver_approval(instance_id: str, body: WaiverApprovalBody) -> WaiverApprovalOut:
        """Record one role's approval; a later WAIVE uses the stored approvals."""
        record = service.record_waiver_approval(instance_id, **body.model_dump())
        return WaiverApprovalOut.model_validate(record)

    @app.get("/instances/{instance_id}/waiver-approvals", response_model=list[WaiverApprovalOut])
    def waiver_approvals(
        instance_id: str, task_id: str | None = None, instance_key: str | None = None
    ) -> list[WaiverApprovalOut]:
        return [
            WaiverApprovalOut.model_validate(r)
            for r in service.waiver_approvals(instance_id, task_id, instance_key)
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

    workbook = os.environ["INIHOME_WORKBOOK"]
    db_url = os.environ.get("INIHOME_DB_URL", "sqlite:///inihome_workflow.db")

    def loader() -> Mapping[DefinitionKey, WorkflowDefinition]:
        return load_workbook_definitions(workbook)

    service = WorkflowService(loader(), WorkflowRepository(make_engine(db_url)))
    return create_app(service, definitions_loader=loader)
