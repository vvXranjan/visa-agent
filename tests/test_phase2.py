
import pytest
from fastapi.testclient import TestClient

from visa_agent.appointments.board import SlotBoard, find_city
from visa_agent.collection.store import DocumentStore
from visa_agent.conversation.flow import DiscoveryChat
from visa_agent.expert import review
from visa_agent.journey import customer as journey
from visa_agent.journey.retention import purge
from visa_agent.submission import pack

from test_collection import IN1, IN2, STATEMENT, T, pdf, png


def approved_case(chat, uid, trip=("Germany 6", "1 June to 7 June 2027")):
    for m in ["hi", trip[0], trip[1], "1", "1", "31", "10/03/2019 and 09/03/2029", "1", "no", "START", "AGREE"]:
        chat.handle(uid, m, today=T)
    chat.handle(uid, f"{IN1}\n{IN2}", today=T)
    chat.handle_file(uid, "me.png", png(600, 771), today=T)
    chat.handle_file(uid, "s.pdf", pdf(STATEMENT), today=T)
    s = chat.store.get(uid)
    for i in list(s.collection["items"]):
        if i["status"] == "pending":
            chat.handle_file(uid, f"{i['id']}.pdf", b"%PDF-1.4 x", doc_id=i["id"], today=T)
    s = chat.store.get(uid)
    for i in s.collection["items"]:
        if not i.get("prepared_by_us"):
            review.decide_document(s, i["id"], "approved", "Priya")
    review.approve_file(s, "Priya")
    chat.store.save(s)
    return s


@pytest.fixture()
def chat(brain, tmp_path):
    return DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))


def test_form_fields_and_letter(chat):
    s = approved_case(chat, "f1")
    fields = {f["key"]: f for f in pack.form_fields(s)}
    assert fields["surname"]["value"] == "SHARMA" and fields["surname"]["source"] == "passport"
    assert fields["main_destination"]["value"] == "Germany"
    assert fields["home_address"]["value"] == pack.TO_FILL
    assert fields["arrival"]["value"] == "01/06/2027"
    fields2 = {f["key"]: f for f in pack.form_fields(s, {"home_address": "12 MG Road, Jaipur"})}
    assert fields2["home_address"]["source"] == "expert"
    letter = pack.draft_cover_letter(s, pack.form_fields(s))
    assert "Rahul Kumar Sharma" in letter and "Z1234567" in letter and "Germany" in letter


def test_itinerary_covers_every_day(chat):
    s = approved_case(chat, "f2", ("France 3, Switzerland 3", "10 May to 16 May 2027"))
    rows = pack.itinerary(s)
    assert rows[0]["plan"] == "Fly from India to France"
    assert rows[-1] == {"date": "2027-05-16", "plan": "Fly back to India"}
    assert any(r["plan"] == "Travel to Switzerland" for r in rows)
    assert len(rows) == 7


def test_pack_pdf_builds(chat):
    s = approved_case(chat, "f3")
    data = pack.build_pdf(s, pack.form_fields(s), pack.draft_cover_letter(s, pack.form_fields(s)), "Priya")
    assert data[:5] == b"%PDF-" and len(data) > 3000


def test_appointment_flow(chat, tmp_path, monkeypatch):
    monkeypatch.setenv("VISA_AGENT_DATA_DIR", str(tmp_path))
    s = approved_case(chat, "f4")
    assert "Which city can you go to" in s.outbox[-1]
    r = chat.handle("f4", "Mumbai please", today=T)
    assert "Got it: Mumbai" in r[0] and "No open Germany appointments in Mumbai" in r[1]

    board = SlotBoard()
    slot = board.add("DE", "Mumbai", "2027-01-12", "Ops Ravi")
    assert journey.notify_slot(chat, slot) == 1
    assert "An appointment just opened" in chat.store.get("f4").outbox[-1]
    board.add("DE", "Delhi", "2027-01-13", "Ops Ravi")          # other city: no match
    board.add("FR", "Mumbai", "2027-01-14", "Ops Ravi")         # other country: no match

    r = chat.handle("f4", "what's open?", today=T)
    assert "12 Jan 2027" in r[0] and "13 Jan" not in r[0] and "14 Jan" not in r[0]
    r = chat.handle("f4", "Booked 12 Jan 2027", today=T)
    assert "Tuesday 12 January 2027 in Mumbai" in r[0]
    s = chat.store.get("f4")
    assert s.collection["case"]["state"] == "slot_booked"


def test_status_updates(chat):
    s = approved_case(chat, "f5", ("Japan 6", "1 June to 7 June 2027"))       # e-visa: no appointment
    assert "files your e-visa" in s.outbox[-1]
    sent = []
    with pytest.raises(journey.JourneyError):
        journey.set_status(s, "approved", "Priya")                            # can't skip submitted
    journey.set_status(s, "submitted", "Priya", reference="JP-123", notify=sent.append)
    assert "reference JP-123" in sent[-1]
    with pytest.raises(journey.JourneyError, match="say what"):
        journey.set_status(s, "more_info_requested", "Priya")
    journey.set_status(s, "more_info_requested", "Priya", note="Hotel booking for night 3")
    chat.store.save(s)
    r = chat.handle_file("f5", "hotel3.pdf", b"%PDF-1.4 x", today=T)
    assert "Extra document 1" in r[0]
    s = chat.store.get("f5")
    journey.set_status(s, "approved", "Priya", notify=sent.append)
    journey.set_status(s, "delivered", "Priya")
    journey.set_status(s, "closed", "Priya")
    assert s.collection["case"]["state"] == "closed"
    assert [e["actor"] for e in s.collection["case"]["history"][-5:]] == ["human:Priya"] * 5


def test_purge_closed_cases(chat):
    from datetime import datetime, timedelta, timezone
    s = approved_case(chat, "f6", ("Japan 6", "1 June to 7 June 2027"))
    for st in ["submitted", "approved", "delivered", "closed"]:
        journey.set_status(s, st, "Priya")
    chat.store.save(s)
    assert purge(days=30, chat=chat) == 0                                    # too recent
    later = datetime.now(timezone.utc) + timedelta(days=31)
    assert purge(days=30, chat=chat, now=later) == 1
    assert chat.store.get("f6").collection is None


def test_find_city():
    assert find_city("I can go to bangalore") == "Bengaluru"
    assert find_city("New Delhi") == "Delhi"
    assert find_city("nowhere") is None


def test_expert_pack_and_slots_api(tmp_path, monkeypatch):
    from visa_agent import api
    monkeypatch.setenv("VISA_AGENT_EXPERT_TOKEN", "k")
    api._chat = None
    client = TestClient(api.app)
    chat = api.get_chat()
    approved_case(chat, "web-packflow0000010000")
    client.post("/expert/login", json={"token": "k"})
    p = client.get("/expert/cases/web-packflow0000010000/pack").json()
    assert "Dear Sir or Madam" in p["letter"] and any(f["value"] == "TO FILL" for f in p["fields"])
    made = client.post("/expert/cases/web-packflow0000010000/pack", json={"expert": "Priya", "letter": p["letter"],
                                                        "overrides": {"home_address": "12 MG Road", "employer": "Acme Pvt Ltd, Jaipur"}}).json()
    assert made["pack"]["by"] == "Priya"
    assert "I work at Acme Pvt Ltd," in made["letter"] and "[employer name]" not in made["letter"]
    assert client.get("/expert/cases/web-packflow0000010000/pack/file").content[:5] == b"%PDF-"
    st = client.get("/updates", params={"user_id": "web-packflow0000010000"}).json()
    assert st["collection"]["pack_ready"] and any("submission pack is ready" in m for m in st["replies"])
    assert client.get("/my/pack", params={"user_id": "web-packflow0000010000", "key": "wrong"}).status_code == 404
    assert client.get("/my/pack", params={"user_id": "web-packflow0000010000", "key": st["key"]}).content[:5] == b"%PDF-"

    client.post("/chat", json={"user_id": "web-packflow0000010000", "text": "Chennai"})
    out = client.post("/expert/slots", json={"country": "DE", "city": "Chennai", "date": "2027-01-20", "expert": "Ravi"}).json()
    assert out["customers_told"] == 1
    assert client.get("/expert/slots").json()["slots"][0]["matches"] == 1
    st = client.post("/chat", json={"user_id": "web-packflow0000010000", "text": "booked 20 Jan 2027"}).json()
    assert st["collection"]["appointment"]["date"] == "2027-01-20"
    r = client.post("/expert/cases/web-packflow0000010000/status", json={"status": "submitted", "expert": "Priya", "reference": "DE-9"})
    assert r.status_code == 200 and r.json()["state"] == "submitted"
    assert client.get("/expert/rules").json()["corridors"]
    api._chat = None


def test_us_trip_collection_skips_after_booking_docs(chat):
    for m in ["hi", "USA 10", "1 Sept to 11 Sept 2027", "3", "1", "35", "10/03/2019 and 09/03/2029", "no", "START", "AGREE"]:
        r = chat.handle("us1", m, today=T)
    assert "DS-160 form" in r[0]
    s = chat.store.get("us1")
    later = {i["id"] for i in s.collection["items"] if i.get("later")}
    assert later == {"appointment_letter", "fee_receipt"}
    assert s.collection["current"] == "passport"


def test_overview_numbers(chat):
    from visa_agent.analytics import overview
    s = approved_case(chat, "o1", ("Japan 6", "1 June to 7 June 2027"))
    for st in ["submitted", "approved"]:
        journey.set_status(s, st, "Priya")
    chat.store.save(s)
    approved_case(chat, "o2")
    o = overview(chat.store.all(), chat.engine.brain)
    funnel = {f["stage"]: f["count"] for f in o["funnel"]}
    assert funnel["Planned a trip"] == 2 and funnel["File approved"] == 2 and funnel["Decision"] == 1
    assert o["reviews_done"] == 2
    jp = next(r for r in o["outcomes"] if r["country"] == "JP")
    assert jp["approved"] == 1 and jp["our_refusal_pct"] == 0.0


def test_language_switch_never_restarts_the_trip(chat):
    """Found by the UI check: Hindi after the plan restarted the trip and deleted the documents,
    and Hindi while collecting documents crashed with KeyError."""
    for m in ["hi", "Germany 6", "1 June to 7 June 2027", "1", "1", "31", "10/03/2019 and 09/03/2029", "1", "no"]:
        chat.handle("u-lang", m, today=T)
    assert chat.store.get("u-lang").step == "done"
    r = chat.handle("u-lang", "hindi", today=T)
    s = chat.store.get("u-lang")
    assert s.step == "done" and s.last_result and s.lang == "hi" and "हिंदी" in r[0]
    chat.handle("u-lang", "english", today=T)
    for m in ["START", "AGREE"]:
        chat.handle("u-lang", m, today=T)
    chat.handle("u-lang", f"{IN1}\n{IN2}", today=T)
    before = chat.store.get("u-lang")
    case_id, step = before.collection["case"]["id"], before.step
    r = chat.handle("u-lang", "hindi", today=T)
    after = chat.store.get("u-lang")
    assert after.step == step and after.collection["case"]["id"] == case_id
    assert any(i["status"] != "pending" for i in after.collection["items"])
    # mid-questions it simply asks the same question again in the new language
    chat.handle("u-new", "hi", today=T)
    assert "कहाँ" in chat.handle("u-new", "hindi", today=T)[0]
