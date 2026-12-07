import pytest

from visa_agent.models import ReviewStatus
from visa_agent.rules_brain import conditions
from visa_agent.rules_brain.conditions import ConditionError, Facts, evaluate
from visa_agent.rules_brain.loader import RulesBrain


def test_all_corridors_load_and_have_sources(brain):
    ids = {c.id for c in brain.corridors()}
    assert {"in-schengen", "in-gb", "in-ae", "in-jp", "in-vn", "in-np", "in-bt"} <= ids
    for c in brain.corridors():
        assert c.sources, c.id


def test_schengen_country_maps_to_schengen_corridor(brain):
    assert brain.get("IN", "DE").id == "in-schengen"
    assert brain.get("IN", "CH").id == "in-schengen"
    assert brain.get("IN", "US").id == "in-us"
    assert brain.get("IN", "TR") is None


def test_strict_mode_hides_draft_rules():
    strict = RulesBrain.load(strict=True)
    assert all(c.status == ReviewStatus.DRAFT for c in strict.corridors())
    assert strict.get("IN", "FR") is None


@pytest.mark.parametrize("expr,facts,expected", [
    ("always", Facts(), True),
    ("employment == salaried", Facts(employment="salaried"), True),
    ("employment == salaried", Facts(employment="student"), False),
    ("employment in [self_employed, business_owner]", Facts(employment="business_owner"), True),
    ("age < 18", Facts(age=12), True),
    ("age < 18", Facts(age=None), False),
    ("past_refusal", Facts(past_refusal=True), True),
    ("not first_schengen", Facts(first_schengen=False), True),
    ("holds_any(US, GB)", Facts(valid_holdings={"GB"}), True),
    ("holds_any(US, GB)", Facts(valid_holdings={"JP"}), False),
    ("employment == salaried and age >= 18", Facts(employment="salaried", age=30), True),
])
def test_conditions(expr, facts, expected):
    assert evaluate(expr, facts) is expected


def test_bad_condition_fails_loudly():
    with pytest.raises(ConditionError):
        conditions.validate("employment ~= salaried")
    with pytest.raises(ConditionError):
        conditions.validate("always and import os")
