"""FastAPI application. Response bodies are the core contracts themselves.

Run::

    set INIHOME_WORKBOOK=path\\to\\v3.xlsx
    uvicorn workflow_engine.api.app:create_app_from_env --factory
"""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from workflow_engine.core import (
    ActionRequest,
    DashboardMetrics,
    ExpenseEntry,
    HardStopViolationError,
    InvalidTransitionError,
    StatusHistoryEvent,
    TaskNotFoundError,
    TodoList,
    TransitionResult,
    VariableValidationError,
    WorkflowEngineError,
    WorkflowInstanceState,
)
from workflow_engine.db import (
    ConcurrencyError,
    InstanceNotFoundError,
    WorkflowRepository,
    make_engine,
)

from .service import DefinitionNotFoundError, WorkflowService


class CreateInstanceBody(BaseModel):
    workflow_id: str
    customer_id: str
    workflow_version: str | None = None
    instance_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    total_budget: Decimal = Decimal("0")
    variant_code: str | None = None
    actor_user_id: str | None = None
    actor_role_id: str | None = None


class ExpenseBody(BaseModel):
    task_id: str
    amount: Decimal
    category: str | None = None
    description: str | None = None


class WorkflowSummary(BaseModel):
    workflow_id: str
    workflow_version: str
    workflow_name: str
    is_active: bool
    task_count: int
    phase_count: int
    variants: list[str]


def _status_for(exc: Exception) -> int:
    if isinstance(exc, (InstanceNotFoundError, DefinitionNotFoundError, TaskNotFoundError)):
        return 404
    if isinstance(exc, (ConcurrencyError, InvalidTransitionError, HardStopViolationError)):
        return 409
    if isinstance(exc, VariableValidationError):
        return 422
    return 400


def create_app(service: WorkflowService) -> FastAPI:
    app = FastAPI(title="INIHOME Workflow Engine", version="0.1.0")
    app.state.service = service

    @app.exception_handler(WorkflowEngineError)
    async def _engine_error(_: Request, exc: WorkflowEngineError) -> JSONResponse:
        return JSONResponse(exc.to_dict(), status_code=_status_for(exc))

    @app.exception_handler(InstanceNotFoundError)
    @app.exception_handler(DefinitionNotFoundError)
    @app.exception_handler(ConcurrencyError)
    async def _service_error(_: Request, exc: Exception) -> JSONResponse:
        code = getattr(exc, "code", type(exc).__name__)
        return JSONResponse(
            {"code": code, "message": str(exc), "details": {}}, status_code=_status_for(exc)
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/workflows", response_model=list[WorkflowSummary])
    def list_workflows() -> list[WorkflowSummary]:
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
            for d in service.definitions.values()
        ]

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
    def add_expense(instance_id: str, body: ExpenseBody) -> ExpenseEntry:
        return service.add_expense(instance_id, **body.model_dump())

    return app


def create_app_from_env() -> FastAPI:
    """``INIHOME_WORKBOOK`` (required) and ``INIHOME_DB_URL`` (default: local SQLite)."""
    from workflow_engine.loader import load_workbook_definitions

    workbook = os.environ["INIHOME_WORKBOOK"]
    db_url = os.environ.get("INIHOME_DB_URL", "sqlite:///inihome_workflow.db")
    service = WorkflowService(
        load_workbook_definitions(workbook), WorkflowRepository(make_engine(db_url))
    )
    return create_app(service)
