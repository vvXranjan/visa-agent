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
    uid = "web-planner00000010000"
    steps = [("NEW", "stops"), ("United Arab Emirates 3, France 4", "dates"), ("10 Feb 2027 to 17 Feb 2027", "purpose"),
             ("1", "employment"), ("1", "age"), ("30", "passport"), ("10 Mar 2019 and 9 Mar 2029", "held"),
             ("US till 2029, Schengen till 2028", "schengen_count"), ("0", "refusal"), ("no", "done")]
    for text, want in steps:
        r = client.post("/chat", json={"user_id": uid, "text": text}).json()
        assert r["step"] == want, (text, r["replies"])


def test_chat_returns_progress_trip_and_result():
    uid = "web-chattest0000010000"
    r = client.post("/chat", json={"user_id": uid, "text": "NEW"}).json()
    assert r["step"] == "stops" and r["progress"] == 0
    r = client.post("/chat", json={"user_id": uid, "text": "Nepal 5"}).json()
    assert r["trip"]["stops"] == [["NP", 5]] and r["progress"] > 0
    assert r["result"] is None


def test_serverless_refuses_to_invent_keys(monkeypatch):
    """On Vercel a missing key must fail loudly, not create a per-instance key."""
    import pytest
    from visa_agent.collection.store import DocumentStore
    from visa_agent.expert.review import expert_token
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("VISA_AGENT_DATA_KEY", raising=False)
    monkeypatch.delenv("VISA_AGENT_EXPERT_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="VISA_AGENT_DATA_KEY is not set"):
        DocumentStore()
    with pytest.raises(RuntimeError, match="VISA_AGENT_EXPERT_TOKEN is not set"):
        expert_token()


def test_upload_limit_follows_host(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    assert client.get("/config").json()["max_upload_bytes"] == 10 * 1024 * 1024
    monkeypatch.setenv("VERCEL", "1")
    assert client.get("/config").json()["max_upload_bytes"] == 4 * 1024 * 1024


def test_cron_needs_the_secret(monkeypatch):
    monkeypatch.delenv("CRON_SECRET", raising=False)
    assert client.get("/cron/tick").status_code == 401          # no secret set: always refused
    monkeypatch.setenv("CRON_SECRET", "x")
    assert client.get("/cron/tick", headers={"Authorization": "Bearer y"}).status_code == 401
    assert client.get("/cron/nope", headers={"Authorization": "Bearer x"}).status_code == 404


def test_rate_limit_cannot_be_dodged_with_a_fake_forwarded_header(monkeypatch):
    from visa_agent import api
    monkeypatch.setitem(api._LIMITS, "/countries", 3)
    api._hits.clear()
    codes = [client.get("/countries", headers={"x-forwarded-for": f"1.2.3.{i}, 9.9.9.9"}).status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]       # the proxy-added last hop counts, not the spoofed first one
    api._hits.clear()


def test_demo_samples_only_for_demo_trips(monkeypatch):
    monkeypatch.delenv("VISA_AGENT_DEMO", raising=False)
    assert client.get("/demo/sample/photo", params={"user_id": "web-realuser0000010000"}).status_code == 400
    assert client.get("/demo/sample/../x", params={"user_id": "demo-a"}).status_code in (400, 404)
    r = client.get("/demo/sample/bank_statement", params={"user_id": "demo-samples0000010000"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store"
    lines = client.get("/demo/passport-lines").json()
    assert len(lines["line1"]) == 44 and len(lines["line2"]) == 44
    monkeypatch.setenv("VISA_AGENT_DEMO", "0")
    assert client.get("/demo/sample/photo", params={"user_id": "demo-samples0000010000"}).status_code == 404
    assert client.get("/demo/config").json() == {"enabled": False}


def test_demo_trip_runs_every_real_check():
    """A demo trip goes through the same pipeline: samples must pass the real checks."""
    from datetime import date
    uid = "demo-pipeline000010000"
    exp = date.fromisoformat(client.get("/demo/passport-lines").json()["expires"])
    for m in ["NEW", "France 5, Switzerland 3", "10 Feb 2027 to 18 Feb 2027", "1", "1", "34",
              f"10 Mar 2019 and {exp:%d %b %Y}", "0", "no", "START", "AGREE"]:
        r = client.post("/chat", json={"user_id": uid, "text": m}).json()
    for item in r["collection"]["items"]:
        if item["prepared_by_us"]:
            continue
        f = client.get(f"/demo/sample/{item['id']}", params={"user_id": uid})
        r = client.post("/upload", data={"user_id": uid, "doc_id": item["id"]},
                        files={"file": ("s" + (".pdf" if f.content[:4] == b"%PDF" else ".png"), f.content)}).json()
    p = client.get("/demo/passport-lines").json()
    r = client.post("/chat", json={"user_id": uid, "text": p["line1"] + "\n" + p["line2"]}).json()
    items = {i["id"]: i for i in r["collection"]["items"]}
    assert items["photo"]["status"] == "ok"
    assert items["bank_statement"]["status"] == "ok", items["bank_statement"]["messages"]
    assert items["passport"]["status"] == "ok", items["passport"]["messages"]
    assert r["collection"]["money"]["salary_credits"] == 3
    assert {c["code"] for c in r["collection"]["consistency"]} >= {"name_bank_ok"}
    assert r["collection"]["case_state"] == "in_review"
