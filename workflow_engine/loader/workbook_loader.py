"""Read the v3 Common Schema workbook and build one validated
:class:`~workflow_engine.core.WorkflowDefinition` per ``workflow_id`` + ``workflow_version``.

Sheet -> contract mapping (sheet names equal ``WorkflowDefinition`` field names):

* ``workflows``                         -> ``WorkflowDefinition.workflow`` (one per row)
* workflow-scoped sheets (filtered by ``workflow_id`` + ``workflow_version``):
  phases, tasks, task_dependencies, applicability_rules, outcome_rules, task_roles,
  workflow_role_map, task_exceptions, task_variants, hard_stops, hard_stop_waiver_roles,
  task_checklist, task_documents, task_triggers, repeat_rules
* ``variants`` / ``status_mapping``      -> filtered by ``workflow_id`` (no version column;
  a blank ``status_mapping.workflow_id`` applies to every workflow)
* global catalogs passed whole: roles, exception_types, statuses, action_codes,
  condition_variables (the definition itself keeps ENGINE + own-workflow variables)
* runtime / documentation sheets are ignored (see :data:`IGNORED_SHEETS`).

Header names are passed through unchanged; header aliases (``step_no``, ``legacy_status``
...) and blank-cell normalisation live in the contracts, which reject unknown columns.
This module performs file I/O only; all validation is the core's.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from os import PathLike
from typing import Any

from workflow_engine.core import (
    WorkflowDefinition,
    WorkflowDefinitionError,
    validate_definition,
)

WORKFLOW_SCOPED_SHEETS: tuple[str, ...] = (
    "phases",
    "tasks",
    "task_dependencies",
    "applicability_rules",
    "outcome_rules",
    "task_roles",
    "workflow_role_map",
    "task_exceptions",
    "task_variants",
    "hard_stops",
    "hard_stop_waiver_roles",
    "task_checklist",
    "task_documents",
    "task_triggers",
    "repeat_rules",
)
#: Sheets matched on ``workflow_id`` only.
WORKFLOW_ID_SHEETS: tuple[str, ...] = ("variants", "status_mapping")
GLOBAL_SHEETS: tuple[str, ...] = (
    "roles",
    "exception_types",
    "statuses",
    "action_codes",
    "condition_variables",
)
DEFINITION_SHEETS: tuple[str, ...] = (
    ("workflows",) + WORKFLOW_SCOPED_SHEETS + WORKFLOW_ID_SHEETS + GLOBAL_SHEETS
)
IGNORED_SHEETS: frozenset[str] = frozenset(
    {
        "workflow_instances",
        "task_instances",
        "status_history",
        "rule_execution_config",
        "data_dictionary",
        "change_log",
        "assumptions",
        "validation_report",
    }
)

Row = dict[str, Any]


@dataclass(frozen=True)
class WorkbookData:
    """Raw rows per sheet (header -> cell value), blank rows dropped."""

    sheets: Mapping[str, tuple[Row, ...]] = field(default_factory=dict)

    def rows(self, sheet: str) -> tuple[Row, ...]:
        return self.sheets.get(sheet, ())


def _cell(value: Any) -> Any:
    # Excel dates arrive as datetime; the contracts expect date for effective_from etc.
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date()
    return value


def _sheet_rows(ws: Any) -> tuple[Row, ...]:
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    if not header:
        return ()
    names = [str(h).strip() if h is not None else None for h in header]
    rows: list[Row] = []
    for raw in it:
        if raw is None or all(v is None or (isinstance(v, str) and not v.strip()) for v in raw):
            continue
        rows.append({n: _cell(v) for n, v in zip(names, raw, strict=False) if n})
    return tuple(rows)


def read_workbook(path: str | PathLike[str]) -> WorkbookData:
    """Read every definition sheet of the workbook (requires ``openpyxl``)."""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - environment guard
        raise ImportError("Install the loader extra: pip install '.[loader]'") from exc

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        missing = [s for s in ("workflows", "tasks") if s not in wb.sheetnames]
        if missing:
            raise WorkflowDefinitionError(f"Workbook is missing required sheets: {missing}")
        sheets = {
            name: _sheet_rows(wb[name]) for name in wb.sheetnames if name in DEFINITION_SHEETS
        }
    finally:
        wb.close()
    return WorkbookData(sheets=sheets)


def _key(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def build_definitions(
    data: WorkbookData, *, validate: bool = True, include_inactive: bool = True
) -> dict[tuple[str, str], WorkflowDefinition]:
    """Build one ``WorkflowDefinition`` per ``workflows`` row.

    Args:
        validate: also run :func:`validate_definition` (DAG + exception actions).
        include_inactive: keep workflows whose ``is_active`` is false.
    """
    globals_ = {s: data.rows(s) for s in GLOBAL_SHEETS}
    result: dict[tuple[str, str], WorkflowDefinition] = {}
    for wf_row in data.rows("workflows"):
        wf_id, wf_ver = _key(wf_row.get("workflow_id")), _key(wf_row.get("workflow_version"))
        if wf_id is None or wf_ver is None:
            raise WorkflowDefinitionError("workflows row without id/version", sheet="workflows")
        if not include_inactive and wf_row.get("is_active") is False:
            continue
        payload: dict[str, Any] = {"workflow": wf_row, **globals_}
        for sheet in WORKFLOW_SCOPED_SHEETS:
            payload[sheet] = tuple(
                r
                for r in data.rows(sheet)
                if _key(r.get("workflow_id")) == wf_id and _key(r.get("workflow_version")) == wf_ver
            )
        payload["variants"] = tuple(
            r for r in data.rows("variants") if _key(r.get("workflow_id")) == wf_id
        )
        payload["status_mapping"] = tuple(
            r for r in data.rows("status_mapping") if _key(r.get("workflow_id")) in (None, wf_id)
        )
        definition = WorkflowDefinition.model_validate(payload)
        if validate:
            validate_definition(definition)
        if (wf_id, wf_ver) in result:
            raise WorkflowDefinitionError(
                f"Duplicate workflow {wf_id}@{wf_ver}", sheet="workflows", row_ref=wf_id
            )
        result[(wf_id, wf_ver)] = definition
    return result


def load_workbook_definitions(
    path: str | PathLike[str], *, validate: bool = True, include_inactive: bool = True
) -> dict[tuple[str, str], WorkflowDefinition]:
    """``read_workbook`` + ``build_definitions``."""
    return build_definitions(
        read_workbook(path), validate=validate, include_inactive=include_inactive
    )


__all__ = [
    "DEFINITION_SHEETS",
    "GLOBAL_SHEETS",
    "IGNORED_SHEETS",
    "WORKFLOW_ID_SHEETS",
    "WORKFLOW_SCOPED_SHEETS",
    "WorkbookData",
    "build_definitions",
    "load_workbook_definitions",
    "read_workbook",
]
