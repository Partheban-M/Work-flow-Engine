"""Unit tests for workflow_engine.core.rule_evaluator (Step 2).

Sample data:
    * WF_TN_NEWRES   — approval route variants ROUTE_A (panchayat) .. ROUTE_D (CMDA),
                       special NOC, lead qualification, site-survey outcome rules.
    * WF_TN_PURCHASE — PLOT / APARTMENT / VILLA variants, loan, TDS, NRI seller rules.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from workflow_engine.core.contracts import (
    ActionCode,
    ApplicabilityRuleSpec,
    ConditionVariableSpec,
    GroupLogic,
    OutcomeRuleSpec,
    PhaseSpec,
    RuleOperator,
    TaskSpec,
    TaskStatus,
    TaskVariantSpec,
    VariantSpec,
    WorkflowDefinition,
    WorkflowSpec,
)
from workflow_engine.core.errors import (
    RuleSyntaxError,
    TaskNotFoundError,
    VariableValidationError,
    WorkflowDefinitionError,
    WorkflowEngineError,
)
from workflow_engine.core.rule_evaluator import (
    MISSING,
    ApplicabilityResult,
    OutcomeAction,
    coerce_value,
    compile_expression,
    determine_variant,
    evaluate_condition,
    evaluate_expression,
    evaluate_outcome_rules,
    evaluate_rule,
    evaluate_rule_group,
    evaluate_task_applicability,
    filter_tasks_for_variant,
    get_variable,
    is_task_in_variant,
    merge_context,
    parse_list_literal,
    rules_in_group,
    set_variable,
    validate_and_coerce_context,
)

pytestmark = pytest.mark.core

NR = {"workflow_id": "WF_TN_NEWRES", "workflow_version": "3"}
PU = {"workflow_id": "WF_TN_PURCHASE", "workflow_version": "3"}
ROUTES = '["ROUTE_A", "ROUTE_B", "ROUTE_C", "ROUTE_D"]'


# ======================================================================================
# Builders
# ======================================================================================


def _cv(name: str, data_type: str = "STRING", **kw: Any) -> ConditionVariableSpec:
    return ConditionVariableSpec(variable_name=name, data_type=data_type, **kw)


def _ar(
    scope: dict[str, str], rule_id: str, var: str, op: str, value: Any = None, **kw: Any
) -> ApplicabilityRuleSpec:
    return ApplicabilityRuleSpec(
        **scope, rule_id=rule_id, condition_variable=var, operator=op, condition_value=value, **kw
    )


def _or(scope: dict[str, str], rule_id: str, task_id: str, **kw: Any) -> OutcomeRuleSpec:
    return OutcomeRuleSpec(**scope, rule_id=rule_id, task_id=task_id, **kw)


def _tasks(scope: dict[str, str], phase_id: str, ids: list[str]) -> tuple[TaskSpec, ...]:
    return tuple(
        TaskSpec(**scope, phase_id=phase_id, task_id=t, task_name=t, sequence_no=i)
        for i, t in enumerate(ids, 1)
    )


NEWRES_VARIABLES = (
    _cv("project.approval_route", "ENUM", allowed_values=ROUTES, is_required=True),
    _cv("site.special_noc_required", "BOOLEAN", default_value="N"),
    _cv("lead.qualified", "BOOLEAN"),
    _cv("project.noc_status", "ENUM", allowed_values="NOT_REQUIRED|PENDING|RECEIVED"),
    _cv("plot_area_sqft", "NUMBER", is_required=True),
    _cv("num_floors", "INTEGER", default_value="1"),
    _cv("survey_date", "DATE"),
    _cv("task.outcome_code", "STRING"),
)

NEWRES_TASKS = [
    "NR_T001",  # site survey
    "NR_T010",  # panchayat approval        (ROUTE_A)
    "NR_T011",  # DTCP layout/plan approval (ROUTE_B/C/D)
    "NR_T012",  # CMDA planning permission  (ROUTE_D)
    "NR_T013",  # special NOC (fire / airport / heritage)
    "NR_T014",  # INIHOME qualified-lead onboarding
    "NR_T015",  # structural stability certificate (high-rise)
    "NR_T020",  # foundation
]


def build_newres(**overrides: Any) -> WorkflowDefinition:
    route_task = {
        "V_ROUTE_A": "NR_T010",
        "V_ROUTE_B": "NR_T011",
        "V_ROUTE_C": "NR_T011",
        "V_ROUTE_D": "NR_T012",
    }
    approval_tasks = {"NR_T010", "NR_T011", "NR_T012"}
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(
            **NR,
            workflow_name="New Residential Construction",
            region="TN",
            variant_group="APPROVAL_ROUTE",
            variant_variable="project.approval_route",
        ),
        phases=(PhaseSpec(**NR, phase_id="NR_P01", phase_name="Approvals", sequence_no=1),),
        tasks=_tasks(NR, "NR_P01", NEWRES_TASKS),
        variants=tuple(
            VariantSpec(
                **NR,
                variant_group="APPROVAL_ROUTE",
                variant_code=code,
                variant_name=code,
                selection_rule=f'project.approval_route == "{code[2:]}"',
                selection_priority=prio,
            )
            for code, prio in (
                ("V_ROUTE_D", 1),
                ("V_ROUTE_C", 2),
                ("V_ROUTE_B", 3),
                ("V_ROUTE_A", 4),
            )
        ),
        task_variants=tuple(
            TaskVariantSpec(**NR, variant_code=code, task_id=t, is_included=False)
            for code, keep in route_task.items()
            for t in sorted(approval_tasks - {keep})
        ),
        applicability_rules=(
            # DTCP approval only for routes B/C/D (JSON list literal)
            _ar(
                NR,
                "AR_NR_DTCP",
                "project.approval_route",
                "IN",
                '["ROUTE_B", "ROUTE_C", "ROUTE_D"]',
                target_task_id="NR_T011",
            ),
            # special NOC: ALL of (flag set, >= 3 floors)
            _ar(
                NR,
                "AR_NR_NOC_1",
                "site.special_noc_required",
                "IS_TRUE",
                rule_group_id="RG_NOC",
                group_logic="ALL",
                target_task_id="NR_T013",
            ),
            _ar(
                NR,
                "AR_NR_NOC_2",
                "num_floors",
                "GTE",
                "3",
                rule_group_id="RG_NOC",
                group_logic="ALL",
                target_task_id="NR_T013",
            ),
            # stability certificate: ANY of (>= 4 floors, plot > 10,000 sqft)
            _ar(
                NR,
                "AR_NR_STAB_1",
                "num_floors",
                "GTE",
                "4",
                rule_group_id="RG_STAB",
                group_logic="ANY",
                target_task_id="NR_T015",
            ),
            _ar(
                NR,
                "AR_NR_STAB_2",
                "plot_area_sqft",
                "GT",
                "10000",
                rule_group_id="RG_STAB",
                group_logic="ANY",
                target_task_id="NR_T015",
            ),
            # guard groups (no target task)
            _ar(NR, "AR_G_QUAL", "lead.qualified", "IS_TRUE", rule_group_id="G_QUALIFIED"),
            _ar(NR, "AR_G_NOC", "site.special_noc_required", "IS_TRUE", rule_group_id="G_NOC"),
        ),
        outcome_rules=(
            # priority 10: survey OK -> activate foundation
            _or(
                NR,
                "OR_FOUNDATION",
                "NR_T001",
                condition_seq=1,
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="SURVEY_OK",
                action_code="ACTIVATE",
                target_task_id="NR_T020",
                priority=10,
            ),
            # priority 1, two condition rows ANDed: survey OK AND special NOC required
            _or(
                NR,
                "OR_NOC_PENDING",
                "NR_T001",
                condition_seq=1,
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="SURVEY_OK",
                set_variable="project.noc_status",
                set_value="PENDING",
                priority=1,
            ),
            _or(
                NR,
                "OR_NOC_PENDING",
                "NR_T001",
                condition_seq=2,
                condition_variable="site.special_noc_required",
                operator="IS_TRUE",
            ),
            # priority 5: mark lead qualified, then guard on that same flag
            _or(
                NR,
                "OR_QUALIFY",
                "NR_T001",
                condition_seq=1,
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="SURVEY_OK",
                set_variable="lead.qualified",
                set_value="Y",
                guard_rule_group_id="G_QUALIFIED",
                action_code="ACTIVATE",
                target_task_id="NR_T014",
                priority=5,
            ),
            # priority 7: guarded on special NOC flag -> NOC task forced NOT_APPLICABLE when false
            _or(
                NR,
                "OR_NOC_TASK",
                "NR_T001",
                condition_seq=1,
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="SURVEY_OK",
                guard_rule_group_id="G_NOC",
                action_code="ACTIVATE",
                target_task_id="NR_T013",
                priority=7,
            ),
            # priority 0: survey failed -> cancel case
            _or(
                NR,
                "OR_SURVEY_FAIL",
                "NR_T001",
                condition_seq=1,
                condition_variable="task.outcome_code",
                operator="IN",
                condition_value="SURVEY_FAILED|SITE_DISPUTED",
                action_code="CANCEL_CASE",
                priority=0,
            ),
        ),
        condition_variables=NEWRES_VARIABLES,
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


PURCHASE_VARIABLES = (
    _cv(
        "property_type",
        "ENUM",
        allowed_values="PLOT|INDIVIDUAL_HOUSE|VILLA|APARTMENT|COMMERCIAL",
        is_required=True,
    ),
    _cv(
        "payment_mode",
        "ENUM",
        allowed_values='["SELF_FUNDED", "LOAN"]',
        default_value="SELF_FUNDED",
    ),
    _cv("property_value", "NUMBER", is_required=True),
    _cv("seller_residency", "ENUM", allowed_values="RESIDENT|NRI", default_value="RESIDENT"),
    _cv("title_status", "ENUM", allowed_values="UNKNOWN|CLEAR|DEFECTIVE"),
)

PURCHASE_TASKS = [
    "PU_T001",  # EC from TNREGINET
    "PU_T002",  # TNRERA registration check
    "PU_T003",  # home loan sanction
    "PU_T004",  # 1% TDS (Sec 194-IA) + Form 26QB
    "PU_T005",  # apartment association NOC
    "PU_T006",  # Sec 195 TDS for NRI seller
    "PU_T007",  # legal scrutiny & title opinion
    "PU_T008",  # FMB sketch / survey verification
]


def build_purchase(**overrides: Any) -> WorkflowDefinition:
    kwargs: dict[str, Any] = dict(
        workflow=WorkflowSpec(
            **PU,
            workflow_name="Purchase of Building & Plot",
            region="TN",
            variant_group="PROPERTY_TYPE",
            variant_variable="property_type",
        ),
        phases=(PhaseSpec(**PU, phase_id="PU_P01", phase_name="Due Diligence", sequence_no=1),),
        tasks=_tasks(PU, "PU_P01", PURCHASE_TASKS),
        variants=(
            VariantSpec(
                **PU,
                variant_group="PROPERTY_TYPE",
                variant_code="V_APARTMENT",
                variant_name="Apartment",
                selection_rule='property_type == "APARTMENT"',
                selection_priority=1,
            ),
            VariantSpec(
                **PU,
                variant_group="PROPERTY_TYPE",
                variant_code="V_VILLA",
                variant_name="Villa / House",
                selection_rule='property_type in ["VILLA", "INDIVIDUAL_HOUSE"]',
                selection_priority=2,
            ),
            VariantSpec(
                **PU,
                variant_group="PROPERTY_TYPE",
                variant_code="V_PLOT",
                variant_name="Plot",
                variant_value="PLOT",
                selection_priority=3,
            ),
        ),
        task_variants=(
            TaskVariantSpec(**PU, variant_code="V_PLOT", task_id="PU_T002", is_included=False),
            TaskVariantSpec(**PU, variant_code="V_PLOT", task_id="PU_T005", is_included=False),
            TaskVariantSpec(**PU, variant_code="V_VILLA", task_id="PU_T005", is_included=False),
            TaskVariantSpec(**PU, variant_code="V_APARTMENT", task_id="PU_T008", is_included=False),
        ),
        applicability_rules=(
            _ar(PU, "AR_PU_LOAN", "payment_mode", "EQ", "LOAN", target_task_id="PU_T003"),
            _ar(PU, "AR_PU_TDS", "property_value", "GTE", "5000000", target_task_id="PU_T004"),
            _ar(PU, "AR_PU_NRI", "seller_residency", "EQ", "NRI", target_task_id="PU_T006"),
            _ar(PU, "AR_G_TITLE", "title_status", "EQ", "CLEAR", rule_group_id="G_TITLE_CLEAR"),
        ),
        outcome_rules=(
            _or(
                PU,
                "OR_TITLE_CLEAR",
                "PU_T007",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="CLEAR_TITLE",
                set_variable="title_status",
                set_value="CLEAR",
                priority=1,
            ),
            _or(
                PU,
                "OR_LOAN",
                "PU_T007",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="CLEAR_TITLE",
                guard_rule_group_id="G_TITLE_CLEAR",
                action_code="ACTIVATE",
                target_task_id="PU_T003",
                priority=2,
            ),
            _or(
                PU,
                "OR_DEFECT",
                "PU_T007",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="TITLE_DEFECT",
                set_variable="title_status",
                set_value="DEFECTIVE",
                action_code="CANCEL_CASE",
                priority=1,
            ),
        ),
        condition_variables=PURCHASE_VARIABLES,
    )
    kwargs.update(overrides)
    return WorkflowDefinition(**kwargs)


@pytest.fixture(scope="module")
def newres() -> WorkflowDefinition:
    return build_newres()


@pytest.fixture(scope="module")
def purchase() -> WorkflowDefinition:
    return build_purchase()


def nr_ctx(**kw: Any) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "project": {"approval_route": "ROUTE_C"},
        "site": {"special_noc_required": False},
        "lead": {},
        "plot_area_sqft": "2400",
        "num_floors": 2,
    }
    ctx.update(kw)
    return ctx


def pu_ctx(**kw: Any) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "property_type": "APARTMENT",
        "payment_mode": "LOAN",
        "property_value": "7500000",
    }
    ctx.update(kw)
    return ctx


NR_SPECS = {v.variable_name: v for v in NEWRES_VARIABLES}
PU_SPECS = {v.variable_name: v for v in PURCHASE_VARIABLES}


# ======================================================================================
# 1. Context access, coercion & validation
# ======================================================================================


class TestDottedKeys:
    def test_nested_lookup(self) -> None:
        ctx = nr_ctx()
        assert get_variable(ctx, "project.approval_route") == "ROUTE_C"
        assert get_variable(ctx, "site.special_noc_required") is False

    def test_flat_key_takes_precedence(self) -> None:
        ctx = {"lead.qualified": True, "lead": {"qualified": False}}
        assert get_variable(ctx, "lead.qualified") is True

    def test_missing_is_sentinel_not_none(self) -> None:
        assert get_variable({"lead": {}}, "lead.qualified") is MISSING
        assert get_variable({"lead": None}, "lead.qualified") is MISSING
        assert get_variable({"x": None}, "x") is None
        assert not MISSING

    def test_set_nested_is_immutable(self) -> None:
        ctx = nr_ctx()
        out = set_variable(ctx, "project.noc_status", "PENDING")
        assert out["project"] == {"approval_route": "ROUTE_C", "noc_status": "PENDING"}
        assert "noc_status" not in ctx["project"] and out is not ctx

    def test_set_creates_nested_containers(self) -> None:
        out = set_variable({}, "task.outcome_code", "SURVEY_OK")
        assert out == {"task": {"outcome_code": "SURVEY_OK"}}
        assert set_variable({"docs": None}, "docs.a.b", 1) == {"docs": {"a": {"b": 1}}}

    def test_set_through_scalar_rejected(self) -> None:
        with pytest.raises(VariableValidationError, match="not a mapping"):
            set_variable({"docs": "N/A"}, "docs.plan_sanctioned", True)

    def test_default_lands_in_nested_path_and_is_not_shadowed(self) -> None:
        spec = ConditionVariableSpec(
            variable_name="docs.plan_sanctioned", data_type="BOOLEAN", default_value="N"
        )
        ctx = validate_and_coerce_context([spec], {})
        assert ctx == {"docs": {"plan_sanctioned": False}}
        updated = validate_and_coerce_context(
            [spec], merge_context(ctx, {"docs": {"plan_sanctioned": True}})
        )
        assert get_variable(updated, "docs.plan_sanctioned") is True

    def test_merge_context_is_deep_and_pure(self) -> None:
        base = {"docs": {"patta": True, "plan": False}, "num_floors": 2}
        out = merge_context(base, {"docs": {"plan": True}, "num_floors": 3, "site.zone": "R1"})
        assert out == {
            "docs": {"patta": True, "plan": True},
            "num_floors": 3,
            "site": {"zone": "R1"},
        }
        assert base == {"docs": {"patta": True, "plan": False}, "num_floors": 2}
        assert merge_context({"docs": {"a": 1}}, {"docs": None}) == {
            "docs": None
        }  # non-mapping replaces

    def test_set_existing_flat_key(self) -> None:
        out = set_variable({"lead.qualified": False, "lead": {}}, "lead.qualified", True)
        assert out["lead.qualified"] is True and out["lead"] == {}


class TestCoercion:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Y", True),
            ("yes", True),
            ("TRUE", True),
            ("1", True),
            (1, True),
            (True, True),
            ("N", False),
            ("off", False),
            ("0", False),
            (0, False),
            (False, False),
        ],
    )
    def test_boolean(self, raw: Any, expected: bool) -> None:
        assert coerce_value(raw, "BOOLEAN") is expected

    @pytest.mark.parametrize("raw", ["maybe", 2, None, "", [True]])
    def test_boolean_invalid(self, raw: Any) -> None:
        with pytest.raises(VariableValidationError):
            coerce_value(raw, "BOOLEAN", variable="lead.qualified")

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("7500000", Decimal("7500000")),
            ("75,00,000", Decimal("7500000")),
            (0.1, Decimal("0.1")),
            (12, Decimal("12")),
            ('"2400.50"', Decimal("2400.50")),
            (Decimal("1.10"), Decimal("1.10")),
        ],
    )
    def test_number_is_exact_decimal(self, raw: Any, expected: Decimal) -> None:
        out = coerce_value(raw, "NUMBER")
        assert isinstance(out, Decimal) and out == expected
        assert coerce_value(raw, "DECIMAL") == expected

    @pytest.mark.parametrize("raw", ["abc", True, "NaN", "Infinity", None, {}])
    def test_number_invalid(self, raw: Any) -> None:
        with pytest.raises(VariableValidationError) as exc:
            coerce_value(raw, "NUMBER", variable="property_value")
        assert exc.value.variable == "property_value"

    def test_integer(self) -> None:
        assert coerce_value("3", "INTEGER") == 3 and coerce_value(Decimal("4.0"), "INTEGER") == 4
        with pytest.raises(VariableValidationError, match="whole number"):
            coerce_value("2.5", "INTEGER")

    def test_date(self) -> None:
        assert coerce_value("2026-03-15", "DATE") == date(2026, 3, 15)
        assert coerce_value(date(2026, 3, 15), "DATE") == date(2026, 3, 15)
        with pytest.raises(VariableValidationError):
            coerce_value("15/03/2026", "DATE")

    def test_string_and_enum(self) -> None:
        assert coerce_value("  ROUTE_B ", "ENUM") == "ROUTE_B"
        assert coerce_value('"PLOT"', "STRING") == "PLOT"
        assert coerce_value(101, "STRING") == "101"
        with pytest.raises(VariableValidationError):
            coerce_value(True, "ENUM")

    def test_unknown_data_type(self) -> None:
        with pytest.raises(ValueError):
            coerce_value("x", "BLOB")


class TestListLiterals:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ('["ROUTE_B", "ROUTE_C", "ROUTE_D"]', ("ROUTE_B", "ROUTE_C", "ROUTE_D")),
            ("ROUTE_B|ROUTE_C", ("ROUTE_B", "ROUTE_C")),
            ("ROUTE_B, ROUTE_C", ("ROUTE_B", "ROUTE_C")),
            ("ROUTE_A", ("ROUTE_A",)),
            ("[1, 2.5]", (1, 2.5)),
            (["A", "B"], ("A", "B")),
            ("", ()),
            (None, ()),
        ],
    )
    def test_parse(self, raw: Any, expected: tuple[Any, ...]) -> None:
        assert parse_list_literal(raw) == expected

    @pytest.mark.parametrize("raw", ['["ROUTE_B", ', '["A", {"b": 1}]', '[["nested"]]'])
    def test_malformed(self, raw: str) -> None:
        with pytest.raises(RuleSyntaxError):
            parse_list_literal(raw)


class TestValidateContext:
    def test_newres_dotted_and_defaults(self) -> None:
        ctx = validate_and_coerce_context(
            NEWRES_VARIABLES,
            {
                "project": {"approval_route": "ROUTE_B"},
                "site": {},
                "lead": {"qualified": "yes"},
                "plot_area_sqft": "2400",
            },
        )
        assert ctx["project"]["approval_route"] == "ROUTE_B"
        assert ctx["site"]["special_noc_required"] is False  # default "N"
        assert ctx["lead"]["qualified"] is True
        assert ctx["plot_area_sqft"] == Decimal("2400")
        assert ctx["num_floors"] == 1  # default "1" coerced to INTEGER

    def test_accepts_definition(self, purchase: WorkflowDefinition) -> None:
        ctx = validate_and_coerce_context(
            purchase, {"property_type": "PLOT", "property_value": "3500000"}
        )
        assert ctx["payment_mode"] == "SELF_FUNDED" and ctx["seller_residency"] == "RESIDENT"
        assert ctx["property_value"] == Decimal("3500000")

    def test_input_not_mutated_and_unknown_vars_pass_through(self) -> None:
        raw = {"property_type": "VILLA", "property_value": "9000000", "buyer_name": "Arun"}
        ctx = validate_and_coerce_context(PURCHASE_VARIABLES, raw)
        assert raw["property_value"] == "9000000"
        assert ctx["buyer_name"] == "Arun"

    def test_missing_required(self) -> None:
        with pytest.raises(VariableValidationError, match="Required") as exc:
            validate_and_coerce_context(PURCHASE_VARIABLES, {"property_type": "PLOT"})
        assert (
            exc.value.variable == "property_value" and exc.value.code == "VARIABLE_VALIDATION_ERROR"
        )

    def test_missing_required_dotted(self) -> None:
        with pytest.raises(VariableValidationError) as exc:
            validate_and_coerce_context(NEWRES_VARIABLES, {"project": {}, "plot_area_sqft": 1000})
        assert exc.value.variable == "project.approval_route"

    def test_explicit_none_treated_as_missing(self) -> None:
        ctx = validate_and_coerce_context(PURCHASE_VARIABLES, pu_ctx(payment_mode=None))
        assert ctx["payment_mode"] == "SELF_FUNDED"

    def test_enum_not_allowed(self) -> None:
        with pytest.raises(VariableValidationError, match="not an allowed value") as exc:
            validate_and_coerce_context(PURCHASE_VARIABLES, pu_ctx(property_type="FARMHOUSE"))
        assert "APARTMENT" in exc.value.allowed_values  # type: ignore[operator]

    def test_enum_json_list_allowed_values(self) -> None:
        with pytest.raises(VariableValidationError):
            validate_and_coerce_context(PURCHASE_VARIABLES, pu_ctx(payment_mode="CASH"))

    def test_route_validation(self) -> None:
        with pytest.raises(VariableValidationError, match="ROUTE_Z"):
            validate_and_coerce_context(
                NEWRES_VARIABLES, nr_ctx(project={"approval_route": "ROUTE_Z"})
            )

    @pytest.mark.parametrize(
        ("override", "variable"),
        [
            ({"property_value": "seventy lakhs"}, "property_value"),
            ({"property_type": 42}, "property_type"),
        ],
    )
    def test_wrong_type(self, override: dict[str, Any], variable: str) -> None:
        with pytest.raises(VariableValidationError) as exc:
            validate_and_coerce_context(PURCHASE_VARIABLES, pu_ctx(**override))
        assert exc.value.variable == variable

    def test_wrong_boolean_dotted(self) -> None:
        with pytest.raises(VariableValidationError) as exc:
            validate_and_coerce_context(NEWRES_VARIABLES, nr_ctx(lead={"qualified": "perhaps"}))
        assert exc.value.variable == "lead.qualified"

    def test_invalid_default_is_reported(self) -> None:
        with pytest.raises(VariableValidationError):
            validate_and_coerce_context([_cv("x", "INTEGER", default_value="abc")], {})


# ======================================================================================
# 2. Conditions & safe expressions
# ======================================================================================


OPERATOR_CASES = [
    ("EQ", "property_type", "APARTMENT", True),
    ("EQ", "property_type", "VILLA", False),
    ("NEQ", "property_type", "PLOT", True),
    ("NEQ", "property_type", "APARTMENT", False),
    ("IN", "property_type", '["APARTMENT", "VILLA"]', True),
    ("IN", "property_type", "PLOT|VILLA", False),
    ("NOT_IN", "property_type", "PLOT|COMMERCIAL", True),
    ("NOT_IN", "property_type", '["APARTMENT"]', False),
    ("GT", "property_value", "7499999.99", True),
    ("GT", "property_value", "7500000", False),
    ("GTE", "property_value", "7500000", True),
    ("GTE", "property_value", "7500000.01", False),
    ("LT", "property_value", "7500000.01", True),
    ("LT", "property_value", "7500000", False),
    ("LTE", "property_value", "7500000", True),
    ("LTE", "property_value", "5000000", False),
    ("IS_TRUE", "loan_sanctioned", None, True),
    ("IS_TRUE", "nri_seller", None, False),
    ("IS_FALSE", "nri_seller", None, True),
    ("IS_FALSE", "loan_sanctioned", None, False),
]


class TestEvaluateCondition:
    CTX: dict[str, Any] = {
        "property_type": "APARTMENT",
        "property_value": Decimal("7500000"),
        "loan_sanctioned": True,
        "nri_seller": "N",
    }

    @pytest.mark.parametrize(("op", "var", "value", "expected"), OPERATOR_CASES)
    def test_all_operators(self, op: str, var: str, value: Any, expected: bool) -> None:
        assert evaluate_condition(var, op, value, self.CTX) is expected

    def test_every_operator_is_covered(self) -> None:
        assert {c[0] for c in OPERATOR_CASES} == {o.value for o in RuleOperator}

    def test_json_route_list_on_dotted_variable(self) -> None:
        ctx = nr_ctx()
        assert evaluate_condition(
            "project.approval_route", "IN", '["ROUTE_B", "ROUTE_C", "ROUTE_D"]', ctx
        )
        assert not evaluate_condition(
            "project.approval_route",
            "IN",
            '["ROUTE_B", "ROUTE_C", "ROUTE_D"]',
            nr_ctx(project={"approval_route": "ROUTE_A"}),
        )

    def test_numeric_string_compared_as_decimal(self) -> None:
        # unvalidated context: "75,00,000" vs 5000000 still compares numerically when typed
        ctx = {"property_value": "7500000"}
        assert evaluate_condition("property_value", "GTE", "5000000", ctx, variables=PU_SPECS)
        assert evaluate_condition(
            "property_value", "GT", 5000000, ctx
        )  # inferred from number operand
        assert evaluate_condition("v", "EQ", "0.30", {"v": Decimal("0.1") + Decimal("0.2")})

    def test_spec_typing_applies_to_both_sides(self) -> None:
        ctx = {"site": {"special_noc_required": "Y"}}
        assert evaluate_condition(
            "site.special_noc_required", "EQ", "TRUE", ctx, variables=NR_SPECS
        )
        assert evaluate_condition(
            "num_floors", "IN", "3|4|5", {"num_floors": "4"}, variables=NR_SPECS
        )

    def test_quoted_scalar_operand(self) -> None:
        assert evaluate_condition("property_type", "EQ", '"APARTMENT"', self.CTX)

    def test_case_sensitive_strings(self) -> None:
        assert not evaluate_condition("property_type", "EQ", "apartment", self.CTX)

    def test_bool_never_equals_number(self) -> None:
        assert not evaluate_condition("flag", "EQ", 1, {"flag": True})

    def test_list_valued_variable_in(self) -> None:
        ctx = {"amenities": ["LIFT", "GENERATOR"]}
        assert evaluate_condition("amenities", "IN", "GENERATOR|POOL", ctx)
        assert evaluate_condition("amenities", "NOT_IN", "POOL", ctx)

    @pytest.mark.parametrize(
        ("op", "expected"),
        [(o.value, o in (RuleOperator.NEQ, RuleOperator.NOT_IN)) for o in RuleOperator],
    )
    def test_missing_variable_semantics(self, op: str, expected: bool) -> None:
        assert evaluate_condition("lead.qualified", op, "X", {"lead": {}}) is expected
        assert evaluate_condition("x", op, "X", {"x": None}) is expected

    def test_missing_variable_strict(self) -> None:
        with pytest.raises(VariableValidationError, match="missing"):
            evaluate_condition("lead.qualified", "EQ", "X", {}, strict=True)

    def test_ordering_non_numeric_against_number_raises(self) -> None:
        with pytest.raises(VariableValidationError):
            evaluate_condition("property_type", "GT", 5, self.CTX)

    @pytest.mark.parametrize("op", ["GT", "GTE", "LT", "LTE"])
    def test_ordering_two_untyped_strings_rejected(self, op: str) -> None:
        with pytest.raises(
            VariableValidationError, match="requires two numbers or two dates"
        ) as exc:
            evaluate_condition("property_type", op, "5", self.CTX)
        assert exc.value.details["variable"] == "property_type"

    @pytest.mark.parametrize(
        ("actual", "value"),
        [
            ("1200", "1000"),  # numeric-looking strings, but no declared type
            ("2026-01-05", "2026-01-01"),  # ISO dates as strings, no declared type
            (True, "0"),  # booleans are not ordered
            (date(2026, 1, 5), 5),  # date vs number
            (["A"], "B"),
        ],
    )
    def test_ordering_needs_numbers_or_dates(self, actual: Any, value: Any) -> None:
        with pytest.raises(VariableValidationError):
            evaluate_condition("x", "GT", value, {"x": actual})

    @pytest.mark.parametrize(
        ("actual", "op", "value", "expected"),
        [
            (1200, "GT", "1000", True),  # number vs numeric literal
            ("1200", "GT", 1000, True),  # numeric string vs real number
            (Decimal("99.50"), "LTE", "99.5", True),
            (date(2026, 1, 5), "GT", "2026-01-01", True),  # date vs ISO literal
            (date(2026, 1, 5), "LT", date(2026, 1, 5), False),
        ],
    )
    def test_ordering_numbers_and_dates(
        self, actual: Any, op: str, value: Any, expected: bool
    ) -> None:
        assert evaluate_condition("x", op, value, {"x": actual}) is expected

    def test_declared_type_makes_string_context_orderable(self) -> None:
        specs = {
            "plot_area_sqft": ConditionVariableSpec(
                variable_name="plot_area_sqft", data_type="INTEGER"
            )
        }
        assert evaluate_condition(
            "plot_area_sqft", "GT", "10000", {"plot_area_sqft": "12000"}, variables=specs
        )

    @pytest.mark.parametrize(
        "expr", ['"b" > "a"', 'name < "Z"', "flag >= 1", 'd > "2026-01-01" and False']
    )
    def test_expression_ordering_on_strings_rejected(self, expr: str) -> None:
        ctx = {"name": "Ravi", "flag": True, "d": "2026-02-01"}
        with pytest.raises(VariableValidationError):
            evaluate_expression(expr, ctx)

    def test_expression_ordering_on_numbers_and_dates(self) -> None:
        ctx = {"floors": 3, "visit": date(2026, 2, 1)}
        assert evaluate_expression('floors >= 3 and visit > "2026-01-31"', ctx) is True

    def test_is_true_on_non_boolean_raises(self) -> None:
        with pytest.raises(VariableValidationError):
            evaluate_condition("property_type", "IS_TRUE", None, self.CTX)

    def test_comparison_operator_needs_value(self) -> None:
        with pytest.raises(RuleSyntaxError):
            evaluate_condition("property_value", "GTE", None, self.CTX)

    def test_unknown_operator(self) -> None:
        with pytest.raises(ValueError):
            evaluate_condition("property_type", "LIKE", "APT%", self.CTX)

    def test_evaluate_rule_attaches_rule_id(self) -> None:
        rule = _ar(PU, "AR_BAD", "property_type", "IN", '["APARTMENT", ')
        with pytest.raises(RuleSyntaxError) as exc:
            evaluate_rule(rule, self.CTX)
        assert exc.value.rule_id == "AR_BAD"

    def test_unconditional_outcome_row(self) -> None:
        assert evaluate_rule(_or(PU, "OR", "PU_T001"), {}) is True


class TestRuleGroups:
    ALL_ROWS = (
        _ar(NR, "R1", "site.special_noc_required", "IS_TRUE", rule_group_id="G", group_logic="ALL"),
        _ar(NR, "R2", "num_floors", "GTE", "3", rule_group_id="G", group_logic="ALL"),
    )
    ANY_ROWS = tuple(r.model_copy(update={"group_logic": GroupLogic.ANY}) for r in ALL_ROWS)

    @pytest.mark.parametrize(
        ("noc", "floors", "all_expected", "any_expected"),
        [
            (True, 3, True, True),
            (True, 2, False, True),
            (False, 5, False, True),
            (False, 1, False, False),
        ],
    )
    def test_all_vs_any(
        self, noc: bool, floors: int, all_expected: bool, any_expected: bool
    ) -> None:
        ctx = {"site": {"special_noc_required": noc}, "num_floors": floors}
        assert evaluate_rule_group(self.ALL_ROWS, None, ctx) is all_expected
        assert evaluate_rule_group(self.ANY_ROWS, None, ctx) is any_expected
        assert evaluate_rule_group(self.ALL_ROWS, "ANY", ctx) is any_expected  # explicit override

    def test_empty_group_is_true(self) -> None:
        assert evaluate_rule_group((), "ALL", {}) and evaluate_rule_group((), "ANY", {})

    def test_rows_disagree_on_logic(self) -> None:
        with pytest.raises(WorkflowDefinitionError, match="group_logic"):
            evaluate_rule_group((self.ALL_ROWS[0], self.ANY_ROWS[1]), None, {})

    def test_rules_in_group(self, newres: WorkflowDefinition) -> None:
        assert [r.rule_id for r in rules_in_group(newres, "RG_NOC")] == [
            "AR_NR_NOC_1",
            "AR_NR_NOC_2",
        ]
        with pytest.raises(WorkflowDefinitionError, match="G_UNKNOWN"):
            rules_in_group(newres, "G_UNKNOWN")


class TestExpressions:
    @pytest.mark.parametrize(
        ("expr", "expected"),
        [
            ('project.approval_route in ["ROUTE_B", "ROUTE_C", "ROUTE_D"]', True),
            ('project.approval_route == "ROUTE_C" and not site.special_noc_required', True),
            ('project.approval_route == "ROUTE_A" or num_floors >= 2', True),
            ('project.approval_route == "ROUTE_A" or num_floors > 2', False),
            ("not (num_floors < 2 or site.special_noc_required)", True),
            ("1000 < plot_area_sqft <= 2400", True),
            ("1000 < plot_area_sqft < 2400", False),
            ('project.approval_route not in ("ROUTE_A", "ROUTE_B")', True),
            ("lead.qualified", False),  # missing -> falsy
            ("lead.qualified == None", True),
            ("num_floors != -1", True),
            ("plot_area_sqft == 2400.0", True),
            ('"ROUTE" in project.approval_route', True),
            ("True and not False", True),
        ],
    )
    def test_composite(self, expr: str, expected: bool) -> None:
        assert evaluate_expression(expr, nr_ctx()) is expected

    def test_short_circuit_and_or(self) -> None:
        # right side would raise (ordering a string vs number) but is never evaluated
        ctx = {"a": False, "s": "x"}
        assert evaluate_expression("a and s > 5", ctx) is False
        assert evaluate_expression("not a or s > 5", ctx) is True

    def test_compiled_expression_is_cached_and_reports_variables(self) -> None:
        c1 = compile_expression('project.approval_route == "ROUTE_D" or lead.qualified')
        assert c1 is compile_expression('project.approval_route == "ROUTE_D" or lead.qualified')
        assert c1.variables == {"project.approval_route", "lead.qualified"}
        assert c1.evaluate({"lead": {"qualified": "Y"}}) is True

    @pytest.mark.parametrize(
        "expr",
        [
            "__import__('os').system('dir')",
            "__import__('os')",
            "open('secrets.txt')",
            "eval('1')",
            "len(x) > 1",
            "property_type.upper() == 'PLOT'",
            "().__class__.__bases__",
            "x.__class__",
            "project._private",
            "_hidden == 1",
            "x[0] == 1",
            "ctx['project'] == 1",
            "a + 1 > 2",
            "a * 2",
            "a if b else c",
            "lambda: 1",
            "[y for y in z]",
            "{'a': 1}",
            "{1, 2}",
            "f'{a}'",
            "a := 1",
            "a is None",
            "-a",
            "[[1], [2]]",
            "b'bytes' == a",
            "...",
            "",
            "   ",
            "a ==",
            "x" * 2001,
        ],
    )
    def test_unsafe_or_invalid_rejected(self, expr: str) -> None:
        with pytest.raises(RuleSyntaxError) as exc:
            compile_expression(expr)
        assert isinstance(exc.value, WorkflowEngineError) and exc.value.code == "RULE_SYNTAX_ERROR"

    def test_rejection_reports_node_type(self) -> None:
        with pytest.raises(RuleSyntaxError) as exc:
            compile_expression("__import__('os')")
        assert exc.value.node_type == "Call"
        with pytest.raises(RuleSyntaxError) as exc:
            compile_expression("x[0] == 1")
        assert exc.value.node_type == "Subscript"
        with pytest.raises(RuleSyntaxError) as exc:
            compile_expression("'abc'.upper")
        assert exc.value.node_type == "Constant"

    def test_dotted_name_never_uses_getattr(self) -> None:
        class Obj:
            approval_route = "ROUTE_D"

        # object attributes are NOT reachable; only mapping keys are
        assert (
            evaluate_expression('project.approval_route == "ROUTE_D"', {"project": Obj()}) is False
        )

    def test_node_limit(self) -> None:
        with pytest.raises(RuleSyntaxError, match="nodes"):
            compile_expression(" or ".join(f"v{i} == {i}" for i in range(120)))


# ======================================================================================
# 3. Variants & task applicability
# ======================================================================================


class TestVariants:
    @pytest.mark.parametrize("route", ["ROUTE_A", "ROUTE_B", "ROUTE_C", "ROUTE_D"])
    def test_newres_route_variants(self, newres: WorkflowDefinition, route: str) -> None:
        assert determine_variant(newres, nr_ctx(project={"approval_route": route})) == f"V_{route}"

    @pytest.mark.parametrize(
        ("ptype", "variant"),
        [
            ("APARTMENT", "V_APARTMENT"),
            ("VILLA", "V_VILLA"),
            ("INDIVIDUAL_HOUSE", "V_VILLA"),
            ("PLOT", "V_PLOT"),
        ],
    )
    def test_purchase_property_variants(
        self, purchase: WorkflowDefinition, ptype: str, variant: str
    ) -> None:
        assert determine_variant(purchase, pu_ctx(property_type=ptype)) == variant

    def test_no_match_returns_none(self, purchase: WorkflowDefinition) -> None:
        assert determine_variant(purchase, pu_ctx(property_type="COMMERCIAL")) is None

    def test_selection_priority_wins_over_input_order(self, purchase: WorkflowDefinition) -> None:
        # both rules match "APARTMENT"; the lower selection_priority wins regardless of row order
        catch_all = VariantSpec(
            **PU,
            variant_group="PROPERTY_TYPE",
            variant_code="V_ANY_BUILT",
            variant_name="Any",
            selection_rule='property_type != "PLOT"',
            selection_priority=0,
        )
        d = build_purchase(variants=(*purchase.variants, catch_all), task_variants=())
        assert determine_variant(d, pu_ctx()) == "V_ANY_BUILT"
        d2 = build_purchase(
            variants=(*purchase.variants, catch_all.model_copy(update={"selection_priority": 9})),
            task_variants=(),
        )
        assert determine_variant(d2, pu_ctx()) == "V_APARTMENT"
        assert determine_variant(d2, pu_ctx(property_type="COMMERCIAL")) == "V_ANY_BUILT"

    def test_explicit_variant_in_context_wins(self, newres: WorkflowDefinition) -> None:
        assert determine_variant(newres, nr_ctx(variant_code="V_ROUTE_A")) == "V_ROUTE_A"

    def test_explicit_unknown_variant_rejected(self, newres: WorkflowDefinition) -> None:
        with pytest.raises(VariableValidationError, match="V_ROUTE_Z"):
            determine_variant(newres, nr_ctx(variant_code="V_ROUTE_Z"))

    def test_variants_of_other_group_ignored(self, purchase: WorkflowDefinition) -> None:
        other = VariantSpec(
            **PU,
            variant_group="FUNDING",
            variant_code="V_LOAN",
            variant_name="Loan",
            selection_rule="True",
            selection_priority=-1,
        )
        assert (
            determine_variant(build_purchase(variants=(*purchase.variants, other)), pu_ctx())
            == "V_APARTMENT"
        )

    def test_bad_selection_rule_reports_variant(self, purchase: WorkflowDefinition) -> None:
        bad = VariantSpec(
            **PU,
            variant_group="PROPERTY_TYPE",
            variant_code="V_BAD",
            variant_name="Bad",
            selection_rule="property_type.lower() == 'plot'",
            selection_priority=0,
        )
        with pytest.raises(RuleSyntaxError) as exc:
            determine_variant(build_purchase(variants=(*purchase.variants, bad)), pu_ctx())
        assert exc.value.rule_id == "V_BAD"

    def test_no_variants_defined(self, purchase: WorkflowDefinition) -> None:
        assert determine_variant(build_purchase(variants=(), task_variants=()), pu_ctx()) is None

    def test_filter_tasks_for_variant(
        self, purchase: WorkflowDefinition, newres: WorkflowDefinition
    ) -> None:
        plot = [t.task_id for t in filter_tasks_for_variant(purchase, "V_PLOT")]
        assert "PU_T002" not in plot and "PU_T005" not in plot and "PU_T008" in plot
        apt = [t.task_id for t in filter_tasks_for_variant(purchase, "V_APARTMENT")]
        assert "PU_T005" in apt and "PU_T008" not in apt
        assert len(filter_tasks_for_variant(purchase, None)) == len(PURCHASE_TASKS)
        route_a = [t.task_id for t in filter_tasks_for_variant(newres, "V_ROUTE_A")]
        assert "NR_T010" in route_a and "NR_T011" not in route_a and "NR_T012" not in route_a

    def test_is_task_in_variant(self, purchase: WorkflowDefinition) -> None:
        assert not is_task_in_variant(purchase, "PU_T002", "V_PLOT")
        assert is_task_in_variant(purchase, "PU_T002", "V_APARTMENT")  # no row -> included
        assert is_task_in_variant(purchase, "PU_T002", None)


class TestTaskApplicability:
    @pytest.mark.parametrize(
        ("route", "panchayat", "dtcp", "cmda"),
        [
            ("ROUTE_A", True, False, False),
            ("ROUTE_B", False, True, False),
            ("ROUTE_C", False, True, False),
            ("ROUTE_D", False, False, True),
        ],
    )
    def test_newres_approval_tasks_by_route(
        self, newres: WorkflowDefinition, route: str, panchayat: bool, dtcp: bool, cmda: bool
    ) -> None:
        ctx = nr_ctx(project={"approval_route": route})
        got = {
            t: evaluate_task_applicability(newres, t, ctx).is_applicable
            for t in ("NR_T010", "NR_T011", "NR_T012")
        }
        assert got == {"NR_T010": panchayat, "NR_T011": dtcp, "NR_T012": cmda}

    def test_variant_exclusion_sets_not_applicable(self, purchase: WorkflowDefinition) -> None:
        res = evaluate_task_applicability(purchase, "PU_T002", pu_ctx(property_type="PLOT"))
        assert isinstance(res, ApplicabilityResult)
        assert res.is_applicable is False
        assert res.resulting_status is TaskStatus.NOT_APPLICABLE
        assert res.variant_code == "V_PLOT" and "V_PLOT" in (res.reason or "")

    def test_rule_failure_sets_when_false_status(self, purchase: WorkflowDefinition) -> None:
        res = evaluate_task_applicability(purchase, "PU_T003", pu_ctx(payment_mode="SELF_FUNDED"))
        assert not res.is_applicable and res.resulting_status is TaskStatus.NOT_APPLICABLE
        assert res.failed_rule_group_ids == ("AR_PU_LOAN",)

    def test_custom_when_false_status(self, purchase: WorkflowDefinition) -> None:
        rules = tuple(
            r.model_copy(update={"when_false_status": TaskStatus.BLOCKED})
            if r.rule_id == "AR_PU_LOAN"
            else r
            for r in purchase.applicability_rules
        )
        d = build_purchase(applicability_rules=rules)
        assert evaluate_task_applicability(
            d, "PU_T003", pu_ctx(payment_mode="SELF_FUNDED")
        ).resulting_status is (TaskStatus.BLOCKED)

    def test_applicable_result(self, purchase: WorkflowDefinition) -> None:
        res = evaluate_task_applicability(purchase, "PU_T004", pu_ctx())
        assert (
            res.is_applicable and res.resulting_status is None and res.failed_rule_group_ids == ()
        )
        assert res.variant_code == "V_APARTMENT"

    @pytest.mark.parametrize(
        ("value", "applicable"), [("4999999.99", False), ("5000000", True), ("12000000", True)]
    )
    def test_tds_threshold(
        self, purchase: WorkflowDefinition, value: str, applicable: bool
    ) -> None:
        ctx = validate_and_coerce_context(purchase, pu_ctx(property_value=value))
        assert evaluate_task_applicability(purchase, "PU_T004", ctx).is_applicable is applicable

    @pytest.mark.parametrize(("residency", "applicable"), [("NRI", True), ("RESIDENT", False)])
    def test_nri_seller(
        self, purchase: WorkflowDefinition, residency: str, applicable: bool
    ) -> None:
        assert evaluate_task_applicability(
            purchase, "PU_T006", pu_ctx(seller_residency=residency)
        ).is_applicable is (applicable)

    def test_missing_variable_makes_rule_false(self, purchase: WorkflowDefinition) -> None:
        # seller_residency absent and context not validated -> EQ NRI is False
        assert not evaluate_task_applicability(purchase, "PU_T006", pu_ctx()).is_applicable

    @pytest.mark.parametrize(
        ("noc", "floors", "applicable"), [(True, 3, True), (True, 2, False), (False, 5, False)]
    )
    def test_all_group(
        self, newres: WorkflowDefinition, noc: bool, floors: int, applicable: bool
    ) -> None:
        ctx = nr_ctx(site={"special_noc_required": noc}, num_floors=floors)
        res = evaluate_task_applicability(newres, "NR_T013", ctx)
        assert res.is_applicable is applicable
        if not applicable:
            assert res.failed_rule_group_ids == ("RG_NOC",)

    @pytest.mark.parametrize(
        ("floors", "area", "applicable"),
        [(4, "2400", True), (2, "12000", True), (2, "2400", False)],
    )
    def test_any_group(
        self, newres: WorkflowDefinition, floors: int, area: str, applicable: bool
    ) -> None:
        ctx = nr_ctx(num_floors=floors, plot_area_sqft=area)
        assert evaluate_task_applicability(newres, "NR_T015", ctx).is_applicable is applicable

    def test_multiple_groups_are_anded(self, newres: WorkflowDefinition) -> None:
        extra = _ar(
            NR,
            "AR_NR_ROUTE_D_ONLY",
            "project.approval_route",
            "EQ",
            "ROUTE_D",
            target_task_id="NR_T015",
        )
        d = build_newres(applicability_rules=(*newres.applicability_rules, extra))
        ctx = nr_ctx(num_floors=5)  # RG_STAB passes, route group fails (ROUTE_C)
        res = evaluate_task_applicability(d, "NR_T015", ctx)
        assert not res.is_applicable and res.failed_rule_group_ids == ("AR_NR_ROUTE_D_ONLY",)

    def test_task_without_rules_is_applicable(self, newres: WorkflowDefinition) -> None:
        assert evaluate_task_applicability(newres, "NR_T020", nr_ctx()).is_applicable

    def test_explicit_variant_code_argument(self, purchase: WorkflowDefinition) -> None:
        res = evaluate_task_applicability(purchase, "PU_T002", pu_ctx(), variant_code="V_PLOT")
        assert not res.is_applicable and res.variant_code == "V_PLOT"

    def test_unknown_task(self, purchase: WorkflowDefinition) -> None:
        with pytest.raises(TaskNotFoundError):
            evaluate_task_applicability(purchase, "PU_T999", pu_ctx())

    def test_strict_mode_raises_on_missing(self, purchase: WorkflowDefinition) -> None:
        with pytest.raises(VariableValidationError):
            evaluate_task_applicability(purchase, "PU_T006", pu_ctx(), strict=True)


# ======================================================================================
# 4. Outcome rules
# ======================================================================================


def _survey(
    newres: WorkflowDefinition, outcome: str = "SURVEY_OK", **ctx: Any
) -> tuple[OutcomeAction, ...]:
    base = validate_and_coerce_context(newres, nr_ctx(**ctx))
    return evaluate_outcome_rules(newres, "NR_T001", {**base, "task": {"outcome_code": outcome}})


class TestOutcomeRules:
    def test_all_matching_rules_run_in_priority_order(self, newres: WorkflowDefinition) -> None:
        actions = _survey(newres, site={"special_noc_required": True}, num_floors=3)
        assert [a.rule_id for a in actions] == [
            "OR_NOC_PENDING",
            "OR_QUALIFY",
            "OR_NOC_TASK",
            "OR_FOUNDATION",
        ]
        assert [a.priority for a in actions] == [1, 5, 7, 10]

    def test_not_first_match(self, newres: WorkflowDefinition) -> None:
        actions = _survey(newres)
        executed = [a.target_task_id for a in actions if a.should_execute_action]
        assert executed == ["NR_T014", "NR_T020"]  # qualify + foundation, both run

    def test_input_row_order_does_not_matter(self, newres: WorkflowDefinition) -> None:
        shuffled = build_newres(outcome_rules=tuple(reversed(newres.outcome_rules)))
        assert [a.rule_id for a in _survey(shuffled, site={"special_noc_required": True})] == [
            a.rule_id for a in _survey(newres, site={"special_noc_required": True})
        ]

    def test_priority_ties_broken_by_rule_id(self, purchase: WorkflowDefinition) -> None:
        rules = (
            _or(
                PU, "OR_B", "PU_T001", action_code="ACTIVATE", target_task_id="PU_T002", priority=1
            ),
            _or(
                PU, "OR_A", "PU_T001", action_code="ACTIVATE", target_task_id="PU_T003", priority=1
            ),
        )
        d = build_purchase(outcome_rules=rules)
        assert [a.rule_id for a in evaluate_outcome_rules(d, "PU_T001", pu_ctx())] == [
            "OR_A",
            "OR_B",
        ]

    def test_multi_row_condition_seq_is_anded(self, newres: WorkflowDefinition) -> None:
        # OR_NOC_PENDING = (outcome == SURVEY_OK) AND (special_noc_required)
        with_noc = {a.rule_id for a in _survey(newres, site={"special_noc_required": True})}
        without_noc = {a.rule_id for a in _survey(newres, site={"special_noc_required": False})}
        failed = {
            a.rule_id for a in _survey(newres, "SURVEY_FAILED", site={"special_noc_required": True})
        }
        assert "OR_NOC_PENDING" in with_noc
        assert "OR_NOC_PENDING" not in without_noc
        assert "OR_NOC_PENDING" not in failed

    def test_multi_row_action_fields_merged(self, newres: WorkflowDefinition) -> None:
        action = next(
            a
            for a in _survey(newres, site={"special_noc_required": True})
            if a.rule_id == "OR_NOC_PENDING"
        )
        assert action.set_variable == "project.noc_status" and action.set_value == "PENDING"
        assert action.priority == 1  # carried by the condition_seq=1 row; seq=2 row left blank

    def test_multi_row_conflicting_fields_rejected(self, newres: WorkflowDefinition) -> None:
        bad = (
            _or(
                NR,
                "OR_X",
                "NR_T001",
                condition_seq=1,
                action_code="ACTIVATE",
                target_task_id="NR_T013",
            ),
            _or(
                NR,
                "OR_X",
                "NR_T001",
                condition_seq=2,
                action_code="ACTIVATE",
                target_task_id="NR_T014",
            ),
        )
        with pytest.raises(WorkflowDefinitionError, match="target_task_id"):
            evaluate_outcome_rules(build_newres(outcome_rules=bad), "NR_T001", nr_ctx())

    def test_multi_row_conflicting_priority_rejected(self, newres: WorkflowDefinition) -> None:
        bad = (
            _or(NR, "OR_X", "NR_T001", condition_seq=1, priority=2),
            _or(NR, "OR_X", "NR_T001", condition_seq=2, priority=3),
        )
        with pytest.raises(WorkflowDefinitionError, match="priority"):
            evaluate_outcome_rules(build_newres(outcome_rules=bad), "NR_T001", nr_ctx())

    def test_set_variable_typed_and_visible_to_later_rules(
        self, newres: WorkflowDefinition
    ) -> None:
        actions = _survey(newres, site={"special_noc_required": True})
        by_id = {a.rule_id: a for a in actions}
        # OR_QUALIFY sets lead.qualified="Y" -> BOOLEAN True (typed via condition_variables)
        assert by_id["OR_QUALIFY"].set_value is True
        assert by_id["OR_QUALIFY"].updated_context["lead"]["qualified"] is True
        # earlier OR_NOC_PENDING (priority 1) change is carried into every later snapshot
        for rid in ("OR_QUALIFY", "OR_NOC_TASK", "OR_FOUNDATION"):
            assert by_id[rid].updated_context["project"]["noc_status"] == "PENDING"
        assert by_id["OR_FOUNDATION"].updated_context["lead"]["qualified"] is True

    def test_set_variable_applied_before_own_guard(self, newres: WorkflowDefinition) -> None:
        # lead.qualified is absent before the run; OR_QUALIFY sets it, then its guard
        # G_QUALIFIED (lead.qualified IS_TRUE) passes against the updated context.
        action = next(a for a in _survey(newres) if a.rule_id == "OR_QUALIFY")
        assert action.guard_rule_group_id == "G_QUALIFIED"
        assert action.guard_passed is True and action.should_execute_action
        assert not action.forced_not_applicable

    def test_earlier_set_variable_feeds_later_guard(self, newres: WorkflowDefinition) -> None:
        extra = (
            _or(
                NR,
                "OR_SET_NOC",
                "NR_T001",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="SURVEY_OK",
                set_variable="site.special_noc_required",
                set_value="Y",
                priority=6,
            ),
        )
        d = build_newres(outcome_rules=(*newres.outcome_rules, *extra))
        # special_noc_required starts False; OR_SET_NOC (6) flips it before OR_NOC_TASK's (7) guard
        action = next(a for a in _survey(d) if a.rule_id == "OR_NOC_TASK")
        assert action.guard_passed is True and not action.forced_not_applicable

    def test_matching_uses_context_before_any_rule_ran(self, newres: WorkflowDefinition) -> None:
        # OR_NOC_PENDING's seq-2 condition needs special_noc_required; OR_SET_NOC (priority 0)
        # sets it, but matching is decided on the original context, so OR_NOC_PENDING does not run.
        extra = (
            _or(
                NR,
                "OR_SET_NOC",
                "NR_T001",
                condition_variable="task.outcome_code",
                operator="EQ",
                condition_value="SURVEY_OK",
                set_variable="site.special_noc_required",
                set_value="Y",
                priority=0,
            ),
        )
        d = build_newres(outcome_rules=(*newres.outcome_rules, *extra))
        assert "OR_NOC_PENDING" not in {a.rule_id for a in _survey(d)}

    def test_guard_false_forces_target_not_applicable(self, newres: WorkflowDefinition) -> None:
        action = next(a for a in _survey(newres) if a.rule_id == "OR_NOC_TASK")
        assert action.guard_passed is False
        assert action.forced_not_applicable is True
        assert action.target_task_id == "NR_T013"
        assert action.action_code is ActionCode.ACTIVATE and action.should_execute_action is False

    def test_guard_true_executes_action(self, newres: WorkflowDefinition) -> None:
        action = next(
            a
            for a in _survey(newres, site={"special_noc_required": True})
            if a.rule_id == "OR_NOC_TASK"
        )
        assert (
            action.guard_passed is True
            and action.should_execute_action
            and not action.forced_not_applicable
        )

    def test_no_guard(self, newres: WorkflowDefinition) -> None:
        action = next(a for a in _survey(newres) if a.rule_id == "OR_FOUNDATION")
        assert action.guard_passed is None and action.should_execute_action

    def test_guard_false_without_target_skips_action(self, purchase: WorkflowDefinition) -> None:
        rules = (
            _or(
                PU,
                "OR_G",
                "PU_T007",
                guard_rule_group_id="G_TITLE_CLEAR",
                action_code="CANCEL_CASE",
            ),
        )
        (action,) = evaluate_outcome_rules(build_purchase(outcome_rules=rules), "PU_T007", pu_ctx())
        assert action.guard_passed is False and not action.forced_not_applicable
        assert action.should_execute_action is False

    def test_unknown_guard_group(self, purchase: WorkflowDefinition) -> None:
        rules = (
            _or(
                PU,
                "OR_G",
                "PU_T007",
                guard_rule_group_id="G_NOPE",
                action_code="ACTIVATE",
                target_task_id="PU_T003",
            ),
        )
        with pytest.raises(WorkflowDefinitionError, match="G_NOPE"):
            evaluate_outcome_rules(build_purchase(outcome_rules=rules), "PU_T007", pu_ctx())

    def test_purchase_clear_title_flow(self, purchase: WorkflowDefinition) -> None:
        actions = evaluate_outcome_rules(
            purchase, "PU_T007", {**pu_ctx(), "task.outcome_code": "CLEAR_TITLE"}
        )
        assert [a.rule_id for a in actions] == ["OR_TITLE_CLEAR", "OR_LOAN"]
        assert actions[0].updated_context["title_status"] == "CLEAR"
        assert actions[1].guard_passed is True and actions[1].should_execute_action

    def test_purchase_defect_cancels_case(self, purchase: WorkflowDefinition) -> None:
        (action,) = evaluate_outcome_rules(
            purchase, "PU_T007", {**pu_ctx(), "task.outcome_code": "TITLE_DEFECT"}
        )
        assert action.action_code is ActionCode.CANCEL_CASE
        assert action.updated_context["title_status"] == "DEFECTIVE"

    def test_survey_failure_in_list(self, newres: WorkflowDefinition) -> None:
        (action,) = _survey(newres, "SITE_DISPUTED")
        assert action.rule_id == "OR_SURVEY_FAIL" and action.action_code is ActionCode.CANCEL_CASE

    def test_no_matching_rules(self, newres: WorkflowDefinition) -> None:
        assert _survey(newres, "SOMETHING_ELSE") == ()
        assert evaluate_outcome_rules(newres, "NR_T020", nr_ctx()) == ()

    def test_set_value_validated_against_allowed_values(self, newres: WorkflowDefinition) -> None:
        bad = (_or(NR, "OR_BAD", "NR_T001", set_variable="project.noc_status", set_value="MAYBE"),)
        with pytest.raises(VariableValidationError):
            evaluate_outcome_rules(build_newres(outcome_rules=bad), "NR_T001", nr_ctx())

    def test_undeclared_set_variable_kept_raw(self, newres: WorkflowDefinition) -> None:
        # without a condition_variables catalog nothing is declared, so values stay raw
        rules = (_or(NR, "OR_RAW", "NR_T001", set_variable="ops.ticket", set_value="TKT-42"),)
        d = build_newres(outcome_rules=rules, condition_variables=())
        (action,) = evaluate_outcome_rules(d, "NR_T001", nr_ctx())
        assert action.set_value == "TKT-42" and action.updated_context["ops"]["ticket"] == "TKT-42"

    def test_undeclared_set_variable_rejected_with_catalog(self) -> None:
        rules = (_or(NR, "OR_RAW", "NR_T001", set_variable="ops.ticket", set_value="TKT-42"),)
        with pytest.raises(WorkflowDefinitionError, match="ops.ticket") as exc:
            build_newres(outcome_rules=rules)
        assert exc.value.details["sheet"] == "outcome_rules"

    def test_set_value_without_set_variable_is_passed_through(self) -> None:
        rules = (_or(NR, "OR_V", "NR_T001", action_code="SET_VARIANT", set_value="V_ROUTE_B"),)
        (action,) = evaluate_outcome_rules(build_newres(outcome_rules=rules), "NR_T001", nr_ctx())
        assert action.set_variable is None and action.set_value == "V_ROUTE_B"

    def test_input_context_not_mutated(self, newres: WorkflowDefinition) -> None:
        ctx = validate_and_coerce_context(newres, nr_ctx())
        ctx["task"] = {"outcome_code": "SURVEY_OK"}
        snapshot = {k: (dict(v) if isinstance(v, dict) else v) for k, v in ctx.items()}
        evaluate_outcome_rules(newres, "NR_T001", ctx)
        assert ctx == snapshot

    def test_outcome_action_is_frozen(self, newres: WorkflowDefinition) -> None:
        from pydantic import ValidationError

        action = _survey(newres)[0]
        with pytest.raises(ValidationError):
            action.forced_not_applicable = True  # type: ignore[misc]

    def test_unknown_task(self, newres: WorkflowDefinition) -> None:
        with pytest.raises(TaskNotFoundError):
            evaluate_outcome_rules(newres, "NR_T999", nr_ctx())


# ======================================================================================
# 9. v3 workbook syntax & variant semantics (regressions found against the real workbook)
# ======================================================================================


class TestV3WorkbookSyntax:
    @pytest.mark.parametrize(
        ("expression", "context", "expected"),
        [
            ('property_type EQ "PLOT"', {"property_type": "PLOT"}, True),
            ('pour_element EQ "FOOTING"', {}, False),
            ("self_cert_eligible = true", {"self_cert_eligible": True}, True),
            (
                "self_cert_eligible = false AND local_body_within_limits = true",
                {"self_cert_eligible": False, "local_body_within_limits": True},
                True,
            ),
            ("x GTE 5 OR NOT y", {"x": 1, "y": False}, True),
            ('p NOT_IN ["A", "B"]', {"p": "C"}, True),
            ('p IN ["A", "B"]', {"p": "A"}, True),
            ("n NEQ null", {"n": 3}, True),
            ("a = 1", {"a": 1}, True),  # v3: single "=" is equality, not assignment
        ],
    )
    def test_v3_keywords(self, expression: str, context: dict[str, Any], expected: bool) -> None:
        assert evaluate_expression(expression, context) is expected

    def test_string_literals_untouched(self) -> None:
        assert evaluate_expression('a == "x = y AND EQ"', {"a": "x = y AND EQ"}) is True
        assert compile_expression('a EQ "AND"').source == 'a EQ "AND"'

    def test_default_selection_rule_is_fallback(self, newres: WorkflowDefinition) -> None:
        fallback = VariantSpec(
            **NR,
            variant_group="APPROVAL_ROUTE",
            variant_code="V_FALLBACK",
            variant_name="Fallback",
            selection_rule="default (no earlier variant matched)",
            selection_priority=99,
        )
        d = build_newres(variants=(*newres.variants, fallback))
        assert determine_variant(d, nr_ctx(project={"approval_route": "ROUTE_B"})) == "V_ROUTE_B"
        assert determine_variant(d, nr_ctx(project={"approval_route": "NONE"})) == "V_FALLBACK"

    def test_variant_variable_holding_variant_code_wins(self, newres: WorkflowDefinition) -> None:
        # v3 SET_VARIANT writes the code itself into workflows.variant_variable
        assert determine_variant(newres, nr_ctx(project={"approval_route": "V_ROUTE_C"})) == (
            "V_ROUTE_C"
        )

    def test_membership_rows_exclude_unlisted_tasks(self, purchase: WorkflowDefinition) -> None:
        listed = TaskVariantSpec(**PU, variant_code="V_VILLA", task_id="PU_T001", is_included=True)
        d = build_purchase(task_variants=(*purchase.task_variants, listed))
        assert d.variant_is_membership_list("V_VILLA")
        assert is_task_in_variant(d, "PU_T001", "V_VILLA")
        assert not is_task_in_variant(d, "PU_T002", "V_VILLA")  # no row -> not a member
        assert [t.task_id for t in filter_tasks_for_variant(d, "V_VILLA")] == ["PU_T001"]
        # variants with only exclusion rows keep "included unless excluded"
        assert not d.variant_is_membership_list("V_PLOT")
        assert is_task_in_variant(d, "PU_T008", "V_PLOT")
