"""Regression tests: one per bug found in the December 2026 audit, so none of them can come back.

Each test names the bug it pins. The property tests at the end fuzz the status logic and the status
message reader with generated inputs: they must never crash, and a customer's report must never move a case.
"""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from visa_agent import api
from visa_agent.journey.insight import STAGES, insight
from visa_agent.journey.updates import ORDER, read_update

client = TestClient(api.app, raise_server_exceptions=False)
PHONE = "919812345678"
T = date(2027, 1, 10)


@pytest.fixture(autouse=True)
def _fresh_limits():
    api._hits.clear()
    yield
    api._hits.clear()


# ---------- security: a phone number is not a password ----------

def _whatsapp_customer_with_a_case():
    bot = api.get_chat()
    for m in ["hi", "Germany 6", "1 June to 7 June 2027", "1", "1", "31", "10/03/2019 and 09/03/2029", "1", "no", "START", "AGREE"]:
        bot.handle(PHONE, m)
    s = bot.store.get(PHONE)
    assert s.collection, "the WhatsApp customer should have an open case"
    return s


def test_web_endpoints_refuse_whatsapp_sessions():
    """Bug: GET /updates?user_id=<phone number> returned that customer's trip, bank summary and access key."""
    s = _whatsapp_customer_with_a_case()
    assert client.get("/updates", params={"user_id": PHONE}).status_code == 404
    assert client.post("/chat", json={"user_id": PHONE, "text": "hi"}).status_code == 404
    assert client.get("/my/pack", params={"user_id": PHONE, "key": s.access_key}).status_code == 404
    assert client.post("/my/track", json={"user_id": PHONE, "key": s.access_key, "text": "Your visa has been refused."}).status_code == 404
    r = client.post("/upload", data={"user_id": PHONE, "doc_id": "photo"}, files={"file": ("a.png", b"\x89PNG", "image/png")})
    assert r.status_code == 404
    assert not api.get_chat().store.get(PHONE).collection.get("tracking_reports")


@pytest.mark.parametrize("uid", ["web-short", "web-", "WEB-0123456789abcdef", "demo-../../etc/passwd", "web-0123456789abcdef!",
                                 "x" * 30, "web-" + "a" * 65, ""])
def test_web_session_ids_must_look_random(uid):
    assert client.get("/updates", params={"user_id": uid}).status_code in (404, 422)


def test_good_web_session_id_still_works():
    r = client.post("/chat", json={"user_id": "web-0123456789abcdef0123", "text": "NEW"})
    assert r.status_code == 200 and r.json()["step"] == "stops"


def test_non_ascii_secrets_are_refused_not_crashed(monkeypatch):
    """Bug: hmac.compare_digest raises TypeError on non-ASCII str, which became a 500."""
    from visa_agent.channels import whatsapp
    from visa_agent.expert import review
    uid = "web-nonascii0000000000"
    client.post("/chat", json={"user_id": uid, "text": "NEW"})
    assert client.get("/my/pack", params={"user_id": uid, "key": "ключ"}).status_code == 404
    assert client.post("/my/track", json={"user_id": uid, "key": "é", "text": "hello there"}).status_code == 404
    monkeypatch.setenv("CRON_SECRET", "c")
    with pytest.raises(HTTPException) as e:
        api._cron_allowed("Bearer é")
    assert e.value.status_code == 401
    monkeypatch.setenv("VISA_AGENT_EXPERT_TOKEN", "letmein")
    assert review.check_cookie("é") is False and review.check_token("é") is False
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "s")
    assert whatsapp.signature_ok(b"{}", "sha256=é") is False
    assert client.post("/expert/login", json={"token": "пароль"}).status_code == 401


# ---------- WhatsApp webhook ----------

def test_unsigned_webhook_is_refused_once_whatsapp_is_live(monkeypatch):
    """Bug: with no app secret set, the webhook accepted anyone's messages, even in production."""
    from visa_agent.channels import whatsapp
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("VISA_AGENT_SERVERLESS", raising=False)
    assert whatsapp.signature_ok(b"{}", None) is True               # local testing
    monkeypatch.setenv("WHATSAPP_TOKEN", "live-token")
    assert whatsapp.signature_ok(b"{}", None) is False
    monkeypatch.delenv("WHATSAPP_TOKEN")
    monkeypatch.setenv("VISA_AGENT_SERVERLESS", "1")
    assert whatsapp.signature_ok(b"{}", None) is False
    assert client.post("/webhook/whatsapp", json={"entry": []}).status_code == 401


@pytest.mark.parametrize("body", [b"not json", b"[1,2]", b'"text"', b"null"])
def test_webhook_rejects_bodies_that_are_not_events(monkeypatch, body):
    """Bug: a body that wasn't a JSON object crashed the webhook with a 500."""
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    r = client.post("/webhook/whatsapp", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code == 400


@pytest.mark.parametrize("payload", [
    {"entry": "x"}, {"entry": [None]}, {"entry": [{"changes": [{"value": None}]}]},
    {"entry": [{"changes": [{"value": {"messages": [{"from": "9198", "type": "text"}]}}]}]},          # no id
    {"entry": [{"changes": [{"value": {"messages": [{"from": "web-abc", "id": "w1", "type": "text"}]}}]}]},
    {"entry": [{"changes": [{"value": {"messages": [{"from": "9198", "id": "w2", "type": "text", "text": "hi"}]}}]}]},
    {"entry": [{"changes": [{"value": {"statuses": [{"id": "w3", "status": "read"}]}}]}]},
])
def test_odd_webhook_events_are_skipped(monkeypatch, payload):
    from visa_agent.channels import whatsapp
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.setattr(whatsapp, "send_text", lambda to, text: True)
    r = client.post("/webhook/whatsapp", json=payload)
    assert r.status_code == 200, r.text
    assert all(m.from_number.isdigit() and m.message_id for m in whatsapp.parse_webhook(payload))


# ---------- memory ----------

def test_probing_random_ids_does_not_grow_memory():
    """Bug: the in-memory store kept an empty session for every id anyone asked about."""
    from visa_agent.conversation.flow import SessionStore
    store = SessionStore()
    for i in range(50):
        store.get(f"web-probe{i:016d}")
    assert store._mem == {}
    s = store.get("web-real000000000000")
    s.step = "dates"
    store.save(s)
    assert store.get("web-real000000000000").step == "dates"


# ---------- where is my visa ----------

def _visa(typical=15, worst=45, kind="embassy_visa"):
    return {"authorisations": [{"kind": kind, "option_name": "Schengen visa", "processing_days_typical": typical,
                                "processing_days_max": worst, "tracking": [], "timeline": {"latest_submit": "2027-02-01"}}]}


def _s(state, history=(), result=None, reports=(), depart="2027-03-01"):
    hist = [{"to_state": st_, "at": at, "note": ""} for st_, at in history]
    return SimpleNamespace(collection={"case": {"state": state, "history": hist}, "items": [], "tracking_reports": list(reports)},
                           last_result=result if result is not None else _visa(), data={"depart": depart})


def test_no_processing_time_means_no_guessed_date():
    """Bug: with no processing time on file the page promised a decision on the day of submission."""
    i = insight(_s("submitted", [("submitted", "2027-01-05T10:00:00+00:00")], result=_visa(None, None)), today=T)
    assert i["eta"] is None
    only_max = insight(_s("submitted", [("submitted", "2027-01-05T10:00:00+00:00")], result=_visa(None, 30)), today=T)
    assert only_max["eta"]["to"] == "2027-02-04"


def test_refused_visa_never_reaches_visa_in_hand():
    """Bug: a refused case showed "Visa in hand" as next, and as done once the case was closed."""
    for state, hist in [("refused", [("refused", "2027-01-09T10:00:00+00:00")]),
                        ("closed", [("refused", "2027-01-09T10:00:00+00:00"), ("closed", "2027-01-10T10:00:00+00:00")])]:
        stages = {x["key"]: x["state"] for x in insight(_s(state, hist), today=T)["stages"]}
        assert stages["passport"] == "skipped", (state, stages)
    delivered = {x["key"]: x["state"] for x in insight(_s("delivered", [("approved", "2027-01-09T10:00:00+00:00")]), today=T)["stages"]}
    assert set(delivered.values()) == {"done"}


def test_old_report_stops_warning_once_the_expert_acts():
    """Bug: a "more information" report kept warning after our expert had moved the case on."""
    rep = {"at": "2027-01-08T09:00:00+00:00", "stage": "more_info", "label": "More information requested"}
    fresh = insight(_s("submitted", [("submitted", "2027-01-05T10:00:00+00:00")], reports=[rep]), today=T)
    assert "reported_more_info" in [o["code"] for o in fresh["obstacles"]]
    later_same_day = [("submitted", "2027-01-05T10:00:00+00:00"), ("more_info_requested", "2027-01-08T11:00:00+00:00"),
                      ("submitted", "2027-01-08T15:00:00+00:00")]
    handled = insight(_s("submitted", later_same_day, reports=[rep]), today=T)
    assert not any(o["code"].startswith("reported_") for o in handled["obstacles"])


@pytest.mark.parametrize("text,stage", [
    ("Your application has been received at the VAC. Once a decision has been made by the Embassy, you will be informed.", "submitted"),
    ("If your visa is refused, the fee is not refunded. Your application has been submitted successfully.", "submitted"),
    ("We will inform you when your visa is issued. Your application was received at the Visa Application Centre.", "submitted"),
    ("Refused: your application was refused under section 221(g). Please submit the following documents.", "more_info"),
    ("Your visa application has been refused.", "refused"),
])
def test_status_messages_read_conditions_as_conditions(text, stage):
    """Bug: "once a decision has been made" read as a decision; a 221(g) notice read as a final refusal."""
    assert read_update(text)["stage"] == stage


# ---------- properties ----------

STATES = [s for _, _, states in STAGES for s in states]
stamp = st.datetimes(min_value=datetime(2026, 1, 1), max_value=datetime(2028, 1, 1)).map(
    lambda d: d.replace(tzinfo=timezone.utc).isoformat())


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(state=st.sampled_from(STATES),
       history=st.lists(st.tuples(st.sampled_from(STATES), stamp), max_size=6),
       typical=st.one_of(st.none(), st.integers(0, 120)), worst=st.one_of(st.none(), st.integers(0, 365)),
       kind=st.sampled_from(["embassy_visa", "e_visa", "eta", "visa_free"]),
       report=st.one_of(st.none(), st.tuples(st.sampled_from(ORDER), stamp)),
       depart=st.one_of(st.none(), st.dates(date(2026, 6, 1), date(2028, 6, 1)).map(str)),
       today=st.dates(date(2026, 6, 1), date(2028, 6, 1)))
def test_insight_never_crashes_and_stays_consistent(state, history, typical, worst, kind, report, depart, today):
    reports = [{"at": report[1], "stage": report[0], "label": report[0]}] if report else []
    i = insight(_s(state, history, result=_visa(typical, worst, kind), reports=reports, depart=depart), today=today)
    assert i["state"] == state                                  # reports never move the case
    assert sum(x["state"] == "now" for x in i["stages"]) <= 1
    sev = [o["severity"] for o in i["obstacles"]]
    assert sev == sorted(sev, key=["block", "warn", "info"].index)
    if i["eta"]:
        assert i["eta"]["from"] <= i["eta"]["to"]
        assert i["eta"]["status"] in ("on_time", "tight", "late", "unknown")


@settings(max_examples=400, deadline=None)
@given(st.text(max_size=400))
def test_any_pasted_text_is_read_safely(text):
    r = read_update(text)
    assert r is None or (r["stage"] in ORDER and r["label"] and r["meaning"])
    if r and "reference" in r:
        assert any(c.isdigit() for c in r["reference"]) and r["reference"] == r["reference"].upper()


# ---------- retention ----------

def test_abandoned_trips_are_deleted_after_the_retention_period(brain):
    """Bug: a visitor who answered the trip questions and left was kept forever (trip and passport dates)."""
    from visa_agent.conversation.flow import DiscoveryChat
    from visa_agent.journey.retention import purge
    chat = DiscoveryChat(brain)
    for m in ["hi", "France 5", "1 June to 6 June 2027"]:
        chat.handle("web-abandoned000000000", m)
    open_case = "web-opencase000000000"
    for m in ["hi", "Germany 6", "1 June to 7 June 2027", "1", "1", "31", "10/03/2019 and 09/03/2029", "1", "no", "START", "AGREE"]:
        chat.handle(open_case, m)
    assert purge(days=30, chat=chat) == 0
    later = datetime.now(timezone.utc) + timedelta(days=31)
    assert purge(days=30, chat=chat, now=later) == 1
    assert chat.store.get("web-abandoned000000000").data == {}
    assert chat.store.get(open_case).collection, "an open case is kept: the customer is still waiting"


# ---------- command line ----------

def test_cli_discover_prints_a_plan_and_json(capsys):
    from visa_agent.cli import main
    assert main(["discover", "examples/trip-europe.json"]) == 0
    assert "Verdict:" in capsys.readouterr().out
    assert main(["discover", "examples/trip-europe.json", "--json"]) == 0
    import json
    assert "authorisations" in json.loads(capsys.readouterr().out)


def test_cli_discover_explains_bad_files(tmp_path, capsys):
    """Bug: a missing or malformed trip file ended in a Python traceback."""
    from visa_agent.cli import main
    assert main(["discover", str(tmp_path / "none.json")]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert main(["discover", str(bad)]) == 2
    wrong = tmp_path / "wrong.json"
    wrong.write_text('{"stops": "Paris"}')
    assert main(["discover", str(wrong)]) == 2
    assert "not a valid trip" in capsys.readouterr().err


def test_cli_rules_tick_purge(capsys):
    from visa_agent.cli import main
    assert main(["rules"]) == 0
    assert "in-gb" in capsys.readouterr().out
    assert main(["tick", "--today", "2027-01-10"]) == 0
    assert "reminder" in capsys.readouterr().out
    assert main(["purge", "--days", "30"]) == 0
    assert "Deleted" in capsys.readouterr().out


def test_cli_rules_agent_on_example_pages(tmp_path, monkeypatch, capsys):
    from pathlib import Path
    from visa_agent.cli import main
    root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(tmp_path)
    (tmp_path / "evals").mkdir()
    old, new = root / "examples/rules-agent/uk-old.txt", root / "examples/rules-agent/uk-new.txt"
    assert main(["rules-agent", "--no-model", "--corridor", "in-gb", "--old", str(old), "--new", str(new)]) == 0
    out = capsys.readouterr().out
    assert "in-gb" in out and "rule-based baseline" in out
    assert main(["rules-agent", "--old", "x.txt", "--new", "y.txt"]) == 2
    assert main(["rules-agent", "--corridor", "in-gb", "--old", "x.txt", "--new", "y.txt", "--no-model"]) == 2


def test_cli_chat_survives_odd_input(monkeypatch, capsys):
    """Bug: an unclosed quote after /upload crashed the terminal chat."""
    from visa_agent.cli import main
    lines = iter(["hi", '/upload "unclosed', "/upload", "/upload /no/such/file.pdf", "", "quit"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(lines))
    assert main(["chat"]) == 0
    out = capsys.readouterr().out
    assert "Usage: /upload" in out and "File not found" in out


def test_cli_finetune_data(tmp_path, capsys):
    from visa_agent.cli import main
    assert main(["finetune-data", "--out", str(tmp_path / "ft"), "--train", "2", "--valid", "1"]) == 0
    assert (tmp_path / "ft").exists()
