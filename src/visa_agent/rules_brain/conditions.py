"""A tiny, safe condition language for rules.

Rules are written by people, so the language stays small and readable:

    always
    employment == salaried
    employment in [self_employed, business_owner]
    age < 18
    past_refusal
    first_schengen
    holds_any(US, GB, SCHENGEN)
    not first_schengen

No eval(). Unknown syntax raises ConditionError so a bad rule fails loudly in CI.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional


class ConditionError(ValueError):
    pass


@dataclass
class Facts:
    """What a condition can look at. Built from a TripRequest."""
    employment: Optional[str] = None
    age: Optional[int] = None
    purpose: str = "tourism"
    past_refusal: bool = False
    first_schengen: bool = True
    valid_holdings: set[str] = field(default_factory=set)  # issuers of valid visas/permits
    on_date: Optional[date] = None


_CMP = re.compile(r"^(employment|purpose|age)\s*(==|!=|<|<=|>|>=)\s*([\w.-]+)$")
_IN = re.compile(r"^(employment|purpose)\s+in\s+\[([^\]]*)\]$")
_HOLDS = re.compile(r"^holds_any\(([^)]*)\)$")
_BOOL = {"past_refusal", "first_schengen"}


def evaluate(expr: str, facts: Facts) -> bool:
    expr = expr.strip()
    if expr in ("always", ""):
        return True
    if expr.startswith("not "):
        return not evaluate(expr[4:], facts)
    if " and " in expr:
        return all(evaluate(p, facts) for p in expr.split(" and "))
    if " or " in expr:
        return any(evaluate(p, facts) for p in expr.split(" or "))
    if expr in _BOOL:
        return bool(getattr(facts, expr))

    m = _HOLDS.match(expr)
    if m:
        wanted = {x.strip().upper() for x in m.group(1).split(",") if x.strip()}
        return bool(wanted & facts.valid_holdings)

    m = _IN.match(expr)
    if m:
        field_, items = m.group(1), m.group(2)
        options = {x.strip() for x in items.split(",") if x.strip()}
        return getattr(facts, field_) in options

    m = _CMP.match(expr)
    if m:
        field_, op, raw = m.groups()
        left = getattr(facts, field_)
        if field_ == "age":
            if left is None:
                return False
            right: object = int(raw)
        else:
            right = raw
        if left is None:
            return op == "!="
        return {
            "==": left == right,
            "!=": left != right,
            "<": left < right,    # type: ignore[operator]
            "<=": left <= right,  # type: ignore[operator]
            ">": left > right,    # type: ignore[operator]
            ">=": left >= right,  # type: ignore[operator]
        }[op]

    raise ConditionError(f"cannot parse condition: {expr!r}")


def validate(expr: str) -> None:
    """Raise ConditionError if any part of expr is not valid syntax."""
    expr = expr.strip()
    if expr.startswith("not "):
        return validate(expr[4:])
    for sep in (" and ", " or "):
        if sep in expr:
            for part in expr.split(sep):
                validate(part)
            return
    evaluate(expr, Facts())
