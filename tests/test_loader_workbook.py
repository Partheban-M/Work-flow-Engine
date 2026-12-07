"""Workbook loader against the real v3 Common Schema workbook."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

import pytest
from workflow_engine.core import (
    READY,
    FixedClock,
    TaskStatus,
    WorkflowDefinitionError,
    initialize_workflow,
)
from workflow_engine.loader import (
    DEFINITION_SHEETS,
    IGNORED_SHEETS,
    WorkbookData,
    build_definitions,
    read_workbook,
)

pytestmark = pytest.mark.loader

NEWRES = ("WF_TN_NEWRES", "1.1.0")
PURCHASE = ("WF_TN_PURCHASE", "1.0.0")
CLOCK = FixedClock(datetime(2026, 12, 7, tzinfo=UTC))


def test_every_workbook_sheet_is_mapped_or_ignored(workbook_path):
    import openpyxl

    wb = openpyxl.load_workbook(workbook_path, read_only=True)
    unknown = set(wb.sheetnames) - set(DEFINITION_SHEETS) - IGNORED_SHEETS
    wb.close()
    assert not unknown


def test_both_workflows_load(v3_definitions):
    assert set(v3_definitions) == {NEWRES, PURCHASE}


@pytest.mark.parametrize(
    ("key", "tasks", "variants"),
    [
        (NEWRES, 97, {"ROUTE_A", "ROUTE_B", "ROUTE_C", "ROUTE_D"}),
        (PURCHASE, 71, {"PLOT", "INDIVIDUAL_HOUSE", "VILLA", "APARTMENT", "COMMERCIAL"}),
    ],
)
def test_counts_match_validation_report(v3_definitions, key, tasks, variants):
    d = v3_definitions[key]
    assert len(d.tasks) == tasks
    assert {v.variant_code for v in d.variants} == variants
    assert all(v.workflow_version == key[1] for v in d.variants)
    assert len(d.roles) == 27
    assert len(d.statuses) == 8


def test_workflow_scoped_rows_are_partitioned(workbook_path, v3_definitions):
    data = read_workbook(workbook_path)
    for sheet in ("tasks", "outcome_rules", "task_dependencies", "task_checklist"):
        total = len(data.rows(sheet))
        assert sum(len(getattr(d, sheet)) for d in v3_definitions.values()) == total


def test_condition_variables_scoped(v3_definitions):
    for (wf_id, _), d in v3_definitions.items():
        assert all(cv.scope == "ENGINE" or cv.workflow_id == wf_id for cv in d.condition_variables)


@pytest.mark.parametrize("key", [NEWRES, PURCHASE])
def test_loaded_definition_initialises(v3_definitions, key):
    d = v3_definitions[key]
    # the purchase workflow requires property_type (condition_variables.is_required)
    context = {"property_type": "INDIVIDUAL_HOUSE"} if key == PURCHASE else {}
    result = initialize_workflow(
        d, instance_id="I1", customer_id="C1", context=context, clock=CLOCK
    )
    assert len(result.task_states) >= len(d.tasks) - sum(1 for t in d.tasks if t.repeat_scope)
    assert any(t.status_reason == READY for t in result.task_states)
    assert Counter(t.status for t in result.task_states)[TaskStatus.NOT_STARTED] > 0


def test_unknown_column_rejected():
    data = WorkbookData(
        sheets={
            "workflows": (
                {"workflow_id": "W", "workflow_version": "1", "workflow_name": "W", "bogus": 1},
            )
        }
    )
    with pytest.raises(Exception, match="bogus"):
        build_definitions(data)


def test_duplicate_workflow_rejected():
    row = {"workflow_id": "W", "workflow_version": "1", "workflow_name": "W"}
    with pytest.raises(WorkflowDefinitionError, match="Duplicate workflow"):
        build_definitions(WorkbookData(sheets={"workflows": (row, dict(row))}))


def test_inactive_filter():
    row = {"workflow_id": "W", "workflow_version": "1", "workflow_name": "W", "is_active": False}
    data = WorkbookData(sheets={"workflows": (row,)})
    assert build_definitions(data, include_inactive=False) == {}
    assert ("W", "1") in build_definitions(data)
