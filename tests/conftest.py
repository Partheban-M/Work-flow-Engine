"""Shared pytest configuration for the engine test suites.

The core suites (``-m core``) are deliberately self-contained: each module builds its own
in-memory WF_TN_NEWRES / WF_TN_PURCHASE blueprints so that a test's expected numbers can
be read next to the data that produces them. Fixtures shared with the ``db`` / ``api``
suites belong here.
"""
