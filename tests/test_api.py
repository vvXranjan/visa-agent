from fastapi.testclient import TestClient

from visa_agent.api import app

client = TestClient(app)


def test_health_and_rules():
    assert client.get("/health").json()["corridors"] >= 5
    assert any(r["id"] == "in-schengen" for r in client.get("/rules").json())


def test_discover_endpoint():
    body = {
        "passport": {"nationality": "IN", "expires": "2030-01-01"},
        "stops": [{"country": "DE", "nights": 6, "order": 1}],
        "depart": "2027-06-01", "return": "2027-06-07",
        "employment": "salaried", "today": "2026-12-06",
    }
    r = client.post("/discover", json=body)
    assert r.status_code == 200
    assert r.json()["authorisations"][0]["apply_to"] == "DE"


def test_mrz_endpoint():
    r = client.post("/mrz/parse", json={
        "line1": "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "line2": "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
    })
    assert r.status_code == 200 and r.json()["surname"] == "ERIKSSON"


def test_web_pages_served():
    for path, marker in [("/", "Check my visa"), ("/app", "Your documents"), ("/classic", "Visa Agent")]:
        r = client.get(path)
        assert r.status_code == 200 and marker in r.text, path


def test_countries_lists_searchable_names():
    rows = client.get("/countries").json()
    by = {r["code"]: r for r in rows}
    assert by["FR"]["schengen"] and by["FR"]["covered"]
    assert not by["AE"]["schengen"] and by["AE"]["covered"]
    assert "SCHENGEN" not in by


def test_destinations_come_from_rules_and_never_invent_fees():
    rows = client.get("/destinations").json()
    codes = [r["code"] for r in rows]
    assert codes[0] == "SCHENGEN" and "NP" in codes
    sch = rows[0]
    assert sch["fee"] == "90 EUR" and sch["kind"] == "embassy_visa"
    nepal = next(r for r in rows if r["code"] == "NP")
    assert nepal["kind"] == "visa_free" and nepal["fee"] is None


def test_planner_answers_parse_in_order():
    """The /app planner sends these exact strings; they must all be accepted."""
    uid = "web-planner"
    steps = [("NEW", "stops"), ("United Arab Emirates 3, France 4", "dates"), ("10 Feb 2027 to 17 Feb 2027", "purpose"),
             ("1", "employment"), ("1", "age"), ("30", "passport"), ("10 Mar 2019 and 9 Mar 2029", "held"),
             ("US till 2029, Schengen till 2028", "schengen_count"), ("0", "refusal"), ("no", "done")]
    for text, want in steps:
        r = client.post("/chat", json={"user_id": uid, "text": text}).json()
        assert r["step"] == want, (text, r["replies"])


def test_chat_returns_progress_trip_and_result():
    uid = "web-test"
    r = client.post("/chat", json={"user_id": uid, "text": "NEW"}).json()
    assert r["step"] == "stops" and r["progress"] == 0
    r = client.post("/chat", json={"user_id": uid, "text": "Nepal 5"}).json()
    assert r["trip"]["stops"] == [["NP", 5]] and r["progress"] > 0
    assert r["result"] is None
