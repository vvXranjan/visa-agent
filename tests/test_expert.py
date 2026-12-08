import pytest
from fastapi.testclient import TestClient

from visa_agent.collection.store import DocumentStore
from visa_agent.conversation.flow import DiscoveryChat
from visa_agent.expert import review
from visa_agent.expert.review import ReviewError

from test_collection import IN1, IN2, STATEMENT, T, pdf, png


def _ready_case(chat, uid):
    for m in ["hi", "France 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "0", "no", "START", "AGREE"]:
        chat.handle(uid, m, today=T)
    chat.handle(uid, f"{IN1}\n{IN2}", today=T)
    chat.handle_file(uid, "me.png", png(600, 771), today=T)
    chat.handle_file(uid, "s.pdf", pdf(STATEMENT), today=T)
    s = chat.store.get(uid)
    for i in list(s.collection["items"]):
        if i["status"] == "pending":
            chat.handle_file(uid, f"{i['id']}.pdf", b"%PDF-1.4 x", doc_id=i["id"], today=T)
    return chat.store.get(uid)


@pytest.fixture()
def chat(brain, tmp_path):
    return DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))


def test_file_needs_every_document_approved(chat):
    s = _ready_case(chat, "e1")
    assert s.collection["case"]["state"] == "in_review"
    with pytest.raises(ReviewError, match="approve every document first"):
        review.approve_file(s, "Priya")
    for i in s.collection["items"]:
        if not i.get("prepared_by_us"):
            review.decide_document(s, i["id"], "approved", "Priya")
    review.approve_file(s, "Priya")
    case = s.collection["case"]
    assert case["state"] == "ready_to_file"
    assert case["history"][-1]["actor"] == "human:Priya"
    assert "approved your full file" in s.outbox[-1]


def test_reject_sends_case_back_and_tells_customer(chat):
    s = _ready_case(chat, "e2")
    sent = []
    review.decide_document(s, "photo", "rejected", "Priya", "Your ears must be visible. Tie your hair back.", notify=sent.append)
    assert s.collection["case"]["state"] == "collecting"
    assert s.collection["current"] == "photo" and s.step == "collecting"
    assert "ears must be visible" in sent[0]
    chat.store.save(s)
    # customer sends a new photo -> back to review, old decision cleared
    replies = chat.handle_file("e2", "me2.png", png(600, 771), today=T)
    s = chat.store.get("e2")
    photo = next(i for i in s.collection["items"] if i["id"] == "photo")
    assert photo["expert"] is None and photo["status"] == "ok"
    assert s.collection["case"]["state"] == "in_review"
    assert "All documents are in" in replies[-1]


def test_reject_needs_a_note_and_a_name(chat):
    s = _ready_case(chat, "e3")
    with pytest.raises(ReviewError, match="note is required"):
        review.decide_document(s, "photo", "rejected", "Priya", "")
    with pytest.raises(ReviewError, match="name is required"):
        review.decide_document(s, "photo", "approved", "  ")
    with pytest.raises(ReviewError, match="prepared by us"):
        review.decide_document(s, "application_form", "approved", "Priya")


def test_api_requires_login_and_works(tmp_path, monkeypatch):
    from visa_agent import api
    monkeypatch.setenv("VISA_AGENT_EXPERT_TOKEN", "letmein")
    api._chat = None
    client = TestClient(api.app)
    assert client.get("/expert/cases").status_code == 401
    assert client.post("/expert/login", json={"token": "nope"}).status_code == 401

    for m in ["NEW", "France 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "0", "no", "START", "AGREE"]:
        client.post("/chat", json={"user_id": "web-expertflow00010000", "text": m})
    client.post("/upload", data={"user_id": "web-expertflow00010000", "doc_id": "photo"}, files={"file": ("me.png", png(600, 771), "image/png")})

    assert client.post("/expert/login", json={"token": "letmein"}).status_code == 200
    rows = client.get("/expert/cases").json()
    assert rows[0]["user_id"] == "web-expertflow00010000" and rows[0]["state"] == "collecting"
    detail = client.get("/expert/cases/web-expertflow00010000").json()
    assert any(i["id"] == "photo" and i["has_file"] for i in detail["items"])

    f = client.get("/expert/cases/web-expertflow00010000/docs/photo/file")
    assert f.status_code == 200 and f.headers["content-type"] == "image/png" and f.content[:4] == b"\x89PNG"

    r = client.post("/expert/cases/web-expertflow00010000/docs/photo", json={"decision": "rejected", "expert": "Priya", "note": "Too dark"})
    assert r.status_code == 200
    upd = client.get("/updates", params={"user_id": "web-expertflow00010000"}).json()
    assert any("Too dark" in m for m in upd["replies"])
    assert client.get("/updates", params={"user_id": "web-expertflow00010000"}).json()["replies"] == []   # shown once

    bad = client.post("/expert/cases/web-expertflow00010000/approve", json={"expert": "Priya"})
    assert bad.status_code == 400
    api._chat = None


def test_sessions_are_encrypted_on_disk(brain, tmp_path):
    store = DocumentStore(tmp_path)
    chat = DiscoveryChat(brain, doc_store=store)
    chat.handle("secret-user", "hi", today=T)
    chat.handle("secret-user", "France 5", today=T)
    import sqlite3
    raw = sqlite3.connect(tmp_path / "visa_agent.db").execute(
        "SELECT blob FROM sessions WHERE user_id='secret-user'").fetchone()[0]
    assert bytes(raw).startswith(b"gAAAAA") and b"stops" not in bytes(raw)   # Fernet token, no readable JSON
    chat2 = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    assert chat2.store.get("secret-user").data["stops"] == [["FR", 5]]
