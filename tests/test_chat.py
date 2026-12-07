from datetime import date

from fastapi.testclient import TestClient

from visa_agent.conversation.flow import DiscoveryChat, SessionStore

T = date(2026, 12, 6)


def run(chat, user, msgs):
    out = []
    for m in msgs:
        out = chat.handle(user, m, today=T)
    return out


def test_full_europe_dubai_chat(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u1", [
        "hi", "Paris 3, Zurich 5, Rome 3, Dubai 2", "10 May to 24 May 2027", "1", "salaried",
        "26", "10/03/2019 and 09/03/2029", "no", "0", "no",
    ])
    text = "\n".join(replies)
    assert "Good news" in text
    assert "Apply to: Switzerland" in text
    assert "UAE tourist e-visa" in text
    s = chat.store.get("u1")
    assert s.step == "done" and s.last_result["verdict"] == "go"


def test_uae_question_skipped_without_uae(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u2", ["hi", "Germany 6", "1 June to 7 June 2027", "2", "3", "40", "01/01/2020 and 31/12/2029"])
    assert "Schengen visas" in replies[0]      # UAE question skipped


def test_schengen_question_skipped_without_schengen(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u3", ["hi", "Japan 6", "1 June to 7 June 2027", "1", "1", "30", "01/01/2020 and 31/12/2029"])
    assert "refused" in replies[0]


def test_bad_answer_asks_again(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u4", ["hi", "somewhere nice"])
    assert "don't know" in replies[0] and "how many nights" in replies[0]


def test_dates_in_past_rejected(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u5", ["hi", "France 4", "1 Jan 2026 to 5 Jan 2026"])
    assert "two dates" in replies[0]


def test_work_visa_is_declined(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u6", ["hi", "Germany 30", "1 June to 1 July 2027", "I have a job offer, need work visa"])
    assert "can't help with jobs abroad" in replies[0]


def test_hindi_switch(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u7", ["hi", "hindi"])
    assert "कितनी रातें" in replies[-1]


def test_new_restarts(brain):
    chat = DiscoveryChat(brain)
    run(chat, "u8", ["hi", "France 4"])
    replies = run(chat, "u8", ["new"])
    assert "how many nights" in replies[-1]


def test_past_refusal_goes_to_expert(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "u9", ["hi", "Italy 5", "10 May to 15 May 2027", "1", "1", "30",
                               "10/03/2019 and 09/03/2029", "1", "yes"])
    assert "visa expert will review" in "\n".join(replies)


def test_sessions_persist_to_disk(brain, tmp_path):
    chat = DiscoveryChat(brain, SessionStore(tmp_path))
    run(chat, "u10", ["hi", "France 4"])
    chat2 = DiscoveryChat(brain, SessionStore(tmp_path))
    assert chat2.store.get("u10").step == "dates"


def test_whatsapp_webhook(monkeypatch):
    from visa_agent import api
    from visa_agent.channels import whatsapp
    sent = []
    monkeypatch.setattr(whatsapp, "send_text", lambda to, body: sent.append((to, body)) or True)
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", "secret123")
    client = TestClient(api.app)

    r = client.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "secret123", "hub.challenge": "42"})
    assert r.status_code == 200 and r.text == "42"
    assert client.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"}).status_code == 403

    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"from": "919999999999", "id": "wamid.1", "type": "text", "text": {"body": "hello"}}]}}]}]}
    assert client.post("/webhook/whatsapp", json=payload).json()["sent"] == 2
    # same message id again: ignored
    assert client.post("/webhook/whatsapp", json=payload).json()["sent"] == 0
    assert sent[0][0] == "919999999999"


def test_whatsapp_signature(monkeypatch):
    import hashlib
    import hmac
    from visa_agent.channels import whatsapp
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "s3cret")
    body = b'{"entry": []}'
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert whatsapp.signature_ok(body, good)
    assert not whatsapp.signature_ok(body, "sha256=bad")
    assert not whatsapp.signature_ok(body, None)


def test_country_without_nights_gets_follow_up(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "n1", ["hi", "NEPAL"])
    assert replies == ["How many nights in Nepal?\nExample: 4"]
    replies = run(chat, "n1", ["6"])
    assert "When do you leave" in replies[0]
    assert chat.store.get("n1").data["stops"] == [("NP", 6)] or chat.store.get("n1").data["stops"] == [["NP", 6]]


def test_mixed_missing_nights(brain):
    chat = DiscoveryChat(brain)
    run(chat, "n2", ["hi", "France 3, Italy"])
    replies = run(chat, "n2", ["4"])
    assert "When do you leave" in replies[0]
    assert [list(x) for x in chat.store.get("n2").data["stops"]] == [["FR", 3], ["IT", 4]]


def test_unknown_place_named_back(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "n3", ["hi", "Narnia 5"])
    assert 'don\'t know "Narnia 5"' in replies[0]


def test_europe_asks_which_countries(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "n4", ["hi", "Europe 10"])
    assert replies[0].startswith("Which countries in Europe")


def test_nepal_trip_no_visa(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "n5", ["hi", "Nepal 6", "10 Jan to 16 Jan 2027", "1", "1", "30",
                               "10/03/2019 and 09/03/2029", "no"])
    text = "\n".join(replies)
    assert "*Nepal*: No visa needed" in text
    assert "Good news" in text


def test_country_we_dont_cover_goes_to_expert(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "n6", ["hi", "Turkey 5", "10 Jan to 15 Jan 2027", "1", "1", "30",
                               "10/03/2019 and 09/03/2029", "no"])
    text = "\n".join(replies)
    assert "We don't cover Turkey yet" in text


def test_menu_number_with_dot(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "f1", ["hi", "France 2", "10 May 2027 to 12 May 2027", "1."])
    assert replies[0].startswith("What do you do?")


def test_age_vs_job_is_checked_once(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "f2", ["hi", "France 2", "10 May 2027 to 12 May 2027", "1", "Retired", "2"])
    assert "Please check the age" in replies[0]
    replies = run(chat, "f2", ["62"])
    assert "passport issue date" in replies[0]
    assert chat.store.get("f2").data["age"] == 62


def test_same_age_twice_is_accepted(brain):
    chat = DiscoveryChat(brain)
    run(chat, "f3", ["hi", "France 2", "10 May 2027 to 12 May 2027", "1", "homemaker", "15"])
    replies = run(chat, "f3", ["15"])
    assert "passport issue date" in replies[0]


def test_child_fee_shows_free_and_tips_separate(brain):
    chat = DiscoveryChat(brain)
    replies = run(chat, "f4", ["hi", "France 2", "10 May 2027 to 12 May 2027", "1", "student", "4",
                               "10/03/2024 and 09/03/2029", "3", "no"])
    text = "\n".join(replies)
    assert "Visa fee free" in text
    assert "*Good to know:*" in text and "You used 3 Schengen visas" in text
    assert "*Watch out:*" not in text
