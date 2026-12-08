"""Where is my visa: stage, obstacles, expected decision, official tracking, pasted updates."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from visa_agent.discovery.engine import DiscoveryEngine
from visa_agent.journey.insight import insight
from visa_agent.journey.updates import read_update
from visa_agent.models import TripRequest

T = date(2027, 1, 10)


# ---------- reading pasted status messages ----------

@pytest.mark.parametrize("text,stage", [
    ("Your application has been received at the Visa Application Centre, New Delhi.", "submitted"),
    ("Biometrics captured successfully for reference DEU12345678.", "biometrics"),
    ("Your application is under process at the Embassy of Germany.", "with_consulate"),
    ("Your application has been forwarded to the Embassy.", "with_consulate"),
    ("Administrative Processing: Your visa case is currently undergoing necessary administrative processing.", "admin_processing"),
    ("The Embassy requests additional documents: please provide the following.", "more_info"),
    ("Your processed passport has been dispatched from the Embassy and is ready for collection.", "decision_made"),
    ("Your passport has been handed over to the courier.", "decision_made"),
    ("Issued: Your visa is in final processing.", "approved"),
    ("Your e-visa has been approved. Download it from the portal.", "approved"),
    ("Refused: A U.S. consular officer has adjudicated and refused your visa application.", "refused"),
    ("Your application has not been approved.", "refused"),
])
def test_read_update_stages(text, stage):
    r = read_update(text)
    assert r and r["stage"] == stage, (text, r)


def test_read_update_unknown_and_reference():
    assert read_update("hello, when is my visa?") is None
    assert read_update("") is None
    r = read_update("Reference No: DEU/NDL/2027/0012345. Your application has been received at the centre.")
    assert r["reference"] == "DEU/NDL/2027/0012345"


# ---------- insight ----------

def _result(brain, country="DE", depart=date(2027, 3, 1), nights=7):
    req = TripRequest.model_validate({"passport": {"nationality": "IN", "expires": "2033-01-01"},
                                      "stops": [{"country": country, "nights": nights, "order": 1}],
                                      "depart": depart.isoformat(), "return": (depart + timedelta(days=nights)).isoformat(),
                                      "today": T.isoformat()})
    return DiscoveryEngine(brain).run(req).model_dump(mode="json"), req


def _session(brain, state, history=(), items=(), appointment=None, country="DE", depart=date(2027, 3, 1), reports=()):
    result, req = _result(brain, country, depart)
    hist = [{"to_state": st, "at": f"{d.isoformat()}T10:00:00+00:00", "note": note} for st, d, note in history]
    col = {"case": {"state": state, "history": hist}, "items": list(items), "appointment": appointment,
           "consistency": [], "tracking_reports": list(reports)}
    return SimpleNamespace(collection=col, last_result=result, data={"depart": depart.isoformat()})


def codes(i):
    return [o["code"] for o in i["obstacles"]]


def test_collecting_lists_missing_and_broken_documents(brain):
    items = [{"id": "passport", "label": "Passport", "status": "ok"},
             {"id": "photo", "label": "Photo", "status": "problem"},
             {"id": "bank_statement", "label": "Bank statement", "status": "pending"},
             {"id": "cover_letter", "label": "Cover letter", "status": "pending", "prepared_by_us": True}]
    i = insight(_session(brain, "collecting", items=items), today=T)
    assert i["stages"][0]["state"] == "now" and i["headline"] == "Collecting your documents"
    assert codes(i)[:2] == ["docs_to_fix", "docs_missing"]
    assert "Bank statement" in i["obstacles"][1]["detail"] and "Cover letter" not in i["obstacles"][1]["detail"]
    assert i["eta"]["basis"].startswith("if you submit by")


def test_ready_without_appointment_and_deadline(brain):
    # Schengen: last day to submit is 15 days before departure.
    i = insight(_session(brain, "ready_to_file", depart=T + timedelta(days=20)), today=T)
    o = next(o for o in i["obstacles"] if o["code"] == "no_appointment")
    assert o["severity"] == "block" and o["action"] == "appt" and "5 days left" in o["detail"]
    late = insight(_session(brain, "ready_to_file", depart=T + timedelta(days=10)), today=T)
    assert "too_late" in codes(late)


def test_submitted_eta_and_overdue(brain):
    sub = T - timedelta(days=10)
    i = insight(_session(brain, "submitted", history=[("submitted", sub, "")]), today=T)
    assert i["eta"]["from"] == (sub + timedelta(days=15)).isoformat()
    assert i["eta"]["to"] == (sub + timedelta(days=45)).isoformat()
    assert i["eta"]["status"] == "on_time" and "after you submitted" in i["eta"]["basis"]
    assert "overdue" not in codes(i)
    old = insight(_session(brain, "submitted", history=[("submitted", T - timedelta(days=50), "")], depart=T + timedelta(days=60)), today=T)
    o = next(o for o in old["obstacles"] if o["code"] == "overdue")
    assert o["action"] == "track" and "50 days" in o["title"]


def test_decision_after_departure_is_flagged(brain):
    i = insight(_session(brain, "submitted", history=[("submitted", T, "")], depart=T + timedelta(days=10)), today=T)
    assert i["eta"]["status"] == "late" and "after_departure" in codes(i)


def test_more_info_shows_what_the_consulate_asked(brain):
    i = insight(_session(brain, "more_info_requested", history=[("submitted", T - timedelta(days=5), ""),
                                                               ("more_info_requested", T, "Hotel booking for 3 Mar")]), today=T)
    o = i["obstacles"][0]
    assert o["code"] == "more_info" and o["severity"] == "block" and "Hotel booking" in o["detail"]


def test_decided_has_no_eta(brain):
    i = insight(_session(brain, "approved", history=[("approved", T, "")]), today=T)
    assert i["eta"] is None and i["headline"] == "Visa approved"


def test_tracking_pages_follow_the_consulate(brain):
    de = insight(_session(brain, "submitted", history=[("submitted", T, "")]), today=T)
    assert de["tracking"][0]["url"].endswith("/deu/track-application") and de["tracking"][0]["confirmed"]
    fr = insight(_session(brain, "submitted", history=[("submitted", T, "")], country="FR"), today=T)
    assert fr["tracking"][0]["url"].endswith("/fra/track-application") and fr["tracking"][0]["confirmed"] is False
    us = insight(_session(brain, "submitted", history=[("submitted", T, "")], country="US", depart=T + timedelta(days=120)), today=T)
    assert "ceac.state.gov" in us["tracking"][0]["url"]


def test_reported_admin_processing_is_shown_not_trusted(brain):
    rep = {"at": "2027-01-10T12:00:00+00:00", "stage": "admin_processing", "label": "Administrative processing"}
    i = insight(_session(brain, "submitted", history=[("submitted", T, "")], reports=[rep]), today=T)
    assert "reported_admin_processing" in codes(i)
    assert i["state"] == "submitted"       # a customer report never moves the case


# ---------- API ----------

@pytest.fixture()
def fresh_limits():
    """This test sends a dozen chat messages; don't leave them counted against later tests."""
    from visa_agent import api
    api._hits.clear()
    yield
    api._hits.clear()


def test_track_endpoint(fresh_limits):
    from fastapi.testclient import TestClient
    from visa_agent import api
    c = TestClient(api.app)
    import uuid
    uid = "web-track-" + uuid.uuid4().hex[:16]
    for m in ["hi", "Germany 6", "1 June to 7 June 2027", "1", "1", "31", "10/03/2019 and 09/03/2029", "1", "no", "START", "AGREE"]:
        r = c.post("/chat", json={"user_id": uid, "text": m})
    state = r.json()
    assert state["collection"]["insight"]["headline"]
    assert c.post("/my/track", json={"user_id": uid, "key": "wrong", "text": "x"}).status_code == 404
    bad = c.post("/my/track", json={"user_id": uid, "key": state["key"], "text": "hello there friend"}).json()
    assert bad["read"] is None
    ok = c.post("/my/track", json={"user_id": uid, "key": state["key"],
                                   "text": "Reference No: DEU12345678. Your application is under process at the Embassy."}).json()
    assert ok["read"]["stage"] == "with_consulate"
    assert ok["collection"]["reference"] == "DEU12345678"
    assert ok["collection"]["insight"]["reports"][-1]["label"] == "With the consulate"
