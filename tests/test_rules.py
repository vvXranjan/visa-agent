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


def test_official_sources_are_recognised():
    from visa_agent.models import is_official
    assert is_official("https://www.gov.uk/standard-visitor")
    assert is_official("https://home-affairs.ec.europa.eu/x")
    assert is_official("https://gdrfad.gov.ae/en/node/1")
    assert is_official("https://travel.state.gov/content")
    assert not is_official("https://www.godigit.com/x")
    assert not is_official("https://gov.uk.evil.com/x")
    assert not is_official("https://notgov.uk/x")


def test_approved_corridor_needs_an_official_source():
    import pytest
    from visa_agent.models import Corridor
    base = {"id": "t", "version": 1, "nationality": "IN", "destination": "XX", "status": "approved", "approved_by": "Priya",
            "options": [], "sources": [{"url": "https://blog.example.com/x"}]}
    with pytest.raises(ValueError, match="official"):
        Corridor.model_validate(base)
    base["sources"].append({"url": "https://www.gov.uk/x"})
    Corridor.model_validate(base)


def test_every_corridor_cites_an_official_source(brain):
    for c in brain.corridors():
        assert any(s.official for s in c.sources), c.id


def test_plan_lists_official_sources_first(brain):
    from visa_agent.discovery.engine import DiscoveryEngine
    from visa_agent.models import TripRequest
    req = TripRequest.model_validate({"passport": {"nationality": "IN", "expires": "2032-01-01"},
                                      "stops": [{"country": "GB", "nights": 5, "order": 1}],
                                      "depart": "2027-05-01", "return": "2027-05-06", "today": "2026-12-07"})
    a = DiscoveryEngine(brain).run(req).authorisations[0]
    assert a.sources and a.sources[0].official and "gov.uk" in a.sources[0].url


def test_rule_files_have_no_accidental_yaml_keys():
    """An unquoted comma inside a {flow: mapping} silently creates extra keys (this once cut a
    Vietnam document label short). Every document and fee must have only known keys."""
    import yaml
    from pathlib import Path
    allowed_doc = {"id", "label", "when", "detail"}
    allowed_fee = {"label", "amount", "currency", "applies_to", "note"}
    for p in (Path(__file__).resolve().parents[1] / "rules" / "corridors").glob("*.yaml"):
        data = yaml.safe_load(p.read_text())
        for o in data["options"]:
            for d in o.get("documents", []):
                assert set(d) <= allowed_doc, (p.name, d)
            for f in o.get("fees", []):
                assert set(f) <= allowed_fee, (p.name, f)
