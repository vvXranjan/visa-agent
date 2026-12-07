from visa_agent.collection.store import DocumentStore
from visa_agent.conversation.flow import DiscoveryChat
from visa_agent.discovery.engine import DiscoveryEngine
from visa_agent.conversation.flow import render

from conftest import trip
from test_collection import T, png

PLAN = ["hi", "France 5", "10 May to 15 May 2027", "1", "1", "30", "10/03/2019 and 09/03/2029", "0", "no"]


def test_consent_needed_before_upload(brain, tmp_path):
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    for m in PLAN:
        chat.handle("p1", m, today=T)
    r = chat.handle_file("p1", "me.png", png(600, 771), today=T)
    assert "Reply AGREE" in r[0]
    assert not list((tmp_path / "cases").glob("*")) if (tmp_path / "cases").exists() else True
    assert "Reply AGREE" in chat.handle("p1", "maybe", today=T)[0]
    r = chat.handle("p1", "agree", today=T)
    assert "Let's build your file" in r[0]
    assert chat.store.get("p1").consent_at


def test_delete_my_data(brain, tmp_path):
    store = DocumentStore(tmp_path)
    chat = DiscoveryChat(brain, doc_store=store)
    for m in PLAN + ["START", "AGREE", "skip"]:
        chat.handle("p2", m, today=T)
    chat.handle_file("p2", "me.png", png(600, 771), today=T)
    case_id = chat.store.get("p2").collection["case"]["id"]
    assert (tmp_path / "cases" / case_id).exists()
    assert "Reply DELETE" in chat.handle("p2", "delete my data", today=T)[0]
    assert "All your data" in chat.handle("p2", "DELETE", today=T)[0]
    assert not (tmp_path / "cases" / case_id).exists()
    import sqlite3
    assert sqlite3.connect(tmp_path / "visa_agent.db").execute("SELECT count(*) FROM sessions WHERE user_id='p2'").fetchone()[0] == 0
    fresh = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path)).store.get("p2")
    assert fresh.step == "new" and not fresh.data


def test_delete_can_be_cancelled(brain, tmp_path):
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    chat.handle("p3", "hi", today=T)
    chat.handle("p3", "delete my data", today=T)
    assert "nothing was deleted" in chat.handle("p3", "no", today=T)[0]


def test_new_trip_removes_old_documents(brain, tmp_path):
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    for m in PLAN + ["START", "AGREE", "skip"]:
        chat.handle("p4", m, today=T)
    chat.handle_file("p4", "me.png", png(600, 771), today=T)
    case_id = chat.store.get("p4").collection["case"]["id"]
    chat.handle("p4", "new", today=T)
    assert not (tmp_path / "cases" / case_id).exists()


def test_hindi_warnings(brain):
    r = DiscoveryEngine(brain).run(trip(stops=[{"country": "SI", "nights": 5, "order": 1}]))
    text = render(r, "hi")
    assert "SI ने पिछले साल भारत से आए 46.1% आवेदन मना किए" in text
    assert "refused 46.1%" in render(r, "en")


def test_legacy_session_files_are_imported(brain, tmp_path):
    from visa_agent.conversation.flow import Session, SessionStore
    store = DocumentStore(tmp_path)
    old = SessionStore(tmp_path / "sessions", fernet=store.fernet)
    old.save(Session(user_id="old-user", step="dates", data={"stops": [["FR", 3]]}))
    chat = DiscoveryChat(brain, doc_store=DocumentStore(tmp_path))
    assert chat.store.get("old-user").step == "dates"
