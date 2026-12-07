"""Shared pytest configuration for the engine test suites.

The core suites (``-m core``) are deliberately self-contained: each module builds its own
in-memory WF_TN_NEWRES / WF_TN_PURCHASE blueprints so that a test's expected numbers can
be read next to the data that produces them. Fixtures shared with the ``db`` / ``api``
suites belong here.
"""

import os
import pathlib

import pytest

_DEFAULT_WORKBOOK = pathlib.Path(__file__).parent / "fixtures" / "common_schema_v3.xlsx"


@pytest.fixture(scope="session")
def workbook_path() -> pathlib.Path:
    """v3 Common Schema workbook (``INIHOME_WORKBOOK`` or ``tests/fixtures``)."""
    path = pathlib.Path(os.environ.get("INIHOME_WORKBOOK", _DEFAULT_WORKBOOK))
    if not path.exists():
        pytest.skip(f"v3 workbook not found at {path}")
    return path


@pytest.fixture(scope="session")
def v3_definitions(workbook_path):
    from workflow_engine.loader import load_workbook_definitions

    return load_workbook_definitions(workbook_path)
