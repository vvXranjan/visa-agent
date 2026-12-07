from visa_agent.discovery.engine import add_months, schengen_main_destination
from visa_agent.models import Verdict

from conftest import trip


def codes(result):
    return {f.code for f in result.flags}


def test_simple_schengen_trip_is_go(engine):
    r = engine.run(trip())
    assert r.verdict == Verdict.GO
    a = r.authorisations[0]
    assert a.destination == "SCHENGEN" and a.apply_to == "FR"
    assert a.rule_version == "in-schengen@1"
    assert r.unreviewed_rules is True


def test_main_destination_is_longest_stay(engine):
    r = engine.run(trip(stops=[
        {"country": "FR", "nights": 3, "order": 1},
        {"country": "CH", "nights": 5, "order": 2},
    ], **{"return": "2027-05-18"}))
    assert r.authorisations[0].apply_to == "CH"


def test_main_destination_tie_goes_to_first_entry():
    req = trip(stops=[
        {"country": "IT", "nights": 4, "order": 2},
        {"country": "DE", "nights": 4, "order": 1},
    ], **{"return": "2027-05-18"})
    assert schengen_main_destination(req) == "DE"


def test_passport_expiring_too_soon_blocks(engine):
    r = engine.run(trip(passport={"nationality": "IN", "expires": "2027-07-01"}))
    assert r.verdict == Verdict.NO_GO
    assert "passport_validity" in codes(r)


def test_old_passport_blocks_schengen(engine):
    r = engine.run(trip(passport={"nationality": "IN", "issued": "2016-01-01", "expires": "2030-01-01"}))
    assert "passport_too_old" in codes(r)


def test_too_late_to_apply(engine):
    r = engine.run(trip(depart="2026-12-15", **{"return": "2026-12-20"}))
    assert r.verdict == Verdict.NO_GO
    assert "too_late" in codes(r)


def test_slot_wait_puts_trip_at_risk(engine):
    # 40 days out: 30-day slot wait leaves no room before the 15-day cutoff
    r = engine.run(trip(depart="2027-01-15", **{"return": "2027-01-20"}))
    assert r.verdict == Verdict.AT_RISK
    assert "slot_risk" in codes(r)


def test_over_90_days_in_schengen_blocks(engine):
    r = engine.run(trip(stops=[{"country": "FR", "nights": 95, "order": 1}], **{"return": "2027-08-13"}))
    assert "schengen_90" in codes(r)
    assert r.verdict == Verdict.NO_GO


def test_high_refusal_country_warns(engine):
    r = engine.run(trip(stops=[{"country": "SI", "nights": 5, "order": 1}]))
    assert "high_refusal_rate" in codes(r)


def test_cascade_eligibility(engine):
    r = engine.run(trip(prior_schengen_visas=[
        {"issued": "2024-04-01", "validity_days": 30},
        {"issued": "2025-06-01", "validity_days": 30},
    ]))
    assert "cascade_eligible" in codes(r)


def test_checklist_depends_on_employment(engine):
    salaried = {d.id for d in engine.run(trip()).authorisations[0].checklist}
    business = {d.id for d in engine.run(trip(employment="business_owner")).authorisations[0].checklist}
    assert "salary_slips" in salaried and "salary_slips" not in business
    assert "business_proof" in business


def test_child_fee(engine):
    fees = engine.run(trip(age=8)).authorisations[0].fees
    assert [f.amount for f in fees if f.label == "Visa fee"] == [45]


def test_uae_voa_with_valid_us_visa(engine):
    r = engine.run(trip(stops=[{"country": "AE", "nights": 5, "order": 1}],
                        held_documents=[{"issuer": "US", "kind": "visa", "expires": "2030-01-01"}]))
    assert r.authorisations[0].option_id == "ae-voa-14"


def test_uae_evisa_without_qualifying_visa(engine):
    r = engine.run(trip(stops=[{"country": "AE", "nights": 5, "order": 1}]))
    a = r.authorisations[0]
    assert a.option_id == "ae-tourist-evisa"
    # e-visa is planned about 30 days before travel, not months ahead
    assert a.timeline.planned_submit.isoformat() == "2027-04-10"


def test_expired_held_visa_does_not_count(engine):
    r = engine.run(trip(stops=[{"country": "AE", "nights": 5, "order": 1}],
                        held_documents=[{"issuer": "GB", "expires": "2026-12-31"}]))
    assert r.authorisations[0].option_id == "ae-tourist-evisa"


def test_unsupported_destination_needs_expert(engine):
    r = engine.run(trip(stops=[{"country": "TR", "nights": 7, "order": 1}]))
    assert r.verdict == Verdict.NEEDS_EXPERT
    assert r.unsupported == ["TR"]


def test_past_refusal_needs_expert(engine):
    r = engine.run(trip(past_refusal=True))
    assert r.verdict == Verdict.NEEDS_EXPERT
    ids = {d.id for d in r.authorisations[0].checklist}
    assert "refusal_explanation" in ids


def test_multi_country_trip(engine):
    r = engine.run(trip(stops=[
        {"country": "FR", "nights": 3, "order": 1},
        {"country": "CH", "nights": 5, "order": 2},
        {"country": "GB", "nights": 4, "order": 3},
    ], **{"return": "2027-05-22"}))
    assert {a.destination for a in r.authorisations} == {"SCHENGEN", "GB"}


def test_add_months_end_of_month():
    from datetime import date
    assert add_months(date(2027, 1, 31), 1) == date(2027, 2, 28)
    assert add_months(date(2027, 5, 15), -36) == date(2024, 5, 15)


def test_family_visit_to_uae_has_an_option(engine):
    r = engine.run(trip(purpose="family_visit", stops=[{"country": "AE", "nights": 4, "order": 1}]))
    assert r.authorisations[0].option_id == "ae-tourist-evisa"
    assert r.verdict == Verdict.GO


def test_rules_gap_goes_to_expert_not_no_go(engine):
    r = engine.run(trip(purpose="business", stops=[{"country": "JP", "nights": 4, "order": 1}]))
    assert r.verdict == Verdict.NEEDS_EXPERT
    assert "no_option" in codes(r)


def test_us_interview_wait_longer_than_trip_lead_time(engine):
    r = engine.run(trip(stops=[{"country": "US", "nights": 10, "order": 1}], depart="2027-09-01", **{"return": "2027-09-11"}))
    assert "no_slot_before_departure" in codes(r)
    assert "decision_after_departure" not in codes(r)
    msg = next(f.message for f in r.flags if f.code == "no_slot_before_departure")
    assert "01 Sep 2027" in msg and "2027-09-01" not in msg
