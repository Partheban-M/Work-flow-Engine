"""Regression tests for the backend remediation: engine rules, on the real v3 workbook.

Each test names the review finding it guards (C1, M3, M6, M9, variant validation).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from workflow_engine.core import (
    ActionRequest,
    FixedClock,
    SkipNotAllowedError,
    TaskAction,
    TaskStatus,
    VariableValidationError,
    apply_action,
    initialize_workflow,
)
from workflow_engine.core import state_machine
from workflow_engine.core.state_machine import MAX_REPEAT_UNITS, get_blocking_task_ids

pytestmark = pytest.mark.core

CLOCK = FixedClock(datetime(2026, 12, 7, tzinfo=UTC))
ROUTE_A = {"project": {"approval_route": "ROUTE_A"}}
HOUSE = {"property_type": "INDIVIDUAL_HOUSE"}


@pytest.fixture(scope="module")
def newres(v3_definitions):
    return v3_definitions[("WF_TN_NEWRES", "1.1.0")]


@pytest.fixture(scope="module")
def purchase(v3_definitions):
    return v3_definitions[("WF_TN_PURCHASE", "1.0.0")]


def _init(definition, **kw):
    context = kw.pop("context", {})
    return initialize_workflow(
        definition, instance_id="I1", customer_id="C1", context=context, clock=CLOCK, **kw
    )


def _with_status(result, statuses):
    """The same case with some tasks put in a given status (to reach a mid-journey state)."""
    states = tuple(
        t.model_copy(update={"status": statuses[t.task_id], "status_reason": None})
        if t.task_id in statuses
        else t
        for t in result.task_states
    )
    return result.model_copy(update={"task_states": states})


def _predecessors_done(definition, result, task_id):
    done = {
        dep.depends_on_task_id: TaskStatus.COMPLETED for dep in definition.dependencies_of(task_id)
    }
    return _with_status(result, done)


def _state(result, task_id, instance_key=None):
    return next(
        t for t in result.task_states if t.task_id == task_id and t.instance_key == instance_key
    )


def _act(definition, result, action, task_id, **kw):
    return apply_action(
        definition,
        result.instance_state,
        result.task_states,
        ActionRequest(action=action, task_id=task_id, **kw),
        CLOCK,
    )


# ------------------------------------------------------------------ C1: premature READY
def test_not_applicable_predecessor_does_not_unlock_its_successor(newres):
    """C05.04 (fee payment) follows C05.03, which does not apply on ROUTE_A.
    It must still wait for what C05.03 itself waits for (C05.02), not be READY on day 0."""
    result = _init(newres, context=ROUTE_A)
    assert _state(result, "C05.03").status is TaskStatus.NOT_APPLICABLE
    assert _state(result, "C05.02").status_reason == "LOCKED"

    fee = _state(result, "C05.04")
    assert (fee.status, fee.status_reason) == (TaskStatus.NOT_STARTED, "LOCKED")
    # the blocker reported is the real one, not the not-applicable step in between
    assert get_blocking_task_ids(newres, result.instance_state, result.task_states, "C05.04") == (
        "C05.02",
    )


def test_successor_unlocks_once_the_step_behind_the_not_applicable_one_is_done(newres):
    result = _with_status(_init(newres, context=ROUTE_A), {"C05.02": TaskStatus.COMPLETED})
    assert (
        get_blocking_task_ids(newres, result.instance_state, result.task_states, "C05.04") == ()
    )


def test_first_task_is_still_ready_at_creation(newres, purchase):
    assert _state(_init(newres), "C01.01").status_reason == "READY"
    assert _state(_init(purchase, context=HOUSE), "P01.01").status_reason == "READY"


# ------------------------------------------------------------------ M9: repeat counts
@pytest.mark.parametrize("bad", [0, -1, MAX_REPEAT_UNITS + 1, 20000])
def test_repeat_count_out_of_range_is_rejected(newres, bad):
    with pytest.raises(VariableValidationError) as err:
        _init(newres, context={"num_floors": bad})
    assert err.value.code == "REPEAT_COUNT_OUT_OF_RANGE"


@pytest.mark.parametrize("bad", ["abc", "1.5"])
def test_repeat_count_that_is_not_a_whole_number_is_rejected(newres, bad):
    with pytest.raises(VariableValidationError) as err:
        _init(newres, context={"num_floors": bad})
    assert err.value.code != "REPEAT_COUNT_OUT_OF_RANGE"  # a type error, not a range error


@pytest.mark.parametrize("floors", [1, 3, "4"])
def test_repeat_count_in_range_creates_one_unit_per_floor(newres, floors):
    result = _init(newres, context={"num_floors": floors})
    units = [t.instance_key for t in result.task_states if t.task_id == "C07.07"]
    assert units == [f"floor_{i}" for i in range(1, int(floors) + 1)]


def test_missing_repeat_count_means_one_unit(newres):
    result = _init(newres)
    assert [t.instance_key for t in result.task_states if t.task_id == "C07.07"] == ["floor_1"]


@pytest.mark.parametrize("bad", [0, -2, MAX_REPEAT_UNITS + 1])
def test_repeat_count_cannot_be_set_out_of_range_later(newres, bad):
    result = _init(newres, context={"num_floors": 2})
    with pytest.raises(VariableValidationError) as err:
        _act(newres, result, TaskAction.START, "C01.01", context_updates={"num_floors": bad})
    assert err.value.code == "REPEAT_COUNT_OUT_OF_RANGE"


def test_repeat_count_cannot_change_after_creation(newres):
    """REPEAT_COUNT_FIXED (commit c024a98): a valid but different count is still refused."""
    result = _init(newres, context={"num_floors": 2})
    for other in (1, 3):
        with pytest.raises(VariableValidationError) as err:
            _act(newres, result, TaskAction.START, "C01.01", context_updates={"num_floors": other})
        assert err.value.code == "REPEAT_COUNT_FIXED"


def test_repeat_count_may_be_sent_again_when_it_names_the_same_units(newres):
    """The only count change that is allowed: one that leaves the units as they are."""
    result = _init(newres, context={"num_floors": 2})
    again = _act(newres, result, TaskAction.START, "C01.01", context_updates={"num_floors": "2"})
    assert _units(again, "C07.07") == ["floor_1", "floor_2"]
    # a case created without a count has one floor; saying so later changes nothing
    result = _init(newres)
    stated = _act(newres, result, TaskAction.START, "C01.01", context_updates={"num_floors": 1})
    assert _units(stated, "C07.07") == ["floor_1"]


LEGACY_FLOORS = MAX_REPEAT_UNITS + 50


@pytest.fixture
def legacy_case(newres, monkeypatch):
    """A case stored before the 1..MAX_REPEAT_UNITS limit existed, with more floors."""
    with monkeypatch.context() as patch:
        patch.setattr(state_machine, "MAX_REPEAT_UNITS", LEGACY_FLOORS)
        result = _init(newres, context={"num_floors": LEGACY_FLOORS})
    assert len(_units(result, "C07.07")) == LEGACY_FLOORS
    return result


def test_stored_out_of_range_count_does_not_block_an_unrelated_update(newres, legacy_case):
    """The range limit applies to a count that is supplied or changed, not to one that is
    already stored: such a case must still accept other context updates."""
    after = _act(
        newres,
        legacy_case,
        TaskAction.START,
        "C01.01",
        context_updates={"site": {"survey_note": "boundary re-measured"}},
    )
    assert _state(after, "C01.01").status is TaskStatus.IN_PROGRESS
    context = after.instance_state.context_json
    assert context["site"]["survey_note"] == "boundary re-measured"
    # the stored value is neither rejected nor rewritten, and no unit is added or dropped
    assert context["num_floors"] == LEGACY_FLOORS
    assert len(_units(after, "C07.07")) == LEGACY_FLOORS


def test_stored_out_of_range_count_may_be_sent_again_unchanged(newres, legacy_case):
    same = {"num_floors": LEGACY_FLOORS}
    after = _act(newres, legacy_case, TaskAction.START, "C01.01", context_updates=same)
    assert after.instance_state.context_json["num_floors"] == LEGACY_FLOORS


@pytest.mark.parametrize(
    ("new_count", "code"),
    [
        (LEGACY_FLOORS + 1, "REPEAT_COUNT_OUT_OF_RANGE"),  # changed, and still out of range
        (0, "REPEAT_COUNT_OUT_OF_RANGE"),
        (50, "REPEAT_COUNT_FIXED"),  # changed to a valid count: the units are still fixed
    ],
)
def test_stored_out_of_range_count_cannot_be_changed(newres, legacy_case, new_count, code):
    with pytest.raises(VariableValidationError) as err:
        change = {"num_floors": new_count}
        _act(newres, legacy_case, TaskAction.START, "C01.01", context_updates=change)
    assert err.value.code == code


# ------------------------------------------------------------------ variant validation
def test_unknown_variant_code_is_rejected_at_creation(newres):
    with pytest.raises(VariableValidationError) as err:
        _init(newres, variant_code="NOPE")
    assert err.value.details["allowed_values"] == ["ROUTE_A", "ROUTE_B", "ROUTE_C", "ROUTE_D"]


def test_known_variant_code_is_accepted(newres):
    assert _init(newres, variant_code="ROUTE_B").instance_state.variant_code == "ROUTE_B"


# ------------------------------------------------------------------ M3: SKIP on a gate
def _waiver_only_gate(definition):
    """A WAIVER_ONLY hard-stop gate whose skip policy would otherwise let it be skipped
    (P02.03 / P04.02 of the purchase workbook)."""
    from workflow_engine.core import HardStopLevel, SkipPolicy

    for task in definition.ordered_tasks():
        stops = definition.hard_stops_for(task.task_id)
        if (
            stops
            and not task.repeat_scope
            and all(h.hard_stop_level is HardStopLevel.WAIVER_ONLY for h in stops)
            and task.skip_policy not in (SkipPolicy.NOT_ALLOWED, SkipPolicy.WITH_WAIVER)
        ):
            return task.task_id
    raise AssertionError("workbook has no skippable WAIVER_ONLY gate")


def _gate_ready(definition, gate):
    """The case at the point where the gate applies and its predecessors are done."""
    done = {
        dep.depends_on_task_id: TaskStatus.COMPLETED for dep in definition.dependencies_of(gate)
    }
    return _with_status(_init(definition, context=HOUSE), done | {gate: TaskStatus.NOT_STARTED})


def test_waiver_only_gate_cannot_be_skipped_without_a_waiver(purchase):
    gate = _waiver_only_gate(purchase)
    result = _gate_ready(purchase, gate)
    with pytest.raises(SkipNotAllowedError) as err:
        _act(purchase, result, TaskAction.SKIP, gate)
    assert err.value.reason == "WAIVER_REQUIRED"


def test_waiver_only_gate_cannot_be_skipped_with_the_wrong_role(purchase):
    gate = _waiver_only_gate(purchase)
    result = _gate_ready(purchase, gate)
    with pytest.raises(SkipNotAllowedError):
        _act(purchase, result, TaskAction.SKIP, gate, waiver_approvals=("R_NOT_A_WAIVER_ROLE",))


def test_waiver_only_gate_can_be_skipped_with_its_recorded_waiver(purchase):
    gate = _waiver_only_gate(purchase)
    role = sorted(purchase.waiver_roles_for(gate))[0]
    result = _gate_ready(purchase, gate)
    after = _act(purchase, result, TaskAction.SKIP, gate, waiver_approvals=(role,))
    assert _state(after, gate).status in (TaskStatus.NOT_APPLICABLE, TaskStatus.WAIVED)


# ------------------------------------------------------------------ M6: self-handler
def _self_handled_block(definition):
    """(task_id, outcome_code) of an exception that blocks a task and names it as handler."""
    from workflow_engine.core import ActionCode

    for te in definition.task_exceptions:
        if (
            te.handler_task_id == te.task_id
            and te.action == ActionCode.BLOCK_TASK
            and te.outcome_code
            and not definition.get_task(te.task_id).repeat_scope
        ):
            return te.task_id, te.outcome_code
    pytest.skip("workbook has no self-handled BLOCK_TASK exception")


def test_task_blocked_by_a_self_handled_exception_can_be_resolved(newres):
    task_id, outcome = _self_handled_block(newres)
    result = _predecessors_done(newres, _init(newres), task_id)
    result = _act(newres, result, TaskAction.START, task_id)
    result = _act(newres, result, TaskAction.FAIL, task_id, outcome_code=outcome)
    assert _state(result, task_id).status is TaskStatus.BLOCKED

    resolved = _act(newres, result, TaskAction.RESOLVE_EXCEPTION, task_id)
    assert _state(resolved, task_id).status is TaskStatus.IN_PROGRESS


def test_no_exception_row_can_leave_a_task_waiting_for_itself(newres, purchase):
    """Every self-handled row either reopens the task or blocks it; a block is lifted by
    RESOLVE_EXCEPTION (test above), so none is a dead end."""
    from workflow_engine.core import ActionCode

    for definition in (newres, purchase):
        actions = {
            te.action for te in definition.task_exceptions if te.handler_task_id == te.task_id
        }
        assert actions <= {ActionCode.BLOCK_TASK, ActionCode.REOPEN_TASK}


# ------------------------------------------------------------------ route persistence
def _route(result):
    return result.instance_state.context_json.get("project", {}).get("approval_route")


def test_default_route_is_stored_when_none_is_given(newres):
    """Without a route the default variant (ROUTE_D) is selected; it must also be written
    to project.approval_route, which is what the applicability rules read."""
    result = _init(newres)
    assert result.instance_state.variant_code == "ROUTE_D"
    assert _route(result) == "ROUTE_D"
    assert _state(result, "C05.03").status is TaskStatus.NOT_STARTED
    assert _state(result, "C05.04").status is TaskStatus.NOT_STARTED


def test_route_selected_by_its_rule_is_stored(newres):
    result = _init(newres, context={"self_cert_eligible": True})
    assert result.instance_state.variant_code == "ROUTE_A"
    assert _route(result) == "ROUTE_A"
    assert _state(result, "C05.03").status is TaskStatus.NOT_APPLICABLE
    assert _state(result, "C05.04").status is TaskStatus.NOT_STARTED


@pytest.mark.parametrize(
    ("route", "scrutiny"),
    [
        ("ROUTE_A", TaskStatus.NOT_APPLICABLE),
        ("ROUTE_B", TaskStatus.NOT_STARTED),
        ("ROUTE_C", TaskStatus.NOT_STARTED),
        ("ROUTE_D", TaskStatus.NOT_STARTED),
    ],
)
def test_explicit_route_is_kept_and_decides_c05_03(newres, route, scrutiny):
    result = _init(newres, context={"project": {"approval_route": route}})
    assert result.instance_state.variant_code == route
    assert _route(result) == route
    assert _state(result, "C05.03").status is scrutiny
    assert _state(result, "C05.04").status is TaskStatus.NOT_STARTED


def test_explicit_variant_code_is_stored_as_the_route(newres):
    result = _init(newres, variant_code="ROUTE_C")
    assert (result.instance_state.variant_code, _route(result)) == ("ROUTE_C", "ROUTE_C")
    assert _state(result, "C05.03").status is TaskStatus.NOT_STARTED


def test_invalid_route_is_rejected(newres):
    with pytest.raises(VariableValidationError):
        _init(newres, context={"project": {"approval_route": "ROUTE_Z"}})


def test_route_that_contradicts_the_variant_code_is_rejected(newres):
    with pytest.raises(VariableValidationError) as err:
        _init(newres, context=ROUTE_A, variant_code="ROUTE_C")
    assert err.value.code == "VARIANT_MISMATCH"


def test_matching_route_and_variant_code_are_accepted(newres):
    result = _init(newres, context=ROUTE_A, variant_code="ROUTE_A")
    assert _route(result) == "ROUTE_A"


# The workbook decides the route during the journey: the outcome rules of C02.09 (site
# assessment) set project.approval_route from three site facts and switch the variant.
SITE_FACTS = {
    "ROUTE_A": {"self_cert_eligible": True},
    "ROUTE_B": {"self_cert_eligible": False, "local_body_within_limits": True},
    "ROUTE_C": {
        "self_cert_eligible": False,
        "local_body_within_limits": False,
        "in_chennai_metropolitan_area": True,
    },
    "ROUTE_D": {
        "self_cert_eligible": False,
        "local_body_within_limits": False,
        "in_chennai_metropolitan_area": False,
    },
}
#: C05.03 (scrutiny) applies on every route except self-certification (applicability_rules)
SCRUTINY = {
    "ROUTE_A": TaskStatus.NOT_APPLICABLE,
    "ROUTE_B": TaskStatus.NOT_STARTED,
    "ROUTE_C": TaskStatus.NOT_STARTED,
    "ROUTE_D": TaskStatus.NOT_STARTED,
}


def _decide_route_at_c02_09(definition, start_context, facts):
    result = _predecessors_done(definition, _init(definition, context=start_context), "C02.09")
    result = _act(definition, result, TaskAction.START, "C02.09")
    return _act(definition, result, TaskAction.COMPLETE, "C02.09", context_updates=facts)


@pytest.mark.parametrize("route", sorted(SITE_FACTS))
def test_route_decided_at_c02_09_replaces_the_default_one(newres, route):
    """A case starts on the default ROUTE_D. When C02.09 decides the route, the variant,
    project.approval_route and the route-dependent task must all follow that decision."""
    after = _decide_route_at_c02_09(newres, {}, SITE_FACTS[route])
    assert _state(after, "C02.09").status is TaskStatus.COMPLETED
    assert after.instance_state.variant_code == route
    assert _route(after) == route
    assert _state(after, "C05.03").status is SCRUTINY[route]
    assert _state(after, "C05.04").status is TaskStatus.NOT_STARTED  # fee payment always applies


@pytest.mark.parametrize("route", ["ROUTE_B", "ROUTE_C", "ROUTE_D"])
def test_route_decided_at_c02_09_brings_back_a_task_the_first_route_left_out(newres, route):
    """Started as ROUTE_A (no scrutiny), then the site assessment says otherwise: C05.03
    must apply again, not stay left out."""
    start = {"project": {"approval_route": "ROUTE_A"}}
    assert _state(_init(newres, context=start), "C05.03").status is TaskStatus.NOT_APPLICABLE
    after = _decide_route_at_c02_09(newres, start, SITE_FACTS[route])
    assert (after.instance_state.variant_code, _route(after)) == (route, route)
    assert _state(after, "C05.03").status is TaskStatus.NOT_STARTED


# Not covered here, on purpose: changing project.approval_route through a plain
# context_updates (not through C02.09) changes the variable but leaves variant_code as it
# was. Whether that should be refused or should switch the variant is Developer 1's
# decision; no test fixes either answer.


# ------------------------------------------------------------------ repeat scope
def _units(result, task_id):
    return [t.instance_key for t in result.task_states if t.task_id == task_id]


def _repeated(definition, *, floor):
    return [
        r.task_id
        for r in definition.repeat_rules
        if (r.repeat_scope.strip().upper() == "PER_FLOOR") is floor
    ]


# OPEN DATASET QUESTION (not decided by these tests). The workbook says the non-floor
# repeated tasks are "created per trigger event" (deliveries, pours, payment milestones,
# NCRs, tickets, visits) or "one per seller / legal heir", but names no count or event
# source for any of them. Today the engine creates one placeholder unit of each when the
# case is created. One consequence: C08.09 "Stage QC & milestone release" exists and is
# READY on day 0, and completing it emits RELEASE_PAYMENT_MILESTONE with no earlier stage
# done. Whether these units should exist at creation, how many, and what C08.01-C08.03 and
# C08.09 must wait for, needs the dataset owner's confirmation. The tests below therefore
# check only the confirmed rule (num_floors counts PER_FLOOR tasks and nothing else) and
# deliberately assert nothing about how many non-floor units exist or whether any is
# actionable.
def test_num_floors_counts_only_per_floor_tasks(newres):
    result = _init(newres, context={"num_floors": 4})
    for task_id in _repeated(newres, floor=True):
        assert _units(result, task_id) == ["floor_1", "floor_2", "floor_3", "floor_4"], task_id
    others = _repeated(newres, floor=False)
    assert others  # PER_POUR, PER_DELIVERY, PER_PAYMENT_MILESTONE, PER_NCR, PER_TICKET, ...
    for task_id in others:
        assert not any(key and key.startswith("floor_") for key in _units(result, task_id)), task_id


def test_non_floor_units_are_the_same_whatever_the_floor_count(newres):
    one, many = _init(newres), _init(newres, context={"num_floors": 7})
    for task_id in _repeated(newres, floor=False):
        assert _units(one, task_id) == _units(many, task_id), task_id
    assert len(many.task_states) - len(one.task_states) == 6 * len(_repeated(newres, floor=True))


def test_num_floors_does_not_multiply_purchase_owners_or_heirs(purchase):
    one = _init(purchase, context={"property_type": "PLOT"})
    many = _init(purchase, context={"property_type": "PLOT", "num_floors": 5})
    for task_id in ("P03.01", "P09.05"):
        assert _units(many, task_id) == _units(one, task_id), task_id
    assert len(many.task_states) == len(one.task_states)


def test_a_repeat_rule_that_names_its_own_variable_uses_it(newres):
    """A non-floor scope is counted by the variable its own rule names, never num_floors."""
    rules = tuple(
        r.model_copy(update={"repeat_variable": "num_pours"}) if r.task_id == "C08.03" else r
        for r in newres.repeat_rules
    )
    definition = newres.model_copy(update={"repeat_rules": rules})
    result = _init(definition, context={"num_floors": 2, "num_pours": 3})
    assert _units(result, "C08.03") == ["pour_1", "pour_2", "pour_3"]
    # the other pour task names no variable: num_pours and num_floors leave it as it was
    assert _units(result, "C08.02") == _units(_init(newres), "C08.02")
    assert _units(result, "C07.07") == ["floor_1", "floor_2"]
    with pytest.raises(VariableValidationError) as err:
        _init(definition, context={"num_pours": 0})
    assert err.value.code == "REPEAT_COUNT_OUT_OF_RANGE"


# ------------------------------------------------------------------ purchase property type
PROPERTY_TYPES = ("PLOT", "INDIVIDUAL_HOUSE", "VILLA", "APARTMENT", "COMMERCIAL")


def test_property_types_offered_are_exactly_the_dataset_ones(purchase):
    spec = next(v for v in purchase.condition_variables if v.variable_name == "property_type")
    assert spec.is_required is True
    assert tuple(v.variant_code for v in purchase.variants) == PROPERTY_TYPES
    assert purchase.workflow.variant_variable == "property_type"


#: The property-type rules of the workbook (applicability_rules, WF_TN_PURCHASE), written
#: out by hand: the property types for which each task applies. A task applies for exactly
#: these types and is NOT_APPLICABLE for the others.
_BUILT = {"INDIVIDUAL_HOUSE", "VILLA", "APARTMENT", "COMMERCIAL"}
APPLIES_FOR = {
    "P02.03": {"PLOT"},
    "P02.04": _BUILT,
    "P02.05": {"APARTMENT"},
    "P02.06": {"COMMERCIAL"},
    "P04.01": {"PLOT", "INDIVIDUAL_HOUSE", "VILLA"},
    "P04.02": _BUILT,
    "P04.03": _BUILT,
    "P04.04": {"COMMERCIAL"},
    "P04.05": {"COMMERCIAL"},
    "P04.06": {"COMMERCIAL"},
    "P04.08": {"APARTMENT", "VILLA", "COMMERCIAL"},
    "P08.05": _BUILT,
    "P08.06": _BUILT,
    "P08.07": {"APARTMENT", "VILLA", "COMMERCIAL"},
}


def _left_out_by_variant(definition, variant):
    """Tasks the task_variants sheet does not include for ``variant``."""
    listed = {tv.task_id for tv in definition.task_variants}
    included = {
        tv.task_id
        for tv in definition.task_variants
        if tv.variant_code == variant and tv.is_included
    }
    return listed - included


@pytest.mark.parametrize("property_type", PROPERTY_TYPES)
def test_each_property_type_selects_its_variant_and_tasks(purchase, property_type):
    result = _init(purchase, context={"property_type": property_type})
    assert result.instance_state.variant_code == property_type
    assert result.instance_state.context_json["property_type"] == property_type
    assert _state(result, "P01.01").status_reason == "READY"

    # 1. every task with a property-type rule applies for its own types and no other
    for task_id, types in APPLIES_FOR.items():
        expected = TaskStatus.NOT_STARTED if property_type in types else TaskStatus.NOT_APPLICABLE
        assert _state(result, task_id).status is expected, (task_id, property_type)

    # 2. the task_variants sheet is honoured exactly: what it leaves out for this type is
    #    not applicable, and nothing else is reported as left out by the variant
    left_out = _left_out_by_variant(purchase, property_type)
    assert left_out, "every property type leaves some tasks out"
    for task_id in left_out:
        assert _state(result, task_id).status is TaskStatus.NOT_APPLICABLE, task_id
    by_variant = {t.task_id for t in result.task_states if t.status_reason == "EXCLUDED_BY_VARIANT"}
    assert by_variant and by_variant <= left_out
    # a task left out by the variant and not reported so either failed a rule as well or
    # is a remediation handler, which stays dormant until an exception needs it
    for task_id in left_out - by_variant:
        assert _state(result, task_id).status_reason in ("APPLICABILITY_RULE", "DORMANT"), task_id


def test_property_types_do_not_all_give_the_same_tasks(purchase):
    applicable = {
        pt: frozenset(
            t.task_id
            for t in _init(purchase, context={"property_type": pt}).task_states
            if t.status is TaskStatus.NOT_STARTED
        )
        for pt in PROPERTY_TYPES
    }
    assert len(set(applicable.values())) > 1
    assert all(len(tasks) > 30 for tasks in applicable.values())


def test_purchase_without_a_property_type_is_refused(purchase):
    with pytest.raises(VariableValidationError) as err:
        _init(purchase)
    assert err.value.variable == "property_type"


@pytest.mark.parametrize("bad", ["BUNGALOW", "plot ", "", 7])
def test_purchase_with_an_unsupported_property_type_is_refused(purchase, bad):
    with pytest.raises(VariableValidationError):
        _init(purchase, context={"property_type": bad})


def test_construction_does_not_need_a_property_type(newres):
    assert _init(newres).instance_state.current_status.value == "ACTIVE"
