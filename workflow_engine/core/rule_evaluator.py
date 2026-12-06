"""Safe evaluation of applicability / outcome rules against runtime condition variables.

Covers the v3 sheets ``condition_variables``, ``applicability_rules``, ``outcome_rules``,
``variants`` and ``task_variants``. Pure stdlib + ``contracts`` / ``errors``; ``eval()`` /
``exec()`` are never used.

Public API
    validate_and_coerce_context   context dict -> typed context (per ``condition_variables``)
    get_variable / set_variable   dotted-key aware context access (immutable updates)
    evaluate_condition            one ``condition_variable`` / ``operator`` / ``condition_value``
    evaluate_rule                 one applicability / outcome rule row
    evaluate_rule_group           ALL / ANY across rows sharing a ``rule_group_id``
    compile_expression /
    evaluate_expression           whitelisted boolean expression language
    determine_variant             resolve ``variant_code`` for an instance
    is_task_in_variant /
    filter_tasks_for_variant      ``task_variants`` inclusion
    evaluate_task_applicability   variant + applicability rules -> ApplicabilityResult
    evaluate_outcome_rules        ``rule_execution_config`` semantics -> OutcomeAction list

Context & dotted keys
    A context is a plain mapping. ``"project.approval_route"`` is resolved first as a flat
    key, then as a nested path (``context["project"]["approval_route"]``). Context objects
    are never mutated; updates return new dicts.

Missing variables
    A missing (or ``None``) variable makes ``EQ``/``IN``/``GT``/``GTE``/``LT``/``LTE``/
    ``IS_TRUE``/``IS_FALSE`` evaluate to ``False`` and ``NEQ``/``NOT_IN`` evaluate to
    ``True``. Pass ``strict=True`` to raise :class:`VariableValidationError` instead.
    Required variables are enforced up front by :func:`validate_and_coerce_context`.

Values
    Numbers compare as ``Decimal`` (never float). Strings compare exactly (case-sensitive,
    whitespace-stripped). Ordering (``GT``/``GTE``/``LT``/``LTE``, ``<``/``<=``/``>``/
    ``>=``) is defined only for numbers and dates: a string operand must be a numeric /
    ISO-date literal compared against a number / date, otherwise
    :class:`VariableValidationError` is raised (declare the variable as INTEGER / NUMBER /
    DECIMAL / DATE in ``condition_variables`` to compare string-typed context values).
    List operands accept a JSON list (``["ROUTE_B", "ROUTE_C"]``), a pipe list (``A|B``)
    or a comma list (``A,B``).

Expression syntax
    Python-style (``a == "X" and not b``) and the v3 workbook style (``a EQ "X" AND b =
    true``) are both accepted: outside string literals the keywords ``EQ NEQ GT GTE LT LTE
    IN NOT_IN AND OR NOT``, a single ``=`` and ``true`` / ``false`` / ``null`` are
    rewritten to their Python forms before parsing.

Variants (``VARIANT_FILTER``)
    ``task_variants`` rows that only name a task (``is_included`` true, no override
    columns) make that variant a *membership list*: tasks without a row are excluded. A
    variant with only exclusion / override rows includes every task not excluded. A
    ``selection_rule`` starting with ``default`` matches unconditionally (the v3 fallback
    route). The value of the workflow's ``variant_variable`` wins when it is itself a
    known ``variant_code``.

Outcome execution (``rule_execution_config``)
    1. Rows of ``outcome_rules`` for the task are grouped by ``rule_id``; the rows'
       conditions (ordered by ``condition_seq``) are ANDed. A row without an operator is
       unconditional.
    2. Matching is decided against the context as it was *before* any rule ran.
    3. ALL matching rules execute, ordered by ``(priority, rule_id)`` ascending.
    4. Per rule: apply ``set_variable = set_value`` (typed via ``condition_variables``),
       then evaluate ``guard_rule_group_id`` (an ``applicability_rules`` group) against the
       updated context. Guard FALSE -> ``forced_not_applicable`` for ``target_task_id``
       and ``action_code`` is not to be executed.
    The state machine applies the returned actions; this module only decides them.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Final

from pydantic import Field

from .contracts import (
    ActionCode,
    ApplicabilityRuleSpec,
    ConditionVariableSpec,
    FrozenModel,
    GroupLogic,
    OutcomeRuleSpec,
    RuleOperator,
    TaskSpec,
    TaskStatus,
    TaskVariantSpec,
    VariableDataType,
    VariantSpec,
    WorkflowDefinition,
)
from .errors import RuleSyntaxError, VariableValidationError, WorkflowDefinitionError

__all__ = [
    "MISSING",
    "VARIANT_CONTEXT_KEY",
    "ApplicabilityResult",
    "OutcomeAction",
    "CompiledExpression",
    "get_variable",
    "set_variable",
    "merge_context",
    "parse_list_literal",
    "coerce_value",
    "validate_and_coerce_context",
    "evaluate_condition",
    "evaluate_rule",
    "evaluate_rule_group",
    "rules_in_group",
    "compile_expression",
    "evaluate_expression",
    "determine_variant",
    "task_variant_for",
    "is_task_in_variant",
    "filter_tasks_for_variant",
    "evaluate_task_applicability",
    "evaluate_outcome_rules",
]


class _Missing:
    """Sentinel for an absent context variable (distinct from an explicit ``None``)."""

    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "MISSING"

    def __bool__(self) -> bool:
        return False


MISSING: Final = _Missing()

#: Context key that explicitly pins the variant (bypasses selection rules).
VARIANT_CONTEXT_KEY: Final = "variant_code"

VariableSpecs = Mapping[str, ConditionVariableSpec]

_TRUE_STRINGS: Final = frozenset({"true", "t", "yes", "y", "1", "on"})
_FALSE_STRINGS: Final = frozenset({"false", "f", "no", "n", "0", "off"})


# ======================================================================================
# Result models
# ======================================================================================


class ApplicabilityResult(FrozenModel):
    """Outcome of :func:`evaluate_task_applicability`."""

    task_id: str
    is_applicable: bool
    #: Status to apply when not applicable (``None`` when applicable).
    resulting_status: TaskStatus | None = None
    reason: str | None = None
    variant_code: str | None = None
    failed_rule_group_ids: tuple[str, ...] = ()


class OutcomeAction(FrozenModel):
    """One executed outcome rule, in execution order."""

    rule_id: str
    priority: int
    outcome_code: str | None = None
    action_code: ActionCode | None = None
    target_task_id: str | None = None
    set_variable: str | None = None
    #: Typed value written to ``set_variable``; the raw cell when no variable is set.
    set_value: Any = None
    guard_rule_group_id: str | None = None
    #: ``None`` when no guard is configured.
    guard_passed: bool | None = None
    #: Guard evaluated FALSE: mark ``target_task_id`` NOT_APPLICABLE, skip ``action_code``.
    forced_not_applicable: bool = False
    #: Context snapshot after this rule's ``set_variable`` was applied.
    updated_context: dict[str, Any] = Field(default_factory=dict)

    @property
    def should_execute_action(self) -> bool:
        """True when the state machine should run ``action_code`` (guard absent or passed)."""
        return self.action_code is not None and self.guard_passed is not False


# ======================================================================================
# Context access (dotted keys)
# ======================================================================================


def get_variable(context: Mapping[str, Any], name: str) -> Any:
    """Return the value of ``name`` (flat key first, then nested dotted path) or MISSING."""
    if name in context:
        return context[name]
    if "." not in name:
        return MISSING
    current: Any = context
    for part in name.split("."):
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return MISSING
    return current


def set_variable(context: Mapping[str, Any], name: str, value: Any) -> dict[str, Any]:
    """Return a new context with ``name`` set to ``value``.

    Writes to the flat key only when that exact key already exists; otherwise a dotted
    name is written into the nested path, creating (copies of) the containers on the way,
    so ``docs.plan_sanctioned`` lives at ``context["docs"]["plan_sanctioned"]`` and a later
    nested update of ``docs`` is never shadowed by a stale flat key.
    """
    result = dict(context)
    if "." not in name or name in context:
        result[name] = value
        return result
    head, _, rest = name.partition(".")
    nested = context.get(head)
    if nested is None:
        nested = {}
    if not isinstance(nested, Mapping):
        raise VariableValidationError(
            f"Cannot set {name!r}: {head!r} is a {type(nested).__name__}, not a mapping",
            variable=name,
            expected="mapping",
            actual=type(nested).__name__,
        )
    result[head] = set_variable(nested, rest, value)
    return result


def merge_context(base: Mapping[str, Any], updates: Mapping[str, Any]) -> dict[str, Any]:
    """Deep-merge ``updates`` into a copy of ``base``: nested mappings are merged key by
    key (``{"docs": {"plan_sanctioned": True}}`` keeps the other ``docs`` keys); any other
    value replaces the existing one. Dotted keys are written via :func:`set_variable`."""
    result = dict(base)
    for key, value in updates.items():
        current = result.get(key)
        if isinstance(value, Mapping) and isinstance(current, Mapping):
            result[key] = merge_context(current, value)
        elif "." in key and key not in result:
            result = set_variable(result, key, value)
        else:
            result[key] = value
    return result


def _variable_specs(definition: WorkflowDefinition | None) -> dict[str, ConditionVariableSpec]:
    if definition is None:
        return {}
    return {v.variable_name: v for v in definition.condition_variables}


# ======================================================================================
# Value parsing & coercion
# ======================================================================================


def _strip_quotes(raw: str) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    return s


def parse_list_literal(raw: Any) -> tuple[Any, ...]:
    """Parse a list operand: JSON list, ``A|B``, ``A,B`` or a single scalar.

    Raises:
        RuleSyntaxError: malformed JSON list or nested containers.
    """
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple, set, frozenset)):
        items: Iterable[Any] = raw
    elif isinstance(raw, str):
        s = raw.strip()
        if not s:
            return ()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
            except json.JSONDecodeError as exc:
                raise RuleSyntaxError(
                    f"Invalid JSON list literal: {exc.msg}", expression=raw
                ) from None
            if not isinstance(parsed, list):
                raise RuleSyntaxError("Expected a JSON list", expression=raw)
            items = parsed
        elif "|" in s:
            items = (_strip_quotes(p) for p in s.split("|"))
        elif "," in s:
            items = (_strip_quotes(p) for p in s.split(","))
        else:
            items = (_strip_quotes(s),)
    else:
        items = (raw,)
    out: list[Any] = []
    for item in items:
        if isinstance(item, (list, dict, tuple, set)):
            raise RuleSyntaxError(
                "Nested containers are not allowed in list literals", expression=str(raw)
            )
        if isinstance(item, str):
            item = item.strip()
            if not item:
                continue
        out.append(item)
    return tuple(out)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def _to_bool(value: Any, *, variable: str | None = None) -> bool:
    if isinstance(value, bool):
        return value
    if _is_number(value) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        s = _strip_quotes(value).lower()
        if s in _TRUE_STRINGS:
            return True
        if s in _FALSE_STRINGS:
            return False
    raise VariableValidationError(
        f"Cannot interpret {value!r} as BOOLEAN",
        variable=variable,
        expected="BOOLEAN",
        actual=repr(value),
    )


def _to_decimal(value: Any, *, variable: str | None = None, expected: str = "NUMBER") -> Decimal:
    if isinstance(value, bool):
        raise VariableValidationError(
            f"Boolean is not a {expected}", variable=variable, expected=expected, actual=repr(value)
        )
    try:
        if isinstance(value, Decimal):
            d = value
        elif isinstance(value, (int, float)):
            d = Decimal(str(value))
        elif isinstance(value, str):
            d = Decimal(_strip_quotes(value).replace(",", "").replace("_", ""))
        else:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise VariableValidationError(
            f"Cannot interpret {value!r} as {expected}",
            variable=variable,
            expected=expected,
            actual=repr(value),
        ) from None
    if not d.is_finite():
        raise VariableValidationError(
            f"{expected} must be finite", variable=variable, expected=expected, actual=repr(value)
        )
    return d


def _to_int(value: Any, *, variable: str | None = None) -> int:
    d = _to_decimal(value, variable=variable, expected="INTEGER")
    if d != d.to_integral_value():
        raise VariableValidationError(
            f"{value!r} is not a whole number",
            variable=variable,
            expected="INTEGER",
            actual=repr(value),
        )
    return int(d)


def _to_date(value: Any, *, variable: str | None = None) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(_strip_quotes(value)[:10])
        except ValueError:
            pass
    raise VariableValidationError(
        f"Cannot interpret {value!r} as DATE (ISO yyyy-mm-dd)",
        variable=variable,
        expected="DATE",
        actual=repr(value),
    )


def _to_str(value: Any, *, variable: str | None = None, expected: str = "STRING") -> str:
    if isinstance(value, str):
        return _strip_quotes(value)
    if isinstance(value, bool) or value is None or isinstance(value, (Mapping, list, tuple, set)):
        raise VariableValidationError(
            f"Cannot interpret {value!r} as {expected}",
            variable=variable,
            expected=expected,
            actual=repr(value),
        )
    return str(value)


def coerce_value(
    value: Any, data_type: VariableDataType | str, *, variable: str | None = None
) -> Any:
    """Coerce a raw value (Excel cell, JSON, API input) to ``data_type``.

    ``NUMBER`` / ``DECIMAL`` -> ``Decimal``; ``INTEGER`` -> ``int``; ``BOOLEAN`` -> ``bool``;
    ``DATE`` -> ``date``; ``STRING`` / ``ENUM`` -> ``str``.
    """
    dt = VariableDataType(data_type)
    match dt:
        case VariableDataType.BOOLEAN:
            return _to_bool(value, variable=variable)
        case VariableDataType.NUMBER | VariableDataType.DECIMAL:
            return _to_decimal(value, variable=variable, expected=dt.value)
        case VariableDataType.INTEGER:
            return _to_int(value, variable=variable)
        case VariableDataType.DATE:
            return _to_date(value, variable=variable)
        case VariableDataType.STRING | VariableDataType.ENUM:
            return _to_str(value, variable=variable, expected=dt.value)


def _allowed_values(spec: ConditionVariableSpec) -> tuple[Any, ...] | None:
    if not spec.allowed_values:
        return None
    return tuple(
        coerce_value(v, spec.data_type, variable=spec.variable_name)
        for v in parse_list_literal(spec.allowed_values)
    )


def _coerce_and_check(spec: ConditionVariableSpec, value: Any) -> Any:
    coerced = coerce_value(value, spec.data_type, variable=spec.variable_name)
    allowed = _allowed_values(spec)
    if allowed is not None and coerced not in allowed:
        raise VariableValidationError(
            f"{spec.variable_name}={coerced!r} is not an allowed value",
            variable=spec.variable_name,
            expected=spec.data_type.value,
            actual=coerced if isinstance(coerced, str) else str(coerced),
            allowed_values=[str(a) for a in allowed],
        )
    return coerced


def validate_and_coerce_context(
    definition: WorkflowDefinition | Iterable[ConditionVariableSpec],
    context: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate ``context`` against ``condition_variables`` and return a typed copy.

    * missing + ``default_value`` -> default (coerced) is filled in;
    * missing + ``is_required`` -> :class:`VariableValidationError`;
    * present -> coerced to ``data_type`` and checked against ``allowed_values``;
    * variables not declared in ``condition_variables`` pass through unchanged.
    """
    specs = (
        definition.condition_variables
        if isinstance(definition, WorkflowDefinition)
        else tuple(definition)
    )
    result: dict[str, Any] = dict(context)
    for spec in specs:
        name = spec.variable_name
        raw = get_variable(result, name)
        if raw is MISSING or raw is None:
            if spec.default_value is not None:
                result = set_variable(result, name, _coerce_and_check(spec, spec.default_value))
            elif spec.is_required:
                raise VariableValidationError(
                    f"Required variable {name!r} is missing",
                    variable=name,
                    expected=spec.data_type.value,
                )
            continue
        result = set_variable(result, name, _coerce_and_check(spec, raw))
    return result


# ======================================================================================
# Comparison primitives (shared by operator rules and the expression language)
# ======================================================================================


def _normalise_pair(a: Any, b: Any) -> tuple[Any, Any]:
    """Make two values comparable: numbers -> Decimal, numeric strings vs numbers, dates."""
    if _is_number(a) and _is_number(b):
        return _to_decimal(a), _to_decimal(b)
    if _is_number(a) and isinstance(b, str):
        return _to_decimal(a), _to_decimal(b)
    if isinstance(a, str) and _is_number(b):
        return _to_decimal(a), _to_decimal(b)
    if isinstance(a, bool) and isinstance(b, str):
        return a, _to_bool(b)
    if isinstance(a, str) and isinstance(b, bool):
        return _to_bool(a), b
    if isinstance(a, date) and isinstance(b, str):
        return a, _to_date(b)
    if isinstance(a, str) and isinstance(b, date):
        return _to_date(a), b
    return a, b


def _equals(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is b
    if isinstance(a, bool) != isinstance(b, bool) and (_is_number(a) or _is_number(b)):
        return False  # True must not equal 1
    try:
        x, y = _normalise_pair(a, b)
    except VariableValidationError:
        return False
    return bool(x == y)


def _orderable_kind(value: Any) -> str | None:
    if _is_number(value):
        return "number"
    if isinstance(value, datetime):
        return "datetime"
    if isinstance(value, date):
        return "date"
    return None


def _ordered(op: RuleOperator, a: Any, b: Any) -> bool:
    """GT / GTE / LT / LTE on numbers or dates only (never strings or booleans)."""
    if a is None or b is None:
        return False
    x, y = _normalise_pair(a, b)
    kind_x, kind_y = _orderable_kind(x), _orderable_kind(y)
    if kind_x is None or kind_y is None or kind_x != kind_y:
        raise VariableValidationError(
            f"{op.value} requires two numbers or two dates; got {type(a).__name__} {a!r} and "
            f"{type(b).__name__} {b!r}",
            expected="number or date",
            actual=f"{type(a).__name__} / {type(b).__name__}",
        )
    try:
        match op:
            case RuleOperator.GT:
                return bool(x > y)
            case RuleOperator.GTE:
                return bool(x >= y)
            case RuleOperator.LT:
                return bool(x < y)
            case RuleOperator.LTE:
                return bool(x <= y)
    except TypeError:
        pass
    raise VariableValidationError(
        f"Cannot compare {a!r} {op.value} {b!r}", expected=type(b).__name__, actual=repr(a)
    )


def _contains(container: Any, item: Any) -> bool:
    if container is None:
        return False
    if isinstance(container, str):
        return isinstance(item, str) and item in container
    if isinstance(container, (list, tuple, set, frozenset)):
        return any(_equals(item, member) for member in container)
    raise VariableValidationError(f"'in' requires a list or string, got {type(container).__name__}")


def _truthy(value: Any) -> bool:
    if value is None or value is MISSING:
        return False
    if isinstance(value, bool):
        return value
    if _is_number(value):
        return value != 0
    if isinstance(value, str):
        return _to_bool(value)
    return bool(value)


# ======================================================================================
# Single conditions & rule groups
# ======================================================================================


def evaluate_condition(
    variable: str,
    operator: RuleOperator | str,
    value: Any,
    context: Mapping[str, Any],
    *,
    variables: VariableSpecs | None = None,
    strict: bool = False,
) -> bool:
    """Evaluate ``<context[variable]> <operator> <value>``.

    ``value`` is the raw ``condition_value`` cell. When ``variable`` is declared in
    ``variables`` (``condition_variables``), both sides are coerced to its data type;
    otherwise the operand is interpreted relative to the actual value's type.
    """
    op = RuleOperator(operator)
    spec = (variables or {}).get(variable)
    actual = get_variable(context, variable)

    if actual is MISSING or actual is None:
        if strict:
            raise VariableValidationError(f"Variable {variable!r} is missing", variable=variable)
        return op in (RuleOperator.NEQ, RuleOperator.NOT_IN)

    if op is RuleOperator.IS_TRUE:
        return _to_bool(actual, variable=variable) is True
    if op is RuleOperator.IS_FALSE:
        return _to_bool(actual, variable=variable) is False

    if spec is not None:
        actual = coerce_value(actual, spec.data_type, variable=variable)

    def operand(raw: Any) -> Any:
        if spec is not None:
            return coerce_value(raw, spec.data_type, variable=variable)
        if isinstance(raw, str):
            return _strip_quotes(raw)
        return raw

    if op in (RuleOperator.IN, RuleOperator.NOT_IN):
        members = tuple(operand(v) for v in parse_list_literal(value))
        hit = (
            any(_contains(members, a) for a in actual)
            if isinstance(actual, (list, tuple, set, frozenset))
            else _contains(members, actual)
        )
        return hit if op is RuleOperator.IN else not hit

    if value is None:
        raise RuleSyntaxError(
            f"Operator {op.value} requires a condition_value", expression=variable
        )
    target = operand(value)
    if op is RuleOperator.EQ:
        return _equals(actual, target)
    if op is RuleOperator.NEQ:
        return not _equals(actual, target)
    try:
        return _ordered(op, actual, target)
    except VariableValidationError as exc:
        raise VariableValidationError(exc.message, variable=variable, actual=repr(actual)) from None


def evaluate_rule(
    rule: ApplicabilityRuleSpec | OutcomeRuleSpec,
    context: Mapping[str, Any],
    *,
    variables: VariableSpecs | None = None,
    strict: bool = False,
) -> bool:
    """Evaluate one rule row. Outcome rows without an operator are unconditional."""
    if rule.operator is None or rule.condition_variable is None:
        return True
    try:
        return evaluate_condition(
            rule.condition_variable,
            rule.operator,
            rule.condition_value,
            context,
            variables=variables,
            strict=strict,
        )
    except RuleSyntaxError as exc:
        raise RuleSyntaxError(
            exc.message, expression=exc.expression, rule_id=rule.rule_id
        ) from None


def evaluate_rule_group(
    rules: Sequence[ApplicabilityRuleSpec | OutcomeRuleSpec],
    group_logic: GroupLogic | str | None,
    context: Mapping[str, Any],
    *,
    variables: VariableSpecs | None = None,
    strict: bool = False,
) -> bool:
    """Combine rows with ``ALL`` (AND) or ``ANY`` (OR). An empty group is ``True``.

    ``group_logic=None`` takes the logic from the rows, which must agree.
    """
    if not rules:
        return True
    if group_logic is None:
        logics = {getattr(r, "group_logic", GroupLogic.ALL) for r in rules}
        if len(logics) > 1:
            raise WorkflowDefinitionError(
                f"Rows of rule group disagree on group_logic: {sorted(logics)}",
                sheet="applicability_rules",
                row_ref=getattr(rules[0], "rule_group_id", None) or rules[0].rule_id,
            )
        logic = logics.pop()
    else:
        logic = GroupLogic(group_logic)
    results = (evaluate_rule(r, context, variables=variables, strict=strict) for r in rules)
    return all(results) if logic is GroupLogic.ALL else any(results)


def rules_in_group(
    definition: WorkflowDefinition, rule_group_id: str
) -> tuple[ApplicabilityRuleSpec, ...]:
    """Applicability rule rows with the given ``rule_group_id``.

    Raises:
        WorkflowDefinitionError: no rows for the group.
    """
    rows = tuple(r for r in definition.applicability_rules if r.rule_group_id == rule_group_id)
    if not rows:
        raise WorkflowDefinitionError(
            f"Unknown rule_group_id {rule_group_id!r}",
            sheet="applicability_rules",
            row_ref=rule_group_id,
        )
    return rows


# ======================================================================================
# Whitelisted expression language
# ======================================================================================

_MAX_EXPRESSION_LENGTH: Final = 2000
_MAX_NODES: Final = 300

_COMPARE_OPS: Final[dict[type[ast.cmpop], RuleOperator]] = {
    ast.Eq: RuleOperator.EQ,
    ast.NotEq: RuleOperator.NEQ,
    ast.Lt: RuleOperator.LT,
    ast.LtE: RuleOperator.LTE,
    ast.Gt: RuleOperator.GT,
    ast.GtE: RuleOperator.GTE,
    ast.In: RuleOperator.IN,
    ast.NotIn: RuleOperator.NOT_IN,
}


def _dotted_name(node: ast.expr, expression: str) -> str:
    """Resolve ``a.b.c`` (a chain of plain names) to a dotted variable key.

    This is a *variable reference*, never Python attribute access: values are looked up in
    the context mapping only. Anything else (``f().x``, ``"s".upper``, ``a.__class__``) is
    rejected.
    """
    parts: list[str] = []
    current: ast.expr = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        raise RuleSyntaxError(
            "Attribute access is only allowed on dotted variable names",
            expression=expression,
            node_type=type(current).__name__,
        )
    parts.append(current.id)
    name = ".".join(reversed(parts))
    if any(p.startswith("_") for p in parts):
        raise RuleSyntaxError(
            f"Private / dunder names are not allowed: {name!r}", expression=expression
        )
    return name


def _validate_node(node: ast.AST, expression: str) -> None:
    match node:
        case ast.Expression(body=body):
            _validate_node(body, expression)
        case ast.BoolOp(op=ast.And() | ast.Or(), values=values):
            for v in values:
                _validate_node(v, expression)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            _validate_node(operand, expression)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=v)) if _is_number(v):
            pass
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            for op in ops:
                if type(op) not in _COMPARE_OPS:
                    raise RuleSyntaxError(
                        f"Comparison operator {type(op).__name__} is not allowed",
                        expression=expression,
                        node_type=type(op).__name__,
                    )
            for operand in (left, *comparators):
                _validate_node(operand, expression)
        case ast.Name(id=name, ctx=ast.Load()):
            if name.startswith("_"):
                raise RuleSyntaxError(
                    f"Private / dunder names are not allowed: {name!r}", expression=expression
                )
        case ast.Attribute(ctx=ast.Load()):
            _dotted_name(node, expression)  # type: ignore[arg-type]
        case ast.Constant(value=v) if v is None or isinstance(v, (str, int, float, bool)):
            pass
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            for e in elts:
                if isinstance(e, (ast.List, ast.Tuple)):
                    raise RuleSyntaxError(
                        "Nested lists are not allowed", expression=expression, node_type="List"
                    )
                _validate_node(e, expression)
        case _:
            raise RuleSyntaxError(
                f"Disallowed expression element: {type(node).__name__}",
                expression=expression,
                node_type=type(node).__name__,
            )


class CompiledExpression:
    """A validated, reusable boolean expression."""

    __slots__ = ("source", "_tree", "variables")

    def __init__(self, source: str, tree: ast.Expression) -> None:
        self.source = source
        self._tree = tree
        names: set[str] = set()
        _collect_variables(tree.body, names)
        #: Dotted variable names referenced by the expression.
        self.variables: frozenset[str] = frozenset(names)

    def evaluate(self, context: Mapping[str, Any]) -> bool:
        return _truthy(_eval_node(self._tree.body, context, self.source))

    def __repr__(self) -> str:
        return f"CompiledExpression({self.source!r})"


def _collect_variables(node: ast.AST, out: set[str]) -> None:
    if isinstance(node, ast.Attribute):
        out.add(_dotted_name(node, ""))
        return
    if isinstance(node, ast.Name):
        out.add(node.id)
        return
    for child in ast.iter_child_nodes(node):
        _collect_variables(child, out)


_STRING_LITERAL: Final = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
_V3_KEYWORDS: Final = (
    (re.compile(r"\bNOT_IN\b"), " not in "),
    (re.compile(r"\bNEQ\b"), " != "),
    (re.compile(r"\bGTE\b"), " >= "),
    (re.compile(r"\bLTE\b"), " <= "),
    (re.compile(r"\bEQ\b"), " == "),
    (re.compile(r"\bGT\b"), " > "),
    (re.compile(r"\bLT\b"), " < "),
    (re.compile(r"\bIN\b"), " in "),
    (re.compile(r"\bAND\b"), " and "),
    (re.compile(r"\bOR\b"), " or "),
    (re.compile(r"\bNOT\b"), " not "),
    (re.compile(r"\btrue\b"), "True"),
    (re.compile(r"\bfalse\b"), "False"),
    (re.compile(r"\bnull\b"), "None"),
    (re.compile(r"(?<![=!<>])=(?!=)"), " == "),
)


def _normalise_syntax(expression: str) -> str:
    """Rewrite v3 workbook syntax (``a EQ "X" AND b = true``) to the Python form the
    whitelist parser understands. String literals are left untouched."""
    parts = _STRING_LITERAL.split(expression)
    for i in range(0, len(parts), 2):  # even indexes are outside string literals
        for pattern, replacement in _V3_KEYWORDS:
            parts[i] = pattern.sub(replacement, parts[i])
    return "".join(parts)


@lru_cache(maxsize=1024)
def compile_expression(expression: str) -> CompiledExpression:
    """Parse and whitelist-validate a boolean expression.

    Allowed: ``and``/``or``/``not``, ``== != < <= > >= in not in`` (chained comparisons
    included), variable names incl. dotted names (``site.special_noc_required``),
    string/number/bool/None literals, negative numbers and flat list/tuple literals. The v3
    spellings (``EQ``, ``AND``, ``=``, ``true`` ...) are accepted too.

    Raises:
        RuleSyntaxError: empty, too long, unparsable or using any other construct
            (function calls, subscripts, arithmetic, lambdas, comprehensions, ...).
    """
    if not isinstance(expression, str) or not expression.strip():
        raise RuleSyntaxError("Expression is empty", expression=str(expression))
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        raise RuleSyntaxError(
            f"Expression exceeds {_MAX_EXPRESSION_LENGTH} characters", expression=expression[:80]
        )
    try:
        tree = ast.parse(_normalise_syntax(expression.strip()).strip(), mode="eval")
    except SyntaxError as exc:
        raise RuleSyntaxError(
            f"Invalid expression syntax: {exc.msg}", expression=expression
        ) from None
    if sum(1 for _ in ast.walk(tree)) > _MAX_NODES:
        raise RuleSyntaxError(f"Expression exceeds {_MAX_NODES} nodes", expression=expression)
    _validate_node(tree, expression)
    return CompiledExpression(expression, tree)


def evaluate_expression(expression: str, context: Mapping[str, Any]) -> bool:
    """Compile (cached) and evaluate ``expression`` against ``context``."""
    return compile_expression(expression).evaluate(context)


def _eval_node(node: ast.AST, context: Mapping[str, Any], source: str) -> Any:
    match node:
        case ast.BoolOp(op=ast.And(), values=values):
            return all(_truthy(_eval_node(v, context, source)) for v in values)
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_truthy(_eval_node(v, context, source)) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return not _truthy(_eval_node(operand, context, source))
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=v)):
            return -_to_decimal(v)
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            lhs = _eval_node(left, context, source)
            for op, comp in zip(ops, comparators, strict=True):
                rhs = _eval_node(comp, context, source)
                if not _compare(_COMPARE_OPS[type(op)], lhs, rhs):
                    return False
                lhs = rhs
            return True
        case ast.Name(id=name):
            value = get_variable(context, name)
            return None if value is MISSING else value
        case ast.Attribute():
            value = get_variable(context, _dotted_name(node, source))  # type: ignore[arg-type]
            return None if value is MISSING else value
        case ast.Constant(value=v):
            return _to_decimal(v) if isinstance(v, float) else v
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return tuple(_eval_node(e, context, source) for e in elts)
    raise RuleSyntaxError(
        f"Unsupported node {type(node).__name__}", expression=source
    )  # pragma: no cover


def _compare(op: RuleOperator, a: Any, b: Any) -> bool:
    match op:
        case RuleOperator.EQ:
            return _equals(a, b)
        case RuleOperator.NEQ:
            return not _equals(a, b)
        case RuleOperator.IN:
            return _contains(b, a)
        case RuleOperator.NOT_IN:
            return not _contains(b, a)
        case _:
            return _ordered(op, a, b)


# ======================================================================================
# Variants
# ======================================================================================


def _candidate_variants(definition: WorkflowDefinition) -> list[VariantSpec]:
    group = definition.workflow.variant_group
    variants = [v for v in definition.variants if group is None or v.variant_group in (None, group)]
    return sorted(variants, key=lambda v: (v.selection_priority, v.variant_code))


def _is_default_rule(selection_rule: str) -> bool:
    """v3 fallback route: ``default (no earlier variant matched)``."""
    return selection_rule.strip().lower().startswith("default")


def determine_variant(definition: WorkflowDefinition, context: Mapping[str, Any]) -> str | None:
    """Resolve the ``variant_code`` for an instance.

    1. An explicit ``context["variant_code"]`` wins (validated against ``variants``).
    2. Then the workflow's ``variant_variable`` when its value is a known ``variant_code``
       (v3: ``project.approval_route = ROUTE_C``).
    3. Otherwise variants are tried in ``(selection_priority, variant_code)`` order; the
       first whose ``selection_rule`` expression is true (``default ...`` always matches)
       — or, without a rule, whose ``variant_value`` matches the workflow's
       ``variant_variable`` — is selected.
    4. ``None`` when the workflow has no variants or none matches.
    """
    known = {v.variant_code for v in definition.variants}
    explicit = get_variable(context, VARIANT_CONTEXT_KEY)
    if explicit is not MISSING and explicit is not None:
        code = str(explicit).strip()
        if known and code not in known:
            raise VariableValidationError(
                f"Unknown variant_code {code!r}",
                variable=VARIANT_CONTEXT_KEY,
                actual=code,
                allowed_values=sorted(known),
            )
        return code

    selector = definition.workflow.variant_variable
    if selector:  # v3: the variant variable holds the variant_code itself
        value = get_variable(context, selector)
        if value is not MISSING and value is not None and str(value).strip() in known:
            return str(value).strip()
    specs = _variable_specs(definition)
    for variant in _candidate_variants(definition):
        if variant.selection_rule and _is_default_rule(variant.selection_rule):
            matched = True
        elif variant.selection_rule:
            try:
                matched = evaluate_expression(variant.selection_rule, context)
            except RuleSyntaxError as exc:
                raise RuleSyntaxError(
                    exc.message, expression=exc.expression, rule_id=variant.variant_code
                ) from None
        elif selector and variant.variant_value is not None:
            matched = evaluate_condition(
                selector, RuleOperator.IN, variant.variant_value, context, variables=specs
            )
        else:
            matched = False
        if matched:
            return variant.variant_code
    return None


def task_variant_for(
    definition: WorkflowDefinition, task_id: str, variant_code: str | None
) -> TaskVariantSpec | None:
    if variant_code is None:
        return None
    return definition.task_variant_overrides(variant_code).get(task_id)


def is_task_in_variant(
    definition: WorkflowDefinition, task_id: str, variant_code: str | None
) -> bool:
    """Whether ``task_id`` belongs to ``variant_code``.

    A variant listed as a membership list (v3 ``VARIANT_FILTER``) includes only its
    listed tasks; otherwise tasks are included unless a row excludes them.
    """
    if variant_code is None:
        return True
    tv = task_variant_for(definition, task_id, variant_code)
    if tv is not None:
        return tv.is_included
    return not definition.variant_is_membership_list(variant_code)


def filter_tasks_for_variant(
    definition: WorkflowDefinition, variant_code: str | None
) -> tuple[TaskSpec, ...]:
    """Ordered tasks included in ``variant_code`` (all tasks when ``None``)."""
    return tuple(
        t
        for t in definition.ordered_tasks()
        if is_task_in_variant(definition, t.task_id, variant_code)
    )


# ======================================================================================
# Task applicability
# ======================================================================================


def evaluate_task_applicability(
    definition: WorkflowDefinition,
    task_id: str,
    context: Mapping[str, Any],
    *,
    variant_code: str | None = None,
    strict: bool = False,
) -> ApplicabilityResult:
    """Decide whether ``task_id`` applies to this instance.

    1. Variant exclusion (``task_variants.is_included = False``) -> not applicable.
    2. Applicability rules targeting the task are grouped by ``rule_group_id`` (rows
       without a group form their own group). Every group must pass (groups are ANDed;
       rows inside a group use its ``group_logic``). The first failing group decides the
       resulting status (its ``when_false_status``, normally ``NOT_APPLICABLE``).

    ``variant_code`` defaults to :func:`determine_variant`.
    """
    definition.get_task(task_id)  # raises TaskNotFoundError
    if variant_code is None:
        variant_code = determine_variant(definition, context)

    if not is_task_in_variant(definition, task_id, variant_code):
        return ApplicabilityResult(
            task_id=task_id,
            is_applicable=False,
            resulting_status=TaskStatus.NOT_APPLICABLE,
            reason=f"Excluded by variant {variant_code}",
            variant_code=variant_code,
        )

    groups: dict[str, list[ApplicabilityRuleSpec]] = {}
    for rule in definition.applicability_rules_for(task_id):
        groups.setdefault(rule.rule_group_id or rule.rule_id, []).append(rule)

    specs = _variable_specs(definition)
    failed: list[str] = []
    status: TaskStatus | None = None
    for group_id, rows in groups.items():
        if not evaluate_rule_group(rows, None, context, variables=specs, strict=strict):
            failed.append(group_id)
            status = status or rows[0].when_false_status

    if failed:
        return ApplicabilityResult(
            task_id=task_id,
            is_applicable=False,
            resulting_status=status,
            reason=f"Applicability rule group(s) not satisfied: {', '.join(failed)}",
            variant_code=variant_code,
            failed_rule_group_ids=tuple(failed),
        )
    return ApplicabilityResult(task_id=task_id, is_applicable=True, variant_code=variant_code)


# ======================================================================================
# Outcome rules
# ======================================================================================

_OUTCOME_ACTION_FIELDS: Final = (
    "outcome_code",
    "target_task_id",
    "action_code",
    "set_variable",
    "set_value",
    "guard_rule_group_id",
)


def _merge_rule_rows(rule_id: str, rows: Sequence[OutcomeRuleSpec]) -> dict[str, Any]:
    """Merge the action columns of a multi-row rule; non-empty values must agree."""
    merged: dict[str, Any] = {}
    for field in _OUTCOME_ACTION_FIELDS:
        values = {getattr(r, field) for r in rows} - {None}
        if len(values) > 1:
            raise WorkflowDefinitionError(
                f"Outcome rule {rule_id!r} has conflicting {field} values: "
                f"{sorted(map(str, values))}",
                sheet="outcome_rules",
                row_ref=rule_id,
            )
        merged[field] = values.pop() if values else None
    # The first row (lowest condition_seq) carries the priority; continuation rows usually
    # leave the cell blank (-> default 0) and must otherwise agree with it.
    header_priority = rows[0].priority
    conflicting = sorted({r.priority for r in rows[1:]} - {header_priority, 0})
    if conflicting:
        raise WorkflowDefinitionError(
            f"Outcome rule {rule_id!r} has conflicting priority values: "
            f"{[header_priority, *conflicting]}",
            sheet="outcome_rules",
            row_ref=rule_id,
        )
    merged["priority"] = header_priority
    return merged


def evaluate_outcome_rules(
    definition: WorkflowDefinition,
    task_id: str,
    context: Mapping[str, Any],
    *,
    strict: bool = False,
) -> tuple[OutcomeAction, ...]:
    """Run ``outcome_rules`` for ``task_id`` (see module docstring for semantics).

    ``context`` should include task-result variables such as ``task.result`` /
    ``task.outcome_code``. The final context is the last action's ``updated_context``
    (or ``context`` itself when nothing matched).
    """
    definition.get_task(task_id)  # raises TaskNotFoundError
    specs = _variable_specs(definition)

    by_rule: dict[str, list[OutcomeRuleSpec]] = {}
    for row in definition.outcome_rules:
        if row.task_id == task_id:
            by_rule.setdefault(row.rule_id, []).append(row)

    matching: list[tuple[int, str, dict[str, Any]]] = []
    for rule_id, rows in by_rule.items():
        rows.sort(key=lambda r: r.condition_seq)
        merged = _merge_rule_rows(rule_id, rows)
        if all(evaluate_rule(r, context, variables=specs, strict=strict) for r in rows):
            matching.append((merged["priority"], rule_id, merged))
    matching.sort(key=lambda m: (m[0], m[1]))

    current: dict[str, Any] = dict(context)
    actions: list[OutcomeAction] = []
    for priority, rule_id, m in matching:
        set_value: Any = m["set_value"]  # raw when there is no set_variable (e.g. SET_VARIANT)
        if m["set_variable"]:
            spec = specs.get(m["set_variable"])
            raw = m["set_value"]
            set_value = (
                _coerce_and_check(spec, raw) if spec is not None and raw is not None else raw
            )
            current = set_variable(current, m["set_variable"], set_value)

        guard_passed: bool | None = None
        if m["guard_rule_group_id"]:
            guard_passed = evaluate_rule_group(
                rules_in_group(definition, m["guard_rule_group_id"]),
                None,
                current,
                variables=specs,
                strict=strict,
            )

        actions.append(
            OutcomeAction(
                rule_id=rule_id,
                priority=priority,
                outcome_code=m["outcome_code"],
                action_code=m["action_code"],
                target_task_id=m["target_task_id"],
                set_variable=m["set_variable"],
                set_value=set_value,
                guard_rule_group_id=m["guard_rule_group_id"],
                guard_passed=guard_passed,
                forced_not_applicable=guard_passed is False and m["target_task_id"] is not None,
                updated_context=dict(current),
            )
        )
    return tuple(actions)
